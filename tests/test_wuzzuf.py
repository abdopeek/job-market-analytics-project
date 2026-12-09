import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from data_collectors.base import COMPLETE, FAILED, PARTIAL
from data_collectors.http import HttpError
from data_collectors.registry import get_collector
from data_collectors.wuzzuf import (FIELDS_KEY, ROLES_KEY, WuzzufCollector, find_fields, find_job_posting, find_work_roles, html_to_text,
                                    parse_description, parse_location, posting_id)

FIXTURES = Path(__file__).parent / "fixtures" / "wuzzuf"
BASE = "https://wuzzuf.net"
ENGINEER = "mjbvfa4n12yw"
ENGINEER_URL = f"{BASE}/jobs/p/{ENGINEER}-technical-office-engineer-mobica-giza-egypt"


def fixture(name):
    return (FIXTURES / name).read_text(encoding="utf-8")


def raw_of(name):
    """What the collector stores in description_raw for a fixture page."""
    return json.dumps(find_job_posting(fixture(name)), ensure_ascii=False)


def page_with(posting):
    return f'<html><script type="application/ld+json">{json.dumps(posting)}</script></html>'


# ── parsing real (trimmed) pages ──
def test_standard_posting_fields():
    c = WuzzufCollector(http=None, cache_dir="unused")
    job = c.build_job(ENGINEER, ENGINEER_URL, raw_of("standard_engineer.html"))
    assert (job.title, job.company, job.location) == ("Technical Office Engineer", "Mobica", "Mohandessin, Giza")
    assert job.date_posted == "2026-10-07"
    assert job.parse_status == COMPLETE
    assert job.description.startswith("Job Description\nPrepare and review shop drawings")
    assert "Job Requirements" in job.description
    assert "<" not in job.description                         # no leftover HTML


def test_page_has_other_json_ld_blocks_but_we_pick_the_job_posting():
    assert find_job_posting(fixture("with_salary.html"))["@type"] == "JobPosting"


def test_confidential_company_is_kept_as_is():
    job = WuzzufCollector(http=None, cache_dir="x").build_job("fr6rpgy2vyfj", "u", raw_of("confidential_company.html"))
    assert job.company == "Confidential"


def test_html_to_text_does_not_read_wrapped_bullets_twice_or_split_inline_tags():
    html = "<h1>H</h1><ul><li><p>Use <strong>Excel</strong>, well.</p></li><li>Plain\xa0bullet</li></ul>"
    assert html_to_text(html) == "H\nUse Excel, well.\nPlain bullet"


# ── missing fields / empty / closed ──
def test_missing_fields_become_none_not_errors():
    raw = json.dumps({"@type": "JobPosting", "description": "<p>Do the work</p>"})
    job = WuzzufCollector(http=None, cache_dir="x").build_job("abc", "u", raw)
    assert (job.title, job.company, job.location, job.date_posted) == (None, None, None, None)
    assert (job.description, job.parse_status) == ("Do the work", COMPLETE)


@pytest.mark.parametrize("raw", [None, "", "not json", "[]", json.dumps({"description": "  <p> </p> "})])
def test_no_usable_description_is_partial(raw):
    assert parse_description(raw) is None
    assert WuzzufCollector(http=None, cache_dir="x").build_job("abc", "u", raw).parse_status == PARTIAL


def test_a_failed_fetch_is_failed():
    assert WuzzufCollector(http=None, cache_dir="x").build_job("abc", "u", None, fetched=False).parse_status == FAILED


@pytest.mark.parametrize("posting, expected", [
    ({}, None),
    ({"jobLocation": {"address": {"addressRegion": "Cairo"}}}, "Cairo"),
    ({"jobLocation": [{"address": {"addressLocality": "Maadi", "addressRegion": "Cairo"}},
                      {"address": {"addressLocality": "Maadi", "addressRegion": "Cairo"}},
                      {"address": {"addressRegion": "Giza"}}]}, "Maadi, Cairo; Giza"),
])
def test_parse_location(posting, expected):
    assert parse_location(posting) == expected


def test_posting_id():
    assert posting_id(ENGINEER_URL) == ENGINEER
    assert posting_id(f"{BASE}/jobs/p/{ENGINEER}") == ENGINEER
    assert posting_id(f"{BASE}/jobs/careers/x-Egypt-1") is None


# ── collector with a fake network ──
class FakeHttp:
    """get_text serves the sitemaps; request serves posting pages: id -> html, an Exception, or a redirect."""
    def __init__(self, pages=None):
        self.pages = pages or {}
        self.texts = {f"{BASE}/{n}": fixture(n) for n in ("sitemap.xml", "sitemap-job-1.xml", "sitemap-job-2.xml")}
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


def collector(tmp_path, http):
    return WuzzufCollector(http=http, cache_dir=tmp_path)


def test_list_jobs_reads_every_job_sitemap_and_dedupes(tmp_path):
    http = FakeHttp()
    ids = [i for i, _ in collector(tmp_path, http).list_jobs()]
    # 3 + 2 new ids; the repeated posting in sitemap 2 is kept once; learning/saudi/template sitemaps are skipped
    assert ids == [ENGINEER, "eshexv43s49q", "xlbkr2r6fuze", "i6ykkjhcg00c", "kludp5r2mkvo"]
    assert http.requested == [f"{BASE}/sitemap.xml", f"{BASE}/sitemap-job-1.xml", f"{BASE}/sitemap-job-2.xml"]


def test_a_failing_sitemap_page_keeps_the_others(tmp_path):
    http = FakeHttp()
    del http.texts[f"{BASE}/sitemap-job-2.xml"]
    assert len(collector(tmp_path, http).list_jobs()) == 3


def test_collect_sets_status_from_what_happened(tmp_path):
    http = FakeHttp({
        ENGINEER: fixture("standard_engineer.html"),
        "eshexv43s49q": HttpError("boom"),                                   # fetch failed
        "xlbkr2r6fuze": ("redirect", f"{BASE}/jobs/p/other123456-x"),      # closed: sent to another job
        # i6ykkjhcg00c: page without a posting block
    })
    jobs = {j.external_id: j for j in collector(tmp_path, http).collect(limit=4)}
    assert [jobs[i].parse_status for i in (ENGINEER, "eshexv43s49q", "xlbkr2r6fuze", "i6ykkjhcg00c")] == \
           [COMPLETE, FAILED, PARTIAL, PARTIAL]
    assert jobs["xlbkr2r6fuze"].title is None            # the other job's data was NOT stored under this id
    assert jobs[ENGINEER].source == "wuzzuf"


def test_pages_are_cached_so_a_posting_is_fetched_once(tmp_path):
    http = FakeHttp({ENGINEER: fixture("standard_engineer.html")})
    c = collector(tmp_path, http)
    first = list(c.collect(limit=1))[0]
    second = list(c.collect(limit=1))[0]
    assert http.requested.count(ENGINEER_URL) == 1
    assert (first.description, first.description_raw) == (second.description, second.description_raw)


def test_parse_page_matches_what_collect_stored(tmp_path):
    http = FakeHttp({ENGINEER: fixture("standard_engineer.html")})
    job = list(collector(tmp_path, http).collect(limit=1))[0]
    assert WuzzufCollector.parse_page(job.description_raw) == job.description    # what reparse relies on


def test_registry_builds_wuzzuf():
    assert get_collector("wuzzuf").source == "wuzzuf"


# ── categories (Wuzzuf "work roles") and the cache ──
def test_work_roles_come_from_this_posting_not_the_similar_jobs():
    page = fixture("standard_engineer.html")          # its store also holds 12 similar jobs with other roles
    assert find_work_roles(page, ENGINEER) == ["Engineering - Other"]
    assert find_work_roles(page, "fo1acn6wstx5") == ["Engineering - Construction/Civil/Architecture",
                                                     "Engineering - Mechanical/Electrical", "Engineering - Other"]


@pytest.mark.parametrize("page", [None, "", "<html>no store</html>", "<script>Wuzzuf.initialStoreState = {broken</script>",
                                  '<script>Wuzzuf.initialStoreState = {"entities": {}};</script>'])
def test_no_or_broken_store_gives_no_roles(page):
    assert find_work_roles(page, ENGINEER) == []


def test_collect_stores_the_category(tmp_path):
    http = FakeHttp({ENGINEER: fixture("standard_engineer.html")})
    job = list(collector(tmp_path, http).collect(limit=1))[0]
    assert job.category == "Engineering - Other"
    assert json.loads(job.description_raw)[ROLES_KEY] == ["Engineering - Other"]


def test_a_posting_without_roles_has_no_category(tmp_path):
    http = FakeHttp({ENGINEER: fixture("with_salary.html").replace("iyikdarkrx8n", ENGINEER)})
    assert list(collector(tmp_path, http).collect(limit=1))[0].category is None


def test_a_cache_file_from_before_categories_is_fetched_once_more(tmp_path):
    (tmp_path / f"{ENGINEER}.json").write_text(raw_of("standard_engineer.html"), encoding="utf-8")   # no roles key
    http = FakeHttp({ENGINEER: fixture("standard_engineer.html")})
    c = collector(tmp_path, http)
    assert list(c.collect(limit=1))[0].category == "Engineering - Other"
    list(c.collect(limit=1))
    assert http.requested.count(ENGINEER_URL) == 1    # refreshed once, then served from the cache


# ── job-details box (source_fields) ──
def test_fields_come_from_this_posting_not_the_first_one_in_the_page():
    # the fixture lists a "similar job" (2-5 years) BEFORE the main one
    fields = find_fields(fixture("ai_engineer.html"), "pcajnbfwstm2")
    assert (fields["experience_min"], fields["experience_max"], fields["education"]) == (2, 7, "Not Specified")
    assert fields["keywords"][:2] == ["AI", "Computer Science"]


def test_saudi_page_fields_and_open_ended_experience():
    fields = find_fields(fixture("saudi_fullstack.html"), "6lmj1skqv1yz")
    assert (fields["experience_min"], fields["experience_max"], fields["education"]) == (4, None, "Bachelor's Degree")
    assert posting_id("https://wuzzuf.net/saudi/jobs/p/6lmj1skqv1yz-senior-full-stack") == "6lmj1skqv1yz"


def test_page_without_the_box_gives_none():
    assert find_fields("<html>no store</html>", "abc") is None
    page = '<script>Wuzzuf.initialStoreState = {"entities":{"job":{"collection":{"a":{"attributes":{"uri":"jobs/p/abc-x"}}}}}};</script>'
    assert find_fields(page, "abc") == {"experience_min": None, "experience_max": None, "education": None, "keywords": []}


def test_build_job_sets_source_fields_and_old_cache_without_the_key_is_used_as_is(tmp_path):
    http = FakeHttp({"pcajnbfwstm2": fixture("ai_engineer.html")})
    c = collector(tmp_path, http)
    url = f"{BASE}/jobs/p/pcajnbfwstm2-ai-engineer"
    raw = c.fetch_posting("pcajnbfwstm2", url)
    built = c.build_job("pcajnbfwstm2", url, raw)
    assert built.source_fields["experience_min"] == 2 and built.source_fields["keywords"][0] == "AI"
    # a cache file saved with roles but without the box is served without a new request
    old = json.loads(raw)
    del old[FIELDS_KEY]
    (tmp_path / "pcajnbfwstm2.json").write_text(json.dumps(old), encoding="utf-8")
    n = len(http.requested)
    assert c.build_job("pcajnbfwstm2", url, c.fetch_posting("pcajnbfwstm2", url)).source_fields is None
    assert len(http.requested) == n


def test_all_empty_box_is_stored_as_none_so_it_never_overwrites_a_good_one():
    raw = json.dumps({"title": "x", "description": "<p>d</p>",
                      "wuzzufFields": {"experience_min": None, "experience_max": None, "education": None, "keywords": []}})
    assert WuzzufCollector(http=object()).build_job("abc", "https://wuzzuf.net/jobs/p/abc-x", raw).source_fields is None
