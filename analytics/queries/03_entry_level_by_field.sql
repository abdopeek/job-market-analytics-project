-- Entry-level postings by field (field = role family).
-- Entry-level = min_yoe between 0 and 1. A NULL min_yoe means "not stated / unknown", NOT entry level:
-- it is counted in unknown_experience and left out of the entry-level count (but not out of total).
SELECT
  role_family AS field,
  count(*) AS total_postings,
  count(*) FILTER (WHERE min_yoe BETWEEN 0 AND 1) AS entry_level,
  count(*) FILTER (WHERE min_yoe IS NULL) AS unknown_experience,
  -- share of ALL postings in the field (unknown ones included in the denominator)
  round(100.0 * count(*) FILTER (WHERE min_yoe BETWEEN 0 AND 1) / count(*), 1) AS entry_share_pct
FROM analytics_jobs
GROUP BY role_family
ORDER BY entry_level DESC, role_family;
