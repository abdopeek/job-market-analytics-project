-- Certifications named in at least 3 postings.
-- Postings spell them many ways ("CEH", "EC Council - CEH", "Certified Ethical Hacker (CEH)"), so each
-- certification is a pattern. Only the ones listed here are counted; add a line to track another.
-- Ranked by how many different employers ask, not by postings: one employer can repeat the same list in
-- many ads (2026-12: GIAC is in 9 postings, all from one company).
WITH certs(certification, pattern) AS (
  VALUES ('CISM', '\ycism\y'), ('CISSP', '\ycissp\y'), ('CCNA', '\yccna\y'), ('CCNP', '\yccnp\y'),
         ('CEH', '\yceh\y|ethical hacker'), ('Security+', 'security ?\+'), ('Network+', 'network ?\+'),
         ('CompTIA A+', '\ya\+'), ('ISTQB', '\yistqb\y'), ('PMP', '\ypmp\y'), ('CRISC', '\ycrisc\y'),
         ('CISA', '\ycisa\y'), ('CCSP', '\yccsp\y'), ('CSSLP', '\ycsslp\y'), ('OSCP', '\yoscp\y'),
         ('GIAC', '\ygiac\y'), ('ISO 27001', 'iso.*27001'), ('ITIL', '\yitil\y'),
         ('AZ-104', '\yaz-?104\y'), ('MS-102', '\yms-?102\y'), ('MCSA', '\ymcsa\y')
)
SELECT c.certification, count(DISTINCT a.raw_job_id) AS postings,
       -- "Confidential" and the like are not an employer, so they add a posting but no company
       count(DISTINCT a.company) FILTER (
         WHERE lower(btrim(a.company)) NOT IN (SELECT name FROM analytics_hidden_employers)) AS companies
FROM analytics_jobs a
CROSS JOIN LATERAL jsonb_array_elements_text(a.certifications) AS x(name)
JOIN certs c ON x.name ~* c.pattern
GROUP BY c.certification
HAVING count(DISTINCT a.raw_job_id) >= 3
ORDER BY companies DESC, postings DESC, certification;
