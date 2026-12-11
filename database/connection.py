import os

import psycopg2

_connection = None


def get_connection():
    """Return the shared connection, creating it if there isn't one or it was closed.

    The old version only returned the connection on the very first call (the return
    was inside the `if`), so every later call got None. It also never noticed when
    a caller had closed the connection (extractor.run() does that when it finishes).
    """
    global _connection
    if _connection is None or _connection.closed:
        print("creating db connection")
        _connection = psycopg2.connect(
            # Docker sets these PG* variables; the defaults keep local runs unchanged.
            host=os.environ.get("PGHOST", "localhost"),
            port=os.environ.get("PGPORT", "5432"),
            database=os.environ.get("PGDATABASE", "job_market"),
            user=os.environ.get("PGUSER", "postgres"),
            password=os.environ.get("PGPASSWORD", "REMOVED_PASSWORD"),
        )
    return _connection
