import pytest

from transformers.qualifications import parse_qualifications


def yoe(*lines):
    r = parse_qualifications(list(lines))
    return r["min_yoe"], r["max_yoe"]


@pytest.mark.parametrize("line, expected", [
    ("3 years of experience in banking", (3, None)),
    ("5+ years in credit analysis", (5, None)),
    ("2-4 years experience", (2, 4)),
    ("2 to 4 yrs of experience", (2, 4)),
    ("Minimum five years in audit", (5, None)),
    ("up to 3 years of experience", (0, 3)),
    ("خبرة من 3 إلى 5 سنوات", (3, 5)),
    ("خبرة ٣ سنوات", (3, None)),          # Arabic-Indic digit
    ("Bachelor's degree in commerce", (None, None)),
])
def test_years_of_experience(line, expected):
    assert yoe(line) == expected


def test_age_requirements_are_not_experience():
    assert yoe("Age between 25 and 30 years old") == (None, None)


def test_fresh_graduate_sets_zero_and_flag():
    r = parse_qualifications(["Fresh graduates are welcome"])
    assert r["min_yoe"] == 0
    assert "inferred_fresh_graduate" in r["flags"]


def test_highest_minimum_wins_and_is_flagged():
    r = parse_qualifications(["2 years in sales", "5 years in banking"])
    assert r["min_yoe"] == 5
    assert "multiple_yoe_values" in r["flags"]


def test_absurd_year_values_are_dropped():
    assert yoe("Established 1995 years ago") == (None, None)


@pytest.mark.parametrize("line, level", [
    ("Bachelor's degree in finance", "bachelor"),
    ("Master's degree required", "master"),
    ("MBA preferred", "master"),
    ("PhD in economics", "phd"),
    ("Technical diploma", "diploma"),
    ("بكالوريوس تجارة", "bachelor"),
    ("A university degree", "bachelor"),
])
def test_education_level(line, level):
    assert parse_qualifications([line])["education_level"] == level


def test_lowest_level_is_the_minimum():
    r = parse_qualifications(["Bachelor's degree", "Master's degree"])
    assert r["education_level"] == "bachelor"


def test_a_plus_does_not_set_the_minimum():
    r = parse_qualifications(["Bachelor's degree", "Master's is a plus"])
    assert r["education_level"] == "bachelor"


def test_bare_degree_assumes_bachelor_with_flag():
    r = parse_qualifications(["Degree in a relevant field"])
    assert r["education_level"] == "bachelor"
    assert "assumed_bachelor" in r["flags"]


def test_certifications():
    r = parse_qualifications(["CFA or ACCA certified", "Six Sigma green belt", "Knows CPAs"])
    assert r["certifications"] == ["ACCA", "CFA", "Six Sigma"]   # "CPAs" is not "CPA"


def test_accepts_a_single_string_and_empty_input():
    assert parse_qualifications("3 years experience")["min_yoe"] == 3
    empty = parse_qualifications([])
    assert empty["min_yoe"] is None and empty["education_level"] is None
