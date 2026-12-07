import json

from conftest import TEST_DB
from test_extractor import GOOD, POSTING

import pipeline
from data_collectors.base import COMPLETE, PARTIAL, RawJob


class FakeCollector:
    source = "cib"

    def __init__(self, *jobs):
        self.jobs = jobs

    def collect(self, limit=None):
        return iter(self.jobs[:limit] if limit else self.jobs)


def raw(external_id, text=POSTING, status=COMPLETE, title="DATA ANALYST - Tanta Branch"):
    return RawJob(source="cib", external_id=external_id, title=title, company="Bank",
                  location="Egypt-Gharbia-TANTA", url="http://x", description_raw="<html/>",
                  description=text if status == COMPLETE else None, parse_status=status)


def test_collect_then_extract_end_to_end_and_both_are_idempotent(committing_db):
    collector = FakeCollector(raw("A"), raw("B", title="DATA ANALYST - Banha Branch"), raw("C", status=PARTIAL))
    calls = []

    def llm(system, user):
        calls.append(1)
        return json.dumps(GOOD)

    first = pipeline.collect_source(committing_db, collector)
    assert first["inserted"] == 3 and first["fetched_complete"] == 2 and first["fetched_partial"] == 1
    again = pipeline.collect_source(committing_db, collector)
    assert again["inserted"] == 0 and again["unchanged"] == 3          # nothing new on the second scrape

    counts = pipeline.extract_stage(committing_db, call=llm)
    assert dict(counts) == {"extracted": 1, "reused": 1}                # A extracted, B reuses A; C is partial
    assert len(calls) == 1
    again = pipeline.extract_stage(committing_db, call=llm)
    assert dict(again) == {} and len(calls) == 1                        # nothing left, no new model calls

    cur = committing_db.cursor()
    cur.execute("SELECT external_id, parse_status FROM raw_jobs ORDER BY external_id")
    assert cur.fetchall() == [("A", "extracted"), ("B", "extracted"), ("C", "partial")]


def test_collect_limit_is_passed_to_the_collector(committing_db):
    summary = pipeline.collect_source(committing_db, FakeCollector(raw("A"), raw("B")), limit=1)
    assert summary["inserted"] == 1


def test_collect_saves_in_batches_so_an_interrupted_crawl_keeps_its_work(committing_db, monkeypatch):
    monkeypatch.setattr(pipeline, "SAVE_EVERY", 2)

    def crawl(limit=None):
        yield raw("A")
        yield raw("B")
        yield raw("C")
        raise KeyboardInterrupt                      # the user stops the crawl after the third posting

    collector = FakeCollector()
    collector.collect = crawl
    try:
        pipeline.collect_source(committing_db, collector)
    except KeyboardInterrupt:
        committing_db.rollback()
    cur = committing_db.cursor()
    cur.execute("SELECT external_id FROM raw_jobs ORDER BY external_id")
    assert cur.fetchall() == [("A",), ("B",)]       # the first full batch was committed; C was not yet
