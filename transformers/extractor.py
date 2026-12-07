import json
import logging
import os
import re
from collections import Counter

from openai import OpenAI
from transformers.cleaning import clean_fields
from data_collectors.target import is_target
from transformers.prompts import NoPromptError, PROMPTS, get_prompt, registered_sources
from transformers.qualifications import parse_qualifications, DERIVED_VERSION

log = logging.getLogger(__name__)

PROVIDER = "deepseek"
MODEL = "deepseek-flash"
MAX_TOKENS = 1500
THINKING_OFF = {"thinking": {"type": "disabled"}}

# DeepSeek prices, USD per 1M tokens, deepseek-flash, PEAK rates (off-peak is half, so this is conservative).
# Source: https://api-docs.deepseek.com/quick_start/pricing  (checked Dec 2026)
PRICE_CACHE_HIT, PRICE_CACHE_MISS, PRICE_OUTPUT = 0.006, 0.30, 1.20
BUDGET_USD = 5.00

RUN_SPEND_CAP = 0.50    # default max LLM cost of ONE run (owner-approved for M3; override with --max-spend)
SAFETY_MARGIN = 0.25    # never let total spend get closer than this to BUDGET_USD (one posting costs far less)
FAILURE_LIMIT = 3       # a posting is tried once + 2 retries; after 3 recorded failures it stays needs_review
READY_STATUS = "complete"          # must equal the parse_status your transformer sets when it is done
DONE_STATUS = "extracted"       # set on raw_jobs after a successful save
REVIEW_STATUS = "needs_review"  # set on raw_jobs when the model's answer failed the checks
MAX_CONSECUTIVE_ERRORS = 5

ATTEMPTS = 2
MAX_IGNORED_SHARE = 0.5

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
    """The system prompt for a source. Raises NoPromptError if the source has no registered prompt."""
    return get_prompt(source).system()


def cost_usd(cache_hit, cache_miss, completion):
    """Dollar cost of one API call from its token counts."""
    return (cache_hit * PRICE_CACHE_HIT + cache_miss * PRICE_CACHE_MISS + completion * PRICE_OUTPUT) / 1_000_000


def make_llm():
    client = OpenAI(api_key="REMOVED_API_KEY",
                    base_url="https://api.deepseek.com/", timeout=60, max_retries=3)

    def call(system, user):
        r = client.chat.completions.create(
            model=MODEL, temperature=0, max_tokens=MAX_TOKENS,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
            extra_body=THINKING_OFF,
        )
        u = r.usage
        if u:       # remember it before any raise below: a cut-off reply was still paid for
            prompt = u.prompt_tokens
            hit = getattr(u, "prompt_cache_hit_tokens", None)       # DeepSeek-specific, may be missing
            miss = getattr(u, "prompt_cache_miss_tokens", None)
            if hit is None or miss is None:
                hit, miss = 0, prompt                               # assume no cache hits
            call.usages.append({"prompt": prompt, "hit": hit, "miss": miss, "completion": u.completion_tokens})
        if r.choices[0].finish_reason == "length":
            raise ValueError("LLM response was too long")
        return r.choices[0].message.content

    call.usages = []    # run() empties this after each posting and saves it to llm_usage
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


def eligible_sources(source=None):
    """Sources the extractor may work on: the requested one, or every source that has a prompt.
    A source without a prompt is never touched, so it can't be labeled with another source's prompt."""
    if source:
        get_prompt(source)                  # raises NoPromptError with a helpful message
        return [source]
    return registered_sources()


def classify_targets(cur):
    """Re-apply the free rule-based target filter (data_collectors/target.py) to every raw row and store
    the answer in raw_jobs.is_target. Only rows whose answer changed are written, so this is cheap, and
    editing the rules takes effect on the next run. Returns how many rows changed."""
    cur.execute(f"SELECT {RAW_ID}, title, category, is_target FROM {RAW_TABLE}")
    changed = [(new, row_id) for row_id, title, category, old in cur.fetchall()
               if (new := is_target(title, category)) != old]
    cur.executemany(f"UPDATE {RAW_TABLE} SET is_target = %s WHERE {RAW_ID} = %s", changed)
    return len(changed)


def count_ready(cur, source=None):
    cur.execute(f"SELECT count(*) FROM {RAW_TABLE} WHERE {RAW_STATUS} = %s AND source = ANY(%s) AND is_target",
                (READY_STATUS, eligible_sources(source)))
    return cur.fetchone()[0]


def count_not_target(cur, source=None):
    """Queued rows left alone because they are not data/tech roles (they stay 'complete')."""
    cur.execute(f"SELECT count(*) FROM {RAW_TABLE} WHERE {RAW_STATUS} = %s AND source = ANY(%s) "
                "AND is_target IS NOT TRUE", (READY_STATUS, eligible_sources(source)))
    return cur.fetchone()[0]


def count_without_prompt(cur):
    """Queued rows that are waiting for their source to get a prompt."""
    cur.execute(f"SELECT source, count(*) FROM {RAW_TABLE} WHERE {RAW_STATUS} = %s AND source <> ALL(%s) "
                "GROUP BY source ORDER BY source", (READY_STATUS, registered_sources()))
    return dict(cur.fetchall())


def claim_next(cur, source=None, skip_ids=()):
    """Atomically take the next ready row (lowest id) and mark it 'extracting'. Rows another run has
    claimed are skipped, so two runs never send the same posting to the model. None when the queue is empty."""
    sql = (f"UPDATE {RAW_TABLE} SET {RAW_STATUS} = %s, claimed_at = now() WHERE {RAW_ID} = ("
           f"SELECT {RAW_ID} FROM {RAW_TABLE} WHERE {RAW_STATUS} = %s AND {RAW_ID} <> ALL(%s) "
           "AND source = ANY(%s) AND is_target")
    params = [CLAIMED_STATUS, READY_STATUS, list(skip_ids), eligible_sources(source)]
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


def find_reusable(cur, content_hash, job_id, source, prompt_version):
    """An original (not itself a reuse) extraction of the same text from the same source, made with the
    given prompt version and the current derivation version. None when there isn't one, so a version
    bump re-extracts."""
    cur.execute(
        f"SELECT raw_job_id, {', '.join(EXTRACTED_COLS)} FROM {FINAL_TABLE} "
        "WHERE content_hash = %s AND source = %s AND prompt_version = %s AND derived_version = %s "
        "AND duplicate_of IS NULL AND raw_job_id <> %s ORDER BY raw_job_id LIMIT 1",
        (content_hash, source, prompt_version, DERIVED_VERSION, job_id))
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


def save_job(cur, job_id, copied, parsed, prompt_version, content_hash=None):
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
        "prompt_version": prompt_version,
        "model": MODEL,
        "content_hash": content_hash,
        "duplicate_of": None,
    })


def save_reused(cur, job_id, copied, reusable, prompt_version, content_hash):
    """Same text as an already extracted posting: copy its labels, keep this posting's own title/location."""
    values = {"raw_job_id": job_id, **copied}
    for col in EXTRACTED_COLS:
        value = reusable[col]
        values[col] = json.dumps(value, ensure_ascii=False) if col in JSON_COLS else value
    values["purpose"] = values["purpose"] or None
    values.update(derived_version=DERIVED_VERSION, prompt_version=prompt_version,
                  content_hash=content_hash, duplicate_of=reusable["raw_job_id"])
    _upsert_job(cur, values)


def clear_failure(cur, job_id):
    cur.execute("DELETE FROM extraction_failures WHERE raw_job_id = %s", (job_id,))


def save_failure(cur, job_id, problems, prompt_version):
    # first failure inserts failures = 1; each later failure of the same row adds 1
    cur.execute(
        "INSERT INTO extraction_failures (raw_job_id, problems, prompt_version) VALUES (%s, %s::jsonb, %s) "
        "ON CONFLICT (raw_job_id) DO UPDATE SET problems = EXCLUDED.problems, "
        "prompt_version = EXCLUDED.prompt_version, created_at = now(), "
        "failures = coalesce(extraction_failures.failures, 1) + 1",
        (job_id, json.dumps(problems, ensure_ascii=False), prompt_version))


def requeue_review(cur):
    """Put needs_review rows back in the queue, except (a) those their source's current prompt already
    failed on and (b) those that failed FAILURE_LIMIT times: they stay flagged whatever the prompt version,
    so a hopeless posting cannot keep costing money. NULL failures (older rows) counts as 1.
    Rows of a source with no prompt stay where they are."""
    total = 0
    for source, prompt in PROMPTS.items():
        cur.execute(
            f"UPDATE {RAW_TABLE} SET {RAW_STATUS} = %s WHERE {RAW_STATUS} = %s AND source = %s AND {RAW_ID} NOT IN "
            "(SELECT raw_job_id FROM extraction_failures "
            " WHERE prompt_version = %s OR coalesce(failures, 1) >= %s)",
            (READY_STATUS, REVIEW_STATUS, source, prompt.version, FAILURE_LIMIT))
        total += cur.rowcount
    return total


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


def save_usage(cur, call, job_id, source):
    """Insert one llm_usage row per API call made since call.usages was last cleared. Insert only: the
    caller clears call.usages AFTER its commit succeeds, so a failed commit can be retried without losing
    anything. Fakes in tests have no .usages, so nothing is recorded for them. Returns the rows' totals."""
    totals = Counter()
    for u in getattr(call, "usages", []):
        cost = cost_usd(u["hit"], u["miss"], u["completion"])
        cur.execute(
            "INSERT INTO llm_usage (source, raw_job_id, model, prompt_tokens, cache_hit_tokens, "
            "cache_miss_tokens, completion_tokens, cost_usd) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
            (source, job_id, MODEL, u["prompt"], u["hit"], u["miss"], u["completion"], cost))
        totals.update(calls=1, prompt=u["prompt"], hit=u["hit"], completion=u["completion"], cost=cost)
    return totals


def total_spent(cur):
    cur.execute("SELECT coalesce(sum(cost_usd), 0) FROM llm_usage")
    return float(cur.fetchone()[0])


def spend_stop_reason(run_cost, total_cost, max_spend):
    """The one spend check, run before every claim. Returns why to stop, or None to go on."""
    if run_cost >= max_spend:
        return f"run spend cap reached: ${run_cost:.4f} >= ${max_spend:.2f}"
    if total_cost >= BUDGET_USD - SAFETY_MARGIN:
        return f"account budget nearly used: ${total_cost:.4f} spent of ${BUDGET_USD:.2f} (margin ${SAFETY_MARGIN:.2f})"
    return None


def log_spend(cur, usage):
    """Log this run's LLM usage, the cumulative cost over every llm_usage row, and the budget left."""
    spent = total_spent(cur)
    log.info("LLM usage this run: %d calls, %d prompt tokens (%d cache hit), %d completion tokens, $%.4f. "
             "Cumulative $%.4f, $%.4f of $%.2f budget left",
             usage["calls"], usage["prompt"], usage["hit"], usage["completion"], usage["cost"],
             spent, BUDGET_USD - spent, BUDGET_USD)


def save_unsaved_usage(conn, cur, call, job_id, source):
    """After a rollback: commit the claim release together with the usage. If even that fails, the money
    is spent but not in the table, so log the numbers at ERROR level. Returns the totals counted."""
    try:
        totals = save_usage(cur, call, job_id, source)
        conn.commit()
        return totals
    except Exception:
        conn.rollback()
        release_claim(cur, job_id)
        conn.commit()
        for u in getattr(call, "usages", []):
            log.error("UNSAVED LLM usage for job %s: %d prompt, %d completion tokens, $%.6f",
                      job_id, u["prompt"], u["completion"], cost_usd(u["hit"], u["miss"], u["completion"]))
        return Counter()


def extract_one(cur, job_id, desc, content_hash, copied, call):
    """Label one claimed posting and write the outcome. Returns (status, detail); the caller commits.
    status: reused | extracted | needs_review | error (an error releases the claim so a later run retries)."""
    source = copied["source"]
    version = get_prompt(source).version
    reusable = find_reusable(cur, content_hash, job_id, source, version) if content_hash else None
    if reusable:
        save_reused(cur, job_id, copied, reusable, version, content_hash)
        clear_failure(cur, job_id)
        set_raw_status(cur, job_id, DONE_STATUS)
        return "reused", reusable["raw_job_id"]

    parsed, status, problems = process(desc, source, call)
    if status == "error":
        release_claim(cur, job_id)
        return "error", problems[0]
    if status == DONE_STATUS:
        save_job(cur, job_id, copied, parsed, version, content_hash)
        clear_failure(cur, job_id)
        set_raw_status(cur, job_id, DONE_STATUS)
        return DONE_STATUS, None
    save_failure(cur, job_id, problems, version)    # needs_review: nothing goes into the final table
    set_raw_status(cur, job_id, REVIEW_STATUS)
    return REVIEW_STATUS, problems


def run(limit=None, source=None, conn=None, call=None, max_spend=RUN_SPEND_CAP):
    """The extraction stage. Idempotent: only rows still waiting in the queue are touched, each is claimed
    before the model is called, and a posting whose text was already extracted costs no model call.
    Stops cleanly (before claiming) once this run has spent max_spend dollars."""
    from database.connection import get_connection

    conn = conn or get_connection()
    call = call or make_llm()
    cur = conn.cursor()
    release_stale_claims(cur)
    backfill_job_hashes(cur)
    reclassified = classify_targets(cur)
    conn.commit()

    total = count_ready(cur, source)
    if limit:
        total = min(total, limit)
    log.info("%d postings to extract (%d target flags updated; %d queued postings skipped: not a data/tech role)",
             total, reclassified, count_not_target(cur, source))
    if not source:
        for src, n in count_without_prompt(cur).items():
            log.warning("%d queued %s posting(s) skipped: no prompt registered for %r in transformers/prompts.py",
                        n, src, src)

    counts, errors_in_a_row, seen = Counter(), 0, set()
    usage = Counter()           # LLM usage of this run, counted only once it is committed
    try:
        while not limit or len(seen) < limit:
            reason = spend_stop_reason(usage["cost"], total_spent(cur), max_spend)
            if reason:                                   # checked before the claim, so nothing is left 'extracting'
                log.warning("Stopping: %s", reason)
                break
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
                posting_usage = save_usage(cur, call, job_id, copied["source"])   # same commit as the posting
                conn.commit()                        # one posting at a time, so a crash loses nothing
            except BaseException as e:               # incl. Ctrl-C: put the row back, but still save what was spent
                conn.rollback()                      # (call.usages was not cleared, so it is still there)
                release_claim(cur, job_id)
                posting_usage = save_unsaved_usage(conn, cur, call, job_id, copied["source"])
                if not isinstance(e, Exception):
                    raise
                status, detail = "error", f"{type(e).__name__}: {e}"
            usage += posting_usage
            if hasattr(call, "usages"):
                call.usages.clear()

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
    finally:                                         # also after Ctrl-C
        log_spend(cur, usage)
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
    ap.add_argument("--max-spend", type=float, default=RUN_SPEND_CAP, help="stop this run after this many USD")
    ap.add_argument("--print-migration", action="store_true", help="print database/schema.sql")
    ap.add_argument("--retry-review", action="store_true",
                    help="re-queue needs_review rows that their source's current prompt version has not failed on yet")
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
        print(dict(run(limit=args.limit, source=args.source, conn=connection, max_spend=args.max_spend)))
