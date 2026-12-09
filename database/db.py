import logging
from collections import Counter, defaultdict

from psycopg2.extras import Json

from data_collectors.base import COMPLETE, FAILED, PARTIAL
from database.hashing import content_hash

log = logging.getLogger(__name__)

INSERTED, UNCHANGED, CHANGED = "inserted", "unchanged", "changed"

INSERT_SQL = (
    "INSERT INTO raw_jobs (source, external_id, title, company, location, description_raw, description, "
    "url, parse_status, extract_status, date_posted, content_hash, category, source_fields) "
    "VALUES (%(source)s, %(external_id)s, %(title)s, %(company)s, %(location)s, %(description_raw)s, "
    "%(description)s, %(url)s, %(parse_status)s, %(extract_status)s, %(date_posted)s, %(content_hash)s, "
    "%(category)s, %(source_fields)s) "
    "ON CONFLICT (source, external_id) DO NOTHING"
)

# The posting text changed (or an earlier broken fetch is now fixed): store it and queue it for extraction.
CHANGE_SQL = (
    "UPDATE raw_jobs SET title = %(title)s, company = %(company)s, location = %(location)s, url = %(url)s, "
    "description_raw = %(description_raw)s, description = %(description)s, content_hash = %(content_hash)s, "
    "category = COALESCE(%(category)s, category), source_fields = COALESCE(%(source_fields)s, source_fields), "
    "parse_status = %(parse_status)s, last_seen_at = now() "
    "WHERE id = %(id)s"
)

# Nothing to re-extract: just record that we saw the posting again (and learn its hash / category if it
# had none, so rows collected before categories existed get them on the next collect).
TOUCH_SQL = (
    "UPDATE raw_jobs SET last_seen_at = now(), content_hash = COALESCE(content_hash, %(content_hash)s), "
    "category = COALESCE(%(category)s, category), source_fields = COALESCE(%(source_fields)s, source_fields) "
    "WHERE id = %(id)s"
)


def decide(existing, new_hash, new_status):
    """What to do with a freshly collected job. `existing` is None or (id, content_hash, parse_status).

    - unknown posting -> insert it, whatever its status
    - this fetch did not give a usable description -> never overwrite what we already have
    - an earlier failed/partial row that now has a description -> changed (recovered)
    - same text as before (or never hashed) -> unchanged, so nothing is re-extracted
    - different text -> changed, so it is extracted once more
    """
    if existing is None:
        return INSERTED
    _, old_hash, old_status = existing
    if new_status != COMPLETE or new_hash is None:
        return UNCHANGED
    if old_status in (PARTIAL, FAILED):
        return CHANGED
    if old_hash is None or old_hash == new_hash:
        return UNCHANGED
    return CHANGED


def _as_dict(job):
    return job.to_dict() if hasattr(job, "to_dict") else dict(job)


def upsert_raw_jobs(conn, jobs):
    """Insert new postings and refresh known ones. Idempotent: running the same batch twice
    changes nothing the second time except last_seen_at. Does not commit; the caller does.

    Returns a Counter with the keys inserted / unchanged / changed.
    """
    batch = {}
    for job in jobs:                                   # one entry per posting; the last copy wins
        d = _as_dict(job)
        d["content_hash"] = content_hash(d.get("description"))
        d.setdefault("category", None)                 # plain dicts (and older callers) may not have it
        # jsonb needs the dict wrapped; None stays NULL, so COALESCE keeps a stored box when a fetch had none
        d["source_fields"] = Json(d["source_fields"]) if d.get("source_fields") is not None else None
        batch[(d["source"], d["external_id"])] = d

    cur = conn.cursor()
    by_source = defaultdict(list)
    for source, external_id in batch:
        by_source[source].append(external_id)
    existing = {}
    for source, ids in by_source.items():
        cur.execute("SELECT external_id, id, content_hash, parse_status FROM raw_jobs "
                    "WHERE source = %s AND external_id = ANY(%s)", (source, ids))
        for external_id, row_id, old_hash, status in cur.fetchall():
            existing[(source, external_id)] = (row_id, old_hash, status)

    counts = Counter({INSERTED: 0, UNCHANGED: 0, CHANGED: 0})
    for key, d in batch.items():
        found = existing.get(key)
        action = decide(found, d["content_hash"], d["parse_status"])
        if action == INSERTED:
            cur.execute(INSERT_SQL, d)
        elif action == CHANGED:
            cur.execute(CHANGE_SQL, {**d, "id": found[0], "parse_status": COMPLETE})
        else:
            cur.execute(TOUCH_SQL, {"id": found[0], "content_hash": d["content_hash"], "category": d["category"],
                                    "source_fields": d["source_fields"]})
        counts[action] += 1
    cur.close()
    log.info("raw_jobs upsert: %s", dict(counts))
    return counts
