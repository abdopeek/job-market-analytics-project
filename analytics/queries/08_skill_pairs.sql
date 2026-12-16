-- Skills that are asked for together, among the 12 most requested skills.
-- share_pct reads: "of the postings that ask for skill, this share also asks for other_skill",
-- so (Docker, Git) and (Git, Docker) are different rows with different shares.
WITH job_skills AS MATERIALIZED (
  -- MATERIALIZED = compute the view once and reuse it; without it the self-join below takes minutes
  SELECT raw_job_id, skill FROM analytics_job_skills
),
top AS MATERIALIZED (
  SELECT skill, count(*) AS skill_postings
  FROM job_skills
  GROUP BY skill
  ORDER BY count(*) DESC, skill
  LIMIT 12
),
top_job_skills AS MATERIALIZED (
  SELECT s.raw_job_id, s.skill, t.skill_postings
  FROM job_skills s JOIN top t USING (skill)
)
SELECT a.skill, b.skill AS other_skill, count(*) AS postings,
       round(100.0 * count(*) / a.skill_postings, 1) AS share_pct
FROM top_job_skills a
JOIN top_job_skills b ON b.raw_job_id = a.raw_job_id AND b.skill <> a.skill
GROUP BY a.skill, a.skill_postings, b.skill
ORDER BY a.skill_postings DESC, a.skill, postings DESC, b.skill;
