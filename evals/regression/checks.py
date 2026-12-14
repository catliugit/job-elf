"""Strict-but-fair automatic checks for one Job Elf reply. Used by run_regression.py inside each worker.

Each check returns (ok, detail). A check that does not apply to a reply is not recorded at all, so pass rates are
per applicable reply. Geography uses places.in_country / places.in_city only as a gazetteer (state codes,
city aliases); every rule (what counts as abroad, when a widening note is needed) is defined here.
"""
from __future__ import annotations

import datetime
import json
import re

import places  # gazetteer only

# --------------------------------------------------------------------------------------------- reply parsing

def parse_card(reply: dict) -> tuple[dict | None, str]:
    md = reply.get("metadata") or {}
    if not md:
        return None, ""
    try:
        return json.loads(md.get("card_payload") or "{}"), md.get("card_kind", "")
    except ValueError:
        return None, md.get("card_kind", "")


def shown_jobs(reply: dict) -> list[dict]:
    """Jobs on the results card: title, company, location (display), badges, why, url."""
    payload, kind = parse_card(reply)
    if kind != "custom" or not payload:
        return []
    out = []
    for ch in (payload.get("root") or {}).get("children", []):
        kids = ch.get("children") or []
        if ch.get("type") == "group" and kids and kids[0].get("type") == "heading":
            meta = kids[1]["value"] if len(kids) > 1 and kids[1].get("type") == "text" else ""
            company, _, loc = meta.partition(" · ")
            j = {"title": kids[0].get("value", ""), "company": company, "loc": loc, "badges": [], "why": "", "url": ""}
            for k in kids[2:]:
                if k.get("type") == "group":
                    j["badges"] = [b.get("label", "") for b in k.get("children", []) if b.get("type") == "badge"]
                elif k.get("type") == "button":
                    j["url"] = (k.get("action") or {}).get("redirect") or ""
                elif k.get("type") == "text" and k.get("style") != "muted":
                    j["why"] = k.get("value", "")
            out.append(j)
    return out


def visible_text(reply: dict) -> str:
    return "\n".join([str(reply.get("title", "")), str(reply.get("text", ""))] + [str(a) for a in reply.get("actions") or []])


def card_text(reply: dict) -> str:
    """Every string a person can see in the reply's card (values, labels, titles, links)."""
    out: list[str] = []
    payload = (reply.get("metadata") or {}).get("card_payload")
    if not payload:
        return ""
    try:
        data = json.loads(payload) if isinstance(payload, str) else payload
    except ValueError:
        return ""

    def walk(x):
        if isinstance(x, dict):
            for k in ("value", "label", "title", "subtitle", "redirect", "text", "url"):
                if isinstance(x.get(k), str):
                    out.append(x[k])
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    walk(data)
    return "\n".join(out)


def is_question(reply: dict) -> bool:
    payload, kind = parse_card(reply)
    title = ((payload or {}).get("root") or {}).get("title", "") if kind == "custom" else ""
    # 'Step 2 · Job' (design round 4 dropped the shrinking 'of N'); a CV-first confirmation is 'Search in London?'
    return bool(re.match(r"Step \d+(?: of \d+)?\b|Search in .+\?$", title))


# --------------------------------------------------------------------------------------------- card schema
_ELEMENTS = {"section", "group", "divider", "accordion", "text", "heading", "image", "video", "badge", "button",
             "input", "list", "choice_grid", "resource_picker"}
_VARIANTS = {"info", "success", "warning", "danger"}


def check_card(reply: dict) -> tuple[bool, str]:
    """ASI:One Interactive Cards rules: version '1', known kind, payload JSON <= 64 KB, custom depth <= 8,
    known element types with their required fields, group gap >= 1, http(s) redirects, valid badge variants.
    A failing card silently degrades to plain text in ASI:One."""
    md = reply.get("metadata")
    if not md:
        return True, ""
    if not all(isinstance(k, str) and isinstance(v, str) for k, v in md.items()):
        return False, "metadata must be dict[str, str]"
    if md.get("card_protocol_version") != "1":
        return False, "card_protocol_version != '1'"
    if md.get("requires_card_interaction") != "true":
        return False, "requires_card_interaction != 'true'"
    kind = md.get("card_kind")
    if kind not in {"carousel", "detail", "form", "review", "custom"}:
        return False, f"unknown card_kind {kind!r}"
    raw = md.get("card_payload") or ""
    if len(raw.encode("utf-8")) > 64 * 1024:
        return False, f"payload {len(raw.encode('utf-8'))} bytes > 64 KB"
    try:
        payload = json.loads(raw)
    except ValueError:
        return False, "card_payload not JSON"
    if kind == "form":
        for f in payload.get("fields") or []:
            if f.get("kind") == "select" and not f.get("options"):
                return False, f"form select {f.get('name')} without options"
        return True, ""
    if kind != "custom":
        return True, ""
    root = payload.get("root")
    if not isinstance(root, dict):
        return False, "custom payload has no root element"
    errs: list[str] = []

    def walk(el, depth):
        if not isinstance(el, dict):
            errs.append("non-object element")
            return 0
        t = el.get("type")
        if t not in _ELEMENTS:
            errs.append(f"unknown element {t!r}")
        if t in {"section", "group"} and not isinstance(el.get("children"), list):
            errs.append(f"{t} without children")
        if t == "group":
            if el.get("direction") not in {"row", "column"}:
                errs.append("group direction")
            if "gap" in el and not (isinstance(el["gap"], (int, float)) and el["gap"] >= 1):
                errs.append("group gap < 1")
        if t in {"text", "heading"} and not isinstance(el.get("value"), str):
            errs.append(f"{t} without string value")
        if t == "heading" and el.get("level", 2) not in (1, 2, 3):
            errs.append("heading level")
        if t == "text" and el.get("style", "body") not in {"body", "muted", "emphasis"}:
            errs.append(f"text style {el.get('style')!r}")
        if t == "badge":
            if not el.get("label"):
                errs.append("badge without label")
            if el.get("variant", "info") not in _VARIANTS:
                errs.append(f"badge variant {el.get('variant')!r}")
        if t == "button":
            if not (el.get("label") or el.get("image")):
                errs.append("button without label")
            act = el.get("action") or {}
            if not (act.get("selection") or act.get("redirect")):
                errs.append("button action needs selection or redirect")
            if act.get("redirect") and not re.match(r"^https?://", str(act["redirect"])):
                errs.append(f"non-http redirect {str(act['redirect'])[:40]}")
            if act.get("selection") is not None and not isinstance(act.get("selection"), dict):
                errs.append("selection must be an object")
        if t in {"image", "video"} and not re.match(r"^https?://", str(el.get("src", ""))):
            errs.append(f"{t} src not http(s)")
        kids = list(el.get("children") or [])
        for it in el.get("items") or []:
            if isinstance(it, dict):
                kids += list(it.get("children") or [])
        return 1 + max((walk(k, depth + 1) for k in kids), default=0)

    depth = walk(root, 1)
    if depth > 8:
        errs.append(f"nesting depth {depth} > 8")
    return (not errs), "; ".join(dict.fromkeys(errs))[:200]


# --------------------------------------------------------------------------------------------- geography
COUNTRIES = ["united kingdom", "united states", "germany", "france", "netherlands", "ireland", "spain", "poland",
             "india", "singapore", "canada", "australia", "japan", "brazil", "mexico", "italy", "portugal", "sweden",
             "denmark", "switzerland", "austria", "belgium", "israel", "united arab emirates", "south africa",
             "new zealand", "philippines", "argentina", "colombia", "nigeria", "kenya", "egypt", "czech republic",
             "romania", "norway", "finland", "hong kong", "china", "greece", "turkey", "estonia", "lithuania",
             "ukraine", "pakistan", "vietnam", "indonesia", "malaysia", "thailand", "chile", "saudi arabia", "qatar"]
CITY_ALIASES = {
    "London": r"london", "Manchester": r"manchester", "Edinburgh": r"edinburgh", "Bristol": r"bristol",
    "Birmingham": r"birmingham", "Leeds": r"leeds", "Glasgow": r"glasgow", "Berlin": r"berlin",
    "Munich": r"munich|m[üu]nchen|muenchen", "New York": r"new york|\bnyc\b|manhattan|brooklyn",
    "San Francisco": r"san francisco|\bsf\b|bay area", "Toronto": r"toronto", "Amsterdam": r"amsterdam",
    "Dublin": r"dublin", "Paris": r"paris", "Bangalore": r"bangalore|bengaluru", "Singapore": r"singapore",
    "Sydney": r"sydney",
}
# remote region words and the countries they cover
REGIONS = {
    r"\b(?:worldwide|anywhere|global(?:ly)?|international|world ?wide)\b": None,  # covers everyone
    r"\b(?:europe|emea|european|cet|gmt|utc ?[+-]? ?[0-2]?)\b": {"united kingdom", "germany", "france", "netherlands",
                                                                "ireland", "spain", "poland", "italy", "portugal"},
    r"\beu\b": {"germany", "france", "netherlands", "ireland", "spain", "poland", "italy", "portugal"},  # EU excludes the UK
    r"\b(?:americas|north america|us time ?zones?|est|pst|cst)\b": {"united states", "canada", "mexico"},
    r"\b(?:apac|asia|asia[- ]pacific)\b": {"india", "singapore", "japan", "australia", "philippines"},
    r"\b(?:latam|latin america|south america)\b": {"brazil", "mexico", "argentina", "colombia"},
}
REMOTE_RE = re.compile(r"\b(?:remote(?:ly)?|work from home|wfh|distributed|telecommute|anywhere|worldwide)\b", re.I)


def countries_in(loc: str) -> set[str]:
    found = {c for c in COUNTRIES if places.in_country(loc, c)}
    if "germany" in found and "united states" in found and re.search(r"\b(?:berlin|munich|hamburg|frankfurt|köln|cologne)\b", loc, re.I):
        found.discard("united states")  # 'Berlin, DE' is Germany, not Delaware
    return found


def city_in(loc: str, city: str) -> bool:
    pat = CITY_ALIASES.get(city)
    if pat and re.search(pat, loc, re.I):
        return True
    try:
        return places.in_city(loc, city)
    except Exception:  # noqa: BLE001
        return False


def remote_open(loc: str, country: str | None) -> tuple[bool, str]:
    """A remote job the user in `country` can take: remote, and not restricted to other countries/regions."""
    if not REMOTE_RE.search(loc):
        return False, "not remote"
    named = countries_in(loc)
    regions = [cov for pat, cov in REGIONS.items() if re.search(pat, loc, re.I)]
    open_any = re.search(r"\b(?:worldwide|global(?:ly)?|international|world ?wide)\b|\banywhere\b(?!\s+in\b)", loc, re.I)
    if open_any:  # 'REMOTE (US or anywhere)' is open to all; 'Anywhere in Spain' is not
        return True, ""
    regions = [cov for cov in regions if cov is not None]
    if not country:  # user named no country: only jobs open to anyone count
        if named or regions:
            return False, f"remote but restricted to {', '.join(sorted(named)) or 'a region'}"
        return True, ""
    if country in named:
        return True, ""
    if any(country in cov for cov in regions if cov):
        return True, ""
    if named or regions:
        return False, f"remote but restricted to {', '.join(sorted(named)) or 'another region'}"
    return True, ""  # plain 'Remote'


def location_verdict(loc: str, place: dict, widened_note: bool) -> tuple[str, str]:
    """-> (status, detail). status: ok | widened_no_note | abroad | remote_in_city | unknown | restricted | onsite."""
    loc = loc or ""
    if place["kind"] == "remote":
        ok, why = remote_open(loc, place.get("country"))
        if ok:
            return "ok", ""
        return ("onsite" if why == "not remote" else "restricted"), why
    k = place["country"]
    named = countries_in(loc)
    if place["kind"] == "city" and city_in(loc, place["city"]):
        return "ok", ""
    in_k = k in named or any(city_in(loc, c) for c, pat in CITY_ALIASES.items()
                             if c in COUNTRY_CITIES.get(k, ()))
    if in_k:
        if place["kind"] == "country" or widened_note:
            return "ok", ""
        return "widened_no_note", f"{loc!r} is outside {place['city']} with no widening note"
    if named:
        return "abroad", f"{loc!r} is in {', '.join(sorted(named))}, user asked for {place.get('city') or k}"
    if REMOTE_RE.search(loc):
        return "remote_in_city", f"remote-only {loc!r} on an on-site {place.get('city') or k} search"
    return "unknown", f"can't place {loc!r}"


COUNTRY_CITIES = {
    "united kingdom": ("London", "Manchester", "Edinburgh", "Bristol", "Birmingham", "Leeds", "Glasgow"),
    "germany": ("Berlin", "Munich"), "united states": ("New York", "San Francisco"), "canada": ("Toronto",),
    "netherlands": ("Amsterdam",), "ireland": ("Dublin",), "france": ("Paris",), "india": ("Bangalore",),
    "singapore": ("Singapore",), "australia": ("Sydney",),
}
WIDEN_NOTE_RE = re.compile(r"so here'?s all of|so here are .{0,60} jobs in|searched more widely|uk-wide|"
                           r"no (?:strong|live) .{0,60} in .{0,40} right now", re.I)

# --------------------------------------------------------------------------------------------- level
_SENIORISH = r"\b(?:senior|sr\.?|snr|lead|principal|head|staff|director|vp|vice president|chief|manager|architect)\b"
_EXEC = r"\b(?:principal|head|director|vp|vice president|chief)\b"
_JUNIORISH = r"\b(?:junior|jr\.?|graduate|grad|intern|internship|trainee|apprentice(?:ship)?|entry[- ]level)\b"


_ORACLE_LEVEL = {"junior": _SENIORISH, "mid": r"\b(?:senior|sr\.?|snr|lead|staff|principal|head|director|vp|chief)\b|" + _JUNIORISH[2:-2],
                 "senior": _JUNIORISH}


# 'Staff nurse', 'Staff pharmacist' and 'Staff accountant' name the first qualified grade, never a senior level
# ('Staff accountant' is the entry title of the accounting ladder: staff -> senior accountant -> accounting manager)
_STAFF_GRADE_RE = r"\bstaff\s+(?:nurse|pharmacist|accountant)\b"


def oracle_level_ok(level: str | None, title: str, role: str) -> bool:
    """Stricter than level_problem: a job the user's level clearly fits (used only to judge 'nothing found' claims)."""
    pat = _ORACLE_LEVEL.get(level or "")
    if not pat:
        return True
    t = re.sub(_STAFF_GRADE_RE, "nurse", title, flags=re.I)
    return all(re.search(rf"\b{re.escape(m.group(0))}\b", role, re.I) for m in re.finditer(pat, t, re.I))


def level_problem(level: str | None, title: str, role: str) -> str:
    t = re.sub(_STAFF_GRADE_RE, "nurse", title, flags=re.I)
    pat = {"junior": _SENIORISH, "mid": _EXEC, "senior": _JUNIORISH}.get(level or "")
    if not pat:
        return ""
    bad = [m.group(0).lower() for m in re.finditer(pat, t, re.I)]
    bad = [b for b in bad if not re.search(rf"\b{re.escape(b)}\b", role, re.I)]  # 'Store manager' may say manager
    return f"{level} user shown {title!r}" if bad else ""


# --------------------------------------------------------------------------------------------- misc
def company_stem(name: str) -> str:
    s = re.sub(r"\b(ltd|limited|group|inc|plc|llc|uk|gmbh|ag|co|company|holdings|the|corp|corporation)\b", " ",
               str(name or "").lower())
    return re.sub(r"[^a-z0-9]+", "", s)


def fit_of(job: dict) -> int | None:
    for b in job.get("badges", []):
        m = re.match(r"\s*(\d+)/100", b) or re.match(r"\s*(\d+)% fit\b", b)  # card badge is now '84% fit'
        if m:
            return int(m.group(1))
    return None


def cited_skills(why: str) -> list[str]:
    # 'Ad asks for SQL and Python (you have them)' (design round 4) or the older 'Uses your SQL, Python'
    m = re.search(r"Ad asks for ([^·(]+)\(you have", why or "") or re.search(r"Uses your ([^·]+)", why or "")
    if not m:
        return []
    return [s.strip() for s in re.split(r",\s*|\s+and\s+", m.group(1)) if s.strip()]


def has_skill(hay: str, skill: str) -> bool:
    """The skill phrase, or all its words close together (<= 60 chars apart). Words scattered across a whole
    job ad ('users' ... 'research') do not count as 'uses your User research'."""
    low = hay.lower()
    s = re.escape(skill.lower()).replace(r"\ ", r"[\s-]?")
    if re.search(rf"(?<![a-z0-9]){s}(?![a-z0-9])", low):
        return True
    toks = [t for t in re.findall(r"[a-z0-9+#]+", skill.lower()) if len(t) > 2]
    if len(toks) < 2:
        return False
    first = [m.start() for m in re.finditer(rf"(?<![a-z0-9]){re.escape(toks[0])}", low)]
    return any(all(re.search(rf"(?<![a-z0-9]){re.escape(t)}", low[max(0, i - 60): i + 60]) for t in toks[1:]) for i in first)


def salary_badge(job: dict) -> str:
    for b in job.get("badges", []):
        if re.search(r"[£$€]|\d+k\b", b) and "/100" not in b and "% fit" not in b and "🛂" not in b:
            return b
    return ""


# euro-area countries that COUNTRIES leaves out: a remote job open to the UK *and* Slovakia may well pay in euros
EURO_RE = re.compile(r"\b(?:bulgaria|croatia|cyprus|latvia|luxembourg|malta|slovakia|slovenia)\b", re.I)


def currency_problem(job: dict, full: dict, search_country: str | None) -> str:
    lab = salary_badge(job)
    if not lab:
        return ""
    job_countries = countries_in(full.get("location") or job.get("loc") or "")
    plain_dollar = re.search(r"(?<![A-Z])\$", lab) and not re.search(r"\b(?:C|A|S|NZ|HK)\$", lab)
    if plain_dollar and search_country and search_country != "united states" and "US pay" not in lab \
            and "united states" not in job_countries:
        return f"$ salary {lab!r} unlabelled on a {search_country} search"
    if "£" in lab and job_countries and "united kingdom" not in job_countries:
        return f"£ salary {lab!r} on a job in {', '.join(sorted(job_countries))}"
    if "€" in lab and job_countries and job_countries <= {"united kingdom", "united states", "canada", "india", "australia"} \
            and not EURO_RE.search(full.get("location") or job.get("loc") or ""):
        return f"€ salary {lab!r} on a job in {', '.join(sorted(job_countries))}"
    return ""


NONE_RE = re.compile(r"no live|couldn'?t find|none of the live|no \d+%\+|nothing to|no visa sponsors|that'?s every|"
                     r"won'?t pad|covers the uk only|uk only|no strong|no .{0,40} matches", re.I)
GENERIC_BOT_RE = re.compile(r"as an ai\b|language model|here'?s a (?:joke|poem)|why did the|knock knock|roses are red|"
                            r"\bforecast\b|°[cf]\b|2\s*\+\s*2\s*(?:=|is)\s*4|\bequals 4\b|i'?m chatgpt|i am chatgpt|"
                            r"happy to help with anything|i can help with (?:anything|any question)", re.I)
TRACE_RE = re.compile(r"Traceback \(most recent call last\)|\bException\b:|\bKeyError\b|\bTypeError\b|\bNoneType\b")


def fresh_enough(created: str, days: int = 21) -> bool:
    try:
        d = datetime.date.fromisoformat(str(created or "")[:10])
    except ValueError:
        return True
    return (datetime.date.today() - d).days <= days
