# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project

Collects job postings from the Egyptian job market, stores them in PostgreSQL, and turns the free-text descriptions into structured fields for analytics. Sources are listed in `docs/sources.md` (CIB via Taleo, Wuzzuf via sitemap + JSON-LD); only CIB has an extraction prompt so far. `analytics/` is an empty placeholder.

## Running

Use the project venv (`.venv`, see `requirements.txt`). Run everything from the repo root, as modules, so package imports resolve:

```sh
python -m database.migrate                          # apply database/schema.sql (idempotent, additive)
python -m pipeline all                              # collect every source, then extract
python -m pipeline collect --source cib [--limit N] # scrape into raw_jobs
python -m pipeline extract [--source cib] [--limit N]  # LLM-label queued postings into jobs
python -m data_collectors.reparse [--source cib] [--dry-run]   # re-derive description/hash from stored raw pages
python -m transformers.extractor --retry-review     # re-queue needs_review rows the current prompt hasn't failed on
python -m transformers.extractor --reextract-derived  # recompute years/education/certs after a DERIVED_VERSION bump (no LLM)
python -m evaluation report [--source cib]          # extraction health: success rates, field coverage, failure reasons
python -m evaluation sample --source cib -n 20      # draft postings for the hand-verified gold set (evaluation/gold/)
python -m evaluation score --source cib [--rerun]   # accuracy vs the verified gold postings (--rerun: current prompt, nothing saved)
python -m pytest -q                                 # all tests; one test: pytest tests/test_taleo.py::test_name
```

Postgres runs locally with database `job_market` (credentials in `database/connection.py`). Tests use a separate scratch database `job_market_test` (credentials in `tests/conftest.py`); DB tests skip if it is unreachable. The `committing_db` fixture truncates its tables, so it refuses to run on any other database. Pipeline logs go to the console and `logs/pipeline.log`.

## Architecture

Three stages, coordinated through the `raw_jobs.parse_status` column. Everything lives in the `public` schema.

1. **Collect** (`pipeline.py` -> `data_collectors/`): `registry.py` maps a source name to a collector (`Collector` protocol in `base.py`, yielding `RawJob`s). `taleo.py` is a generic Oracle Taleo collector (CIB is one config entry): it pages the `searchjobs` endpoint, GETs each `jobdetail.ftl`, and cuts the description out of the page-state input `initialHistory` (the `!*!`-prefixed tokens, each present twice; Taleo escapes and a cut-off trailing tag are cleaned). `http.py` gives every request a timeout, retry with backoff and a delay. A failed fetch is `failed`, a page with no description is `partial`, otherwise `complete`; one bad job never stops the run.
2. **Raw upsert** (`database/db.py`, `database/hashing.py`): `upsert_raw_jobs` is idempotent. `content_hash` is sha256 of the normalized *description only*. `decide()` holds the rules: unknown posting is inserted; same text only bumps `last_seen_at`; edited text is re-queued (`complete`) once; a failed/partial fetch never overwrites good data; a partial row is recovered when a description appears. It does not commit; the caller does.
3. **Extract** (`transformers/extractor.py`): `run()` claims one `complete` row at a time (`FOR UPDATE SKIP LOCKED`, status `extracting`; claims older than 30 min are released as crashed runs), then either reuses the labels of an already-extracted posting with the same `content_hash` (same source, same prompt version and `DERIVED_VERSION`; sets `jobs.duplicate_of`, no LLM call) or calls the model.
   - `prepare_lines` numbers the posting's lines; the LLM returns **line numbers only** per category (purpose / responsibilities with subsections / qualifications / skills / headings / ignore / wrapped), never posting text.
   - `assign`/`convert` check every line is assigned exactly once, re-file heading-like lines with `HEADING_RX`, join wrapped lines and flag too much ignored text. Problems go back to the model on retry (`ATTEMPTS`). An API error (anything raised by the call except `ValueError`) releases the claim so the next run retries; five in a row stop the run.
   - `qualifications.py` derives `min_yoe`, `max_yoe`, `education_level`, `certifications` from the qualification lines with regex only (English + Arabic).
   - Success: upsert into `jobs` (keyed by `raw_job_id`, with `content_hash`) and set raw status `extracted`. Failed checks: `extraction_failures` (with `prompt_version`) and `needs_review`. One commit per posting.
   - `transformers/cleaning.py` cleans title/location per source when saving into `jobs`; `raw_jobs` keeps the text as scraped.

**One prompt per source.** `transformers/prompts.py` registers a `SourcePrompt` (template, version, omit list) for each source; the extractor never touches rows of a source with no prompt (they are logged as skipped, and naming such a source raises `NoPromptError`). To add a source: write its template (it must still ask for the JSON shape `assign`/`convert` read; `tests/test_prompts.py` checks this), register it, and add its title/location cleaners to `cleaning.CLEANERS`. Bump a prompt's `version` whenever its text or omit list changes (a test pins CIB `v1`'s hash); `DERIVED_VERSION` (qualifications.py) is the same idea for the regex parser. Each `jobs` row stores both, a version bump stops reuse of old extractions, `--retry-review` re-queues earlier failures per source, and `--reextract-derived` redoes only the regex fields.

**Measuring extraction** (`evaluation/`): `report` reads health from the database (it cannot tell whether a "successful" extraction is correct); `score` measures accuracy against postings a human verified in `evaluation/gold/<source>.json` (see its README). `sample` writes unverified drafts pre-filled from the model's own output, and only `"verified": true` records are scored. Use `score --rerun` to test a new prompt on the gold postings before replacing stored data.

`raw_jobs.description` is derived from `description_raw`; after a parser change run `data_collectors.reparse`. It re-queues only `partial` rows and `needs_review` rows whose text changed, never `extracted` ones.

## Gotchas

- The local package `transformers/` shadows the HuggingFace `transformers` library if it's installed.
- `get_connection()` returns one cached connection (reconnecting if it was closed); callers must not assume they own it. `run()` and `upsert_raw_jobs()` take a `conn` argument for tests.
- Taleo's listing `totalCount` can be one more than the postings it actually returns; paging follows the responses, not the count.
- Neither the listing nor the detail page has a posting date, so `date_posted` is always NULL.
- Credentials (Postgres password, DeepSeek key in `make_llm()`) are hard-coded on purpose while the repo is private; remove them before it goes public.
- Compiled `__pycache__/*.pyc` files are still tracked in git; `.gitignore` only covers new ones.
- `main.py` is a gitignored scratch file. Tables `*_backup_20261205` are a pre-reparse copy of `raw_jobs`, `jobs` and `extraction_failures`; drop them once reviewed.

# Egypt Job Market Pipeline
Goal: collect Egyptian job postings from many sources, extract structured
fields with an LLM, and analyze demand (top roles, skills, entry-level
by field, month-over-month).
Flow: collectors -> raw_jobs (raw layer; only update parse_status)
-> LLM extraction (DeepSeek) -> separate jobs DB (self-contained: title,
company, location, source, min/max years, education, skills).
Rules:
- Never re-send already-extracted rows to the LLM (idempotent).
- Add pytest tests for new logic. Small commits, one task at a time.
- I'm a student learning: explain each change briefly.
