"""Collector for Forasna (forasna.com), the Arabic sister site of Wuzzuf (same company, same page design).

How it works (no search or filter URLs, which robots.txt disallows):
  1. sitemap.xml lists sitemap1.xml, sitemap2.xml, ...; they mix company pages, category pages and job pages.
     We read each one and keep only the /job/p/ urls (today that is one sitemap, ~2,700 postings).
  2. Each posting page has a schema.org "JobPosting" block (JSON-LD) with title, company, location, posting date
     and the description as plain text. We read that block, not the visible page.

A posting's stable id is the number at the end of its URL: /job/p/<slug>-<id>.

The category ("تكنولوجيا معلومات واتصالات" = IT & telecom, ...) is not in the JobPosting block; it is the second
item of the page's BreadcrumbList block. We save it next to the posting under the key "forasnaCategory".

Incremental runs: like Wuzzuf, every fetched posting is cached on disk and never fetched again.
"""
import json
import logging
import re
from pathlib import Path
from typing import Iterator, Optional

from bs4 import BeautifulSoup

from data_collectors.base import COMPLETE, FAILED, PARTIAL, RawJob
from data_collectors.http import HttpClient, HttpError

log = logging.getLogger(__name__)

SITE = "https://forasna.com"
# Says who we are and why; the delay below keeps us to one slow request at a time.
USER_AGENT = "job-market-student-project/0.1 (educational research; polite crawler, 1.5s delay)"
DELAY = 1.5          # seconds between requests (one at a time); the brief allows 1-3 s
CATEGORY_KEY = "forasnaCategory"   # our own key, added to the stored JSON-LD
FIELDS_KEY = "forasnaFields"       # same idea: the "متطلبات الوظيفة" box (experience, education)
ID_RX = re.compile(r"/job/p/[^?#]*?-(\d+)(?:[?#]|$)")
SITEMAP_RX = re.compile(r"<loc>\s*([^<\s]*/sitemap\d+\.xml)\s*</loc>")   # not the /careers/ sitemap index
URL_RX = re.compile(r"<loc>\s*([^<\s]*/job/p/[^<\s]+)\s*</loc>")


def posting_id(url):
    """'https://forasna.com/job/p/some-title-450083' -> '450083' (None if not a posting url)."""
    m = ID_RX.search(url or "")
    return m.group(1) if m else None


def json_ld_blocks(html):
    """Every JSON-LD block of a page that parses to a dict."""
    if not html:
        return []
    blocks = []
    for tag in BeautifulSoup(html, "html.parser").find_all("script", type="application/ld+json"):
        try:
            data = json.loads(tag.string or "")
        except ValueError:
            continue
        if isinstance(data, dict):
            blocks.append(data)
    return blocks


def find_job_posting(html):
    """The JobPosting JSON-LD block of a page as a dict, or None. A page also has a breadcrumb block."""
    return next((b for b in json_ld_blocks(html) if b.get("@type") == "JobPosting"), None)


def find_category(html):
    """The posting's category from the breadcrumb (Home > category > title); None if the page has none."""
    for block in json_ld_blocks(html):
        if block.get("@type") == "BreadcrumbList":
            items = block.get("itemListElement") or []
            if len(items) >= 3 and isinstance(items[1], dict):
                return (items[1].get("name") or "").strip() or None
    return None


def find_fields(html):
    """{"experience": "3-10 سنوات خبرة", "education": "مؤهل عالي (...)"} as shown on the page; a missing item is None.

    The box is a list of <li><p><span>label</span></p><p class="item-info">value</p></li>.
    """
    wanted = {"سنين الخبرة": "experience", "المؤهل المطلوب": "education"}
    fields = {"experience": None, "education": None}
    for li in BeautifulSoup(html or "", "html.parser").find_all("li"):
        label, info = li.find("span"), li.find("p", class_="item-info")
        if label and info and label.get_text(strip=True) in wanted:
            text = re.sub(r"\s+", " ", info.get_text().replace("\u200e", "").replace("\u200f", "")).strip()
            text = re.sub(r"\s+\)", ")", re.sub(r"\(\s+", "(", text))      # "( كلية )" -> "(كلية)"
            fields[wanted[label.get_text(strip=True)]] = text or None
    return fields


def parse_description(raw):
    """Cleaned description from the stored JSON-LD text (what we keep in description_raw). None if empty.

    The description is already plain text; we only drop blank lines and stray spaces.
    """
    try:
        data = json.loads(raw) if raw else None
    except ValueError:
        return None
    if not isinstance(data, dict) or not isinstance(data.get("description"), str):
        return None
    lines = (re.sub(r"\s+", " ", line.replace("\xa0", " ")).strip() for line in data["description"].split("\n"))
    return "\n".join(line for line in lines if line) or None


def parse_location(posting):
    """'مدينة نصر, القاهرة' (area, governorate) from the address block; None if the posting has none."""
    places = posting.get("jobLocation") or []
    if isinstance(places, dict):
        places = [places]
    found = []
    for place in places:
        address = place.get("address") or {}
        parts = [address.get("addressLocality"), address.get("addressRegion")]
        text = ", ".join(p.strip() for p in parts if p and p.strip())
        if text and text not in found:
            found.append(text)
    return "; ".join(found) or None


class ForasnaCollector:
    source = "forasna"

    def __init__(self, http=None, cache_dir=None):
        self.http = http or HttpClient(headers={"User-Agent": USER_AGENT}, delay=DELAY)
        # One small file per posting id, so a posting is never fetched twice. Delete a file to refetch it.
        self.cache_dir = Path(cache_dir) if cache_dir else Path(__file__).resolve().parent.parent / "cache" / "forasna"

    # ── listing: sitemap ──
    def list_jobs(self):
        """[(posting_id, url)] for every posting in the sitemaps (each id once)."""
        index = self.http.get_text(f"{SITE}/sitemap.xml")
        jobs = {}
        for sitemap_url in SITEMAP_RX.findall(index):
            try:
                xml = self.http.get_text(sitemap_url)
            except HttpError as e:
                log.error("forasna: sitemap %s failed: %s", sitemap_url, e)
                continue
            for url in URL_RX.findall(xml):
                url = re.split(r"[?#]", url)[0]      # never request a query url (robots.txt disallows them)
                job_id = posting_id(url)
                if job_id and job_id not in jobs:
                    jobs[job_id] = url
        return list(jobs.items())

    # ── detail ──
    @staticmethod
    def parse_page(raw):
        """Cleaned description for a stored row (used by reparse, no network)."""
        return parse_description(raw)

    def _cache_file(self, job_id):
        return self.cache_dir / f"{job_id}.json"

    def fetch_posting(self, job_id, url):
        """The posting's JSON-LD as a compact JSON string, or None when the page is gone or has no posting.

        Raises HttpError if the fetch itself fails.
        """
        cached = self._cache_file(job_id)
        if cached.exists():
            return cached.read_text(encoding="utf-8")
        resp = self.http.request("GET", url)
        # The site redirects (301) to the canonical slug but keeps the id; a different id means some other job.
        if posting_id(resp.url) != job_id:
            log.info("forasna: %s redirected to %s", job_id, resp.url)
            return None
        posting = find_job_posting(resp.text)
        if posting is None:          # an expired posting is still served, but without the JobPosting block
            return None
        posting[CATEGORY_KEY] = find_category(resp.text)
        posting[FIELDS_KEY] = find_fields(resp.text)
        raw = json.dumps(posting, ensure_ascii=False)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        cached.write_text(raw, encoding="utf-8")
        return raw

    def build_job(self, job_id, url, raw, fetched=True):
        """One posting + its stored JSON-LD (None if gone) -> RawJob. Never raises.

        fetched=False means the request itself failed.
        """
        posting = {}
        description = None
        if raw:
            try:
                loaded = json.loads(raw)
                posting = loaded if isinstance(loaded, dict) else {}
                description = parse_description(raw)
            except Exception as e:                     # a weird page must not stop the whole run
                log.error("could not parse %s: %s: %s", job_id, type(e).__name__, e)
        if not fetched:
            status = FAILED
        elif description is None:
            status = PARTIAL
        else:
            status = COMPLETE
        org = posting.get("hiringOrganization") or {}
        return RawJob(
            source=self.source, external_id=job_id, title=(posting.get("title") or "").strip() or None,
            company=(org.get("name") or "").strip() or None, location=parse_location(posting), url=url,
            description_raw=raw, description=description, parse_status=status,
            date_posted=(posting.get("datePosted") or "")[:10] or None,    # 'YYYY-MM-DD'
            category=posting.get(CATEGORY_KEY) or None,
            source_fields=posting.get(FIELDS_KEY) if any((posting.get(FIELDS_KEY) or {}).values()) else None,
        )

    def collect(self, limit: Optional[int] = None) -> Iterator[RawJob]:
        listing = self.list_jobs()
        if limit:
            listing = listing[:limit]
        log.info("%s: %d postings listed", self.source, len(listing))
        for job_id, url in listing:
            try:
                raw, fetched = self.fetch_posting(job_id, url), True
            except HttpError as e:
                log.error("%s: could not fetch %s: %s", self.source, job_id, e)
                raw, fetched = None, False
            yield self.build_job(job_id, url, raw, fetched)
