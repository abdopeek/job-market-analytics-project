import csv

import pytest
from psycopg2.extras import Json

from evaluation import spotcheck
from evaluation.__main__ import main
from transformers.prompts import PROMPTS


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


def test_join_plain_items():
    assert spotcheck._join(["SQL", "Excel"]) == "SQL | Excel"
    assert spotcheck._join(None) == ""


def test_site_fields_rendering():
    f = spotcheck.site_fields
    assert f({"experience_min": 3, "experience_max": 7, "education": "Bachelor's Degree",
              "keywords": ["SQL", "Excel"]}) == ("3-7", "Bachelor's Degree", "SQL | Excel")
    assert f({"experience_max": 3})[0] == "up to 3"
    assert f({"experience_min": 5})[0] == "5+"
    assert f({"experience_min": 0, "experience_max": 2})[0] == "0-2"
    assert f(None) == ("", "", "") and f({"experience_min": None, "education": None}) == ("", "", "")
    assert f({"experience": "3-10 سنوات خبرة", "education": "مؤهل عالي"}) == ("3-10 سنوات خبرة", "مؤهل عالي", "")


def add_job(conn, i, source="cib", text="Data analyst role. Needs SQL.", cross=None, dup=None, version=None, fields=None):
    # parse_status 'extracted' like a finished row; default prompt version = the source's current one
    version = version or PROMPTS[source].version
    cur = conn.cursor()
    cur.execute("INSERT INTO raw_jobs (source, external_id, title, description, is_target, cross_source_dup_of, "
                "parse_status, source_fields) VALUES (%s, %s, 't', %s, true, %s, 'extracted', %s) RETURNING id",
                (source, f"e{i}", text, cross, Json(fields) if fields else None))
    rid = cur.fetchone()[0]
    cur.execute("INSERT INTO jobs (raw_job_id, source, title, skills, certifications, duplicate_of, prompt_version) "
                "VALUES (%s, %s, 'Analyst', '[\"SQL\",\"Excel\"]', '[]', %s, %s)", (rid, source, dup, version))
    return rid


def test_sample_excludes_duplicates_and_builds_rows(db):
    keep = add_job(db, 1, text="Line one\nLine two", source="wuzzuf",
                   fields={"experience_min": 3, "experience_max": 7, "keywords": ["SQL", "BI"]})
    add_job(db, 2, cross=keep)
    add_job(db, 3, dup=keep)
    requeued = add_job(db, 4)
    db.cursor().execute("UPDATE raw_jobs SET parse_status = 'complete' WHERE id = %s", (requeued,))
    rows = spotcheck.sample_rows(db, 50)
    assert [r["raw_job_id"] for r in rows] == [keep]
    r = rows[0]
    assert r["raw_excerpt"] == "Line one / Line two" and r["skills"] == "SQL | Excel"
    assert r["site_experience"] == "3-7" and r["site_keywords"] == "SQL | BI" and r["site_education"] == ""
    assert r["correct"] == "" and list(r) == spotcheck.COLUMNS


def test_sample_only_uses_current_prompt_version(db):
    current = add_job(db, 1)
    add_job(db, 2, version="v0-old")
    assert [r["raw_job_id"] for r in spotcheck.sample_rows(db, 50)] == [current]


def test_sample_skips_dead_pages_and_draws_the_next_one(db):
    dead = add_job(db, 1)
    alive = [add_job(db, i) for i in (2, 3, 4)]
    rows = spotcheck.sample_rows(db, 2, is_live=lambda r: r["raw_job_id"] != dead)
    assert len(rows) == 2 and all(r["raw_job_id"] in alive for r in rows)


class _Resp:
    def __init__(self, url, text):
        self.url, self.text = url, text


class _Stub:
    """Stands in for a collector: .http.request returns a canned response, no network."""
    def __init__(self, resp):
        self.http = self
        self.resp = resp

    def request(self, method, url):
        return self.resp


def test_page_is_live_rules_without_network(monkeypatch):
    url = "https://wuzzuf.net/jobs/p/abc123-data-analyst"
    page = '<script type="application/ld+json">{"@type": "JobPosting", "title": "x"}</script>'
    monkeypatch.setitem(spotcheck._COLLECTORS, "wuzzuf", _Stub(_Resp(url, page)))
    assert spotcheck.page_is_live({"source": "wuzzuf", "url": url})
    monkeypatch.setitem(spotcheck._COLLECTORS, "wuzzuf", _Stub(_Resp("https://wuzzuf.net/jobs/p/zzz999-other", page)))
    assert not spotcheck.page_is_live({"source": "wuzzuf", "url": url})       # redirected to another job
    monkeypatch.setitem(spotcheck._COLLECTORS, "cib", _Stub(_Resp("u", "<html>job no longer available</html>")))
    assert not spotcheck.page_is_live({"source": "cib", "url": "u"})          # CIB page without a description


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


def test_tick_and_x_marks_and_fresh_overlap_split(tmp_path, capsys):
    def write(name, marks):          # marks: [(raw_job_id, mark)]
        p = tmp_path / name
        with p.open("w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=spotcheck.COLUMNS)
            w.writeheader()
            w.writerows({"raw_job_id": i, "source": "cib", "language": "en", "correct": m} for i, m in marks)
        return p
    new = write("new.csv", [("1", "✓"), ("2", "x"), ("3", "✔"), ("4", "✗")])
    old = write("old.csv", [("1", "y"), ("2", "n")])
    s, unknown = spotcheck.score_file(new)
    assert unknown == 0 and s["all"] == (2, 4) and "fresh" not in s
    s, _ = spotcheck.score_file(new, spotcheck.previous_ids([old]))
    assert s["fresh"] == (1, 2) and s["overlap"] == (1, 2)
    assert main(["spotcheck-score", "--file", str(new), "--previous", str(old)]) == 0
    assert "overlap" in capsys.readouterr().out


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


# ── spotcheck-rerun (fake model, scratch DB, no network) ──
from test_extractor import GOOD, POSTING          # noqa: E402
from test_extractor_db import UsageLLM, add_raw    # noqa: E402


def marked(*ids):
    return [{"raw_job_id": str(i), "source": "cib", "title": "T", "correct": "n", "notes": "wrong yoe",
             "min_yoe": "9", "skills": "Old"} for i in ids]


def counts_in_db(conn):
    cur = conn.cursor()
    cur.execute("SELECT (SELECT count(*) FROM jobs), (SELECT count(*) FROM extraction_failures), "
                "(SELECT string_agg(parse_status, ',') FROM raw_jobs), (SELECT count(*) FROM llm_usage)")
    return cur.fetchone()


def test_rerun_rows_excludes_saves_usage_and_writes_nothing_else(committing_db):
    a, b, c = (add_raw(committing_db, x, fields={"experience_min": 2, "experience_max": 4}) for x in "ABC")
    rows, counts, usage = spotcheck.rerun_rows(committing_db, marked(a, b, c), UsageLLM(), 1.0, exclude={b})
    assert [r["raw_job_id"] for r in rows] == [str(a), str(c)] and counts["extracted"] == 2
    r = rows[0]
    assert r["new_status"] == "extracted" and r["correct"] == "n" and r["notes"] == "wrong yoe"
    assert r["old_min_yoe"] == "9" and r["old_skills"] == "Old" and r["site_experience"] == "2-4"
    assert r["new_skills"] == spotcheck._join(["Python", "Power BI"]) and r["problems"] == ""
    # jobs / failures untouched, raw_jobs still 'complete', one usage row per call
    assert counts_in_db(committing_db) == (0, 0, "complete,complete,complete", 2)


def test_rerun_review_and_error_statuses(committing_db):
    a = add_raw(committing_db, "A")
    rows, counts, _ = spotcheck.rerun_rows(committing_db, marked(a), UsageLLM("not json"), 1.0)
    assert rows[0]["new_status"] == "needs_review" and rows[0]["problems"] and "new_skills" not in rows[0]
    assert counts_in_db(committing_db)[3] == 2          # both attempts were paid for
    rows, counts, _ = spotcheck.rerun_rows(committing_db, marked(a), UsageLLM(RuntimeError("boom")), 1.0)
    assert rows[0]["new_status"] == "error" and "boom" in rows[0]["problems"]


def test_rerun_stops_after_five_errors_in_a_row(committing_db):
    ids = [add_raw(committing_db, x) for x in "ABCDEFG"]
    rows, counts, _ = spotcheck.rerun_rows(committing_db, marked(*ids), UsageLLM(RuntimeError("x")), 1.0)
    assert counts["error"] == 5


def test_rerun_spend_cap_stops_early(committing_db):
    ids = [add_raw(committing_db, x) for x in "ABC"]
    rows, counts, usage = spotcheck.rerun_rows(committing_db, marked(*ids), UsageLLM(), 1e-9)
    assert len(rows) == 1 and usage["calls"] == 1       # first posting runs, cap then stops the rest


def test_open_rerun_columns_and_no_overwrite(tmp_path):
    path = tmp_path / "r.csv"
    f, w = spotcheck.open_rerun(path)
    w.writerow({"raw_job_id": "1", "new_status": "extracted"})
    f.close()
    assert path.read_bytes().startswith(b"\xef\xbb\xbf")
    assert next(csv.reader(path.open(encoding="utf-8-sig"))) == spotcheck.RERUN_COLUMNS
    with pytest.raises(FileExistsError):
        spotcheck.open_rerun(path)
    spotcheck.open_rerun(path, force=True)[0].close()
    assert main(["spotcheck-rerun", "--out", str(path)]) == 1     # refuses before any model call


def test_ctrl_c_propagates_keeps_paid_usage_and_finished_rows(committing_db):
    class Interrupting(UsageLLM):
        n = 0

        def __call__(self, system, user):
            self.n += 1
            if self.n == 2:               # 2nd call: the call was started (and paid), then Ctrl-C
                self.usages.append({"prompt": 1000, "hit": 0, "miss": 1000, "completion": 0})
                raise KeyboardInterrupt
            return super().__call__(system, user)

    a, b = add_raw(committing_db, "A"), add_raw(committing_db, "B")
    emitted = []
    with pytest.raises(KeyboardInterrupt):
        spotcheck.rerun_rows(committing_db, marked(a, b), Interrupting(), 1.0, emit=emitted.append)
    assert [r["raw_job_id"] for r in emitted] == [str(a)]       # finished row was handed out before the interrupt
    cur = committing_db.cursor()
    cur.execute("SELECT raw_job_id FROM llm_usage")
    assert [r[0] for r in cur.fetchall()] == [a, b]             # both calls were paid, both saved


# ───────── per-field accuracy ─────────
def _marked(raw_id, correct, notes, skills="A | B"):
    return {"raw_job_id": raw_id, "title": "t", "min_yoe": "1", "max_yoe": "", "education_level": "bachelor",
            "certifications": "", "skills": skills, "correct": correct, "notes": notes}


def test_non_skills_quotes_split_on_pipe_and_slash():
    row = _marked("1", "x", '"selection" is a fragment; "assembly/inspection/testing" are tasks; "hardware | software" bad')
    assert spotcheck.non_skills(row) == {"selection", "assembly", "inspection", "testing", "hardware", "software",
                               "assembly/inspection/testing", "hardware | software"}


def test_non_skills_ignores_tick_rows_and_uses_overrides():
    assert spotcheck.non_skills(_marked("2", "✓", '"MSC" copied as written')) == set()
    assert spotcheck.non_skills(_marked("5224", "x", "bare words")) == {"auth", "functions", "storage"}


def test_skill_rows_prefill_and_first_row_only(tmp_path):
    rows = spotcheck.skill_rows([_marked("1", "x", '"b" is a fragment'), _marked("2", "✓", "fine", skills="")])
    assert [(r["skill"], r["is_skill"]) for r in rows] == [("A", 1), ("B", 0), ("", "")]   # case-insensitive match
    assert rows[0]["marker_note"] == '"b" is a fragment' and rows[1]["marker_note"] == ""


def test_write_review_files_refuses_edited_files(tmp_path):
    marked = [_marked("1", "✓", "ok")]
    s, f = tmp_path / "s.csv", tmp_path / "f.csv"
    spotcheck.write_review_files(marked, s, f)
    spotcheck.write_review_files(marked, s, f)                    # unchanged: fine
    s.write_text(s.read_text(encoding="utf-8-sig") + "edit\n", encoding="utf-8")
    with pytest.raises(FileExistsError):
        spotcheck.write_review_files(marked, s, f)
    spotcheck.write_review_files(marked, s, f, force=True)


def test_score_fields_precision_recall_and_pass_fail(tmp_path):
    marked = [_marked("1", "✓", "ok"), _marked("2", "x", '"B" bad', skills="A | B"), _marked("3", "✓", "", skills="")]
    s, f = tmp_path / "s.csv", tmp_path / "f.csv"
    spotcheck.write_review_files(marked, s, f)
    text = f.read_text(encoding="utf-8-sig").replace("1,1,1,1\n", "0,1,1,1\n", 1)   # one wrong min_yoe
    f.write_text(text, encoding="utf-8")
    lines = s.read_text(encoding="utf-8-sig").splitlines()
    lines[-1] = lines[-1][:-len(",,")] + ",C | D,"       # posting 3 (no skills) missed two skills
    s.write_text("\n".join(lines) + "\n", encoding="utf-8")
    sc = spotcheck.score_fields(f, s)
    assert sc["min_yoe"] == (2, 3) and sc["max_yoe"] == (3, 3)
    assert sc["skills precision"] == (3, 4)             # A, B, A real; B (posting 2) not
    assert sc["skills recall"] == (3, 5)                # 3 real + 2 missed
    out = spotcheck.format_fields(sc).splitlines()
    assert out[0].endswith("FAIL") and out[1].endswith("PASS")
    assert "75.0%  FAIL" in out[4] and not out[5].endswith(("PASS", "FAIL"))
    # after post-processing removed B from posting 2, only the kept items count
    cleaned = spotcheck.score_fields(f, s, current={"1": {"a"}, "2": {"a"}, "3": set()})
    assert cleaned["skills precision"] == (2, 2)
    assert cleaned["skills recall"] == (2, 5)           # posting 1's real "B" was removed: 2 hand-missed + 1
    lost = spotcheck.score_fields(f, s, current={"1": set(), "2": {"a"}, "3": set()})
    assert lost["skills recall"] == (1, 5)              # posting 1 lost both real skills: 2 hand-missed + 2


def test_override_replaces_parsed_quotes():
    row = _marked("4819", "x", 'bare "Testing" duplicates "cable testing"')
    assert spotcheck.non_skills(row) == {"testing"}


def test_is_language_matches_post_processing():
    assert spotcheck.is_language("English") and spotcheck.is_language("Good command of English and Arabic languages")
    assert not spotcheck.is_language("teaching Arabic") and not spotcheck.is_language("Python")
