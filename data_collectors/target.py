"""Is a raw posting a target role (data / tech) for the analytics? Free and rule-based, no LLM.

Only target postings are sent to the LLM. Everything is still collected into raw_jobs; a non-target
posting just stays queued ('complete'), so widening the rules later is enough to extract it.

Rules, in order:
  1. a title that names a non-target job (data entry, data center, sales, recruiter, ...) -> not target, whatever else it says
  2. otherwise the title decides, by phrases and acronyms (English and Arabic)  -> target or not
     ("AI" counts only as a standalone word, so "AI-Powered ... Specialist" does not)
  A source's tech category (Wuzzuf "IT/Software Development", Forasna "IT and telecom") is NOT proof:
  "Studio Manager", "Project Coordinator" and graphic designers carry them. The category is only used
  to tell "nothing to judge" (no title and no category) from "judged, not target".

Edit the lists below to change what counts; the extractor re-applies them to every row on its next run.
"""
import re

# Titles with these are never target, even with a tech word in them ("Data Entry Clerk", "Software Sales").
NOT_TARGET_RX = re.compile(
    r"data\s*entry|data\s+collect(or|ion)|\bsales\b|مبيعات|\brecruit(er|ment)\b|talent\s+acquisition"
    r"|\bcall\s*cent(er|re)\b|telesales|\bcashier\b|\bdriver\b"
    r"|data\s*cent(er|re)"                   # data-center facilities roles are infrastructure/ops, not data roles
    r"|business\s+develop(er|ment)|digital\s+marketing|marketing\s+(manager|specialist)|paid\s+ads"
    r"|متسلق"                                 # "tower climber"; full phrases only, so "Marketing Data Analyst" stays target
    r"|content\s+creator|video\s+editor|graphic\s+design|creative\s+designer"   # creative roles (graphic design covers designer)
    r"|مطور\s+[اأإ]عمال",                     # "business developer" in Arabic; "مطور" alone would be a tech role
    re.I)

# Words in a title that mean a data or tech role.
TARGET_RX = re.compile(
    r"\bdata\b|\banalytics?\b|business\s+intelligence|\bbi\b|power\s*bi|tableau|\betl\b|\bsql\b|big\s+data"
    r"|machine\s+learning|\bml\b|(?<![\w-])ai(?![\w-])|deep\s+learning|\bnlp\b|computer\s+vision|\bllm\b"
    r"|software|developer|programmer|\bcoder\b|back[\s-]?end|front[\s-]?end|full[\s-]?stack|web\s+(dev|engineer)"
    r"|mobile\s+(app|engineer)|android|\bios\b|flutter|react|angular|\bnode(\.?js)?\b|\.net\b|\bjava\b|python|php"
    r"|devops|devsecops|\bsre\b|cloud\s+(engineer|architect)|database|\bdba\b"
    r"|cyber\s*security|(information|network|systems?)\s+security|\bsoc\b|identity\s+(and\s+|&\s+)?access"
    r"|test\s+automation|automation\s+tester|software\s+tester|\bsdet\b|automation\s+testing"
    # IT / infrastructure / security
    r"|network\s+(&\s+systems?\s+)?(engineer|administrator|admin|technician|cabling)|(security|soc|penetration)\s+(engineer|tester)|security\s+operations\s+cent(er|re)"   # SOC spelled out
    r"|help\s*desk|technical\s+support|support\s+engineer|computer\s+technician"
    # QA / testing
    r"|\bqa\s+(engineer|analyst|tester|automation|specialist)\b|testing\s+engineer"
    # ERP / enterprise packages
    r"|\bsap\b.*\b(consultant|developer|abap|basis|functional|technical|analyst)\b|oracle|odoo|\berp\b|dynamics\s*365|\bd365\b|crm\s+administrator|as400|\bibmi\b|teamcenter"
    # architects / leads / presales
    r"|solution\s+architect|application\s+(architect|support|security)|technical\s+lead|pre-?sales\s+engineer"
    # lowercase "it" is allowed only in these exact phrases (IT_ROLE_RX handles the uppercase forms)
    r"|(?<![\w-])it\s+(specialist|support|help\s*desk)\b"
    # Arabic (Forasna titles): full phrases only
    r"|مبرمج|برمج[ةه]|مطور\s+برمجيات|دعم\s+فني|(مهندس|فني)\s+شبكات|نظم\s+و?معلومات"
    r"|تكنولوجيا\s+المعلومات|[أا]من\s+المعلومات|(محلل|تحليل)\s+بيانات|قواعد\s+(ال)?بيانات",
    re.I)

# Uppercase "IT" + a role word ("IT Support Specialist"). Case-sensitive so the English word "it" never matches,
# and the role word keeps "IT Internal Auditor" out.
IT_ROLE_RX = re.compile(
    r"(?-i:\bIT)[\s-]+(support|help|specialist|manager|security|engineer|administrator|admin|technician"
    r"|section|wms|head|director|officer|supervisor|assistant|infrastructure|network|systems?)", re.I)


def is_target(title, category=None):
    """True / False, or None when there is nothing to judge (no title and no category)."""
    title = (title or "").strip()
    categories = [c.strip().lower() for c in (category or "").split(";") if c.strip()]
    if not title and not categories:
        return None
    if NOT_TARGET_RX.search(title):
        return False
    return bool(TARGET_RX.search(title) or IT_ROLE_RX.search(title))
