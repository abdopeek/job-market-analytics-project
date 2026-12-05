import psycopg2
import pytest

from database.migrate import apply_schema

TEST_DB = dict(host="localhost", database="job_market_test", user="postgres", password="REMOVED_PASSWORD")


@pytest.fixture(scope="session")
def _test_db_ready():
    """Connect to the scratch database and apply the schema once. Skip DB tests if it's unreachable."""
    try:
        conn = psycopg2.connect(**TEST_DB)
    except psycopg2.OperationalError as e:
        pytest.skip(f"test database not available: {e}")
    apply_schema(conn)
    conn.close()


@pytest.fixture
def db(_test_db_ready):
    """A connection whose changes are rolled back after each test, so tests never leave data behind."""
    conn = psycopg2.connect(**TEST_DB)
    yield conn
    conn.rollback()
    conn.close()
