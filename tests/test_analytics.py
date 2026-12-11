import json

from analytics.setup import apply_views


def add(cur, ext, title, is_target=True, status="extracted", dup_of=None, source="wuzzuf"):
    """One raw_jobs row plus its jobs row; returns the raw id."""
    cur.execute("INSERT INTO raw_jobs (source, external_id, title, is_target, parse_status, cross_source_dup_of) "
                "VALUES (%s, %s, %s, %s, %s, %s) RETURNING id", (source, ext, title, is_target, status, dup_of))
    raw_id = cur.fetchone()[0]
    cur.execute("INSERT INTO jobs (raw_job_id, source, title) VALUES (%s, %s, %s)", (raw_id, source, title))
    return raw_id


def families(db, titles):
    """Insert the titles and return {title: role_family} from the view (rolled back by the db fixture)."""
    cur = db.cursor()
    apply_views(db)
    for i, t in enumerate(titles):
        add(cur, str(i), t)
    cur.execute("SELECT title, role_family FROM analytics_jobs")
    return dict(cur.fetchall())


def test_role_families_english_arabic_mixed(db):
    got = families(db, ["Senior Data Analyst", "مسئول دعم فني - IT Technical support",
                        "مطور برمجيات Backend Developer", "مبرمج", "IT Help Desk", "Some Odd Role"])
    assert got["Senior Data Analyst"] == "Data & Analytics"
    assert got["مسئول دعم فني - IT Technical support"] == "IT Support & Help Desk"
    assert got["مطور برمجيات Backend Developer"] == "Software Development"
    assert got["مبرمج"] == "Software Development"
    assert got["IT Help Desk"] == "IT Support & Help Desk"
    assert got["Some Odd Role"] == "Other tech"


def test_rule_order(db):
    got = families(db, ["Data Engineer", "Software Engineer", "Security Engineer", "Data Scientist",
                        "Full-Stack AI Developer", "Senior Network & Security Presales Engineer",
                        "Oracle Developer", "IT Manager", "Software QA Engineer"])
    assert got["Data Engineer"] == "Data Engineering & Databases"
    assert got["Software Engineer"] == "Software Development"
    assert got["Security Engineer"] == "Cybersecurity"
    assert got["Data Scientist"] == "Data Science & AI/ML"
    assert got["Full-Stack AI Developer"] == "Software Development"
    assert got["Senior Network & Security Presales Engineer"] == "Presales & Solutions"
    assert got["Oracle Developer"] == "ERP & Business Applications"
    assert got["IT Manager"] == "Product, Project & IT Management"
    assert got["Software QA Engineer"] == "QA & Testing"


def test_only_target_extracted_and_cross_source_duplicates_once(db):
    cur = db.cursor()
    apply_views(db)
    original = add(cur, "1", "Data Analyst")
    add(cur, "2", "Data Analyst", source="forasna", dup_of=original)   # same job on another board
    add(cur, "3", "Barista", is_target=False)
    add(cur, "4", "Data Engineer", status="needs_review")
    cur.execute("SELECT raw_job_id FROM analytics_jobs")
    assert [r[0] for r in cur.fetchall()] == [original]


def skills_of(db, postings):
    """Insert one posting per skills list; return the view's {skill: number of postings}."""
    cur = db.cursor()
    apply_views(db)
    for i, skills in enumerate(postings):
        raw_id = add(cur, str(i), "Data Analyst")
        cur.execute("UPDATE jobs SET skills = %s::jsonb WHERE raw_job_id = %s", (json.dumps(skills), raw_id))
    cur.execute("SELECT skill, count(*) FROM analytics_job_skills GROUP BY skill")
    return dict(cur.fetchall())


def test_spelling_variants_merge_to_most_common(db):
    got = skills_of(db, [["Power BI"], ["Power BI"], ["PowerBI"], ["power bi"], ["Power-BI"]])
    assert got == {"Power BI": 5}


def test_c_family_stays_apart(db):
    got = skills_of(db, [["C", "C++", "C#"]])
    assert got == {"C": 1, "C++": 1, "C#": 1}


def test_synonym_csv_and_arabic_map(db):
    got = skills_of(db, [["MS Excel", "Excel"], ["الشبكات"]])
    assert got == {"Excel": 1, "Networking": 1}   # two spellings in one posting count once


def test_excluded_arabic_entry_not_counted(db):
    got = skills_of(db, [["العربية", "البرامج", "Python"]])   # language + generic
    assert got == {"Python": 1}


def test_skill_repeated_in_posting_counts_once(db):
    assert skills_of(db, [["SQL", "sql", "SQL"]]) == {"SQL": 1}


def test_setup_is_rerunnable(db):
    skills_of(db, [])
    apply_views(db)
    cur = db.cursor()
    cur.execute("SELECT count(*), count(DISTINCT variant) FROM skill_map")
    total, distinct = cur.fetchone()
    assert total == distinct > 100


def test_excluded_english_variant_not_counted(db):
    # "Testing" is on the owner's exclusion list; case and spacing must not let it through.
    got = skills_of(db, [["Testing", "  testing ", "Selenium"], ["TESTING", "End User Training"]])
    assert got == {"Selenium": 1}


def test_exclusion_survives_tab_and_newline_and_map_canonical_wins(db):
    got = skills_of(db, [["Testing\t", "documentation\n", "Selenium"], ["technical support", "Technical Support", "MS Excel"]])
    assert "Testing" not in got and "documentation" not in got
    assert got["Selenium"] == 1 and got["Excel"] == 1
