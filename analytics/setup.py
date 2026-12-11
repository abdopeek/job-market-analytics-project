"""Create/replace the analytics views: python -m analytics.setup (safe to re-run)."""
from pathlib import Path

VIEWS_PATH = Path(__file__).with_name("views.sql")


def apply_views(conn):
    """Run views.sql on an open connection and commit."""
    with conn.cursor() as cur:
        cur.execute(VIEWS_PATH.read_text(encoding="utf-8"))
    conn.commit()


if __name__ == "__main__":
    from database.connection import get_connection

    connection = get_connection()
    apply_views(connection)
    connection.close()
    print("analytics views applied")
