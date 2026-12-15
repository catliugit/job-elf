# Events near me: integration notes (14 Dec 2026)

Owner: events-builder. These are the notes for the team lead to integrate. The files listed under "Changes to make" were not touched by events-builder.

## What changed

- **Sources.** Events come only from feeds whose terms clearly allow reading. They are listed in `data/events_sources.json` under `"feeds"`, 143 of them, verified 14 Dec. 129 of those had events in the next 7 days. Each entry records its place, families, URL, `terms_url`, verdict and verified date.
  - Luma official iCal subscriptions: 87 city pages plus 36 community calendars (14 worldwide, 22 single-city).
  - 14 US university calendars on the Localist API.
  - 5 Events Calendar REST feeds (US workforce boards and a tech council).
  - 1 Trumba iCal feed (University of Washington).
  - Get Into Teaching (GOV.UK, Open Government Licence) is also kept on.
- **Off by default.** These run only with `JOB_ELF_EVENTS_GREY=on`. Their search links stay either way.
  - Eventbrite page reading
  - Luma discover API
  - AllEvents
  - dev.events
  - BCS, CIOB, CIM and RIBA HTML listings
- **Luma iCal.** On by default. `JOB_ELF_EVENTS_LUMA_ICS=off` switches it off.
- **Meetup and Google Calendar.** Never read. Meetup is link-only, and Google Calendar's robots.txt is `Disallow: /`.
- **robots.txt.** It is checked for every feed URL and cached for 24h. Hosts that refuse are skipped.
- **Rules for a shown event:**
  - it starts within the next 7 days (`MAX_DAYS_AHEAD=7`);
  - it is within 25 miles (`NEAR_KM=40.2`) or online;
  - it has a start time and an http(s) link;
  - its time is shown in the user's local zone;
  - each series fills at most one slot.
- **Fetching.**
  - All feeds for the place are fetched in parallel within the 6s budget.
  - The thread pool allows 8 at once.
  - Results are cached for 6h.
  - A source that answers 429 or 403 is paused from 15 minutes, doubling up to 6h, and Retry-After is honoured.
  - Worldwide feeds are skipped for places that can't be located.

## `events_live.find_events(role, city, ...)` result

| key | meaning |
|---|---|
| `events` | up to `limit` events, each with `title, start, when ('Thu 18 Dec, 6:30pm'), where ('Venue, City' or 'Online'), venue, city, online, url, source, price_label ('Free', '£5', ''), button_label ('Open: <short title>'), km` |
| `more` | another page exists. Use `more_events(role, city, shown)` |
| `empty_note` | `""` when there are events. Otherwise `"No open event listings near {city} this week yet"` |
| `search_links` | always set: Luma, Meetup and Eventbrite searches for the role and city (from `extras.search_links`) |
| `no_sources` | True when no feed covers this place at all |
| `sources_ok` / `sources_failed` / `extra_failed` | source names. With grey off, `sources_failed` lists feeds that failed |
| `topic` | the role family label |

## Changes to make (cards.py, extras.py, agent.py)

1. **cards.py `events_card`.**
   - Button text: `e["button_label"] + " ↗"`, so each button has its own label.
   - Muted line: `" · ".join(x for x in [e["when"], e["where"], e["price_label"]] if x)`.
2. **extras.py `event_line`.**
   - Use `e["where"]` and append `e["price_label"]`.
   - Pass `exclude=` from `events_reply` down to `find_events`.
3. **agent.py, more events.**
   - Save the shown URLs in `state["events_seen"]`.
   - When `out["more"]` is true, add a "📅 More events" button. It calls `events_live.more_events(role, city, state["events_seen"])`, then appends the new URLs to `events_seen`.
4. **extras.py `events_reply` title.** Show "online" when the city starts with "Remote", so the title no longer says "Remote UK".
5. **agent.py, prefetch.** Call `events_live.prefetch(role, city)` after a job search, so the feeds are already cached and an events tap answers in under 1s.
6. **Empty reply (new).**
   - When `out["events"]` is empty, show `out["empty_note"]` as one line.
   - Follow it with the `out["search_links"]` buttons: Luma, Meetup and Eventbrite for that role and city.
   - Never say "the sites didn't answer" when `no_sources` is True.
7. **.env.** Set `JOB_ELF_LIVE_EVENTS=on` again. Leave `JOB_ELF_EVENTS_GREY` unset, which means off.

## Coverage and precision (offline eval)

`evals/events_eval.py` runs 33 cities × 34 roles = 1,122 checks against the fixtures recorded on 14 Dec. It needs no network unless you pass `--links`.

| | events shown | precision | ≥1 event overall | ≥3 overall | ≥1 UK | ≥3 UK |
|---|---|---|---|---|---|---|
| before UK push | 117 | 100% | 4.7% | 1.2% | 3.1% | 2.2% |
| now | 128 | 100% | 5.0% | 1.2% | 3.1% | 2.2% |
| now, Luma iCal off | 95 | 100% | 2.9% | 1.1% | 2.2% | 2.2% |

**Coverage is thin, mainly in the UK outside London.**
- Across all feeds, the next 7 days hold 29 located events within 25 miles of London, 1 near Manchester, and none near Edinburgh, Bristol, Birmingham or Glasgow. It is also Christmas week.
- UK results are mostly Get Into Teaching, for trainee and teaching-assistant roles in England.
- The owner accepted thin UK results. Meetup iCal will not be used.

**Ruled out for the UK, with reasons:**
- Events Calendar REST on 150 UK domains: one hit, OpenUK, with 1 event.
- Google Calendar: robots.txt disallows everything.
- talks.cam.ac.uk: robots.txt blocks AI agents.
- Oxford talks: 403.
- Open Tech Calendar: closed.
- Scotland, Wales and NI teaching and careers sites: no feeds, or JavaScript-only.
- NHS trusts: no feeds.
- DePaul, Purdue, UNO and IEEE vTools are left out because their TLS chains fail verification. Certificate checks are never disabled.

## Maintenance

- `evals/build_feeds.py` re-verifies every candidate and re-records the fixtures. Run it rarely. It fetches 6 at a time with the `JobElf/1.0` User-Agent and never contacts Eventbrite. `--retry` re-checks only the feeds that failed last time.
- Add a feed by adding it to a list in `build_feeds.py` and re-running. Only add feeds with a clear permission: official iCal, a documented keyless API, or open data. Record the terms URL.

## Tests

- `tests/test_events_feeds.py` (new): parsers, robots, feed selection, default no-grey mode, empty note and search links.
- `tests/test_events_more.py`: its legacy fetch tests run with grey on.
- `tests/test_events_live.py`: `setUpModule` sets `JOB_ELF_EVENTS_GREY=on`. The team lead approved this.
- 129 events-related tests pass: events_feeds, events_more, events_live, chaos, fix_round2, extras, and the fix_round1 words test.
