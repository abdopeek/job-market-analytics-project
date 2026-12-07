from datetime import date

from database.dedup import compute_dedup, make_key


def test_key_ignores_case_punctuation_and_title_noise():
    a = make_key("Data Analyst (Outsource)", "Acme, Inc.", "Nasr City, Cairo")
    assert a == make_key("DATA  ANALYST - Cairo", "ACME Inc", "Cairo")


def test_company_alias_and_cib_vs_wuzzuf_location():
    cib = make_key("PLUS BANKER", "Commercial International Bank", "Egypt-Cairo-EL ASHRAF BRANCH")
    wuzzuf = make_key("Plus Banker", "CIB Egypt", "Maadi, Cairo")
    assert cib == wuzzuf


def test_arabic_governorate_matches_english():
    assert make_key("Driver", "X", "السادس من اكتوبر, الجيزة") == make_key("Driver", "X", "6th of October, Giza")


def test_missing_title_or_company_has_no_key():
    assert make_key("", "X", "Cairo") is None
    assert make_key("Job", None, "Cairo") is None
    assert make_key("Job", "Confidential", "Cairo") is None


def _add(cur, source, ext, collected, posted=None, title="Data Analyst", company="Acme", loc="Giza"):
    cur.execute("""INSERT INTO raw_jobs (source, external_id, title, company, location, date_posted, collected_at)
                   VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                (source, ext, title, company, loc, posted, collected))
    return cur.fetchone()[0]


def _dups(cur):
    cur.execute("SELECT id, cross_source_dup_of FROM raw_jobs ORDER BY id")
    return dict(cur.fetchall())


def test_earliest_is_original_and_same_source_not_marked(db):
    cur = db.cursor()
    cur.execute("DELETE FROM raw_jobs")   # rolled back with the test
    w1 = _add(cur, "wuzzuf", "1", "2026-01-01")
    w2 = _add(cur, "wuzzuf", "2", "2026-01-02")      # same source as w1
    f1 = _add(cur, "forasna", "1", "2026-01-03")
    assert compute_dedup(db) == 3
    assert _dups(cur) == {w1: None, w2: None, f1: w1}   # f1 -> earliest other-source row
    assert compute_dedup(db) == 0                        # idempotent


def test_date_window(db):
    cur = db.cursor()
    cur.execute("DELETE FROM raw_jobs")
    a = _add(cur, "wuzzuf", "1", "2026-01-01", date(2026, 1, 1))
    b = _add(cur, "forasna", "1", "2026-01-02", date(2026, 6, 1))    # re-post, > 60 days apart
    c = _add(cur, "forasna", "2", "2026-01-03", date(2026, 1, 20))
    d = _add(cur, "cib", "1", "2026-01-04", None)                    # no date: still matches
    compute_dedup(db)
    assert _dups(cur) == {a: None, b: None, c: a, d: a}


def test_only_originals_are_matched_no_chains(db):
    cur = db.cursor()
    cur.execute("DELETE FROM raw_jobs")
    a = _add(cur, "wuzzuf", "1", "2026-01-01")
    c = _add(cur, "forasna", "1", "2026-01-02")
    d = _add(cur, "wuzzuf", "2", "2026-01-03")     # re-post on the same source as a
    compute_dedup(db)
    assert _dups(cur) == {a: None, c: a, d: None}


def test_governorate_spellings_line_up():
    assert make_key("PLUS BANKER", "CIB", "Egypt-Cairo") == make_key("Plus Banker", "CIB", "Maadi, Cairo")
    assert make_key("T", "X", "Egypt-El Qalyubia-Banha") == make_key("T", "X", "Banha, Qalubia")
    assert make_key("T", "X", "Egypt-Port Said City-X") == make_key("T", "X", "Port Fouad, Port Said")
    assert make_key("T", "X", "Egypt-El Monofeya-X") == make_key("T", "X", "Sadat City, Monufya")
    assert make_key("T", "X", "x, المنوفية") == make_key("T", "X", "Sadat City, Monufya")
