"""The report's headline sentences, worked out from the data so they stay true every month.
Plain Python (no Streamlit, no HTML) so the awkward cases - ties, empty tables, unknown values - are easy to test.
Every function takes rows as a list of dicts, the same rows the page gets."""

WORDS = ["No experience", "One year", "Two years", "Three years", "Four years", "Five years", "Six or more years"]


def leaders(rows, value):
    """All rows that share the highest value (more than one means a tie); [] when nothing is above zero."""
    best = max((r[value] for r in rows), default=0)
    return [r for r in rows if r[value] == best] if best > 0 else []


def skills(rows, place):
    """place: 'across all roles' or 'in <field>'."""
    first = [r["skill"] for r in leaders(rows, "postings")]
    if not first:
        return f"Too few postings to rank skills {place}"
    if len(first) > 2:
        return f"Several skills tie for first {place}"
    if len(first) == 1:
        second = [r["skill"] for r in leaders([r for r in rows if r["skill"] != first[0]], "postings")]
        if len(second) != 1:   # nobody, or a tie for second: naming one of them would be arbitrary
            return f"{first[0]} leads {place}"
        first += second
    return f"{first[0]} and {first[1]} lead {place}"


def years(rows):
    totals = [{"years": y, "postings": sum(r["postings"] for r in rows if r["min_years"] == y)} for y in range(7)]
    top = [WORDS[r["years"]] for r in leaders(totals, "postings")]
    if not top:
        return "No posting says how many years it wants"
    if len(top) > 2:
        return "No single number of years stands out"
    if len(top) == 2:
        return f"{top[0]} and {top[1][0].lower() + top[1][1:]} are the most common asks"
    return f"{top[0]} is the most common ask"


def entry(rows):
    """rows need both shares; they are NULL when one of the two groups has no postings."""
    gaps = [{**r, "gap": r["entry_share_pct"] - r["other_share_pct"]} for r in rows
            if r["entry_share_pct"] is not None and r["other_share_pct"] is not None]
    if not gaps:
        return "Not enough postings to compare entry level with the rest"
    top = leaders(gaps, "gap")
    if not top:
        return "None of the top skills leans towards entry-level jobs"
    if len(top) > 1:
        return "Several skills lean towards entry-level jobs"
    return f"Entry-level jobs ask for {top[0]['skill']} more often than the rest"


def pairs(rows):
    # every pair is in the table twice (A-B and B-A), so compare them as sets
    top = {frozenset((r["skill"], r["other_skill"])) for r in leaders(rows, "postings")}
    if not top:
        return "No two top skills are asked for together"
    if len(top) > 1:
        return "Several skill pairs tie for first"
    a, b = sorted(next(iter(top)))
    return f"{a} and {b} are asked for together most often"


def certifications(rows):
    top = [r["certification"] for r in leaders(rows, "companies")]
    if not top:
        return "No certification stands out"
    if len(top) > 2:
        return "Several certifications tie for first"
    if len(top) == 2:
        return f"{top[0]} and {top[1]} are named by the most employers"
    return f"{top[0]} is named by more employers than any other certification"


def places(rows):
    total = sum(r["postings"] for r in rows)
    known = [r for r in rows if r["location"] != "Not stated"][:2]   # rows arrive biggest first
    if not known:
        return "The postings do not say where the jobs are"
    share = round(100 * sum(r["postings"] for r in known) / total)
    return f"{share}% of the jobs are in {' and '.join(r['location'] for r in known)}"


def companies(rows):
    top = [r["company"] for r in leaders([r for r in rows if r["rank"] is not None], "postings")]
    if not top:
        return "No posting names its employer"
    if len(top) > 2:
        return "Several employers tie for first"
    return f"{top[0]} posts the most tech jobs" if len(top) == 1 else f"{top[0]} and {top[1]} post the most tech jobs"


def build(data):
    """data: {table name: rows}. Returns {section: sentence}; skills has one sentence per field, '' = all roles."""
    by_field = {"": skills(data["top_skills"], "across all roles")}
    for role in data["roles"]:
        name = role["role_family"]
        by_field[name] = skills([r for r in data["skills"] if r["role_family"] == name], f"in {name}")
    return {"skills": by_field, "years": years(data["experience"]), "entry": entry(data["top_skills"]),
            "pairs": pairs(data["pairs"]), "certs": certifications(data["certifications"]),
            "places": places(data["locations"]), "firms": companies(data["companies"])}
