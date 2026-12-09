"""Pipeline health, measured from the database alone (no hand-labeled answers needed).

This tells you how often extraction succeeds and where it fails. It cannot tell you whether a successful
extraction is *correct*; that is what the gold set and `python -m evaluation score` are for.
"""
import re
from collections import Counter

from transformers.prompts import get_prompt, NoPromptError

ATTEMPTED = ("extracted", "needs_review")

# a posting that talks about years / a degree but gave us no value is a possible parser miss
_YEARS_WORD = re.compile(r"\byears?\b|\byrs?\b|سنوات|سنة|experience|خبرة", re.I)
_DEGREE_WORD = re.compile(r"\bbachelor|\bmaster|\bdiploma|\bdegree\b|\bph\.?d|\bmba\b|بكالوريوس|ماجستير|دبلوم|دكتوراه", re.I)

JOB_FIELDS = ["skills", "min_yoe", "max_yoe", "education_level", "certifications"]


def normalize_problem(problem):
    """'line 5 assigned twice (a and b)' and 'line 9 assigned twice (a and b)' are one kind of failure."""
    problem = re.sub(r"\[[^\]]*\]", "[...]", problem)
    return re.sub(r"\d+(?:\.\d+)?%?", "N", problem)


def _rate(num, den):
    return num / den if den else None


def source_health(cur, source):
    cur.execute("SELECT parse_status, count(*) FROM raw_jobs WHERE source = %s GROUP BY 1", (source,))
    status = dict(cur.fetchall())
    total = sum(status.values())

    cur.execute(
        "SELECT count(*), count(*) FILTER (WHERE duplicate_of IS NOT NULL), "
        "count(*) FILTER (WHERE jsonb_array_length(skills) > 0), "
        "count(min_yoe), count(max_yoe), count(education_level), "
        "count(*) FILTER (WHERE jsonb_array_length(certifications) > 0), "
        "count(*) FILTER (WHERE prompt_version IS DISTINCT FROM %s) "
        "FROM jobs WHERE source = %s", (_current_version(source), source))
    (n_jobs, reused, *filled, stale_prompt) = cur.fetchone()
    coverage = {f: _rate(c, n_jobs) for f, c in zip(JOB_FIELDS, filled)}

    cur.execute("SELECT f.problems FROM extraction_failures f JOIN raw_jobs r ON r.id = f.raw_job_id "
                "WHERE r.source = %s", (source,))
    reasons = Counter(normalize_problem(p) for (problems,) in cur.fetchall() for p in problems)

    # the old qualification lines no longer exist, so look for the words in the posting text itself
    cur.execute("SELECT r.description, j.min_yoe, j.education_level FROM jobs j JOIN raw_jobs r ON r.id = j.raw_job_id "
                "WHERE j.source = %s", (source,))
    years_miss = degree_miss = 0
    for text, min_yoe, education in cur.fetchall():
        years_miss += min_yoe is None and bool(_YEARS_WORD.search(text or ""))
        degree_miss += education is None and bool(_DEGREE_WORD.search(text or ""))

    attempted = sum(status.get(s, 0) for s in ATTEMPTED)
    return {
        "source": source,
        "raw_postings": total,
        "raw_by_status": status,
        "description_found_rate": _rate(total - status.get("partial", 0) - status.get("failed", 0), total),
        "queued": status.get("complete", 0),
        "extraction_success_rate": _rate(status.get("extracted", 0), attempted),
        "needs_review": status.get("needs_review", 0),
        "jobs": n_jobs,
        "reused": reused,
        "llm_extractions": n_jobs - reused,
        "reuse_rate": _rate(reused, n_jobs),
        "field_coverage": coverage,
        "failure_reasons": reasons.most_common(10),
        "stale_prompt_version": stale_prompt,
        "possible_parser_misses": {"years_mentioned_but_min_yoe_null": years_miss,
                                   "degree_mentioned_but_education_null": degree_miss},
    }


def _current_version(source):
    try:
        return get_prompt(source).version
    except NoPromptError:
        return None


def health(conn, source=None):
    cur = conn.cursor()
    if source:
        sources = [source]
    else:
        cur.execute("SELECT DISTINCT source FROM raw_jobs ORDER BY 1")
        sources = [r[0] for r in cur.fetchall()]
    result = {s: source_health(cur, s) for s in sources}
    cur.close()
    return result


def _pct(x):
    return "n/a" if x is None else f"{x:.0%}"


def format_health(report):
    out = []
    for source, h in report.items():
        out.append(f"== {source} ==")
        out.append(f"postings collected     {h['raw_postings']:>5}   description found: {_pct(h['description_found_rate'])}"
                   f"   by status: {dict(sorted(h['raw_by_status'].items()))}")
        out.append(f"extraction success     {_pct(h['extraction_success_rate']):>5}   "
                   f"(extracted vs needs_review; {h['queued']} still queued, {h['needs_review']} need review)")
        out.append(f"jobs                   {h['jobs']:>5}   {h['llm_extractions']} labeled by the model, "
                   f"{h['reused']} reused ({_pct(h['reuse_rate'])}, model calls saved)")
        cov = h["field_coverage"]
        out.append("field coverage         " + "  ".join(f"{f} {_pct(cov[f])}" for f in JOB_FIELDS))
        out.append("  (low coverage can be legitimate: a posting may simply not state it)")
        miss = h["possible_parser_misses"]
        out.append(f"possible parser misses years: {miss['years_mentioned_but_min_yoe_null']}   "
                   f"degree: {miss['degree_mentioned_but_education_null']}   (mentioned in the text, value still empty)")
        if h["stale_prompt_version"]:
            out.append(f"STALE                  {h['stale_prompt_version']} job(s) made with an older prompt")
        if h["failure_reasons"]:
            out.append("top failure reasons")
            out.extend(f"  {n:>3} x {reason}" for reason, n in h["failure_reasons"])
        out.append("")
    return "\n".join(out).rstrip()
