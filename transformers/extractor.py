import json
import os
import re
from collections import Counter

from openai import OpenAI
from transformers.qualifications import parse_qualifications, DERIVED_VERSION

PROVIDER = "deepseek"
MODEL = "deepseek-v4-flash"
MAX_TOKENS = 1500
THINKING_OFF = {"thinking": {"type": "disabled"}}

PROMPT_VERSION = 'v1'
READY_STATUS = "complete"          # must equal the parse_status your transformer sets when it is done
DONE_STATUS = "extracted"       # set on raw_jobs after a successful save
REVIEW_STATUS = "needs_review"  # set on raw_jobs when the model's answer failed the checks
MAX_CONSECUTIVE_ERRORS = 5

ATTEMPTS = 2
MAX_IGNORED_SHARE = 0.5

SOURCE_OMIT = {
    "cib": ["Compliance", "Policies, Processes and Procedures", "Day-to-day operations"]
}

SYSTEM_TEMPLATE = """You label the lines of a job posting. The posting is given as numbered lines like "[12] text". It can be from any industry and written in English, Arabic or a mix of both.
 
Assign EVERY line number to exactly one category:
- purpose: the role summary or overview paragraph.
- responsibilities: duties and day-to-day tasks, grouped under their small heading when there is one.
- qualifications: education, years of experience, certifications, licenses.
- skills: technical skills, tools, languages, soft skills, competencies.
- headings: lines that are only a section title (for example "Job Purpose", "Requirements", "Skills").
- ignore: everything that is not about the role itself: equal-opportunity statements, benefits, salary, company marketing, application instructions, contact details, page noise__EXTRA_OMIT__.
 
Rules:
- A section title is ALWAYS a "headings" line, even when it comes right after the purpose paragraph. purpose is only the paragraph itself, never the title above or below it.
- Section titles vary ("Key Accountabilities", "What you'll do", "Duties", "Who you are", ...). Judge by content, not by the exact wording.
- Inside responsibilities, a short unnumbered line that names a group of duties (for example "Strategy" or "Reporting") is a subsection heading. Put its line number in "subsection" for the group of lines below it. Duties before any such heading use "subsection": null.
- A line that continues the previous line (wrapped mid-sentence, starts in lowercase, or the previous line has no ending) goes in "wrapped" AND in the same category as the previous line.
- If requirements and skills are one combined list, put education, experience and certifications under qualifications and everything else under skills.
- Never write any posting text. Output line numbers only.
- Every line number appears exactly once across purpose, responsibilities (including subsection), qualifications, skills, headings and ignore. "wrapped" is the only list that repeats numbers.
 
Return only this JSON object:
{"purpose":[...],"responsibilities":[{"subsection":<number or null>,"lines":[...]}],"qualifications":[...],"skills":[...],"headings":[...],"ignore":[...],"wrapped":[...]}
 
Example input:
[1] Job Purpose:
[2] To manage the branch cash operations.
[3] Key Accountabilities
[4] Reporting
[5] 1. Raise issues to the supervisor
[6] 2. Prepare the monthly exception report in
[7] a timely manner
[8] Qualifications
[9] Bachelor's degree in commerce
[10] Good command of English and Arabic
 
Example output:
{"purpose":[2],"responsibilities":[{"subsection":4,"lines":[5,6,7]}],"qualifications":[9],"skills":[10],"headings":[1,3,8],"ignore":[],"wrapped":[7]}"""


# Safety net: section titles the model files as content get moved to headings
HEADING_RX = re.compile(
    r"^\W*(job\s+purpose|purpose|about\s+(the\s+)?(role|job|us)|role\s+summary|summary|overview"
    r"|key\s+accountabilit\w+|accountabilit\w+|responsibilit\w+|(key\s+)?duties"
    r"|what\s+you['\u2019]?ll\s+(do|be\s+doing)|your\s+role"
    r"|qualifications?(\s*(&|and|,)\s*(experience|skills))*|requirements?|who\s+you\s+are"
    r"|what\s+we['\u2019]?re\s+looking\s+for|experience|skills?(\s+and\s+knowledge)?"
    r"|what\s+we\s+offer|benefits)\s*:?\W*$",
    re.I,
)


def build_system(source):
    omit = SOURCE_OMIT.get(source, [])
    extra_omit = ""
    if omit:
        extra_omit = (f". Also ignore any section titled {', '.join(repr(o) for o in omit)} (its heading line and every line under it)")
    return SYSTEM_TEMPLATE.replace("__EXTRA_OMIT__", extra_omit)


def make_llm():
    client = OpenAI(api_key="sk-5fa0f6ea8fda471f81a441d109341aa2",
                    base_url="https://api.deepseek.com/", timeout=60, max_retries=3)

    def call(system, user):
        r = client.chat.completions.create(
            model=MODEL, temperature=0, max_tokens=MAX_TOKENS,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
            extra_body=THINKING_OFF,
        )
        if r.choices[0].finish_reason == "length":
            raise ValueError("LLM response was too long")
        return r.choices[0].message.content

    return call


def parse_json(text):
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)   # reasoning models
    text = re.sub(r"```(?:json)?", "", text)                     # markdown fences
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1:
        raise ValueError("no JSON object in the reply")
    return json.loads(text[start:end + 1])


INVISIBLE = {ord(c): None for c in "\u200b\u200c\u200d\ufeff\uf0a7"}
INVISIBLE[0xA0] = " "

MARKER_ONLY = re.compile(r"^(?:\d{1,2}[.)]|[•§▪·●\-–*]|o)$")     # a marker alone on its line
LEAD_MARKER = re.compile(r"^(?:\d{1,2}[.)]\s*(?=\D)|[•§▪·●\-–*]\s+|o\s+)")


def strip_marker(text):
    return LEAD_MARKER.sub("", text, count=1).strip()


def prepare_lines(raw):
    """Clean invisible characters, drop blank lines, glue marker-only lines to the next line."""
    lines, pending = [], ""
    for ln in raw.replace("\r", "").translate(INVISIBLE).split("\n"):
        ln = re.sub(r"[ \t]+", " ", ln).strip()
        if not ln:
            continue
        if MARKER_ONLY.match(ln):
            pending = ln
            continue
        if pending:
            ln, pending = f"{pending} {ln}", ""
        lines.append(ln)
    return lines


CONTENT = {"purpose", "responsibilities", "qualifications", "skills"}


def as_ints(value):
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValueError(f"expected a list of ints, got {value!r}")
    return [int(x) for x in value]


def assign(out, n):
    owner, groups, problem = {}, [], []

    def claim(nums, cat):
        for k in nums:
            if not 1 <= k <= n:
                raise ValueError(f"line number {k} is out of range")
            elif k in owner:
                problem.append(f"line {k} assigned twice ({owner[k]} and {cat})")
            else:
                owner[k] = cat

    claim(as_ints(out.get("purpose")), "purpose")
    for g in out.get("responsibilities", []):
        sub = g.get("subsection")
        sub = int(sub) if sub not in (None, "", "null") else None
        nums = as_ints(g.get("lines"))
        if sub is not None:
            claim([sub], "subsection")
        claim(nums, "responsibilities")
        groups.append((sub, nums))

    for cat in ("qualifications", "skills", "headings", "ignore"):
        claim(as_ints(out.get(cat)), cat)

    missing = [k for k in range(1, n + 1) if k not in owner]
    if missing:
        problem.append(f"lines {missing} are unassigned")
    return owner, groups, problem


def convert(lines, out):
    n = len(lines)
    owner, groups, problems = assign(out, n)
    wrapped = {k for k in as_ints(out.get("wrapped")) if 2 <= k <= n and k in owner}
    for k, cat in list(owner.items()):
        if cat in CONTENT and HEADING_RX.match(lines[k - 1]):
            owner[k] = "headings"

    subsection_of = {}
    for sub, nums in groups:
        label = strip_marker(lines[sub - 1]).rstrip(":").strip() if sub else None
        for k in nums:
            subsection_of[k] = label

    entries = []
    for k in range(1, n + 1):
        cat = owner.get(k)
        if cat not in CONTENT:
            continue
        text = strip_marker(lines[k - 1])
        if not text:
            continue
        sub = subsection_of.get(k) if cat == "responsibilities" else None
        prev = entries[-1] if entries else None
        joins_previous = (prev and prev[0] == cat and prev[1] == sub) and (cat == "purpose" or k in wrapped)
        if joins_previous:
            prev[2] += " " + text
        else:
            entries.append([cat, sub, text])

    parsed = {"purpose": "", "responsibilities": [], "qualifications": [], "skills": []}
    for cat, sub, text in entries:
        if cat == "purpose":
            parsed["purpose"] = (parsed["purpose"] + " " + text).strip()
        elif cat == "responsibilities":
            parsed["responsibilities"].append({"subsection": sub, "text": text})
        else:
            parsed[cat].append(text)

    if not parsed["responsibilities"]:
        problems.append("no responsibilities found")
    total = sum(len(l) for l in lines) or 1
    ignored = sum(len(lines[k - 1]) for k, c in owner.items() if c == "ignore")

    if ignored / total > MAX_IGNORED_SHARE:
        problems.append(f"ignored {ignored} of {total} characters ({ignored / total:.0%})")
    return parsed, problems


def process(raw, source, call):
    """Label one posting. Returns (parsed, status, problems). Never touches the database."""
    lines = prepare_lines(raw)
    if len(lines) < 3:
        return None, REVIEW_STATUS, ["posting too short"]

    system = build_system(source)
    user = "\n".join(f"[{i}] {l}" for i, l in enumerate(lines, 1))
    parsed, problems = None, []
    for _ in range(ATTEMPTS):
        message = user
        if problems:
            message += ("\n\nThe previous attempt had the following problems:\n" + "\n".join(f"- {p}" for p in problems) + "\n\nPlease try again.")

        try:
            parsed, problems = convert(lines, parse_json(call(system, message)))
        except (ValueError, KeyError, TypeError, AttributeError) as e:
            parsed, problems = None, [f"{type(e).__name__}: {e}"]
        except Exception as e:
            return None, "error", [f"{type(e).__name__}: {e}"]

        if not problems:
            return parsed, DONE_STATUS, []
    return parsed, REVIEW_STATUS, problems      # after the last attempt, not inside the loop


# ───────────────────────────── database ─────────────────────────────
# Everything below is the part that was missing: read ready rows, call process(), save the result.

RAW_TABLE = "raw_jobs"
RAW_ID = "id"
RAW_DESC = "description"        # quoted because desc is a reserved word in SQL. Use the column with the CLEANED text.
RAW_STATUS = "parse_status"

# raw_jobs column -> final table column. These are copied as-is, so the final table needs no join.
# Edit the left side to match your real raw_jobs columns.
RAW_COPY = {
    "title": "title",
    "company": "company",
    "location": "location",
    "source": "source",
    "collected_at": "first_seen_at",
}

FINAL_TABLE = "jobs"
JSON_COLS = {"responsibilities", "qualifications", "skills", "certifications", "qual_flags"}

MIGRATION = f"""
CREATE TABLE IF NOT EXISTS {FINAL_TABLE} (raw_job_id INTEGER PRIMARY KEY);   -- same type as raw_jobs.id

ALTER TABLE {FINAL_TABLE}
  ADD COLUMN IF NOT EXISTS source           TEXT,
  ADD COLUMN IF NOT EXISTS title            TEXT,
  ADD COLUMN IF NOT EXISTS company          TEXT,
  ADD COLUMN IF NOT EXISTS location         TEXT,
  ADD COLUMN IF NOT EXISTS first_seen_at    TIMESTAMPTZ,
  ADD COLUMN IF NOT EXISTS purpose          TEXT,
  ADD COLUMN IF NOT EXISTS responsibilities JSONB,
  ADD COLUMN IF NOT EXISTS qualifications   JSONB,
  ADD COLUMN IF NOT EXISTS skills           JSONB,
  ADD COLUMN IF NOT EXISTS min_yoe          INTEGER,
  ADD COLUMN IF NOT EXISTS max_yoe          INTEGER,
  ADD COLUMN IF NOT EXISTS education_level  TEXT,
  ADD COLUMN IF NOT EXISTS certifications   JSONB,
  ADD COLUMN IF NOT EXISTS qual_flags       JSONB,
  ADD COLUMN IF NOT EXISTS derived_version  TEXT,
  ADD COLUMN IF NOT EXISTS prompt_version   TEXT,
  ADD COLUMN IF NOT EXISTS model            TEXT,
  ADD COLUMN IF NOT EXISTS extracted_at     TIMESTAMPTZ DEFAULT now();

-- why a posting ended up as needs_review
CREATE TABLE IF NOT EXISTS extraction_failures (
  raw_job_id INTEGER PRIMARY KEY,
  problems   JSONB,
  created_at TIMESTAMPTZ DEFAULT now()
);
"""


def fetch_ready(cur, limit=None, source=None):
    sql = f"SELECT {RAW_ID}, {RAW_DESC}, {', '.join(RAW_COPY)} FROM {RAW_TABLE} WHERE {RAW_STATUS} = %s"
    params = [READY_STATUS]
    if source:
        sql += " AND source = %s"
        params.append(source)
    sql += f" ORDER BY {RAW_ID}"
    if limit:
        sql += " LIMIT %s"
        params.append(limit)
    cur.execute(sql, params)
    return cur.fetchall()


def save_job(cur, job_id, copied, parsed):
    """Insert (or update) one row in the final table. Safe to repeat: raw_job_id is the key."""
    d = parse_qualifications(parsed["qualifications"])
    values = {
        "raw_job_id": job_id,
        **copied,                                    # title, company, location, source, first_seen_at
        "purpose": parsed["purpose"],
        "responsibilities": json.dumps(parsed["responsibilities"], ensure_ascii=False),
        "qualifications": json.dumps(parsed["qualifications"], ensure_ascii=False),
        "skills": json.dumps(parsed["skills"], ensure_ascii=False),
        "min_yoe": d["min_yoe"],
        "max_yoe": d["max_yoe"],
        "education_level": d["education_level"],
        "certifications": json.dumps(d["certifications"]),
        "qual_flags": json.dumps(d["flags"]),
        "derived_version": DERIVED_VERSION,
        "prompt_version": PROMPT_VERSION,
        "model": MODEL,
    }
    cols = list(values)
    placeholders = ", ".join("%s::jsonb" if c in JSON_COLS else "%s" for c in cols)
    updates = ", ".join(f"{c} = EXCLUDED.{c}" for c in cols if c != "raw_job_id")
    cur.execute(
        f"INSERT INTO {FINAL_TABLE} ({', '.join(cols)}) VALUES ({placeholders}) "
        f"ON CONFLICT (raw_job_id) DO UPDATE SET {updates}, extracted_at = now()",
        [values[c] for c in cols],
    )


def set_raw_status(cur, job_id, status):
    cur.execute(f"UPDATE {RAW_TABLE} SET {RAW_STATUS} = %s WHERE {RAW_ID} = %s", (status, job_id))


def save_failure(cur, job_id, problems):
    cur.execute(
        "INSERT INTO extraction_failures (raw_job_id, problems) VALUES (%s, %s::jsonb) "
        "ON CONFLICT (raw_job_id) DO UPDATE SET problems = EXCLUDED.problems, created_at = now()",
        (job_id, json.dumps(problems, ensure_ascii=False)))


def run(limit=None, source=None):
    """The extraction stage. pipeline.py calls this after the transformer has finished."""
    from database.connection import get_connection       # your existing helper

    call = make_llm()
    conn = get_connection()
    cur = conn.cursor()
    rows = fetch_ready(cur, limit, source)
    print(f"{len(rows)} postings to extract")

    counts, errors_in_a_row = Counter(), 0
    for job_id, desc, *copied_values in rows:
        copied = dict(zip(RAW_COPY.values(), copied_values))
        parsed, status, problems = process(desc, copied.get("source"), call)

        if status == "error":                    # API trouble: leave the row alone so the next run retries it
            counts["error"] += 1
            errors_in_a_row += 1
            print(f"  API error on {job_id}: {problems[0]}")
            if errors_in_a_row >= MAX_CONSECUTIVE_ERRORS:
                print("Too many API errors in a row, stopping. Check your key, balance and model name.")
                break
            continue
        errors_in_a_row = 0

        if status == DONE_STATUS:
            save_job(cur, job_id, copied, parsed)
            set_raw_status(cur, job_id, DONE_STATUS)
        else:                                    # needs_review: nothing goes into the final table
            save_failure(cur, job_id, problems)
            set_raw_status(cur, job_id, REVIEW_STATUS)
        conn.commit()                            # one posting at a time, so a crash loses nothing
        counts[status] += 1
        print(f"\r{sum(counts.values())}/{len(rows)}  {dict(counts)}", end="", flush=True)

    print()
    cur.close()
    conn.close()
    return counts


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, help="only process this many postings")
    ap.add_argument("--source", help="only this source, e.g. cib")
    ap.add_argument("--print-migration", action="store_true", help="print the SQL that creates the tables")
    args = ap.parse_args()
    if args.print_migration:
        print(MIGRATION)
    else:
        run(limit=args.limit, source=args.source)