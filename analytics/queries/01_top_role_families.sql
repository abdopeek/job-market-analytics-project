-- Top demanded role families: how many postings each family has, its share of all postings, and its rank.
-- Source: view analytics_jobs (target + extracted postings, a job on two boards counted once).
SELECT
  -- RANK() gives tied families the same rank (1, 2, 2, 4 ...).
  RANK() OVER (ORDER BY count(*) DESC) AS rank,
  role_family,
  count(*) AS postings,
  -- sum(count(*)) OVER () = the grand total: a window over the already-grouped rows.
  round(100.0 * count(*) / sum(count(*)) OVER (), 1) AS share_pct
FROM analytics_jobs
GROUP BY role_family
ORDER BY rank, role_family;
