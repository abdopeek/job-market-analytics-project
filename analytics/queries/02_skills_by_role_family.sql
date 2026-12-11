-- Most requested skills per role family (top 10 each).
-- "Data roles" are the families 'Data & Analytics', 'Data Engineering & Databases' and
-- 'Data Science & AI/ML'; we list ALL families so they can be compared, and you filter on those three.
-- Skills are the canonical names from view analytics_job_skills (one row per posting and skill).
-- Only skills used in at least 3 postings overall are counted (N = 3, see docs/DECISIONS.md).
WITH family_size AS (
  -- postings per family: the denominator of the share
  SELECT role_family, count(*) AS family_postings
  FROM analytics_jobs
  GROUP BY role_family
),
common_skills AS (
  -- the N = 3 threshold, over all families together
  SELECT skill
  FROM analytics_job_skills
  GROUP BY skill
  HAVING count(*) >= 3
),
skill_counts AS (
  -- postings per (family, skill)
  SELECT s.role_family, s.skill, count(*) AS postings
  FROM analytics_job_skills s
  JOIN common_skills c ON c.skill = s.skill
  GROUP BY s.role_family, s.skill
),
ranked AS (
  -- Numbering restarts for each family (PARTITION BY). ROW_NUMBER, not RANK, so "top 10" is exactly 10
  -- even with ties; ties are broken by skill name so the result is always the same.
  SELECT *, row_number() OVER (PARTITION BY role_family ORDER BY postings DESC, skill) AS rank
  FROM skill_counts
)
SELECT r.role_family, r.rank, r.skill, r.postings,
       round(100.0 * r.postings / f.family_postings, 1) AS share_of_family_pct
FROM ranked r
JOIN family_size f USING (role_family)
WHERE r.rank <= 10
ORDER BY r.role_family, r.rank;
