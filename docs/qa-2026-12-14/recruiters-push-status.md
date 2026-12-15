# Recruiters big push: status (paused 2026-12-15)

Nothing is committed. Working tree: /Users/catliu/code/job-elf.

## Done
- Dataset `data/recruiters.json`: 8,401 entries, about 130 agencies (was 2,517 entries, 90 agencies).
  By country: UK about 5,300, US about 2,900, IE/CA/AU/DE about 200.
- Links: `scripts/check_recruiter_links.py` gives **1,837/1,837 OK** (polite UA, max 3 sites at once, cached in
  `data/recruiter_link_cache.json`).
- `evals/recruiter_eval.py` was expanded to 60 places (11 new US cities, more UK towns; Stoke appears as
  "Stoke-on-Trent"), 2,400 checks. Precision **100%**.

| Coverage (>=3 verified agencies per city x role) | Before | After | Target |
|---|---|---|---|
| All places | 47.5% | 81.7% | >=80% |
| 19 main UK cities | 78.3% | 93.7% | >=90% |
| 7 US core cities | 61.4% | 82.1% | >=80% |
| 11 new US cities | 0% | 80.9% | none set |
| UK towns | 45.3% | 80.3% | none set |
| Dublin, Berlin, Toronto, Sydney | 18.8% | 33.1% | none set |

- New fields per entry: `email` (branch or desk inbox only, checked by `recruiters.is_personal_email`), `team_url`,
  `people` [{name, desk, title, profile_url, source_url, checked}] taken only from the agency's own page for that desk
  and office. Mobile numbers are dropped. Nothing comes from LinkedIn.
- The card (`cards.role_recruiters_element`) shows "Ask for: Jane Smith (Retail desk) · ✉ inbox". The chat markdown
  (`extras._ask_for`) links the name to the agency profile page and adds "Meet the team".
- Accuracy:
  - The button names the field part of a desk label ("Financial operations", not "Business"). This fixes ae0460.
  - Desks whose label names the job rank first.
  - Design roles prefer creative or design desks.
  - `recruiters._DESK_NEEDS`: doctor, pharmacist, social worker, nurse and teacher roles only go to desks for that
    profession. This fixes ae0976 (social worker shown a support-worker desk) and ae3369 (teacher shown a childcare desk).
  - Duplicate agency names are merged (for example the three Randstad names).
- Tests: 59 modules, 0 failing (1,567 tests). `tests/test_recruiters.py` covers business inboxes being allowed and
  personal inboxes failing, plus desk accuracy, the new fields and the card line.
- Smoke: the rerun after the last edits passed (exit 0; one Workable feed timed out, which is a network warning).

## What's left
1. **R3** (ANALYSIS.md: ae2927 doctor gets nursing desks, ae0131 pharmacist gets retail desks, ae1207 social worker
   gets a support-worker desk). `_DESK_NEEDS` now filters desks by profession. Still to do:
   - give role_family its own handling for doctor/physician (medical locums), pharmacist (pharmacy) and social worker,
     so a related family never fills in;
   - re-run ae2927, ae0131 and ae1207;
   - add tests.
   Check that pharmacist cannot get a retail "pharmacy" desk.
2. **L1** hardening: geo-builder already fixed this in `extras.role_recruiters`; keep that fix. Optional: make
   `recruiters._country_key` return no country, rather than "uk", when the country is unknown and the city name exists
   in more than one country (London, Cambridge, Portland, Birmingham...).
3. **ae1909** (UX designer, Sheffield): Sheffield has only 2 creative desks, so IT desks fill in. I believe the
   agent_eval check needs widening: GROUP_KW "design" should accept IT/technology desks for UX/UI roles. The team lead
   decides.
4. **Weak places**: Dundee 15%, Swansea 30%, Inverness 30%, Sydney, Berlin, Toronto, Dublin. They need more research
   (briefs in the session scratchpad: BRIEF.md, BRIEF_PUSH.md).
5. Re-run smoke, then the full test loop, after any change.

The build script and research JSON are in the session scratchpad (`build_recruiters.py`, `r/push_*.json`), not in
the repo.
