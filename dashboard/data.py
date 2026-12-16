"""Load the analytics CSVs for the dashboard. Pure functions: no Streamlit, no database."""
import re
from pathlib import Path

import pandas as pd

OUTPUT = Path(__file__).resolve().parent.parent / "analytics" / "output"
# dict key -> CSV file name written by analytics.export
FILES = {
    "roles": "01_top_role_families.csv",
    "skills": "02_skills_by_role_family.csv",
    "entry": "03_entry_level_by_field.csv",
    "companies": "04_companies_hiring.csv",
    "overview": "05_overview.csv",
    "top_skills": "06_top_skills.csv",
    "experience": "07_experience_by_field.csv",
    "pairs": "08_skill_pairs.csv",
    "certifications": "09_certifications.csv",
    "locations": "10_locations.csv",
}


def list_months(root=OUTPUT):
    """Snapshot folders named YYYY-MM, newest first."""
    root = Path(root)
    if not root.is_dir():
        return []
    return sorted((p.name for p in root.iterdir() if p.is_dir() and re.fullmatch(r"\d{4}-\d{2}", p.name)),
                  reverse=True)


def load_month(root=OUTPUT, month=None):
    """Return {key: DataFrame}. month=None reads the loose CSVs directly in root (fallback)."""
    folder = Path(root) / month if month else Path(root)
    # utf-8-sig drops the BOM the exporter writes; an empty cell (hidden-employer rank) becomes NaN.
    return {key: pd.read_csv(folder / name, encoding="utf-8-sig") for key, name in FILES.items()}
