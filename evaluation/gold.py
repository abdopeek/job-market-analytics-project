"""The gold set: postings whose correct extraction a human has checked.

Stored as evaluation/gold/<source>.json, a list of records:
  {"verified": false, "external_id": "...", "title": "...", "notes": "",
   "expected": {skills, certifications, min_yoe, max_yoe, education_level},
   "posting": "<the cleaned posting text the model saw>"}

`sample` pre-fills "expected" with what the pipeline extracted, to save typing. That is NOT an answer key
yet: fix whatever is wrong, then set "verified": true. Only verified records are ever scored, otherwise the
model would be graded against itself.
"""
import json
from pathlib import Path

from evaluation import scoring
from evaluation.scoring import aggregate, score_record

GOLD_DIR = Path(__file__).resolve().parent / "gold"
FIELDS = ["skills", "certifications", "min_yoe", "max_yoe", "education_level"]


def gold_path(source):
    return GOLD_DIR / f"{source}.json"


def load_gold(source):
    path = gold_path(source)
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else []


def save_gold(source, records):
    GOLD_DIR.mkdir(exist_ok=True)
    gold_path(source).write_text(json.dumps(records, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def verified_only(records):
    return [r for r in records if r.get("verified") is True]


def _record_from_job(skills, certifications, min_yoe, max_yoe, education):
    return {"skills": list(skills or []), "certifications": list(certifications or []),
            "min_yoe": min_yoe, "max_yoe": max_yoe, "education_level": education}


def export_sample(conn, source, n=20, seed="1"):
    """Add up to n not-yet-sampled postings (originals only, so identical texts aren't repeated) to the gold
    file, pre-filled from the stored extraction and marked unverified. Returns (added, total_in_file)."""
    records = load_gold(source)
    have = [r["external_id"] for r in records]
    cur = conn.cursor()
    cur.execute(
        "SELECT r.external_id, r.title, r.description, j.skills, j.certifications, "
        "j.min_yoe, j.max_yoe, j.education_level FROM jobs j JOIN raw_jobs r ON r.id = j.raw_job_id "
        "WHERE j.source = %s AND j.duplicate_of IS NULL AND r.external_id <> ALL(%s) "
        "ORDER BY md5(r.external_id || %s) LIMIT %s", (source, have, str(seed), n))
    added = 0
    for external_id, title, posting, *extracted in cur.fetchall():
        records.append({"verified": False, "external_id": external_id, "title": title, "notes": "",
                        "expected": _record_from_job(*extracted), "posting": posting})
        added += 1
    cur.close()
    save_gold(source, records)
    return added, len(records)


def predict_stored(conn, source, external_ids):
    """What the pipeline stored in jobs for these postings ({} entry missing = nothing extracted)."""
    cur = conn.cursor()
    cur.execute(
        "SELECT r.external_id, j.skills, j.certifications, j.min_yoe, "
        "j.max_yoe, j.education_level FROM jobs j JOIN raw_jobs r ON r.id = j.raw_job_id "
        "WHERE j.source = %s AND r.external_id = ANY(%s)", (source, list(external_ids)))
    out = {row[0]: _record_from_job(*row[1:]) for row in cur.fetchall()}
    cur.close()
    return out


def predict_rerun(records, source, call):
    """Run the CURRENT prompt on the gold postings without touching the database, so a prompt change can
    be measured before it replaces any stored data. Costs one model call per posting.
    (Gold records don't keep the site's job-details box, so the model sees the posting text and the title only.)"""
    from transformers.extractor import DONE_STATUS, process

    out = {}
    for rec in records:
        parsed, status, _ = process(rec["posting"], source, call, title=rec.get("title"))
        if status == DONE_STATUS:
            out[rec["external_id"]] = _record_from_job(
                parsed["skills"], parsed["certifications"], parsed["min_yoe"], parsed["max_yoe"],
                parsed["education_level"])
    return out


def evaluate(source, predictions, records=None):
    """Score predictions ({external_id: record}) against the verified gold postings.
    Returns (aggregate report, per-posting details, number of gold postings with no prediction)."""
    gold = verified_only(load_gold(source) if records is None else records)
    details, missing = [], 0
    for rec in gold:
        pred = predictions.get(rec["external_id"])
        if pred is None:
            missing += 1
            pred = {}                       # nothing extracted: every expected item counts as missed
        details.append((rec["external_id"], rec.get("title"), score_record(pred, rec["expected"])))
    return aggregate([d[2] for d in details]), details, missing


def format_errors(details, limit=5):
    bad = [d for d in details if not d[2]["perfect"]]
    bad.sort(key=lambda d: -sum(d[2][f]["fp"] + d[2][f]["fn"] for f in scoring.LIST_FIELDS))
    lines = []
    for external_id, title, s in bad[:limit]:
        lines.append(f"-- {external_id} {title}")
        for field in scoring.LIST_FIELDS:
            for item in s[field]["missing"]:
                lines.append(f"   {field}: MISSING {item[:110]}")
            for item in s[field]["extra"]:
                lines.append(f"   {field}: EXTRA   {item[:110]}")
        for field in scoring.EXACT_FIELDS:
            if not s[field]["ok"]:
                lines.append(f"   {field}: got {s[field]['pred']!r}, expected {s[field]['gold']!r}")
    return "\n".join(lines)
