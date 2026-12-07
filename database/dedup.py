"""Mark postings that are the same job as a posting on another source (never deletes anything).

    python -m database.dedup        # recompute dedup_key and cross_source_dup_of for every raw_jobs row

Two rows match when title + company + governorate give the same key and the sources differ.
The earliest-seen row (collected_at, then id) is the original (NULL); later ones point at it.
"""
import re
from collections import defaultdict
from datetime import timedelta

from transformers.cleaning import clean_cib_location, clean_title

# Re-posts: if both rows have a date and they are further apart than this, they are different postings.
MAX_DAYS_APART = 60

# Company names that mean the same employer (compared after lowercasing/stripping punctuation).
COMPANY_ALIASES = {
    "commercial international bank": "cib",
    "commercial international bank egypt": "cib",
    "cib egypt": "cib",
}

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

# Other English spellings (CIB's, mostly) -> Wuzzuf's spelling. Checked against the real data.
GOVERNORATE_SPELLINGS = {
    "monofeya": "monufya", "monufia": "monufya", "qalyubia": "qalubia", "matrouh": "matruh",
    "dakahleya": "dakahlia", "menia": "minya", "behera": "beheira", "demietta": "damietta",
    "sharkia": "sharqia",
}


def _words(text):
    """Lowercase, punctuation -> spaces, collapsed spaces. \w keeps Arabic letters."""
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", text.lower())).strip()


def normalise_company(company):
    name = _words(company or "")
    return COMPANY_ALIASES.get(name, name)


def normalise_location(location):
    """Governorate only, in English lowercase. Uses the first location if there are several."""
    if not location:
        return ""
    first = location.split(";")[0]
    if first.strip().lower().startswith("egypt-"):   # CIB style 'Egypt-Giza-SMART VILLAGE' or 'Egypt-Cairo'
        first = clean_cib_location(first) or ""
    else:                                        # Wuzzuf/Forasna style 'area, governorate'
        first = first.split(",")[-1]
    gov = _words(first)
    gov = GOVERNORATES_AR.get(gov, gov)
    gov = re.sub(r"^el | city$", "", gov)          # 'el qalyubia', 'port said city'
    return GOVERNORATE_SPELLINGS.get(gov, gov)


def make_key(title, company, location):
    """title|company|governorate, or None when title or company is missing (too weak to match on)."""
    t = _words(clean_title(title) or "")
    c = normalise_company(company)
    if not t or not c or c == "confidential":
        return None
    return f"{t}|{c}|{normalise_location(location)}"


def _close_in_time(a, b):
    return a is None or b is None or abs(a - b) <= timedelta(days=MAX_DAYS_APART)


def compute_dedup(conn):
    """(Re)compute dedup_key and cross_source_dup_of for all rows. Does not commit. Returns rows changed."""
    cur = conn.cursor()
    cur.execute("""SELECT id, source, title, company, location, date_posted, dedup_key, cross_source_dup_of
                   FROM raw_jobs ORDER BY collected_at, id""")      # first-seen order
    rows = cur.fetchall()
    keys = {r[0]: make_key(r[2], r[3], r[4]) for r in rows}

    seen = defaultdict(list)          # key -> earlier ORIGINAL rows [(id, source, date)]
    changed = 0
    for id_, source, _t, _c, _l, date, old_key, old_dup in rows:
        key, dup = keys[id_], None
        if key:
            # the earliest earlier original of another source (same-source matches never count)
            dup = next((i for i, s, d in seen[key] if s != source and _close_in_time(date, d)), None)
            if dup is None:               # only originals can be pointed at, so there are no chains
                seen[key].append((id_, source, date))
        if (key, dup) != (old_key, old_dup):
            cur.execute("UPDATE raw_jobs SET dedup_key=%s, cross_source_dup_of=%s WHERE id=%s", (key, dup, id_))
            changed += 1
    return changed


def pair_counts(conn):
    """[(original source, duplicate source, n)] for reporting."""
    cur = conn.cursor()
    cur.execute("""SELECT o.source, d.source, count(*) FROM raw_jobs d JOIN raw_jobs o ON o.id = d.cross_source_dup_of
                   GROUP BY 1, 2 ORDER BY 3 DESC""")
    return cur.fetchall()


if __name__ == "__main__":
    from database.connection import get_connection

    connection = get_connection()
    print("rows changed:", compute_dedup(connection))
    connection.commit()
    print("duplicates (original source, duplicate source, count):", pair_counts(connection))
