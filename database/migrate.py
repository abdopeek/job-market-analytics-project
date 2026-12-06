"""Apply database/schema.sql. Safe to re-run: every statement is IF NOT EXISTS."""
from pathlib import Path

SCHEMA_PATH = Path(__file__).with_name("schema.sql")


def apply_schema(conn):
    """Run the schema on an open connection and commit."""
    with conn.cursor() as cur:
        cur.execute(SCHEMA_PATH.read_text(encoding="utf-8"))
    conn.commit()


if __name__ == "__main__":
    from database.connection import get_connection

    connection = get_connection()
    apply_schema(connection)
    connection.close()
    print("schema applied")
