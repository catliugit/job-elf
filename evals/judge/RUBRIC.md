# Relevance judging rubric

You are judging what a job-search assistant showed a person. You see only what the person asked and what was shown.
You do not see the assistant's reasoning, scores or the automatic check results. Judge each shown item on its own.

## Input (one JSON object per line in a batch file)
`reply_id`, `type` (jobs | events | recruiters), `ask` (`user_said`: everything the person typed up to this reply, in order;
`place_wanted`, `role_wanted`, `level`: experience asked, or "not stated"; `has_cv`), `items`: list of `{idx, ...}`:
- jobs: `title`, `company`, `location`
- events: `title`, `when`, `where` (when/where can be blank)
- recruiters: `agency_desk_town` (agency, desk or team, town)

The latest thing the person asked wins: if they changed role or place mid-conversation, `place_wanted` and `role_wanted`
already hold the latest values.

## Output (one JSON object per line, same order, one per reply)
```json
{"reply_id": "ae0001:1", "items": [
  {"idx": 0,
   "location_ok":   {"v": "yes", "why": "Leeds is the place asked"},
   "role_relevant": {"v": "no",  "why": "this is a nurse role, the person asked for plumbers"},
   "level_ok":      {"v": "unsure", "why": "title gives no level"}}]}
```
Every field is `v` in `yes | no | unsure` plus a one-line `why`. Judge every item; do not skip any. Use `unsure` when the
evidence on the page cannot settle it. Do not guess from outside knowledge of the company. One exception: `level_ok`
may be `na` (with a why) for events and recruiters, where seniority does not apply.

## Criteria
**location_ok** (yes when the item is somewhere the person could reasonably use it)
- jobs: yes if in `place_wanted`, in a town within about 50 miles of it (UK/US city search), or in the region or country
  named. Remote or "anywhere" roles count as yes only when the location text says remote for the place's country or
  worldwide. A job in another country, or another state or region far away, is no. Same-name towns in other
  countries (Kent WA vs Kent UK, Georgia GA vs Georgia the country) are no.
- events: yes if `where` is in or near the place, or the event is online. Blank `where`: unsure.
- recruiters: yes if the town named is the place or close by, or the desk is a UK-wide or national team for a UK
  search; no if the town is elsewhere.

**role_relevant** (yes when someone asking for `role_wanted` would plausibly want this)
- jobs: yes if the title is that role or a clear synonym or direct neighbour at the same level of work
  ("Care Assistant" for healthcare assistant). No if it is a different profession, or only shares a word
  ("Site Manager" is not "Marketing Manager"; "Engineer" alone is not "Mechanical Engineer"). Unsure when the title is
  too vague to tell.
- events: yes if the topic suits people in that field, or is general professional networking for it. Wrong industry: no.
- recruiters: yes if the agency or desk covers that field (a legal desk for a solicitor). A general agency with no
  desk named: unsure. A different field's desk: no.

**level_ok** (jobs only)
- `level` entry or graduate: no for Senior, Lead, Principal, Head, Director, Staff, Manager-of-people titles; yes for
  junior, trainee, graduate, assistant or plain titles. Senior level asked: no for intern, trainee, junior, graduate.
- `level` "not stated": yes unless the title is extreme for most people (Intern, C-suite), then unsure.
- events and recruiters: `na`.

Keep each `why` to one short line. No other text outside the JSON lines.

## Files
- Batches: `evals/judge/batches/<run>/batch_NNN.jsonl`
- Judge answers: `evals/judge/answers/<run>/batch_NNN.A.jsonl` and `.B.jsonl` (two independent judges, each sees the batch
  file only), adjudicator `.C.jsonl` covering only the disagreement file from `merge.py`.
