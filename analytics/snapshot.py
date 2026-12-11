"""Freeze this month's analytics: python -m analytics.snapshot [--month YYYY-MM]   (default: current month)

Monthly routine (the scheduler that runs it automatically is M5):
    python -m pipeline all                 # collect + extract new postings
    python -m analytics.snapshot           # freeze the numbers for this month
Two things are written:
  1. table analytics_snapshots: every result row of every query, tagged with the month;
  2. analytics/output/<month>/*.csv: the same results as CSV (committed to git as the history).
Re-running for the same month replaces that month's rows only; other months are never touched.

A later comparison (not built yet) is plain SQL, e.g. postings per role family, June vs May:
    SELECT coalesce(a.data->>'role_family', b.data->>'role_family') AS role_family,
           (b.data->>'postings')::int AS may, (a.data->>'postings')::int AS june
    FROM (SELECT data FROM analytics_snapshots WHERE month = '2027-06' AND query = '01_top_role_families') a
    FULL JOIN (SELECT data FROM analytics_snapshots WHERE month = '2027-05' AND query = '01_top_role_families') b
      ON a.data->>'role_family' = b.data->>'role_family';
Every value comes out of JSON as text: cast counts with ::int and percentages (stored as text) with ::numeric.
"""
import json
import re
import sys
from datetime import date
from pathlib import Path

from psycopg2.extras import Json

from analytics.export import DEFAULT_OUT, export_all
from analytics.run import query_files, run_query
from analytics.setup import apply_views


def take_snapshot(conn, month, out_root=DEFAULT_OUT):
    """Save every query's rows for `month` and write the CSVs. Does not commit; the caller does.
    Returns {query name: row count}."""
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", month):
        raise ValueError(f"month must look like 2026-12, got {month!r}")
    counts = {}
    with conn.cursor() as cur:
        # Same transaction as the inserts: a failed run leaves the old snapshot intact.
        cur.execute("DELETE FROM analytics_snapshots WHERE month = %s", (month,))
        for sql_file in query_files():
            columns, rows = run_query(conn, sql_file)
            for row_no, row in enumerate(rows, start=1):
                # default=str turns Decimal (and any date) into text; JSON has no such types.
                data = Json(dict(zip(columns, row)), dumps=lambda d: json.dumps(d, default=str, ensure_ascii=False))
                cur.execute("INSERT INTO analytics_snapshots (month, query, row_no, data) VALUES (%s, %s, %s, %s)",
                            (month, sql_file.stem, row_no, data))
            counts[sql_file.stem] = len(rows)
    export_all(conn, Path(out_root) / month)
    return counts


if __name__ == "__main__":
    from database.connection import get_connection

    month = sys.argv[sys.argv.index("--month") + 1] if "--month" in sys.argv else date.today().strftime("%Y-%m")
    connection = get_connection()
    apply_views(connection)  # makes sure the table and views exist and are current
    result = take_snapshot(connection, month)
    connection.commit()
    print(f"snapshot {month}: {result} -> {DEFAULT_OUT / month}")
