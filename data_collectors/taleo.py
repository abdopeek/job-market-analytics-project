"""Collector for any Oracle Taleo "careersection" job board (CIB is one instance, see registry.py)."""
import copy
import json
import logging
import re
from pathlib import Path
from typing import Iterator, Optional
from urllib.parse import unquote

from bs4 import BeautifulSoup

from data_collectors.base import COMPLETE, FAILED, PARTIAL, RawJob
from data_collectors.http import HttpClient, HttpError

log = logging.getLogger(__name__)

# Says who we are and why; DELAY keeps us to one slow request at a time (HttpClient also retries with backoff).
USER_AGENT = "job-market-student-project/0.1 (educational research; polite crawler, 1.5s delay)"
DELAY = 1.5          # seconds between requests; the brief allows 1-3 s
MAX_PAGES = 200  # safety net so a misbehaving paging response can never loop forever

# Search request body, as the Taleo web UI sends it. Only "pageNo" changes between pages.
SEARCH_PAYLOAD = {
    "multilineEnabled": True,
    "sortingSelection": {"sortBySelectionParam": "3", "ascendingSortingOrder": "false"},
    "fieldData": {"fields": {"KEYWORD": "", "LOCATION": ""}, "valid": True},
    "filterSelectionParam": {"searchFilterSelections": [
        {"id": i, "selectedValues": []} for i in ("POSTING_DATE", "LOCATION", "JOB_FIELD", "ORGANIZATION")]},
    "advancedSearchFiltersSelectionParam": {"searchFilterSelections": [
        {"id": i, "selectedValues": []}
        for i in ("ORGANIZATION", "LOCATION", "JOB_FIELD", "JOB_NUMBER", "URGENT_JOB")]},
    "pageNo": 1,
}


def parse_location(column):
    """The listing gives locations as a JSON list in a string, e.g. '["Egypt-Cairo-MERRYLAND"]'."""
    if not column:
        return None
    try:
        value = json.loads(column)
    except ValueError:
        value = column
    if isinstance(value, list):
        value = "; ".join(str(v).strip() for v in value if str(v).strip())
    return str(value).strip() or None


def parse_description(html):
    """Cut the posting text out of a Taleo job page. Returns None if the page has no description.

    The page keeps its state in a hidden input ("initialHistory"): URL-encoded tokens separated by
    "!|!". The description sections are the tokens that start with "!*!", and each one appears
    twice (display copy + form copy), so we keep the first occurrence of each, in order.
    """
    if not html:
        return None
    history = BeautifulSoup(html, "html.parser").find("input", {"id": "initialHistory"})
    if history is None or not history.get("value"):
        return None

    blocks = []
    for token in unquote(history["value"]).split("!|!"):
        if token.startswith("!*!") and token not in blocks:
            blocks.append(token)

    sections = []
    for block in blocks:
        fragment = re.sub(r"<[^<>]*$", "", block[3:])   # blocks can end in a cut-off tag like '<span style="font-family:'
        text = BeautifulSoup(fragment, "html.parser").get_text(separator="\n", strip=True)
        text = text.replace("\xa0", " ")
        text = re.sub(r"\\([^\w\s])", r"\1", text)      # Taleo escapes punctuation, e.g. "Purpose\:"
        text = re.sub(r"[ \t]+\n", "\n", text)
        if text.strip():
            sections.append(text.strip())
    if not sections:
        return None
    return re.sub(r"\n{3,}", "\n\n", "\n\n".join(sections))


class TaleoCollector:
    def __init__(self, source, company, host, career_section, portal, lang="en", http=None, cache_dir=None):
        self.source = source
        self.company = company
        self.host = host
        self.career_section = career_section
        self.portal = portal
        self.lang = lang
        self.http = http or HttpClient(headers=self._headers(), delay=DELAY)
        # Detail pages are cached here (cache/<source>/<job_id>.html); the listing never is.
        self.cache_dir = Path(cache_dir) if cache_dir else Path(__file__).resolve().parent.parent / "cache" / source

    # ── urls ──
    @property
    def search_url(self):
        return (f"https://{self.host}/careersection/rest/jobboard/searchjobs"
                f"?lang={self.lang}&portal={self.portal}")

    def detail_url(self, job_id):
        return f"https://{self.host}/careersection/{self.career_section}/jobdetail.ftl?job={job_id}"

    def _headers(self):
        # Only what the endpoint needs to answer; we do not pretend to be a browser.
        return {
            "User-Agent": USER_AGENT,
            "Accept": "application/json, text/javascript, */*; q=0.01",
            "Accept-Language": "en-US,en;q=0.9",
            "Content-Type": "application/json",
            "tz": "GMT+03:00",
            "tzname": "Africa/Cairo",
            "Cookie": f"locale={self.lang}",
        }

    # ── listing ──
    def list_jobs(self):
        """All open postings as [(job_id, title, location)], following the paging info."""
        jobs = {}                       # dict: a posting that shifts between pages is only kept once
        page, pages = 1, 1
        while page <= pages and page <= MAX_PAGES:
            payload = copy.deepcopy(SEARCH_PAYLOAD)
            payload["pageNo"] = page
            try:
                data = self.http.post_json(self.search_url, payload)
            except (HttpError, ValueError) as e:
                if page == 1:
                    raise                # nothing collected yet: the caller must know
                log.error("listing page %d failed, stopping with %d jobs: %s", page, len(jobs), e)
                break
            items = data.get("requisitionList") or []
            if not items:
                break
            paging = data.get("pagingData") or {}
            size = paging.get("pageSize") or len(items)
            pages = -(paging.get("totalCount", 0) // -size) if size else 1
            for item in items:
                columns = item.get("column") or []
                job_id = item.get("contestNo")
                if not job_id or job_id in jobs:
                    continue
                title = (columns[0] if columns else "") or None
                location = parse_location(columns[2]) if len(columns) > 2 else None
                jobs[job_id] = (job_id, title.strip() if title else None, location)
            page += 1
        return list(jobs.values())

    # ── detail ──
    @staticmethod
    def parse_page(html):
        """Cleaned description for a stored page (used by reparse, no network)."""
        return parse_description(html)

    def build_job(self, job_id, title, location, html):
        """Turn one listing row + its fetched page into a RawJob. Never raises."""
        description = None
        if html is not None:
            try:
                description = parse_description(html)
            except Exception as e:                      # a weird page must not stop the whole run
                log.error("could not parse %s: %s: %s", job_id, type(e).__name__, e)
        if html is None:
            status = FAILED
        elif description is None:
            status = PARTIAL
        else:
            status = COMPLETE
        return RawJob(
            source=self.source, external_id=job_id, title=title, company=self.company,
            location=location, url=self.detail_url(job_id), description_raw=html,
            description=description, parse_status=status,
        )

    def _cache_file(self, job_id):
        return self.cache_dir / f"{job_id}.html"

    def fetch_page(self, job_id):
        """The detail page HTML, from the cache if we have it. Raises HttpError if the fetch fails.

        Only pages that have a description are cached: a failed or empty page is fetched again next run,
        so it can recover. Consequence: an edited posting is not noticed until its cache file is deleted.
        """
        cached = self._cache_file(job_id)
        if cached.exists():
            return cached.read_text(encoding="utf-8")
        html = self.http.get_text(self.detail_url(job_id))
        if parse_description(html) is not None:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            cached.write_text(html, encoding="utf-8")
        return html

    def collect(self, limit: Optional[int] = None) -> Iterator[RawJob]:
        listing = self.list_jobs()
        if limit:
            listing = listing[:limit]
        log.info("%s: %d postings listed", self.source, len(listing))
        for n, (job_id, title, location) in enumerate(listing, 1):
            try:
                html = self.fetch_page(job_id)
            except HttpError as e:
                log.error("%s: could not fetch %s: %s", self.source, job_id, e)
                html = None
            yield self.build_job(job_id, title, location, html)
            log.debug("%s: %d/%d", self.source, n, len(listing))
