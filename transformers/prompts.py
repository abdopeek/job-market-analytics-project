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


PROMPTS = {
    "cib": SourcePrompt(
        source="cib",
        version="v1",
        template=CIB_TEMPLATE,
        omit=("Compliance", "Policies, Processes and Procedures", "Day-to-day operations"),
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
