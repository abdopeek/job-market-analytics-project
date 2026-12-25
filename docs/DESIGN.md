# Design notes

The main engineering choices, why they were made, and what they cost.

## Collection

- **Raw text is kept as scraped.** `raw_jobs` holds the original page and `jobs` holds the extracted fields, so a
  parser fix can be re-applied to stored pages (`python -m data_collectors.reparse`) without scraping again.
- **Upserts are driven by a content hash.** The hash covers the normalised description only. Same text just updates
  `last_seen_at`; edited text is queued for extraction once; a failed fetch never replaces good data.
- **Cached pages are not fetched again.** This is polite and fast, but an edit to a cached posting is missed until its
  cache file is deleted.
- **The same job on two boards counts once.** Postings match on normalised title, company and governorate, and more than
  60 days apart is treated as a re-post. Arabic and English versions of a job rarely match, so some may be missed.

## Extraction

- **Only tech and data roles reach the LLM.** A rule-based filter uses the site's category and title phrases. It is
  cheap and easy to test, but some non-tech jobs get through.
- **The model returns the fields directly.** The first version returned line numbers that regular expressions then
  parsed. It scored 30% on whole postings in the first accuracy sample, so it was replaced: the model now reads the full
  posting plus the site's own job-details box.
- **Output is validated in code.** Skills and certifications must appear in the posting, years must be 0-40 with
  min <= max. Errors are sent back on retry; what still fails is marked `needs_review`.
- **Predictable noise is removed in code, not by more prompting.** Generic words, degree fields and sentence fragments
  are dropped after validation. This is free and repeatable, and `jobs.skills_raw` keeps the original list.
- **Spend is limited.** Each call's tokens are stored in `llm_usage`, priced at the peak rate so the total is an upper
  bound. Identical postings reuse an earlier result. See [COST.md](COST.md).

## Accuracy

Three random samples were scored, and the output was improved after each of the first two. Sample 3 shares 13 of its 50
postings with the earlier ones; the 37 new postings alone scored 51% (19/37).

| Sample | Whole posting correct |
|---|---|
| 1 | 30% (15/50) |
| 2 | 49% (24/49) |
| 3 | 56% (28/50) |

The target was 90%. After sample 3 the measure was changed to accuracy per field, because the remaining errors were
almost all in skills: years, education and certifications were 100%, and skills precision was 91.1% after clean-up
(89.7% before). Both views are reported because the per-field one looks much better. Recall is provisional: it only
checks Wuzzuf's keyword tags that appear in the posting (132 of 144 found). The samples are in `docs/spot_check*.csv`.

## Analytics

- **Role families come from ordered title rules** in `analytics/views.sql`; the first match wins.
- **Entry level means a minimum of 0-1 years.** Postings that state no years stay in the denominator.
- **Skills must appear in at least 3 postings** to be listed per role family.
- **Certifications are ranked by employers, not postings**, because one employer can repeat the same list in many ads.
- **There is no posting-date trend.** Closed jobs are never seen, so older weeks would be undercounted.
- **Reports read CSV snapshots, never the database**, so a published month does not change later.
