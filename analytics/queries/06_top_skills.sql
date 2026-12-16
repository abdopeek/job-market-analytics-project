-- Top 20 skills over all role families, split into entry-level postings (0-1 years) and the rest.
-- The shares use different denominators on purpose: "of the entry-level postings, how many ask for this?"
WITH totals AS (
  SELECT count(*) AS n, count(*) FILTER (WHERE min_yoe BETWEEN 0 AND 1) AS entry_n
  FROM analytics_jobs
),
counts AS (
  SELECT s.skill, count(*) AS postings,
         count(*) FILTER (WHERE a.min_yoe BETWEEN 0 AND 1) AS entry_postings
  FROM analytics_job_skills s
  JOIN analytics_jobs a USING (raw_job_id)
  GROUP BY s.skill
)
SELECT row_number() OVER (ORDER BY c.postings DESC, c.skill) AS rank,
       c.skill, c.postings,
       round(100.0 * c.postings / t.n, 1) AS share_pct,
       c.entry_postings,
       -- NULLIF: no entry-level postings gives NULL instead of a division by zero
       round(100.0 * c.entry_postings / nullif(t.entry_n, 0), 1) AS entry_share_pct,
       round(100.0 * (c.postings - c.entry_postings) / nullif(t.n - t.entry_n, 0), 1) AS other_share_pct
FROM counts c CROSS JOIN totals t
ORDER BY rank
LIMIT 20;
