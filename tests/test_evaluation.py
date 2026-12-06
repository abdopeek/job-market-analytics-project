import json

import pytest
from test_extractor import GOOD, POSTING
from test_extractor_db import OTHER_POSTING, FakeLLM, add_raw, bump_prompt

import database.connection
from evaluation import gold, metrics, scoring
from evaluation.__main__ import main
from evaluation.scoring import aggregate, prf, score_record

EXPECTED = {"purpose": "To manage the branch cash operations.",
            "responsibilities": ["Raise issues to the supervisor",
                                 "Prepare the monthly exception report in a timely manner"],
            "qualifications": ["Bachelor's degree in commerce"],
            "skills": ["Good command of English and Arabic"],
            "min_yoe": None, "max_yoe": None, "education_level": "bachelor"}


# ── scoring (pure) ──
def test_prf_basics():
    assert prf(3, 1, 1) == (0.75, 0.75, 0.75)
    assert prf(0, 0, 0) == (1.0, 1.0, 1.0)          # empty in both is a correct "nothing"
    assert prf(0, 2, 0)[2] == 0.0 and prf(0, 0, 2)[2] == 0.0


def test_identical_records_are_perfect():
    s = score_record(EXPECTED, EXPECTED)
    assert s["perfect"] and s["purpose"]["tp"] == 1


def test_markers_case_and_spacing_do_not_count_as_errors():
    pred = dict(EXPECTED, responsibilities=["1. raise  issues to the supervisor",
                                            "• PREPARE the monthly exception report in a timely manner"])
    assert score_record(pred, EXPECTED)["perfect"]


def test_missing_and_extra_items_are_reported():
    pred = dict(EXPECTED, skills=["Good command of English and Arabic", "Excel"],
                qualifications=[])
    s = score_record(pred, EXPECTED)
    assert s["skills"]["extra"] == ["excel"] and s["skills"]["fp"] == 1
    assert s["qualifications"]["missing"] == ["bachelor's degree in commerce"] and s["qualifications"]["fn"] == 1
    assert not s["perfect"]


def test_exact_fields_compare_none_and_values():
    pred = dict(EXPECTED, min_yoe=2, education_level=None)
    s = score_record(pred, EXPECTED)
    assert not s["min_yoe"]["ok"] and not s["education_level"]["ok"] and s["max_yoe"]["ok"]


def test_an_absent_purpose_matches_an_absent_purpose():
    assert score_record(dict(EXPECTED, purpose=None), dict(EXPECTED, purpose=""))["purpose"]["fn"] == 0


def test_aggregate_micro_averages_and_counts_perfect_postings():
    good = score_record(EXPECTED, EXPECTED)
    bad = score_record(dict(EXPECTED, skills=[], min_yoe=3), EXPECTED)
    report = aggregate([good, bad])
    assert report["postings"] == 2 and report["perfect"] == 1 and report["perfect_rate"] == 0.5
    assert report["fields"]["skills"]["recall"] == 0.5 and report["fields"]["skills"]["precision"] == 1.0
    assert report["fields"]["min_yoe"]["accuracy"] == 0.5
    text = scoring.format_scores(report)
    assert "2 verified postings" in text and "min_yoe" in text


def test_aggregate_of_nothing_is_handled():
    assert "no verified" in scoring.format_scores(aggregate([]))


# ── health metrics ──
@pytest.mark.parametrize("raw, expected", [
    ("line 5 assigned twice (subsection and headings)", "line N assigned twice (subsection and headings)"),
    ("lines [16, 17, 18] are unassigned", "lines [...] are unassigned"),
    ("ignored 667 of 728 characters (92%)", "ignored N of N characters (N)"),
])
def test_failure_reasons_are_grouped(raw, expected):
    assert metrics.normalize_problem(raw) == expected


def build_pipeline_state(conn):
    """A: extracted, B: same text so reused, C: needs_review, D: partial."""
    from transformers import extractor as ex
    add_raw(conn, "A")
    add_raw(conn, "B")
    ex.run(conn=conn, call=FakeLLM())
    add_raw(conn, "C", text=OTHER_POSTING)
    ex.run(conn=conn, call=FakeLLM("not json"))
    add_raw(conn, "D", status="partial", text=OTHER_POSTING + " partial")


def test_health_reports_rates_coverage_and_failures(committing_db):
    build_pipeline_state(committing_db)
    h = metrics.health(committing_db, "cib")["cib"]
    assert h["raw_postings"] == 4 and h["raw_by_status"] == {"extracted": 2, "needs_review": 1, "partial": 1}
    assert h["description_found_rate"] == 0.75
    assert h["extraction_success_rate"] == pytest.approx(2 / 3)
    assert (h["jobs"], h["reused"], h["llm_extractions"], h["reuse_rate"]) == (2, 1, 1, 0.5)
    assert h["field_coverage"]["purpose"] == 1.0 and h["field_coverage"]["education_level"] == 1.0
    assert h["field_coverage"]["min_yoe"] == 0.0
    assert h["failure_reasons"][0] == ("ValueError: no JSON object in the reply", 1)
    assert h["stale_prompt_version"] == 0 and h["stale_derived_version"] == 0
    assert "extraction success" in metrics.format_health({"cib": h})


def test_health_flags_a_mentioned_value_that_was_left_empty(committing_db):
    build_pipeline_state(committing_db)
    cur = committing_db.cursor()
    cur.execute("UPDATE jobs SET qualifications = %s::jsonb, min_yoe = NULL WHERE raw_job_id = 1",
                (json.dumps(["3 years of relevant work"]),))
    committing_db.commit()
    miss = metrics.health(committing_db, "cib")["cib"]["possible_parser_misses"]
    assert miss["years_mentioned_but_min_yoe_null"] >= 1


def test_health_counts_jobs_made_with_an_older_prompt(committing_db, monkeypatch):
    build_pipeline_state(committing_db)
    bump_prompt(monkeypatch, "cib")
    assert metrics.health(committing_db, "cib")["cib"]["stale_prompt_version"] == 2


def test_health_covers_every_source_when_none_is_given(committing_db):
    add_raw(committing_db, "A", source="cib")
    add_raw(committing_db, "B", source="other", text=OTHER_POSTING)
    assert set(metrics.health(committing_db)) == {"cib", "other"}


# ── gold set ──
@pytest.fixture
def gold_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(gold, "GOLD_DIR", tmp_path)
    return tmp_path


def test_sample_prefills_unverified_records_from_originals_only(committing_db, gold_dir):
    build_pipeline_state(committing_db)               # jobs: A (original) and B (a reuse of A)
    added, total = gold.export_sample(committing_db, "cib", n=10)
    assert (added, total) == (1, 1)                   # B repeats A's text, so it is not sampled
    rec = gold.load_gold("cib")[0]
    assert rec["verified"] is False and rec["external_id"] == "A" and rec["posting"] == POSTING
    assert rec["expected"]["purpose"] == "To manage the branch cash operations."
    assert rec["expected"]["education_level"] == "bachelor"


def test_sample_never_adds_the_same_posting_twice_and_keeps_edits(committing_db, gold_dir):
    build_pipeline_state(committing_db)
    gold.export_sample(committing_db, "cib")
    records = gold.load_gold("cib")
    records[0]["verified"], records[0]["notes"] = True, "checked by hand"
    gold.save_gold("cib", records)
    assert gold.export_sample(committing_db, "cib")[0] == 0
    assert gold.load_gold("cib")[0]["notes"] == "checked by hand"


def test_sample_is_deterministic_for_a_seed(committing_db, gold_dir):
    from transformers import extractor as ex
    for i in range(6):
        add_raw(committing_db, f"J{i}", text=POSTING.replace("branch cash", f"branch {i} cash"))
    ex.run(conn=committing_db, call=FakeLLM())
    gold.export_sample(committing_db, "cib", n=3, seed="7")
    first = [r["external_id"] for r in gold.load_gold("cib")]
    (gold_dir / "cib.json").unlink()
    gold.export_sample(committing_db, "cib", n=3, seed="7")
    assert [r["external_id"] for r in gold.load_gold("cib")] == first


def verified_gold(committing_db):
    build_pipeline_state(committing_db)
    gold.export_sample(committing_db, "cib")
    records = gold.load_gold("cib")
    records[0]["verified"] = True
    gold.save_gold("cib", records)
    return records


def test_only_verified_postings_are_scored(committing_db, gold_dir):
    gold.export_sample(committing_db, "cib")
    build_pipeline_state(committing_db)
    gold.export_sample(committing_db, "cib")           # unverified draft
    report, details, missing = gold.evaluate("cib", gold.predict_stored(committing_db, "cib", ["A"]))
    assert report["postings"] == 0 and details == []


def test_stored_extraction_scores_perfect_when_the_gold_agrees(committing_db, gold_dir):
    verified_gold(committing_db)
    preds = gold.predict_stored(committing_db, "cib", ["A"])
    report, _, missing = gold.evaluate("cib", preds)
    assert report["postings"] == 1 and report["perfect_rate"] == 1.0 and missing == 0


def test_a_corrected_gold_answer_shows_up_as_an_error(committing_db, gold_dir):
    records = verified_gold(committing_db)
    records[0]["expected"]["min_yoe"] = 4                             # the human says the model's None is wrong
    records[0]["expected"]["skills"].append("Excel")
    gold.save_gold("cib", records)
    report, details, _ = gold.evaluate("cib", gold.predict_stored(committing_db, "cib", ["A"]))
    assert report["fields"]["min_yoe"]["accuracy"] == 0.0 and report["fields"]["skills"]["recall"] == 0.5
    errors = gold.format_errors(details)
    assert "MISSING excel" in errors and "min_yoe: got None, expected 4" in errors


def test_a_gold_posting_with_no_extraction_counts_as_all_missed(committing_db, gold_dir):
    records = verified_gold(committing_db)
    report, _, missing = gold.evaluate("cib", {}, records)
    assert missing == 1 and report["perfect"] == 0 and report["fields"]["skills"]["recall"] == 0.0


def test_rerun_uses_the_current_prompt_on_the_gold_text_without_writing(committing_db, gold_dir):
    records = verified_gold(committing_db)
    llm = FakeLLM()
    preds = gold.predict_rerun(gold.verified_only(records), "cib", llm)
    assert llm.calls == 1 and "Compliance" in llm.systems[0]          # the registered CIB prompt was used
    report, _, _ = gold.evaluate("cib", preds, records)
    assert report["perfect_rate"] == 1.0
    cur = committing_db.cursor()
    cur.execute("SELECT count(*) FROM jobs")
    assert cur.fetchone()[0] == 2                                     # nothing was written


def test_rerun_with_a_failing_model_answer_leaves_the_posting_unpredicted(committing_db, gold_dir):
    records = verified_gold(committing_db)
    assert gold.predict_rerun(gold.verified_only(records), "cib", FakeLLM("not json")) == {}


# ── command line ──
@pytest.fixture
def cli_db(committing_db, gold_dir, monkeypatch):
    monkeypatch.setattr(database.connection, "get_connection", lambda: committing_db)
    return committing_db


def test_cli_sample_then_score_needs_a_human_to_verify_first(cli_db, capsys):
    build_pipeline_state(cli_db)
    assert main(["sample", "--source", "cib", "-n", "5"]) == 0
    assert "verified" in capsys.readouterr().out
    assert main(["score", "--source", "cib"]) == 1                     # nothing verified yet
    records = gold.load_gold("cib")
    records[0]["verified"] = True
    gold.save_gold("cib", records)
    assert main(["score", "--source", "cib"]) == 0
    assert "1 verified postings, 1 fully correct" in capsys.readouterr().out


def test_cli_report_prints_health_and_json(cli_db, capsys):
    build_pipeline_state(cli_db)
    assert main(["report", "--source", "cib"]) == 0
    assert "extraction success" in capsys.readouterr().out
    assert main(["report", "--source", "cib", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["cib"]["jobs"] == 2
