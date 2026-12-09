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
- If the description states years of experience or education, use the description's value. If the description is silent, use the value from the job details. "Not Specified" (or, for education, "تناسب كل المؤهلات") means null.
- min_yoe and max_yoe come from ONE place. If the description states any years, ignore the job details' years completely (description "Minimum 3 years", job details 3-5: min 3, max null). If the posting lists years for several levels ("Administrator: 2-4 years, Sr. Administrator: 5-7 years"), use the lowest min and the highest max (min 2, max 7): the job title is not in the text, so you cannot tell which level this job is.
- "Fresh graduates or 1-2 years" means min_yoe 0, max_yoe 2. "1:4 years" means min 1, max 4. "5+ years" or "at least 5" means min 5, max null. "up to 3 years" means min null, max 3. A single "3 years" means min 3, max null.
- education_level is the LOWEST level the posting accepts ("diploma or bachelor" means diploma). Arabic: "مؤهل عالي" = bachelor, "دبلوم" / "مؤهل متوسط" / "فوق المتوسط" = diploma.
- certifications: every certification the posting names, including "preferred", "a plus" or "nice to have" ones (for example ISTQB, A+, Network+, MCSA, CCNA, PMP, UiPath certification). Copy the name as written in the posting, and list each certification once (not both "ISTQB" and "ISTQB Certification").
- skills: short names as written in the posting ("Python", "SQL", "Power BI", "Node.js", "React", "Excel", "English"), never sentences or section headings. Include skills mentioned anywhere: inside experience sentences, responsibilities, requirements and the site's keyword tags. Each skill once. Every skill must appear word for word in the posting or the job details: when splitting a combined phrase would create a name that appears in neither ("Azure Monitor/Sentinel" would give "Azure Sentinel"; "manual, functional and regression testing" would give "manual testing"), keep the phrase as written instead.
- Never invent anything that is not in the posting or the job details.

Return only this JSON object:
{"min_yoe": <integer or null>, "max_yoe": <integer or null>, "education_level": <"high_school" | "diploma" | "bachelor" | "master" | "phd" | null>, "certifications": [<strings>], "skills": [<strings>]}
"""

CIB_TEMPLATE = """You read one job posting from the Egyptian bank CIB (English) and return its requirements as JSON. The user message is the posting text.

""" + RULES + """
Example input:
Job Purpose: manage the branch cash operations.
Qualifications: Bachelor's or Diploma in commerce, 3-5 years in banking. CFA is preferred. Good command of English and Arabic. Advanced Excel.

Example output:
{"min_yoe": 3, "max_yoe": 5, "education_level": "diploma", "certifications": ["CFA"], "skills": ["English", "Arabic", "Excel"]}"""

# Wuzzuf: English/Arabic mix. The user message also has a "Job details from the site" block with
# experience_min, experience_max, education and keywords (skill tags).
WUZZUF_TEMPLATE = """You read one job posting from the Egyptian job board Wuzzuf (English, Arabic or a mix) and return its requirements as JSON. The user message is the posting text, followed by a "Job details from the site" block (experience, education, keywords) when the site has one.

""" + RULES + """
Example input:
We need a QA engineer. 2 years of experience with Selenium and Postman. ISTQB certification is a plus.

Job details from the site:
experience_min: 1
education: Bachelor's Degree
keywords: Testing, Selenium, Postman

Example output:
{"min_yoe": 2, "max_yoe": null, "education_level": "bachelor", "certifications": ["ISTQB"], "skills": ["Selenium", "Postman", "Testing"]}"""

# Forasna (sister site of Wuzzuf): mostly Arabic. Its job-details block holds raw Arabic text for
# experience and education.
FORASNA_TEMPLATE = """You read one job posting from the Egyptian job board Forasna (mostly Arabic, sometimes English) and return its requirements as JSON. The user message is the posting text, followed by a "Job details from the site" block (experience, education) when the site has one. Keep skills and certifications as written in the posting (Arabic or English).

""" + RULES + """
Example input:
مطلوب محاسب. خبرة لا تقل عن 3 سنوات. اجادة Excel. يفضل شهادة CMA.

Job details from the site:
experience: من 3 الى 5 سنوات
education: مؤهل عالي

Example output:
{"min_yoe": 3, "max_yoe": null, "education_level": "bachelor", "certifications": ["CMA"], "skills": ["Excel"]}"""


PROMPTS = {
    "cib": SourcePrompt(source="cib", version="v3", template=CIB_TEMPLATE),
    "wuzzuf": SourcePrompt(source="wuzzuf", version="v4", template=WUZZUF_TEMPLATE),
    "forasna": SourcePrompt(source="forasna", version="v3", template=FORASNA_TEMPLATE),
}


def get_prompt(source):
    try:
        return PROMPTS[source]
    except KeyError:
        raise NoPromptError(f"no prompt registered for source {source!r}; add one in transformers/prompts.py "
                            f"(registered: {', '.join(sorted(PROMPTS))})") from None


def registered_sources():
    return sorted(PROMPTS)
