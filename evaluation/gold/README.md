# Gold sets

`<source>.json` holds postings whose correct extraction a **human** has checked. They are what
`python -m evaluation score --source <source>` measures accuracy against.

Each record has `expected` (what the extraction should be) and `posting` (the text the model saw).
`python -m evaluation sample` fills `expected` from the pipeline's own output to save typing, so a new record is
a *draft*: it has `"verified": false` and is **never scored** (grading the model against itself would be meaningless).

To verify a record:
1. Read `posting`, then read `expected`.
2. Fix anything wrong in `expected`:
   - `purpose`: the summary paragraph, or `null` if the posting has none
   - `responsibilities`, `qualifications`, `skills`: one string per bullet, copied from the posting
   - `min_yoe` / `max_yoe`: the base requirement (ignore "(5-8 for the senior)" style extras); `null` if not stated
   - `education_level`: `high_school`, `diploma`, `bachelor`, `master`, `phd`, or `null`
3. Set `"verified": true` (use `notes` for anything unusual).

Then: `python -m evaluation score --source cib` for the stored extractions, or add `--rerun` to re-extract the gold
postings with the current prompt (one model call each, nothing saved). Use `--rerun` to compare a new prompt
against the old one before you replace any data.

Matching ignores bullet markers, case and spacing, but the words must match, so copy items from the posting.
A few dozen verified postings per source is enough to see problems; more is better.
