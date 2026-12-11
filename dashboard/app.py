"""Dashboard over the analytics CSVs: streamlit run dashboard/app.py
It never touches the database; run `python -m analytics.snapshot` to make new CSVs."""
import sys
from pathlib import Path

import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # so `dashboard` imports work under streamlit
from dashboard.data import OUTPUT, list_months, load_month

st.set_page_config(page_title="Egypt IT job market", layout="wide")

months = list_months()
if months:
    month = st.sidebar.selectbox("Month", months)  # newest first, so the default is the latest
    data = load_month(OUTPUT, month)
else:
    month = "latest export"
    data = load_month(OUTPUT)

roles, skills, entry, companies = data["roles"], data["skills"], data["entry"], data["companies"]

st.title("Egypt IT and data job market")
st.caption(f"{month} | {int(roles['postings'].sum())} postings")

# 1. Role families
st.header("1. Role families")
st.bar_chart(roles, x="role_family", y="postings", horizontal=True, sort="-postings")   # biggest first, not A-Z
st.dataframe(roles[["rank", "role_family", "postings", "share_pct"]], hide_index=True)

# 2. Skills per family
st.header("2. Top skills per role family")
family = st.selectbox("Role family", roles["role_family"])
total = int(roles.loc[roles["role_family"] == family, "postings"].iloc[0])
if total < 10:
    st.caption(f"Only {total} postings in this family: skills with 1-2 postings are noise, not findings.")
fam_skills = skills[skills["role_family"] == family]
if fam_skills.empty:
    st.write("No skill reached the minimum of 3 postings.")
else:
    st.bar_chart(fam_skills, x="skill", y="postings", horizontal=True, sort="-postings")
    st.dataframe(fam_skills[["rank", "skill", "postings", "share_of_family_pct"]], hide_index=True)

# 3. Entry level
st.header("3. Entry-level share by field")
st.caption("Entry level = minimum 0-1 years. Postings with no stated experience count as unknown, not entry.")
st.caption("Fields with few postings (see total_postings) give unstable percentages.")
st.bar_chart(entry, x="field", y="entry_share_pct", horizontal=True, sort="-entry_share_pct")
st.dataframe(entry, hide_index=True)
st.metric("Postings with unknown experience", int(entry["unknown_experience"].sum()))

# 4. Companies
st.header("4. Companies hiring")
# The hidden-employer row has no rank; keep it out of the ranking and show it on its own.
ranked = companies[companies["rank"].notna()].head(15)
hidden = companies[companies["rank"].isna()]
st.bar_chart(ranked, x="company", y="postings", horizontal=True, sort="-postings")
st.dataframe(ranked, hide_index=True)
st.metric("Postings with a hidden employer (not ranked)", int(hidden["postings"].sum()))

st.divider()
st.caption("Limits: only CIB, Wuzzuf and Forasna are collected, and only IT/data roles. "
           "The numbers describe these boards, not the whole market.")
