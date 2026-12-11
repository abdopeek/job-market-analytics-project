"""Write every analytics query to a CSV: python -m analytics.export [--out analytics/output]
One file per query, named after the .sql file (01_top_role_families.csv, ...).
Applies the views first (apply_views refills skill_map and commits), so the export is never stale."""
import csv
import sys
from pathlib import Path

from analytics.run import query_files, run_query
from analytics.setup import apply_views

DEFAULT_OUT = Path(__file__).with_name("output")


def export_all(conn, out_dir):
    """Run all queries, write one CSV each into out_dir; return [(path, row_count), ...]."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for sql_file in query_files():
        columns, rows = run_query(conn, sql_file)
        path = out_dir / f"{sql_file.stem}.csv"
        # utf-8-sig adds a BOM so Excel shows Arabic correctly; csv writes None as an empty cell.
        with open(path, "w", encoding="utf-8-sig", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(columns)
            writer.writerows(rows)
        written.append((path, len(rows)))
    return written


if __name__ == "__main__":
    from database.connection import get_connection

    out = sys.argv[sys.argv.index("--out") + 1] if "--out" in sys.argv else DEFAULT_OUT
    connection = get_connection()
    apply_views(connection)
    for file_path, count in export_all(connection, out):
        print(f"{file_path}  ({count} rows)")
    connection.rollback()  # the queries are read-only; end the open transaction
