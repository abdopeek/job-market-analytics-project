"""Re-derive description and content_hash from the raw pages already stored in raw_jobs.

Use it after a parser improvement, or to fill content_hash on rows saved before hashing existed.
No network and no LLM calls. Status rules:
  partial       + description now found          -> complete   (recovered)
  needs_review  + description text changed       -> complete   (the model gets a fresh try on better text)
  everything else (complete, extracted, ...)     -> status untouched, so nothing is sent to the LLM again

    python -m data_collectors.reparse [--source cib] [--dry-run]
"""
import argparse
import logging
from collections import Counter

from data_collectors.base import COMPLETE, PARTIAL
from data_collectors.registry import SOURCES, get_collector
from database.hashing import content_hash

log = logging.getLogger(__name__)

REVIEW_STATUS = "needs_review"


def new_status(status, old_description, new_description):
    if status == PARTIAL:
        return COMPLETE
    if status == REVIEW_STATUS and new_description != old_description:
        return COMPLETE
    return status


def reparse(conn, source=None, dry_run=False):
    """Returns a Counter: updated / requeued / unchanged / unparsed / unknown_source."""
    cur = conn.cursor()
    sql = ("SELECT id, source, description, content_hash, parse_status, description_raw "
           "FROM raw_jobs WHERE description_raw IS NOT NULL")
    params = []
    if source:
        sql += " AND source = %s"
        params.append(source)
    cur.execute(sql + " ORDER BY id", params)
    rows = cur.fetchall()

    parsers, counts = {}, Counter()
    for row_id, src, old_desc, old_hash, status, raw in rows:
        if src not in parsers:
            parsers[src] = get_collector(src).parse_page if src in SOURCES else None
        if parsers[src] is None:
            counts["unknown_source"] += 1
            continue
        desc = parsers[src](raw)
        if desc is None:
            counts["unparsed"] += 1
            continue
        h = content_hash(desc)
        status_after = new_status(status, old_desc, desc)
        if (desc, h, status_after) == (old_desc, old_hash, status):
            counts["unchanged"] += 1
            continue
        counts["updated"] += 1
        if status_after != status:
            counts["requeued"] += 1
        if not dry_run:
            cur.execute("UPDATE raw_jobs SET description = %s, content_hash = %s, parse_status = %s "
                        "WHERE id = %s", (desc, h, status_after, row_id))
    cur.close()
    return counts


if __name__ == "__main__":
    from database.connection import get_connection

    logging.basicConfig(level=logging.INFO, format="%(message)s")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--source", help="only this source, e.g. cib")
    ap.add_argument("--dry-run", action="store_true", help="count what would change, write nothing")
    args = ap.parse_args()
    connection = get_connection()
    result = reparse(connection, source=args.source, dry_run=args.dry_run)
    if args.dry_run:
        connection.rollback()
    else:
        connection.commit()
    print(("dry run: " if args.dry_run else "") + str(dict(result)))
