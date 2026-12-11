# Sources

One entry per source: where it comes from, how it is collected, and what it cannot give us.

## Which postings are extracted
Every posting is collected into `raw_jobs`. Only data/tech roles go to the LLM: `data_collectors/target.py`
sets `raw_jobs.is_target` from the source's category tag (when it has one) or title keywords, and the
extractor re-applies it at the start of every run. Non-target rows stay `complete` (queued); widen the
rules in `target.py` and the next `extract` picks them up. "Data Entry Clerk", "Software Sales" and similar
are never target.

## CIB (`cib`)
- URL: https://cibeg.taleo.net (Oracle Taleo careers site, bank postings only)
- Collected by: `data_collectors/taleo.py`. Pages the `searchjobs` JSON endpoint, then GETs each `jobdetail.ftl`.
- Target filter: title keywords only (the Taleo listing has no job-field column).
- Known limits: no posting date (`date_posted` is always NULL); one employer only.
- robots/terms (checked by hand 2026-12-11): https://cibeg.taleo.net/robots.txt returns HTTP 404 (no robots.txt, so nothing is disallowed). The career section page (`/careersection/cib_ex/jobsearch.ftl`) loads and shows no terms-of-use link. CIB's main site www.cibeg.com (never collected from) answers non-browser clients with an Incapsula bot-check page, so its terms could not be read. No rule found forbids automated access.
- Politeness: one request at a time, 1.5 s between requests, honest descriptive User-Agent (same as Forasna), retry with backoff (`HttpClient`).
- Cache: detail pages (only ones with a description) are saved to `cache/cib/<id>.html` and never fetched again; the listing is never cached. So an edited CIB posting is no longer detected through `content_hash` unless its cache file is deleted (delete a file to refetch).

## Wuzzuf (`wuzzuf`)
- URL: https://wuzzuf.net (robots.txt allows generic bots on `/jobs/p/` pages; search and `?filters`/`?q=` URLs are disallowed, so we never use them)
- Collected by: `data_collectors/wuzzuf.py`.
  1. `sitemap.xml` -> every `sitemap-job-N.xml` -> posting URLs (~4,900 open postings on 2026-12-06).
  2. One GET per posting. The page's schema.org `JobPosting` JSON-LD block gives title, company, location, posting date and the description (HTML, converted to text lines).
- `external_id` is the 12-character code in the URL (`/jobs/p/<id>-slug`), so re-runs update instead of duplicating.
- `description_raw` holds that JSON-LD block, not the whole ~600 KB page.
- Category: the posting's Wuzzuf "work roles" (e.g. `IT/Software Development; Quality`) are read from the page's embedded store and stored in `raw_jobs.category`. The target filter counts the first one listed as the main category.
- Polite: 1 s between requests, one at a time, descriptive User-Agent, retry with backoff.
- Incremental: the sitemap's `<lastmod>` is the same for every URL (the time the sitemap was built), so it cannot tell which postings changed. Every fetched posting is cached in `cache/wuzzuf/<id>.json` (gitignored) and never fetched again; delete a file to refetch it. A run only fetches postings that are new to the sitemap.
- Speed: ~3.5 s per new posting (1 s delay + ~2.5 s for the ~600 KB page). First full backfill: ~4,800 postings, about 4.5-5 hours: `python -m pipeline collect --source wuzzuf`. Later daily runs only fetch that day's new postings (a few minutes).
- Known limits:
  - Only postings in the sitemap (open ones). A posting that closes later stays in `raw_jobs` as it was; it is not marked closed.
  - A closed posting's URL redirects to a different job. The collector detects that (the id in the final URL differs) and stores it as `partial`.
  - Some postings are `Confidential` as the company; salary is in the JSON-LD but not stored (no column).
- Extraction: own prompt `wuzzuf` v2 in `transformers/prompts.py` (knows the site's "Job Description" / "Job Requirements" titles, "Label: sentence" duty lines and hiring-ad noise). In `jobs` the location is cut to the governorate ("Mohandessin, Giza" -> "Giza"), like CIB. First run: 39 of 40 extracted; the one failure had its duties only inside a paragraph. v2 (was v1) adds a rule: a line describing what the person will do is responsibilities even when it is a paragraph rather than a bullet. Not yet measured on real data. Note: raw_jobs id 522 has no duties text at all (only "What We Offer" and "Job Requirements"), so it should still fail.
- A collect saves every 25 postings and logs progress, so it can be stopped and resumed (fetched postings come from the cache).
- Postings edited after we cached them keep the cached version (no change signal from the site).

## Forasna (`forasna`)
- URL: https://forasna.com (Arabic job site, same company as Wuzzuf, so the pages look alike). Postings are mostly Arabic.
- robots.txt: `User-agent: *` is `Allow: /`; it disallows search/filter URLs (`/*?query=`, `/*?filters`), tracking params, `/login?`, `/iframe/`, `/cgi-bin/`. `/job/p/` pages are allowed, so we only use sitemap and posting URLs. It also carries `Content-Signal: search=yes,ai-train=no,use=reference`: we do not train models on it; the data is used for our own analytics only. Named bots (Scrapy, Wget, GPTBot, ClaudeBot, ...) are disallowed, so we use our own descriptive User-Agent and never imitate a browser or another bot. No Crawl-delay. The privacy policy / usage agreement has no clause about automated access (checked 2026-12-07). No login, CAPTCHA or challenge on the homepage, sitemaps or posting pages.
- Collected by: `data_collectors/forasna.py`.
  1. `sitemap.xml` -> `sitemapN.xml`, keeping only `/job/p/` URLs (~2,750 open postings on 2026-12-07, all in one sitemap today). The other sitemaps are company/category pages (two are ~10 MB each); they are downloaded on every run just to find the job one (about 25 MB, ~1 minute).
  2. One GET per posting (`/job/p/<slug>-<id>`, ~150 KB). The schema.org `JobPosting` JSON-LD block gives title, company, location (area + governorate, Arabic), posting date and the description (plain text).
- `external_id` is the number at the end of the URL.
- `description_raw` holds that JSON-LD block plus our key `forasnaCategory`.
- Category: the page's breadcrumb (Home > category > title), e.g. `تكنولوجيا معلومات واتصالات` (IT and telecom). It is stored in `raw_jobs.category`; that name is in `TECH_CATEGORIES` in `target.py`, so the target filter treats it like Wuzzuf's "IT/Software Development".
- Polite: 1.5 s between requests, one at a time, descriptive User-Agent, retry with backoff.
- Incremental: sitemap `<lastmod>` is not a change signal, so every fetched posting is cached in `cache/forasna/<id>.json` (gitignored) and never fetched again; delete a file to refetch. A run only fetches postings new to the sitemap. About 4 s per new posting, so a first full backfill is ~3 hours: `python -m pipeline collect --source forasna`.
- Known limits:
  - Only open postings (those in the sitemap). A posting that closes later stays in `raw_jobs` as it was.
  - An expired posting's URL still returns a page (after a 301 to its canonical slug, same id) but without a `JobPosting` block; it is stored as `partial`.
  - Some live postings have no description in the JSON-LD (about 1 in 5 in the first sample): `partial`, they keep title/company/location/date. The description is not in the visible page's structured data, so we do not recover it.
  - Salary and experience are in the JSON-LD / page but have no column; not stored.
  - Extraction: prompt `forasna` v1 (Arabic/English section titles, benefit and salary lines ignored) and cleaners (clean_title; location -> English governorate, e.g. `المهندسين, الجيزة` -> `Giza`, unknown kept as scraped). Not yet run on real data.

## Checked and not built (2026-12-07)
- Wzayef (wzayef.com): unreachable (connection refused / timed out from two networks), so robots.txt and terms could not be read. Retry later.
- Akhtaboot (akhtaboot.com): every page, including robots.txt, shows "Scheduled Maintenance". Retry later (mostly Jordan postings anyway).
- Jobzella (jobzella.com): robots.txt has `User-agent: *` / `Disallow: /` (only Googlebot allowed). Not built.
- Bayt (bayt.com): the terms page returns 403 to automated clients, so its terms could not be confirmed to allow automated access. Not built.

## Cross-source duplicates
- `database/dedup.py` (`python -m database.dedup`, also run at the end of `pipeline collect/all`) fills two `raw_jobs` columns; nothing is deleted: `dedup_key` = normalised `title|company|governorate`, and `cross_source_dup_of` = id of the earliest-seen (`collected_at`, then id) row with the same key on a DIFFERENT source (NULL = original). Analytics count each job once with `WHERE cross_source_dup_of IS NULL`.
- Normalising: lowercase, punctuation removed, title cut at " - ..." / trailing "(...)" (same as `clean_title`), company via a small alias dict (CIB names), location cut to the governorate with Arabic governorate names mapped to English. Rows with no title/company or company "Confidential" get no key.
- Rows more than 60 days apart (when both have `date_posted`) are treated as re-posts, not duplicates. CIB has no date, so it always matches within the window.
- Limits: Forasna company/title are Arabic and Wuzzuf's are English, so Wuzzuf vs Forasna only matches when both are written the same way (rare, e.g. English brand names). Only exact normalised matches; no fuzzy matching, no description comparison. Re-posts on the same board are not touched. First run on the dev DB (2026-12-07, 710 Wuzzuf / 182 CIB / 30 Forasna) found 0 cross-source duplicates.
