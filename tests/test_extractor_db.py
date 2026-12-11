import json

import psycopg2
import pytest
from conftest import TEST_DB
from test_extractor import GOOD, POSTING

from dataclasses import replace

from data_collectors.target import is_target
from database.hashing import content_hash
from transformers import extractor as ex
from transformers import prompts
from transformers.prompts import NoPromptError, SourcePrompt, get_prompt

OTHER_POSTING = POSTING.replace("branch cash operations", "branch lending operations")


class FakeLLM:
    """Counts calls and answers with a scripted reply (or raises it)."""
    def __init__(self, reply=GOOD):
        self.reply, self.calls, self.systems = reply, 0, []

    def __call__(self, system, user):
        self.calls += 1
        self.systems.append(system)
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply if isinstance(self.reply, str) else json.dumps(self.reply)


def bump_prompt(monkeypatch, source, version="v99"):
    monkeypatch.setitem(prompts.PROMPTS, source, replace(prompts.PROMPTS[source], version=version))


def add_prompt(monkeypatch, source, marker="", version="v1"):
    """Register a second source's prompt for the duration of a test."""
    template = prompts.CIB_TEMPLATE + (f"\n{marker}" if marker else "")
    monkeypatch.setitem(prompts.PROMPTS, source, SourcePrompt(source, version, template))


def add_raw(conn, external_id, text=POSTING, status="complete", title="DATA ANALYST - Tanta Branch",
            location="Egypt-Gharbia-TANTA", source="cib", claimed="NULL", fields=None):
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO raw_jobs (source, external_id, title, company, location, description, content_hash, "
        "parse_status, is_target, source_fields, claimed_at) "
        f"VALUES (%s, %s, %s, 'Bank', %s, %s, %s, %s, %s, %s, {claimed}) RETURNING id",
        (source, external_id, title, location, text, content_hash(text), status, is_target(title),
         json.dumps(fields) if fields else None))
    conn.commit()
    return cur.fetchone()[0]


def status_of(conn, raw_id):
    cur = conn.cursor()
    cur.execute("SELECT parse_status, claimed_at FROM raw_jobs WHERE id = %s", (raw_id,))
    return cur.fetchone()


def job_row(conn, raw_id):
    cur = conn.cursor()
    cur.execute("SELECT title, location, skills, min_yoe, education_level, duplicate_of, content_hash, "
                "prompt_version, certifications FROM jobs WHERE raw_job_id = %s", (raw_id,))
    return cur.fetchone()


# ── the happy path ──
def test_run_extracts_a_ready_row_with_cleaned_title_and_location(committing_db):
    rid = add_raw(committing_db, "A")
    llm = FakeLLM()
    counts = ex.run(conn=committing_db, call=llm)
    assert dict(counts) == {"extracted": 1} and llm.calls == 1
    title, location, skills, min_yoe, edu, dup, h, prompt, certs = job_row(committing_db, rid)
    assert (title, location) == ("DATA ANALYST - Tanta Branch", "Gharbia")            # cleaned in jobs ...
    assert skills == ["Python", "Power BI"] and certs == ["CFA"] and min_yoe == 2 and edu == "bachelor" and dup is None
    assert h == content_hash(POSTING) and prompt == get_prompt("cib").version
    assert status_of(committing_db, rid) == ("extracted", None)
    cur = committing_db.cursor()
    cur.execute("SELECT title, location FROM raw_jobs WHERE id = %s", (rid,))
    assert cur.fetchone() == ("DATA ANALYST - Tanta Branch", "Egypt-Gharbia-TANTA")   # ... raw stays as scraped


def test_running_twice_never_calls_the_model_again(committing_db):
    add_raw(committing_db, "A")
    add_raw(committing_db, "B", text=OTHER_POSTING)
    llm = FakeLLM()
    ex.run(conn=committing_db, call=llm)
    assert llm.calls == 2
    again = ex.run(conn=committing_db, call=llm)
    assert dict(again) == {} and llm.calls == 2


def test_limit_only_processes_that_many(committing_db):
    ids = [add_raw(committing_db, f"J{i}", text=POSTING.replace("branch cash", f"branch {i} cash")) for i in range(3)]
    ex.run(limit=2, conn=committing_db, call=FakeLLM())
    assert [status_of(committing_db, i)[0] for i in ids] == ["extracted", "extracted", "complete"]


def test_source_filter(committing_db, monkeypatch):
    add_prompt(monkeypatch, "other")
    a = add_raw(committing_db, "A", source="cib")
    b = add_raw(committing_db, "B", source="other", text=OTHER_POSTING)
    ex.run(source="other", conn=committing_db, call=FakeLLM())
    assert status_of(committing_db, a)[0] == "complete" and status_of(committing_db, b)[0] == "extracted"


def test_new_rows_leave_the_old_columns_null(committing_db):
    rid = add_raw(committing_db, "A")
    ex.run(conn=committing_db, call=FakeLLM())
    cur = committing_db.cursor()
    cur.execute("SELECT purpose, responsibilities, qualifications, qual_flags, derived_version, model "
                "FROM jobs WHERE raw_job_id = %s", (rid,))
    assert cur.fetchone() == (None, None, None, None, None, ex.MODEL)


def test_the_job_details_box_reaches_the_prompt(committing_db):
    add_raw(committing_db, "A", fields={"education": "Bachelor's Degree", "keywords": ["Tableau"]})
    seen = []

    def llm(system, user):
        seen.append(user)
        return json.dumps(dict(GOOD, skills=["Tableau"]))       # only in the keyword tags: allowed
    assert dict(ex.run(conn=committing_db, call=llm)) == {"extracted": 1}
    # jsonb does not keep key order, so check the block and each line separately
    assert "Job details from the site:" in seen[0] and "keywords: Tableau" in seen[0] and "education: Bachelor's Degree" in seen[0]


def test_claim_next_returns_source_fields(committing_db):
    add_raw(committing_db, "A", fields={"education": "x"})
    row = ex.claim_next(committing_db.cursor())
    assert row[3] == {"education": "x"}


def test_a_reply_that_breaks_the_rules_twice_is_needs_review(committing_db):
    rid = add_raw(committing_db, "A")
    llm = FakeLLM(dict(GOOD, skills=["Kubernetes"]))
    assert dict(ex.run(conn=committing_db, call=llm)) == {"needs_review": 1} and llm.calls == ex.ATTEMPTS
    assert job_row(committing_db, rid) is None


# ── dedup ──
def test_identical_text_is_extracted_once_and_reused(committing_db):
    first = add_raw(committing_db, "A", title="DATA ANALYST - Tanta Branch")
    second = add_raw(committing_db, "B", title="DATA ANALYST - Tanta Branch", location="Egypt-Qalyubia-BANHA")
    llm = FakeLLM()
    counts = ex.run(conn=committing_db, call=llm)
    assert dict(counts) == {"extracted": 1, "reused": 1} and llm.calls == 1
    reused = job_row(committing_db, second)
    assert reused[5] == first                                     # duplicate_of
    assert reused[1] == "Qalyubia"                                # its own location, not the original's
    assert reused[2] == job_row(committing_db, first)[2]          # same labels
    assert reused[8] == job_row(committing_db, first)[8]          # jsonb copied intact
    assert reused[3] == 2 and reused[4] == "bachelor"
    assert status_of(committing_db, second)[0] == "extracted"


def test_a_new_prompt_version_does_not_reuse_old_extractions(committing_db, monkeypatch):
    add_raw(committing_db, "A")
    ex.run(conn=committing_db, call=FakeLLM())
    bump_prompt(monkeypatch, "cib")
    rid = add_raw(committing_db, "B")
    llm = FakeLLM()
    ex.run(conn=committing_db, call=llm)
    assert llm.calls == 1 and job_row(committing_db, rid)[5] is None


def test_jobs_extracted_before_hashing_get_their_hash_backfilled_and_become_reusable(committing_db):
    first = add_raw(committing_db, "A")
    ex.run(conn=committing_db, call=FakeLLM())
    cur = committing_db.cursor()
    cur.execute("UPDATE jobs SET content_hash = NULL")            # as if extracted before hashing existed
    committing_db.commit()
    add_raw(committing_db, "B")
    llm = FakeLLM()
    counts = ex.run(conn=committing_db, call=llm)
    assert dict(counts) == {"reused": 1} and llm.calls == 0
    assert job_row(committing_db, first)[6] == content_hash(POSTING)


# ── errors and retries ──
def test_api_error_releases_the_row_so_a_later_run_retries_it(committing_db):
    rid = add_raw(committing_db, "A")
    counts = ex.run(conn=committing_db, call=FakeLLM(RuntimeError("503 overloaded")))
    assert dict(counts) == {"error": 1}
    assert status_of(committing_db, rid) == ("complete", None)
    assert job_row(committing_db, rid) is None
    counts = ex.run(conn=committing_db, call=FakeLLM())
    assert dict(counts) == {"extracted": 1}


def test_run_stops_after_too_many_errors_in_a_row(committing_db, monkeypatch):
    monkeypatch.setattr(ex, "MAX_CONSECUTIVE_ERRORS", 2)
    for i in range(4):
        add_raw(committing_db, f"J{i}", text=POSTING.replace("branch cash", f"branch {i} cash"))
    llm = FakeLLM(RuntimeError("boom"))
    counts = ex.run(conn=committing_db, call=llm)
    assert counts["error"] == 2 and llm.calls == 2


def test_bad_model_answers_become_needs_review_with_a_failure_record(committing_db):
    rid = add_raw(committing_db, "A")
    counts = ex.run(conn=committing_db, call=FakeLLM("not json"))
    assert dict(counts) == {"needs_review": 1}
    assert status_of(committing_db, rid)[0] == "needs_review" and job_row(committing_db, rid) is None
    cur = committing_db.cursor()
    cur.execute("SELECT prompt_version, problems FROM extraction_failures WHERE raw_job_id = %s", (rid,))
    version, problems = cur.fetchone()
    assert version == get_prompt("cib").version and problems


def test_retry_review_waits_for_a_newer_prompt_then_success_clears_the_failure(committing_db, monkeypatch):
    rid = add_raw(committing_db, "A")
    ex.run(conn=committing_db, call=FakeLLM("not json"))
    cur = committing_db.cursor()

    assert ex.requeue_review(cur) == 0                            # same prompt already failed: do not loop
    bump_prompt(monkeypatch, "cib")
    assert ex.requeue_review(cur) == 1
    committing_db.commit()
    assert status_of(committing_db, rid)[0] == "complete"

    ex.run(conn=committing_db, call=FakeLLM())
    assert status_of(committing_db, rid)[0] == "extracted"
    cur.execute("SELECT count(*) FROM extraction_failures")
    assert cur.fetchone()[0] == 0                                 # stale failure cleared


def test_review_rows_without_a_failure_record_are_requeued(committing_db):
    rid = add_raw(committing_db, "A", status="needs_review")      # legacy row from before failures were recorded
    cur = committing_db.cursor()
    assert ex.requeue_review(cur) == 1
    committing_db.commit()
    assert status_of(committing_db, rid)[0] == "complete"


def test_requeue_old_requeues_only_rows_made_by_an_older_prompt(committing_db, monkeypatch):
    old = add_raw(committing_db, "A")
    ex.run(conn=committing_db, call=FakeLLM())
    cur = committing_db.cursor()
    assert ex.requeue_old(cur) == 0                               # made by the current prompt: left alone
    bump_prompt(monkeypatch, "cib")
    not_target = add_raw(committing_db, "B", text=OTHER_POSTING, status="extracted")
    cur.execute("UPDATE raw_jobs SET is_target = FALSE WHERE id = %s", (not_target,))
    assert ex.requeue_old(cur) == 1
    committing_db.commit()
    assert status_of(committing_db, old)[0] == "complete" and status_of(committing_db, not_target)[0] == "extracted"
    ex.run(conn=committing_db, call=FakeLLM())
    assert status_of(committing_db, old)[0] == "extracted" and job_row(committing_db, old)[7] == "v99"


# ── claims ──
def test_claim_next_skips_a_row_another_run_holds(committing_db):
    rid = add_raw(committing_db, "A")
    other = psycopg2.connect(**TEST_DB)
    try:
        ocur = other.cursor()
        ocur.execute("SELECT id FROM raw_jobs WHERE id = %s FOR UPDATE", (rid,))   # the other run is mid-claim
        cur = committing_db.cursor()
        assert ex.claim_next(cur) is None                         # skipped instead of blocking or double-claiming
        committing_db.rollback()
    finally:
        other.rollback()
        other.close()
    cur = committing_db.cursor()
    assert ex.claim_next(cur)[0] == rid                           # free again once the other run lets go


def test_claim_next_marks_the_row_and_honours_skip_ids(committing_db):
    a = add_raw(committing_db, "A")
    b = add_raw(committing_db, "B", text=OTHER_POSTING)
    cur = committing_db.cursor()
    assert ex.claim_next(cur, skip_ids={a})[0] == b
    committing_db.commit()
    status, claimed_at = status_of(committing_db, b)
    assert status == "extracting" and claimed_at is not None
    assert ex.claim_next(cur) [0] == a                            # b is claimed, so only a is left
    assert ex.claim_next(cur) is None


def test_stale_claims_are_released_but_fresh_ones_are_not(committing_db):
    stale = add_raw(committing_db, "A", status="extracting", claimed="now() - interval '2 hours'")
    fresh = add_raw(committing_db, "B", status="extracting", text=OTHER_POSTING, claimed="now()")
    llm = FakeLLM()
    counts = ex.run(conn=committing_db, call=llm)
    assert dict(counts) == {"extracted": 1} and llm.calls == 1
    assert status_of(committing_db, stale)[0] == "extracted"
    assert status_of(committing_db, fresh)[0] == "extracting"     # someone may still be working on it


# ── one prompt per source ──
def test_each_source_is_labeled_with_its_own_prompt(committing_db, monkeypatch):
    add_prompt(monkeypatch, "other", marker="OTHER-SOURCE-MARKER")
    add_raw(committing_db, "A", source="cib")
    add_raw(committing_db, "B", source="other", text=OTHER_POSTING)
    llm = FakeLLM()
    ex.run(conn=committing_db, call=llm)
    assert llm.calls == 2
    with_marker = [s for s in llm.systems if "OTHER-SOURCE-MARKER" in s]
    assert len(with_marker) == 1 and any("bank CIB" in s for s in llm.systems if s not in with_marker)


def test_identical_text_from_two_sources_is_never_reused_across_them(committing_db, monkeypatch):
    add_prompt(monkeypatch, "other")
    a = add_raw(committing_db, "A", source="cib")
    b = add_raw(committing_db, "B", source="other")               # same text, different source and prompt
    llm = FakeLLM()
    counts = ex.run(conn=committing_db, call=llm)
    assert dict(counts) == {"extracted": 2} and llm.calls == 2
    assert job_row(committing_db, b)[5] is None


def test_rows_of_a_source_with_no_prompt_are_left_alone(committing_db):
    cib = add_raw(committing_db, "A", source="cib")
    orphan = add_raw(committing_db, "B", source="nopromptyet", text=OTHER_POSTING)
    llm = FakeLLM()
    counts = ex.run(conn=committing_db, call=llm)
    assert dict(counts) == {"extracted": 1} and llm.calls == 1
    assert status_of(committing_db, orphan) == ("complete", None)  # waiting for its prompt, not mislabeled
    assert ex.count_without_prompt(committing_db.cursor()) == {"nopromptyet": 1}
    with pytest.raises(NoPromptError):
        ex.run(source="nopromptyet", conn=committing_db, call=llm)


def test_requeue_review_uses_each_sources_own_prompt_version(committing_db, monkeypatch):
    add_prompt(monkeypatch, "other")
    a = add_raw(committing_db, "A", source="cib")
    b = add_raw(committing_db, "B", source="other", text=OTHER_POSTING)
    ex.run(conn=committing_db, call=FakeLLM("not json"))          # both fail under their v1 prompts
    cur = committing_db.cursor()
    assert ex.requeue_review(cur) == 0
    bump_prompt(monkeypatch, "other")                             # only the 'other' prompt changes
    assert ex.requeue_review(cur) == 1
    committing_db.commit()
    assert status_of(committing_db, a)[0] == "needs_review" and status_of(committing_db, b)[0] == "complete"


# ── target filter: only data/tech postings reach the LLM ──
def test_non_target_postings_stay_queued_and_cost_no_model_call(committing_db):
    target = add_raw(committing_db, "A", title="Data Analyst")
    other = add_raw(committing_db, "B", title="Teller", text=OTHER_POSTING)
    entry = add_raw(committing_db, "C", title="Data Entry Clerk", text=OTHER_POSTING + " x")
    llm = FakeLLM()
    counts = ex.run(conn=committing_db, call=llm)
    assert dict(counts) == {"extracted": 1} and llm.calls == 1
    assert status_of(committing_db, target)[0] == "extracted"
    assert status_of(committing_db, other)[0] == status_of(committing_db, entry)[0] == "complete"   # kept, not dropped


def test_run_classifies_rows_that_were_never_classified(committing_db):
    cur = committing_db.cursor()
    cur.execute("INSERT INTO raw_jobs (source, external_id, title, description, content_hash, parse_status) "
                "VALUES ('cib', 'N', 'SQL Developer', %s, %s, 'complete')", (POSTING, content_hash(POSTING)))
    committing_db.commit()                            # is_target is NULL, as for rows collected before the filter
    assert dict(ex.run(conn=committing_db, call=FakeLLM())) == {"extracted": 1}


def test_a_title_change_reclassifies_existing_rows(committing_db, monkeypatch):
    rid = add_raw(committing_db, "A", title="Studio Manager")
    cur = committing_db.cursor()
    assert ex.classify_targets(cur) == 0              # add_raw already stored False
    cur.execute("UPDATE raw_jobs SET title = 'Data Analyst' WHERE id = %s", (rid,))
    assert ex.classify_targets(cur) == 1              # the title now says tech
    cur.execute("SELECT is_target FROM raw_jobs WHERE id = %s", (rid,))
    assert cur.fetchone()[0] is True
    assert ex.classify_targets(cur) == 0              # nothing changed: nothing written


# ───────────── token usage / cost ─────────────

def test_cost_usd_uses_the_peak_prices():
    # 1M hit tokens + 1M miss + 1M output = 0.006 + 0.30 + 1.20
    assert ex.cost_usd(1_000_000, 1_000_000, 1_000_000) == pytest.approx(1.506)
    assert ex.cost_usd(0, 0, 0) == 0


class UsageLLM(FakeLLM):
    """A fake that, like make_llm()'s call, records one usage dict per call."""
    def __init__(self, reply=GOOD):
        super().__init__(reply)
        self.usages = []

    def __call__(self, system, user):
        self.usages.append({"prompt": 1000, "hit": 200, "miss": 800, "completion": 100})
        return super().__call__(system, user)


def test_run_records_usage_per_call_and_totals(committing_db):
    rid = add_raw(committing_db, "A")
    ex.run(conn=committing_db, call=UsageLLM())
    cur = committing_db.cursor()
    cur.execute("SELECT raw_job_id, source, prompt_tokens, cache_hit_tokens, cache_miss_tokens, "
                "completion_tokens, cost_usd FROM llm_usage")
    row = cur.fetchall()
    expected = ex.cost_usd(200, 800, 100)
    assert len(row) == 1 and row[0][:6] == (rid, "cib", 1000, 200, 800, 100)
    assert float(row[0][6]) == pytest.approx(expected)


def test_retries_count_as_separate_calls(committing_db):
    add_raw(committing_db, "A")
    ex.run(conn=committing_db, call=UsageLLM("not json"))     # fails both attempts
    cur = committing_db.cursor()
    cur.execute("SELECT count(*) FROM llm_usage")
    assert cur.fetchone()[0] == ex.ATTEMPTS


def test_a_fake_without_usage_records_nothing(committing_db):
    add_raw(committing_db, "A")
    ex.run(conn=committing_db, call=FakeLLM())
    cur = committing_db.cursor()
    cur.execute("SELECT count(*) FROM llm_usage")
    assert cur.fetchone()[0] == 0


def usage_rows(conn):
    cur = conn.cursor()
    cur.execute("SELECT raw_job_id, prompt_tokens FROM llm_usage ORDER BY id")
    return cur.fetchall()


def fake_openai(monkeypatch, usage, finish_reason="stop"):
    """Replace the OpenAI client class so make_llm() gets a canned response. No network."""
    from types import SimpleNamespace as NS
    response = NS(usage=usage, choices=[NS(finish_reason=finish_reason, message=NS(content="{}"))])
    client = NS(chat=NS(completions=NS(create=lambda **kw: response)))
    monkeypatch.setattr(ex, "OpenAI", lambda **kw: client)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "fake-key")   # make_llm needs one; the client is faked
    return ex.make_llm()


def test_make_llm_records_deepseek_cache_fields(monkeypatch):
    from types import SimpleNamespace as NS
    call = fake_openai(monkeypatch, NS(prompt_tokens=1000, completion_tokens=50,
                                       prompt_cache_hit_tokens=300, prompt_cache_miss_tokens=700))
    assert call("s", "u") == "{}"
    assert call.usages == [{"prompt": 1000, "hit": 300, "miss": 700, "completion": 50}]


def test_make_llm_without_cache_fields_counts_all_prompt_as_miss(monkeypatch):
    from types import SimpleNamespace as NS
    call = fake_openai(monkeypatch, NS(prompt_tokens=1000, completion_tokens=50))
    call("s", "u")
    assert call.usages == [{"prompt": 1000, "hit": 0, "miss": 1000, "completion": 50}]


def test_make_llm_records_usage_of_a_cut_off_reply(monkeypatch):
    from types import SimpleNamespace as NS
    call = fake_openai(monkeypatch, NS(prompt_tokens=10, completion_tokens=5), finish_reason="length")
    with pytest.raises(ValueError):
        call("s", "u")
    assert len(call.usages) == 1


def test_api_error_after_a_retry_saves_both_calls_and_releases_the_claim(committing_db):
    rid = add_raw(committing_db, "A")

    # 1st call fails with ValueError (the model gets a retry), 2nd with RuntimeError (an API error)
    seq = [ValueError("too long"), RuntimeError("network down")]

    def scripted(system, user):
        scripted.usages.append({"prompt": 1000, "hit": 0, "miss": 1000, "completion": 10})
        raise seq.pop(0)
    scripted.usages = []

    counts = ex.run(conn=committing_db, call=scripted, limit=1)
    assert dict(counts) == {"error": 1}
    assert usage_rows(committing_db) == [(rid, 1000), (rid, 1000)]
    assert status_of(committing_db, rid) == ("complete", None)
    assert scripted.usages == []


def test_usage_is_saved_once_when_saving_the_posting_fails(committing_db, monkeypatch):
    rid = add_raw(committing_db, "A")
    monkeypatch.setattr(ex, "save_job", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("db hiccup")))
    call = UsageLLM()
    counts = ex.run(conn=committing_db, call=call, limit=1)
    assert dict(counts) == {"error": 1}
    assert usage_rows(committing_db) == [(rid, 1000)]
    assert status_of(committing_db, rid) == ("complete", None)
    assert call.usages == []


# ── spend cap and retry limit ──
def test_spend_stop_reason_checks_run_cap_and_account_budget():
    assert ex.spend_stop_reason(0.10, 1.00, 0.50) is None
    assert "run spend cap" in ex.spend_stop_reason(0.50, 1.00, 0.50)          # >= cap stops
    assert "account budget" in ex.spend_stop_reason(0.0, ex.BUDGET_USD - ex.SAFETY_MARGIN, 0.50)


def test_run_stops_before_the_next_claim_when_the_run_cap_is_reached(committing_db):
    ids = [add_raw(committing_db, f"J{i}", text=POSTING.replace("branch cash", f"branch {i} cash")) for i in range(3)]
    # each posting costs ~$0.0003 (see UsageLLM); a cap of $0.0001 is passed after the first one
    counts = ex.run(conn=committing_db, call=UsageLLM(), max_spend=0.0001)
    assert dict(counts) == {"extracted": 1}
    assert [status_of(committing_db, i) for i in ids] == [("extracted", None), ("complete", None), ("complete", None)]


def test_run_stops_when_cumulative_spend_is_near_the_account_budget(committing_db):
    rid = add_raw(committing_db, "A")
    cur = committing_db.cursor()
    cur.execute("INSERT INTO llm_usage (cost_usd) VALUES (%s)", (ex.BUDGET_USD - ex.SAFETY_MARGIN,))
    committing_db.commit()
    llm = UsageLLM()
    assert dict(ex.run(conn=committing_db, call=llm)) == {} and llm.calls == 0
    assert status_of(committing_db, rid) == ("complete", None)


def failures_of(conn, rid):
    cur = conn.cursor()
    cur.execute("SELECT failures FROM extraction_failures WHERE raw_job_id = %s", (rid,))
    return cur.fetchone()[0]


def test_failures_counter_increments_on_every_recorded_failure(committing_db):
    rid = add_raw(committing_db, "A")
    cur = committing_db.cursor()
    for expected in (1, 2, 3):
        ex.save_failure(cur, rid, ["bad"], "v1")
        assert failures_of(committing_db, rid) == expected


def test_requeue_review_skips_rows_with_three_failures_even_for_a_new_prompt(committing_db, monkeypatch):
    twice, thrice, legacy = (add_raw(committing_db, k, status="needs_review", text=POSTING + k) for k in "ABC")
    cur = committing_db.cursor()
    for _ in range(2):
        ex.save_failure(cur, twice, ["bad"], "old")
    for _ in range(3):
        ex.save_failure(cur, thrice, ["bad"], "old")
    cur.execute("UPDATE extraction_failures SET failures = NULL WHERE raw_job_id = %s", (twice,))   # NULL counts as 1
    ex.save_failure(cur, legacy, ["bad"], get_prompt("cib").version)     # failed on the current prompt: skipped too
    assert ex.requeue_review(cur) == 1                                   # only the NULL-failures row on an old prompt
    assert status_of(committing_db, twice)[0] == "complete"
    assert status_of(committing_db, thrice)[0] == "needs_review"
    assert status_of(committing_db, legacy)[0] == "needs_review"


def test_same_text_is_reused_only_when_the_title_is_the_same_too(committing_db):
    add_raw(committing_db, "A", title="Data Analyst")
    add_raw(committing_db, "B", title="Sr. Data Analyst")                     # same text, other title
    llm = FakeLLM()
    assert dict(ex.run(conn=committing_db, call=llm)) == {"extracted": 2} and llm.calls == 2
    add_raw(committing_db, "C", title="Sr. Data Analyst")                     # same text + same title as B
    assert dict(ex.run(conn=committing_db, call=llm)) == {"reused": 1} and llm.calls == 2


def test_same_text_is_reused_only_when_the_job_details_box_is_identical_too(committing_db):
    add_raw(committing_db, "A", fields={"education": "Bachelor's Degree"})
    add_raw(committing_db, "B", fields={"education": "Diploma"})               # same text, other box
    llm = FakeLLM()
    assert dict(ex.run(conn=committing_db, call=llm)) == {"extracted": 2} and llm.calls == 2
    add_raw(committing_db, "C", fields={"education": "Diploma"})               # same text + same box as B
    assert dict(ex.run(conn=committing_db, call=llm)) == {"reused": 1} and llm.calls == 2


def test_run_counts_rows_whose_years_came_from_the_site_box(committing_db):
    rid = add_raw(committing_db, "W", source="wuzzuf", fields={"experience_min": 3, "experience_max": 5})
    counts = ex.run(conn=committing_db, call=FakeLLM(dict(GOOD, min_yoe=None, max_yoe=None)))
    assert counts["extracted"] == 1 and counts["years_from_box"] == 1
    cur = committing_db.cursor()
    cur.execute("SELECT min_yoe, max_yoe FROM jobs WHERE raw_job_id = %s", (rid,))
    assert cur.fetchone() == (3, 5)


# ── stored-rows post-processing and the new columns ──
def jobs_row(conn, raw_id):
    cur = conn.cursor()
    cur.execute("SELECT skills, skills_raw, languages FROM jobs WHERE raw_job_id = %s", (raw_id,))
    return cur.fetchone()


def add_old_job(conn, external_id, skills):
    """A jobs row as the old code left it: skills only, skills_raw/languages NULL."""
    raw_id = add_raw(conn, external_id, status="extracted")
    cur = conn.cursor()
    cur.execute("INSERT INTO jobs (raw_job_id, source, skills) VALUES (%s, 'cib', %s::jsonb)",
                (raw_id, json.dumps(skills)))
    conn.commit()
    return raw_id


def test_new_extraction_and_reuse_carry_skills_raw_and_languages(committing_db):
    a, b = add_raw(committing_db, "A"), add_raw(committing_db, "B")
    ex.run(conn=committing_db, call=FakeLLM())
    expected = (["Python", "Power BI"], ["Python", "Power BI", "English", "Arabic"], ["English", "Arabic"])
    assert jobs_row(committing_db, a) == expected and jobs_row(committing_db, b) == expected   # B is a reuse


def test_postprocess_stored_sets_skills_raw_once_and_is_idempotent(committing_db):
    original = ["Python", "Power BI", "English", "عربي", "bugs", "teaching Arabic"]
    raw_id = add_old_job(committing_db, "A", original)
    stats = ex.postprocess_stored(committing_db)
    assert stats["examined"] == 1 and stats["updated"] == 1 and stats["moved_to_languages"] == 2
    skills, raw, languages = jobs_row(committing_db, raw_id)
    # "bugs" is dropped by a rule; the others are not in POSTING but the stored command does not re-check the text
    assert raw == original and languages == ["English", "عربي"]
    assert "bugs" not in skills and "English" not in skills and "teaching Arabic" in skills
    assert ex.postprocess_stored(committing_db)["updated"] == 0           # second run changes nothing
    assert jobs_row(committing_db, raw_id) == (skills, original, languages)


def test_postprocess_stored_dry_run_writes_nothing(committing_db):
    raw_id = add_old_job(committing_db, "A", ["Python", "English"])
    assert ex.postprocess_stored(committing_db, dry_run=True)["updated"] == 1
    assert jobs_row(committing_db, raw_id) == (["Python", "English"], None, None)
