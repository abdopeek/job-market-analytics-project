"""Score extractions against hand-verified answers. Pure functions: no database, no network.

A record, predicted or expected, is a dict:
  {"purpose": str | None, "responsibilities": [str], "qualifications": [str], "skills": [str],
   "min_yoe": int | None, "max_yoe": int | None, "education_level": str | None}

List fields (and the purpose, treated as a list of at most one item) are compared as sets of normalized
items, giving precision / recall / F1. Years and education are exact-match accuracy.
"""
from database.hashing import normalize_text
from transformers.extractor import strip_marker

LIST_FIELDS = ["purpose", "responsibilities", "qualifications", "skills"]
EXACT_FIELDS = ["min_yoe", "max_yoe", "education_level"]


def norm_item(text):
    """A list bullet compared by its words, not by its marker, case or spacing."""
    return normalize_text(strip_marker(text or ""))


def items_of(record, field):
    value = record.get(field)
    if field == "purpose":
        value = [value] if value else []
    return {n for n in (norm_item(v) for v in (value or [])) if n}


def score_record(pred, gold):
    """Per-field counts for one posting.
    List fields -> {"tp", "fp", "fn", "missing": [...], "extra": [...]}; exact fields -> {"ok", "pred", "gold"}."""
    out = {}
    for field in LIST_FIELDS:
        p, g = items_of(pred, field), items_of(gold, field)
        out[field] = {"tp": len(p & g), "fp": len(p - g), "fn": len(g - p),
                      "missing": sorted(g - p), "extra": sorted(p - g)}
    for field in EXACT_FIELDS:
        out[field] = {"ok": pred.get(field) == gold.get(field), "pred": pred.get(field), "gold": gold.get(field)}
    out["perfect"] = (all(out[f]["fp"] == 0 and out[f]["fn"] == 0 for f in LIST_FIELDS)
                      and all(out[f]["ok"] for f in EXACT_FIELDS))
    return out


def prf(tp, fp, fn):
    """Precision, recall, F1. A field that is empty in both the answer and the prediction scores 1.0."""
    if tp + fp + fn == 0:
        return 1.0, 1.0, 1.0
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return precision, recall, f1


def aggregate(scored):
    """Combine score_record() results: micro-averaged P/R/F1 per list field, accuracy per exact field,
    and the share of postings that are 100% right."""
    n = len(scored)
    report = {"postings": n, "fields": {}, "perfect": sum(1 for s in scored if s["perfect"]),
              "perfect_rate": (sum(1 for s in scored if s["perfect"]) / n) if n else None}
    for field in LIST_FIELDS:
        tp, fp, fn = (sum(s[field][k] for s in scored) for k in ("tp", "fp", "fn"))
        p, r, f = prf(tp, fp, fn)
        report["fields"][field] = {"precision": p, "recall": r, "f1": f, "tp": tp, "fp": fp, "fn": fn}
    for field in EXACT_FIELDS:
        ok = sum(1 for s in scored if s[field]["ok"])
        report["fields"][field] = {"accuracy": (ok / n) if n else None, "correct": ok}
    return report


def format_scores(report):
    if not report["postings"]:
        return "no verified gold postings to score"
    lines = [f"{report['postings']} verified postings, {report['perfect']} fully correct "
             f"({report['perfect_rate']:.0%})", ""]
    lines.append(f"{'field':18} {'precision':>9} {'recall':>8} {'F1':>6}")
    for field in LIST_FIELDS:
        f = report["fields"][field]
        lines.append(f"{field:18} {f['precision']:9.0%} {f['recall']:8.0%} {f['f1']:6.0%}")
    lines.append("")
    lines.append(f"{'field':18} {'accuracy':>9}")
    for field in EXACT_FIELDS:
        f = report["fields"][field]
        lines.append(f"{field:18} {f['accuracy']:9.0%}   ({f['correct']}/{report['postings']})")
    return "\n".join(lines)
