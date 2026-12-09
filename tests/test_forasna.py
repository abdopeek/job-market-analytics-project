import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from data_collectors.base import COMPLETE, FAILED, PARTIAL
from data_collectors.forasna import (CATEGORY_KEY, FIELDS_KEY, ForasnaCollector, find_category, find_fields, find_job_posting,
                                     parse_description, parse_location, posting_id)
from data_collectors.http import HttpError
from data_collectors.registry import get_collector
from data_collectors.target import is_target
from database.db import CHANGED, INSERTED, UNCHANGED, upsert_raw_jobs

FIXTURES = Path(__file__).parent / "fixtures" / "forasna"
BASE = "https://forasna.com"
IT_CATEGORY = "تكنولوجيا معلومات واتصالات"


def fixture(name):
    return (FIXTURES / name).read_text(encoding="utf-8")


def stored(name):
    """What the collector would cache / store in description_raw for a fixture page."""
    html = fixture(name)
    posting = find_job_posting(html)
    posting[CATEGORY_KEY] = find_category(html)
    return json.dumps(posting, ensure_ascii=False)


def new_collector(http=None, cache_dir="unused"):
    return ForasnaCollector(http=http, cache_dir=cache_dir)


# ── parsing real (trimmed) pages ──
def test_standard_posting_fields():
    job = new_collector().build_job("450083", "u", stored("standard_driver.html"))
    assert (job.title, job.company, job.location) == ("سائق خاص", "الريفى للاستيراد والتصدير", "السادس من اكتوبر, الجيزة")
    assert job.date_posted == "2026-12-07"
    assert job.category == "قيادة وتوصيل"
    assert (job.parse_status, job.source, job.external_id) == (COMPLETE, "forasna", "450083")
    assert job.description.startswith("المهام الوظيفية:\nقيادة السيارة")      # blank lines dropped


def test_it_category_and_target_filter():
    job = new_collector().build_job("449860", "u", stored("it_programmer.html"))
    assert job.category == IT_CATEGORY
    assert is_target("وظيفة غامضة", job.category) is False   # the category alone is no longer proof
    assert is_target(job.title, job.category) is True
    support = new_collector().build_job("449838", "u", stored("it_support.html"))
    assert support.category == IT_CATEGORY and support.parse_status == COMPLETE


def test_a_posting_without_description_is_partial_but_keeps_its_fields():
    job = new_collector().build_job("445238", "u", stored("no_description.html"))
    assert job.parse_status == PARTIAL and job.description is None
    assert job.title and job.company and job.date_posted


def test_missing_fields_become_none_not_errors():
    raw = json.dumps({"@type": "JobPosting", "description": "Do the work"})
    job = new_collector().build_job("1", "u", raw)
    assert (job.title, job.company, job.location, job.date_posted, job.category) == (None,) * 5
    assert (job.description, job.parse_status) == ("Do the work", COMPLETE)


@pytest.mark.parametrize("raw", [None, "", "not json", "[]", json.dumps({"description": " \n \xa0 "}),
                                 json.dumps({"description": ["list"]})])
def test_no_usable_description_is_partial(raw):
    assert parse_description(raw) is None
    assert new_collector().build_job("1", "u", raw).parse_status == PARTIAL


def test_a_failed_fetch_is_failed():
    assert new_collector().build_job("1", "u", None, fetched=False).parse_status == FAILED


@pytest.mark.parametrize("posting, expected", [
    ({}, None),
    ({"jobLocation": {"address": {"addressRegion": "القاهرة"}}}, "القاهرة"),
    ({"jobLocation": [{"address": {"addressLocality": "المعادي", "addressRegion": "القاهرة"}},
                      {"address": {"addressLocality": "المعادي", "addressRegion": "القاهرة"}},
                      {"address": {"addressRegion": "الجيزة"}}]}, "المعادي, القاهرة; الجيزة"),
])
def test_parse_location(posting, expected):
    assert parse_location(posting) == expected


def test_posting_id_and_category_edge_cases():
    assert posting_id(f"{BASE}/job/p/some-title-123-450083") == "450083"
    assert posting_id(f"{BASE}/job/p/%D8%B3-450083?x=1") == "450083"
    assert posting_id(f"{BASE}/company/foo-12") is None
    assert find_category("<html>nothing</html>") is None
    assert find_job_posting(fixture("closed.html")) is None


# ── collector with a fake network ──
def url_of(job_id):
    """The real sitemap url of a fixture posting."""
    return next(u for _, xml in [(0, fixture("sitemap5.xml")), (0, fixture("sitemap6.xml"))]
                for u in xml.split("<loc>") if u.split("</loc>")[0].endswith("-" + job_id)).split("</loc>")[0]


class FakeHttp:
    """get_text serves the sitemaps; request serves posting pages: id -> html, an Exception, or a redirect."""
    def __init__(self, pages=None):
        self.pages = pages or {}
        self.texts = {f"{BASE}/{n}": fixture(n) for n in ("sitemap.xml", "sitemap2.xml", "sitemap5.xml", "sitemap6.xml")}
        self.requested = []

    def get_text(self, url):
        self.requested.append(url)
        if url not in self.texts:
            raise HttpError(f"no such sitemap {url}")
        return self.texts[url]

    def request(self, method, url):
        self.requested.append(url)
        result = self.pages.get(posting_id(url))
        if isinstance(result, Exception):
            raise result
        if isinstance(result, tuple):                        # ("redirect", final_url)
            return SimpleNamespace(url=result[1], text="<html>some other job</html>")
        return SimpleNamespace(url=url, text=result or "<html>no posting here</html>")


def test_list_jobs_reads_every_numbered_sitemap_and_dedupes(tmp_path):
    http = FakeHttp()
    ids = [i for i, _ in new_collector(http, tmp_path).list_jobs()]
    # 3 ids from sitemap5, then 2 new ones from sitemap6 (449860 repeats); the category page is ignored
    assert ids == ["450083", "445238", "449860", "400000", "449838"]
    # the /careers/ sitemap index is not followed
    assert http.requested == [f"{BASE}/sitemap.xml"] + [f"{BASE}/sitemap{n}.xml" for n in (2, 5, 6)]


def test_query_and_fragment_are_stripped_from_sitemap_urls(tmp_path):
    http = FakeHttp()
    http.texts[f"{BASE}/sitemap6.xml"] = f"<loc>{BASE}/job/p/x-77?utm_source=a#top</loc>"
    assert ("77", f"{BASE}/job/p/x-77") in new_collector(http, tmp_path).list_jobs()


def test_a_failing_sitemap_page_keeps_the_others(tmp_path):
    http = FakeHttp()
    del http.texts[f"{BASE}/sitemap6.xml"]
    assert len(new_collector(http, tmp_path).list_jobs()) == 3


def test_collect_sets_status_from_what_happened(tmp_path):
    http = FakeHttp({
        "450083": fixture("standard_driver.html"),
        "445238": HttpError("boom"),                                   # fetch failed
        "449860": ("redirect", f"{BASE}/job/p/other-999"),             # sent to another job
        # 400000: expired posting, page without a JobPosting block
    })
    jobs = {j.external_id: j for j in new_collector(http, tmp_path).collect(limit=4)}
    assert [jobs[i].parse_status for i in ("450083", "445238", "449860", "400000")] == [COMPLETE, FAILED, PARTIAL, PARTIAL]
    assert jobs["449860"].title is None            # the other job's data was NOT stored under this id


def test_pages_are_cached_so_a_posting_is_fetched_once(tmp_path):
    http = FakeHttp({"450083": fixture("standard_driver.html")})
    c = new_collector(http, tmp_path)
    first = list(c.collect(limit=1))[0]
    second = list(c.collect(limit=1))[0]
    assert [r for r in http.requested if "/job/p/" in r] == [url_of("450083")]
    assert (first.description, first.description_raw) == (second.description, second.description_raw)


def test_parse_page_matches_what_collect_stored(tmp_path):
    http = FakeHttp({"450083": fixture("standard_driver.html")})
    job = list(new_collector(http, tmp_path).collect(limit=1))[0]
    assert ForasnaCollector.parse_page(job.description_raw) == job.description    # what reparse relies on


def test_registry_builds_forasna():
    assert get_collector("forasna").source == "forasna"


def test_rerunning_the_same_collection_adds_no_duplicates(db, tmp_path):
    http = FakeHttp({"450083": fixture("standard_driver.html"), "449860": fixture("it_programmer.html")})
    batch = list(new_collector(http, tmp_path).collect(limit=3))     # 2 complete + 1 partial (445238, no page)
    assert dict(upsert_raw_jobs(db, batch)) == {INSERTED: 3, UNCHANGED: 0, CHANGED: 0}
    assert dict(upsert_raw_jobs(db, batch)) == {INSERTED: 0, UNCHANGED: 3, CHANGED: 0}
    cur = db.cursor()
    cur.execute("SELECT count(*) FROM raw_jobs WHERE source = 'forasna'")
    assert cur.fetchone()[0] == 3


# ── job-details box (source_fields) ──
def test_fields_are_the_raw_page_text():
    full = find_fields(fixture("graphic_designer.html"))
    assert full["experience"] == "3-10 سنوات خبرة"                     # the invisible left-to-right mark is dropped
    assert full["education"].startswith("مؤهل عالي (كلية الفنون التطبيقية")
    assert find_fields(fixture("lab_technician.html")) == {"experience": None, "education": "ثانوية فنية نظام ٣ سنوات (متوسط)"}


def test_page_without_the_box_gives_none_values_and_no_source_fields():
    assert find_fields("<html>nothing</html>") == {"experience": None, "education": None}
    raw = json.dumps({"@type": "JobPosting", "description": "x", FIELDS_KEY: {"experience": None, "education": None}})
    assert new_collector().build_job("1", "u", raw).source_fields is None


def test_build_job_sets_source_fields_from_the_stored_json(tmp_path):
    http = FakeHttp({"448589": fixture("graphic_designer.html")})
    c = new_collector(http, tmp_path)
    raw = c.fetch_posting("448589", f"{BASE}/job/p/x-448589")
    assert json.loads(raw)[FIELDS_KEY]["experience"] == "3-10 سنوات خبرة"
    assert c.build_job("448589", "u", raw).source_fields["experience"] == "3-10 سنوات خبرة"
    assert new_collector().build_job("448589", "u", stored("it_programmer.html")).source_fields is None   # old cache format
