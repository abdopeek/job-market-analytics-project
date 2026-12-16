-- One row of headline numbers for the top of the report.
SELECT
  (SELECT count(*) FROM raw_jobs) AS collected,                       -- every posting scraped, all fields
  (SELECT count(*) FROM raw_jobs WHERE is_target) AS tech_postings,   -- kept by the tech/data filter
  count(*) AS postings,                                               -- analysed: extracted, cross-board copies removed
  count(*) FILTER (WHERE source = 'wuzzuf') AS wuzzuf,
  count(*) FILTER (WHERE source = 'cib') AS cib,
  count(*) FILTER (WHERE source = 'forasna') AS forasna,
  count(*) FILTER (WHERE min_yoe BETWEEN 0 AND 1) AS entry_level,     -- same rule as query 03
  -- percentile_disc returns a real value from the data and ignores NULL (experience not stated)
  percentile_disc(0.5) WITHIN GROUP (ORDER BY min_yoe) AS median_min_years,
  count(*) FILTER (WHERE education_level = 'bachelor') AS asks_bachelor,
  count(*) FILTER (WHERE jsonb_array_length(certifications) > 0) AS names_certification
FROM analytics_jobs;
