"""CSV export: files, headers, row counts, Arabic and NULL handling."""
import csv

from analytics.export import export_all
from analytics.run import query_files, run_query
from analytics.setup import apply_views
from tests.test_analytics_queries import POSTINGS, insert


def read(path):
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.reader(f))


def test_export_writes_one_csv_per_query(db, tmp_path):
    apply_views(db)
    insert(db, POSTINGS + [("Data Analyst", "شركة النيل", 1, [])])  # Arabic company name
    written = export_all(db, tmp_path / "new_folder")   # also creates the folder
    assert [p.name for p, _ in written] == [f.stem + ".csv" for f in query_files()]
    for (path, count), sql_file in zip(written, query_files()):
        columns, rows = run_query(db, sql_file)
        data = read(path)
        assert data[0] == columns and len(data) - 1 == count == len(rows)
    assert written[0][1] == 4                      # query 01: four role families
    assert "شركة النيل" in sum(read(written[3][0]), [])   # Arabic round-trip
    assert path.read_bytes().startswith(b"\xef\xbb\xbf")   # BOM for Excel


def test_hidden_employers_row_has_empty_cells(db, tmp_path):
    apply_views(db)
    insert(db, [("Data Analyst", "A", 1, []), ("Data Analyst", "شركة غير معلنة", 1, [])])
    export_all(db, tmp_path)
    rows = read(tmp_path / "04_companies_hiring.csv")
    assert rows[-1][0] == "" and rows[-1][3] == ""   # NULL rank and NULL family -> empty
