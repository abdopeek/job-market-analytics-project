"""Create/replace the analytics views and refill skill_map: python -m analytics.setup (safe to re-run)."""
import csv
import re
from pathlib import Path

VIEWS_PATH = Path(__file__).with_name("views.sql")
SYNONYMS_PATH = Path(__file__).with_name("skill_synonyms.csv")
EXCLUDE_PATH = Path(__file__).with_name("skill_exclude.csv")
SPOT_CHECK_PATH = Path(__file__).resolve().parent.parent / "docs" / "spot_check_round3_skills.csv"
REVIEW_REASON = "marked not a skill in the accuracy review"
# Same generic word as a reviewed item (plural, hyphen or spacing variant).
SAME_WORD_VARIANTS = ["networks", "network issue", "upgrade", "integration", "test script", "bug report",
                      "project plan", "go live", "end user training"]
ARABIC_MAP_PATH = Path(__file__).resolve().parent.parent / "docs" / "skill_map_ar.csv"
# A tag such as "(generic)" or "(task, not a skill)" marks an entry that must not be counted as a skill.
EXCLUDE_WORDS = ("generic", "language", "task", "domain", "soft")


def clean_variant(text):
    """Lookup form of a skill: lower-case, spaces collapsed (same as views.sql)."""
    return re.sub(r"\s+", " ", text.strip().lower())


def build_exclusions():
    """Write skill_exclude.csv from the reviewed spot check: is_skill=0 and never is_skill=1 anywhere.
    A word marked both ways (e.g. "inventory") depends on context, so it is NOT excluded.
    Re-run with `python -m analytics.setup --build-exclusions` after the marks change."""
    marks = {}  # variant -> set of is_skill values
    with open(SPOT_CHECK_PATH, encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            if r["skill"].strip() and r["is_skill"].strip() in ("0", "1"):
                marks.setdefault(clean_variant(r["skill"]), set()).add(r["is_skill"].strip())
    marked = sorted(v for v, m in marks.items() if m == {"0"})
    rows = [(v, REVIEW_REASON) for v in marked]
    rows += [(v, "same word as a reviewed item") for v in SAME_WORD_VARIANTS if v not in marked]
    with open(EXCLUDE_PATH, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["variant", "reason"])
        w.writerows(rows)
    return len(rows)


def read_map_rows():
    """Return {variant: (canonical, excluded)} from the Arabic map, the English synonyms and the exclusion list."""
    rows = {}
    with open(ARABIC_MAP_PATH, encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            english = r["english"].strip()
            tag = re.search(r"\(([^)]*)\)\s*$", english)
            excluded = bool(tag) and any(w in tag.group(1).lower() for w in EXCLUDE_WORDS)
            # Only strip the tag when it is an exclusion tag; "(MEP)" or "(CCTV)" are part of the name.
            canonical = english[:tag.start()].strip() if excluded else english
            rows[clean_variant(r["arabic"])] = (canonical, excluded)
    with open(SYNONYMS_PATH, encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            rows[clean_variant(r["variant"])] = (r["canonical"].strip(), False)
    # English words marked "not a skill" in the review; loaded last so they win over any earlier entry.
    with open(EXCLUDE_PATH, encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            variant = clean_variant(r["variant"])
            rows[variant] = (variant, True)
    return rows


def apply_views(conn):
    """Run views.sql, refill skill_map (one transaction) and commit."""
    with conn.cursor() as cur:
        cur.execute(VIEWS_PATH.read_text(encoding="utf-8"))
        cur.execute("DELETE FROM skill_map")  # refill instead of append, so re-runs never duplicate
        cur.executemany("INSERT INTO skill_map (variant, canonical, excluded) VALUES (%s, %s, %s)",
                        [(v, c, e) for v, (c, e) in read_map_rows().items()])
    conn.commit()


if __name__ == "__main__":
    import sys

    if "--build-exclusions" in sys.argv:
        print(build_exclusions(), "exclusion rows written to", EXCLUDE_PATH)
        sys.exit()
    from database.connection import get_connection

    connection = get_connection()
    apply_views(connection)
    connection.close()
    print("analytics views applied")
