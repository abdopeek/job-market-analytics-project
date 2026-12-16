-- Analytics layer (python -m analytics.setup). Safe to re-run: CREATE OR REPLACE VIEW and CREATE TABLE IF NOT EXISTS only.
--
-- analytics_jobs = one row per posting we can analyse, with a role_family guessed from the title.
--
-- Which rows are included:
--   * raw_jobs.is_target            data/tech roles only
--   * parse_status = 'extracted'    the LLM fields exist
--   * cross_source_dup_of IS NULL   a job posted on two boards (see database/dedup.py) counts once:
--                                   only the earliest-seen copy is kept. We do NOT filter on
--                                   jobs.duplicate_of: that only means "same text, extraction reused",
--                                   e.g. the same employer hiring in two cities, which are real separate openings.
--
-- role_family: CASE returns the FIRST rule that matches, so the order matters (comments say why).
-- '~*' is a case-insensitive regex; \y is a word boundary (in Postgres \b means backspace, not a boundary). Titles are English, Arabic or mixed.
CREATE OR REPLACE VIEW analytics_jobs AS
SELECT
  j.raw_job_id,
  j.source,
  j.title,
  j.company,
  j.location,
  j.min_yoe,
  j.max_yoe,
  j.education_level,
  j.skills,
  j.certifications,
  j.languages,
  j.first_seen_at,
  CASE
    -- Not really tech work (video/art/annotation); must come first or "AI" below would claim them.
    WHEN j.title ~* 'video|artist|designer|annotator|ibmi' THEN 'Other tech'
    -- Presales before security/network: "Network & Security Presales Engineer" is a presales job.
    WHEN j.title ~* 'pre-?sales|solutions? architect' THEN 'Presales & Solutions'
    -- ERP before security/software: "Oracle Developer", "D365 ... Security Engineer" are ERP work.
    WHEN j.title ~* 'odoo|\yerp|\ysap\y|\yoracle\y|\ydynamics\y|\yd365|\yfunctional consultant|implement[eo]r|\yt24\y|netsuite'
      THEN 'ERP & Business Applications'
    WHEN j.title ~* 'security|cyber|\ysoc\y|penetration|devsecops|identity access|data protection|أمن'
      THEN 'Cybersecurity'
    WHEN j.title ~* '\yqa\y|\yqc\y|tester|testing|quality (assurance|control)|software quality|اختبار'
      THEN 'QA & Testing'
    WHEN j.title ~* 'devops|\ysre\y|cloud|mlops|azure|\yaws\y' THEN 'DevOps & Cloud'
    WHEN j.title ~* 'network|system admin|systems admin|infrastructure|cctv|شبكات' THEN 'Networks & Infrastructure'
    -- Data engineering before data analytics ("Data Quality Engineer", "Data Warehouse Architect").
    WHEN j.title ~* 'data engineer|database|\ydba\y|data warehouse|data model|data quality|master data|data workflow|\yetl\y|big data'
      THEN 'Data Engineering & Databases'
    -- Management before support/software: "IT Manager", "Software Project Manager".
    WHEN j.title ~* 'project manager|product (manager|owner)|scrum|delivery manager|\yit (manager|director|head|section head)|group it|مدير'
      THEN 'Product, Project & IT Management'
    WHEN j.title ~* 'support|help ?desk|\yit (specialist|officer|engineer|supervisor)|technician|دعم فني|نظم ومعلومات'
      THEN 'IT Support & Help Desk'
    -- Software before AI/data science: "Full-Stack AI Developer" is a developer.
    WHEN j.title ~* 'developer|programmer|software|back ?end|front ?end|full.?stack|\ymobile|android|\yios\y|\.net|java|technical lead|application architect|integration|مبرمج|مطور|برمج'
      THEN 'Software Development'
    WHEN j.title ~* 'data scien|machine learning|\yml\y|\yai\y|artificial|generative|\yllm|\ynlp\y|agentic'
      THEN 'Data Science & AI/ML'
    WHEN j.title ~* 'data analy|\ybi\y|reporting|analytics|business intelligence|data intelligence|data visuali|محلل بيانات'
      THEN 'Data & Analytics'
    ELSE 'Other tech'
  END AS role_family
FROM jobs j
JOIN raw_jobs r ON r.id = j.raw_job_id
WHERE r.is_target
  AND r.parse_status = 'extracted'
  AND r.cross_source_dup_of IS NULL;

-- Placeholder company names that hide the real employer. THE ONE PLACE to list them
-- (lower case; compare with lower(btrim(company))). Used by queries 04 and 09.
CREATE OR REPLACE VIEW analytics_hidden_employers AS
SELECT name FROM (VALUES ('confidential'), ('confidential company'), ('undisclosed'), ('شركة غير معلنة')) AS v(name);

-- skill_map = lookup of known skill variants -> one canonical English name. It is refilled by
-- analytics/setup.py from docs/skill_map_ar.csv (Arabic) and analytics/skill_synonyms.csv (English synonyms).
-- variant is lower-cased with spaces collapsed. excluded = not a real skill (generic word, language, task, domain).
CREATE TABLE IF NOT EXISTS skill_map (
  variant   TEXT PRIMARY KEY,
  canonical TEXT NOT NULL,
  excluded  BOOLEAN NOT NULL DEFAULT false
);

-- analytics_job_skills = one row per (posting, canonical skill). jobs.skills is untouched; only this view normalizes.
-- Count skills with:  SELECT skill, count(*) FROM analytics_job_skills GROUP BY skill HAVING count(*) >= N
CREATE OR REPLACE VIEW analytics_job_skills AS
WITH raw_skills AS (
  -- 1. One row per skill string of each posting, with its cleaned lookup form.
  SELECT a.raw_job_id, a.role_family, a.source, s.skill AS original,
         btrim(regexp_replace(lower(s.skill), '\s+', ' ', 'g')) AS variant
  FROM analytics_jobs a
  CROSS JOIN LATERAL jsonb_array_elements_text(a.skills) AS s(skill)
),
mapped AS (
  -- 2. Apply skill_map (synonyms, Arabic -> English). Unknown skills keep their text. Excluded ones are dropped.
  --    key = text with spaces, dots, hyphens, underscores removed and lower-cased, so "PowerBI" = "Power BI" = "power-bi".
  --    + and # are kept, so C, C++ and C# stay apart. Arabic letters are untouched by lower().
  SELECT r.raw_job_id, r.role_family, r.source,
         coalesce(m.canonical, btrim(regexp_replace(r.original, '\s+', ' ', 'g'))) AS name,
         m.canonical IS NOT NULL AS from_map,
         regexp_replace(lower(coalesce(m.canonical, btrim(regexp_replace(r.original, '\s+', ' ', 'g')))), '[\s.\-_]', '', 'g') AS key
  FROM raw_skills r
  LEFT JOIN skill_map m ON m.variant = r.variant
  WHERE coalesce(m.excluded, false) = false
),
spellings AS (
  -- 3. For each key, rank its spellings: a skill_map canonical first, then the most common, then alphabetical.
  --    Rank 1 is the display name.
  SELECT key, name,
         row_number() OVER (PARTITION BY key ORDER BY bool_or(from_map) DESC, count(*) DESC, name) AS rnk
  FROM mapped
  GROUP BY key, name
)
-- 4. DISTINCT: a skill listed twice in one posting counts once.
SELECT DISTINCT m.raw_job_id, m.role_family, m.source, s.name AS skill
FROM mapped m
JOIN spellings s ON s.key = m.key AND s.rnk = 1
WHERE m.key <> '';

-- One row per result row of each query per month, frozen by python -m analytics.snapshot.
-- data = the row as JSON {column: value}, so queries with different columns share one table.
CREATE TABLE IF NOT EXISTS analytics_snapshots (
  month    TEXT        NOT NULL,   -- 'YYYY-MM'
  query    TEXT        NOT NULL,   -- query file name, e.g. '01_top_role_families'
  row_no   INT         NOT NULL,   -- position in the query result (1 = first row)
  data     JSONB       NOT NULL,
  taken_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (month, query, row_no)
);
