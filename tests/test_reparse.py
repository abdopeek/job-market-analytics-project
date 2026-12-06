from pathlib import Path

import pytest

from data_collectors.reparse import new_status, reparse
from database.hashing import content_hash

FIX = Path(__file__).parent / "fixtures" / "cib"
STANDARD = (FIX / "standard_teller.html").read_text(encoding="utf-8")
ANNOUNCEMENT = (FIX / "announcement_no_headings.html").read_text(encoding="utf-8")


@pytest.mark.parametrize("status, old, new, expected", [
    ("partial", None, "text", "complete"),
    ("needs_review", "old text", "new text", "complete"),
    ("needs_review", "same", "same", "needs_review"),
    ("extracted", "old", "new", "extracted"),          # already paid for: never re-sent
    ("complete", "old", "new", "complete"),
])
def test_new_status(status, old, new, expected):
    assert new_status(status, old, new) == expected


def add(db, external_id, raw, status, description=None, source="cib"):
    db.cursor().execute(
        "INSERT INTO raw_jobs (source, external_id, description_raw, description, parse_status) "
        "VALUES (%s, %s, %s, %s, %s)", (source, external_id, raw, description, status))


def get(db, external_id):
    cur = db.cursor()
    cur.execute("SELECT parse_status, description, content_hash FROM raw_jobs "
                "WHERE external_id = %s AND source IN ('cib', 'other')", (external_id,))
    return cur.fetchone()


def test_reparse_recovers_partial_and_leaves_extracted_alone(db):
    add(db, "P", ANNOUNCEMENT, "partial")
    add(db, "E", STANDARD, "extracted", description="old format text")
    add(db, "C", STANDARD, "complete", description="old format text")
    counts = reparse(db, source="cib")
    assert counts["updated"] == 3 and counts["requeued"] == 1

    status, desc, h = get(db, "P")
    assert status == "complete" and desc.startswith("CIB Egypt is pleased") and h == content_hash(desc)
    status, desc, h = get(db, "E")
    assert status == "extracted" and desc.startswith("Job PURPOSE") and h == content_hash(desc)
    assert get(db, "C")[0] == "complete"


def test_reparse_twice_changes_nothing_the_second_time(db):
    add(db, "P", ANNOUNCEMENT, "partial")
    reparse(db, source="cib")
    again = reparse(db, source="cib")
    assert again["updated"] == 0 and again["unchanged"] >= 1


def test_dry_run_writes_nothing(db):
    add(db, "P", ANNOUNCEMENT, "partial")
    counts = reparse(db, source="cib", dry_run=True)
    assert counts["updated"] == 1
    assert get(db, "P") == ("partial", None, None)


def test_unparseable_pages_and_unknown_sources_are_skipped(db):
    add(db, "X", "<html>nothing</html>", "partial")
    add(db, "Y", STANDARD, "complete", source="other")
    counts = reparse(db)
    assert counts["unparsed"] == 1 and counts["unknown_source"] == 1
    assert get(db, "X")[0] == "partial"
