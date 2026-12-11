"""Measure how well extraction works.

    python -m evaluation report [--source cib] [--json]      # health: success rates, coverage, failure reasons
    python -m evaluation sample --source cib [-n 20]         # add postings to the gold set for you to verify
    python -m evaluation score  --source cib [--rerun]       # accuracy against the verified gold postings
    python -m evaluation spotcheck [-n 50] [--force]         # random postings to docs/spot_check.csv for hand checking
    python -m evaluation spotcheck-score [--file F] [--previous A.csv,B.csv]  # accuracy from the filled `correct` column
    python -m evaluation spotcheck-fields-files [--force]     # per-field review CSVs from docs/spot_check_round3.csv
    python -m evaluation spotcheck-score --fields [--cleaned] # per-field accuracy from those CSVs (--cleaned: stored skills now)
    python -m evaluation spotcheck-rerun [--max-spend 0.10]  # current prompt on the marked postings -> docs/spot_check_rerun.csv
"""
import argparse
import json
import sys
from pathlib import Path

from evaluation import gold, metrics, scoring, spotcheck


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

    k = sub.add_parser("spotcheck", help="write a random sample of extracted postings to a CSV")
    k.add_argument("-n", type=int, default=50)
    k.add_argument("--seed", type=int, default=1)
    k.add_argument("--no-url-check", action="store_true", help="do not fetch each page to skip taken-down postings")
    k.add_argument("--out", default=str(spotcheck.DEFAULT_FILE))
    k.add_argument("--force", action="store_true", help="overwrite a CSV that already has `correct` values")

    ks = sub.add_parser("spotcheck-score", help="accuracy from the hand-filled spot-check CSV")
    ks.add_argument("--file", default=str(spotcheck.DEFAULT_FILE))
    ks.add_argument("--previous", default="", help="comma-separated earlier spot-check CSVs: also score fresh vs overlap rows")

    ks.add_argument("--fields", action="store_true", help="per-field accuracy from the fields and skills review files")
    ks.add_argument("--skills", default=str(spotcheck.SKILLS_FILE))
    ks.add_argument("--cleaned", action="store_true", help="skills: score only items still in jobs.skills after post-processing")

    kf = sub.add_parser("spotcheck-fields-files", help="write the per-field review CSVs from the marked spot-check CSV")
    kf.add_argument("--file", default=str(spotcheck.DEFAULT_FILE.with_name("spot_check_round3.csv")))
    kf.add_argument("--force", action="store_true", help="overwrite review files that differ")

    kr = sub.add_parser("spotcheck-rerun", help="re-extract the marked spot-check postings with the current prompt (costs money, saves nothing)")
    kr.add_argument("--file", default=str(spotcheck.DEFAULT_FILE))
    kr.add_argument("--out", default=str(spotcheck.RERUN_FILE))
    kr.add_argument("--exclude", default=spotcheck.DEFAULT_EXCLUDE, help="comma-separated raw_job_ids to skip")
    kr.add_argument("--max-spend", type=float, default=0.10)
    kr.add_argument("--force", action="store_true", help="overwrite --out")

    args = ap.parse_args(argv)
    if args.command == "spotcheck-fields-files":
        try:
            spotcheck.write_review_files(spotcheck.read_rows(args.file), force=args.force)
        except (OSError, ValueError) as e:
            print(e)
            return 1
        print(f"wrote {spotcheck.SKILLS_FILE} and {spotcheck.FIELDS_FILE}")
        return 0
    if args.command == "spotcheck-score" and args.fields:
        try:
            fields = args.file if args.file != str(spotcheck.DEFAULT_FILE) else str(spotcheck.FIELDS_FILE)
            current = None
            if args.cleaned:
                from database.connection import get_connection
                ids = {r["raw_job_id"] for r in spotcheck._read_dicts(args.skills)[1:]}
                current = spotcheck.current_skills(get_connection(), ids)
            print(spotcheck.format_fields(spotcheck.score_fields(fields, args.skills, current)))
        except (OSError, ValueError, KeyError) as e:
            print(e)
            return 1
        return 0
    if args.command == "spotcheck-score":
        try:
            paths = [p.strip() for p in args.previous.split(",") if p.strip()]
            prev = spotcheck.previous_ids(paths) if paths else None
            print(spotcheck.format_score(spotcheck.score_file(args.file, prev)))
        except (OSError, ValueError) as e:
            print(e)
            return 1
        return 0
    if args.command == "spotcheck-rerun":
        try:                                    # open the output FIRST: a bad path fails before the DB or any money is used
            out_file, writer = spotcheck.open_rerun(args.out, args.force)
        except (OSError, FileExistsError) as e:
            print(e)
            return 1
    from database.connection import get_connection
    conn = get_connection()

    if args.command == "report":
        report = metrics.health(conn, args.source)
        print(json.dumps(report, indent=2, default=str, ensure_ascii=False) if args.json
              else metrics.format_health(report))
        return 0

    if args.command == "spotcheck-rerun":
        from transformers.extractor import make_llm
        import logging
        logging.basicConfig(level=logging.INFO, format="%(message)s")   # so the spend summary shows
        exclude = {int(x) for x in args.exclude.split(",") if x.strip()}

        def emit(row):                          # each paid row reaches the disk at once
            writer.writerow(row)
            out_file.flush()
        with out_file:
            rows, counts, usage = spotcheck.rerun_rows(conn, spotcheck.read_rows(args.file), make_llm(),
                                                       args.max_spend, exclude, emit)
        print(f"{len(rows)} posting(s) run: {counts['extracted']} extracted, {counts['needs_review']} needs_review, "
              f"{counts['error']} error, {counts['years_from_box']} years from site box; cost ${usage['cost']:.4f}; wrote {args.out}")
        return 0

    if args.command == "spotcheck":
        rows = spotcheck.sample_rows(conn, args.n, args.seed, is_live=None if args.no_url_check else spotcheck.page_is_live)
        try:
            spotcheck.write_csv(rows, args.out, args.force)
        except FileExistsError as e:
            print(e)
            return 1
        print(f"wrote {len(rows)} posting(s) to {args.out}; fill the `correct` column (y/n)")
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
