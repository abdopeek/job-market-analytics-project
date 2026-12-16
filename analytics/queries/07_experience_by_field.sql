-- How many years each field asks for: postings per (role family, minimum years).
-- 6 means "6 or more". NULL means the posting does not say.
SELECT role_family, least(min_yoe, 6) AS min_years, count(*) AS postings   -- least() ignores NULL, so unknowns are counted separately below
FROM analytics_jobs
WHERE min_yoe IS NOT NULL
GROUP BY role_family, least(min_yoe, 6)
UNION ALL
SELECT role_family, NULL, count(*)
FROM analytics_jobs
WHERE min_yoe IS NULL
GROUP BY role_family
ORDER BY role_family, min_years;
