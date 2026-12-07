import psycopg2
import pytest


def test_schema_has_new_columns(db):
    cur = db.cursor()
    cur.execute("SELECT column_name FROM information_schema.columns WHERE table_name = 'raw_jobs'")
    cols = {r[0] for r in cur.fetchall()}
    assert {"content_hash", "last_seen_at", "collected_at", "parse_status", "category", "is_target"} <= cols


def test_applying_schema_again_is_safe(db):
    from database.migrate import apply_schema
    apply_schema(db)   # the fixture already applied it once; a second run must not fail (ADD COLUMN IF NOT EXISTS)
    cur = db.cursor()
    cur.execute("SELECT count(*) FROM information_schema.columns "
                "WHERE table_name = 'raw_jobs' AND column_name = 'is_target'")
    assert cur.fetchone()[0] == 1


def test_raw_jobs_unique_on_source_and_external_id(db):
    cur = db.cursor()
    cur.execute("INSERT INTO raw_jobs (source, external_id) VALUES ('t', '1')")
    with pytest.raises(psycopg2.errors.UniqueViolation):
        cur.execute("INSERT INTO raw_jobs (source, external_id) VALUES ('t', '1')")


def test_on_conflict_do_nothing_keeps_one_row(db):
    cur = db.cursor()
    for _ in range(2):
        cur.execute("INSERT INTO raw_jobs (source, external_id) VALUES ('t', '2') "
                    "ON CONFLICT (source, external_id) DO NOTHING")
    cur.execute("SELECT count(*) FROM raw_jobs WHERE source = 't' AND external_id = '2'")
    assert cur.fetchone()[0] == 1
