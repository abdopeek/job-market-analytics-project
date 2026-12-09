import json
from pathlib import Path
from types import SimpleNamespace

from data_collectors.backfill_fields import backfill
from data_collectors.http import HttpError
from data_collectors.wuzzuf import FIELDS_KEY, ROLES_KEY, WuzzufCollector

PAGE = (Path(__file__).parent / "fixtures" / "wuzzuf" / "ai_engineer.html").read_text(encoding="utf-8")
GOOD, CLOSED, BROKEN, DONE = "pcajnbfwstm2", "closed0000001", "broken000001", "done00000001"


class FakeHttp:
    def __init__(self):
        self.requested = []

    def request(self, method, url):
        job_id = url.rsplit("/", 1)[1].split("-")[0]
        self.requested.append(job_id)
        if job_id == BROKEN:
            raise HttpError("boom")
        if job_id == CLOSED:
            return SimpleNamespace(url="https://wuzzuf.net/jobs/p/other0000000-x", text="other job")
        return SimpleNamespace(url=url, text=PAGE)


def add(conn, job_id, fields=None, target=True):
    conn.cursor().execute(
        "INSERT INTO raw_jobs (source, external_id, url, description, parse_status, content_hash, is_target, source_fields) "
        "VALUES ('wuzzuf', %s, %s, 'text', 'extracted', 'h', %s, %s)",
        (job_id, f"https://wuzzuf.net/jobs/p/{job_id}-x", target, json.dumps(fields) if fields else None))


def test_backfill_fills_only_source_fields_and_is_idempotent(committing_db, tmp_path):
    conn = committing_db
    for job_id in (GOOD, CLOSED, BROKEN):
        add(conn, job_id)
    add(conn, DONE, fields={"experience_min": 9})          # already filled: must be skipped
    add(conn, "nottarget0001", target=False)               # not a target: must be skipped
    # GOOD has a cache file with roles but no box: backfill must still refetch it
    (tmp_path / f"{GOOD}.json").write_text(json.dumps({ROLES_KEY: [], "old": 1}), encoding="utf-8")
    (tmp_path / f"{CLOSED}.json").write_text('{"keep": "me"}', encoding="utf-8")
    http = FakeHttp()
    c = WuzzufCollector(http=http, cache_dir=tmp_path)
    cur = conn.cursor()
    cur.execute("SELECT id, external_id, parse_status, description, content_hash, last_seen_at FROM raw_jobs ORDER BY id")
    before = cur.fetchall()

    counts = backfill(conn, c)

    assert dict(counts) == {"filled": 1, "closed": 1, "failed": 1}
    assert sorted(http.requested) == sorted([GOOD, CLOSED, BROKEN])
    cur.execute("SELECT external_id, source_fields FROM raw_jobs ORDER BY id")
    got = dict(cur.fetchall())
    assert got[GOOD]["experience_min"] == 2 and got[CLOSED] is None and got[BROKEN] is None
    assert got[DONE] == {"experience_min": 9}
    cur.execute("SELECT id, external_id, parse_status, description, content_hash, last_seen_at FROM raw_jobs ORDER BY id")
    assert cur.fetchall() == before                         # nothing else changed, nothing re-queued
    assert FIELDS_KEY in json.loads((tmp_path / f"{GOOD}.json").read_text(encoding="utf-8"))   # cache updated
    assert (tmp_path / f"{CLOSED}.json").read_text(encoding="utf-8") == '{"keep": "me"}'       # closed: cache kept

    http.requested.clear()
    assert dict(backfill(conn, c)) == {"closed": 1, "failed": 1}     # filled row is not fetched again
    assert GOOD not in http.requested


def test_dry_run_fetches_nothing(committing_db, tmp_path):
    add(committing_db, GOOD)
    http = FakeHttp()
    assert dict(backfill(committing_db, WuzzufCollector(http=http, cache_dir=tmp_path), dry_run=True)) == {"to_fetch": 1}
    assert http.requested == []
