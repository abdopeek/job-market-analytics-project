"""Monthly snapshot: rows saved per month, re-run replaces only its month, CSV folder created."""
import json

import pytest

from analytics.run import query_files, run_query
from analytics.setup import apply_views
from analytics.snapshot import take_snapshot
from tests.test_analytics_queries import POSTINGS, insert


def saved(db, month):
    with db.cursor() as cur:
        cur.execute("SELECT query, row_no, data FROM analytics_snapshots WHERE month = %s ORDER BY query, row_no", (month,))
        return cur.fetchall()


def test_snapshot_matches_queries_and_writes_csvs(db, tmp_path):
    apply_views(db)
    insert(db, POSTINGS)
    counts = take_snapshot(db, "2026-11", tmp_path)
    for sql_file in query_files():
        columns, rows = run_query(db, sql_file)
        mine = [r for r in saved(db, "2026-11") if r[0] == sql_file.stem]
        assert counts[sql_file.stem] == len(rows) == len(mine)
        # compare through JSON so Decimal vs text does not matter
        assert [r[2] for r in mine] == [json.loads(json.dumps(dict(zip(columns, row)), default=str)) for row in rows]
    assert (tmp_path / "2026-11" / "01_top_role_families.csv").exists()


def test_rerun_replaces_only_its_month(db, tmp_path):
    apply_views(db)
    insert(db, POSTINGS)
    take_snapshot(db, "2026-11", tmp_path)
    take_snapshot(db, "2026-12", tmp_path)
    nov = saved(db, "2026-11")
    insert(db, [("Data Analyst", "Extra Co", 1, [])])     # data changes, then December is re-run
    take_snapshot(db, "2026-12", tmp_path)
    assert saved(db, "2026-11") == nov                     # November untouched
    dec = [r[2] for r in saved(db, "2026-12") if r[0] == "01_top_role_families"]
    assert sum(int(d["postings"]) for d in dec) == sum(int(r[2]["postings"]) for r in nov if r[0] == "01_top_role_families") + 1


def test_bad_month_rejected(db, tmp_path):
    apply_views(db)
    with pytest.raises(ValueError):
        take_snapshot(db, "2026-13", tmp_path)
