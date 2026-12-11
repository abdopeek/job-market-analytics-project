"""Dashboard data loading: runs on tmp CSVs, no Streamlit server and no database."""
from dashboard.data import FILES, list_months, load_month


def write_csvs(folder):
    folder.mkdir(parents=True, exist_ok=True)
    texts = {
        "roles": "rank,role_family,postings,share_pct\n1,Cybersecurity,5,100.0\n",
        "skills": "role_family,rank,skill,postings,share_of_family_pct\nCybersecurity,1,جدار الحماية,3,60.0\n",
        "entry": "field,total_postings,entry_level,unknown_experience,entry_share_pct\nCybersecurity,5,1,2,20.0\n",
        "companies": "rank,company,postings,top_role_family\n1,Acme,3,Cybersecurity\n,شركة غير معلنة,2,Cybersecurity\n",
    }
    for key, name in FILES.items():
        (folder / name).write_text(texts[key], encoding="utf-8-sig")  # same BOM as the exporter


def test_list_months_newest_first_ignores_other_entries(tmp_path):
    for name in ("2026-11", "2026-12", "notes"):
        (tmp_path / name).mkdir()
    (tmp_path / "01_top_role_families.csv").write_text("x")
    assert list_months(tmp_path) == ["2026-12", "2026-11"]
    assert list_months(tmp_path / "missing") == []


def test_load_month_arabic_and_empty_rank(tmp_path):
    write_csvs(tmp_path / "2026-12")
    data = load_month(tmp_path, "2026-12")
    assert list(data["roles"].columns)[0] == "rank"  # BOM stripped
    assert data["skills"]["skill"][0] == "جدار الحماية"
    assert data["companies"]["rank"].isna().tolist() == [False, True]


def test_load_month_fallback_to_loose_csvs(tmp_path):
    write_csvs(tmp_path)
    assert load_month(tmp_path)["entry"]["unknown_experience"][0] == 2


def test_app_runs_on_real_snapshot():
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file("../dashboard/app.py", default_timeout=30).run()
    assert not at.exception
