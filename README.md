# Egypt Tech Job Market Pipeline

**What do tech employers in Egypt actually ask for?** This pipeline collects job postings from three Egyptian
sources, uses an LLM to turn the free text (English and Arabic) into structured data, and answers with SQL
and an interactive report.

![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-4169E1?logo=postgresql&logoColor=white)
![Streamlit](https://img.shields.io/badge/Streamlit-FF4B4B?logo=streamlit&logoColor=white)
[![MIT license](https://img.shields.io/badge/license-MIT-green)](LICENSE)

### [Open the interactive report](https://abdopeek.github.io/job-market-analytics-project/)

[![The report: one square per job posting, grouped by role family, entry-level jobs in orange](docs/dashboard.png)](https://abdopeek.github.io/job-market-analytics-project/)

## What it found

From 7,739 collected postings, 305 distinct tech and data jobs (snapshot of December 2026):

- **About 1 in 6 is entry level.** 48 of 305 ask for 0-1 years of experience, and 23 of those 48 are in IT support.
- **SQL and Python lead**, named in 58 and 56 postings, followed by Git, CI/CD and REST APIs.
- **For data roles, SQL comes first too:** 8 of 12 Data & Analytics postings and 8 of 14 Data Engineering postings.
  Power BI (7 of 12) and Excel (6 of 12) follow for analytics.
- **Three years is the typical minimum** (median), and 83% ask for a bachelor's degree.
- **IT support (67) and software development (66)** are the biggest fields, then ERP (36) and cybersecurity (28).

![Most requested skills across all roles](docs/skills.png)

The report also shows which companies are hiring, experience by field, how entry-level jobs differ from the rest,
which skills are asked for together, certifications and locations.

**Sources:** [Wuzzuf](https://wuzzuf.net) (260 postings), CIB careers on Oracle Taleo (27) and
[Forasna](https://forasna.com) (18). Only tech and data roles are analysed (software, data, IT support, security,
ERP, QA, DevOps, networks...). That is two job boards and one bank, not the whole market: see [Limitations](#limitations).

## How it works

```mermaid
flowchart LR
    A[Collectors<br/>CIB Taleo, Wuzzuf, Forasna] --> B[(raw_jobs<br/>text as scraped)]
    B --> C{Target filter<br/>tech/data roles only}
    C --> D[LLM extraction<br/>DeepSeek, one prompt per source]
    D --> E[Validation +<br/>post-processing]
    E --> F[(jobs<br/>years, education,<br/>certifications, skills)]
    F --> G[Analytics views<br/>and SQL queries]
    G --> H[CSV files +<br/>monthly snapshots]
    H --> I[Report page<br/>Streamlit or one HTML file]
```

- **Collect:** each source has a collector; re-runs update postings instead of duplicating them.
- **Extract:** the model reads the posting (plus the site's own "job details" box) and returns
  min/max years, education, certifications and skills. Answers are checked (skills must
  appear in the text, years must make sense); failures are retried, then flagged for review.
  A posting is not sent again unless its text or the prompt changes.
- **Analyse:** views group titles into role families and map skill spellings to one name
  ("PowerBI" = "Power BI"); ten queries produce CSVs, and a snapshot keeps a copy per month.

## Engineering highlights

- **Safe to re-run.** Postings are upserted and hashed by content: unchanged text is not sent to the LLM again,
  and a failed fetch never overwrites good data.
- **LLM output is checked, not trusted.** Every skill and certification must appear in the posting, and years must
  make sense. Problems go back to the model on retry; what still fails is flagged for review.
- **Cost is controlled.** Token use is logged for every call and each run has a spend cap. All extraction runs
  so far cost $0.38 in total.
- **Accuracy is measured**, over three rounds of samples, with the weak spots [written down](#extraction-quality).
- **Tested.** More than 500 pytest tests; the collectors are tested offline on saved pages.

## More results

<details>
<summary>Entry-level share by field, and top companies</summary>

### Entry-level share by field (min experience 0-1 years)

| Field | Postings | Entry-level | Share |
|---|---:|---:|---:|
| IT Support & Help Desk | 67 | 23 | 34.3% |
| Software Development | 66 | 7 | 10.6% |
| ERP & Business Applications | 36 | 1 | 2.8% |
| Cybersecurity | 28 | 1 | 3.6% |
| QA & Testing | 23 | 1 | 4.3% |
| Data Science & AI/ML | 18 | 3 | 16.7% |
| Data Engineering & Databases | 14 | 3 | 21.4% |
| Data & Analytics | 12 | 1 | 8.3% |
| Presales & Solutions | 11 | 1 | 9.1% |
| DevOps & Cloud | 8 | 2 | 25.0% |
| Networks & Infrastructure | 8 | 1 | 12.5% |
| Other tech | 8 | 4 | 50.0% |
| Product, Project & IT Mgmt | 6 | 0 | 0.0% |

Overall 48 of 305 postings (15.7%) are entry-level. Families under about 15 postings are noisy.

### Top companies

| Company | Postings |
|---|---:|
| Commercial International Bank | 27 |
| Vertex Technologies | 21 |
| ITGoals | 7 |
| Etisalat Egypt | 6 |
| SURE International Technology | 5 |

A further 34 postings (11%) hide the employer ("Confidential") and are left out of the ranking.

Numbers come from `analytics/output/2026-12/`.

</details>

## Extraction quality

Checked on a random sample of 50 extracted postings (round 3 of 3):

| Field | Result |
|---|---|
| Min years, max years, education, certifications | 100% (50/50 each) |
| Skills precision (extracted skills that are real skills) | 91.1% (921/1011) |
| Skills recall (skills in the posting that were found) | about 92%, provisional |

Honest context: an earlier, stricter row-level score (a posting counts only if every field is right)
was 56% (28/50), and almost every miss was a skill. The target was then changed by the owner to a
per-field check. The marks were made by an AI assistant on the owner's behalf, then re-checked against
the full posting text, not by an independent human. Details are in `docs/DECISIONS.md`.

## Limitations

- **Only three boards**, so the data reflects these sites and not the whole market (LinkedIn and other big boards are not collected).
- **Source bias:** Wuzzuf is about 85% of postings (260 of 305); CIB is a single employer with 27.
- **Only IT/data roles.** A rule-based filter picks them from titles and categories; it has known false positives.
- **One month of data** (2026-12). No trends yet; the second snapshot arrives next month.
- **Skill names are normalized with heuristics** (a synonym list), which can merge or split wrongly (for example Swift the language vs SWIFT payments).
- **Small families are noisy:** a field with 8 postings can move a lot with 1-2 postings.
- **Posting dates:** stored for Wuzzuf and Forasna, but not available for CIB, and the analysis does not use dates yet (only one snapshot month).
- Postings that closed before collection are not seen.

## How to run

### Local

Needs Python and PostgreSQL. Before running anything, copy `.env.example` to `.env` and fill it in (`PGPASSWORD`, `DEEPSEEK_API_KEY`). The Python code reads `.env` itself (python-dotenv), and so does Docker Compose. There are no built-in passwords or keys; a missing one stops the program with a clear message.

```sh
python -m venv .venv && .venv\Scripts\activate      # Windows; use source .venv/bin/activate elsewhere
pip install -r requirements.txt
python -m database.migrate                           # create tables (safe to repeat)
python -m pipeline collect --source cib              # also: wuzzuf, forasna (free)
python -m pipeline extract --limit 20                # LLM step: costs DeepSeek money, start small
python -m analytics.setup                            # create analytics views
python -m analytics.run                              # print the query results
python -m analytics.export                           # write analytics/output/*.csv
python -m analytics.snapshot                         # save this month's snapshot
streamlit run dashboard/app.py                       # the report on http://localhost:8501
python -m dashboard.report                           # the same report as one HTML file (docs/index.html)
python -m pytest                                     # tests (DB tests skip if the test DB is missing)
```

### Docker

```sh
cp .env.example .env        # fill in the values
docker compose up --build   # Postgres + dashboard at http://localhost:8501
docker compose run --rm app python -m pipeline collect --source cib
```

**Docker files provided, not yet tested**: they have never been built or run, so expect to fix small things.
Keys are never baked into the image; they come from `.env` at run time.

## Scheduled runs

<details>
<summary>Weekly unattended runs with Task Scheduler or cron</summary>

`python -m scheduled_run` does everything unattended: collect all sources, extract new postings, refresh the analytics views, and save this month's snapshot (CSVs in `analytics/output/<month>/`). It logs to `logs/pipeline.log` and exits non-zero if any step failed (the other steps still run). It is safe to repeat: postings already extracted are never sent to the model again, and the snapshot only replaces the current month.

**Each run can cost DeepSeek money.** Spend per run is capped by `--max-spend` (default `$0.25`, e.g. `python -m scheduled_run --max-spend 0.10`); the extractor stops taking new postings once the cap is reached and the rest wait for the next run. Tokens and cumulative spend are logged on every run.

Windows Task Scheduler (weekly, Mondays 09:00; run once in a normal terminal from the repo folder, then check Task Scheduler):

```
schtasks /Create /TN "JobMarketPipeline" /SC WEEKLY /D MON /ST 09:00 /TR "powershell.exe -NoProfile -ExecutionPolicy Bypass -File C:\full\path\to\job-market-analytics-project\scripts\scheduled_run.ps1"
```

If the path contains spaces, wrap it in escaped quotes inside /TR (`-File \"C:\my path\scripts\scheduled_run.ps1\"`). By default the task runs only while you are logged on; to run it when logged off add `/RU <user> /RP <password>` or set "Run whether user is logged on or not" in the Task Scheduler UI. Test it with `schtasks /Run /TN "JobMarketPipeline"` (this really runs the pipeline), remove it with `schtasks /Delete /TN "JobMarketPipeline" /F`. Because every run re-snapshots the current month, the last weekly run of a month leaves that month's final numbers. The PC must be on and PostgreSQL running at that time.

Linux/macOS cron (`crontab -e`, Mondays 09:00):

```
0 9 * * 1 /bin/sh /full/path/to/job-market-analytics-project/scripts/scheduled_run.sh
```

</details>

## Responsible collection

<details>
<summary>Request delays, caching, robots.txt and terms, per source</summary>

Wuzzuf and Forasna:
- One request at a time, 1 s (Wuzzuf) or 1.5 s (Forasna) between requests, timeouts, and retries with growing waits (backoff).
- A descriptive User-Agent that says it is an educational project.
- Pages are cached on disk, so re-runs only fetch new postings.
- Only sitemap and posting pages are requested, never search or filter URLs.
- `robots.txt` and the terms were checked by hand before each collector was built (see `docs/sources.md`). Nothing in the code reads `robots.txt`.

CIB (Taleo):
- One request at a time, 1.5 s between requests, timeouts and retries with backoff, and the same descriptive User-Agent as Forasna.
- Posting detail pages are cached on disk (`cache/cib/`); the job listing is always fetched fresh. Only the site's own JSON search endpoint and the posting pages are requested.
- `robots.txt` returns 404 (nothing disallowed) and no terms were found; checked 2026-12-11, see `docs/sources.md`.

General: no logins, CAPTCHAs or bot protection are bypassed; personal/educational use only; postings are used for our own statistics, not to train models. The repo keeps only small samples of posting text, for tests and accuracy checks. If a site disallows automated access we do not build a collector.

</details>

## Project layout

```
data_collectors/   one collector per source + shared HTTP helper (delay, retry)
database/          schema.sql, migrations, raw upsert, hashing
transformers/      LLM prompts (one per source), validation, cleaning, extractor
analytics/         views.sql, queries/*.sql, export, monthly snapshot, output/<month>/ CSVs
dashboard/         the report page (template.html), its one-file builder and the Streamlit app
evaluation/        extraction health report and accuracy scoring
pipeline.py        entry point: collect / extract / all
tests/             pytest suite (collectors run offline on saved fixtures)
docs/              the published report (index.html), plan, decisions, changelog, cost, sources
```

More: [docs/PLAN.md](docs/PLAN.md), [docs/DECISIONS.md](docs/DECISIONS.md), [docs/CHANGELOG.md](docs/CHANGELOG.md),
[docs/sources.md](docs/sources.md), [docs/COST.md](docs/COST.md).
