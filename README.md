# Egypt Tech Job Market Pipeline

**What do tech employers in Egypt actually ask for?** This pipeline collects job postings from three Egyptian
sources, uses an LLM to turn free text (English and Arabic) into structured data in PostgreSQL, and answers
with SQL and an interactive report.

![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-4169E1?logo=postgresql&logoColor=white)
![Streamlit](https://img.shields.io/badge/Streamlit-FF4B4B?logo=streamlit&logoColor=white)
[![MIT license](https://img.shields.io/badge/license-MIT-green)](LICENSE)

### [Open the interactive report](https://abdopeek.github.io/job-market-analytics-project/)

[![The report: one square per job posting, grouped by role family, entry-level jobs in orange](docs/dashboard.png)](https://abdopeek.github.io/job-market-analytics-project/)

## What it found

From 7,739 collected postings, 305 tech and data postings were analysed (December 2026 snapshot):

- **About 1 in 6 is entry level.** 48 of 305 ask for 0-1 years of experience, and 23 of those 48 are in IT support.
- **SQL and Python lead**, named in 58 and 56 postings, followed by Git, CI/CD and REST APIs.
- **For data roles, SQL comes first too:** 8 of 12 Data & Analytics postings and 8 of 14 Data Engineering postings.
- **Three years is the typical minimum** (median), and 83% ask for a bachelor's degree.
- **IT support (67) and software development (66)** are the biggest fields, then ERP (36) and cybersecurity (28).

![Most requested skills across all roles](docs/skills.png)

**Sources:** [Wuzzuf](https://wuzzuf.net) (260 postings), CIB bank careers on Oracle Taleo (27) and
[Forasna](https://forasna.com) (18). All figures are in [`analytics/output/2026-12/`](analytics/output/2026-12/).

## Architecture

```mermaid
flowchart LR
    A[Collectors<br/>CIB Taleo, Wuzzuf, Forasna] --> B[(raw_jobs<br/>text as scraped)]
    B --> C{Target filter<br/>tech/data roles only}
    C --> D[LLM extraction<br/>DeepSeek, one prompt per source]
    D --> E[Validation +<br/>post-processing]
    E --> F[(jobs<br/>years, education,<br/>certifications, skills)]
    F --> G[SQL views<br/>and queries]
    G --> H[CSV files +<br/>monthly snapshots]
    H --> I[Report<br/>Streamlit or one HTML file]
```

1. **Collect.** One collector per source, with delays, retries and page caching. Re-runs update postings instead
   of duplicating them, and a failed fetch never overwrites good data.
2. **Extract.** The model returns years, education, certifications and skills as JSON. Skills and certifications
   must appear in the posting and years must make sense; problems go back to the model, then are flagged for review.
   A posting is not sent again unless its text or the prompt changes.
3. **Analyse.** SQL views group titles into role families and merge skill spellings ("PowerBI" = "Power BI", Arabic
   to English). Ten queries feed the report, and each month is frozen as a snapshot.

**Stack:** Python, PostgreSQL, DeepSeek API, BeautifulSoup, pandas, Streamlit, pytest, Docker Compose.
The reasoning behind the main choices is in [docs/DESIGN.md](docs/DESIGN.md).

## Extraction quality

Measured on a random sample of 50 extracted postings, compared with the full posting text:

| Field | Result |
|---|---|
| Min years, max years, education, certifications | 100% (50/50 each) |
| Skills precision (extracted skills that are real skills) | 91.1% (921/1011) |
| Skills recall, estimated from Wuzzuf keyword tags that appear in the posting | about 92% (132/144), provisional |

Counting a posting as correct only if *every* field is right gives 56% (28/50), and a stricter reading of what
counts as a skill gives 40-46%. Almost every miss is a skill. The marks were not independently verified.

All LLM runs so far cost **$0.38**. Token use is logged per call, and extraction runs have a spend cap.

## Limitations

- **Two job boards and one bank**, not the whole market. Wuzzuf is about 85% of the postings.
- **One month of data**, so no trends yet. Jobs that closed before collection are not seen.
- **Small fields are noisy:** below about 15 postings, one or two jobs change the picture.
- **The tech-role filter is rule-based** and lets some non-tech jobs through.
- **Skill names are merged with heuristics**, which can go wrong (Swift the language and SWIFT payments).

## Setup

Needs Python 3.12 and PostgreSQL. Create the databases `job_market` and, for the database tests, `job_market_test`.
Copy `.env.example` to `.env` and fill in `PGPASSWORD` and `DEEPSEEK_API_KEY`.

```sh
python -m venv .venv && .venv\Scripts\activate   # Windows; elsewhere: source .venv/bin/activate
pip install -r requirements.txt
python -m database.migrate                        # create tables (safe to repeat)
python -m pipeline collect --source cib           # also: wuzzuf, forasna
python -m pipeline extract --limit 20             # LLM step: costs money, start small
python -m analytics.setup                         # create the views
python -m analytics.snapshot                      # save this month's CSVs
streamlit run dashboard/app.py                    # report at http://localhost:8501
python -m dashboard.report                        # the same report as one file, docs/index.html
python -m pytest                                  # database tests skip without the test database
```

Or with Docker (Postgres and the report): `docker compose up --build`. This setup has not been tested yet.

<details>
<summary>Weekly unattended runs</summary>

`python -m scheduled_run` collects, extracts new postings, refreshes the views and saves the month's snapshot.
LLM spend is capped at $0.25 per run (`--max-spend`). It logs to `logs/pipeline.log` and exits non-zero if a step failed.

Windows Task Scheduler, Mondays 09:00:

```
schtasks /Create /TN "JobMarketPipeline" /SC WEEKLY /D MON /ST 09:00 /TR "powershell.exe -NoProfile -ExecutionPolicy Bypass -File C:\full\path\to\job-market-analytics-project\scripts\scheduled_run.ps1"
```

Linux/macOS cron:

```
0 9 * * 1 /bin/sh /full/path/to/job-market-analytics-project/scripts/scheduled_run.sh
```

</details>

## Responsible collection

One request at a time with 1-1.5 s between them, a User-Agent that says what the project is, and cached pages. No
logins or bot protection are bypassed. `robots.txt` was checked for each source, and boards that
block automated access were not built. Details: [docs/sources.md](docs/sources.md).

## Project layout

```
data_collectors/   one collector per source + shared HTTP helper
database/          schema, migration, upsert, hashing, cross-source de-duplication
transformers/      LLM prompts, validation, cleaning, extractor
analytics/         SQL views and queries, CSV export, monthly snapshots
dashboard/         report template, one-file builder, Streamlit app
evaluation/        extraction health report and accuracy scoring
tests/             pytest suite (collectors run offline on saved pages)
docs/              published report, design notes, sources, LLM cost, accuracy samples
```
