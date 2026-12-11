import json
import logging
import os
import re
from collections import Counter

from dotenv import load_dotenv
from openai import OpenAI
from psycopg2.extras import Json
from transformers.cleaning import clean_fields
from data_collectors.target import is_target
from transformers.prompts import NoPromptError, PROMPTS, get_prompt, registered_sources

log = logging.getLogger(__name__)
load_dotenv()   # reads DEEPSEEK_API_KEY from .env (does not override variables already set)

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

def build_system(source):
    """The system prompt for a source. Raises NoPromptError if the source has no registered prompt."""
    return get_prompt(source).system()


def cost_usd(cache_hit, cache_miss, completion):
    """Dollar cost of one API call from its token counts."""
    return (cache_hit * PRICE_CACHE_HIT + cache_miss * PRICE_CACHE_MISS + completion * PRICE_OUTPUT) / 1_000_000


def make_llm():
    api_key = os.environ.get("DEEPSEEK_API_KEY")
    if not api_key:     # checked here, not at import, so tests and non-LLM commands need no key
        raise RuntimeError("DEEPSEEK_API_KEY is not set: copy .env.example to .env and fill it in")
    client = OpenAI(api_key=api_key,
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

LEVELS = ["high_school", "diploma", "bachelor", "master", "phd"]   # the allowed education_level values
MAX_YEARS = 40
def squash(text):
    """Lower-case and collapse whitespace, so 'Power  BI' matches 'power bi'."""
    return re.sub(r"\s+", " ", text).strip().lower()


def stop_key(item):
    """Lower-case, squeeze spaces and strip ONE trailing "s", so "bugs" and "bug" compare equal.
    Used on both the stop lists and the item, so real skills ("AWS", "iOS", "Pandas") only collide
    if a stop word has the same key (none does)."""
    k = squash(item)
    return k[:-1] if k.endswith("s") else k


# rule name -> stop words, each rule with its G2 reason. Keys are compared through stop_key().
# Single generic words are never a skill. G2 round 2: generic Wuzzuf keyword tags kept slipping into skills
# despite the prompt, so validate() drops exact matches (case-insensitive) as a safety net.
RULES = {
    "generic_word": {"development", "design", "engineering", "management", "product", "planning", "sales",
                     "business", "marketing", "operations", "technology"},                 # G2 round 2
    "cut_word": {"web", "functional", "manual", "backend", "frontend", "integration", "configuration",
                 "resourcing", "timelines", "sanity", "bug", "function"},   # round 3: words cut out of a phrase
    "arabic_generic": {"البرامج", "التطبيقات", "الإنترنت", "الحاسب الآلي"},          # round 3: generic Arabic words
    "degree_field": {"computer science", "business administration", "information systems"},   # round 3
    "journal_index": {"scopus", "isi"},                                                # round 3: not skills
    "fragment": {"relational", "os", "incident", "co", "selection", "frameworks", "validation"},   # round 3
}
RULE_KEYS = {name: {stop_key(w) for w in words} for name, words in RULES.items()}
# "Accounting" is a skill when the posting asks for it, but noise when it only names a degree field
DEGREE_LINE = re.compile(r"\b(degree|bachelor|bsc|b\.sc|graduate|faculty|diploma|university|education)|"
                         r"بكالوريوس|كلية|ليسانس|خريج|مؤهل")
MIN_POSTING_CHARS = 30      # shorter than this is not a posting; no model call


def clean_posting(raw):
    """Remove invisible characters, squeeze spaces, drop blank lines."""
    lines = (re.sub(r"[ \t]+", " ", ln).strip() for ln in (raw or "").replace("\r", "").translate(INVISIBLE).split("\n"))
    return "\n".join(ln for ln in lines if ln)


def details_text(source_fields):
    """The site's job-details box as 'key: value' lines ('' when there is nothing to show)."""
    lines = []
    for key, value in (source_fields or {}).items():
        if isinstance(value, list):
            value = ", ".join(str(v) for v in value)
        if value not in (None, ""):
            lines.append(f"{key}: {value}")
    return "\n".join(lines)


def build_user(posting, details, title=None):
    """The user message: optional 'Job title:' line, the posting, then the site's job-details block."""
    head = f"Job title: {title.strip()}\n\n" if title and title.strip() else ""
    return head + posting + ("\n\nJob details from the site:\n" + details if details else "")


def in_text(item, haystack):
    """Is item in the text? ASCII items must be whole words ("R" must not match "required", "Go" not "good");
    Arabic items match as plain substrings because prefixes like و/ال/ب attach to the word."""
    if item.isascii():
        # neighbours checked are Latin letters/digits only, so "والSQL" (Arabic prefix glued on) still matches
        return re.search(r"(?<![A-Za-z0-9_])" + re.escape(item) + r"(?![A-Za-z0-9_])", haystack) is not None
    return item in haystack


def skill_rule(item, source_text):
    """Name of the rule that drops this skill as noise, or None to keep it."""
    k = stop_key(item)
    for name, keys in RULE_KEYS.items():
        if k in keys:
            return name
    if k == "accounting":
        lines = [ln for ln in source_text.lower().split("\n") if "accounting" in ln]
        # no mention at all: keep it (the "not found in the posting" check deals with it)
        if lines and all(DEGREE_LINE.search(ln) for ln in lines):
            return "accounting_degree_only"
    return None


def filter_skills(items, source_text):
    """Split a skill list into (kept, [(item, rule), ...]). Shared by validate() and the report."""
    kept, dropped = [], []
    for item in items:
        rule = skill_rule(item, source_text)
        (dropped.append((item, rule)) if rule else kept.append(item))
    return kept, dropped


# Human languages are not skills: they go to jobs.languages. Whole item only (case-insensitive), so
# "teaching Arabic", "Arabic typography" or "Large Language Models" stay skills.
LANGUAGES = {squash(w) for w in (
    "English", "Arabic", "French", "German", "English language", "Arabic language", "Modern Standard Arabic",
    "Technical English", "Business English", "العربية", "اللغة العربية", "الإنجليزية", "الانجليزية",
    "اللغة الإنجليزية", "اللغة الانجليزية", "الإنجليزية التقنية", "الفرنسية", "Italian", "Spanish",
    "عربي", "انجليزي", "إنجليزي", "اللغه العربيه", "اللغه الانجليزيه")}
# Older rows hold whole sentences such as "Good command of English and Arabic languages". An item that names
# a language AND reads like a language requirement (command of, fluent, written/spoken, ...) is a language
# requirement too: it moves to languages as the plain language names ("English", "Arabic").
LANGUAGE_NAME = re.compile(r"\b(english|arabic|french|german|italian|spanish|russian|greek)\b", re.I)
LANGUAGE_NEED = re.compile(r"command|fluen|proficien|\blanguages?\b|written|spoken|\boral\b|verbal|speaker|"
                           r"\blevel\b|\bgood\b|\bstrong\b|excellent|\bbasics?\b|accents", re.I)


def language_names(item):
    """The language names in a language-requirement sentence, else [] (it stays a skill)."""
    if not LANGUAGE_NEED.search(item):
        return []
    return [m.capitalize() for m in dict.fromkeys(x.lower() for x in LANGUAGE_NAME.findall(item))]


def postprocess_skills(items, source_text):
    """The one place skills are cleaned after the model: returns (skills, languages, dropped) where dropped is
    [(item, rule)]. Languages are moved, not dropped; repeats (case-insensitive) are removed."""
    skills, languages, dropped, seen = [], [], [], set()
    for item in items:
        k = squash(item)
        if not k or k in seen:
            continue
        seen.add(k)
        names = [item.strip()] if k in LANGUAGES else language_names(item)
        if names:
            languages += [n for n in names if n.lower() not in {x.lower() for x in languages}]
            continue
        rule = skill_rule(item, source_text)
        (dropped.append((item, rule)) if rule else skills.append(item.strip()))
    return skills, languages, dropped


def validate(out, source_text):
    """Check the model's JSON. Returns (parsed, problems); parsed is the clean 5-field dict.
    source_text is the posting plus the job-details text: every skill/certification must appear in it."""
    if not isinstance(out, dict):
        return None, ["the reply must be a JSON object"]
    problems, parsed = [], {}

    for key in ("min_yoe", "max_yoe"):
        v = out.get(key)
        # bool is a subclass of int in Python, so True would pass isinstance(v, int) without this check
        if v is not None and (isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= MAX_YEARS):
            problems.append(f"{key} must be an integer 0-{MAX_YEARS} or null, got {v!r}")
        parsed[key] = v
    lo, hi = parsed["min_yoe"], parsed["max_yoe"]
    if isinstance(lo, int) and isinstance(hi, int) and lo > hi:
        problems.append(f"min_yoe {lo} is greater than max_yoe {hi}")

    edu = out.get("education_level")
    if edu is not None and edu not in LEVELS:
        problems.append(f"education_level must be one of {LEVELS} or null, got {edu!r}")
    parsed["education_level"] = edu

    haystack = squash(source_text)
    for key in ("certifications", "skills"):
        items = out.get(key)
        if not isinstance(items, list) or not all(isinstance(i, str) for i in items):
            problems.append(f"{key} must be a list of strings")
            continue
        clean, seen = [], set()
        for item in items:
            k = squash(item)
            if not k or k in seen:          # blank or repeated (case-insensitive): just drop it
                continue
            seen.add(k)
            clean.append(item.strip())
        if key == "skills":
            parsed["skills_raw"] = clean    # the model's list before the rules and the language move
            clean, languages, dropped = postprocess_skills(clean, source_text)
            for item, rule in dropped:
                log.info("dropping skill %r (%s)", item, rule)    # dropped, never a failure: a retry would cost money
            parsed["languages"] = languages
            checked = clean + languages     # a language must be in the text like any skill
        else:
            checked = clean
        absent = [i for i in checked if not in_text(squash(i), haystack)]
        if absent:
            problems.append(f"{key} not found in the posting or job details: {absent}")
        parsed[key] = clean
    return parsed, problems


def fill_years_from_box(parsed, source_fields):
    """If the model found no years at all, copy them from the site's box (Wuzzuf integer keys).
    Marks parsed["years_from_box"] = True so callers can count fills; save_job only writes named keys.
    shortcut: Forasna box is text, not parsed; parse it if Forasna rows show the same gap."""
    if parsed["min_yoe"] is not None or parsed["max_yoe"] is not None:
        return                                           # never override what the model extracted
    lo, hi = (source_fields or {}).get("experience_min"), (source_fields or {}).get("experience_max")
    if lo is None and hi is None:
        return
    # the box is scraped data: only plain ints in the same 0-MAX_YEARS range validate() allows
    if any(v is not None and (isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= MAX_YEARS)
           for v in (lo, hi)):
        return
    if lo is None:                                       # "up to N" means 0-N
        lo = 0
    if hi is not None and lo > hi:                       # sanity: keep min <= max
        return
    parsed["min_yoe"], parsed["max_yoe"], parsed["years_from_box"] = lo, hi, True
    log.info("years from site box: min %s, max %s", lo, hi)


def process(raw, source, call, source_fields=None, title=None):
    """Label one posting. Returns (parsed, status, problems). Never touches the database."""
    posting = clean_posting(raw)
    if len(posting) < MIN_POSTING_CHARS:
        return None, REVIEW_STATUS, ["posting too short"]

    system = build_system(source)
    details = details_text(source_fields)
    user = build_user(posting, details, title)
    # The title is deliberately NOT part of source_text: it is only a hint for picking a level, so a skill
    # that appears only in the title is not evidence.
    source_text = posting + "\n" + details         # what a skill/certification may be quoted from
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
            parsed, problems = validate(parse_json(reply), source_text)
        except Exception as e:                        # bad JSON is a problem with this answer,
            parsed, problems = None, [f"{type(e).__name__}: {e}"]   # never an "API error"

        if not problems:
            fill_years_from_box(parsed, source_fields)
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
JSON_COLS = {"skills", "skills_raw", "languages", "certifications"}   # the other old jsonb columns are left NULL for new rows

CLAIMED_STATUS = "extracting"
CLAIM_TIMEOUT_MINUTES = 30      # a claim older than this is a crashed run; its row goes back to the queue

# what an identical posting can inherit from an already extracted one
EXTRACTED_COLS = ["skills", "skills_raw", "languages", "min_yoe", "max_yoe", "education_level", "certifications", "model"]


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
            f"RETURNING {RAW_ID}, {RAW_DESC}, content_hash, source_fields, {', '.join(RAW_COPY)}")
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


def find_reusable(cur, content_hash, job_id, source, prompt_version, source_fields=None, title=None):
    """An original (not itself a reuse) extraction of the same text from the same source, made with the
    given prompt version, the same job-details box and the same raw title (the model sees all three). None when there isn't one, so a
    version bump re-extracts."""
    cur.execute(
        f"SELECT j.raw_job_id, {', '.join('j.' + c for c in EXTRACTED_COLS)} FROM {FINAL_TABLE} j "
        f"JOIN {RAW_TABLE} r ON r.{RAW_ID} = j.raw_job_id "
        "WHERE j.content_hash = %s AND j.source = %s AND j.prompt_version = %s "
        "AND r.source_fields IS NOT DISTINCT FROM %s::jsonb AND r.title IS NOT DISTINCT FROM %s "
        "AND j.duplicate_of IS NULL AND j.raw_job_id <> %s ORDER BY j.raw_job_id LIMIT 1",
        (content_hash, source, prompt_version, Json(source_fields) if source_fields else None, title, job_id))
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
    # purpose / responsibilities / qualifications / qual_flags / derived_version are old columns: not written
    _upsert_job(cur, {
        "raw_job_id": job_id,
        **copied,                                    # title, company, location, source, first_seen_at
        "skills": json.dumps(parsed["skills"], ensure_ascii=False),
        "skills_raw": json.dumps(parsed["skills_raw"], ensure_ascii=False),
        "languages": json.dumps(parsed["languages"], ensure_ascii=False),
        "min_yoe": parsed["min_yoe"],
        "max_yoe": parsed["max_yoe"],
        "education_level": parsed["education_level"],
        "certifications": json.dumps(parsed["certifications"], ensure_ascii=False),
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
        # a NULL stays SQL NULL (json.dumps(None) would store the JSON value null)
        values[col] = json.dumps(value, ensure_ascii=False) if col in JSON_COLS and value is not None else value
    values.update(prompt_version=prompt_version, content_hash=content_hash, duplicate_of=reusable["raw_job_id"])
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


def requeue_old(cur):
    """Put extracted target rows whose jobs row was made by an older prompt version back in the queue, so
    the next run re-extracts them (costs one LLM call each; the owner approves before this is run).
    save_job then overwrites their five fields; the old-design columns keep their values."""
    total = 0
    for source, prompt in PROMPTS.items():
        cur.execute(
            f"UPDATE {RAW_TABLE} SET {RAW_STATUS} = %s WHERE {RAW_STATUS} = %s AND source = %s AND is_target "
            f"AND {RAW_ID} IN (SELECT raw_job_id FROM jobs WHERE prompt_version IS DISTINCT FROM %s)",
            (READY_STATUS, "extracted", source, prompt.version))
        total += cur.rowcount
    return total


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


def extract_one(cur, job_id, desc, content_hash, copied, call, source_fields=None, raw_title=None):
    """Label one claimed posting and write the outcome. Returns (status, detail); the caller commits.
    status: reused | extracted | needs_review | error (an error releases the claim so a later run retries)."""
    source = copied["source"]
    version = get_prompt(source).version
    reusable = find_reusable(cur, content_hash, job_id, source, version, source_fields, raw_title) if content_hash else None
    if reusable:
        save_reused(cur, job_id, copied, reusable, version, content_hash)
        clear_failure(cur, job_id)
        set_raw_status(cur, job_id, DONE_STATUS)
        return "reused", reusable["raw_job_id"]

    parsed, status, problems = process(desc, source, call, source_fields, raw_title)
    if status == "error":
        release_claim(cur, job_id)
        return "error", problems[0]
    if status == DONE_STATUS:
        save_job(cur, job_id, copied, parsed, version, content_hash)
        clear_failure(cur, job_id)
        set_raw_status(cur, job_id, DONE_STATUS)
        return DONE_STATUS, "years_from_box" if parsed.get("years_from_box") else None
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

    counts, errors_in_a_row, seen, filled = Counter(), 0, set(), 0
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
            job_id, desc, content_hash, source_fields, *copied_values = row
            seen.add(job_id)
            copied = dict(zip(RAW_COPY.values(), copied_values))
            raw_title = copied["title"]              # as scraped: this is what the model sees
            copied["title"], copied["location"] = clean_fields(copied["source"], copied["title"], copied["location"])

            try:
                status, detail = extract_one(cur, job_id, desc, content_hash, copied, call, source_fields, raw_title)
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
            if detail == "years_from_box":           # kept out of counts until the end: it is not a status
                filled += 1
            log.info("%d/%d job %s: %s", sum(counts.values()), total, job_id, status)
    finally:                                         # also after Ctrl-C
        log_spend(cur, usage)
    cur.close()
    if filled:
        counts["years_from_box"] = filled
        log.info("years filled from the site box: %d rows", filled)
    return counts


def skill_filter_report(rows):
    """Dry run: what would the skill filter remove from stored skills? rows = (skills, description,
    source_fields) tuples. Returns {rule: {"items": n, "postings": n, "top": [(text, n), ...]}}."""
    items, postings, texts = Counter(), Counter(), {}
    for skills, description, source_fields in rows:
        source_text = clean_posting(description) + "\n" + details_text(source_fields)   # same as process()
        _, dropped = filter_skills(skills or [], source_text)
        for rule in {r for _, r in dropped}:
            postings[rule] += 1
        for item, rule in dropped:
            items[rule] += 1
            texts.setdefault(rule, Counter())[item] += 1
    return {rule: {"items": items[rule], "postings": postings[rule], "top": texts[rule].most_common(10)}
            for rule in items}


def print_skill_filter_report(conn):
    """Read-only: runs one SELECT over extracted target postings and prints the report."""
    cur = conn.cursor()
    cur.execute(f"SELECT j.skills, r.description, r.source_fields FROM jobs j JOIN {RAW_TABLE} r "
                f"ON r.{RAW_ID} = j.raw_job_id WHERE r.{RAW_STATUS} = 'extracted' AND r.is_target")
    rows = cur.fetchall()
    report = skill_filter_report(rows)
    print(f"{len(rows)} extracted target postings")
    for rule, r in sorted(report.items()):
        print(f"{rule}: {r['items']} items removed from {r['postings']} postings")
        print("   top:", ", ".join(f"{t} x{n}" for t, n in r["top"]))


def postprocess_stored(conn, dry_run=False):
    """Apply postprocess_skills() to every jobs row, with no LLM call. Per row: skills_raw is set to the
    current skills only if it is still NULL (so the original list is never overwritten), then skills and
    languages are recomputed from skills_raw. Idempotent; one transaction (rolled back on dry_run).
    Undo: UPDATE jobs SET skills = skills_raw   (languages can be set back to NULL the same way).
    Returns a Counter: examined, skills_changed, given_languages, updated, rule:<name>, moved_to_languages."""
    cur = conn.cursor()
    cur.execute(f"SELECT j.raw_job_id, j.skills, j.skills_raw, j.languages, r.description, r.source_fields "
                f"FROM {FINAL_TABLE} j JOIN {RAW_TABLE} r ON r.{RAW_ID} = j.raw_job_id ORDER BY j.raw_job_id")
    stats = Counter()
    for job_id, skills, skills_raw, languages, description, source_fields in cur.fetchall():
        stats["examined"] += 1
        base = skills_raw if skills_raw is not None else skills
        if base is None:
            continue
        # same source text as process(): posting plus the site's job-details box
        source_text = clean_posting(description) + "\n" + details_text(source_fields)
        new_skills, new_languages, dropped = postprocess_skills(base, source_text)
        for _, rule in dropped:
            stats["rule:" + rule] += 1
        stats["moved_to_languages"] += len(new_languages)
        stats["given_languages"] += bool(new_languages)
        stats["skills_changed"] += new_skills != skills
        if skills_raw is None or new_skills != skills or new_languages != languages:
            stats["updated"] += 1
            cur.execute(f"UPDATE {FINAL_TABLE} SET skills_raw = %s::jsonb, skills = %s::jsonb, languages = %s::jsonb "
                        f"WHERE raw_job_id = %s",
                        (json.dumps(base, ensure_ascii=False), json.dumps(new_skills, ensure_ascii=False),
                         json.dumps(new_languages, ensure_ascii=False), job_id))
    (conn.rollback if dry_run else conn.commit)()
    return stats


def print_postprocess_stats(stats, dry_run):
    print(("DRY RUN (nothing written)" if dry_run else "APPLIED") + ":")
    print(f"rows examined: {stats['examined']}")
    print(f"rows written (skills_raw set or values changed): {stats['updated']}")
    print(f"rows whose skills changed: {stats['skills_changed']}")
    print(f"rows given languages: {stats['given_languages']}")
    print(f"items moved to languages: {stats['moved_to_languages']}")
    for key in sorted(k for k in stats if k.startswith("rule:")):
        print(f"items removed by {key[5:]}: {stats[key]}")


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
    ap.add_argument("--requeue-old", action="store_true",
                    help="re-queue extracted target rows made by an older prompt version (re-extraction costs money)")
    ap.add_argument("--skill-filter-report", action="store_true",
                    help="dry run: count the stored skills the noise filter would remove (writes nothing)")
    ap.add_argument("--postprocess-stored", action="store_true",
                    help="apply the skill rules and language move to every stored jobs row (no LLM); add --dry-run to preview")
    ap.add_argument("--dry-run", action="store_true", help="with --postprocess-stored: write nothing")
    args = ap.parse_args()

    if args.postprocess_stored:
        print_postprocess_stats(postprocess_stored(get_connection(), args.dry_run), args.dry_run)
    elif args.skill_filter_report:
        print_skill_filter_report(get_connection())
    elif args.print_migration:
        print((Path(__file__).resolve().parent.parent / "database" / "schema.sql").read_text(encoding="utf-8"))
    else:
        connection = get_connection()
        if args.retry_review:
            cursor = connection.cursor()
            print(f"{requeue_review(cursor)} needs_review row(s) re-queued")
            connection.commit()
        if args.requeue_old:
            cursor = connection.cursor()
            print(f"{requeue_old(cursor)} old-prompt row(s) re-queued")
            connection.commit()
        print(dict(run(limit=args.limit, source=args.source, conn=connection, max_spend=args.max_spend)))
