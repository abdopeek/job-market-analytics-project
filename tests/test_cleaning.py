import pytest

from transformers.cleaning import (clean_cib_location, clean_fields, clean_forasna_location, clean_title,
                                   clean_wuzzuf_location)


@pytest.mark.parametrize("raw, expected", [
    ("TELLER - Tanta Branch", "TELLER"),
    ("TELLER -Kafr El Dawwar", "TELLER"),
    ("TELLER - HELIOPOLIS, NASR CITY & SHERATON AREAS", "TELLER"),
    ("PAYROLL PERSONAL BANKER -Outsource - Location: Hurghada & Port Said Areas ", "PAYROLL PERSONAL BANKER"),
    ("IT INTERNAL AUDITOR  - SOC", "IT INTERNAL AUDITOR"),
    ("WEALTH MANAGER (SHARM ELSHIEKH BRANCH)", "WEALTH MANAGER"),
    ("SOC Manager (CIB Potential Digital Bank)", "SOC Manager"),
    ("L&D DATA ENTRY PROCESSOR ( Outsource)", "L&D DATA ENTRY PROCESSOR"),
    ("Cash Counting Sub-Clerk -October & Giza Area (People With Disabilities)", "Cash Counting Sub-Clerk"),
    ("HR NON-CASH BENEFITS OFFICER", "HR NON-CASH BENEFITS OFFICER"),   # inner hyphens survive
    ("Co-ordinator", "Co-ordinator"),
    ("PLUS BANKER", "PLUS BANKER"),
    ("  Spaced   out  title ", "Spaced out title"),
])
def test_clean_title(raw, expected):
    assert clean_title(raw) == expected


def test_clean_title_never_drops_the_last_letter():
    # regression: the old code did title[:find(" - ")], and find() == -1 cut the final character
    assert clean_title("Sub-Clerk") == "Sub-Clerk"


@pytest.mark.parametrize("raw", [None, "", "   ", "- - -"])
def test_clean_title_empty(raw):
    assert clean_title(raw) is None


@pytest.mark.parametrize("raw, expected", [
    ("Egypt-Giza-SMART VILLAGE BLDG. 1", "Giza"),
    ("Egypt-Cairo-EL ASHRAF BRANCH", "Cairo"),
    ("Egypt-South Sinai-SHARM EL SHEIKH BRANCH", "South Sinai"),
    ("Egypt-Port Said City-PORT SAID BRANCH", "Port Said City"),
    ("Egypt-Cairo", "Cairo"),
    ("Egypt", "Egypt"),
    ("Egypt-Cairo-A; Egypt-Cairo-B; Egypt-Giza-C", "Cairo; Giza"),
    (None, None), ("", None),
])
def test_clean_cib_location(raw, expected):
    assert clean_cib_location(raw) == expected


def test_clean_fields_per_source():
    assert clean_fields("cib", "TELLER - Tanta Branch", "Egypt-Gharbia-TANTA") == ("TELLER", "Gharbia")
    assert clean_fields("other", " A  - B ", " Cairo  ") == ("A - B", "Cairo")   # unknown source: tidy only
    assert clean_fields("other", None, None) == (None, None)


@pytest.mark.parametrize("raw, expected", [
    ("Mohandessin, Giza", "Giza"),
    ("Cairo", "Cairo"),
    ("Maadi, Cairo; Nasr City, Cairo; Smouha, Alexandria", "Cairo; Alexandria"),
    (None, None), ("", None),
])
def test_clean_wuzzuf_location(raw, expected):
    assert clean_wuzzuf_location(raw) == expected


def test_clean_fields_wuzzuf():
    assert clean_fields("wuzzuf", "Accountant - Nasr City", "Nasr City, Cairo") == ("Accountant", "Cairo")


@pytest.mark.parametrize("raw, expected", [
    ("المهندسين, الجيزة", "Giza"),
    ("باب شرق, الاسكندرية", "Alexandria"),
    ("الساحل الشمالى, مطروح", "Matruh"),
    ("الجيزة, الجيزة", "Giza"),
    ("مدينة نصر, القاهرة; المهندسين, الجيزة", "Cairo; Giza"),
    ("حي, مكان غير معروف", "مكان غير معروف"),   # unknown governorate stays as scraped
    ("", None),
    (None, None),
])
def test_clean_forasna_location(raw, expected):
    assert clean_forasna_location(raw) == expected


def test_forasna_fields_use_the_forasna_cleaners():
    assert clean_fields("forasna", "محاسب - فرع", "السلام, القاهرة") == ("محاسب", "Cairo")


@pytest.mark.parametrize("raw, expected", [
    ("مضيف داخل فرع (لا يشترط خبرة - لا يقبل طلبة)", "مضيف داخل فرع"),
    ("سائق (رخصة درجة اولا - ثانية) اسوان", "سائق"),
])
def test_clean_title_drops_a_parenthesis_cut_by_the_split(raw, expected):
    assert clean_title(raw) == expected
