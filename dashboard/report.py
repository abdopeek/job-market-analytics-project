"""Build the report as one HTML file that opens anywhere: python -m dashboard.report [--month YYYY-MM] [--out FILE]
The file holds its own data and font, so it can be sent to someone who has no Python and no database."""
import base64
import json
import sys
from datetime import datetime
from pathlib import Path

from dashboard import headlines
from dashboard.data import OUTPUT, list_months, load_month

HERE = Path(__file__).resolve().parent
DEFAULT_OUT = HERE.parent / "docs" / "index.html"  # GitHub Pages serves the docs/ folder


def display_name(skill):
    """Capital first letter for skills typed in lower case ("firewalls"); dbt really is lower case."""
    return skill[:1].upper() + skill[1:] if skill.islower() and skill != "dbt" else skill


def build_html(data, month=None):
    """Put the CSV tables ({name: DataFrame}) into template.html and return the page as text."""
    label = datetime.strptime(month, "%Y-%m").strftime("%B %Y") if month else "latest export"
    # to_json turns empty cells (NaN) into null, which plain json.dumps would not.
    payload = {key: json.loads(df.to_json(orient="records")) for key, df in data.items()}
    for table, column in [("skills", "skill"), ("top_skills", "skill"), ("pairs", "skill"), ("pairs", "other_skill")]:
        for row in payload[table]:
            row[column] = display_name(row[column])
    payload["headlines"] = headlines.build(payload)
    payload["month"] = label
    # The data was scraped, so a "</script>" inside it must not be able to end the script tag.
    text = json.dumps(payload, ensure_ascii=False).replace("<", "\\u003c")
    font = base64.b64encode((HERE / "fonts" / "Archivo-latin.woff2").read_bytes()).decode()
    page = (HERE / "template.html").read_text(encoding="utf-8")
    return page.replace("__FONT__", font).replace("__DATA__", text)


if __name__ == "__main__":
    args = sys.argv
    months = list_months()
    chosen = args[args.index("--month") + 1] if "--month" in args else (months[0] if months else None)
    out = Path(args[args.index("--out") + 1]) if "--out" in args else DEFAULT_OUT
    out.write_text(build_html(load_month(OUTPUT, chosen), chosen), encoding="utf-8")
    print(f"report for {chosen or 'latest export'} -> {out}")
