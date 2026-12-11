import os

import psycopg2
import pytest
from dotenv import load_dotenv

from database.migrate import apply_schema

load_dotenv()
# Password only from the environment (.env). The database is always the scratch one, never job_market.
TEST_DB = dict(host=os.environ.get("PGHOST", "localhost"), database="job_market_test",
               user=os.environ.get("PGUSER", "postgres"), password=os.environ.get("PGPASSWORD"))


@pytest.fixture(scope="session")
def _test_db_ready():
    """Connect to the scratch database and apply the schema once. Skip DB tests if it's unreachable."""
    if not TEST_DB["password"]:
        pytest.skip("PGPASSWORD is not set (copy .env.example to .env): DB tests skipped")
    try:
        conn = psycopg2.connect(**TEST_DB)
    except psycopg2.OperationalError as e:
        pytest.skip(f"test database not available: {e}")
    apply_schema(conn)
    conn.close()


@pytest.fixture
def committing_db(_test_db_ready):
    """For code that commits (like the extractor's run()) or needs several connections. Empties the
    pipeline tables before and after the test. Only ever touches the scratch test database."""
    conn = psycopg2.connect(**TEST_DB)

    def wipe():
        cur = conn.cursor()
        cur.execute("SELECT current_database()")
        assert cur.fetchone()[0] == "job_market_test", "refusing to truncate a non-test database"
        cur.execute("TRUNCATE raw_jobs, jobs, extraction_failures, llm_usage RESTART IDENTITY")
        conn.commit()

    wipe()
    yield conn
    conn.rollback()
    wipe()
    conn.close()


@pytest.fixture
def db(_test_db_ready):
    """A connection whose changes are rolled back after each test, so tests never leave data behind."""
    conn = psycopg2.connect(**TEST_DB)
    yield conn
    conn.rollback()
    conn.close()
