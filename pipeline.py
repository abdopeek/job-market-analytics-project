"""Run the pipeline.

    python -m pipeline all                       # collect every source, then extract
    python -m pipeline collect --source cib      # only scrape CIB into raw_jobs
    python -m pipeline extract --limit 20        # only label the next 20 queued postings with the LLM

Both stages are idempotent: collecting twice inserts nothing new, extracting twice makes no new model calls.
"""
import argparse
import logging
import sys
from collections import Counter
from pathlib import Path

from data_collectors.registry import SOURCES, get_collector
from database.connection import get_connection
from database.db import upsert_raw_jobs
from database.dedup import compute_dedup

log = logging.getLogger("pipeline")
LOG_FILE = Path(__file__).resolve().parent / "logs" / "pipeline.log"


def setup_logging():
    LOG_FILE.parent.mkdir(exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S")
    handlers = [logging.StreamHandler(sys.stdout), logging.FileHandler(LOG_FILE, encoding="utf-8")]
    for h in handlers:
        h.setFormatter(fmt)
    logging.basicConfig(level=logging.INFO, handlers=handlers, force=True)
    logging.getLogger("httpx").setLevel(logging.WARNING)       # one "HTTP Request" line per LLM call is noise


SAVE_EVERY = 25   # postings per upsert + commit, so a long crawl shows progress and an interruption keeps its work


def collect_source(conn, collector, limit=None):
    """Scrape one source into raw_jobs. Returns {'inserted', 'unchanged', 'changed', 'fetched_complete', ...}.

    Saves and commits every SAVE_EVERY postings instead of once at the end: a full Wuzzuf crawl takes
    hours, and stopping it halfway should not throw away what was already fetched.
    """
    counts, statuses, batch, done = Counter(), Counter(), [], 0

    def save():
        counts.update(upsert_raw_jobs(conn, batch))
        conn.commit()
        batch.clear()
        log.info("%s: %d postings saved so far", collector.source, done)

    for job in collector.collect(limit=limit):
        batch.append(job)
        statuses[job.parse_status] += 1
        done += 1
        if len(batch) >= SAVE_EVERY:
            save()
    if batch:
        save()
    summary = {**{k: counts[k] for k in ("inserted", "unchanged", "changed")},
               **{f"fetched_{k}": v for k, v in statuses.items()}}
    log.info("%s: %d postings collected, %s", collector.source, done, summary)
    return summary


def extract_stage(conn, source=None, limit=None, call=None, max_spend=None):
    from transformers import extractor
    counts = extractor.run(limit=limit, source=source, conn=conn, call=call,
                           max_spend=extractor.RUN_SPEND_CAP if max_spend is None else max_spend)
    log.info("extraction: %s", dict(counts))
    return counts


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("stage", choices=["collect", "extract", "all"])
    ap.add_argument("--source", choices=sorted(SOURCES), help="only this source (default: all)")
    ap.add_argument("--limit", type=int, help="collect: first N listings; extract: N postings")
    ap.add_argument("--max-spend", type=float, help="extract: stop after this many USD (default: extractor.RUN_SPEND_CAP)")
    args = ap.parse_args(argv)

    setup_logging()
    conn = get_connection()
    failed = False

    if args.stage in ("collect", "all"):
        for name in [args.source] if args.source else sorted(SOURCES):
            try:
                collect_source(conn, get_collector(name), limit=args.limit if args.stage == "collect" else None)
            except Exception:
                conn.rollback()
                log.exception("collecting %s failed", name)
                failed = True
        # after every source is in, mark jobs that appear on more than one board
        try:
            log.info("cross-source dedup: %d rows updated", compute_dedup(conn))
            conn.commit()
        except Exception:
            conn.rollback()
            log.exception("dedup failed")
            failed = True

    if args.stage in ("extract", "all"):
        counts = extract_stage(conn, source=args.source, limit=args.limit if args.stage == "extract" else None,
                              max_spend=args.max_spend)
        failed = failed or counts.get("error", 0) > 0

    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
