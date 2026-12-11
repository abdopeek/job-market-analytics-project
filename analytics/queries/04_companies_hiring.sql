-- Companies hiring, by volume, with the role family each one hires for most.
-- Sector: not included. The only sector-like data is raw_jobs.category, which is the board's JOB
-- function tag ("IT/Software Development", ...), not the employer's industry, and every posting here
-- is an IT/data role anyway; CIB has none. source_fields has no industry either. So there is no reliable sector.
-- Company names are grouped exactly as stored (jobs.company); the same company spelled two ways
-- counts twice (database/dedup.py has normalise_company, but it is Python-only). Postings without a company are left out.
-- Hidden employers ("Confidential" ...) are not companies: they are kept out of the ranking and their
-- total is shown as one extra last row (rank NULL) so the volume is not lost.
WITH hidden_names(name) AS (
  -- THE ONE PLACE to list placeholder names (lower case; matched ignoring case and surrounding spaces).
  VALUES ('confidential'), ('confidential company'), ('undisclosed'), ('شركة غير معلنة')
),
named AS (
  SELECT company, role_family, (lower(btrim(company)) IN (SELECT name FROM hidden_names)) AS is_hidden
  FROM analytics_jobs
  WHERE company IS NOT NULL AND btrim(company) <> ''
),
per_company_family AS (
  SELECT company, role_family, count(*) AS postings
  FROM named
  WHERE NOT is_hidden
  GROUP BY company, role_family
),
per_company AS (
  SELECT company,
         sum(postings) AS postings,
         -- first row per company when ordered by postings: its top role family (ties: alphabetical)
         (array_agg(role_family ORDER BY postings DESC, role_family))[1] AS top_role_family
  FROM per_company_family
  GROUP BY company
)
SELECT rank, company, postings, top_role_family
FROM (
  SELECT RANK() OVER (ORDER BY postings DESC) AS rank, company, postings, top_role_family, 0 AS part
  FROM per_company
  UNION ALL
  SELECT NULL, '(hidden employers, all placeholders together)', count(*), NULL, 1
  FROM named WHERE is_hidden
  HAVING count(*) > 0
) t
ORDER BY part, rank, company;
