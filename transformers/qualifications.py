
import re

DERIVED_VERSION = "q2"   # q2: ranges without a unit, seniority parentheses, soft phrases judged per clause


# Arabic-Indic and Persian digits -> ASCII digits
_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")

_NUMBER_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "twelve": 12, "fifteen": 15, "twenty": 20,
}
# only convert a number word when it is clearly part of a years expression
_WORD_RX = re.compile(
    r"\b(" + "|".join(_NUMBER_WORDS) + r")\b(?=\s*(?:\+|-|–|to\b|or\b|years?\b|yrs?\b))"
)


def normalise(text):
    t = text.translate(_DIGITS).lower().replace("’", "'")
    t = _WORD_RX.sub(lambda m: str(_NUMBER_WORDS[m.group(1)]), t)
    return re.sub(r"\s+", " ", t).strip()


# ───────────────────────── years of experience ─────────────────────────

_UNIT = r"(?:(?:years?|yrs?)(?![a-z])|سنوات|سنة|سنه|سنين|أعوام|اعوام|عام)"
_NUM = r"(\d{1,2})(?:\.\d+)?"
_SEP = r"(?:-|–|—|to|or|and|إلى|الى|أو|او|و)"

_RANGE = re.compile(rf"(?<![\d.]){_NUM}(?!\d)\s*{_SEP}\s*{_NUM}(?!\d)\s*\)?\s*\+?\s*{_UNIT}")
# a range with no unit, followed within a few words by "experience":
#   "from 0- 3 of experience", "minimum 4 - 6 for underwriters of lending experience"
_RANGE_EXP = re.compile(
    rf"(?<![\d.]){_NUM}(?!\d)\s*{_SEP}\s*{_NUM}(?!\d)(?=(?:\s+[a-z]+){{0,5}}\s+experience\b)")
# "(5-8 for the senior)": a second, seniority-specific requirement; the main requirement is outside it
_SENIOR_PAREN = re.compile(r"\([^()]*\d[^()]*\b(?:for|senior|lead|manager)\b[^()]*\)")
_PLUS = re.compile(rf"(?<![\d.]){_NUM}(?!\d)\s*\+\s*{_UNIT}")
_SINGLE = re.compile(rf"(?<![\d.]){_NUM}(?!\d)\s*\)?\s*{_UNIT}")

_UPPER_BOUND = re.compile(r"(?:up\s+to|less\s+than|under|maximum(?:\s+of)?|max\.?|(?:not|no)\s+more\s+than)\s*$")

_AGE = re.compile(r"\byears?\s+old\b|\bages?\b|\baged\b")
_FRESH = re.compile(
    r"fresh(?:ly)?\s+grad|recent\s+grad|no\s+(?:previous\s+|prior\s+)?experience"
    r"|entry[\s-]*level|حديث\w*\s+التخرج|بدون\s+خبرة"
)
MAX_SANE_YEARS = 40


def _years_in(text):
    """All (min, max) pairs found in one normalised line. max is None unless a range was given."""
    found = []
    text = _SENIOR_PAREN.sub(" ", text)
    for rx, is_range in ((_RANGE, True), (_RANGE_EXP, True), (_PLUS, False), (_SINGLE, False)):
        def take(m, is_range=is_range):
            lo = int(m.group(1))
            if is_range:
                found.append((lo, int(m.group(2))))
            elif _UPPER_BOUND.search(m.string[:m.start()]):
                found.append((0, lo))
            else:
                found.append((lo, None))
            return " " * len(m.group(0))          # blank it so later patterns don't re-match it
        text = rx.sub(take, text)
    return found



LEVELS = ["high_school", "diploma", "bachelor", "master", "phd"]   # low -> high

_EDU = {
    "phd": r"\bph\.?\s?d\b|\bdoctorate\b|\bdoctoral\b|دكتوراه",
    "master": r"\bmaster'?s?\b(?!\s+(?:data|plan|schedule))|\bm\.?sc\b|\bmba\b|\bm\.?eng\b|ماجستير",
    "bachelor": (r"\bbachelor'?s?\b|\bb\.?sc\b|\bb\.a\b|\bb\.?eng\b|\bundergraduate\b"
                 r"|university\s+degree|college\s+degree|بكالوريوس|بكالوريس|ليسانس"),
    "diploma": r"\bdiploma\b|technical\s+institute|vocational|دبلوم",
    "high_school": r"high\s+school|secondary\s+school|\bthanaweya\b|الثانوية",
}
_EDU_RX = {level: re.compile(rx) for level, rx in _EDU.items()}
_BARE_DEGREE = re.compile(r"\bdegree\b")
_SOFT = re.compile(r"\b(?:plus|advantage|asset)\b|ميزة")      # "is a plus" does not set the minimum
# a line can mix a requirement with a soft extra ("Bachelor's degree, MBA and CFA is a plus"),
# so softness is judged per clause, not per line
_CLAUSE_SPLIT = re.compile(r"[,;()]|\.\s")



_CERT_ACRONYMS = ["CFA", "CPA", "ACCA", "CMA", "CIA", "CISA", "CISM", "CISSP", "CEH", "PMP",
                  "PRINCE2", "ITIL", "CCNA", "CCNP", "CFE", "CAMS", "FRM", "CIPD", "SHRM", "CIMA"]
_CERT_RX = re.compile(r"(?<![A-Za-z0-9])(" + "|".join(_CERT_ACRONYMS) + r")(?![A-Za-z0-9])")
_SIX_SIGMA = re.compile(r"six\s+sigma", re.I)



def parse_qualifications(items):
    """items: a list of qualification lines (or one string). Returns the derived fields."""
    if isinstance(items, str):
        items = [items]
    items = [i for i in (items or []) if isinstance(i, str) and i.strip()]
    flags = []

    # years of experience
    pairs = []
    for raw in items:
        t = normalise(raw)
        if _AGE.search(t):
            continue
        for lo, hi in _years_in(t):
            if lo > MAX_SANE_YEARS:
                continue
            if hi is not None and hi < lo:
                lo, hi = hi, lo
                flags.append("range_swapped")
            if hi is not None and hi > MAX_SANE_YEARS:
                hi = None
            pairs.append((lo, hi))

    min_yoe = max(lo for lo, _ in pairs) if pairs else None
    max_candidates = [hi for _, hi in pairs if hi is not None]
    max_yoe = max(max_candidates) if max_candidates else None
    if len({lo for lo, _ in pairs}) > 1:
        flags.append("multiple_yoe_values")
    if max_yoe is not None and min_yoe is not None and max_yoe < min_yoe:
        max_yoe = None
    if min_yoe is None and any(_FRESH.search(normalise(i)) for i in items):
        min_yoe = 0
        flags.append("inferred_fresh_graduate")

    # education: lowest level mentioned is the minimum requirement
    found = set()
    saw_degree = False
    for raw in items:
        for clause in _CLAUSE_SPLIT.split(normalise(raw)):
            if _SOFT.search(clause):
                continue
            for level, rx in _EDU_RX.items():
                if rx.search(clause):
                    found.add(level)
            if _BARE_DEGREE.search(clause):
                saw_degree = True
    education = None
    if found:
        education = min(found, key=LEVELS.index)
    elif saw_degree:
        education = "bachelor"
        flags.append("assumed_bachelor")

    # certifications
    certs = set()
    for raw in items:
        certs.update(_CERT_RX.findall(raw))
        if _SIX_SIGMA.search(raw):
            certs.add("Six Sigma")

    return {
        "min_yoe": min_yoe,
        "max_yoe": max_yoe,
        "education_level": education,
        "certifications": sorted(certs),
        "flags": sorted(set(flags)),
    }