# More job sources (sources_more.py): report, 14 Dec 2026

The owner decided that every grey source is off (`JOB_ELF_UNPUBLISHED_SOURCES=off`). All numbers below are with that switch off. Live output: `/private/tmp/claude-501/s/901058814574/scratchpad/sources-all/live_off.out`.

## 1. Sources added (all free, no key, no sign-up)

| Source | Status | Live count |
|---|---|---|
| **Workable public XML** (workable.com/boards/workable.xml) | ON, refreshed once a day | 172,064 jobs in the feed; 21,728 kept: GB 4,801, US 8,000 (cap), CA 2,584, AU 1,229, IE 414, NZ 219, EU countries up to 500 each |
| **Personio XML** | ON, but no boards registered | the fetcher works; none of the 20 UK names I tried had a board (all 404) |
| **New SmartRecruiters boards** (`data/companies.json`, country gb) | ON | DPD UK 288, Culina 232, Home Instead 500+, City & County Healthcare 500+, BaxterStorey (WSH) 500+, Langham London 25, Initiative Hospitality 20, ICTS 25, EDF 23, Busaba 16, Gousto 7, Motel One 5, MIQ 7, Lewtas 5, A1 Care 2, plus agencies (Hands-On Healthcare, Hospitality & Retail Recruitment, Retail Jobs UK, The Smart List, Help Resourcing, Evolution) 25 each |
| New Ashby / Greenhouse boards | ON | Checkatrade 19, Oliver Agency 40 (23 UK) |
| **New Teamtailor boards** (`sources_more.MORE_TEAMTAILOR_BOARDS`) | ON | Moto 75, The Works 65, Colten Care 42, St George's Nursery 25, Carebrook (Pret franchise) 16, Six Senses London 15, The Hospitality Club 12, Hopscotch Nurseries 11, Bromford Flagship 10, CubicWorks 9, Ashridge Home Care 9, Right at Home Oxford 4, Ashbrook Court 3 |
| **New Pinpoint boards** | ON | Menzies LLP 82, Butlin's 63, dnata 27, Peverel Court Care 13, Together 11, WFS 5, Lovehoney 3, HarperCollins 2 |
| BambooHR (Bluebird Care 4, YMCA 5), Breezy (The Care Bureau 21, Kare 436 US) | **OFF** (grey) | – |
| Careers-page JSON-LD: Boots, Bupa UK, Care UK, Manchester City Council, Belfast City Council, Cardiff University, University of Leicester | **OFF** (grey) | about 2,400 adverts in their sitemaps when tested with the switch on |

**Checked and not added:**
- No open feed: Greggs, Mitie (no longer on SmartRecruiters), Compass, HC-One, Barchester, Costa, Whitbread, IHG, TJX, Iceland, Kier.
- Pinpoint demo boards (fake jobs, not the employer's): Argos, Matalan, Screwfix, Joe & The Juice.
- citizenM: its Pinpoint locations have no country, so non-UK cities would show as UK.
- Many first-word name matches turned out to be other companies.

## 2. Counts, grey sources off (index held in memory, same searches before and after)

| | Before | After |
|---|---|---|
| Jobs in the index | 39,948 | 55,437 (+15,489) |
| UK jobs | 16,994 | 22,292 (+5,298) |

Three boards are not in the "after" totals: Home Instead, City & County Healthcare and BaxterStorey. They timed out during the run because 16 boards were fetched at once. Fetched on their own, they return 500 UK jobs each, which adds about 1,500 more UK jobs. In this run Workable answered 429 because I had already downloaded it three times today, so the "after" numbers use my own download from 20:35 today.

| UK sector (title keywords) | Before | After |
|---|---|---|
| Retail | 105 | 253 |
| Hospitality | 1,446 | 1,686 |
| Care | 2,328 | 2,575 |
| Trades | 1,180 | 2,341 |
| Education | 2,691 | 2,784 |
| Admin | 4,009 | 4,425 |
| Logistics | 117 | 658 |

| 70%+ matches | Before | After |
|---|---|---|
| retail Glasgow | 0 | 2 |
| chef Bristol | 4 | 4 |
| electrician Newcastle | 0 | 2 |
| teacher Belfast | 0 | 0 |
| admin Liverpool | 2 | 2 |
| customer service Sheffield | 2 | 1 |
| care worker Cardiff | 2 | 2 |
| barista Manchester | 0 | 0 |

**Cost:**
- Searches were at most about 3 seconds slower. The slowest was customer service Sheffield, 5.1 → 8.1 seconds.
- Workable takes about 50 seconds a day and adds about 57 MB to peak memory (measured on its own). It adds about 18 MB to the snapshot file.

## 3. source_name and source_url
- Neither existed before. Now every job gets both:
  - when a feed is stored (`sources._store`),
  - when the snapshot is loaded (`sources.load_snapshot`),
  - in live search results (`sources.live_search`).
- `source_url` is the job's page on that site. `source_name` is the site, for example "via Remote OK" becomes "Remote OK", "Greenhouse · Monzo" becomes "Greenhouse" and "City of Seattle (governmentjobs.com)" becomes "governmentjobs.com".
- I checked that Remotive, Remote OK, Jobicy, Himalayas and WWR jobs link to the aggregator's own page.
- **Cards do not show "via {source}" yet** (`cards.py` is not mine).

## 4. How the switch works (`JOB_ELF_UNPUBLISHED_SOURCES`, read once at start-up into `sources_uk.UNPUBLISHED_SOURCES`)
- **When off, these feeds are never registered:**
  - UK: Oracle (M&S, Morrisons, Sainsbury's, Next), Workday (Asda, John Lewis), Amazon (`sources_uk`, unchanged);
  - US: Workday (`sources_us`, unchanged);
  - **NEOGOV / governmentjobs.com** (new: `sources_us.index_tasks`);
  - BambooHR, Breezy and JSON-LD (`sources_more.index_tasks`).
- **New:** `sources.load_snapshot` also skips grey feeds saved earlier (`sources_more.skip_feed`, using `GREY_PREFIXES`). Before this, old M&S, Amazon and similar jobs in `index_cache.json` stayed searchable even with the switch off.
- **Robots.txt:** the JSON-LD crawler reads robots.txt before every crawl and obeys it. If robots.txt answers 401, 403 or a server error, it stays away from the whole site.
- **Terms record:** `sources_more.SOURCE_TERMS` lists a terms or docs URL and the verdict for each source; every URL was checked.
- **Offline tests:** Workable and the crawler also need `sources.network_enabled()`, so offline tests never start the 145 MB download.

## 5. Tests
- `test_smoke.py`: 7/7 OK.
- `tests/test_sources_more2.py`: 22 tests OK. They cover:
  - Workable XML parsing: age, country caps, gzip, the time limit and the 6-hour retry pause;
  - BambooHR, Breezy and Personio parsing;
  - JSON-LD: postcode clean-up, salary written as text, robots.txt obeyed, adverts already read not fetched again;
  - the switch: grey feeds not registered and not loaded from the snapshot;
  - `source_name` and `source_url`.
- `python -m unittest discover -s tests`: 1,303 tests, 5 failures and 14 errors. None are in my files:
  - `test_recruiters`: `data/recruiters.json` is missing.
  - `test_geo`: another builder's work in progress.
  - `test_fix_round5`: fails to import `test_qa_conversations`.
  - `test_sources_us…end_to_end_role_and_city_matching`: fails only in the full run, passes on its own, and fails even with `sources_more.py` removed.
- I changed two existing test assertions to match the NEOGOV decision: `test_round_e.UnpublishedSwitchTest` and `test_sources_us` (switch test plus registration test).

## 6. Files changed
- `sources_more.py` (new)
- `sources.py`: three small edits: register `sources_more`, add `source_name`/`add_source_fields`, skip grey feeds in `load_snapshot`
- `sources_us.py`: NEOGOV behind the switch
- `data/companies.json`: 23 entries added
- `tests/test_sources_more2.py` (new)
- `tests/test_round_e.py`, `tests/test_sources_us.py`

## 7. Integration steps for the lead
1. **Restart the live agent.** Its snapshot already holds Breezy and BambooHR feeds, so it is running an older `sources_more`. After the restart the switch is applied and old grey feeds are no longer loaded. Never run two copies on one seed.
2. **Show "via {source_name}"** on the cards (`cards.py`), linking to `source_url`. Remotive, Remote OK, Jobicy, Himalayas and WWR require this.
3. **Expect a slow first refresh** after the restart: Workable downloads 145 MB (about 50 seconds), then once a day. If Workable answers 429, it waits 6 hours on its own.
4. **Optional:** SmartRecruiters boards are capped at 500 jobs each (`sources.SR_MAX_PAGES_COUNTRY = 5`), and Home Instead, City & County and BaxterStorey hit that cap. Raising it to 8–10 would add more care and hospitality jobs; that change is in `sources.py`.
5. **Optional:** the refresh loop waits for its slowest feed before starting the next one. With the switch off, the slowest is Workable at about 50 seconds once a day, so this is minor.
6. **Look at customer service Sheffield (2 → 1):** new jobs seem to push one strong match out through ranking or the one-job-per-company rule. That is in matcher or agent code, not mine.
