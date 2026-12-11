import html
from pathlib import Path
from urllib.parse import quote

import pytest

from data_collectors import taleo
from data_collectors.base import COMPLETE, FAILED, PARTIAL
from data_collectors.http import HttpError
from data_collectors.registry import get_collector
from data_collectors.taleo import TaleoCollector, parse_description, parse_location

FIXTURES = Path(__file__).parent / "fixtures" / "cib"


def fixture(name):
    return (FIXTURES / name).read_text(encoding="utf-8")


def page(*tokens):
    """A minimal Taleo-like page whose initialHistory holds the given '!|!' separated tokens."""
    value = quote("!|!".join(tokens))
    return f'<html><body><input id="initialHistory" value="{html.escape(value, quote=True)}"/></body></html>'


# ── parse_description ──
def test_standard_posting_is_cut_into_clean_text():
    d = parse_description(fixture("standard_teller.html"))
    assert d.startswith("Job PURPOSE:\n")
    assert "KEY ACCOUNTABILITIES" in d and "Qualifications:" in d
    assert d.endswith("e-mail")
    assert "<" not in d and "\\" not in d          # no cut-off tags, no Taleo escapes
    assert d.count("Job PURPOSE") == 1             # the duplicated copy is gone


def test_posting_without_standard_headings_is_still_extracted():
    # this is a page the old "Job Purpose / Key Accountabilities" regex marked as partial
    d = parse_description(fixture("announcement_no_headings.html"))
    assert d.startswith("CIB Egypt is pleased to announce")
    assert d.endswith("ITI 2026 Graduates from all tracks can apply.")


def test_duplicate_blocks_are_dropped_whatever_their_order():
    p = page("a", "!*!<p>One</p>", "!*!<p>Two</p>", "!*!<p>One</p>", "!*!<p>Two</p>", "end")
    assert parse_description(p) == "One\n\nTwo"
    q = page("a", "!*!<p>One</p>", "!*!<p>One</p>", "!*!<p>Two</p>", "!*!<p>Two</p>", "end")
    assert parse_description(q) == "One\n\nTwo"


def test_cut_off_tag_at_the_end_of_a_block_is_removed():
    p = page("!*!<p>Duty one</p><span style=\"font-family:", "!*!<p>Qualifications</p>")
    assert parse_description(p) == "Duty one\n\nQualifications"


def test_taleo_escapes_and_nbsp_are_cleaned():
    p = page("!*!<p>Job PURPOSE\\:&nbsp;lead\\, teams</p>")
    assert parse_description(p) == "Job PURPOSE: lead, teams"


@pytest.mark.parametrize("bad", [None, "", "<html></html>",
                                 '<input id="initialHistory" value=""/>',
                                 page("no", "description", "blocks")])
def test_pages_without_a_description_give_none(bad):
    assert parse_description(bad) is None


# ── parse_location ──
@pytest.mark.parametrize("raw, expected", [
    ('["Egypt-Cairo-MERRYLAND"]', "Egypt-Cairo-MERRYLAND"),
    ('["Egypt-Cairo-A", "Egypt-Giza-B"]', "Egypt-Cairo-A; Egypt-Giza-B"),
    ("Egypt-Cairo-PLAIN", "Egypt-Cairo-PLAIN"),
    ("[]", None), ("", None), (None, None),
])
def test_parse_location(raw, expected):
    assert parse_location(raw) == expected


# ── collector with a fake network ──
class FakeHttp:
    def __init__(self, listing_pages=(), details=None, fail_page=None):
        self.listing_pages = list(listing_pages)
        self.details = details or {}
        self.fail_page = fail_page
        self.posted_pages = []
        self.fetched = []

    def post_json(self, url, payload):
        n = payload["pageNo"]
        self.posted_pages.append(n)
        if n == self.fail_page:
            raise HttpError("boom")
        return self.listing_pages[n - 1] if n <= len(self.listing_pages) else {"requisitionList": []}

    def get_text(self, url):
        job_id = url.rsplit("=", 1)[1]
        self.fetched.append(job_id)
        result = self.details.get(job_id)
        if isinstance(result, Exception):
            raise result
        return result


def item(job_id, title="T", loc='["Egypt-Cairo-X"]'):
    return {"contestNo": job_id, "column": [title, "", loc, ""]}


def listing(items, total, size=2):
    return {"requisitionList": items, "pagingData": {"pageSize": size, "totalCount": total}}


@pytest.fixture(autouse=True)
def _tmp_cache(tmp_path):
    """Every test gets its own cache folder, so no test touches the real cache/."""
    global CACHE
    CACHE = tmp_path


def collector(http, cache_dir=None):
    return TaleoCollector("cib", "Test Bank", "example.taleo.net", "sec", "1", http=http,
                          cache_dir=cache_dir or CACHE)


GOOD = page("!*!<p>Job PURPOSE: do it</p>")


def test_list_jobs_walks_every_page_and_dedupes():
    http = FakeHttp([listing([item("A"), item("B")], 5), listing([item("B"), item("C")], 5),
                     listing([item("D")], 5)])
    jobs = collector(http).list_jobs()
    assert [j[0] for j in jobs] == ["A", "B", "C", "D"]
    assert http.posted_pages == [1, 2, 3]          # exactly the pages that exist, no extra request


def test_list_jobs_has_no_state_between_calls():
    # regression: the old module-level pageNo made a second call start past the last page
    c = collector(FakeHttp([listing([item("A")], 1)]))
    assert c.list_jobs() == c.list_jobs()


def test_list_jobs_parses_title_and_location():
    c = collector(FakeHttp([listing([item("A", " Teller ", '["Egypt-Giza-Y"]')], 1)]))
    assert c.list_jobs() == [("A", "Teller", "Egypt-Giza-Y")]


def test_list_jobs_first_page_failure_raises():
    with pytest.raises(HttpError):
        collector(FakeHttp(fail_page=1)).list_jobs()


def test_list_jobs_later_page_failure_keeps_what_it_has():
    http = FakeHttp([listing([item("A"), item("B")], 4)], fail_page=2)
    assert [j[0] for j in collector(http).list_jobs()] == ["A", "B"]


def test_collect_sets_status_from_what_happened():
    http = FakeHttp(
        [listing([item("OK"), item("EMPTY")], 3), listing([item("DOWN")], 3)],
        details={"OK": GOOD, "EMPTY": "<html>no history here</html>", "DOWN": HttpError("500")},
    )
    jobs = {j.external_id: j for j in collector(http).collect()}
    assert jobs["OK"].parse_status == COMPLETE and jobs["OK"].description == "Job PURPOSE: do it"
    assert jobs["EMPTY"].parse_status == PARTIAL and jobs["EMPTY"].description is None
    assert jobs["EMPTY"].description_raw is not None
    assert jobs["DOWN"].parse_status == FAILED and jobs["DOWN"].description_raw is None


def test_collect_fills_the_raw_job_fields():
    http = FakeHttp([listing([item("A", "Teller", '["Egypt-Cairo-Z"]')], 1)], details={"A": GOOD})
    job = next(iter(collector(http).collect()))
    assert (job.source, job.company, job.title, job.location) == ("cib", "Test Bank", "Teller", "Egypt-Cairo-Z")
    assert job.url == "https://example.taleo.net/careersection/sec/jobdetail.ftl?job=A"
    assert job.date_posted is None and job.extract_status is None


def test_collect_respects_limit_and_handles_an_empty_board():
    http = FakeHttp([listing([item("A"), item("B")], 2)], details={"A": GOOD, "B": GOOD})
    assert [j.external_id for j in collector(http).collect(limit=1)] == ["A"]
    assert http.fetched == ["A"]
    assert list(collector(FakeHttp([])).collect()) == []      # the old code divided by zero here


def test_a_parser_crash_becomes_partial_not_an_exception(monkeypatch):
    def boom(_):
        raise RuntimeError("weird page")
    monkeypatch.setattr(taleo, "parse_description", boom)
    job = collector(FakeHttp()).build_job("A", "T", "L", "<html></html>")
    assert job.parse_status == PARTIAL


# ── registry ──
def test_registry_builds_cib_and_rejects_unknown_sources():
    c = get_collector("cib")
    assert (c.source, c.host, c.career_section) == ("cib", "cibeg.taleo.net", "cib_ex")
    assert "portal=8105020225" in c.search_url
    with pytest.raises(ValueError, match="unknown source"):
        get_collector("nope")


# ── politeness: honest User-Agent, delay, page cache ──
def test_default_client_is_polite():
    c = TaleoCollector("cib", "B", "example.taleo.net", "sec", "1")
    assert c.http.delay == 1.5
    assert c.http.session.headers["User-Agent"] == taleo.USER_AGENT
    assert "Mozilla" not in taleo.USER_AGENT and "Referer" not in c.http.session.headers


def test_cached_page_is_not_fetched_again_and_bad_pages_are_not_cached(tmp_path):
    http = FakeHttp([listing([item("OK"), item("EMPTY"), item("DOWN")], 3, size=3)] * 2,
                    details={"OK": GOOD, "EMPTY": "<html>no history here</html>", "DOWN": HttpError("500")})
    c = collector(http, cache_dir=tmp_path)
    first = {j.external_id: j for j in c.collect()}
    second = {j.external_id: j for j in c.collect()}
    assert http.fetched == ["OK", "EMPTY", "DOWN", "EMPTY", "DOWN"]   # OK was read from disk the 2nd time
    assert sorted(p.name for p in tmp_path.iterdir()) == ["OK.html"]
    assert second["OK"].description == first["OK"].description and second["OK"].parse_status == COMPLETE
