import csv

import pytest

from evaluation import spotcheck
from evaluation.__main__ import main


def test_allocate_is_proportional_and_sums_to_n():
    out = spotcheck.allocate({("a", "en"): 80, ("b", "en"): 15, ("a", "ar"): 5}, 20)
    assert out == {("a", "en"): 16, ("b", "en"): 3, ("a", "ar"): 1}


def test_allocate_gives_small_groups_one_and_caps_at_population():
    out = spotcheck.allocate({"big": 1000, "tiny": 1}, 10)
    assert out == {"big": 9, "tiny": 1}
    assert spotcheck.allocate({"x": 2}, 50) == {"x": 2}


def test_language_rule():
    assert spotcheck.detect_language("Data Analyst needed, خبرة") == "en"
    assert spotcheck.detect_language("مطلوب محلل بيانات with SQL") == "ar"
    assert spotcheck.detect_language("") == "en"


def test_join_reads_dict_items_with_and_without_subsection():
    items = [{"text": "Run reports", "subsection": None}, {"text": "Audit", "subsection": "Risk"}, "plain"]
    assert spotcheck._join(items) == "Run reports | Risk: Audit | plain"


def add_job(conn, i, source="cib", text="Data analyst role. Needs SQL.", cross=None, dup=None):
    # parse_status 'extracted' like a finished row
    cur = conn.cursor()
    cur.execute("INSERT INTO raw_jobs (source, external_id, title, description, is_target, cross_source_dup_of, "
                "parse_status) VALUES (%s, %s, 't', %s, true, %s, 'extracted') RETURNING id", (source, f"e{i}", text, cross))
    rid = cur.fetchone()[0]
    cur.execute("INSERT INTO jobs (raw_job_id, source, title, skills, responsibilities, qualifications, "
                "certifications, duplicate_of) VALUES (%s, %s, 'Analyst', '[\"SQL\",\"Excel\"]', '[\"a\",\"b\"]', "
                "'[\"q\"]', '[]', %s)", (rid, source, dup))
    return rid


def test_sample_excludes_duplicates_and_builds_rows(db):
    keep = add_job(db, 1, text="Line one\nLine two")
    add_job(db, 2, cross=keep)
    add_job(db, 3, dup=keep)
    requeued = add_job(db, 4)
    db.cursor().execute("UPDATE raw_jobs SET parse_status = 'complete' WHERE id = %s", (requeued,))
    rows = spotcheck.sample_rows(db, 50)
    assert [r["raw_job_id"] for r in rows] == [keep]
    r = rows[0]
    assert r["raw_excerpt"] == "Line one / Line two" and r["skills"] == "SQL | Excel"
    assert r["responsibilities_count"] == 2 and r["correct"] == "" and list(r) == spotcheck.COLUMNS


def test_csv_encoding_and_no_overwrite_guard(tmp_path):
    path = tmp_path / "s.csv"
    row = dict.fromkeys(spotcheck.COLUMNS, "")
    row.update(source="cib", language="ar", title="محلل")
    spotcheck.write_csv([row], path)
    assert path.read_bytes().startswith(b"\xef\xbb\xbf")
    spotcheck.write_csv([row], path)                     # no marks yet: overwrite is fine
    row["correct"] = "y"
    spotcheck.write_csv([row], path)
    with pytest.raises(FileExistsError):
        spotcheck.write_csv([row], path)
    spotcheck.write_csv([row], path, force=True)


def test_score_counts_and_ignores_blanks(tmp_path, capsys):
    path = tmp_path / "s.csv"
    rows = []
    for source, lang, mark in [("cib", "en", "Y"), ("cib", "en", "no"), ("cib", "ar", "1"),
                               ("wuzzuf", "en", ""), ("wuzzuf", "en", "0"), ("wuzzuf", "en", "maybe")]:
        rows.append(dict.fromkeys(spotcheck.COLUMNS, "") | {"source": source, "language": lang, "correct": mark})
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=spotcheck.COLUMNS)
        w.writeheader()
        w.writerows(rows)
    s, unknown = spotcheck.score_file(path)
    assert unknown == 1
    assert s["all"] == (2, 4) and s["cib"] == (2, 3) and s["cib/en"] == (1, 2) and s["wuzzuf/en"] == (0, 1)
    assert main(["spotcheck-score", "--file", str(path)]) == 0
    assert "all" in capsys.readouterr().out


def test_semicolon_file_is_protected_and_scored(tmp_path):
    path = tmp_path / "s.csv"
    path.write_text("source;language;correct\ncib;ar;y\ncib;en;n\n", encoding="utf-8")
    assert spotcheck.has_marks(path)
    with pytest.raises(FileExistsError):
        spotcheck.write_csv([], path)
    assert spotcheck.score_file(path)[0]["all"] == (1, 2)


def test_cp1256_file_is_scored(tmp_path):
    path = tmp_path / "s.csv"
    path.write_bytes("source,language,title,correct\ncib,ar,محلل,y\n".encode("cp1256"))
    assert spotcheck.score_file(path)[0]["all"] == (1, 1)


def test_file_without_correct_column_is_an_error_and_protected(tmp_path):
    path = tmp_path / "s.csv"
    path.write_text("source,language\ncib,ar\n", encoding="utf-8")
    assert spotcheck.has_marks(path)
    with pytest.raises(ValueError, match="correct"):
        spotcheck.score_file(path)
    assert main(["spotcheck-score", "--file", str(path)]) == 1
