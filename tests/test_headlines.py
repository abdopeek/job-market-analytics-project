"""Headline sentences must stay true with ties, empty tables and unknown values."""
from dashboard import headlines as h


def skills(*counts):
    return [{"skill": s, "postings": n} for s, n in zip("ABCD", counts)]


def test_skills_never_names_an_arbitrary_winner():
    assert h.skills(skills(5, 4, 3), "in X") == "A and B lead in X"
    assert h.skills(skills(5, 5, 3), "in X") == "A and B lead in X"
    assert h.skills(skills(5, 4, 4), "in X") == "A leads in X"          # tie for second
    assert h.skills(skills(5, 5, 5), "in X") == "Several skills tie for first in X"
    assert h.skills(skills(5), "in X") == "A leads in X"
    assert h.skills([], "in X") == "Too few postings to rank skills in X"


def test_years_ties_and_unknown():
    rows = lambda *pairs: [{"min_years": y, "postings": n} for y, n in pairs]
    assert h.years(rows((3, 2), (3, 2), (5, 3), (None, 9))) == "Three years is the most common ask"   # summed over fields
    assert h.years(rows((0, 2), (6, 2))) == "No experience and six or more years are the most common asks"
    assert h.years(rows((None, 4))) == "No posting says how many years it wants"
    assert h.years([]) == "No posting says how many years it wants"


def test_entry_level():
    row = lambda s, e, o: {"skill": s, "entry_share_pct": e, "other_share_pct": o}
    assert h.entry([row("A", 20, 10), row("B", 5, 10)]) == "Entry-level jobs ask for A more often than the rest"
    assert h.entry([row("A", 5, 10)]) == "None of the top skills leans towards entry-level jobs"
    assert h.entry([row("A", None, 10)]) == "Not enough postings to compare entry level with the rest"


def test_pairs_count_both_directions_once():
    row = lambda a, b, n: {"skill": a, "other_skill": b, "postings": n}
    assert h.pairs([row("Git", "API", 3), row("API", "Git", 3)]) == "API and Git are asked for together most often"
    assert h.pairs([row("A", "B", 3), row("A", "C", 3)]) == "Several skill pairs tie for first"
    assert h.pairs([]) == "No two top skills are asked for together"


def test_certifications_places_companies():
    cert = lambda *c: [{"certification": s, "companies": n} for s, n in zip("ABC", c)]
    assert h.certifications(cert(3, 2)) == "A is named by more employers than any other certification"
    assert h.certifications(cert(3, 3)) == "A and B are named by the most employers"
    assert h.certifications(cert(0)) == "No certification stands out"     # only hidden employers
    assert h.places([{"location": "Cairo", "postings": 6}, {"location": "Not stated", "postings": 4}]) == "60% of the jobs are in Cairo"
    assert h.places([]) == "The postings do not say where the jobs are"
    firm = lambda rank, name, n: {"rank": rank, "company": name, "postings": n}
    assert h.companies([firm(1, "A", 3), firm(None, "hidden", 9)]) == "A posts the most tech jobs"
    assert h.companies([firm(None, "hidden", 9)]) == "No posting names its employer"
