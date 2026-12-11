-- Idempotent schema: safe to run any number of times (python -m database.migrate).
-- Everything stays in the public schema, next to the existing raw_jobs table.

-- ── raw layer ──────────────────────────────────────────────────────────────
-- Collectors write here. After insert, only parse_status / last_seen_at /
-- content_hash / category / is_target change; the scraped text itself is never cleaned in place.
CREATE TABLE IF NOT EXISTS raw_jobs (
  id              SERIAL PRIMARY KEY,
  source          TEXT NOT NULL,
  external_id     TEXT NOT NULL,
  title           TEXT,
  company         TEXT,
  location        TEXT,
  description_raw TEXT,
  description     TEXT,
  url             TEXT,
  parse_status    TEXT,
  extract_status  TEXT,
  date_posted     DATE,
  collected_at    TIMESTAMP DEFAULT now(),
  UNIQUE (source, external_id)
);

ALTER TABLE raw_jobs
  ADD COLUMN IF NOT EXISTS content_hash TEXT,           -- sha256 of the normalized posting text
  ADD COLUMN IF NOT EXISTS last_seen_at TIMESTAMPTZ DEFAULT now(),
  ADD COLUMN IF NOT EXISTS claimed_at   TIMESTAMPTZ;     -- set while a run is extracting the row (parse_status = 'extracting')

ALTER TABLE raw_jobs
  ADD COLUMN IF NOT EXISTS category  TEXT,              -- the source's own category tag(s), '; '-separated (NULL if it has none)
  ADD COLUMN IF NOT EXISTS is_target BOOLEAN;           -- data/tech role? (data_collectors/target.py); only TRUE rows are extracted

CREATE INDEX IF NOT EXISTS raw_jobs_parse_status_idx ON raw_jobs (parse_status);
CREATE INDEX IF NOT EXISTS raw_jobs_content_hash_idx ON raw_jobs (content_hash);

-- ── extracted layer ────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS jobs (raw_job_id INTEGER PRIMARY KEY);   -- same type as raw_jobs.id

ALTER TABLE jobs
  ADD COLUMN IF NOT EXISTS source           TEXT,
  ADD COLUMN IF NOT EXISTS title            TEXT,
  ADD COLUMN IF NOT EXISTS company          TEXT,
  ADD COLUMN IF NOT EXISTS location         TEXT,
  ADD COLUMN IF NOT EXISTS first_seen_at    TIMESTAMPTZ,
  ADD COLUMN IF NOT EXISTS purpose          TEXT,
  ADD COLUMN IF NOT EXISTS responsibilities JSONB,
  ADD COLUMN IF NOT EXISTS qualifications   JSONB,
  ADD COLUMN IF NOT EXISTS skills           JSONB,
  ADD COLUMN IF NOT EXISTS skills_raw       JSONB,   -- skills before post-processing (rows older than 2026-12-11: the list stored then)
  ADD COLUMN IF NOT EXISTS languages        JSONB,   -- spoken languages moved out of skills
  ADD COLUMN IF NOT EXISTS min_yoe          INTEGER,
  ADD COLUMN IF NOT EXISTS max_yoe          INTEGER,
  ADD COLUMN IF NOT EXISTS education_level  TEXT,
  ADD COLUMN IF NOT EXISTS certifications   JSONB,
  ADD COLUMN IF NOT EXISTS qual_flags       JSONB,
  ADD COLUMN IF NOT EXISTS derived_version  TEXT,
  ADD COLUMN IF NOT EXISTS prompt_version   TEXT,
  ADD COLUMN IF NOT EXISTS model            TEXT,
  ADD COLUMN IF NOT EXISTS extracted_at     TIMESTAMPTZ DEFAULT now(),
  ADD COLUMN IF NOT EXISTS content_hash     TEXT,       -- hash of the raw text this row was extracted from
  ADD COLUMN IF NOT EXISTS duplicate_of     INTEGER;    -- raw_job_id whose extraction was reused (no LLM call)

CREATE INDEX IF NOT EXISTS jobs_content_hash_idx ON jobs (content_hash);

-- why a posting ended up as needs_review
CREATE TABLE IF NOT EXISTS extraction_failures (
  raw_job_id INTEGER PRIMARY KEY,
  problems   JSONB,
  created_at TIMESTAMPTZ DEFAULT now()
);

ALTER TABLE extraction_failures
  ADD COLUMN IF NOT EXISTS prompt_version TEXT;         -- lets --retry-review skip rows the current prompt already failed

ALTER TABLE extraction_failures
  ADD COLUMN IF NOT EXISTS failures INTEGER DEFAULT 1;  -- times this row failed; --retry-review stops at 3 (NULL = 1)

-- one row per LLM API call (retries are separate calls), for the DeepSeek budget
CREATE TABLE IF NOT EXISTS llm_usage (
  id                 SERIAL PRIMARY KEY,
  created_at         TIMESTAMPTZ DEFAULT now(),
  source             TEXT,
  raw_job_id         INTEGER,
  model              TEXT,
  prompt_tokens      INTEGER,
  cache_hit_tokens   INTEGER,
  cache_miss_tokens  INTEGER,
  completion_tokens  INTEGER,
  cost_usd           NUMERIC
);

-- ── cross-source duplicates (database/dedup.py) ────────────────────────────
-- The same job posted on more than one board. Rows are marked, never deleted.
ALTER TABLE raw_jobs
  ADD COLUMN IF NOT EXISTS dedup_key           TEXT,     -- normalised title|company|governorate (NULL if title or company is empty)
  ADD COLUMN IF NOT EXISTS cross_source_dup_of INTEGER;  -- id of the earliest-seen matching row from ANOTHER source; NULL = original

CREATE INDEX IF NOT EXISTS raw_jobs_dedup_key_idx ON raw_jobs (dedup_key);

-- the site's job-details box (years of experience, education, ...) as scraped; keys differ per source, NULL = not collected
ALTER TABLE raw_jobs ADD COLUMN IF NOT EXISTS source_fields JSONB;
