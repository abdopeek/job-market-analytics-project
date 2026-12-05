# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project

Collects job postings from the Egyptian job market, stores them in PostgreSQL, and turns the free-text descriptions into structured fields for analytics. CIB (Commercial International Bank, via its Taleo careers site) is currently the only source. `analytics/` and `logs/` are empty placeholders.

## Running

There is no requirements file, test suite, or linter config. Dependencies in use: `requests`, `beautifulsoup4`, `psycopg2`, `openai` (used as a client for DeepSeek's OpenAI-compatible API).

Run everything from the repo root, as modules, so package imports (`database.*`, `transformers.*`) resolve:

```sh
python pipeline.py                                  # scrape CIB -> insert into raw_jobs
python -m transformers.extractor --print-migration  # print DDL for jobs / extraction_failures tables
python -m transformers.extractor --limit 5 --source cib   # LLM extraction on a few rows
```

`.vscode/launch.json` has a "Debug Extractor" config that runs `transformers.extractor` as a module.

Postgres must be running locally with a database `job_market` (connection settings are in `database/connection.py`). The `raw_jobs` table is not created by code; it needs a unique constraint on `(source, external_id)` for the `ON CONFLICT` insert in `database/db.py`.

## Architecture

The pipeline is three stages, coordinated through the `raw_jobs.parse_status` column rather than by passing data in memory:

1. **Collect** (`data_collectors/cib_collector.py`, driven by `pipeline.py`): POSTs to the Taleo `searchjobs` REST endpoint to page through listings (id, title, location), then GETs each `jobdetail.ftl` page. The description lives URL-encoded in the `initialHistory` hidden input; `clean_description` decodes it, slices out the section starting at "Job Purpose"/"Key Accountabilities" (using the *second* regex match), and converts Taleo's `!|!` separators to newlines. Rows are inserted with `parse_status` = `complete` / `partial` / `failed`.
2. **Transform** (`transformers/cib.py`): source-specific cleanup of title and location on `complete` rows, intended to set `parse_status = 'cleaned'`. This file is unfinished (the DB update is commented out, `extract()` has no body, and it imports a nonexistent `extractor.call`), so it does not currently run.
3. **Extract** (`transformers/extractor.py`): reads rows where `parse_status == READY_STATUS` (currently `"complete"`, so it runs directly after collection, skipping stage 2). For each posting:
   - `prepare_lines` normalizes text into numbered lines; the LLM returns **line numbers only** per category (purpose / responsibilities with subsections / qualifications / skills / headings / ignore / wrapped). It never rewrites posting text.
   - `assign`/`convert` check that every line is assigned exactly once, re-file heading-like lines with `HEADING_RX`, join wrapped lines, and flag too much ignored text. If a check fails, the problems go back to the model on retry (`ATTEMPTS`).
   - `transformers/qualifications.py` (`parse_qualifications`) derives `min_yoe`, `max_yoe`, `education_level`, and `certifications` from the qualification lines with regex only (English + Arabic, Arabic-Indic digits).
   - Success: upsert into `jobs` (keyed by `raw_job_id`), set raw status `extracted`. Failed checks: write `extraction_failures`, set `needs_review`. API errors leave the row untouched for the next run; it stops after `MAX_CONSECUTIVE_ERRORS`. Commits after every posting.

Per-source behaviour in the extractor goes in `SOURCE_OMIT` (sections the prompt should ignore). `PROMPT_VERSION` and `DERIVED_VERSION` are stored on each `jobs` row, so bump them when changing the prompt or the qualification parser.

## Gotchas

- The local package `transformers/` shadows the HuggingFace `transformers` library if it's installed.
- `database/connection.get_connection()` caches one global connection but only returns it on the first call (later calls return `None`), and `extractor.run()` closes it at the end.
- `cib_collector.get_job_id_title_location` changes the module-level `param["pageNo"]`, so calling it twice in one process starts from the wrong page.
- `RAW_COPY` in the extractor maps `raw_jobs.collected_at` -> `jobs.first_seen_at`; that column has to exist in `raw_jobs`.
- `main.py` is a gitignored scratch file for testing the description parser.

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