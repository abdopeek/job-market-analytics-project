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
YES, NO = {"y", "yes", "1"}, {"n", "no", "0"}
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


def sample_rows(conn, n=50, seed=1):
    groups = defaultdict(list)
    for rec in population(conn):
        row = make_row(rec)
        groups[(row["source"], row["language"])].append(row)
    rng = random.Random(seed)               # fixed seed: same data = same sample
    picked = []
    for g, k in sorted(allocate({g: len(v) for g, v in groups.items()}, n).items()):
        picked += rng.sample(groups[g], k)
    return sorted(picked, key=lambda r: r["raw_job_id"])


def read_rows(path):
    """Read the CSV even after Excel re-saved it: UTF-8 or cp1256 (Arabic ANSI), ',' or ';' separated.
    Raises ValueError if there is no `correct` column."""
    raw = Path(path).read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1256", errors="replace")
    header = text.splitlines()[0] if text else ""
    delimiter = ";" if header.count(";") > header.count(",") else ","
    reader = csv.DictReader(io.StringIO(text, newline=""), delimiter=delimiter)
    if "correct" not in (reader.fieldnames or []):
        raise ValueError(f"{path} has no `correct` column (was it re-saved with a different layout?)")
    return list(reader)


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


def score_file(path):
    """({group: (right, counted)} for 'all', each source and each source/language, unrecognised marks).
    Blank `correct` cells are ignored; other unrecognised values are only counted."""
    counts = defaultdict(lambda: [0, 0])
    unknown = 0
    for r in read_rows(path):
        mark = (r.get("correct") or "").strip().lower()
        if not mark:
            continue
        if mark not in YES | NO:
            unknown += 1
            continue
        for key in ("all", r["source"], f"{r['source']}/{r['language']}"):
            counts[key][0] += mark in YES
            counts[key][1] += 1
    return {k: tuple(v) for k, v in counts.items()}, unknown


def format_score(result):
    scores, unknown = result
    lines = [f"{k:<14} {r}/{c} = {r / c:.0%}"
             for k, (r, c) in sorted(scores.items(), key=lambda kv: (kv[0] != "all", kv[0]))]
    if not lines:
        lines = ["no rows with a filled `correct` value yet (use y/n)"]
    if unknown:
        lines.append(f"{unknown} row(s) had a mark I did not recognise (use y/n/yes/no/1/0) and were ignored")
    return "\n".join(lines)
