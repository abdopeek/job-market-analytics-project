"""One DeepSeek prompt per source.

Every source writes differently (language, layout, what its job-details box holds), so each gets its own
short intro and example, its own version, and shares the marking rules in RULES below. To add a source:

  1. write its intro + example below and build the template with RULES,
  2. register it in PROMPTS with a version string,
  3. add a row-cleaning entry in transformers/cleaning.py if its titles/locations need it.

The extractor refuses to touch rows of a source with no registered prompt, so a new source can never be
labeled with another source's prompt by accident.

OUTPUT CONTRACT: the code that validates the answer (extractor.validate) expects exactly this JSON object,
so every template must ask for it:
  {"min_yoe": int|null, "max_yoe": int|null,
   "education_level": "high_school"|"diploma"|"bachelor"|"master"|"phd"|null,
   "certifications": [str], "skills": [str]}
(tests/test_prompts.py checks that each registered prompt mentions all of these keys.)

Bump a prompt's `version` whenever you change its text: stored jobs remember the version they were made
with, an old extraction is no longer reused, and `--retry-review` gives earlier failures another chance.
"""
from dataclasses import dataclass


class NoPromptError(LookupError):
    """A source was asked for extraction but has no prompt registered in PROMPTS."""


@dataclass(frozen=True)
class SourcePrompt:
    source: str
    version: str
    template: str

    def system(self):
        return self.template


# The marking rules, identical for every source.
RULES = """Rules:
- If the description states years of experience or education, use the description's value. If the description is silent, use the value from the job details (description says only "proven experience" with no number, job details 1-3: min 1, max 3). "Not Specified" (or, for education, "تناسب كل المؤهلات") means null.
- min_yoe and max_yoe come from ONE place. If the description states any years, ignore the job details' years completely (description "Minimum 3 years", job details 3-5: min 3, max null).
- If the posting lists several year requirements the candidate must ALL meet ("6 years full-stack and 2 years as tech lead"), use the highest minimum (min 6).
- If the posting lists years for alternative levels ("Administrator: 2-4 years, Sr. Administrator: 5-7 years"), use the level that matches the "Job title:" line (title "Sr. Administrator": min 5, max 7). Only if the title does not say which level, use the lowest min and the highest max (min 2, max 7).
- "Fresh graduates or 1-2 years" means min_yoe 0, max_yoe 2. "1:4 years" means min 1, max 4. "5+ years" or "at least 5" means min 5, max null. "up to 3 years" means min 0, max 3. A single "3 years" means min 3, max null.
- education_level is the LOWEST level the posting accepts ("diploma or bachelor" means diploma). Arabic: "مؤهل عالي" = bachelor, "دبلوم" / "مؤهل متوسط" / "فوق المتوسط" = diploma.
- certifications: only certifications the candidate must have or that are preferred, "a plus" or "nice to have" (for example ISTQB, A+, Network+, MCSA, CCNA, PMP, UiPath certification). Not certifications the employer provides or gives after hiring or training. Copy the name as written in the posting, and list each certification once (not both "ISTQB" and "ISTQB Certification").
- skills: a skill is a named tool, technology, language, framework, method, domain topic or certifiable ability the candidate needs ("Python", "Power BI", "Selenium", "Agile", "English", "Excel", "Accounting"). Named topics and methods in the requirements are skills too: networking, firewalls, SQL, Big Data, algorithms, hardware troubleshooting, technical support. Do not drop them. A named topic the requirements ask for is a skill even if it is one word. Write short names as written in the posting, never sentences or section headings. Include skills the candidate is asked to have or use, wherever they are mentioned: inside experience sentences, responsibilities and requirements. Each skill once.
- NOT skills: soft skills (communication, analytical skills, problem solving, teamwork, leadership, attention to detail, presentation skills; Arabic: التواصل, مهارات تحليلية, حل المشكلات), job titles, people or audiences ("Marketing Manager", "manual testers", "B2B customers", "resellers"), department names, industries ("Home Appliances"), generic field words (Development, Design, Engineering, Management, Product, Planning, Sales, Business), single nouns cut out of a sentence ("files", "relational", "network issues", "implementation", "timelines", "bugs"), task descriptions ("follow up with the customer"), and technologies only mentioned as context that the candidate does not need ("coordinate with ABAP developers" does not make ABAP a skill). Example: "Development", "Marketing Manager", "files" -> not skills.
- Keyword tags in the job details: use a tag only if it is a skill under the definition above AND the posting text itself asks for it. Never copy tags blindly; a tag the posting never mentions is wrong.
- Never output a bare fragment of a longer name: "Firebase Auth/Functions/Storage" must not become "Auth", "Functions", "Storage". If the full name of each part does not appear in the text, keep the phrase as written. Every skill must appear word for word in the posting or the job details: when splitting a combined phrase would create a name that appears in neither ("Azure Monitor/Sentinel" would give "Azure Sentinel"; "manual, functional and regression testing" would give "manual testing"), keep the phrase as written instead.
- Never invent anything that is not in the posting or the job details.

Return only this JSON object:
{"min_yoe": <integer or null>, "max_yoe": <integer or null>, "education_level": <"high_school" | "diploma" | "bachelor" | "master" | "phd" | null>, "certifications": [<strings>], "skills": [<strings>]}
"""

CIB_TEMPLATE = """You read one job posting from the Egyptian bank CIB (English) and return its requirements as JSON. The user message starts with a "Job title:" line, then the posting text.

""" + RULES + """
Example input:
Job title: Branch Operations Officer

Job Purpose: manage the branch cash operations.
Qualifications: Bachelor's or Diploma in commerce, 3-5 years in banking. CFA is preferred. Good command of English and Arabic. Advanced Excel.

Example output:
{"min_yoe": 3, "max_yoe": 5, "education_level": "diploma", "certifications": ["CFA"], "skills": ["English", "Arabic", "Excel"]}"""

# Wuzzuf: English/Arabic mix. The user message also has a "Job details from the site" block with
# experience_min, experience_max, education and keywords (skill tags).
WUZZUF_TEMPLATE = """You read one job posting from the Egyptian job board Wuzzuf (English, Arabic or a mix) and return its requirements as JSON. The user message starts with a "Job title:" line, then the posting text, followed by a "Job details from the site" block (experience, education, keywords) when the site has one.

""" + RULES + """
Example input:
Job title: QA Engineer

We need a QA engineer. 2 years of experience with Selenium and Postman. ISTQB certification is a plus.

Job details from the site:
experience_min: 1
education: Bachelor's Degree
keywords: Testing, Selenium, Postman, Laravel

Example output:
{"min_yoe": 2, "max_yoe": null, "education_level": "bachelor", "certifications": ["ISTQB"], "skills": ["Selenium", "Postman"]}"""

# Forasna (sister site of Wuzzuf): mostly Arabic. Its job-details block holds raw Arabic text for
# experience and education.
FORASNA_TEMPLATE = """You read one job posting from the Egyptian job board Forasna (mostly Arabic, sometimes English) and return its requirements as JSON. The user message starts with a "Job title:" line, then the posting text, followed by a "Job details from the site" block (experience, education) when the site has one. Keep skills and certifications as written in the posting (Arabic or English).

""" + RULES + """
Example input:
Job title: محاسب

مطلوب محاسب. خبرة لا تقل عن 3 سنوات. اجادة Excel. يفضل شهادة CMA.

Job details from the site:
experience: من 3 الى 5 سنوات
education: مؤهل عالي

Example output:
{"min_yoe": 3, "max_yoe": null, "education_level": "bachelor", "certifications": ["CMA"], "skills": ["Excel"]}"""


PROMPTS = {
    "cib": SourcePrompt(source="cib", version="v5", template=CIB_TEMPLATE),
    "wuzzuf": SourcePrompt(source="wuzzuf", version="v6", template=WUZZUF_TEMPLATE),
    "forasna": SourcePrompt(source="forasna", version="v5", template=FORASNA_TEMPLATE),
}


def get_prompt(source):
    try:
        return PROMPTS[source]
    except KeyError:
        raise NoPromptError(f"no prompt registered for source {source!r}; add one in transformers/prompts.py "
                            f"(registered: {', '.join(sorted(PROMPTS))})") from None


def registered_sources():
    return sorted(PROMPTS)
