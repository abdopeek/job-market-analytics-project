"""Run the analytics queries and print the results: python -m analytics.run [--query NAME]
NAME is part of a file name in analytics/queries/, e.g. 02 or top_role."""
import sys
from pathlib import Path

QUERIES_DIR = Path(__file__).with_name("queries")


def run_query(conn, path):
    """Execute one .sql file; return (column names, rows). Read-only: nothing is committed."""
    with conn.cursor() as cur:
        cur.execute(Path(path).read_text(encoding="utf-8"))
        return [c.name for c in cur.description], cur.fetchall()


def query_files(name=None):
    files = sorted(QUERIES_DIR.glob("*.sql"))
    return [f for f in files if name is None or name in f.stem]


if __name__ == "__main__":
    from database.connection import get_connection

    name = sys.argv[sys.argv.index("--query") + 1] if "--query" in sys.argv else None
    files = query_files(name)
    if not files:
        sys.exit(f"no query matches {name!r}")
    conn = get_connection()
    for f in files:
        columns, rows = run_query(conn, f)
        print(f"\n== {f.stem} ({len(rows)} rows)")
        print(" | ".join(columns))
        for row in rows:
            print(" | ".join(str(v) for v in row))
    conn.rollback()
