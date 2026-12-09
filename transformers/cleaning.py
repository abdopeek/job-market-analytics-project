"""Source-specific cleanup of title and location, applied when a posting is saved into `jobs`.

raw_jobs keeps the text exactly as scraped; only the extracted `jobs` rows get the clean values.
"""
import re

_SPACES = re.compile(r"\s+")
# Title cleaning only strips a trailing "(...)" that is a tech-stack or format list, e.g.
# "(Node.js / TypeScript / React)", "(Image & Video)". When unsure the text is KEPT (keeping loses nothing).
# Dash suffixes are never stripped.
_TRAILING_GROUP = re.compile(r"\s*\(([^()]*)\)\s*$")
_ITEM_SPLIT = re.compile(r"\s*[/,&|–]\s*|\s+(?:and|or)\s+", re.I)
_WORDS = re.compile(r"[a-z0-9.#+]+")
# a list naming seniority or level describes the role, so it stays
_SENIORITY = {"senior", "junior", "mid", "lead", "entry", "intern", "level", "principal", "staff", "head",
              "sr", "jr"}
# technology / format words with no ".x", "#" or "x+" to give them away (short on purpose)
_TECH = {"react", "angular", "vue", "java", "python", "php", "flutter", "django", "laravel", "sql",
         "postgresql", "nestjs", "typescript", "javascript", "aws", "azure", "sap", "oracle", "teamcenter",
         "opcenter", "odoo", "image", "audio"}   # not "video"/"motion": they also name content roles
# ".net", "node.js", "c#", "c++" look like tech; digits alone do not ("3D Designer", "B2+", "6th of October")
_TECH_SHAPE = re.compile(r"\.[a-z]|#|[a-z]\+")
# The old aggressive cleaning (dash and any parenthesis) lives on only for duplicate matching.
_TITLE_SPLIT = re.compile(r"\s+-\s*|\s*-\s+")
_TRAILING_PARENS = re.compile(r"\s*\([^)]*\)\s*$")
_UNCLOSED_PAREN = re.compile(r"\s*\([^)]*$")   # the split can cut "(a - b)" in half


def _is_tech_list(inside):
    items = [i.strip().lower() for i in _ITEM_SPLIT.split(inside) if i.strip()]
    words = [w for item in items for w in _WORDS.findall(item)]
    if not words or any(w in _SENIORITY for w in words):
        return False
    return any(w in _TECH or _TECH_SHAPE.search(w) for w in words)


def _strip_tech_list(title):
    m = _TRAILING_GROUP.search(title)
    return title[:m.start()] if m and _is_tech_list(m.group(1)) else title


# Arabic governorate names -> the English spelling Wuzzuf and CIB use.
GOVERNORATES_AR = {
    "القاهرة": "cairo", "الجيزة": "giza", "الاسكندرية": "alexandria", "الإسكندرية": "alexandria",
    "القليوبية": "qalubia", "الشرقية": "sharqia", "الغربية": "gharbia", "الدقهلية": "dakahlia",
    "المنوفية": "monufya", "البحيرة": "beheira", "كفر الشيخ": "kafr el sheikh", "دمياط": "damietta",
    "بورسعيد": "port said", "الاسماعيلية": "ismailia", "الإسماعيلية": "ismailia", "السويس": "suez",
    "الفيوم": "fayoum", "بني سويف": "beni suef", "بنى سويف": "beni suef", "المنيا": "minya",
    "اسيوط": "assiut", "أسيوط": "assiut", "سوهاج": "sohag", "قنا": "qena", "الاقصر": "luxor",
    "الأقصر": "luxor", "اسوان": "aswan", "أسوان": "aswan", "البحر الاحمر": "red sea",
    "البحر الأحمر": "red sea", "مطروح": "matruh", "جنوب سيناء": "south sinai",
    "شمال سيناء": "north sinai", "الوادي الجديد": "new valley",
}


def _squash(text):
    return _SPACES.sub(" ", text).strip()


def clean_title(title):
    """'Backend Engineer (Node.js / TypeScript)' -> 'Backend Engineer'; anything else is kept."""
    if not title:
        return None
    title = _squash(title)
    return _squash(_strip_tech_list(title)) or title or None     # a title that is only a list stays as it was


def title_for_matching(title):
    """Aggressive title cleanup ONLY for duplicate detection, never stored:
    'TELLER - Tanta Branch' -> 'TELLER'. Same posting on two sites differs in such suffixes."""
    if not title:
        return None
    title = _TITLE_SPLIT.split(_squash(title), maxsplit=1)[0]
    title = _UNCLOSED_PAREN.sub("", _TRAILING_PARENS.sub("", title))
    return _squash(title) or None


def clean_cib_location(location):
    """'Egypt-Giza-SMART VILLAGE BLDG. 1' -> 'Giza' (the governorate); 'Egypt' stays 'Egypt'.
    Several locations ('A; B') are cleaned one by one and de-duplicated."""
    if not location:
        return None
    cleaned = []
    for one in location.split(";"):
        parts = [p.strip() for p in one.split("-") if p.strip()]
        if not parts:
            continue
        name = (parts[1] if len(parts) > 1 else parts[0]).title()
        if name not in cleaned:
            cleaned.append(name)
    return "; ".join(cleaned) or None


def clean_wuzzuf_location(location):
    """'Mohandessin, Giza' -> 'Giza' (the governorate is the last part), same shape as CIB's.
    Several locations ('A, Cairo; B, Giza') are cleaned one by one and de-duplicated."""
    if not location:
        return None
    cleaned = []
    for one in location.split(";"):
        name = _squash(one.split(",")[-1])
        if name and name not in cleaned:
            cleaned.append(name)
    return "; ".join(cleaned) or None


def clean_forasna_location(location):
    """'المهندسين, الجيزة' -> 'Giza': the Arabic governorate (last part) in English, as CIB/Wuzzuf store it.
    An unknown name is kept as scraped. Several locations ('A, B; C, D') are done one by one."""
    if not location:
        return None
    cleaned = []
    for one in location.split(";"):
        gov = _squash(one.split(",")[-1])
        name = GOVERNORATES_AR.get(gov, gov).title() if gov else ""
        if name and name not in cleaned:
            cleaned.append(name)
    return "; ".join(cleaned) or None


def _plain(value):
    return _squash(value) or None if value else None


# source -> (title cleaner, location cleaner). Sources without an entry only get whitespace tidied.
CLEANERS = {
    "cib": (clean_title, clean_cib_location),
    "wuzzuf": (clean_title, clean_wuzzuf_location),
    "forasna": (clean_title, clean_forasna_location),
}


def clean_fields(source, title, location):
    clean_t, clean_l = CLEANERS.get(source, (_plain, _plain))
    return clean_t(title), clean_l(location)
