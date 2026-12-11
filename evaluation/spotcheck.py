"""Hand spot-check: a random sample of extracted postings in a CSV, you fill `correct`, we compute accuracy.

    python -m evaluation spotcheck -n 50            # writes docs/spot_check.csv
    python -m evaluation spotcheck-score            # accuracy from the filled `correct` column
"""
import csv
import io
import random
import re
from collections import defaultdict
from pathlib import Path

from transformers.prompts import PROMPTS

DEFAULT_FILE = Path(__file__).resolve().parent.parent / "docs" / "spot_check.csv"
COLUMNS = ["raw_job_id", "source", "language", "url", "title", "company", "location", "min_yoe", "max_yoe",
           "education_level", "certifications", "skills", "site_experience", "site_education", "site_keywords",
           "raw_excerpt", "correct", "notes"]
EXCERPT_CHARS = 1500
YES, NO = {"y", "yes", "1", "✓", "✔"}, {"n", "no", "0", "x", "✗", "✘"}
_ARABIC = re.compile(r"[\u0600-\u06FF]")
_LETTER = re.compile(r"[^\W\d_]")


def detect_language(text):
    """'ar' if more than half of the letters are Arabic, else 'en' (mixed postings go by the majority)."""
    letters = _LETTER.findall(text or "")
    arabic = sum(1 for ch in letters if _ARABIC.match(ch))
    return "ar" if letters and arabic / len(letters) > 0.5 else "en"


def allocate(sizes, n):
    """Split n over groups in proportion to their size (largest remainder), at least 1 per group if n allows.
    sizes: {group: population}. Never gives a group more than it has."""
    total = sum(sizes.values())
    n = min(n, total)
    if not total:
        return {}
    exact = {g: n * s / total for g, s in sizes.items()}
    out = {g: int(x) for g, x in exact.items()}
    for g in sorted(exact, key=lambda g: exact[g] - out[g], reverse=True)[:n - sum(out.values())]:
        out[g] += 1
    if n >= len(sizes):                     # give empty-handed groups one, taken from the biggest allocation
        for g in [g for g in out if out[g] == 0]:
            donor = max(out, key=out.get)
            out[donor] -= 1
            out[g] = 1
    return out


def population(conn):
    """Extracted target postings, minus cross-source duplicates and reused labels (they repeat another row).
    Only rows made with the source's CURRENT prompt version, so a new draw never mixes in old-design rows."""
    cur = conn.cursor()
    cur.execute(
        "SELECT j.raw_job_id, j.source, r.url, j.title, j.company, j.location, j.min_yoe, j.max_yoe, "
        "j.education_level, j.certifications, j.skills, r.source_fields, r.description "
        "FROM jobs j JOIN raw_jobs r ON r.id = j.raw_job_id "
        "WHERE r.is_target AND r.parse_status = 'extracted' AND r.cross_source_dup_of IS NULL AND j.duplicate_of IS NULL "
        "AND (j.source, j.prompt_version) IN %s ORDER BY j.raw_job_id",
        (tuple((p.source, p.version) for p in PROMPTS.values()),))
    return cur.fetchall()


def _join(items, sep=" | "):
    return sep.join(str(i) for i in (items or []))


def site_fields(fields):
    """(experience, education, keywords) as text from the site's job-details box; '' when missing.
    Wuzzuf keeps experience_min/experience_max, Forasna keeps experience as text."""
    fields = fields or {}
    lo, hi = fields.get("experience_min"), fields.get("experience_max")
    if lo is not None and hi is not None:
        experience = f"{lo}-{hi}"
    elif hi is not None:
        experience = f"up to {hi}"
    elif lo is not None:
        experience = f"{lo}+"
    else:
        experience = fields.get("experience") or ""
    return experience, fields.get("education") or "", _join(fields.get("keywords"))


def make_row(rec):
    (raw_id, source, url, title, company, location, min_yoe, max_yoe, education, certs, skills,
     source_fields, description) = rec
    excerpt = re.sub(r"\s*\n\s*", " / ", (description or "").strip())[:EXCERPT_CHARS]
    experience, site_education, keywords = site_fields(source_fields)
    return {"raw_job_id": raw_id, "source": source, "language": detect_language(description), "url": url,
            "title": title, "company": company, "location": location, "min_yoe": min_yoe, "max_yoe": max_yoe,
            "education_level": education, "certifications": _join(certs), "skills": _join(skills),
            "site_experience": experience, "site_education": site_education, "site_keywords": keywords,
            "raw_excerpt": excerpt, "correct": "", "notes": ""}


def sample_rows(conn, n=50, seed=1, is_live=None):
    """n postings, proportional over (source, language). is_live(row) -> bool, if given, is asked for
    each candidate in random order and postings whose page is gone are skipped (the group then draws
    the next one), so the owner can check every row on the site."""
    groups = defaultdict(list)
    for rec in population(conn):
        row = make_row(rec)
        groups[(row["source"], row["language"])].append(row)
    rng = random.Random(seed)               # fixed seed: same data = same sample
    picked = []
    for g, k in sorted(allocate({g: len(v) for g, v in groups.items()}, n).items()):
        candidates = rng.sample(groups[g], len(groups[g]))      # the whole group, shuffled
        if is_live is None:
            picked += candidates[:k]
            continue
        taken = 0
        for row in candidates:
            if taken == k:
                break
            if is_live(row):
                picked.append(row)
                taken += 1
    return sorted(picked, key=lambda r: r["raw_job_id"])


def page_is_live(row):
    """Does the posting's page still show the job? One GET through the source's collector (its delay
    and headers). CIB: the page still has a description; Wuzzuf/Forasna: no redirect to another id and
    the JobPosting block is still there. A failed fetch counts as gone."""
    from data_collectors import forasna, taleo, wuzzuf
    from data_collectors.http import HttpError
    from data_collectors.registry import get_collector

    if row["source"] not in _COLLECTORS:
        _COLLECTORS[row["source"]] = get_collector(row["source"])
    collector = _COLLECTORS[row["source"]]
    try:
        resp = collector.http.request("GET", row["url"])
    except HttpError:
        return False
    if row["source"] == "cib":
        return taleo.parse_description(resp.text) is not None
    site = wuzzuf if row["source"] == "wuzzuf" else forasna
    return site.posting_id(resp.url) == site.posting_id(row["url"]) and site.find_job_posting(resp.text) is not None


_COLLECTORS = {}                           # one collector (and HTTP session) per source for a whole draw


def read_rows(path):
    """Read the CSV even after Excel re-saved it: UTF-8 or cp1256 (Arabic ANSI), ',' or ';' separated.
    Raises ValueError if there is no `correct` column."""
    rows = _read_dicts(path)
    if rows is None or "correct" not in rows[0]:
        raise ValueError(f"{path} has no `correct` column (was it re-saved with a different layout?)")
    return rows[1:]


def _read_dicts(path):
    """[fieldnames-as-dict, row, row, ...] (the first item is {name: None} for the header) -- see read_rows."""
    raw = Path(path).read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1256", errors="replace")
    header = text.splitlines()[0] if text else ""
    delimiter = ";" if header.count(";") > header.count(",") else ","
    reader = csv.DictReader(io.StringIO(text, newline=""), delimiter=delimiter)
    rows = list(reader)
    return [dict.fromkeys(reader.fieldnames or [])] + rows


def has_marks(path):
    """True if the file already holds any `correct` value (the owner's manual work). A file we cannot
    understand counts as having marks, so it is never overwritten by accident."""
    if not Path(path).exists():
        return False
    try:
        return any((r.get("correct") or "").strip() for r in read_rows(path))
    except ValueError:
        return True


def write_csv(rows, path, force=False):
    path = Path(path)
    if has_marks(path) and not force:
        raise FileExistsError(f"{path} already has `correct` values filled in; use --force to overwrite (or fix the file layout)")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as f:     # BOM so Excel shows Arabic correctly
        w = csv.DictWriter(f, fieldnames=COLUMNS)
        w.writeheader()
        w.writerows(rows)


def previous_ids(paths):
    """raw_job_ids (as text) found in earlier spot-check CSVs."""
    ids = {(r.get("raw_job_id") or "").strip() for p in paths for r in read_rows(p)}
    return ids - {""}                       # a blank id must not match blank ids in the new file


def score_file(path, previous_ids=None):
    """({group: (right, counted)} for 'all', each source and each source/language, unrecognised marks).
    Blank `correct` cells are ignored; other unrecognised values are only counted.
    previous_ids (a set of raw_job_id text) adds 'fresh' (not in it) and 'overlap' (in it) groups."""
    counts = defaultdict(lambda: [0, 0])
    unknown = 0
    for r in read_rows(path):
        mark = (r.get("correct") or "").strip().lower()
        if not mark:
            continue
        if mark not in YES | NO:
            unknown += 1
            continue
        keys = ["all", r["source"], f"{r['source']}/{r['language']}"]
        if previous_ids is not None:
            keys.append("overlap" if (r.get("raw_job_id") or "").strip() in previous_ids else "fresh")
        for key in keys:
            counts[key][0] += mark in YES
            counts[key][1] += 1
    return {k: tuple(v) for k, v in counts.items()}, unknown


def format_score(result):
    scores, unknown = result
    lines = [f"{k:<14} {r}/{c} = {r / c:.0%}"
             for k, (r, c) in sorted(scores.items(), key=lambda kv: (kv[0] != "all", kv[0]))]
    if not lines:
        lines = ["no rows with a filled `correct` value yet (use y/n; tick or x marks also work)"]
    if unknown:
        lines.append(f"{unknown} row(s) had a mark I did not recognise (use y/n/yes/no/1/0; tick or x marks also work) and were ignored")
    return "\n".join(lines)


# ───────── rerun: the CURRENT prompt on the postings you already marked (nothing is saved to jobs) ─────────
RERUN_FILE = DEFAULT_FILE.with_name("spot_check_rerun.csv")
DEFAULT_EXCLUDE = "45,47,87"        # CIB postings taken down: cannot be checked any more
RERUN_COLUMNS = ["raw_job_id", "source", "title", "correct", "notes",
                 "old_min_yoe", "old_max_yoe", "old_education", "old_certifications", "old_skills",
                 "new_status", "new_min_yoe", "new_max_yoe", "new_education", "new_certifications", "new_skills",
                 "problems", "site_experience", "site_education"]


def rerun_rows(conn, marked, call, max_spend, exclude=(), emit=None):
    """Re-extract each marked posting with the current prompt. Returns (output rows, counts, usage).
    Reads raw_jobs, writes only llm_usage (committed after each posting, so spent money is never lost).
    emit(row) is called as each row finishes, so the caller can save it to disk straight away."""
    from collections import Counter
    from transformers.extractor import (DONE_STATUS, MAX_CONSECUTIVE_ERRORS, log_spend, process, save_unsaved_usage,
                                        save_usage, spend_stop_reason, total_spent)
    cur = conn.cursor()
    usage, counts, out, errors_in_a_row = Counter(), Counter(), [], 0
    try:
        for m in marked:
            raw_id = int(m["raw_job_id"])
            if raw_id in exclude:
                continue
            reason = spend_stop_reason(usage["cost"], total_spent(cur), max_spend)
            if reason:                                  # checked before the next posting is sent
                print(f"stopping: {reason}")
                break
            found = None
            try:
                cur.execute("SELECT source, description, source_fields, title FROM raw_jobs WHERE id = %s", (raw_id,))
                found = cur.fetchone()
                if found:
                    parsed, status, problems = process(found[1], found[0], call, found[2], found[3])
                else:
                    parsed, status, problems = None, "error", ["raw_jobs row not found"]
                posting_usage = save_usage(cur, call, raw_id, m["source"])
                conn.commit()
            except BaseException as e:                  # incl. Ctrl-C: still save what was spent
                conn.rollback()                         # (save_unsaved_usage also calls release_claim: harmless,
                usage += save_unsaved_usage(conn, cur, call, raw_id, m["source"])   # this row is never claimed)
                if hasattr(call, "usages"):
                    call.usages.clear()
                if not isinstance(e, Exception):
                    raise
                parsed, status, problems = None, "error", [f"{type(e).__name__}: {e}"]
            else:
                usage += posting_usage
                if hasattr(call, "usages"):             # only after the commit succeeded
                    call.usages.clear()
            counts[status] += 1
            if parsed and parsed.get("years_from_box"):
                counts["years_from_box"] += 1           # extra count, shown with the other counts
            row = {"raw_job_id": m["raw_job_id"], "source": m["source"], "title": m["title"],
                   "correct": m.get("correct", ""), "notes": m.get("notes", ""),
                   "old_min_yoe": m.get("min_yoe", ""), "old_max_yoe": m.get("max_yoe", ""),
                   "old_education": m.get("education_level", ""), "old_certifications": m.get("certifications", ""),
                   "old_skills": m.get("skills", ""), "new_status": status, "problems": " ; ".join(problems)}
            if status == DONE_STATUS:
                row.update(new_min_yoe=parsed["min_yoe"], new_max_yoe=parsed["max_yoe"],
                           new_education=parsed["education_level"], new_certifications=_join(parsed["certifications"]),
                           new_skills=_join(parsed["skills"]))
            row["site_experience"], row["site_education"], _ = site_fields(found[2] if found else None)
            out.append(row)
            if emit:
                emit(row)
            errors_in_a_row = errors_in_a_row + 1 if status == "error" else 0
            if errors_in_a_row >= MAX_CONSECUTIVE_ERRORS:
                print("too many errors in a row, stopping (check key, balance, model name)")
                break
    finally:                                            # also after Ctrl-C
        conn.rollback()                                 # an aborted transaction must not hide the real error
        log_spend(cur, usage)
    return out, counts, usage


def open_rerun(path, force=False):
    """Open the output CSV and write its header. Done BEFORE any model call, so a locked or existing file
    fails before money is spent. Returns (file, writer); the caller closes the file."""
    path = Path(path)
    if path.exists() and not force:
        raise FileExistsError(f"{path} already exists; use --force to overwrite")
    f = path.open("w", encoding="utf-8-sig", newline="")
    w = csv.DictWriter(f, fieldnames=RERUN_COLUMNS, restval="")
    w.writeheader()
    f.flush()
    return f, w


# ───────── per-field accuracy (G2): two review files made from the marked CSV, then scored ─────────
SKILLS_FILE = DEFAULT_FILE.with_name("spot_check_round3_skills.csv")
FIELDS_FILE = DEFAULT_FILE.with_name("spot_check_round3_fields.csv")
SKILLS_COLUMNS = ["raw_job_id", "title", "skill", "is_skill", "missed_skills", "marker_note"]
FIELD_NAMES = ["min_yoe", "max_yoe", "education_level", "certifications"]
FIELDS_COLUMNS = ["raw_job_id", "title"] + FIELD_NAMES + [f"{n}_ok" for n in
                                                          ["min_yoe", "max_yoe", "education", "certifications"]]
TARGET = 0.90
# For these x rows the note is not parsed: the override REPLACES the quotes (5224/5453 name the bad items
# without quotes; in 4819 the quoted "cable testing" is a real skill, only bare "Testing" is bad).
NOTE_OVERRIDES = {"4819": ["Testing"],
                  "5224": ["Auth", "Functions", "Storage"],
                  "5453": ["Software", "hardware", "Installation", "Maintenance", "Network"]}
_QUOTED = re.compile(r'"([^"]+)"')


def non_skills(row):
    """Lower-cased items the marker called non-skills. Only x rows count: quotes in a tick row's note are
    not complaints. A quote like "a | b" or "a/b" names several items, so it is split on | and /
    (the whole quote is kept too, for real skills that contain a slash)."""
    if (row.get("correct") or "").strip().lower() not in NO:
        return set()
    raw_id = str(row["raw_job_id"]).strip()
    if raw_id in NOTE_OVERRIDES:
        return {x.lower() for x in NOTE_OVERRIDES[raw_id]}
    found = []
    for quote in _QUOTED.findall(row.get("notes") or ""):
        found += [quote] + re.split(r"[|/]", quote)
    return {x.strip().lower() for x in found if x.strip()}


def skill_rows(marked):
    """One row per (posting, skill), in the order the skills appear. A posting with no skills gets one
    empty-skill row, so the owner still has a place to write missed_skills."""
    out = []
    for r in marked:
        bad = non_skills(r)
        skills = [s.strip() for s in (r.get("skills") or "").split(" | ") if s.strip()] or [""]
        for i, skill in enumerate(skills):
            out.append({"raw_job_id": r["raw_job_id"], "title": r["title"], "skill": skill,
                        "is_skill": "" if not skill else int(skill.lower() not in bad),
                        "missed_skills": "",             # owner fills "A | B" on the first row
                        "marker_note": r.get("notes", "") if i == 0 else ""})
    return out


def field_rows(marked):
    return [{"raw_job_id": r["raw_job_id"], "title": r["title"], **{n: r[n] for n in FIELD_NAMES},
             "min_yoe_ok": 1, "max_yoe_ok": 1, "education_ok": 1, "certifications_ok": 1} for r in marked]


def _csv_text(rows, columns):
    buf = io.StringIO(newline="")
    w = csv.DictWriter(buf, fieldnames=columns)
    w.writeheader()
    w.writerows(rows)
    return buf.getvalue()


def write_review_files(marked, skills_path=SKILLS_FILE, fields_path=FIELDS_FILE, force=False):
    """Write both files. A file that already exists with different content (the owner's edits) is
    never overwritten without force; identical content is rewritten harmlessly."""
    todo = [(Path(skills_path), _csv_text(skill_rows(marked), SKILLS_COLUMNS)),
            (Path(fields_path), _csv_text(field_rows(marked), FIELDS_COLUMNS))]
    for path, text in todo:                     # check both first, so we never write just one
        if path.exists() and not force and path.read_text(encoding="utf-8-sig") .splitlines() != text.splitlines():   # line ends differ on Windows
            raise FileExistsError(f"{path} already exists and differs; use --force to overwrite")
    for path, text in todo:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8-sig", newline="") as f:     # BOM so Excel shows Arabic
            f.write(text)


def score_fields(fields_path, skills_path, current=None):
    """{field: (ok, rows)} for the four exact fields, plus 'precision' (real, listed) and
    'recall' (real extracted, real extracted + missed). current ({raw_job_id: set of lower-case skills now
    stored}) scores only the items post-processing kept; None scores every item as marked. A posting
    with no jobs row counts all its items as removed."""
    out = {}
    fields = _read_dicts(fields_path)[1:]
    for name, col in zip(FIELD_NAMES, ["min_yoe_ok", "max_yoe_ok", "education_ok", "certifications_ok"]):
        out[name] = (sum((r[col] or "").strip() == "1" for r in fields), len(fields))
    listed = real = missed = 0
    for r in _read_dicts(skills_path)[1:]:
        kept = current is None or (r["skill"] or "").strip().lower() in current.get(r["raw_job_id"], set())
        if (r["skill"] or "").strip() and not kept and (r["is_skill"] or "").strip() == "1" \
                and not is_language(r["skill"]):
            missed += 1              # a real skill post-processing removed is a recall loss (languages are not skills)
        if (r["skill"] or "").strip() and kept:
            listed += 1
            real += (r["is_skill"] or "").strip() == "1"
        missed += len([m for m in (r.get("missed_skills") or "").split("|") if m.strip()])
    out["skills precision"] = (real, listed)
    out["skills recall"] = (real, real + missed)
    return out


def is_language(item):
    """True if post-processing moves this item to jobs.languages (owner: languages are not skills)."""
    from transformers.extractor import LANGUAGES, language_names, squash
    return squash(item) in LANGUAGES or bool(language_names(item))


def current_skills(conn, ids):
    """{raw_job_id (str): set of lower-case skills in jobs.skills now} for the given rows."""
    with conn.cursor() as cur:
        cur.execute("SELECT raw_job_id, skills FROM jobs WHERE raw_job_id = ANY(%s)", ([int(i) for i in ids],))
        return {str(i): {x.strip().lower() for x in sk or []} for i, sk in cur.fetchall()}


def format_fields(scores):
    lines = []
    for name, (n, d) in scores.items():
        pct = n / d if d else 0
        verdict = "" if name == "skills recall" else ("  PASS" if pct >= TARGET else "  FAIL")   # recall: no target
        lines.append(f"{name:<18} {n}/{d} = {pct:.1%}{verdict}")
    return "\n".join(lines)
