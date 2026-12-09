"""Collector for Wuzzuf (wuzzuf.net).

How it works (no search or filter URLs, which robots.txt disallows):
  1. sitemap.xml lists the job sitemaps (sitemap-job-1.xml, ...); each lists every open posting URL.
  2. Each posting page has a schema.org "JobPosting" block (JSON-LD) with title, company, location,
     posting date and the description as HTML. We read that block, not the visible page.

A posting's stable id is the 12-character code in its URL: /jobs/p/<id>-<slug>.

The posting's categories ("IT/Software Development", ...) are not in the JSON-LD; they come from the page's
embedded store (window.Wuzzuf.initialStoreState) and are saved next to it under the key "wuzzufWorkRoles".

Incremental runs: the sitemap's <lastmod> is the same for every URL (it is when the sitemap was built), so it
cannot tell us which postings changed. Instead every fetched posting is cached on disk and never fetched again.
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

SITE = "https://wuzzuf.net"
# Says who we are and why; the delay below keeps us to one slow request at a time.
USER_AGENT = "job-market-student-project/0.1 (educational research; polite crawler, 1s delay)"
DELAY = 1.0          # seconds between requests (one at a time); the brief allows 1-3 s
ROLES_KEY = "wuzzufWorkRoles"   # our own key, added to the stored JSON-LD
FIELDS_KEY = "wuzzufFields"     # same idea: the job-details box (experience, education, keywords)
STATE_RX = re.compile(r"Wuzzuf\.initialStoreState\s*=\s*")
ID_RX = re.compile(r"/jobs/p/([a-z0-9]+)(?:-|$)")
SITEMAP_RX = re.compile(r"<loc>\s*([^<\s]*/sitemap-job-\d+\.xml)\s*</loc>")
URL_RX = re.compile(r"<loc>\s*([^<\s]*/jobs/p/[^<\s]+)\s*</loc>")


def posting_id(url):
    """'https://wuzzuf.net/jobs/p/mjbvfa4n12yw-some-title' -> 'mjbvfa4n12yw' (None if not a posting url)."""
    m = ID_RX.search(url or "")
    return m.group(1) if m else None


def find_job_posting(html):
    """The JobPosting JSON-LD block of a page as a dict, or None. A page also has other blocks (breadcrumbs)."""
    if not html:
        return None
    for tag in BeautifulSoup(html, "html.parser").find_all("script", type="application/ld+json"):
        try:
            data = json.loads(tag.string or "")
        except ValueError:
            continue
        if isinstance(data, dict) and data.get("@type") == "JobPosting":
            return data
    return None


def find_attributes(html, job_id):
    """The page store's entry (its "attributes" dict) for this posting, or None.

    The store also holds ~20 "similar jobs", so we pick the entry whose uri carries this posting's id.
    """
    m = STATE_RX.search(html or "")
    if not m:
        return None
    try:
        state, _ = json.JSONDecoder().raw_decode(html, m.end())
        jobs = state["entities"]["job"]["collection"].values()
    except (ValueError, KeyError, TypeError, AttributeError):
        return None
    for job in jobs:
        attributes = (job or {}).get("attributes") or {}
        if posting_id("/" + (attributes.get("uri") or "")) == job_id:
            return attributes
    return None


def find_work_roles(html, job_id):
    """The posting's Wuzzuf categories, e.g. ['IT/Software Development']; [] if the page has none."""
    attributes = find_attributes(html, job_id) or {}
    return [r["name"] for r in attributes.get("workRoles") or [] if r.get("name")]


def find_fields(html, job_id):
    """The job-details box: {"experience_min", "experience_max", "education", "keywords"}; None if the page has no store entry."""
    attributes = find_attributes(html, job_id)
    if attributes is None:
        return None
    years = attributes.get("workExperienceYears") or {}
    return {
        "experience_min": years.get("min"),
        "experience_max": years.get("max"),
        "education": ((attributes.get("candidatePreferences") or {}).get("educationLevel") or {}).get("name"),
        "keywords": [k["name"] for k in attributes.get("keywords") or [] if k.get("name")],
    }


def html_to_text(html):
    """Posting description HTML -> one text line per heading / paragraph / bullet."""
    soup = BeautifulSoup(html, "html.parser")
    lines = []
    for el in soup.find_all(["h1", "h2", "p", "li"]):
        # a bullet that wraps a <p> (or a nested bullet) would be read twice, so skip the wrapper
        if el.name == "li" and el.find(["p", "li"]):
            continue
        text = re.sub(r"\s+", " ", el.get_text()).strip().replace("\xa0", " ")
        if text:
            lines.append(text)
    return "\n".join(lines)


def parse_description(raw):
    """Cleaned description from the stored JSON-LD text (what we keep in description_raw). None if empty."""
    try:
        data = json.loads(raw) if raw else None
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    text = html_to_text(data.get("description") or "")
    return text or None


def parse_location(posting):
    """'Mohandessin, Giza' from the address block; None if the posting has none."""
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


class WuzzufCollector:
    source = "wuzzuf"

    def __init__(self, http=None, cache_dir=None):
        self.http = http or HttpClient(headers={"User-Agent": USER_AGENT}, delay=DELAY)
        # One small file per posting id, so a posting is never fetched twice. Delete a file to refetch it.
        self.cache_dir = Path(cache_dir) if cache_dir else Path(__file__).resolve().parent.parent / "cache" / "wuzzuf"

    # ── listing: sitemap ──
    def list_jobs(self):
        """[(posting_id, url)] for every posting in the job sitemaps (each id once)."""
        index = self.http.get_text(f"{SITE}/sitemap.xml")
        jobs = {}
        for sitemap_url in SITEMAP_RX.findall(index):
            try:
                xml = self.http.get_text(sitemap_url)
            except HttpError as e:
                log.error("wuzzuf: sitemap %s failed: %s", sitemap_url, e)
                continue
            for url in URL_RX.findall(xml):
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
            raw = cached.read_text(encoding="utf-8")
            if ROLES_KEY in json.loads(raw):      # files saved before categories were collected are fetched once more
                return raw      # (files without FIELDS_KEY are used as they are; data_collectors.backfill_fields fills those)
        resp = self.http.request("GET", url)
        # A closed posting redirects to some other job; never save that under this id.
        if posting_id(resp.url) != job_id:
            log.info("wuzzuf: %s redirected to %s (closed?)", job_id, resp.url)
            return None
        posting = find_job_posting(resp.text)
        if posting is None:
            return None
        posting[ROLES_KEY] = find_work_roles(resp.text, job_id)
        posting[FIELDS_KEY] = find_fields(resp.text, job_id)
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
            category="; ".join(posting.get(ROLES_KEY) or []) or None,
            # an all-empty box is None, so COALESCE in db.py keeps a good stored box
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
