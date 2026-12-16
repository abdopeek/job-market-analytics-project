"""Dashboard over the analytics CSVs: streamlit run dashboard/app.py
Streamlit only adds the month picker and the download button; the page itself is dashboard/template.html.
It never touches the database; run `python -m analytics.snapshot` to make new CSVs."""
import sys
from pathlib import Path

import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # so `dashboard` imports work under streamlit
from dashboard.data import OUTPUT, list_months, load_month
from dashboard.report import build_html

st.set_page_config(page_title="Egypt tech jobs", layout="wide", initial_sidebar_state="collapsed")
# The report has its own margins, so remove Streamlit's (except the height of its top bar).
st.html("<style>.stMainBlockContainer{padding:3.75rem 0 0;max-width:none}</style>")

months = list_months()
month = st.sidebar.selectbox("Month", months) if months else None  # newest first; None = the loose export
page = build_html(load_month(OUTPUT, month), month)
st.sidebar.download_button("Download as one HTML file", page, f"egypt-tech-jobs-{month or 'latest'}.html", "text/html")
st.iframe(page, height="content")
