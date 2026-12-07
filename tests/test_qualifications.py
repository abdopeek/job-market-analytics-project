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


# real CIB lines that the first version of the parser missed (all gave min_yoe = None)
@pytest.mark.parametrize("line, expected", [
    ("3-5 (5-8 for the senior) years of work experience in Information Security", (3, 5)),
    ("3-5 (5-8 for the senior) years of proven experience in security domains", (3, 5)),
    ("From 0- 3 of experience in a similar position.", (0, 3)),
    ("Minimum 4 – 6 for underwriters of lending experience to SME/Midcap segment,", (4, 6)),
    ("Minimum 2 - 3 years of experience preferably with banking background", (2, 3)),
    ("For Wealth Manager: Minimum 3 – 5 years of experience in a sales/financial position", (3, 5)),
])
def test_real_lines_with_odd_year_formats(line, expected):
    assert yoe(line) == expected


def test_a_range_without_a_unit_needs_the_word_experience_nearby():
    assert yoe("Handle 4 - 6 branches in the area") == (None, None)
    assert yoe("Team of 3 - 5 people, strong communication") == (None, None)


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


@pytest.mark.parametrize("line", [
    "Bachelor’s degree of Commerce, Business Administration, Accounting, or its equivalent, MBA and CFA is a plus",
    "Bachelor’s degree of Commerce, Business Administration, Accounting, or its equivalent ( MBA and CFA is a plus)",
])
def test_a_requirement_followed_by_a_soft_extra_still_counts(line):
    # real CIB lines: the whole line used to be skipped because it contains "is a plus"
    assert parse_qualifications([line])["education_level"] == "bachelor"


def test_a_line_that_is_only_soft_is_still_ignored():
    assert parse_qualifications(["MBA is a plus"])["education_level"] is None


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


# ───────── Arabic gaps (real Forasna lines) ─────────

@pytest.mark.parametrize("line, expected", [
    ("خبره من 0 - 1 سنه", (0, 1)),                       # ha instead of taa marbuta
    ("خبره بإستخدام اكسل 3 سنه", (3, None)),
    ("خبرة سنتين في المبيعات", (2, None)),
    ("يشترط خبرة سنتين علي الأقل", (2, None)),
    ("خبرة سنتان", (2, None)),
    ("خبرة سنة واحدة", (1, None)),
    ("خبرة سنه واحده", (1, None)),
    ("خبرة ثلاث سنوات", (3, None)),
    ("خبرة أربع سنوات", (4, None)),
    ("خبرة خمس سنوات", (5, None)),
    ("خبرة عشر سنوات", (10, None)),
    ("خبرة لا تقل عن 4 سنين في مجال الكافيهات", (4, None)),
    ("خبرة لا تقل عن سنة أو أكثر", (1, None)),
    ("خبرة لا تقل عن ثلاث سنوات", (3, None)),
    ("خبرة من 0 إلى سنتين في المحاسبة", (0, 2)),
    ("من 5 ل 10 سنين خبرة", (5, 10)),
    ("خبرة عملية من ٣ إلى ٥ سنوات", (3, 5)),
    ("بدون خبرة", (0, None)),
    ("لا يشترط خبرة", (0, None)),
])
def test_arabic_experience(line, expected):
    assert yoe(line) == expected


@pytest.mark.parametrize("line", [
    "خبرة في المبيعات لعدة سنوات",       # "سنوات" with no number
    "ثلاث مهارات أساسية",                # number word but no unit
    "لدينا 3 عاملين في الفريق",          # "3 عامل..." is not 3 years
    "زيادة سنوية",
])
def test_arabic_text_without_a_years_requirement(line):
    assert yoe(line) == (None, None)


@pytest.mark.parametrize("line, level", [
    ("مؤهل عالي", "bachelor"),
    ("مؤهل عالى", "bachelor"),
    ("موهل عالى", "bachelor"),
    ("مؤهل عالٍ مناسب", "bachelor"),            # tanween
    ("شهادة جامعية في إدارة الفنادق", "bachelor"),
    ("حد أدني مؤهل متوسط", "diploma"),
    ("مؤهل فوق المتوسط", "diploma"),
    ("دبلوم تجارة", "diploma"),
    ("الثانوية العامة", "high_school"),
    ("دبلوم السياحة والفنادق أو ما يعادله ميزة إضافية", None),   # soft ("ميزة") still skipped
])
def test_arabic_education(line, level):
    assert parse_qualifications([line])["education_level"] == level


def test_arabic_spelling_variants_are_normalised():
    from transformers.qualifications import normalise
    assert normalise("أإآ ى ة ُ") == "ااا ي ه"
    assert normalise("Bachelor's degree, 3 Years") == "bachelor's degree, 3 years"   # English unchanged


def test_english_still_works_with_arabic_patterns():
    assert yoe("Minimum three years of experience") == (3, None)
    assert yoe("5 to 10 years") == (5, 10)


# ───────── review fixes ─────────

@pytest.mark.parametrize("line", [
    "السن لا يتعدى 32 سنه",
    "السن من 24 حتى 40 سنة",
    "السن لا يزيد عن 30 سنة",
    "عمر من 25 الي 35 سنة",
    "سن من 22 ل 30 سنة",
])
def test_arabic_age_lines_are_not_experience(line):
    assert yoe(line) == (None, None)


def test_a_at_least_one_year_needs_the_phrase_la_taqill():
    assert yoe("بغض النظر عن سنة التخرج") == (None, None)


@pytest.mark.parametrize("line, expected", [
    ("من سنة إلى أربع سنوات", (1, 4)),
    ("من سنة إلى 3 سنوات", (1, 3)),
])
def test_from_one_year_ranges(line, expected):
    assert yoe(line) == expected


@pytest.mark.parametrize("line", [
    "مؤهل عالٍ أو متوسط",
    "مؤهل جامعي أو فوق متوسط أو متوسط مناسب",
])
def test_lowest_arabic_alternative_is_the_minimum(line):
    assert parse_qualifications([line])["education_level"] == "diploma"
