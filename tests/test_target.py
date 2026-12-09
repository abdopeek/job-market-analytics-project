import pytest

from data_collectors.target import is_target


@pytest.mark.parametrize("title", [
    "Data Analyst", "Data Engineer", "Backend Developer", "Senior Data Engineer", "BI Developer", "Power BI Specialist", "Business Intelligence Analyst",
    "Data Governance Specialist", "Agentic AI Engineer", "Machine Learning Engineer", "Software Engineer",
    "Back-End Developer (Node.js)", "Full Stack Developer", "Frontend Engineer", "Flutter Developer",
    "Senior .NET Developer", "DevOps Engineer", "Database Senior Administrator", "SQL Developer",
    "Test Automation Engineer", "Cyber Security Analyst", "DEVSECOPS SENIOR ANALYST", "NETWORK SECURITY ENGINEER",
    "Information Systems Security Analyst", "SOC Integration Engineer", "IDENTITY ACCESS MANAGEMENT ENGINEER", "ETL Developer", "Python Developer",
    "مطور برمجيات Software Developer",       # mixed Arabic / English title
])
def test_tech_and_data_titles_are_target(title):
    assert is_target(title) is True


@pytest.mark.parametrize("title", [
    "Data Entry Clerk",                      # has "data" but is not a data role
    "Data Entry Specialist - Arabic",
    "Field Data Collector",
    "Data Center Technician", "Data Center Engineer (Outsource)",   # facilities / infrastructure, not data roles
    "Software Sales Executive",              # sales, even if it sells software
    "IT Recruiter",
    "Technical Office Engineer",             # "engineer" alone is not tech
    "Accountant", "Teller", "HR Business Partner", "Pattern Maker", "Customer Support Specialist",
    "Mechanical Maintenance Engineer", "Brand Manager", "Quality Engineer",
    "Email Marketing Specialist",            # "ai" inside a word must not match
    "Container Driver", "IT INTERNAL AUDITOR", "Pre-Sales / Solutions Engineer",
])
def test_other_titles_are_not_target(title):
    assert is_target(title) is False


def test_forasna_tech_category_is_no_longer_proof():
    assert is_target("Specialist", "تكنولوجيا معلومات واتصالات; مبيعات") is False
    assert is_target("مصمم جرافيك", "تكنولوجيا معلومات واتصالات") is False
    assert is_target("مبرمج", "تكنولوجيا معلومات واتصالات") is True       # the title still counts


@pytest.mark.parametrize("title", [
    "مبرمج", "مبرمج UIUX", "برمجه-AI Agents & Automation", "برمجة تطبيقات",
    "it specialist - مسئول دعم فني", "Senior it specialist-مسؤول اول دعم فني", "it support", "it help desk",
    "مسئول دعم فني - IT / في شركة ...", "اخصائى نظم ومعلومات (IT)", "دعم فني من المنزل",
    "مطور برمجيات", "مهندس شبكات", "أخصائي تكنولوجيا المعلومات", "مسؤول أمن المعلومات", "محلل بيانات",
    "تحليل بيانات", "مسؤول قواعد بيانات", "اخصائي نظم معلومات",
])
def test_arabic_and_lowercase_it_tech_titles_are_target(title):
    assert is_target(title) is True


@pytest.mark.parametrize("title", [
    "Content Creator", "Video Editor", "Motion Graphics & Video Editor", "Graphic Designer", "مصمم جرافيك - graphic designer",
    "Creative Designer", "مطور اعمال", "مطور أعمال", "رسام هندسي", "مصمم كاد", "مصمم 3D",
    "فنيين صيانة لاب وموبيل", "فني تركيب أنظمة كاشير", "Is it a good fit",
])
def test_creative_and_non_tech_arabic_titles_are_not_target(title):
    assert is_target(title) is False


def test_wuzzuf_it_category_is_no_longer_proof():
    assert is_target("Marketing Manager", "IT/Software Development") is False
    assert is_target("Studio Manager", "IT/Software Development; Administration") is False
    assert is_target("Project Coordinator", "IT/Software Development") is False
    assert is_target("Software Engineer", "Engineering - Other; IT/Software Development") is True   # title still counts


@pytest.mark.parametrize("title", [
    "Technical Customer Support Engineer", "Marketing Data Analyst", "AI Engineer", "Automotive Software Engineer", "Senior AI Developer",
    "IT Support Specialist", "IT Help Desk", "IT Section Head", "IT Officer", "IT- WMS Applications supervisor",
    "Middle Security Operations Center Engineer L2", "Senior QA Tester", "SAP Functional Consultant", "Odoo Implementer",
    "QA Analyst", "Midlevel QC Engineer - Performance & Automation Testing Experience",
    "SAP FICO Consultant", "Senior Associate SAP PS Consultant", "SAP Technical Development Consultant – ABAP",
    "CCTV & Network Cabling Technician", "Penetration Tester",
    "Testing Engineer", "Technical Support Specialist", "Senior Network & Systems Administrator",
])
def test_full_phrase_tech_titles_are_target(title):
    assert is_target(title) is True


@pytest.mark.parametrize("title", [
    "Business Developer", "Business Development Manager", "Digital Marketing Specialist", "Marketing Manager",
    "Paid Ads Specialist", "متسلق أبراج اتصالات",
    "AI-Powered Customer Experience & Digital Platform Specialist",   # AI inside a hyphenated compound
    "Marketing Lead (AI-assisted)", "Email Marketing", "Maintenance Supervisor",
    "Is it a good fit specialist",           # lowercase "it" is the English word
    "IT Internal Auditor", "IT RISK SENIOR OFFICER", "IT BUSINESS PARTNERS HEAD", "SENIOR INTERNAL AUDITOR (IT)",
    "IT Sales Account Manager", "IT Account Manager", "IT Promoter",
    "AI Digital Marketing & Paid Ads Specialist",
    "Construction QC Engineer", "QA Supervisor (FMCG)", "QA Compliance Officer",   # QA/QC outside software
    "Placement Tester ( Ex. English Instructor)",
    "Accountant (SAP User only)", "أمين مخزن (يشترط خبرة SAP)", "SAP Back-office Coordinator",
    "مراقب كاميرات cctv",                    # camera-watch guard
    "مسؤول مبيعات (برنامج ERP)",             # Arabic "sales"
])
def test_blocked_or_unproven_titles_are_not_target(title):
    assert is_target(title) is False


def test_non_target_title_wins_over_a_tech_category():
    assert is_target("Data Entry Clerk", "IT/Software Development") is False
    assert is_target("Sales Executive", "IT/Software Development") is False


def test_other_categories_fall_back_to_the_title():
    assert is_target("Data Analyst", "Accounting/Finance") is True
    assert is_target("Accountant", "Accounting/Finance") is False


@pytest.mark.parametrize("title, category", [(None, None), ("", ""), ("  ", " ; ")])
def test_nothing_to_judge_is_none(title, category):
    assert is_target(title, category) is None


def test_case_does_not_matter():
    assert is_target("DATA ANALYST") is True and is_target("data entry clerk") is False
