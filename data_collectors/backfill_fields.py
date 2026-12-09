"""Fill raw_jobs.source_fields (the site's job-details box) for target postings collected before we kept it.

The stored pages only hold the JSON-LD, so each posting is fetched again through its collector (same polite
delay, one request at a time). ONLY source_fields is written: nothing is re-queued, no hash changes.
Re-running skips rows that already have the box.

    python -m data_collectors.backfill_fields [--source wuzzuf|forasna] [--limit N] [--dry-run]
"""
import argparse
import logging
from collections import Counter

from psycopg2.extras import Json

from data_collectors.http import HttpError
from data_collectors.registry import get_collector

log = logging.getLogger(__name__)

SOURCES = ("wuzzuf", "forasna")
COMMIT_EVERY = 25


def backfill(conn, collector, limit=None, dry_run=False):
    """Returns a Counter: filled / empty (page has no box) / closed (gone or redirected) / failed."""
    cur = conn.cursor()
    cur.execute("SELECT id, external_id, url FROM raw_jobs WHERE source = %s AND is_target "
                "AND source_fields IS NULL ORDER BY id" + (" LIMIT %s" if limit else ""),
                (collector.source, limit) if limit else (collector.source,))
    rows = cur.fetchall()
    counts = Counter()
    if dry_run:
        counts["to_fetch"] = len(rows)
        return counts
    for n, (row_id, job_id, url) in enumerate(rows, 1):
        # The cached file has no box, so it would just be served again: move it aside, fetch fresh, and put
        # it back if the fetch gives nothing (so a closed posting does not lose its cached copy).
        # Renamed, not deleted, so even a killed run leaves the old copy on disk (as .bak).
        cache = collector._cache_file(job_id)
        backup = cache.with_suffix(".bak")
        if cache.exists():
            cache.replace(backup)
        raw, fetched = None, False
        try:
            raw = collector.fetch_posting(job_id, url)
            fetched = True
        except HttpError as e:
            log.error("%s: could not fetch %s: %s", collector.source, job_id, e)
        finally:                                    # also on Ctrl-C or an unexpected error
            if backup.exists():
                if raw is None:
                    backup.replace(cache)
                else:
                    backup.unlink()
        fields = collector.build_job(job_id, url, raw, fetched).source_fields
        if not fetched:
            counts["failed"] += 1
        elif raw is None:
            counts["closed"] += 1
        elif fields is None:
            counts["empty"] += 1
        else:
            cur.execute("UPDATE raw_jobs SET source_fields = %s WHERE id = %s", (Json(fields), row_id))
            counts["filled"] += 1
        if n % COMMIT_EVERY == 0:
            conn.commit()
            log.info("%s: %d/%d done %s", collector.source, n, len(rows), dict(counts))
    conn.commit()
    return counts


if __name__ == "__main__":
    from database.connection import get_connection

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--source", choices=SOURCES, help="only this source (default: both)")
    ap.add_argument("--limit", type=int, help="at most N rows per source")
    ap.add_argument("--dry-run", action="store_true", help="count the rows that would be fetched, fetch nothing")
    args = ap.parse_args()
    connection = get_connection()
    for name in [args.source] if args.source else SOURCES:
        print(name, dict(backfill(connection, get_collector(name), args.limit, args.dry_run)))
