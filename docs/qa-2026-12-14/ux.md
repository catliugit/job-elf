# Job Elf: UX QA report (buttons and flow)

Tester: qa-ux · 2026-12-14 · in-process (`agent.route_message`), boot copied from `evals/regression/run_regression.py`, writes disabled. No repo files edited.
Scripts and raw data: this folder (`crawl.py`, `typed.py`, `probe*.py`, `crawl.json`, `crawl_results.json`, `typed.json`, `an1.txt`, `an2.txt`, `screenmap.md`).

## Method
- Crawl A: BFS from "hi", tap every button, depth 6. Result: 101 unique screens, 469 taps, 0 crashes, 0 invalid card JSON, 0 taps over 5 s. Queue fully drained. (BFS spends most of its depth on the place screens, so it only reached results for Nurse / Remote.)
- Crawl B: BFS from the UK › Manchester › Data analyst › 0-1 yrs "Last step" screen, depth 4. Result: 196 screens, 1,322 taps, 0 crashes, 0 invalid JSON.
- Typed probes: 22 messages (back, start over, undo, change city, change role, more, hi, gibberish, emoji, URL, help, typos, "actually make it Leeds", "senior", "remote only", "next", "shortlist", "save the first one", "compare 1 and 2"), each typed at 5 points: city step, job step, level step, last step and results. 110 runs (`typed.json`).
- Extra probes: edit place from results, cancel inside an edit, Keep it then "show my jobs", stale buttons.

## What ASI:One cards support (docs v1.0.5, interactive-cards page)
- Kinds: `carousel`, `detail`, `form`, `review`, `custom`. Job Elf uses `custom` (and one `form` that it doesn't currently reach).
- Custom elements: `section`, `group`, `divider`, `accordion`, `text`, `heading`, `image`, `video`, `badge`, `button` (`selection` or `redirect`, `primary`, `bypass_required_validation`), `input` (kinds: text, number, email, **select, checkbox, multiselect**, date, time, phone, plus `multiline`), `list` (rows you can tap), **`choice_grid` (`multi: true`)**, `resource_picker` (multi, web only).
- **Multi-pick is supported**: `choice_grid{multi:true}` or `input{kind:"multiselect"}` or a `checkbox` per job. The submit button sends one JSON object with every input value keyed by `name`, so one "⭐ Save picked" button can carry several job ids.
- **There is no built-in Back or navigation stack**: "Back" is just a button whose selection the agent handles (e.g. `{"action":"back"}`). The docs say nothing about locking cards or replacing them; every step is a new message.
- Limits: payload ≤ 64 KB, depth ≤ 8. No documented cap on how many buttons. Markdown in `text.value` is not documented, so treat it as plain text.
- `input{multiline:true}` could put a real paste box on the "Add your CV" and "Check a job" cards (today they hold only a Cancel button).

## Top 10 UX problems (ranked by judge/user impact)

1. **Typed "change role" / "change city" is read as data.**
   - Repro: at the job step type `change role` → the job is saved as **"change"** and the flow moves to Experience. At the last step → "Got it: **change**" overwrites Data analyst. On results → "Got it: **change** jobs" and the intake restarts. On results, `change city` → "Ha, I'm only good at jobs 🧝". At the city step, `change city` → "Sorry, I don't know **change city** as a place".
   - Should: open the matching edit screen (Job / Place) and keep everything else.
   - Code: `agent.py` `_intake_answer_step` (~2360-2535, `_role_from(a)` accepts any word); results routing before the OFF_TOPIC fallback (`OFF_TOPIC` at 234).
2. **Typing "more" or "next" in the middle of intake throws away the answers.**
   - Repro: hi › UK › Manchester › type `more` → "I don't have your last search any more." and back to Step 1. Same at every intake step.
   - Should: "Let's finish these quick questions first" and keep the current step.
   - Code: `_need_search_reply` (agent.py:325) is used even while `state["intake"]` exists.
3. **The results screen has 19-21 buttons, and "All N good matches" has 65-66 buttons, ~12.4k characters and a 40.9 KB card.**
   - That is far too long for a phone, and close to the 64 KB limit. `results_card` only drops the fold-outs above 60 KB.
   - Each job has 3 buttons, then 6 actions, 3 extras, 3 quick links and 2 tools.
   - Should: 1 Apply button per job (Prep / Not for me inside the "Why" accordion, which already exists, so drop the duplicates), at most 4 actions, and links folded away. Page "All N" in tens.
   - Code: `cards._results_card`, `agent._action_buttons` (1199).
4. **Words typed at the job and experience steps are accepted silently with wrong values.**
   - Job step: `Mancester` → job = "Mancester". `london` at the experience step → level saved as "" and the flow skips ahead. `compare 1 and 2` → level = junior. `actually make it Leeds` / `remote only` at the experience step → skipped to the last step.
   - At the city step, `senior` → "don't know senior as a place" (the level isn't kept). `actually make it Leeds` isn't understood.
   - Should: spot a place or level typed at any step and save it to the right slot; ask again when nothing matches.
   - Code: `_intake_answer_step`.
5. **No "back to my jobs" from side screens.** These replies lose the results card:
   - "↩️ Keep it" (Not for me), "Cancel" (Add CV / Check a job) and "Keep my data" all go to "Still here when you need me", whose buttons are only widen / remote / change place / new search. There is no "⬅️ My jobs".
   - Typing `my jobs` on results → "Ha, I'm only good at jobs".
   - Typing `show my jobs` after Keep → the 66-button "All 17" list instead of the top 3.
   - Should: every side screen gets "⬅️ My jobs" + "🏠 Start over"; Keep and Cancel bring back the last results card.
   - Code: `_keep_reply` (agent.py:5194), action "keep" (5247).
6. **Cancelling inside an edit deletes the whole search.**
   - Repro: results › Change search › 📍 Place › type `cancel` → "OK, cancelled. Send a job and a city…" with the Step 1 buttons. Role and results are gone.
   - Edit screens reached from results (Which job? / How much experience? / Where?) have **no ← Back and no "Keep my search"** (crawl screens 5a6d910ad4, 98f1486fb4, 52d2917eed).
   - Should: Back / cancel returns to the results unchanged.
7. **Dismissing the last good job is a dead end that points to a button that isn't there.**
   - Repro: Manchester data analyst (1 match) › 👎 Not for me › Too senior → "Noted: … try another place, a related job, or **show weaker matches**".
   - The buttons are only All of the UK / Remote only / Change place / New search. There is no weaker-matches button and no undo.
   - The "(say **my preferences** to undo it)" line is inside a card `text` element, so the `**` shows up as literal asterisks (14 screens).
8. **Inconsistent progress counter and labels.**
   - "Step 1 · Place" is shown on 3 different screens (Where / part of world / country). The job is Step 2 or Step 3 and the last step is "Step 4" or "Step 5", depending on the path. There is never an "of N".
   - Labels change between screens: "Show close matches (under 70%)" vs "Show weaker matches (under 70%)"; "Change search" vs "📍 Change place" vs "🔎 New search" vs "🔄 Start over"; "💼 Job" vs "💼 Job title"; "Apply at Clover Health" vs "Apply: Nursing Volunteer Medical"; "⬅️ My jobs" vs "← Back".
   - "Show all employers" (it turns the visa filter off) and "🛂 Visa: off" are unclear.
9. **The results screen can't do a shortlist or multi-pick.**
   - `shortlist` / `save the first one` → "I can't save jobs yet". You can't tick 2 jobs to compare or prep, or several events.
   - The city is only in the title and the Place line. The single-select "more of" chip starts the search on the first tap, so you can't pick 2 values.
   - The cards support `choice_grid{multi}` and checkboxes (see mock-up).
10. **Results claims that hurt trust on screen.** These are flagged for qa-sources and qa-locations, but users see them on the results screen:
    - "⚠️ No live data analyst jobs in Manchester right now… jobs within 50 miles: Shirebrook" (1 job, 46 mi away). Picking 2-4 years instead gives "all of the UK" (17 jobs). Different behaviour for the same city.
    - Jobs aren't sorted by fit (73%, 74%, 70%).
    - A "Remote / anywhere" nurse search shows UK-only links (NHS Professionals) and a Kenya-only remote job.
    - The Data analyst Prep asks "Tell me about a bug or outage… code review" (software-engineer questions).
    - The ⚠️ emoji is used for neutral notes ("Jobs that offer more time with people come first").

### Smaller findings
- After "Yes, delete my data", "Your data is deleted" is the only screen with **0 buttons** (dead end; add "🔎 New search").
- The "Add your CV" and "Check a job" cards are only a title and "Cancel". The instructions are in the narration only, so the card looks empty. Use `input{multiline}`.
- The intake "Which job?" and "Which country?" screens have 9 buttons (8 options + Back). That's OK but over the 8 limit; the "Remote / anywhere" chip inside "Which country? (Europe)" is odd there.
- The "Not for me" reason screen has no Back except "↩️ Keep it" (fine), but Keep leaves the results (see #5).
- The `start over` wording differs: "OK, cancelled. Send a job and a city any time, e.g. *…*" in intake vs "OK, starting fresh 👍" on results.
- "Visa sponsors" on an anywhere/remote search: "No visa sponsors in your Nurse results" (a UK-only idea).
- Emoji-only `🙂👍` on results → "You're welcome!" (fine); in intake it repeats the question (fine).

### Things that already feel good
1. **Tap-only intake with ← Back on every step, and "hi" mid-intake keeps answers** ("👋 Hi again! I've kept your answers so far"). Typos get a "Did you mean Manchester?" button. "data analist" → "Noted: **data analyst** (from analist)".
2. **Robust**: 1,791 taps, 0 crashes, 0 invalid card JSON, every reply < 5 s in-process. Stale intake buttons are caught ("That button was from an earlier question" / "Start a new search for Leeds? … Keep my results").
3. **Job cards are rich and honest**: fit badge (coloured), salary or "Salary not listed", remote eligibility ("🏠 Remote · Only for: Kenya"), posted / closes, a one-line reason, a primary Apply link, and a "Why 73%?" accordion with a per-criterion breakdown and a tip. Change search › Place › London keeps job + level and goes straight to the new results.

## Screen-by-screen critique

| Screen | Buttons | Back / Home | Verdict |
|---|---|---|---|
| Where do you want to work? (Step 1) | 8 (6 flags + Remote + Other) | none (first screen, fine) | Good. Add "Use my last search" when memory has one. |
| Which part of the world? / Which country? | 8-9 | ← Back | OK. Still labelled "Step 1 · Place", so there's no sense of progress. "Remote / anywhere" is repeated inside Europe. |
| Which city? | 7 (5 cities + Any city + Back) | ← Back | Good. Typing "actually make it Leeds" / "change city" fails, and "senior" is not kept. |
| Which job? | 9 | ← Back (missing when opened from Change search) | 8 chips are fine. Any typed word is taken as a job title (Mancester, "change"). |
| How much experience? | 4 | ← Back (missing from Change search) | Any text skips ahead with a guessed level. |
| Last step (optional) | 8 | ← Back | Single-select: one tap starts the search. Typed text → "Paste your CV text here, or tap Show my jobs" (confusing for "senior", "london"). Should be a multi-pick plus a CV box. |
| Results (top 3) | 13-21 | "Change search" only; no Start over, no Back | Too many buttons; the actions repeat inside each "Why" accordion. No shortlist. Not sorted by fit. A ⚠️ banner for neutral notes. |
| All N good matches | up to 66 | — | A wall: 12k characters, 40 KB card. |
| More <role> jobs (4-6 of N) | 21 | Change search | Good paging; same button overload. |
| Weaker matches | 15 | 📍 Change place, 🔎 New search | OK. |
| Interview prep | 3 | ⬅️ My jobs | Good layout. Data analyst questions are software-engineering ones. |
| Not for me (reasons) | 7 | ↩️ Keep it | Good. Keep → "Still here" loses the results. |
| Noted (after the last match is dismissed) | 4 | New search | Text mentions "show weaker matches" but there is no button for it. No undo. |
| Still here when you need me | 4-5 | New search | Missing "⬅️ My jobs". |
| Change your search | 5 | 🔄 Start over (no "Keep as is") | Good summary line ("Now: Data analyst · Manchester (within 50 miles) · 0-1 years"). Add "⬅️ Keep it". |
| Who to contact | 10-17 | ⬅️ My jobs, 🔎 New search | Repeated labels "🏢 Careers page ↗ / Recruiters ↗" ×3 without company names. |
| Events | 5 | none | No ⬅️ My jobs. |
| What I'm using | 7-8 | none | Good transparency. No ⬅️ My jobs. |
| Add your CV / Check a job | 1 (Cancel) | Cancel → "Still here" | The card is nearly empty. Use `input{multiline}` + Submit + ⬅️ My jobs. |
| Delete your data? → Your data is deleted | 2 → **0** | — | **Dead end.** Add 🔎 New search. |

## Mock-up: improved intake screen (custom card)

```
┌──────────────────────────────────────────┐
│ Job Elf · Step 3 of 4 ●●●○               │
│ Data analyst · Manchester  ✏️             │  ← chips of what's already answered, tap to edit
│──────────────────────────────────────────│
│ How much experience do you have?         │
│ [ 0-1 yrs ]  [ 2-4 yrs ]  [ 5+ yrs ]     │
│──────────────────────────────────────────│
│ [ ← Back ]                [ 🏠 Start over ] │
└──────────────────────────────────────────┘

Step 4 of 4 (optional), one card, choice_grid multi + multiline input:
┌──────────────────────────────────────────┐
│ Job Elf · Step 4 of 4 ●●●● (optional)    │
│ What do you want more of? (pick any)     │
│ ☐ Working with people  ☐ Building things │
│ ☐ Stability            ☐ Higher pay      │
│ ☐ Learning             ☐ Flexibility     │
│ Paste CV / LinkedIn (optional)           │
│ ┌──────────────────────────────────────┐ │
│ └──────────────────────────────────────┘ │
│ [ 🚀 Show my jobs ]  (primary)           │
│ [ ← Back ]                [ 🏠 Start over ] │
└──────────────────────────────────────────┘
```
JSON sketch: `{"type":"choice_grid","name":"more_of","multi":true,"layout":"grid","choices":[{"value":"people","label":"Working with people"},…]}`, `{"type":"input","name":"cv","kind":"text","multiline":true,"label":"Paste CV (optional)"}`, button `{"label":"🚀 Show my jobs","primary":true,"action":{"selection":{"action":"intake","step":"cv"},"bypass_required_validation":true}}`.

## Mock-up: improved results screen

```
┌──────────────────────────────────────────────┐
│ Your top 3 · Data analyst · 📍 Manchester    │
│ 0-1 yrs · 17 good matches in the UK · ✏️ Edit │
│──────────────────────────────────────────────│
│ ☐ 1  Data Analyst                     [82% ✅]│
│      Teya · Manchester (2 mi) · £32-38k       │
│      🕒 2 days ago · ⏳ closes 7 Jan           │
│      [ Apply ↗ ]   ▸ Why 82% · Prep · Not for me │
│──────────────────────────────────────────────│
│ ☐ 2  Junior Data Analyst              [76% ✅]│
│      Everway · Remote (UK) · Salary not listed│
│      [ Apply ↗ ]   ▸ Why 76% …                │
│──────────────────────────────────────────────│
│ ☐ 3  Trainee Data Analyst             [72% ✅]│
│      Frasers Group · Shirebrook (46 mi)       │
│      [ Apply ↗ ]   ▸ Why 72% …                │
│──────────────────────────────────────────────│
│ With ticked: [ ⭐ Save ] [ 🎤 Prep ] [ ✍️ Notes ] │
│ [ Next 3 → ]  [ 🏠 Remote only ]              │
│ [ ✏️ Change search ]  [ 🏠 Start over ]        │
│ ▸ More: events · who to contact · my info    │  ← accordion
└──────────────────────────────────────────────┘
```
- The tick boxes are one `choice_grid{name:"picked", multi:true, layout:"list"}` (values = job ids) or an `input{kind:"checkbox"}` per job. "⭐ Save / 🎤 Prep / ✍️ Notes" are buttons whose selection carries `picked` back. Add "⭐ My shortlist (2)" to every card once something is saved.
- At most 1 Apply + 1 accordion per job, ≤ 6 visible buttons in total, and the city always in the header. Sort by fit %. "All N" is paged in tens with "Next 10 →".
- Every non-results screen ends with `[ ⬅️ My jobs ] [ 🏠 Start over ]`.

# Screen map (generalised titles; N = number, <role> = job)

## Where do you want to work?
- [🇬🇧 UK] → Which city?
- [🇺🇸 US] → Which city?
- [🇮🇳 India] → Which city?
- [🇩🇪 Germany] → Which city?
- [🇨🇦 Canada] → Which city?
- [🇦🇺 Australia] → Which city?
- [Remote / anywhere] → Which job? | Your top N <role> jobs anywhere (incl. remote)
- [Other country] → Which part of the world?

## Which city?
- [London] → Which job?
- [Manchester] → Which job?
- [Edinburgh] → Which job?
- [Bristol] → Which job?
- [Birmingham] → Which job?
- [Any city] → Which job?
- [← Back] → Where do you want to work? | Which country?
- [New York] → Which job?
- [San Francisco] → Which job?
- [Austin] → Which job?
- [Seattle] → Which job?
- [Chicago] → Which job?
- [Bangalore] → Which job?
- [Mumbai] → Which job?
- [Delhi] → Which job?
- [Hyderabad] → Which job?
- [Berlin] → Which job?
- [Munich] → Which job?
- [Hamburg] → Which job?
- [Toronto] → Which job?
- [Vancouver] → Which job?
- [Montreal] → Which job?
- [Sydney] → Which job?
- [Melbourne] → Which job?
- [Brisbane] → Which job?
- [Amsterdam] → Which job?
- [Rotterdam] → Which job?
- [Utrecht] → Which job?
- [Paris] → Which job?
- [Lyon] → Which job?
- [Dublin] → Which job?
- [Cork] → Which job?
- [Madrid] → Which job?
- [Barcelona] → Which job?
- [Warsaw] → Which job?
- [Krakow] → Which job?
- [🇸🇬 Singapore] → Which job?
- [Tokyo] → Which job?
- [Osaka] → Which job?
- [Auckland] → Which job?
- [Wellington] → Which job?
- [São Paulo] → Which job?
- [Rio de Janeiro] → Which job?
- [Cape Town] → Which job?
- [Johannesburg] → Which job?
- [Dubai] → Which job?
- [Abu Dhabi] → Which job?

## Which job?
- [Nurse] → How much experience? | Your top N <role> jobs in Manchester
- [Teacher] → How much experience? | Your top N <role> jobs in Manchester
- [Care assistant] → How much experience? | Your top N <role> jobs in Manchester
- [Retail assistant] → How much experience? | Your best match: <role> job in Manchester
- [Chef] → How much experience? | Your best match: <role> job in Manchester
- [Admin assistant] → How much experience? | Your top N <role> jobs in Manchester
- [Data analyst] → How much experience? | Your best match: <role> job near Manchester
- [Software engineer] → How much experience? | Your top N <role> jobs in the UK
- [← Back] → Where do you want to work? | Which city?

## Which part of the world?
- [Europe] → Which country?
- [North America] → Which country?
- [Asia] → Which country?
- [Oceania] → Which country?
- [Latin America] → Which country?
- [Africa] → Which country?
- [Middle East] → Which country?
- [← Back] → Where do you want to work?

## How much experience?
- [0-1 years] → Last step (optional) | Your best match: <role> job near Manchester
- [2-4 years] → Last step (optional) | Your top N <role> jobs in the UK
- [5+ years] → Last step (optional) | Your best match: <role> job near Manchester
- [← Back] → Which job?

## Which country?
- [🇬🇧 United Kingdom] → Which city?
- [🇩🇪 Germany] → Which city?
- [🇳🇱 Netherlands] → Which city?
- [🇫🇷 France] → Which city?
- [🇮🇪 Ireland] → Which city?
- [🇪🇸 Spain] → Which city?
- [🇵🇱 Poland] → Which city?
- [Remote / anywhere] → Which job?
- [← Back] → Which part of the world?
- [🇺🇸 United States] → Which city?
- [🇨🇦 Canada] → Which city?
- [🇲🇽 Mexico] → Which city?
- [🇮🇳 India] → Which city?
- [🇸🇬 Singapore] → Which city?
- [🇯🇵 Japan] → Which city?
- [🇭🇰 Hong Kong] → Which city?
- [🇵🇭 Philippines] → Which city?
- [🇦🇺 Australia] → Which city?
- [🇳🇿 New Zealand] → Which city?
- [🇧🇷 Brazil] → Which city?
- [🇦🇷 Argentina] → Which city?
- [🇨🇴 Colombia] → Which city?
- [🇿🇦 South Africa] → Which city?
- [🇳🇬 Nigeria] → Which city?
- [🇰🇪 Kenya] → Which city?
- [🇪🇬 Egypt] → Which city?
- [🇦🇪 United Arab Emirates] → Which city?
- [🇸🇦 Saudi Arabia] → Which city?
- [🇮🇱 Israel] → Which city?
- [🇶🇦 Qatar] → Which city?

## Last step (optional)
- [Working with people] → Your best match: <role> job near Manchester | Your top N <role> jobs anywhere (incl. remote)
- [Building things] → Your best match: <role> job near Manchester | Your top N <role> jobs anywhere (incl. remote)
- [Stability] → Your best match: <role> job near Manchester | Your top N <role> jobs anywhere (incl. remote)
- [Higher pay] → Your best match: <role> job near Manchester | Your top N <role> jobs anywhere (incl. remote)
- [Learning] → Your best match: <role> job near Manchester | Your top N <role> jobs anywhere (incl. remote)
- [Flexibility] → Your best match: <role> job near Manchester | Your top N <role> jobs anywhere (incl. remote)
- [🚀 Show my jobs] → Your best match: <role> job near Manchester | Your top N <role> jobs anywhere (incl. remote)
- [← Back] → How much experience?

## Your top N <role> jobs anywhere (incl. remote)
- [Apply …] → ↗ external link
- [🎤 Prep me] → Interview prep
- [👎 Not for me] → Not for me
- [Show close matches (under 70%)] → Weaker matches (under N%): <role> jobs anywhere (incl. remote)
- [Change search] → Change your search
- [📝 Add my CV] → Add your CV
- [📅 Events near me] → <role> events online
- [👥 Who to contact] → Who to contact for your top jobs
- [👥 Nurse recruiters] → ↗ external link
- [🏢 NHS Professionals] → ↗ external link
- [📅 Luma: events discover (online)] → ↗ external link
- [⚙️ What I'm using] → What I'm using
- [🔍 Check a job link] → Check a job

## Interview prep
- [Open the ad ↗] → ↗ external link
- [⬅️ My jobs] → Your best match: <role> job near Manchester | Your top N <role> jobs anywhere (incl. remote) | Your top N <role> jobs in the UK
- [🔍 Check a job link] → Check a job

## Not for me
- [Too senior] → Noted | Your N <role> matches
- [Too junior] → Noted | Your N <role> matches
- [Wrong place] → Noted | Your N <role> match | Your N <role> matches
- [Not my field] → Noted | Your N <role> match | Your N <role> matches
- [Pay too low] → Noted | Your N <role> matches
- [Seen it already] → Noted | Your N <role> matches
- [↩️ Keep it] → Still here when you need me

## Weaker matches (under N%): <role> jobs anywhere (incl. remote)
- [Apply …] → ↗ external link
- [🎤 Prep me] → Interview prep
- [👎 Not for me] → Not for me
- [📍 Change place] → Where do you want to work?
- [🔎 New search] → Where do you want to work?
- [📅 Events near me] → <role> events online
- [👥 Who to contact] → Who to contact for your top jobs
- [👥 Nurse recruiters] → ↗ external link
- [🏢 NHS Professionals] → ↗ external link
- [📅 Luma: events discover (online)] → ↗ external link
- [⚙️ What I'm using] → What I'm using
- [🔍 Check a job link] → Check a job

## Change your search
- [💼 Job title] → Which job?
- [📍 Place] → Where do you want to work?
- [📈 Experience] → How much experience?
- [🔄 Start over] → Where do you want to work?
- [🏠 Remote only] → Your top N remote <role> jobs open to the UK

## Add your CV
- [Cancel] → Still here when you need me

## <role> events online
- [Open event ↗] → ↗ external link
- [Luma: events discover (online) ↗] → ↗ external link
- [Meetup: Nurse meetups (online) ↗] → ↗ external link
- [Eventbrite: Nurse events (online) ↗] → ↗ external link
- [⬅️ My jobs] → Your top N <role> jobs anywhere (incl. remote)
- [🔎 New search] → Where do you want to work?

## Who to contact for your top jobs
- [👥 <link> ↗] → ↗ external link
- [🏢 <link> ↗] → ↗ external link
- [Recruiters & talent team ↗] → ↗ external link
- [Ward Managers ↗] → ↗ external link
- [⬅️ My jobs] → Your best match: <role> job near Manchester | Your top N <role> jobs anywhere (incl. remote) | Your top N <role> jobs in the UK
- [🔎 New search] → Where do you want to work?
- [Recruiters ↗] → ↗ external link
- [Heads of Data ↗] → ↗ external link

## What I'm using
- [💼 Job] → Which job?
- [📍 Place] → Where do you want to work?
- [📈 Experience] → How much experience?
- [🛂 Visa sponsors] → No visa sponsors in your <role> results | Your N <role> job at UK visa sponsors
- [📝 Skills / CV] → Add your CV
- [💡 More of…] → More of…
- [🗑️ Forget me] → Delete your data?
- [🏠 Remote only] → Your top N remote <role> jobs open to the UK
- [🛂 Visa: off] → Your best match: <role> job near Manchester
- [🏢 Not remote] → Your best match: <role> job near Manchester

## Check a job
- [Cancel] → Still here when you need me

## Your N <role> matches
- (no outgoing taps explored / none)

## Your N <role> match
- (no outgoing taps explored / none)

## Still here when you need me
- [🔭 All of the UK] → Your top N <role> jobs in the UK
- [🏠 Remote only] → Your top N remote <role> jobs open to the UK
- [📍 Change place] → Where do you want to work?
- [🔎 New search] → Where do you want to work?

## No visa sponsors in your <role> results
- (no outgoing taps explored / none)

## More of…
- [Working with people] → Your best match: <role> job near Manchester
- [Building things] → Your best match: <role> job near Manchester
- [Stability] → Your best match: <role> job near Manchester
- [Higher pay] → Your best match: <role> job near Manchester
- [Learning] → Your best match: <role> job near Manchester
- [Flexibility] → Your best match: <role> job near Manchester
- [Skip] → Your best match: <role> job near Manchester

## Delete your data?
- [🗑️ Yes, delete my data] → Your data is deleted
- [Keep my data] → Still here when you need me

## Your best match: <role> job near Manchester
- [Apply …] → ↗ external link
- [🎤 Prep me] → Interview prep
- [👎 Not for me] → Not for me
- [🔭 All of the UK] → Your top N <role> jobs in the UK
- [🛂 Visa sponsors only] → Your N <role> job at UK visa sponsors
- [🏠 Remote only] → Your top N remote <role> jobs open to the UK
- [Change search] → Change your search
- [📝 Add my CV] → Add your CV
- [📅 Events near me] → <role> events in Manchester
- [👥 Who to contact] → Who to contact for your top jobs
- [👥 Tech recruiters · data] → ↗ external link
- [🏢 Harnham] → ↗ external link
- [📅 AI for Developers] → ↗ external link
- [⚙️ What I'm using] → What I'm using
- [🔍 Check a job link] → Check a job

## Your top N <role> jobs in the UK
- [Apply …] → ↗ external link
- [🎤 Prep me] → Interview prep
- [👎 Not for me] → Not for me
- [See 3 more good matches] → More <role> jobs
- [🏆 All 18 good matches (70%+)] → All N good matches: <role> jobs in the UK
- [🛂 Visa sponsors only] → Your top N of N <role> jobs at UK visa sponsors
- [🏠 Remote only] → Your top N remote <role> jobs open to the UK
- [Change search] → Change your search
- [📅 Events near me] → <role> events in Manchester
- [👥 Who to contact] → Who to contact for your top jobs
- [👥 Tech recruiters · data] → ↗ external link
- [🏢 Harnham] → ↗ external link
- [📅 AI for Developers] → ↗ external link
- [⚙️ What I'm using] → What I'm using
- [🔍 Check a job link] → Check a job

## Your N <role> job at UK visa sponsors
- [Apply …] → ↗ external link
- [🎤 Prep me] → Interview prep
- [👎 Not for me] → Not for me
- [🔭 All of the UK] → Your top N of N <role> jobs at UK visa sponsors
- [Show all employers] → Your best match: <role> job near Manchester
- [🏠 Remote only] → Your top N remote <role> jobs open to the UK
- [Change search] → Change your search
- [📝 Add my CV] → Add your CV
- [📅 Events near me] → <role> events in Manchester
- [👥 Who to contact] → Who to contact for your top jobs
- [👥 Tech recruiters · data] → ↗ external link
- [🏢 Harnham] → ↗ external link
- [📅 AI for Developers] → ↗ external link
- [⚙️ What I'm using] → What I'm using
- [🔍 Check a job link] → Check a job

## Your top N remote <role> jobs open to the UK
- [Apply …] → ↗ external link
- [🎤 Prep me] → Interview prep
- [👎 Not for me] → Not for me
- [See 3 more good matches] → More <role> jobs
- [🏆 All 19 good matches (70%+)] → All N good matches: remote <role> jobs open to the UK
- [Change search] → Change your search
- [📝 Add my CV] → Add your CV
- [📅 Events near me] → <role> events in Manchester
- [👥 Who to contact] → Who to contact for your top jobs
- [👥 Tech recruiters · data] → ↗ external link
- [🏢 Harnham] → ↗ external link
- [📅 AI for Developers] → ↗ external link
- [⚙️ What I'm using] → What I'm using
- [🔍 Check a job link] → Check a job

## <role> events in Manchester
- [Luma: events discover (Manchester) ↗] → ↗ external link
- [Meetup: Data analyst meetups (Manchester ↗] → ↗ external link
- [Eventbrite: Data analyst events (Manches ↗] → ↗ external link
- [⬅️ My jobs] → Your best match: <role> job near Manchester
- [🔎 New search] → Where do you want to work?

## Noted
- [🔭 All of the UK] → Your top N <role> jobs in the UK
- [🏠 Remote only] → Your top N remote <role> jobs open to the UK
- [📍 Change place] → Where do you want to work?
- [🔎 New search] → Where do you want to work?

## More <role> jobs
- [Apply …] → ↗ external link
- [🎤 Prep me] → Interview prep
- [👎 Not for me] → Not for me
- [See 3 more good matches] → More <role> jobs
- [🏆 All 18 good matches (70%+)] → All N good matches: <role> jobs in the UK
- [🛂 Visa sponsors only] → Your top N of N <role> jobs at UK visa sponsors
- [🏠 Remote only] → Your top N remote <role> jobs open to the UK
- [Change search] → Change your search
- [📅 Events near me] → <role> events in Manchester
- [👥 Who to contact] → Who to contact for your top jobs
- [👥 Tech recruiters · data] → ↗ external link
- [🏢 Harnham] → ↗ external link
- [📅 AI for Developers] → ↗ external link
- [⚙️ What I'm using] → What I'm using
- [🔍 Check a job link] → Check a job
- [🏆 All 19 good matches (70%+)] → All N good matches: remote <role> jobs open to the UK
- [📝 Add my CV] → Add your CV

## All N good matches: <role> jobs in the UK
- [Apply …] → ↗ external link
- [🎤 Prep me] → Interview prep
- [👎 Not for me] → Not for me
- [🛂 Visa sponsors only] → Your top N of N <role> jobs at UK visa sponsors
- [🏠 Remote only] → Your top N remote <role> jobs open to the UK
- [Change search] → Change your search
- [📝 Add my CV] → Add your CV
- [📅 Events near me] → <role> events in Manchester
- [👥 Who to contact] → Who to contact for your top jobs
- [👥 Tech recruiters · data] → ↗ external link
- [🏢 Harnham] → ↗ external link
- [📅 AI for Developers] → ↗ external link
- [⚙️ What I'm using] → What I'm using
- [🔍 Check a job link] → Check a job

## Your top N of N <role> jobs at UK visa sponsors
- [Apply …] → ↗ external link
- [🎤 Prep me] → Interview prep
- [👎 Not for me] → Not for me
- [See 3 more good matches] → More <role> jobs
- [🏆 All 6 good matches (70%+)] → All N good matches: <role> jobs in the UK at UK visa sponsors
- [Show all employers] → Your top N <role> jobs in the UK
- [🏠 Remote only] → Your top N remote <role> jobs open to the UK
- [Change search] → Change your search
- [📅 Events near me] → <role> events in Manchester
- [👥 Who to contact] → Who to contact for your top jobs
- [👥 Tech recruiters · data] → ↗ external link
- [🏢 Harnham] → ↗ external link
- [📅 AI for Developers] → ↗ external link
- [⚙️ What I'm using] → What I'm using
- [🔍 Check a job link] → Check a job

## All N good matches: remote <role> jobs open to the UK
- [Apply …] → ↗ external link
- [🎤 Prep me] → Interview prep
- [👎 Not for me] → Not for me
- [Change search] → Change your search
- [📝 Add my CV] → Add your CV
- [📅 Events near me] → <role> events in Manchester
- [👥 Who to contact] → Who to contact for your top jobs
- [👥 Tech recruiters · data] → ↗ external link
- [🏢 Harnham] → ↗ external link
- [📅 AI for Developers] → ↗ external link
- [⚙️ What I'm using] → What I'm using
- [🔍 Check a job link] → Check a job

## All N good matches: <role> jobs in the UK at UK visa sponsors
- (no outgoing taps explored / none)

## Your top N <role> jobs in Manchester
- (no outgoing taps explored / none)

## Your best match: <role> job in Manchester
- (no outgoing taps explored / none)

## Your data is deleted
- (no outgoing taps explored / none)

