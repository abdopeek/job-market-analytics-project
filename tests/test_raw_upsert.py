import pytest

from data_collectors.base import COMPLETE, FAILED, PARTIAL, RawJob
from database.db import CHANGED, INSERTED, UNCHANGED, decide, upsert_raw_jobs
from database.hashing import content_hash


# ── decide(): pure rules ──
@pytest.mark.parametrize("existing, new_hash, new_status, expected", [
    (None, "h", COMPLETE, INSERTED),
    (None, None, FAILED, INSERTED),                      # failures are recorded too
    ((1, "h", "extracted"), "h", COMPLETE, UNCHANGED),   # same text: never re-extract
    ((1, "h", "extracted"), "h2", COMPLETE, CHANGED),    # edited posting: extract again
    ((1, "h", "needs_review"), "h2", COMPLETE, CHANGED),
    ((1, "h", "needs_review"), "h", COMPLETE, UNCHANGED),  # same text: do not loop on a failure
    ((1, None, "complete"), "h", COMPLETE, UNCHANGED),   # never hashed before: just learn the hash
    ((1, None, PARTIAL), "h", COMPLETE, CHANGED),        # recovered
    ((1, None, FAILED), "h", COMPLETE, CHANGED),
    ((1, "h", "extracted"), None, FAILED, UNCHANGED),    # a failed fetch must not wipe good data
    ((1, "h", "extracted"), None, PARTIAL, UNCHANGED),
])
def test_decide(existing, new_hash, new_status, expected):
    assert decide(existing, new_hash, new_status) == expected


# ── upsert against the test database ──
def job(external_id="J1", description="Job purpose: do things", status=COMPLETE, title="Teller", **kw):
    return RawJob(source="t", external_id=external_id, title=title, company="Co", location="Cairo",
                  url=f"http://x/{external_id}", description_raw="<html/>" if status != FAILED else None,
                  description=description if status == COMPLETE else None, parse_status=status, **kw)


def row(db, external_id="J1"):
    cur = db.cursor()
    cur.execute("SELECT parse_status, description, content_hash, title, collected_at, last_seen_at "
                "FROM raw_jobs WHERE source = 't' AND external_id = %s", (external_id,))
    return cur.fetchone()


def test_second_identical_run_inserts_nothing(db):
    batch = [job("A"), job("B", description="Other text")]
    assert dict(upsert_raw_jobs(db, batch)) == {INSERTED: 2, UNCHANGED: 0, CHANGED: 0}
    assert dict(upsert_raw_jobs(db, batch)) == {INSERTED: 0, UNCHANGED: 2, CHANGED: 0}
    cur = db.cursor()
    cur.execute("SELECT count(*) FROM raw_jobs WHERE source = 't'")
    assert cur.fetchone()[0] == 2


def test_insert_stores_the_hash_and_timestamps(db):
    upsert_raw_jobs(db, [job("A")])
    status, desc, h, title, collected, seen = row(db, "A")
    assert status == COMPLETE and h == content_hash("Job purpose: do things")
    assert collected is not None and seen is not None


def test_rerun_only_touches_last_seen(db):
    upsert_raw_jobs(db, [job("A")])
    cur = db.cursor()
    cur.execute("UPDATE raw_jobs SET parse_status = 'extracted', last_seen_at = now() - interval '1 day' "
                "WHERE source = 't'")
    before = row(db, "A")
    upsert_raw_jobs(db, [job("A")])
    after = row(db, "A")
    assert after[0] == "extracted"                      # not re-queued
    assert after[5] > before[5]                         # but seen again


def test_changed_text_requeues_an_extracted_posting(db):
    upsert_raw_jobs(db, [job("A")])
    db.cursor().execute("UPDATE raw_jobs SET parse_status = 'extracted' WHERE source = 't'")
    counts = upsert_raw_jobs(db, [job("A", description="Job purpose: do different things", title="Senior Teller")])
    assert counts[CHANGED] == 1
    status, desc, h, title, *_ = row(db, "A")
    assert status == COMPLETE and "different" in desc and title == "Senior Teller"
    assert h == content_hash("Job purpose: do different things")


def test_failed_fetch_does_not_overwrite_a_good_row(db):
    upsert_raw_jobs(db, [job("A")])
    counts = upsert_raw_jobs(db, [job("A", status=FAILED)])
    assert counts[UNCHANGED] == 1
    assert row(db, "A")[:2] == (COMPLETE, "Job purpose: do things")


def test_partial_row_is_recovered_when_a_description_appears(db):
    upsert_raw_jobs(db, [job("A", status=PARTIAL)])
    assert row(db, "A")[0] == PARTIAL
    counts = upsert_raw_jobs(db, [job("A")])
    assert counts[CHANGED] == 1 and row(db, "A")[0] == COMPLETE


def test_duplicate_ids_inside_one_batch_are_stored_once(db):
    counts = upsert_raw_jobs(db, [job("A", title="first"), job("A", title="second")])
    assert counts[INSERTED] == 1 and row(db, "A")[3] == "second"


def test_accepts_plain_dicts(db):
    upsert_raw_jobs(db, [job("A").to_dict()])
    assert row(db, "A")[0] == COMPLETE


def test_category_is_stored_and_learned_by_rows_collected_before_categories(db):
    from data_collectors.base import RawJob
    old = RawJob("wuzzuf", "x1", "T", "C", "L", "u", "<raw>", "same text", "complete")
    upsert_raw_jobs(db, [old])                                       # collected before categories existed
    again = RawJob("wuzzuf", "x1", "T", "C", "L", "u", "<raw>", "same text", "complete",
                   category="IT/Software Development")
    assert upsert_raw_jobs(db, [again])["unchanged"] == 1          # same text: not re-queued ...
    failed = RawJob("wuzzuf", "x1", None, None, None, "u", None, None, "failed")
    upsert_raw_jobs(db, [failed])                                    # ... and a failed fetch never erases it
    cur = db.cursor()
    cur.execute("SELECT category FROM raw_jobs WHERE source = 'wuzzuf' AND external_id = 'x1'")
    assert cur.fetchone()[0] == "IT/Software Development"


# ── source_fields (the site's job-details box) ──
def fields_of(db, external_id="J1"):
    cur = db.cursor()
    cur.execute("SELECT source_fields FROM raw_jobs WHERE source = 't' AND external_id = %s", (external_id,))
    return cur.fetchone()[0]


def test_source_fields_are_stored_and_a_fetch_without_them_keeps_the_old_ones(db):
    box = {"experience_min": 2, "experience_max": None, "keywords": ["SQL"]}
    upsert_raw_jobs(db, [job(source_fields=box)])
    assert fields_of(db) == box
    upsert_raw_jobs(db, [job()])                                          # same text, no box: TOUCH path
    assert fields_of(db) == box
    upsert_raw_jobs(db, [job(description="edited text", source_fields=None)])   # edited text, no box: CHANGE path
    assert fields_of(db) == box
    upsert_raw_jobs(db, [job(description="edited text", source_fields={"experience_min": 5})])
    assert fields_of(db) == {"experience_min": 5}                         # a new box does replace it
