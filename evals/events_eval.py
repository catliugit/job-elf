"""Events eval: >= 1,000 city x role checks, offline against recorded feed fixtures (evals/fixtures, recorded by
evals/build_feeds.py). No network unless --links.

Every event Job Elf shows (page 1 + the 'more events' page) must:
  (a) start within the next 7 days (from the fixture recording time) and not have started yet;
  (b) be within 25 miles (40.2 km) of the city, or be clearly online (where == "🌐 Online");
  (c) be relevant to the role: the eval's OWN keyword list for that role (independent of events_live.TOPICS) found in
      the title or description, or a general job-seeker event (jobs fair, hiring event, CV/resume help...);
  (d) have an http(s) link and show a time ('Thu 18 Dec, 6:30pm');
  (e) not repeat (same link or same title) across the two pages.

Usage:  .venv/bin/python evals/events_eval.py [--verbose] [--links]
  --links  also opens every distinct shown link once (robots.txt checked, 1 request/second) and counts 2xx/3xx.
Coverage: % of city x role checks with >= 1 / >= 3 passing events, overall and UK-only.
Exit code 1 when the event pass rate is below 99%.
"""
from __future__ import annotations

import datetime as dt
import gzip
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from collections import Counter
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("JOB_ELF_EVENTS_GREY", "off")
import events_feeds  # noqa: E402
import events_live  # noqa: E402
import events_sources  # noqa: E402

FIX = os.path.join(ROOT, "evals", "fixtures")
MILES_25_KM = 40.2

UK_CITIES = {"London", "Manchester", "Birmingham", "Leeds", "Glasgow", "Edinburgh", "Bristol", "Liverpool",
             "Newcastle", "Sheffield", "Cardiff", "Belfast", "Nottingham", "Cambridge", "Oxford", "Brighton"}
CITIES = ["London", "Brighton", "Manchester", "Birmingham", "Leeds", "Glasgow", "Edinburgh", "Bristol", "Liverpool",
          "Newcastle", "Sheffield", "Cardiff", "Belfast", "Nottingham", "Cambridge", "Oxford", "Dublin",
          "New York", "San Francisco", "Seattle", "Austin", "Chicago", "Boston", "Los Angeles", "Washington",
          "Denver", "Atlanta", "Philadelphia", "Portland", "Miami", "San Jose", "Dallas", "Houston"]

# The eval's own relevance words per role (deliberately separate from events_live.TOPICS)
TECH = r"software|developers?|engineer(?:s|ing)?|coding|programming|\bai\b|artificial intelligence|machine learning|" \
       r"\bml\b|llms?|cloud|devops|cyber|security|hackathon|open source|python|javascript|web|apps?\b|tech|data|api|" \
       r"cod(?:e|ers?|ing)\b|codex|copilot"
ROLES: dict[str, str] = {
    "staff nurse": r"nurs\w*|nhs|clinical|hospital|patients?|health\s?care|medical|midwi\w*|mental health|psychiatr\w*",
    "healthcare assistant": r"health\s?care|nurs\w*|nhs|clinical|hospital|patients?|care|mental health|psychiatr\w*",
    "care assistant": r"care|carers?|dementia|support workers?|nursing homes?|health\s?care",
    "doctor": r"doctors?|medical|medicine|clinical|physicians?|nhs|hospital|health\s?care|gps?\b",
    "pharmacist": r"pharmac\w*|medicines?|clinical|health\s?care|nhs",
    "primary teacher": r"teach\w*|schools?|education\w*|classroom|pupils?|curriculum|tutor\w*",
    "teaching assistant": r"teach\w*|schools?|education\w*|classroom|pupils?|tutor\w*",
    "lecturer": r"teach\w*|lectur\w*|education\w*|academic|universit\w*|higher education",
    "electrician": r"electric\w*|construction|trades?|apprentice\w*|engineering|building|renewable|solar|ieee|power",
    "plumber": r"plumb\w*|heating|construction|trades?|apprentice\w*|building|gas",
    "construction manager": r"construction|building|site|built environment|property|infrastructure|engineering",
    "architect": r"architect\w*|design|building|construction|urban|riba",
    "chef": r"chefs?|culinary|kitchen|cook\w*|food|hospitality|restaurant|catering",
    "barista": r"barista|coffee|cafe|hospitality|food|restaurant",
    "hotel receptionist": r"hotel|hospitality|reception|tourism|front of house",
    "retail assistant": r"retail|shop\w*|store|customer|merchandis\w*",
    "warehouse operative": r"warehouse|logistics|supply chain|distribution|forklift",
    "delivery driver": r"driv\w*|delivery|logistics|transport",
    "software engineer": TECH,
    "data analyst": r"data|analytics?|analysts?|sql|python|\bai\b|machine learning|statistic\w*|dashboards?|\bbi\b|tech",
    "data scientist": r"data|machine learning|\bai\b|\bml\b|statistic\w*|python|llms?|science|analytics",
    "ux designer": r"\bux\b|\bui\b|design\w*|user research|usability|product|figma|accessibility",
    "graphic designer": r"design\w*|graphic|creative|illustrat\w*|brand\w*|art|visual|typograph\w*",
    "product manager": r"product|\bpm\b|roadmap|tech|startups?|software|\bai\b|\bux\b",
    "accountant": r"account\w*|financ\w*|audit|tax|fintech|bookkeep\w*|banking",
    "financial analyst": r"financ\w*|fintech|invest\w*|banking|analyst|markets?|accounting",
    "marketing executive": r"marketing|brand\w*|content|social media|seo|advertising|growth|digital|comms|pr\b",
    "sales executive": r"sales|selling|business development|revenue|b2b|customers?|growth",
    "hr advisor": r"\bhr\b|human resources|people|talent|recruit\w*|workplace|employ\w*",
    "recruiter": r"recruit\w*|talent|hiring|\bhr\b|careers?|jobs?",
    "solicitor": r"\blaw\b|legal|solicitors?|lawyers?|attorneys?|counsel|compliance|justice",
    "paralegal": r"\blaw\b|legal|paralegal|lawyers?|attorneys?|compliance",
    "office administrator": r"admin\w*|office|operations|business support|assistants?",
    "customer service advisor": r"customer|service|call cent\w*|support|retail|hospitality",
}
GENERAL_JOBS = (r"jobs? fairs?|careers? fairs?|hiring (?:events?|fairs?|days?)|recruitment (?:events?|days?|fairs?)|"
                r"job ?seekers?|job search|resumes?|\bcv\b|cover letters?|interview(?:ing)? skills|employment|"
                r"workforce|apprenticeships?|career (?:development|services|clinic|coaching|advice)|careers? events?|"
                r"networking for jobs|employability|career chang\w*|career moves?|career advanc\w*|"
                r"interview(?:ing)? (?:tips|prep\w*|practice)|linkedin profile")
_TIME_RE = re.compile(r"\b\d{1,2}(?::\d{2})?(?:am|pm)\b")


def _key(url: str) -> str:
    return re.sub(r"\d{4}-\d{2}-\d{2}", "D", url)


def load_fixtures() -> tuple[dict[str, str], dict[str, dict], dt.datetime]:
    cat = events_sources.load_catalogue()
    bodies: dict[str, str] = {}
    rows_by_url: dict[str, dict] = {}
    verified = {f.get("verified") for f in cat.get("feeds") or []} - {None}
    rec_day = dt.date.fromisoformat(sorted(verified)[0]) if verified else dt.date.today()
    for f in cat.get("feeds") or []:
        path = os.path.join(FIX, f"{f['id']}.gz")
        if not os.path.exists(path):
            continue
        with gzip.open(path, "rt", encoding="utf-8") as fh:
            body = fh.read()
        bodies[_key(events_feeds.feed_url(f, rec_day))] = body
        for r in events_feeds.parse_feed(f, body):
            rows_by_url.setdefault(r["url"], r)
    for name in sorted(os.listdir(FIX)):
        if name.startswith("get-into-teaching-"):
            with gzip.open(os.path.join(FIX, name), "rt", encoding="utf-8") as fh:
                head, _, body = fh.read().partition("\n")
            bodies[_key(json.loads(head)["url"])] = body
    rec = cat.get("feeds_verified_at")
    now = dt.datetime.fromisoformat(rec) if rec else dt.datetime.combine(rec_day, dt.time(12), dt.timezone.utc)
    return bodies, rows_by_url, now


def _serve(bodies: dict[str, str]):
    def get(url: str, accept: str = "*/*", **_kw) -> str:
        if url.endswith("/robots.txt"):
            return ""  # robots.txt was checked when the fixtures were recorded
        body = bodies.get(_key(url))
        if body is None:
            raise urllib.error.HTTPError(url, 404, "no fixture", {}, None)
        return body
    return get


def _norm(t: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(t or "").lower()).strip()


def check_event(e: dict, role: str, city: str, now: dt.datetime, raw: dict | None, seen: set[str]) -> list[str]:
    fails = []
    try:
        start = dt.datetime.fromisoformat(e["start"])
    except (KeyError, ValueError):
        return ["a:no-start"]
    if start.tzinfo is not None:
        if not (now <= start <= now + dt.timedelta(days=7)):
            fails.append("a:outside-7-days")
    elif not (now.date() <= start.date() <= (now + dt.timedelta(days=7)).date()):
        fails.append("a:outside-7-days")
    online = bool(e.get("online")) and e.get("where") in ("Online", "🌐 Online")
    if not online:
        km = e.get("km")
        named = _norm(city) in _norm(f"{e.get('city')} {e.get('venue')}")
        if not ((km is not None and km <= MILES_25_KM) or (km is None and named)):
            fails.append(f"b:too-far({km})")
    text = f"{e.get('title')} {e.get('text') or (raw or {}).get('text', '')}"
    if not (re.search(rf"\b(?:{ROLES[role]})", text, re.I) or re.search(rf"\b(?:{GENERAL_JOBS})", text, re.I)):
        fails.append("c:not-relevant")
    if not re.match(r"^https?://[^/\s]+\.[^/\s]+", str(e.get("url") or "")):
        fails.append("d:bad-link")
    if not _TIME_RE.search(str(e.get("when") or "")):
        fails.append("d:no-time")
    for k in (str(e.get("url")), "t:" + _norm(e.get("title"))):
        if k in seen:
            fails.append("e:repeat")
            break
    seen.update({str(e.get("url")), "t:" + _norm(e.get("title"))})
    return fails


def run(verbose: bool = False) -> dict:
    bodies, rows_by_url, now = load_fixtures()
    events_live.clear_cache()
    events_feeds.clear_robots()
    checks = events = passed = checks_ok = covered = covered3 = 0
    uk = {"checks": 0, "c1": 0, "c3": 0}
    reasons: Counter = Counter()
    sources: Counter = Counter()
    titles: Counter = Counter()
    shown_links: set[str] = set()
    failures = []
    with mock.patch.object(events_live, "_http_get", _serve(bodies)), \
            mock.patch.dict(events_live.HOST_GAP_SECONDS, {}, clear=True):
        for city in CITIES:
            for role in ROLES:
                checks += 1
                first = events_live.find_events(role, city, now=now, budget=30)
                second = events_live.more_events(role, city, first["events"], now=now, budget=30) \
                    if first["more"] else {"events": []}
                shown = first["events"] + second["events"]
                covered += bool(shown)
                seen: set[str] = set()
                all_ok = True
                good = 0
                for e in shown:
                    events += 1
                    sources[e["source"]] += 1
                    titles[(e["title"][:70], e["source"], e.get("where") == events_live.ONLINE_LABEL)] += 1
                    shown_links.add(e["url"])
                    fails = check_event(e, role, city, now, rows_by_url.get(e["url"]), seen)
                    if fails:
                        all_ok = False
                        reasons.update(f.split("(")[0] for f in fails)
                        failures.append((city, role, e["title"], e.get("where"), e.get("when"), fails))
                    else:
                        passed += 1
                        good += 1
                covered = covered - bool(shown) + (good >= 1)
                covered3 += good >= 3
                if city in UK_CITIES:
                    uk["checks"] += 1
                    uk["c1"] += good >= 1
                    uk["c3"] += good >= 3
                checks_ok += all_ok
                if verbose and shown:
                    print(f"{city} / {role}: " + " | ".join(f"{e['when']} {e['title'][:50]} ({e['source']})"
                                                         for e in shown))
    pct = lambda a, b: round(100 * a / b, 1) if b else 0.0  # noqa: E731
    out = {"checks": checks, "checks_all_pass": checks_ok, "checks_with_events": covered,
           "coverage_1plus_pct": pct(covered, checks), "coverage_3plus_pct": pct(covered3, checks),
           "uk_coverage_1plus_pct": pct(uk["c1"], uk["checks"]), "uk_coverage_3plus_pct": pct(uk["c3"], uk["checks"]), "events_shown": events,
           "events_pass": passed, "event_pass_rate": round(100 * passed / events, 2) if events else 100.0,
           "check_pass_rate": round(100 * checks_ok / checks, 2), "fail_reasons": dict(reasons),
           "sources": dict(sources), "distinct_events": len(titles),
           "max_event_share_pct": pct(max(titles.values(), default=0), checks),
           "top5_share_of_shown_pct": pct(sum(n for _, n in titles.most_common(5)), events),
           "top_titles": [f"{n} x {t} ({src}{', online' if on else ''})" for (t, src, on), n in titles.most_common(12)], "feeds_in_catalogue": len(events_sources.load_catalogue().get("feeds") or []),
           "links": sorted(shown_links), "failures": failures, "recorded_at": now.isoformat()}
    return out


def check_links(links: list[str]) -> Counter:
    res: Counter = Counter()
    for u in links:
        try:
            if not events_feeds.robots_allowed(u, lambda x: urllib.request.urlopen(urllib.request.Request(
                    x, headers={"User-Agent": events_feeds.USER_AGENT}), timeout=6).read(200000).decode("utf-8", "replace")):
                res["robots-skip"] += 1
                continue
            req = urllib.request.Request(u, headers={"User-Agent": events_feeds.USER_AGENT})
            with urllib.request.urlopen(req, timeout=8) as r:
                res["ok" if r.status < 400 else f"http{r.status}"] += 1
        except urllib.error.HTTPError as exc:
            res[f"http{exc.code}"] += 1
        except Exception as exc:  # noqa: BLE001
            res[type(exc).__name__] += 1
        time.sleep(1.0)
    return res


def main() -> None:
    out = run(verbose="--verbose" in sys.argv)
    for f in out["failures"][:40]:
        print("FAIL", f)
    summary = {k: v for k, v in out.items() if k not in ("links", "failures")}
    print(json.dumps(summary, indent=1))
    if "--links" in sys.argv:
        print("links:", dict(check_links(out["links"])))
    sys.exit(0 if out["event_pass_rate"] >= 99.0 else 1)


if __name__ == "__main__":
    main()
