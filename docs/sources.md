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
- Extraction: own prompt `wuzzuf` v1 in `transformers/prompts.py` (knows the site's "Job Description" / "Job Requirements" titles, "Label: sentence" duty lines and hiring-ad noise). In `jobs` the location is cut to the governorate ("Mohandessin, Giza" -> "Giza"), like CIB. First run: 39 of 40 extracted; the one failure had its duties only inside a paragraph.
- A collect saves every 25 postings and logs progress, so it can be stopped and resumed (fetched postings come from the cache).
- Postings edited after we cached them keep the cached version (no change signal from the site).
