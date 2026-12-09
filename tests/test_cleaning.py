import pytest

from transformers.cleaning import (title_for_matching, clean_cib_location, clean_fields, clean_forasna_location, clean_title,
                                   clean_wuzzuf_location)


@pytest.mark.parametrize("raw, expected", [
    ("Backend Engineer (Node.js / TypeScript / React)", "Backend Engineer"),
    ("Content Creator (Image & Video)", "Content Creator"),
    ("Dev (Python, Django) ", "Dev"),
    ("AI Content Creator (Video, Social Media & Advertising)", "AI Content Creator (Video, Social Media & Advertising)"),
    ("Analyst (SQL and Excel)", "Analyst"),
    ("Sr.Officer - Commercial Data Intelligence", "Sr.Officer - Commercial Data Intelligence"),
    ("TELLER - Tanta Branch", "TELLER - Tanta Branch"),   # dash suffixes are never stripped
    ("Engineer (Senior)", "Engineer (Senior)"),            # single item: may name the role
    ("Engineer (Data Platform)", "Engineer (Data Platform)"),
    ("Engineer (Remote) - Cairo", "Engineer (Remote) - Cairo"),
    ("Data (SQL / BI) Analyst", "Data (SQL / BI) Analyst"),   # not a suffix
    ("Role (A / B)", "Role (A / B)"),   # not clearly a technology: kept
    ("(.NET Core & Angular)", "(.NET Core & Angular)"),   # only a list: kept, never an empty title
    ("Interior Designer (3D Designer)", "Interior Designer (3D Designer)"),
    ("Procurement Engineer ( Civil / Arch. )", "Procurement Engineer ( Civil / Arch. )"),
    ("Sales (B2+ English)", "Sales (B2+ English)"), ("Engineer (5G)", "Engineer (5G)"),
    ("Developer (C# / C++)", "Developer"),
    ("Dev (.NET Core & Angular)", "Dev"),
    ("Admin (Teamcenter & Opcenter)", "Admin"),
    ("AI Engineer (Senior/Mid Level)", "AI Engineer (Senior/Mid Level)"),
    ("Assistant Professor (Computer Science / Cybersecurity)", "Assistant Professor (Computer Science / Cybersecurity)"),
    ("Senior Full-Stack Engineer (Platform Maintenance & Scaling)", "Senior Full-Stack Engineer (Platform Maintenance & Scaling)"),
    ("Product Designer (UX / UI)", "Product Designer (UX / UI)"),
    ("Digital Marketing Specialist (B2B – Tech & AI)", "Digital Marketing Specialist (B2B – Tech & AI)"),
    ("Engineer (React, Senior)", "Engineer (React, Senior)"),
    ("HR NON-CASH BENEFITS OFFICER", "HR NON-CASH BENEFITS OFFICER"),   # inner hyphens survive
    ("Co-ordinator", "Co-ordinator"),
    ("  Spaced   out  title ", "Spaced out title"),
])
def test_clean_title(raw, expected):
    assert clean_title(raw) == expected


def test_clean_title_never_drops_the_last_letter():
    # regression: the old code did title[:find(" - ")], and find() == -1 cut the final character
    assert clean_title("Sub-Clerk") == "Sub-Clerk"


@pytest.mark.parametrize("raw", [None, "", "   "])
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
    assert clean_fields("cib", "TELLER (Java / SQL)", "Egypt-Gharbia-TANTA") == ("TELLER", "Gharbia")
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
    assert clean_fields("wuzzuf", "Accountant - Nasr City", "Nasr City, Cairo") == ("Accountant - Nasr City", "Cairo")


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
    assert clean_fields("forasna", "محاسب (SAP / Excel)", "السلام, القاهرة") == ("محاسب", "Cairo")


def test_title_for_matching_is_still_aggressive():
    assert title_for_matching("TELLER - Tanta Branch") == "TELLER"
    assert title_for_matching("WEALTH MANAGER (SHARM BRANCH)") == "WEALTH MANAGER"
