"""Is a raw posting a target role (data / tech) for the analytics? Free and rule-based, no LLM.

Only target postings are sent to the LLM. Everything is still collected into raw_jobs; a non-target
posting just stays queued ('complete'), so widening the rules later is enough to extract it.

Rules, in order:
  1. a title that names a non-target job (data entry, data center, sales, recruiter, ...) -> not target, whatever else it says
  2. the source's main category says tech (Wuzzuf "IT/Software Development")  -> target
     (the first one listed: "Studio Manager" tagged "Administration; IT/Software Development; ..." is not)
  3. otherwise the title decides, by keywords                                  -> target or not

Edit the lists below to change what counts; the extractor re-applies them to every row on its next run.
"""
import re

# Source category tags that mean a tech role (compared case-insensitively, one category is enough).
TECH_CATEGORIES = {
    "it/software development",              # Wuzzuf
    "تكنولوجيا معلومات واتصالات",            # Forasna: "IT and telecom"
}

# Titles with these are never target, even with a tech word in them ("Data Entry Clerk", "Software Sales").
NOT_TARGET_RX = re.compile(
    r"data\s*entry|data\s+collect(or|ion)|\bsales\b|\brecruit(er|ment)\b|talent\s+acquisition"
    r"|\bcall\s*cent(er|re)\b|telesales|\bcashier\b|\bdriver\b"
    r"|data\s*cent(er|re)",                  # data-center facilities roles are infrastructure/ops, not data roles
    re.I)

# Words in a title that mean a data or tech role.
TARGET_RX = re.compile(
    r"\bdata\b|\banalytics?\b|business\s+intelligence|\bbi\b|power\s*bi|tableau|\betl\b|\bsql\b|big\s+data"
    r"|machine\s+learning|\bml\b|\bai\b|deep\s+learning|\bnlp\b|computer\s+vision|\bllm\b"
    r"|software|developer|programmer|\bcoder\b|back[\s-]?end|front[\s-]?end|full[\s-]?stack|web\s+(dev|engineer)"
    r"|mobile\s+(app|engineer)|android|\bios\b|flutter|react|angular|\bnode(\.?js)?\b|\.net\b|\bjava\b|python|php"
    r"|devops|devsecops|\bsre\b|cloud\s+(engineer|architect)|database|\bdba\b"
    r"|cyber\s*security|(information|network|systems?)\s+security|\bsoc\b|identity\s+(and\s+|&\s+)?access"
    r"|test\s+automation|automation\s+tester|software\s+tester|\bsdet\b|\bqa\s+(automation|engineer)",
    re.I)


def is_target(title, category=None):
    """True / False, or None when there is nothing to judge (no title and no category)."""
    title = (title or "").strip()
    categories = [c.strip().lower() for c in (category or "").split(";") if c.strip()]
    if not title and not categories:
        return None
    if NOT_TARGET_RX.search(title):
        return False
    if categories and categories[0] in TECH_CATEGORIES:   # shortcut: assumes the first category is the main one
        return True
    return bool(TARGET_RX.search(title))
