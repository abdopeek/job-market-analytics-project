import json

import pytest

from transformers import extractor as ex
from transformers.prompts import NoPromptError

POSTING = """Job Purpose:
To manage the branch cash operations.
Key Accountabilities
Reporting
1. Raise issues to the supervisor
2. Prepare the monthly exception report in
a timely manner
Qualifications
Bachelor's degree in commerce
Good command of English and Arabic"""

# numbered lines produced from POSTING (see test_prepare_lines)
GOOD = {"purpose": [2], "responsibilities": [{"subsection": 4, "lines": [5, 6, 7]}],
        "qualifications": [9], "skills": [10], "headings": [1, 3, 8], "ignore": [], "wrapped": [7]}


# ── prepare_lines ──
def test_prepare_lines_drops_blanks_and_glues_markers():
    raw = "Title\n\n1.\nFirst duty\n•\nSecond duty\n​Zero width space"
    assert ex.prepare_lines(raw) == ["Title", "1. First duty", "• Second duty", "Zero width space"]


def test_prepare_lines_numbering_matches_fixture():
    assert len(ex.prepare_lines(POSTING)) == 10


# ── strip_marker ──
@pytest.mark.parametrize("text, out", [("1. Do work", "Do work"), ("• Do work", "Do work"),
                                       ("- Do work", "Do work"), ("Do work", "Do work"),
                                       ("2024 plan", "2024 plan")])
def test_strip_marker(text, out):
    assert ex.strip_marker(text) == out


# ── parse_json ──
def test_parse_json_handles_fences_and_think_blocks():
    text = '<think>hmm {not json}</think>\n```json\n{"a": 1}\n```'
    assert ex.parse_json(text) == {"a": 1}


def test_parse_json_without_object_raises():
    with pytest.raises(ValueError):
        ex.parse_json("sorry, no")


# ── assign ──
def test_assign_good_answer_has_no_problems():
    owner, groups, problems = ex.assign(GOOD, 10)
    assert problems == [] and owner[4] == "subsection" and groups == [(4, [5, 6, 7])]


def test_assign_reports_duplicates_and_missing_lines():
    bad = dict(GOOD, skills=[9], ignore=[])        # 9 twice, 10 missing
    _, _, problems = ex.assign(bad, 10)
    assert any("line 9 assigned twice" in p for p in problems)
    assert any("unassigned" in p and "10" in p for p in problems)


def test_assign_accepts_a_subsection_title_also_listed_as_a_heading():
    out = dict(GOOD, headings=[1, 3, 4, 8])        # line 4 is the subsection AND in headings
    owner, _, problems = ex.assign(out, 10)
    assert problems == [] and owner[4] == "subsection"


def test_assign_still_rejects_other_double_assignments():
    _, _, problems = ex.assign(dict(GOOD, headings=[1, 3, 5, 8]), 10)   # 5 is a responsibility line
    assert any("line 5 assigned twice" in p for p in problems)


def test_assign_out_of_range_raises():
    with pytest.raises(ValueError):
        ex.assign(dict(GOOD, skills=[99]), 10)


# ── convert ──
def test_convert_builds_sections_and_joins_wrapped_lines():
    lines = ex.prepare_lines(POSTING)
    parsed, problems = ex.convert(lines, GOOD)
    assert problems == []
    assert parsed["purpose"] == "To manage the branch cash operations."
    assert parsed["responsibilities"] == [
        {"subsection": "Reporting", "text": "Raise issues to the supervisor"},
        {"subsection": "Reporting", "text": "Prepare the monthly exception report in a timely manner"},
    ]
    assert parsed["qualifications"] == ["Bachelor's degree in commerce"]
    assert parsed["skills"] == ["Good command of English and Arabic"]


def test_convert_moves_heading_like_content_to_headings():
    lines = ["Qualifications", "Bachelor's degree", "Fluent English"]
    out = {"qualifications": [1, 2], "skills": [3], "responsibilities": []}
    parsed, _ = ex.convert(lines, out)
    assert parsed["qualifications"] == ["Bachelor's degree"]


def test_convert_flags_missing_responsibilities_and_heavy_ignoring():
    lines = ["Some purpose text here", "Apply now via our website at example dot com please", "Qualifications"]
    out = {"purpose": [1], "ignore": [2], "headings": [3], "responsibilities": []}
    _, problems = ex.convert(lines, out)
    assert "no responsibilities found" in problems
    assert any(p.startswith("ignored") for p in problems)


# ── process (with a scripted fake LLM) ──
def scripted(*replies):
    calls = []

    def call(system, user):
        calls.append(user)
        r = replies[min(len(calls) - 1, len(replies) - 1)]
        if isinstance(r, Exception):
            raise r
        return r if isinstance(r, str) else json.dumps(r)
    call.calls = calls
    return call


def test_process_success_first_try():
    call = scripted(GOOD)
    parsed, status, problems = ex.process(POSTING, "cib", call)
    assert status == ex.DONE_STATUS and problems == [] and len(call.calls) == 1
    assert parsed["purpose"]


def test_process_retries_with_problems_then_succeeds():
    call = scripted(dict(GOOD, skills=[]), GOOD)          # line 10 unassigned the first time
    _, status, _ = ex.process(POSTING, "cib", call)
    assert status == ex.DONE_STATUS and len(call.calls) == 2
    assert "previous attempt had the following problems" in call.calls[1]


def test_process_gives_up_as_needs_review():
    call = scripted("not json at all")
    parsed, status, problems = ex.process(POSTING, "cib", call)
    assert status == ex.REVIEW_STATUS and problems and len(call.calls) == ex.ATTEMPTS


def test_process_parser_bug_is_a_review_not_an_api_error(monkeypatch):
    def boom(lines, out):
        raise IndexError("list index out of range")
    monkeypatch.setattr(ex, "convert", boom)
    _, status, problems = ex.process(POSTING, "cib", scripted(GOOD))
    assert status == ex.REVIEW_STATUS and "IndexError" in problems[0]


def test_process_cut_off_reply_is_retried():
    call = scripted(ValueError("LLM response was too long"), GOOD)
    _, status, _ = ex.process(POSTING, "cib", call)
    assert status == ex.DONE_STATUS and len(call.calls) == 2


def test_process_api_error_is_not_a_review():
    _, status, problems = ex.process(POSTING, "cib", scripted(RuntimeError("503")))
    assert status == "error" and "503" in problems[0]


def test_process_short_posting_needs_review_without_calling_llm():
    call = scripted(GOOD)
    _, status, _ = ex.process("one\ntwo", "cib", call)
    assert status == ex.REVIEW_STATUS and call.calls == []


def test_build_system_adds_source_omissions():
    assert "Compliance" in ex.build_system("cib")
    assert "__EXTRA_OMIT__" not in ex.build_system("cib")


def test_a_source_without_a_prompt_is_refused_not_given_another_sources_prompt():
    with pytest.raises(NoPromptError, match="unknown-source"):
        ex.build_system("unknown-source")
