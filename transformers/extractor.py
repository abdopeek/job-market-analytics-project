import json
import logging
import os
import re
from collections import Counter

from openai import OpenAI
from transformers.cleaning import clean_fields
from transformers.qualifications import parse_qualifications, DERIVED_VERSION

log = logging.getLogger(__name__)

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
            elif owner.get(k) == "subsection" and cat == "headings":
                pass        # the model often lists a subsection title under headings too; it is still the subsection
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
            reply = call(system, message)
        except ValueError as e:                       # e.g. the reply was cut off: the model gets another try
            parsed, problems = None, [f"{type(e).__name__}: {e}"]
            continue
        except Exception as e:                        # network, key, balance...: not the posting's fault
            return None, "error", [f"{type(e).__name__}: {e}"]

        try:
            parsed, problems = convert(lines, parse_json(reply))
        except Exception as e:                        # bad JSON or an unexpected shape is a problem with this
            parsed, problems = None, [f"{type(e).__name__}: {e}"]   # answer, never an "API error"

        if not problems:
            return parsed, DONE_STATUS, []
    return parsed, REVIEW_STATUS, problems      # after the last attempt, not inside the loop


# ───────────────────────────── database ─────────────────────────────
# Claim one ready row at a time, label it (or reuse the labels of an identical posting), save, repeat.
# raw_jobs.parse_status is the work queue:
#   complete -> extracting (claimed) -> extracted | needs_review   (or back to complete after an API error)

RAW_TABLE = "raw_jobs"
RAW_ID = "id"
RAW_DESC = "description"
RAW_STATUS = "parse_status"

# raw_jobs column -> final table column. title and location are cleaned (transformers/cleaning.py) on the way.
RAW_COPY = {
    "title": "title",
    "company": "company",
    "location": "location",
    "source": "source",
    "collected_at": "first_seen_at",
}

FINAL_TABLE = "jobs"
JSON_COLS = {"responsibilities", "qualifications", "skills", "certifications", "qual_flags"}

CLAIMED_STATUS = "extracting"
CLAIM_TIMEOUT_MINUTES = 30      # a claim older than this is a crashed run; its row goes back to the queue

# what an identical posting can inherit from an already extracted one
EXTRACTED_COLS = ["purpose", "responsibilities", "qualifications", "skills", "min_yoe", "max_yoe",
                  "education_level", "certifications", "qual_flags", "model"]


def release_stale_claims(cur):
    cur.execute(
        f"UPDATE {RAW_TABLE} SET {RAW_STATUS} = %s, claimed_at = NULL "
        f"WHERE {RAW_STATUS} = %s AND claimed_at < now() - make_interval(mins => %s)",
        (READY_STATUS, CLAIMED_STATUS, CLAIM_TIMEOUT_MINUTES))
    return cur.rowcount


def count_ready(cur, source=None):
    sql, params = f"SELECT count(*) FROM {RAW_TABLE} WHERE {RAW_STATUS} = %s", [READY_STATUS]
    if source:
        sql += " AND source = %s"
        params.append(source)
    cur.execute(sql, params)
    return cur.fetchone()[0]


def claim_next(cur, source=None, skip_ids=()):
    """Atomically take the next ready row (lowest id) and mark it 'extracting'. Rows another run has
    claimed are skipped, so two runs never send the same posting to the model. None when the queue is empty."""
    sql = (f"UPDATE {RAW_TABLE} SET {RAW_STATUS} = %s, claimed_at = now() WHERE {RAW_ID} = ("
           f"SELECT {RAW_ID} FROM {RAW_TABLE} WHERE {RAW_STATUS} = %s AND {RAW_ID} <> ALL(%s)")
    params = [CLAIMED_STATUS, READY_STATUS, list(skip_ids)]
    if source:
        sql += " AND source = %s"
        params.append(source)
    sql += (f" ORDER BY {RAW_ID} FOR UPDATE SKIP LOCKED LIMIT 1) "
            f"RETURNING {RAW_ID}, {RAW_DESC}, content_hash, {', '.join(RAW_COPY)}")
    cur.execute(sql, params)
    return cur.fetchone()


def release_claim(cur, job_id):
    cur.execute(f"UPDATE {RAW_TABLE} SET {RAW_STATUS} = %s, claimed_at = NULL "
                f"WHERE {RAW_ID} = %s AND {RAW_STATUS} = %s", (READY_STATUS, job_id, CLAIMED_STATUS))


def set_raw_status(cur, job_id, status):
    cur.execute(f"UPDATE {RAW_TABLE} SET {RAW_STATUS} = %s, claimed_at = NULL WHERE {RAW_ID} = %s", (status, job_id))


def backfill_job_hashes(cur):
    """jobs rows extracted before hashing existed learn their posting's hash, so they can be reused."""
    cur.execute(f"UPDATE {FINAL_TABLE} j SET content_hash = r.content_hash FROM {RAW_TABLE} r "
                f"WHERE r.{RAW_ID} = j.raw_job_id AND j.content_hash IS NULL AND r.content_hash IS NOT NULL")


def find_reusable(cur, content_hash, job_id):
    """An original (not itself a reuse) extraction of the same text, made with the current prompt and
    derivation versions. None when there isn't one, so a version bump re-extracts."""
    cur.execute(
        f"SELECT raw_job_id, {', '.join(EXTRACTED_COLS)} FROM {FINAL_TABLE} "
        "WHERE content_hash = %s AND prompt_version = %s AND derived_version = %s "
        "AND duplicate_of IS NULL AND raw_job_id <> %s ORDER BY raw_job_id LIMIT 1",
        (content_hash, PROMPT_VERSION, DERIVED_VERSION, job_id))
    row = cur.fetchone()
    return dict(zip(["raw_job_id", *EXTRACTED_COLS], row)) if row else None


def _upsert_job(cur, values):
    """Insert (or update) one row in the final table. Safe to repeat: raw_job_id is the key."""
    cols = list(values)
    placeholders = ", ".join("%s::jsonb" if c in JSON_COLS else "%s" for c in cols)
    updates = ", ".join(f"{c} = EXCLUDED.{c}" for c in cols if c != "raw_job_id")
    cur.execute(
        f"INSERT INTO {FINAL_TABLE} ({', '.join(cols)}) VALUES ({placeholders}) "
        f"ON CONFLICT (raw_job_id) DO UPDATE SET {updates}, extracted_at = now()",
        [values[c] for c in cols],
    )


def save_job(cur, job_id, copied, parsed, content_hash=None):
    d = parse_qualifications(parsed["qualifications"])
    _upsert_job(cur, {
        "raw_job_id": job_id,
        **copied,                                    # title, company, location, source, first_seen_at
        "purpose": parsed["purpose"] or None,        # postings with no purpose section: NULL, not ''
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
        "content_hash": content_hash,
        "duplicate_of": None,
    })


def save_reused(cur, job_id, copied, reusable, content_hash):
    """Same text as an already extracted posting: copy its labels, keep this posting's own title/location."""
    values = {"raw_job_id": job_id, **copied}
    for col in EXTRACTED_COLS:
        value = reusable[col]
        values[col] = json.dumps(value, ensure_ascii=False) if col in JSON_COLS else value
    values["purpose"] = values["purpose"] or None
    values.update(derived_version=DERIVED_VERSION, prompt_version=PROMPT_VERSION,
                  content_hash=content_hash, duplicate_of=reusable["raw_job_id"])
    _upsert_job(cur, values)


def clear_failure(cur, job_id):
    cur.execute("DELETE FROM extraction_failures WHERE raw_job_id = %s", (job_id,))


def save_failure(cur, job_id, problems):
    cur.execute(
        "INSERT INTO extraction_failures (raw_job_id, problems, prompt_version) VALUES (%s, %s::jsonb, %s) "
        "ON CONFLICT (raw_job_id) DO UPDATE SET problems = EXCLUDED.problems, "
        "prompt_version = EXCLUDED.prompt_version, created_at = now()",
        (job_id, json.dumps(problems, ensure_ascii=False), PROMPT_VERSION))


def requeue_review(cur):
    """Put needs_review rows back in the queue, except those the current prompt has already failed on."""
    cur.execute(
        f"UPDATE {RAW_TABLE} SET {RAW_STATUS} = %s WHERE {RAW_STATUS} = %s AND {RAW_ID} NOT IN "
        "(SELECT raw_job_id FROM extraction_failures WHERE prompt_version = %s)",
        (READY_STATUS, REVIEW_STATUS, PROMPT_VERSION))
    return cur.rowcount


def reextract_derived(cur):
    """Recompute the regex-derived fields (years, education, certifications) from the stored
    qualification lines of every job made with an older DERIVED_VERSION. No LLM call."""
    cur.execute(f"SELECT raw_job_id, qualifications FROM {FINAL_TABLE} WHERE derived_version IS DISTINCT FROM %s",
                (DERIVED_VERSION,))
    rows = cur.fetchall()
    for job_id, qualifications in rows:
        d = parse_qualifications(qualifications or [])
        cur.execute(
            f"UPDATE {FINAL_TABLE} SET min_yoe = %s, max_yoe = %s, education_level = %s, "
            "certifications = %s::jsonb, qual_flags = %s::jsonb, derived_version = %s WHERE raw_job_id = %s",
            (d["min_yoe"], d["max_yoe"], d["education_level"], json.dumps(d["certifications"]),
             json.dumps(d["flags"]), DERIVED_VERSION, job_id))
    return len(rows)


def extract_one(cur, job_id, desc, content_hash, copied, call):
    """Label one claimed posting and write the outcome. Returns (status, detail); the caller commits.
    status: reused | extracted | needs_review | error (an error releases the claim so a later run retries)."""
    reusable = find_reusable(cur, content_hash, job_id) if content_hash else None
    if reusable:
        save_reused(cur, job_id, copied, reusable, content_hash)
        clear_failure(cur, job_id)
        set_raw_status(cur, job_id, DONE_STATUS)
        return "reused", reusable["raw_job_id"]

    parsed, status, problems = process(desc, copied.get("source"), call)
    if status == "error":
        release_claim(cur, job_id)
        return "error", problems[0]
    if status == DONE_STATUS:
        save_job(cur, job_id, copied, parsed, content_hash)
        clear_failure(cur, job_id)
        set_raw_status(cur, job_id, DONE_STATUS)
        return DONE_STATUS, None
    save_failure(cur, job_id, problems)               # needs_review: nothing goes into the final table
    set_raw_status(cur, job_id, REVIEW_STATUS)
    return REVIEW_STATUS, problems


def run(limit=None, source=None, conn=None, call=None):
    """The extraction stage. Idempotent: only rows still waiting in the queue are touched, each is claimed
    before the model is called, and a posting whose text was already extracted costs no model call."""
    from database.connection import get_connection

    conn = conn or get_connection()
    call = call or make_llm()
    cur = conn.cursor()
    release_stale_claims(cur)
    backfill_job_hashes(cur)
    conn.commit()

    total = count_ready(cur, source)
    if limit:
        total = min(total, limit)
    log.info("%d postings to extract", total)

    counts, errors_in_a_row, seen = Counter(), 0, set()
    while not limit or len(seen) < limit:
        row = claim_next(cur, source, seen)
        conn.commit()
        if row is None:
            break
        job_id, desc, content_hash, *copied_values = row
        seen.add(job_id)
        copied = dict(zip(RAW_COPY.values(), copied_values))
        copied["title"], copied["location"] = clean_fields(copied["source"], copied["title"], copied["location"])

        try:
            status, detail = extract_one(cur, job_id, desc, content_hash, copied, call)
            conn.commit()                            # one posting at a time, so a crash loses nothing
        except KeyboardInterrupt:
            conn.rollback()
            release_claim(cur, job_id)
            conn.commit()
            raise
        except Exception as e:                       # e.g. the database hiccuped: put the row back, keep going
            conn.rollback()
            release_claim(cur, job_id)
            conn.commit()
            status, detail = "error", f"{type(e).__name__}: {e}"

        if status == "error":
            counts["error"] += 1
            errors_in_a_row += 1
            log.error("error on %s: %s", job_id, detail)
            if errors_in_a_row >= MAX_CONSECUTIVE_ERRORS:
                log.error("Too many errors in a row, stopping. Check your key, balance and model name.")
                break
            continue
        errors_in_a_row = 0
        counts[status] += 1
        log.info("%d/%d job %s: %s", sum(counts.values()), total, job_id, status)

    cur.close()
    return counts


if __name__ == "__main__":
    import argparse
    from pathlib import Path

    from database.connection import get_connection

    logging.basicConfig(level=logging.INFO, format="%(message)s")
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, help="only process this many postings")
    ap.add_argument("--source", help="only this source, e.g. cib")
    ap.add_argument("--print-migration", action="store_true", help="print database/schema.sql")
    ap.add_argument("--retry-review", action="store_true",
                    help="re-queue needs_review rows that the current PROMPT_VERSION has not failed on yet")
    ap.add_argument("--reextract-derived", action="store_true",
                    help="recompute years/education/certifications for older DERIVED_VERSION rows (no LLM) and exit")
    args = ap.parse_args()

    if args.print_migration:
        print((Path(__file__).resolve().parent.parent / "database" / "schema.sql").read_text(encoding="utf-8"))
    elif args.reextract_derived:
        connection = get_connection()
        cursor = connection.cursor()
        n = reextract_derived(cursor)
        connection.commit()
        print(f"{n} job(s) re-derived with derived_version {DERIVED_VERSION}")
    else:
        connection = get_connection()
        if args.retry_review:
            cursor = connection.cursor()
            print(f"{requeue_review(cursor)} needs_review row(s) re-queued")
            connection.commit()
        print(dict(run(limit=args.limit, source=args.source, conn=connection)))
