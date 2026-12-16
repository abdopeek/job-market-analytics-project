# Egypt Tech Job Market Pipeline

A small data pipeline that collects tech and data job postings from Egyptian job boards,
uses an LLM to turn each free-text posting into structured fields, stores everything in
PostgreSQL, and answers questions about the market with SQL and a one-page visual report.

![The report: one square per job posting, grouped by role family, entry-level jobs in orange](docs/dashboard.png)

To see the interactive version, download [the report](analytics/output/egypt-tech-jobs.html) and open it in a browser
(GitHub shows HTML files as code).

## The problem

Job ads are free text. To see what the Egyptian IT/data market actually asks for, someone has
to read hundreds of them. This project does that automatically and answers:

1. Which tech roles are hiring most?
2. Which skills do those roles ask for?
3. Where are the entry-level chances (0-1 years of experience), by field?
4. Which companies are hiring?

The report adds: years of experience asked per field, what entry-level jobs ask for compared with the rest,
which skills are asked for together, which certifications employers name, and where the jobs are.

**Sources:** CIB careers (Oracle Taleo), [Wuzzuf](https://wuzzuf.net) and [Forasna](https://forasna.com).
Only tech/data roles are analysed (software, data, IT support, security, ERP, QA, DevOps, networks...).

## Architecture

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
  A posting is never sent to the LLM twice.
- **Analyse:** views group titles into role families and map skill spellings to one name
  ("PowerBI" = "Power BI"); ten queries produce CSVs, and a snapshot keeps a copy per month.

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
python -m dashboard.report                           # the same report as ONE HTML file you can send to anyone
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

## Key results

Snapshot **2026-12**: **305** tech/data postings (Wuzzuf 260, CIB 27, Forasna 18). Numbers come from
`analytics/output/2026-12/` and the `analytics_job_skills` view.

### Role families (postings)

```mermaid
xychart-beta
    title "Postings per role family, 2026-12 (n=305)"
    x-axis ["IT Supp", "Software", "ERP", "Security", "QA", "Data Sci", "Data Eng", "Analytics", "Presales", "DevOps", "Network", "Other", "Mgmt"]
    y-axis "Postings" 0 --> 70
    bar [67, 66, 36, 28, 23, 18, 14, 12, 11, 8, 8, 8, 6]
```

IT Support (22.0%) and Software Development (21.6%) lead, then ERP (11.8%) and Cybersecurity (9.2%).
"Mgmt" is Product, Project and IT Management.

### Top 10 skills (postings that mention the skill)

```mermaid
xychart-beta
    title "Top 10 skills, 2026-12 (n=305)"
    x-axis ["SQL", "Python", "Git", "CI/CD", "REST API", "Tech Supp", "Docker", "Network", "AWS", "Postgres"]
    y-axis "Postings" 0 --> 60
    bar [58, 56, 50, 45, 45, 37, 36, 33, 32, 30]
```

Labels are shortened: Tech Supp = Technical Support, Network = Networking, Postgres = PostgreSQL.
For data roles, SQL is first in both Data & Analytics (8 of 12 postings) and Data Engineering (8 of 14);
Power BI (7 of 12) and Excel (6 of 12) follow for analytics.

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

## Extraction quality

Checked by hand on a random sample of 50 extracted postings (round 3 of 3):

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

## Politeness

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

General: no logins, CAPTCHAs or bot protection are bypassed; personal/educational use only; postings are used for our own statistics, not republished or used to train models. If a site disallows automated access we do not build a collector.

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
docs/              plan, decisions, changelog, cost, sources
```

More: [docs/PLAN.md](docs/PLAN.md), [docs/DECISIONS.md](docs/DECISIONS.md), [docs/CHANGELOG.md](docs/CHANGELOG.md),
[docs/sources.md](docs/sources.md), [docs/COST.md](docs/COST.md).
