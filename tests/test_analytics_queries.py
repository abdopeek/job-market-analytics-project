"""Run the analytics queries on a tiny fixture and check exact results."""
import json
from decimal import Decimal

import pytest

from analytics.run import QUERIES_DIR, query_files, run_query
from analytics.setup import apply_views
from dashboard.data import FILES

# (title, company, min_yoe, skills). Families: 4 x Data & Analytics, 2 x Software Development,
# 2 x Cybersecurity, 1 x Data Engineering & Databases = 9 postings.
MANY = [f"Skill{i:02d}" for i in range(1, 12)]   # 11 skills, all tied: the top-10 cut must drop Skill11
POSTINGS = [
    ("Data Analyst", "A", 0, MANY + ["Shared", "Rare"]),
    ("Data Analyst", "A", 1, MANY),
    ("Data Analyst", "A", None, MANY),   # unknown experience: not entry level
    ("Data Analyst", "B", 3, MANY),
    ("Software Developer", "B", 2, ["Shared", "Rare"]),
    ("Software Developer", "B", 5, ["Shared"]),
    ("Security Engineer", "C", 4, []),
    ("Security Engineer", "C", 0, []),
    ("Data Engineer", None, 1, []),      # no company: left out of query 4
]


def insert(db, postings):
    cur = db.cursor()
    for i, (title, company, yoe, skills) in enumerate(postings):
        cur.execute("INSERT INTO raw_jobs (source, external_id, title, is_target, parse_status) "
                    "VALUES ('wuzzuf', %s, %s, true, 'extracted') RETURNING id", (f"{title}{i}{company}", title))
        cur.execute("INSERT INTO jobs (raw_job_id, source, title, company, min_yoe, skills) "
                    "VALUES (%s, 'wuzzuf', %s, %s, %s, %s::jsonb)",
                    (cur.fetchone()[0], title, company, yoe, json.dumps(skills)))


@pytest.fixture
def run(db):
    apply_views(db)
    insert(db, POSTINGS)
    def go(name):  # shares come back as Decimal; floats are easier to compare
        rows = run_query(db, query_files(name)[0])[1]
        return [tuple(float(v) if isinstance(v, Decimal) else v for v in r) for r in rows]
    return go


def test_every_query_has_a_dashboard_table():
    assert {f.stem + ".csv" for f in QUERIES_DIR.glob("*.sql")} == set(FILES.values())


def test_top_role_families_ranks_ties_and_shares(run):
    assert run("01") == [
        (1, "Data & Analytics", 4, 44.4),
        (2, "Cybersecurity", 2, 22.2),          # tie: both rank 2 ...
        (2, "Software Development", 2, 22.2),
        (4, "Data Engineering & Databases", 1, 11.1),   # ... so the next rank is 4
    ]


def test_skills_threshold_and_top_10(run):
    rows = run("02")
    analytics = [r for r in rows if r[0] == "Data & Analytics"]
    assert [r[2] for r in analytics] == [f"Skill{i:02d}" for i in range(1, 11)]   # Skill11 cut, ties by name
    assert all(r[3] == 4 and r[4] == 100.0 for r in analytics)
    # Rare is in 2 postings overall (< 3): never shown. Shared is in 3: shown, 2 of the 2 developer postings.
    assert "Rare" not in {r[2] for r in rows}
    assert [r for r in rows if r[0] == "Software Development"] == [("Software Development", 1, "Shared", 2, 100.0)]


def test_entry_level_counts_null_separately(run):
    assert run("03") == [
        ("Data & Analytics", 4, 2, 1, 50.0),             # yoe 0 and 1 count; NULL does not; 3 does not
        ("Cybersecurity", 2, 1, 0, 50.0),                # ties on entry_level sort by name
        ("Data Engineering & Databases", 1, 1, 0, 100.0),
        ("Software Development", 2, 0, 0, 0.0),
    ]


def test_companies_rank_and_top_family(run):
    assert run("04") == [
        (1, "A", 3, "Data & Analytics"),
        (1, "B", 3, "Software Development"),   # 2 developer postings beat 1 analyst posting
        (3, "C", 2, "Cybersecurity"),
    ]


def test_hidden_employers_are_totalled_not_ranked(db):
    apply_views(db)
    insert(db, [("Data Analyst", "A", 1, []), ("Data Analyst", " Confidential ", 1, []),
                ("Software Developer", "CONFIDENTIAL company", 1, []), ("Software Developer", "شركة غير معلنة", 1, [])])
    assert run_query(db, query_files("04")[0])[1] == [
        (1, "A", 1, "Data & Analytics"),
        (None, "(hidden employers, all placeholders together)", 3, None),
    ]


def test_overview_headline_numbers(run):
    # 9 collected, 9 tech, 9 analysed, all wuzzuf; years 0,0,1,1,2,3,4,5 + one unknown: 4 entry level, median 1
    assert run("05") == [(9, 9, 9, 9, 0, 0, 4, 1, 0, 0)]


def test_top_skills_split_by_entry_level(run):
    rows = run("06")
    # Skill01: 4 of 9 postings; 2 of the 4 entry-level ones and 2 of the 5 others (unknown counts as other)
    assert rows[0] == (1, "Skill01", 4, 44.4, 2, 50.0, 40.0)
    assert [r[0] for r in rows] == list(range(1, len(rows) + 1))


def test_experience_by_field_buckets(db):
    apply_views(db)
    insert(db, [("Data Analyst", "A", 6, []), ("Data Analyst", "A", 15, []), ("Data Analyst", "A", None, [])])
    # 6 and 15 share the "6 or more" bucket; unknown stays NULL instead of falling into it
    assert run_query(db, query_files("07")[0])[1] == [("Data & Analytics", 6, 2), ("Data & Analytics", None, 1)]


def test_skill_pairs_share_depends_on_direction(db):
    apply_views(db)
    insert(db, [("Data Analyst", "A", 1, ["SQL", "Excel"]), ("Data Analyst", "A", 1, ["SQL"])])
    rows = [(a, b, n, float(p)) for a, b, n, p in run_query(db, query_files("08")[0])[1]]
    assert rows == [("SQL", "Excel", 1, 50.0), ("Excel", "SQL", 1, 100.0)]


def test_certifications_merge_spellings_and_rank_by_employer(db):
    apply_views(db)
    insert(db, [("Security Engineer", c, 1, []) for c in ("A", "A", "A", "Confidential", "B", "C", "D")])
    cur = db.cursor()
    cur.execute("SELECT raw_job_id FROM jobs ORDER BY raw_job_id")
    certs = [["CISSP"], ["CISSP"], ["CISSP"], ["CISSP", "OSCP"], ["CEH"], ["EC Council - CEH", "CEH"], ["Certified Ethical Hacker"]]
    for (job_id,), names in zip(cur.fetchall(), certs):
        cur.execute("UPDATE jobs SET certifications = %s::jsonb WHERE raw_job_id = %s", (json.dumps(names), job_id))
    # CEH: 3 spellings, 3 employers, so it beats CISSP (4 postings, but 1 employer: "Confidential" is not one). OSCP is under 3 postings.
    assert run_query(db, query_files("09")[0])[1] == [("CEH", 3, 3), ("CISSP", 4, 1)]


def test_locations_keep_missing_ones_visible(run):
    assert run("10") == [("Not stated", 9, 100.0)]
