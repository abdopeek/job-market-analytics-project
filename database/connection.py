import os

import psycopg2
from dotenv import load_dotenv

# Read .env once at import. It never overrides variables that are already set (Docker sets its own).
load_dotenv()

_connection = None


def get_connection():
    """Return the shared connection, creating it if there isn't one or it was closed.

    The old version only returned the connection on the very first call (the return
    was inside the `if`), so every later call got None. It also never noticed when
    a caller had closed the connection (extractor.run() does that when it finishes).
    """
    global _connection
    if _connection is None or _connection.closed:
        password = os.environ.get("PGPASSWORD")
        if not password:    # no default on purpose: secrets live in .env only
            raise RuntimeError("PGPASSWORD is not set: copy .env.example to .env and fill it in")
        print("creating db connection")
        _connection = psycopg2.connect(
            # Non-secret settings come from .env / Docker, with local defaults.
            host=os.environ.get("PGHOST", "localhost"),
            port=os.environ.get("PGPORT", "5432"),
            database=os.environ.get("PGDATABASE", "job_market"),
            user=os.environ.get("PGUSER", "postgres"),
            password=password,
        )
    return _connection
