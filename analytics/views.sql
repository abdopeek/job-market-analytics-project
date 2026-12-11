-- Analytics layer (python -m analytics.setup). Safe to re-run: CREATE OR REPLACE VIEW only.
--
-- analytics_jobs = one row per posting we can analyse, with a role_family guessed from the title.
--
-- Which rows are included:
--   * raw_jobs.is_target            data/tech roles only
--   * parse_status = 'extracted'    the LLM fields exist
--   * cross_source_dup_of IS NULL   a job posted on two boards (see database/dedup.py) counts once:
--                                   only the earliest-seen copy is kept. We do NOT filter on
--                                   jobs.duplicate_of: that only means "same text, extraction reused",
--                                   e.g. the same employer hiring in two cities, which are real separate openings.
--
-- role_family: CASE returns the FIRST rule that matches, so the order matters (comments say why).
-- '~*' is a case-insensitive regex; \y is a word boundary (in Postgres \b means backspace, not a boundary). Titles are English, Arabic or mixed.
CREATE OR REPLACE VIEW analytics_jobs AS
SELECT
  j.raw_job_id,
  j.source,
  j.title,
  j.company,
  j.location,
  j.min_yoe,
  j.max_yoe,
  j.education_level,
  j.skills,
  j.certifications,
  j.languages,
  j.first_seen_at,
  CASE
    -- Not really tech work (video/art/annotation); must come first or "AI" below would claim them.
    WHEN j.title ~* 'video|artist|designer|annotator|ibmi' THEN 'Other tech'
    -- Presales before security/network: "Network & Security Presales Engineer" is a presales job.
    WHEN j.title ~* 'pre-?sales|solutions? architect' THEN 'Presales & Solutions'
    -- ERP before security/software: "Oracle Developer", "D365 ... Security Engineer" are ERP work.
    WHEN j.title ~* 'odoo|\yerp|\ysap\y|\yoracle\y|\ydynamics\y|\yd365|\yfunctional consultant|implement[eo]r|\yt24\y|netsuite'
      THEN 'ERP & Business Applications'
    WHEN j.title ~* 'security|cyber|\ysoc\y|penetration|devsecops|identity access|data protection|أمن'
      THEN 'Cybersecurity'
    WHEN j.title ~* '\yqa\y|\yqc\y|tester|testing|quality (assurance|control)|software quality|اختبار'
      THEN 'QA & Testing'
    WHEN j.title ~* 'devops|\ysre\y|cloud|mlops|azure|\yaws\y' THEN 'DevOps & Cloud'
    WHEN j.title ~* 'network|system admin|systems admin|infrastructure|cctv|شبكات' THEN 'Networks & Infrastructure'
    -- Data engineering before data analytics ("Data Quality Engineer", "Data Warehouse Architect").
    WHEN j.title ~* 'data engineer|database|\ydba\y|data warehouse|data model|data quality|master data|data workflow|\yetl\y|big data'
      THEN 'Data Engineering & Databases'
    -- Management before support/software: "IT Manager", "Software Project Manager".
    WHEN j.title ~* 'project manager|product (manager|owner)|scrum|delivery manager|\yit (manager|director|head|section head)|group it|مدير'
      THEN 'Product, Project & IT Management'
    WHEN j.title ~* 'support|help ?desk|\yit (specialist|officer|engineer|supervisor)|technician|دعم فني|نظم ومعلومات'
      THEN 'IT Support & Help Desk'
    -- Software before AI/data science: "Full-Stack AI Developer" is a developer.
    WHEN j.title ~* 'developer|programmer|software|back ?end|front ?end|full.?stack|\ymobile|android|\yios\y|\.net|java|technical lead|application architect|integration|مبرمج|مطور|برمج'
      THEN 'Software Development'
    WHEN j.title ~* 'data scien|machine learning|\yml\y|\yai\y|artificial|generative|\yllm|\ynlp\y|agentic'
      THEN 'Data Science & AI/ML'
    WHEN j.title ~* 'data analy|\ybi\y|reporting|analytics|business intelligence|data intelligence|data visuali|محلل بيانات'
      THEN 'Data & Analytics'
    ELSE 'Other tech'
  END AS role_family
FROM jobs j
JOIN raw_jobs r ON r.id = j.raw_job_id
WHERE r.is_target
  AND r.parse_status = 'extracted'
  AND r.cross_source_dup_of IS NULL;
