"""Measure how well extraction works.

    python -m evaluation report [--source cib] [--json]      # health: success rates, coverage, failure reasons
    python -m evaluation sample --source cib [-n 20]         # add postings to the gold set for you to verify
    python -m evaluation score  --source cib [--rerun]       # accuracy against the verified gold postings
"""
import argparse
import json
import sys

from evaluation import gold, metrics, scoring


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", required=True)

    r = sub.add_parser("report", help="pipeline health from the database")
    r.add_argument("--source")
    r.add_argument("--json", action="store_true", help="machine-readable output")

    s = sub.add_parser("sample", help="add unverified postings to the gold file")
    s.add_argument("--source", required=True)
    s.add_argument("-n", type=int, default=20)
    s.add_argument("--seed", default="1", help="same seed + same data = same sample")

    c = sub.add_parser("score", help="accuracy against verified gold postings")
    c.add_argument("--source", required=True)
    c.add_argument("--rerun", action="store_true",
                   help="re-extract the gold postings with the CURRENT prompt (1 model call each, nothing is saved)")
    c.add_argument("--show-errors", type=int, default=5, metavar="N", help="show the N worst postings")

    args = ap.parse_args(argv)
    from database.connection import get_connection
    conn = get_connection()

    if args.command == "report":
        report = metrics.health(conn, args.source)
        print(json.dumps(report, indent=2, default=str, ensure_ascii=False) if args.json
              else metrics.format_health(report))
        return 0

    if args.command == "sample":
        added, total = gold.export_sample(conn, args.source, n=args.n, seed=args.seed)
        path = gold.gold_path(args.source)
        print(f"added {added} posting(s); {total} in {path}\n"
              "Open the file, check each posting's \"expected\" against its \"posting\" text, correct anything wrong,\n"
              "then set \"verified\": true. Unverified postings are never scored.")
        return 0

    records = gold.verified_only(gold.load_gold(args.source))
    if not records:
        print(f"no verified postings in {gold.gold_path(args.source)}: run `sample`, check the answers, "
              "set \"verified\": true")
        return 1
    if args.rerun:
        from transformers.extractor import log_spend, make_llm, save_usage
        import logging
        logging.basicConfig(level=logging.INFO, format="%(message)s")   # so the spend summary shows
        call = make_llm()
        try:
            predictions = gold.predict_rerun(records, args.source, call)
        finally:        # these calls cost money even if the rerun stopped half way
            cur = conn.cursor()
            usage = save_usage(cur, call, None, args.source)
            conn.commit()
            log_spend(cur, usage)
        print(f"re-extracted {len(records)} gold posting(s) with the current prompt (nothing saved)\n")
    else:
        predictions = gold.predict_stored(conn, args.source, [x["external_id"] for x in records])
    report, details, missing = gold.evaluate(args.source, predictions, records)
    print(scoring.format_scores(report))
    if missing:
        print(f"\n{missing} gold posting(s) have no extraction (counted as all missed)")
    errors = gold.format_errors(details, args.show_errors)
    if errors:
        print("\nworst postings:\n" + errors)
    return 0


if __name__ == "__main__":
    sys.exit(main())
