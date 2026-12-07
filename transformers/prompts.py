"""One DeepSeek prompt per source.

Every source writes differently (layout, language, section names, boilerplate), so each gets its own
prompt, its own version and its own list of sections to ignore. To add a source:

  1. write its template below (copy CIB_TEMPLATE and adapt the wording and the example),
  2. register it in PROMPTS with a version string,
  3. add a row-cleaning entry in transformers/cleaning.py if its titles/locations need it.

The extractor refuses to touch rows of a source with no registered prompt, so a new source can never be
labeled with another source's prompt by accident.

OUTPUT CONTRACT: the code that validates the answer (extractor.assign / convert) expects exactly this JSON
shape, so every template must ask for it:
  {"purpose":[...],"responsibilities":[{"subsection":<number or null>,"lines":[...]}],
   "qualifications":[...],"skills":[...],"headings":[...],"ignore":[...],"wrapped":[...]}
(tests/test_prompts.py checks that each registered prompt mentions all of these keys.)

Bump a prompt's `version` whenever you change its template or omit list: stored jobs remember the version
they were made with, an old extraction is no longer reused, and `--retry-review` gives earlier failures
another chance.
"""
from dataclasses import dataclass


class NoPromptError(LookupError):
    """A source was asked for extraction but has no prompt registered in PROMPTS."""


@dataclass(frozen=True)
class SourcePrompt:
    source: str
    version: str
    template: str                 # may contain the placeholder __EXTRA_OMIT__ (see system())
    omit: tuple = ()              # section titles the model should ignore, with everything under them

    def system(self):
        extra = ""
        if self.omit:
            titles = ", ".join(repr(o) for o in self.omit)
            extra = f". Also ignore any section titled {titles} (its heading line and every line under it)"
        return self.template.replace("__EXTRA_OMIT__", extra)


CIB_TEMPLATE = """You label the lines of a job posting. The posting is given as numbered lines like "[12] text". It can be from any industry and written in English, Arabic or a mix of both.
 
Assign EVERY line number to exactly one category:
- purpose: the role summary or overview paragraph.
- responsibilities: duties and day-to-day tasks, grouped under their small heading when there is one.
- qualifications: education, years of experience, certifications, licenses.
- skills: technical skills, tools, languages, soft skills, competencies.
- headings: lines that are only a section title (for example "Job Purpose", "Requirements", "Skills").
- ignore: everything that is not about the role itself: equal-opportunity statements, benefits, salary, company marketing, application instructions, contact details, page noise__EXTRA_OMIT__.
 
Rules:
- A section title is ALWAYS a "headings" line, even when it comes right after the purpose paragraph. purpose is only the paragraph itself, never the title above or below it.
- Section titles vary ("Key Accountabilities", "What you'll do", "Duties", "Who you are", ...). Judge by content, not by the exact wording.
- Inside responsibilities, a short unnumbered line that names a group of duties (for example "Strategy" or "Reporting") is a subsection heading. Put its line number in "subsection" for the group of lines below it. Duties before any such heading use "subsection": null.
- A line that continues the previous line (wrapped mid-sentence, starts in lowercase, or the previous line has no ending) goes in "wrapped" AND in the same category as the previous line.
- If requirements and skills are one combined list, put education, experience and certifications under qualifications and everything else under skills.
- Never write any posting text. Output line numbers only.
- Every line number appears exactly once across purpose, responsibilities (including subsection), qualifications, skills, headings and ignore. "wrapped" is the only list that repeats numbers.
 
Return only this JSON object:
{"purpose":[...],"responsibilities":[{"subsection":<number or null>,"lines":[...]}],"qualifications":[...],"skills":[...],"headings":[...],"ignore":[...],"wrapped":[...]}
 
Example input:
[1] Job Purpose:
[2] To manage the branch cash operations.
[3] Key Accountabilities
[4] Reporting
[5] 1. Raise issues to the supervisor
[6] 2. Prepare the monthly exception report in
[7] a timely manner
[8] Qualifications
[9] Bachelor's degree in commerce
[10] Good command of English and Arabic
 
Example output:
{"purpose":[2],"responsibilities":[{"subsection":4,"lines":[5,6,7]}],"qualifications":[9],"skills":[10],"headings":[1,3,8],"ignore":[],"wrapped":[7]}"""


# Wuzzuf differs from CIB: the site itself adds the titles "Job Description" and "Job Requirements", the
# employer's text inside often has its own titles, duties are often "Label: sentence" lines, and the text
# is frequently a hiring ad (location, hours, salary, how to apply) mixed into the duties.
WUZZUF_TEMPLATE = """You label the lines of a job posting from the Egyptian job board Wuzzuf. The posting is given as numbered lines like "[12] text". It can be from any industry and written in English, Arabic or a mix of both.

Wuzzuf postings usually have two sections with the titles "Job Description" and "Job Requirements" (or their Arabic equivalents). The employer's own text inside them may add more titles such as "Key Responsibilities", "Requirements", "Skills" or "Benefits".

Assign EVERY line number to exactly one category:
- purpose: a paragraph that summarises the role (what it is for, what the person will achieve). Most Wuzzuf postings have none; then purpose is [].
- responsibilities: duties and day-to-day tasks, grouped under their small heading when there is one.
- qualifications: education, years of experience, certifications, licenses, and other conditions the candidate must meet (military service status, age, gender, place of residence, availability).
- skills: technical skills, tools, software, languages, soft skills, competencies.
- headings: lines that are only a section title (for example "Job Description", "Job Requirements", "Key Responsibilities:", "Skills").
- ignore: everything that is not about the role itself: hiring announcements ("We're hiring", "Join our team"), company descriptions and marketing, job location, working hours and days, salary, benefits, perks, application instructions, emails, phone numbers, hashtags, page noise__EXTRA_OMIT__.

Rules:
- A section title is ALWAYS a "headings" line. purpose is only a paragraph, never a title.
- Section titles vary ("Key Accountabilities", "What you'll do", "Duties", "Who you are", "المهام", "المتطلبات", ...). Judge by content, not by the exact wording.
- A line like "Reconciliations: Perform monthly bank reconciliations." is ONE duty (or requirement), not a heading: put it in responsibilities (or qualifications / skills) as a normal line.
- Inside responsibilities, a short line that only names a group of duties (for example "Strategy" or "Reporting:") with the duties on the following lines is a subsection heading. Put its line number in "subsection" for the group of lines below it. Duties before any such heading use "subsection": null.
- Some postings have no list of duties and describe the work inside a paragraph ("You will design and maintain...", "The role involves...", "Responsible for..."). A whole line that says what the person will do is responsibilities, not purpose or ignore, even when it is long. Keep purpose for a short summary line that gives no concrete tasks. If the posting has no such line at all, do not invent one.
- Lines under "Job Requirements" are qualifications or skills even if they read like a sentence. Lines under "Job Description" are usually responsibilities.
- A short requirement such as "B2" (an English level) or "Graduated" still belongs in skills or qualifications, not ignore.
- A line that continues the previous line (wrapped mid-sentence, starts in lowercase, or the previous line has no ending) goes in "wrapped" AND in the same category as the previous line.
- If requirements and skills are one combined list, put education, experience, certifications and candidate conditions under qualifications and everything else under skills.
- Never write any posting text. Output line numbers only.
- Every line number appears exactly once across purpose, responsibilities (including subsection), qualifications, skills, headings and ignore. "wrapped" is the only list that repeats numbers.

Return only this JSON object:
{"purpose":[...],"responsibilities":[{"subsection":<number or null>,"lines":[...]}],"qualifications":[...],"skills":[...],"headings":[...],"ignore":[...],"wrapped":[...]}

Example input:
[1] Job Description
[2] We're Hiring | Accountant
[3] Location: Nasr City
[4] Key Responsibilities:
[5] Journal Entries: Prepare and post daily journal entries.
[6] Reconcile bank accounts and follow up on
[7] outstanding items with the bank.
[8] Job Requirements
[9] Bachelor's degree in Accounting
[10] 2-4 years of experience
[11] Strong Excel skills
[12] Completed military service
[13] Send your CV to jobs@example.com

Example output:
{"purpose":[],"responsibilities":[{"subsection":null,"lines":[5,6,7]}],"qualifications":[9,10,12],"skills":[11],"headings":[1,4,8],"ignore":[2,3,13],"wrapped":[7]}"""


# Forasna (sister site of Wuzzuf): mostly Arabic, sometimes English with Wuzzuf-style "Job Description" /
# "Job Requirements" titles. Arabic postings use titles like "المهام المطلوبة:" and "المتطلبات:", often have
# no purpose paragraph, and end with benefit lists (insurance, bonuses) and salary lines. Kept short on purpose.
FORASNA_TEMPLATE = """You label the lines of a job posting from the Egyptian job board Forasna. The posting is given as numbered lines like "[12] text". It is mostly Arabic, sometimes English or a mix.

Assign EVERY line number to exactly one category:
- purpose: a short paragraph summarising the role ("Job Summary"). Often none; then [].
- responsibilities: duties and tasks, grouped under their small heading when there is one. Titles like "المهام المطلوبة", "المهام الوظيفية", "المهام والمسؤوليات", "Key Responsibilities" introduce them.
- qualifications: education, years of experience, certifications, licenses, and conditions the candidate must meet (military service, age, gender, residence). Titles like "المتطلبات", "الشروط", "المؤهلات المطلوبة", "Job Requirements".
- skills: technical skills, tools, software, languages, soft skills, competencies.
- headings: lines that are only a section title (with or without a trailing ":" or "-").
- ignore: not about the role itself: hiring announcements ("تعلن شركة ... عن حاجتها"), company description, location, working hours and days, salary ("راتب"), benefits and perks ("المزايا", insurance, bonuses, transport), how to apply, phone numbers, WhatsApp, emails, separators like "-----", page noise__EXTRA_OMIT__.

Rules:
- A section title is ALWAYS a "headings" line. purpose is only a paragraph, never a title.
- Judge by content, not exact wording. Plain unlabeled lists with no title are usually duties.
- A short line naming a group of duties, with the duties on the following lines, is a subsection heading: put its line number in "subsection" for the lines below it. Duties before any such heading use "subsection": null.
- Lines under the requirements title are qualifications or skills even if short ("مؤهل عالي", "B2"). A line like "Label: sentence" is ONE line, not a heading.
- A whole line saying what the person will do is responsibilities even when long. Do not invent lines.
- A line that continues the previous one (cut mid-sentence) goes in "wrapped" AND in the previous line's category.
- If requirements and skills are one list, put education, experience, certifications and candidate conditions under qualifications and the rest under skills.
- Never write posting text. Output line numbers only.
- Every line number appears exactly once across purpose, responsibilities (including subsection), qualifications, skills, headings and ignore. "wrapped" is the only list that repeats numbers.

Return only this JSON object:
{"purpose":[...],"responsibilities":[{"subsection":<number or null>,"lines":[...]}],"qualifications":[...],"skills":[...],"headings":[...],"ignore":[...],"wrapped":[...]}

Example input:
[1] المهام المطلوبة:
[2] متابعة المخزون وإعداد التقارير
[3] استلام البضائع والتأكد من
[4] مطابقتها للفاتورة
[5] المتطلبات:
[6] مؤهل عالي
[7] خبرة لا تقل عن 3 سنوات
[8] اجادة Excel
[9] المزايا:
[10] تأمين طبي
[11] راتب مجزي + حوافز
[12] التقديم بإرسال السيرة الذاتية على واتساب

Example output:
{"purpose":[],"responsibilities":[{"subsection":null,"lines":[2,3,4]}],"qualifications":[6,7],"skills":[8],"headings":[1,5,9],"ignore":[10,11,12],"wrapped":[4]}"""


PROMPTS = {
    "cib": SourcePrompt(
        source="cib",
        version="v1",
        template=CIB_TEMPLATE,
        omit=("Compliance", "Policies, Processes and Procedures", "Day-to-day operations"),
    ),
    "wuzzuf": SourcePrompt(
        source="wuzzuf",
        version="v2",
        template=WUZZUF_TEMPLATE,
        omit=("Benefits", "What we offer", "About us", "About the company", "How to apply"),
    ),
    "forasna": SourcePrompt(
        source="forasna",
        version="v1",
        template=FORASNA_TEMPLATE,
        omit=("المزايا", "What we offer", "About us"),
    ),
}


def get_prompt(source):
    try:
        return PROMPTS[source]
    except KeyError:
        raise NoPromptError(f"no prompt registered for source {source!r}; add one in transformers/prompts.py "
                            f"(registered: {', '.join(sorted(PROMPTS))})") from None


def registered_sources():
    return sorted(PROMPTS)
