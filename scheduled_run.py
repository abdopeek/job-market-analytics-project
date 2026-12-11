"""One unattended run: collect all sources -> extract -> refresh analytics views -> snapshot this month.

    python -m scheduled_run [--max-spend 0.25]

Safe to repeat: collecting and extracting are idempotent (already-extracted postings are never re-sent
to the LLM), and the snapshot replaces only the current month. The LLM spend of one run is capped by
--max-spend (USD). Exit code 0 = everything worked, 1 = some step failed (the others still ran).
"""
import argparse
import logging
import sys
from datetime import date

import pipeline
from analytics.setup import apply_views
from analytics.snapshot import DEFAULT_OUT, take_snapshot
from database.connection import get_connection

log = logging.getLogger("scheduled_run")
DEFAULT_MAX_SPEND = 0.25   # USD of DeepSeek per scheduled run


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--max-spend", type=float, default=DEFAULT_MAX_SPEND, help="max LLM USD for this run")
    args = ap.parse_args(argv)

    pipeline.setup_logging()   # console + logs/pipeline.log, same as the pipeline
    failed = False

    # Step 1: collect + extract. pipeline.main already lets one source fail without stopping the rest
    # and returns 1 if anything failed.
    try:
        failed = pipeline.main(["all", "--max-spend", str(args.max_spend)]) != 0
    except Exception:
        log.exception("collect/extract crashed")
        failed = True

    # Step 2: analytics. Runs even if step 1 failed: the data already in the DB is still worth freezing.
    try:
        # A crash mid-pipeline can leave the shared connection in an aborted transaction; clear it.
        try:
            get_connection().rollback()
        except Exception:
            pass
        conn = get_connection()
        apply_views(conn)
        month = date.today().strftime("%Y-%m")
        counts = take_snapshot(conn, month)   # also writes the CSVs
        conn.commit()
        log.info("snapshot %s: %s -> %s", month, counts, DEFAULT_OUT / month)
    except Exception:
        log.exception("analytics snapshot failed")
        failed = True

    log.info("scheduled run %s", "FINISHED WITH ERRORS" if failed else "finished OK")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
