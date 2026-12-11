import json

import pytest

from transformers import extractor as ex
from transformers.prompts import NoPromptError

POSTING = """Job Purpose:
To manage the branch cash operations.
Qualifications
Bachelor's degree in commerce, 2-4 years in banking using Python and Power  BI.
CFA is preferred.
Good command of English and Arabic"""

GOOD = {"min_yoe": 2, "max_yoe": 4, "education_level": "bachelor", "certifications": ["CFA"],
        "skills": ["Python", "Power BI", "English", "Arabic"]}


# ── cleaning and the user message ──
def test_clean_posting_drops_blanks_invisibles_and_extra_spaces():
    raw = "Title\r\n\r\n  Zero\u200bwidth   space \n\xa0\nEnd"
    assert ex.clean_posting(raw) == "Title\nZerowidth space\nEnd"


def test_details_block_is_built_from_source_fields_and_omitted_when_empty():
    fields = {"experience_min": 1, "experience_max": None, "education": "Bachelor's Degree",
              "keywords": ["SQL", "Excel"]}
    assert ex.details_text(fields) == "experience_min: 1\neducation: Bachelor's Degree\nkeywords: SQL, Excel"
    assert ex.details_text(None) == "" and ex.details_text({"education": None}) == ""
    assert ex.build_user("posting", "") == "posting"
    assert ex.build_user("posting", "education: x") == "posting\n\nJob details from the site:\neducation: x"
    assert ex.build_user("posting", "education: x", "Sr. Admin") == (
        "Job title: Sr. Admin\n\nposting\n\nJob details from the site:\neducation: x")
    assert ex.build_user("posting", "", "  ") == "posting"          # blank title: no title line


def test_title_is_sent_first_but_is_not_evidence_for_a_skill():
    call = scripted({**GOOD, "skills": ["Kubernetes"]})              # appears only in the title
    _, status, problems = ex.process(POSTING, "cib", call, title="Kubernetes Engineer")
    assert call.calls[0].startswith("Job title: Kubernetes Engineer\n\nJob Purpose:")
    assert status == ex.REVIEW_STATUS and "skills not found" in problems[0]


# ── parse_json ──
def test_parse_json_handles_fences_and_think_blocks():
    text = '<think>hmm {not json}</think>\n```json\n{"a": 1}\n```'
    assert ex.parse_json(text) == {"a": 1}


def test_parse_json_without_object_raises():
    with pytest.raises(ValueError):
        ex.parse_json("sorry, no")


# ── validate ──
def check(out, text=POSTING):
    return ex.validate(out, text)


def test_good_answer_has_no_problems():
    parsed, problems = check(GOOD)
    # English/Arabic move to languages; skills_raw keeps the model's full list
    assert problems == [] and parsed["skills"] == ["Python", "Power BI"]
    assert parsed["languages"] == ["English", "Arabic"] and parsed["skills_raw"] == GOOD["skills"]


def test_skill_not_in_the_posting_is_a_problem():
    _, problems = check(dict(GOOD, skills=["Python", "Kubernetes"]))
    assert len(problems) == 1 and "Kubernetes" in problems[0] and "Python" not in problems[0]


def test_skill_only_in_the_job_details_keywords_is_fine():
    text = POSTING + "\nkeywords: Tableau, Excel"
    assert check(dict(GOOD, skills=["Tableau"]), text)[1] == []


def test_case_and_whitespace_differences_are_fine():
    assert check(dict(GOOD, skills=["power bi", "PYTHON"]))[1] == []    # posting has "Power  BI"


def test_preferred_certification_is_accepted_and_invented_one_is_not():
    assert check(dict(GOOD, certifications=["CFA"]))[1] == []
    assert "PMP" in check(dict(GOOD, certifications=["PMP"]))[1][0]


def test_generic_skill_words_are_dropped_but_real_skills_kept():
    text = POSTING + "\nkeywords: Development, Product Management, Design Patterns"
    parsed, problems = check(dict(GOOD, skills=["Python", "DEVELOPMENT", " design ", "Sales", "Product Management",
                                                "Design Patterns"]), text)
    assert problems == [] and parsed["skills"] == ["Python", "Product Management", "Design Patterns"]


def test_process_succeeds_when_the_model_returns_a_generic_skill_not_in_the_text():
    call = scripted(dict(GOOD, skills=["Python", "Marketing"]))     # "Marketing" is not in POSTING
    parsed, status, _ = ex.process(POSTING, "cib", call)
    assert status == ex.DONE_STATUS and parsed["skills"] == ["Python"] and len(call.calls) == 1


def test_duplicate_skills_are_dropped_silently():
    parsed, problems = check(dict(GOOD, skills=["Python", "python", " Python "]))
    assert problems == [] and parsed["skills"] == ["Python"]


@pytest.mark.parametrize("bad", [41, -1, "3", 2.5, True])
def test_bad_years_are_a_problem(bad):
    assert any("min_yoe" in p for p in check(dict(GOOD, min_yoe=bad, max_yoe=None))[1])


def test_years_at_the_edges_and_null_are_fine():
    assert check(dict(GOOD, min_yoe=0, max_yoe=40))[1] == []
    assert check(dict(GOOD, min_yoe=None, max_yoe=None))[1] == []


def test_min_greater_than_max_is_a_problem():
    assert any("greater than" in p for p in check(dict(GOOD, min_yoe=5, max_yoe=2))[1])


def test_bad_education_is_a_problem_and_null_is_fine():
    assert any("education_level" in p for p in check(dict(GOOD, education_level="degree"))[1])
    assert check(dict(GOOD, education_level=None))[1] == []


def test_wrong_shapes_are_problems_not_crashes():
    assert check(["not", "an", "object"])[1]
    assert any("skills" in p for p in check(dict(GOOD, skills="Python"))[1])
    assert any("certifications" in p for p in check(dict(GOOD, certifications=[1]))[1])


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


def test_process_success_first_try_and_sends_posting_plus_details():
    call = scripted(GOOD)
    parsed, status, problems = ex.process(POSTING, "wuzzuf", call, {"education": "Bachelor's Degree"})
    assert status == ex.DONE_STATUS and problems == [] and parsed["skills"] == ["Python", "Power BI"] and parsed["languages"] == ["English", "Arabic"] and len(call.calls) == 1
    assert call.calls[0].startswith("Job Purpose:") and call.calls[0].endswith(
        "Job details from the site:\neducation: Bachelor's Degree")


def test_process_without_source_fields_has_no_details_block():
    call = scripted(GOOD)
    ex.process(POSTING, "cib", call)
    assert "Job details" not in call.calls[0]


def test_process_retries_with_problems_then_succeeds():
    call = scripted(dict(GOOD, skills=["Kubernetes"]), GOOD)
    _, status, _ = ex.process(POSTING, "cib", call)
    assert status == ex.DONE_STATUS and len(call.calls) == 2
    assert "previous attempt had the following problems" in call.calls[1] and "Kubernetes" in call.calls[1]


def test_process_two_bad_replies_need_review():
    call = scripted(dict(GOOD, min_yoe=99))
    parsed, status, problems = ex.process(POSTING, "cib", call)
    assert status == ex.REVIEW_STATUS and "min_yoe" in problems[0] and len(call.calls) == ex.ATTEMPTS


def test_process_not_json_needs_review():
    call = scripted("not json at all")
    _, status, problems = ex.process(POSTING, "cib", call)
    assert status == ex.REVIEW_STATUS and problems and len(call.calls) == ex.ATTEMPTS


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


def test_a_source_without_a_prompt_is_refused_not_given_another_sources_prompt():
    with pytest.raises(NoPromptError, match="unknown-source"):
        ex.build_system("unknown-source")


# ── whole-word matching for ASCII items ──
@pytest.mark.parametrize("item, text, ok", [
    ("R", "we need required skills", False), ("R", "Skills: R, Python", True),
    ("Go", "a good team", False), ("Go", "Python and Go.", True),
    ("C#", "knowledge of C# and SQL", True), (".NET", "ASP.NET or .NET core", True),
    ("Node.js", "React and Node.js", True),
    ("المحاسبة", "خبرة في والمحاسبة المالية", True),     # Arabic prefix و is attached: plain substring
    ("SQL", "اجادة والSQL", True),                         # Arabic prefix glued onto an English skill
])
def test_skill_matching_is_by_whole_word_for_ascii_only(item, text, ok):
    _, problems = ex.validate(dict(GOOD, skills=[item], certifications=[]), text)
    assert (problems == []) is ok


# ── G2 round 3: fragment stoplist and years from the site box ──
def test_fragment_skills_are_dropped_but_longer_phrases_are_kept():
    posting = "We need web, functional and manual skills: Web Development, manual testing, functional testing, Python."
    out = dict(GOOD, certifications=[], skills=["web", "Functional", "manual", "Web Development", "manual testing",
                             "functional testing", "Python"])
    parsed, problems = ex.validate(out, posting)
    assert problems == [] and parsed["skills"] == ["Web Development", "manual testing", "functional testing", "Python"]


NO_YEARS = dict(GOOD, min_yoe=None, max_yoe=None)


@pytest.mark.parametrize("box, model, expected", [
    ({"experience_min": 3, "experience_max": 5}, NO_YEARS, (3, 5)),
    ({"experience_min": 3, "experience_max": None}, NO_YEARS, (3, None)),
    ({"experience_min": None, "experience_max": 2}, NO_YEARS, (0, 2)),                  # "up to 2" = 0-2
    ({"experience_min": 3, "experience_max": 5}, dict(GOOD, min_yoe=2, max_yoe=None), (2, None)),   # model wins
    (None, NO_YEARS, (None, None)),
    ({"experience_min": 50, "experience_max": None}, NO_YEARS, (None, None)),           # out of range
    ({"experience_min": "3", "experience_max": None}, NO_YEARS, (None, None)),          # not an int
    ({"experience": "سنتان-5 سنوات خبرة"}, NO_YEARS, (None, None)),                     # Forasna text: not parsed
])
def test_years_fall_back_to_the_site_box_only_when_the_model_found_none(box, model, expected):
    parsed, status, _ = ex.process(POSTING, "wuzzuf", scripted(model), box)
    assert status == ex.DONE_STATUS and (parsed["min_yoe"], parsed["max_yoe"]) == expected
    assert bool(parsed.get("years_from_box")) == (expected != (model["min_yoe"], model["max_yoe"]))


# ── skill noise filter (G2 round 3) ──
def kept_skills(skills, text="Python SQL Odoo accounting module AWS iOS Windows"):
    parsed, _ = ex.validate(dict(GOOD, skills=skills, certifications=[]), text)
    return parsed["skills"]


def test_plural_forms_of_stop_words_are_dropped():
    assert kept_skills(["integrations", "Bugs", "functions", "Integration"], "integrations bugs functions") == []


def test_real_skills_survive_the_s_stripping():
    real = ["AWS", "iOS", "Windows", "Pandas", "Kubernetes", "Analytics", "Relational databases",
            "incident response", "SAP CO", "Odoo accounting"]
    assert kept_skills(real, " ".join(real)) == real


def test_arabic_generic_words_dropped():
    text = "البرامج التطبيقات الإنترنت الحاسب الآلي"
    assert kept_skills(["البرامج", "التطبيقات", "الإنترنت", "الحاسب الآلي"], text) == []


def test_degree_fields_scopus_and_fragments_dropped():
    names = ["Computer Science", "Business Administration", "Information Systems", "Scopus", "ISI",
             "relational", "OS", "incident", "CO", "selection", "frameworks", "validation"]
    assert kept_skills(names, " ".join(names)) == []


def test_accounting_dropped_only_when_degree_only():
    assert kept_skills(["Accounting"], "Bachelor in accounting or finance") == []
    assert kept_skills(["Accounting"], "Bachelor in accounting\nYou will do accounting for clients") == ["Accounting"]


def test_skill_filter_report_counts():
    rows = [(["bugs", "Python", "OS"], "bugs Python OS", None),
            (["bug", "Accounting"], "Bachelor of accounting. bug", None),
            (["Python"], "Python", None)]
    rep = ex.skill_filter_report(rows)
    assert rep["cut_word"] == {"items": 2, "postings": 2, "top": [("bugs", 1), ("bug", 1)]}
    assert rep["fragment"]["items"] == 1 and rep["accounting_degree_only"]["postings"] == 1


def test_languages_move_out_of_skills_whole_items_only():
    items = ["Python", "english", "اللغة العربية", "الانجليزية", "Technical English", "ENGLISH",
             "teaching Arabic", "Arabic typography", "Large Language Models", "query languages"]
    skills, languages, dropped = ex.postprocess_skills(items, "")
    assert languages == ["english", "اللغة العربية", "الانجليزية", "Technical English"]   # as written, no repeats
    assert skills == ["Python", "teaching Arabic", "Arabic typography", "Large Language Models", "query languages"]
    assert dropped == []


def test_a_language_must_appear_in_the_text_like_any_skill():
    _, problems = check(dict(GOOD, skills=["Python", "French"]))
    assert "French" in problems[0]


def test_language_requirement_sentences_become_language_names():
    skills, languages, _ = ex.postprocess_skills(
        ["English", "Good command of English and Arabic languages", "Very Good Command of French ( B1)",
         "عربي", "English prompt-writing", "Arabic typography", "Large Language Models"], "")
    assert languages == ["English", "Arabic", "French", "عربي"]     # no repeats across exact and sentence items
    assert skills == ["English prompt-writing", "Arabic typography", "Large Language Models"]
