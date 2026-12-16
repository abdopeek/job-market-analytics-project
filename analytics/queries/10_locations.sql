-- Postings per location (governorate, or city when the job is abroad), as stored in jobs.location.
SELECT coalesce(nullif(btrim(location), ''), 'Not stated') AS location,
       count(*) AS postings,
       round(100.0 * count(*) / sum(count(*)) OVER (), 1) AS share_pct
FROM analytics_jobs
GROUP BY 1
ORDER BY postings DESC, location;
