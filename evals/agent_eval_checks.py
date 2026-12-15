"""Deterministic checks for one Job Elf reply, plus the independent geography the checks stand on.

No product imports. Geography comes from data/geo/*.tsv (GeoNames, read directly) and, when present, the loc-truth answer
key (id -> {locs:[{city,admin1,country}], remote, remote_scope, unknown}) built from all.json. Each check returns
(ok, signature, detail): the signature is the stable root cause used to cluster failures.
"""
from __future__ import annotations

import datetime as dt
import glob
import json
import math
import os
import re
import unicodedata
import urllib.parse
from functools import lru_cache

import agent_eval_data as D

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GEO_DIR = os.path.join(ROOT, "data", "geo")
TRUTH_FILE = os.path.join(ROOT, "evals", "location_truth.json")  # raw location string -> label (preferred answer key)
RECRUITERS_FILE = os.path.join(ROOT, "data", "recruiters.json")  # agency desk/team pages the product may link to
TRUTH_DIRS = [os.environ.get("AGENT_EVAL_TRUTH_DIR", ""), os.path.join(ROOT, "evals", "agent_eval", "loc_truth"),
              "/private/tmp/claude-501/s/901058814574/scratchpad/loc-truth"]
LATENCY_MAX_S = 15.0
MAX_BUTTONS = 12
CITY_RADIUS_MI = 30.0       # 'in <city>' tolerance for metro-area jobs
WIDEN_SLACK_MI = 3.0
EVENT_WINDOW_DAYS = 7


def fold(s: str) -> str:
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", s.lower()).strip()


def haversine_mi(a: tuple[float, float], b: tuple[float, float]) -> float:
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 3958.8 * 2 * math.asin(math.sqrt(h))


# --------------------------------------------------------------------------------------------------- gazetteer
_CITY_ALIAS = {"nyc": "new york city", "new york": "new york city", "sf": "san francisco", "bangalore": "bengaluru",
               "newcastle": "newcastle upon tyne",
               "munchen": "munich", "koln": "cologne", "washington d.c.": "washington", "washington dc": "washington",
               "washington, d.c.": "washington", "la": "los angeles", "st louis": "st. louis", "saint louis": "st. louis",
               "wien": "vienna", "milano": "milan", "bombay": "mumbai", "sao paulo": "sao paulo", "montreal": "montreal"}
_UK_ADMIN = {"england": "ENG", "scotland": "SCT", "wales": "WLS", "northern ireland": "NIR", "eng": "ENG", "sct": "SCT",
             "wls": "WLS", "nir": "NIR"}
_CA_ADMIN = {"ab": "01", "bc": "02", "mb": "03", "nb": "04", "nl": "05", "ns": "07", "on": "08", "pe": "09", "qc": "10",
             "sk": "11", "yt": "12", "nt": "13", "nu": "14", "ontario": "08", "alberta": "01", "quebec": "10",
             "british columbia": "02", "manitoba": "03", "nova scotia": "07", "saskatchewan": "11"}
_AU_ADMIN = {"act": "01", "nsw": "02", "nt": "03", "qld": "04", "sa": "05", "tas": "06", "vic": "07", "wa": "08",
             "new south wales": "02", "victoria": "07", "queensland": "04", "western australia": "08"}


class Geo:
    def __init__(self) -> None:
        self.cities: dict[str, list[tuple]] = {}       # folded name -> [(iso, admin1, lat, lon, pop)]
        self.admin1_name: dict[tuple, str] = {}        # (iso, code) -> folded name
        self.admin1_code: dict[tuple, str] = {}        # (iso, folded name) -> code
        self.country_name: dict[str, str] = {}         # folded name/alias -> iso
        self.country_cont: dict[str, str] = {}         # iso -> continent
        self.outcodes: list[tuple] = []                # (code, lat, lon, nation, county)
        self.outcode_by_code: dict[str, tuple] = {}
        self._load()

    def _rows(self, name):
        with open(os.path.join(GEO_DIR, name), encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("#") or not line.strip():
                    continue
                yield line.rstrip("\n").split("\t")

    def _load(self) -> None:
        for r in self._rows("cities.tsv"):
            try:
                name, iso, a1, a2, lat, lon, pop = r[0], r[1], r[2], r[3], float(r[4]), float(r[5]), int(r[6] or 0)
            except (ValueError, IndexError):
                continue
            self.cities.setdefault(fold(name).replace("-", " "), []).append((iso, a1, lat, lon, pop, a2))
        for r in self._rows("admin1.tsv"):
            iso, code, name = r[0], r[1], r[2]
            self.admin1_name[(iso, code)] = fold(name)
            self.admin1_code[(iso, fold(name))] = code
            for al in (r[3].split("|") if len(r) > 3 and r[3] else []):
                self.admin1_code.setdefault((iso, fold(al)), code)
        for r in self._rows("countries.tsv"):
            iso, name, cont = r[0], r[2], r[3]
            self.country_cont[iso] = cont
            self.country_name[fold(name)] = iso
            for al in (r[5].split("|") if len(r) > 5 and r[5] else []):
                self.country_name.setdefault(fold(al), iso)
        self.country_name.update({"uk": "GB", "usa": "US", "u.s.": "US", "u.s.a.": "US", "america": "US", "england": "GB",
                                  "scotland": "GB", "wales": "GB", "northern ireland": "GB", "great britain": "GB",
                                  "holland": "NL", "uae": "AE", "united states": "US", "united kingdom": "GB", "us": "US", "u.s": "US",
                                  "korea": "KR", "south korea": "KR", "czechia": "CZ", "turkiye": "TR"})
        for r in self._rows("uk_outcodes.tsv"):
            try:
                row = (r[0], float(r[1]), float(r[2]), r[3], r[4] if len(r) > 4 else "")
            except (ValueError, IndexError):
                continue
            self.outcodes.append(row)
            self.outcode_by_code[row[0]] = row

    # --- lookups
    def norm_admin1(self, iso: str, a1: str | None) -> str | None:
        if not a1:
            return None
        k = fold(a1)
        if iso == "GB":
            return _UK_ADMIN.get(k)
        if iso == "CA":
            return _CA_ADMIN.get(k) or (a1 if a1.isdigit() else None)
        if iso == "AU":
            return _AU_ADMIN.get(k) or (a1 if a1.isdigit() else None)
        if iso == "US":
            if len(a1) == 2 and a1.isupper():
                return a1
            return self.admin1_code.get(("US", k))
        return self.admin1_code.get((iso, k)) or a1

    def city(self, name: str, iso: str | None, a1: str | None = None, raw: str | None = None) -> tuple | None:
        """Best (iso, admin1, lat, lon, pop, admin2) for a place name, optionally constrained by country and admin1.
        `raw` is the job's location string: in the UK a county written in it ('Hadleigh, Suffolk') picks the
        same-named town in that county before anything else."""
        k = fold(name).replace("-", " ")
        k = _CITY_ALIAS.get(k, k)
        rows = self.cities.get(k) or []
        if iso:
            rows = [r for r in rows if r[0] == iso]
        if not rows:
            return None
        if raw and iso == "GB":
            toks = {fold(t) for t in re.split(r"[,;()|]", raw)}
            same_county = [r for r in rows if r[5] and fold(r[5]) in toks]
            if same_county:
                rows = same_county
        code = self.norm_admin1(iso, a1) if iso else None
        if code:
            sub = [r for r in rows if r[1] == code]
            if sub:
                rows = sub
        return max(rows, key=lambda r: r[4])

    def nearest_outcode(self, lat: float, lon: float) -> tuple[tuple, float]:
        best, bd = None, 1e9
        for o in self.outcodes:
            d = (o[1] - lat) ** 2 + ((o[2] - lon) * math.cos(math.radians(lat))) ** 2
            if d < bd:
                best, bd = o, d
        return best, haversine_mi((lat, lon), (best[1], best[2]))

    def country_of_text(self, text: str) -> str | None:
        t = fold(text)
        for name in sorted(self.country_name, key=len, reverse=True):
            if len(name) >= 4 and re.search(r"\b" + re.escape(name) + r"\b", t):
                return self.country_name[name]
        return None


@lru_cache(maxsize=1)
def geo() -> Geo:
    return Geo()


# --------------------------------------------------------------------------------------------------- answer key
@lru_cache(maxsize=1)
def truth_labels() -> tuple[dict, str]:
    """raw location string -> label dict. Returns ({}, 'none') when the key is not there yet (fallback parser used)."""
    if os.path.isfile(TRUTH_FILE):
        try:
            with open(TRUTH_FILE, encoding="utf-8") as fh:
                labs = json.load(fh)
            return labs, f"{TRUTH_FILE} ({len(labs)} strings)"
        except (OSError, ValueError):
            pass
    for d in TRUTH_DIRS:
        if not d or not os.path.isfile(os.path.join(d, "all.json")):
            continue
        files = sorted(glob.glob(os.path.join(d, "labels_*.json")))
        if not files:
            continue
        with open(os.path.join(d, "all.json"), encoding="utf-8") as fh:
            id2loc = {x["id"]: x["loc"] for x in json.load(fh)}
        out: dict[str, dict] = {}
        for f in files:
            try:
                with open(f, encoding="utf-8") as fh:
                    for lab in json.load(fh):
                        loc = id2loc.get(lab.get("id"))
                        if loc is not None:
                            out[loc] = lab
            except (OSError, ValueError):
                continue
        return out, f"{d} ({len(files)} label files, {len(out)} strings)"
    return {}, "none"


_REMOTE_RE = re.compile(r"\bremote\b|work from home|\bwfh\b|anywhere|distributed|telecommut|home[- ]?based", re.I)
_US_CODES = {"AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "DC", "FL", "GA", "HI", "ID", "IL", "IN", "IA", "KS", "KY", "LA",
             "ME", "MD", "MA", "MI", "MN", "MS", "MO", "MT", "NE", "NV", "NH", "NJ", "NM", "NY", "NC", "ND", "OH", "OK",
             "OR", "PA", "RI", "SC", "SD", "TN", "TX", "UT", "VT", "VA", "WA", "WV", "WI", "WY"}
_UK_FULL_PC = re.compile(r"\b([A-Z]{1,2}\d[A-Z\d]?)\s*\d[A-Z]{2}\b", re.I)
_UK_PC = re.compile(r"\b([A-Z]{1,2}\d[A-Z\d]?)\s*\d[A-Z]{2}\b|\b([A-Z]{1,2}\d[A-Z\d]?)\b(?=,|$)")


def fallback_label(raw: str) -> dict:
    """Own tiny location parser, used only when a string is not in the answer key."""
    g = geo()
    s = str(raw or "")
    remote = bool(_REMOTE_RE.search(s))
    locs = []
    for part in re.split(r"[;|]| / | or ", s):
        toks = [t.strip() for t in part.split(",") if t.strip()]
        if not toks:
            continue
        iso = None
        a1 = None
        for t in toks[1:] + toks[:1]:
            tt = t.strip()
            if tt.upper() in _US_CODES and len(tt) == 2:
                a1, iso = tt.upper(), iso or "US"
            c = g.country_name.get(fold(tt))
            if c:
                iso = c
            if fold(tt) in _UK_ADMIN:
                iso, a1 = "GB", tt
        pc = _UK_PC.search(part)
        if pc and not iso:
            iso = "GB"
        head = re.sub(r"\(.*?\)|\bremote\b|\bhybrid\b|\bon-?site\b", "", toks[0], flags=re.I).strip()
        if head and fold(head) not in g.country_name and g.city(head, iso):
            locs.append({"city": head, "admin1": a1, "country": iso or g.city(head, None)[0] if g.city(head, None) else None})
        elif iso:
            locs.append({"city": None, "admin1": a1, "country": iso})
    return {"locs": locs, "remote": remote, "remote_scope": None, "unknown": not locs and not remote,
            "confidence": "fallback", "note": "fallback"}


def label_for(raw: str) -> dict:
    labs, _ = truth_labels()
    lab = labs.get(raw) or fallback_label(raw)
    return {**lab, "locs": [{**l, "_raw": raw} for l in lab.get("locs") or []]}


# --------------------------------------------------------------------------------------------------- reply parsing
def _payload(reply: dict) -> dict | None:
    md = reply.get("metadata") or {}
    try:
        return json.loads(md.get("card_payload") or "null")
    except (ValueError, TypeError):
        return None


def walk(node):
    if isinstance(node, dict):
        yield node
        for v in node.values():
            yield from walk(v)
    elif isinstance(node, list):
        for v in node:
            yield from walk(v)


def card_text(reply: dict) -> str:
    out = []
    p = _payload(reply)
    for el in walk(p) if p else []:
        for k in ("value", "label", "title", "text"):
            if isinstance(el.get(k), str):
                out.append(el[k])
        a = el.get("action")
        if isinstance(a, dict) and isinstance(a.get("redirect"), str):
            out.append(a["redirect"])
    return "\n".join(out)


def reply_text(reply: dict) -> str:
    return "\n".join([str(reply.get("title", "")), str(reply.get("text", ""))] + [str(a) for a in reply.get("actions") or []])


def buttons(reply: dict) -> list[dict]:
    p = _payload(reply)
    out = []
    for el in walk(p) if p else []:
        if el.get("type") == "button":
            a = el.get("action") or {}
            out.append({"label": str(el.get("label") or ""), "redirect": a.get("redirect"), "selection": a.get("selection")})
    return out


def shown_jobs(reply: dict) -> list[dict]:
    """Job groups on a results card: heading + 'Company · location' text + '% fit' badge + Apply link."""
    p = _payload(reply)
    out = []
    for el in walk(p) if p else []:
        if el.get("type") != "group":
            continue
        kids = el.get("children") or []
        if len(kids) < 2 or kids[0].get("type") != "heading" or kids[1].get("type") != "text":
            continue
        badges = [b.get("label", "") for k in kids if k.get("type") == "group" for b in k.get("children", []) if b.get("type") == "badge"]
        if not any("% fit" in b for b in badges):
            continue
        company, _, loc = str(kids[1].get("value", "")).partition(" · ")
        why = " ".join(str(k.get("value", "")) for k in kids[2:] if k.get("type") == "text" and k.get("style") != "muted")
        url = next(((k.get("action") or {}).get("redirect") for k in kids if k.get("type") == "button" and (k.get("action") or {}).get("redirect")), "")
        out.append({"title": str(kids[0].get("value", "")), "company": company, "loc": loc, "badges": badges, "why": why, "url": url or ""})
    return out


def shown_events(reply: dict) -> list[dict]:
    p = _payload(reply)
    out = []
    for el in walk(p) if p else []:
        if el.get("type") != "group":
            continue
        kids = el.get("children") or []
        if len(kids) >= 2 and kids[0].get("type") == "heading" and kids[0].get("level") == 3 and kids[1].get("type") == "text" \
                and any(k.get("type") == "button" and "event" in str(k.get("label", "")).lower() for k in kids):
            meta = str(kids[1].get("value", ""))
            parts = [x.strip() for x in meta.split(" · ")]
            src = next((b.get("label") for k in kids if k.get("type") == "group" for b in k.get("children", []) if b.get("type") == "badge"), "")
            url = next(((k.get("action") or {}).get("redirect") for k in kids if k.get("type") == "button"), "")
            out.append({"title": str(kids[0].get("value", "")), "when": parts[0] if parts else "", "where": " · ".join(parts[1:]),
                        "meta": meta, "source": src, "url": url or ""})
    return out


def recruiter_links(reply: dict) -> list[dict]:
    """Buttons inside the 'Recruiters who hire ...' group (agencies and recruiter searches), not the per-employer ones."""
    p = _payload(reply)
    out = []
    for el in walk(p) if p else []:
        if el.get("type") == "group":
            kids = el.get("children") or []
            if kids and kids[0].get("type") == "heading" and str(kids[0].get("value", "")).lower().startswith("recruiters"):
                for k in walk(kids):
                    if k.get("type") == "button" and (k.get("action") or {}).get("redirect"):
                        out.append({"label": str(k.get("label", "")), "url": k["action"]["redirect"]})
    return out


def all_links(reply: dict) -> list[dict]:
    return [{"label": b["label"], "url": b["redirect"]} for b in buttons(reply) if b["redirect"]]


# --------------------------------------------------------------------------------------------------- regexes
GENERIC_RE = re.compile(r"\bas an ai\b|language model|i['’]?m an ai|i am an ai|how can i (?:assist|help) you today|"
                        r"wide range of (?:tasks|topics)|general[- ]purpose|i (?:can|could) help (?:you )?with (?:almost|many|anything)|"
                        r"i don['’]?t have (?:access|the ability)|cannot browse|chatgpt|openai|\bgpt-?\d", re.I)
TRACE_RE = re.compile(r"Traceback \(most recent|\bKeyError\b|\bTypeError\b|\bAttributeError\b|\bValueError\b|\bException\b", re.I)
NONE_RE = re.compile(r"\bno (?:live|strong|matching|current|\d+%|close|good)?\s*\w*\s*jobs?\b|couldn['’]?t find|didn['’]?t find|"
                     r"nothing (?:live|matching|right now)|no results|don['’]?t have any|none (?:reach|of)|no \d+%|"
                     r"not (?:finding|seeing) any|right now", re.I)
QUESTION_RE = re.compile(r"Step \d|Search in .+\?|did you mean|which one|do you mean|which (?:city|country|place)|pick one|"
                         r"what (?:job|role|kind)|where do you want", re.I)
WIDEN_RE = re.compile(r"so here|elsewhere|here['’]?s all|here are jobs|widen|within \d+ miles|nearby|close matches|no (?:strong|live)|"
                      r"all of the|across (?:the )?\w+|instead|expand", re.I)
SEARCH_URL_RE = re.compile(r"linkedin\.com/(?:search|jobs/search)|google\.[a-z.]+/search|bing\.com/search|duckduckgo\.|"
                           r"indeed\.[a-z.]+/(?:jobs\?|q-|m/jobs|find)|[?&](?:q|query|keywords?|search|k)=|/search/?\?|/search/results|"
                           r"glassdoor\.[a-z.]+/(?:Job|Search)|/find\?", re.I)
SENIOR_RE = re.compile(r"\b(?:senior|sr\.?|principal|head of|director|vp|vice president|chief|distinguished|"
                       r"staff(?!\s+(?:accountant|accounting|auditor|audit|nurse|pharmacist|writer|attorney|physician|therapist|"
                       r"psychologist|chaplain|tax|bookkeeper)\b)(?=\s+(?:[A-Za-z&]+\s+){0,2}(?:software|engineer|data|machine|ml|product|designer|scientist|security|backend|frontend|full|"
                       r"sre|research|technical|infrastructure|platform|developer)))\b", re.I)
JUNIOR_RE = re.compile(r"\b(?:junior|jr\.?|intern(?:ship)?|graduate|apprentice(?:ship)?|trainee|entry[- ]level|placement|"
                       r"student|work experience)\b", re.I)
EVENT_GENERIC = re.compile(r"career|job|hiring|network|recruit|meetup|workshop|cv\b|resume|interview|skills|industry|talent|"
                           r"professional|founder|startup|community|mixer|conference|summit|expo|fair|webinar|panel|talk|"
                           r"learn|training|mentor|women|leadership|business|innovation|entrepreneur|social|breakfast|drinks", re.I)
GROUP_KW = {"tech": r"dev|code|cod(?:e|ing)|software|python|java|cloud|aws|devops|cyber|ai\b|ml\b|tech|data|hack|api|engineer|web",
            "data": r"data|analytics|\bai\b|ml\b|machine|python|sql|bi\b|tech|statistic",
            "design": r"design|ux|ui\b|creative|figma|art|visual|brand|product|illustr",
            "marketing": r"market|brand|seo|social|content|digital|pr\b|comms|growth|advertis|copy",
            "finance": r"financ|account|invest|fintech|audit|tax|bank|money|payroll",
            "nhs": r"health|nurs|clinic|medical|care|nhs|therap|patient|wellbeing|mental",
            "care": r"health|care|social|support|wellbeing|mental|carer",
            "teaching": r"teach|education|school|learn|tutor|edtech|academic|student|lectur",
            "legal": r"legal|law|compliance|regtech|solicitor|justice",
            "hospitality": r"hospitality|food|chef|restaurant|cafe|coffee|bar|drink|hotel|catering",
            "retail": r"retail|ecommerce|e-commerce|sales|store|fashion|customer",
            "trades": r"trade|construction|build|electric|plumb|engineer|apprentic|skills",
            "logistics": r"logistic|supply|transport|freight|warehouse|delivery|driver",
            "business": r"business|product|project|sales|management|leadership|operations|startup",
            "engineering": r"engineer|construction|build|infrastructure|design|architect|civil|mechanical",
            "office": r"admin|office|business|career|professional|assistant|hr\b",
            "grad": r"graduate|career|student|early|intern|junior|entry|first job|skills",
            "misc": r"career|job|skills|community|network"}


# --------------------------------------------------------------------------------------------------- place verdicts
def place_spec_targets(place: dict) -> list[dict]:
    """Normalise a place spec into target readings: [{kind, ...}]; ambiguous places have several."""
    if place["kind"] == "ambig":
        return [a if "kind" in a else dict(kind="city", **a) for a in place["alts"]]
    return [place]


def _loc_coords(loc: dict) -> tuple[float, float] | None:
    if not loc.get("city"):
        return None
    iso = loc.get("country")
    raw = loc.get("_raw")
    if raw and iso in (None, "GB"):
        outs = {m.group(1).upper() for m in _UK_FULL_PC.finditer(raw)}
        if len(outs) == 1:  # one full UK postcode in the string: its outcode centroid places the job
            oc = geo().outcode_by_code.get(next(iter(outs)))
            if oc:
                return (oc[1], oc[2])
    c = geo().city(loc["city"], iso, loc.get("admin1"), raw)
    return (c[2], c[3]) if c else None


def _loc_admin1(loc: dict) -> str | None:
    g = geo()
    iso = loc.get("country")
    a = g.norm_admin1(iso, loc.get("admin1")) if iso else None
    if a:
        return a
    if loc.get("city") and iso:
        c = g.city(loc["city"], iso)
        if c:
            if iso == "GB":
                o, d = g.nearest_outcode(c[2], c[3])
                return o[3] if d < 40 else c[1]
            return c[1]
    return None


def _loc_in_target(loc: dict, t: dict, radius: float, extra_isos: set[str]) -> tuple[bool | None, float | None]:
    """(True/False/None for unknown, distance if computed) for one job location against one place reading."""
    g = geo()
    iso = loc.get("country")
    k = t["kind"]
    if iso is None:
        return None, None
    if extra_isos and iso in extra_isos:
        return True, None
    if k == "city":
        if iso != t["iso"]:
            return False, None
        tc = g.city(t["name"], t["iso"], t.get("admin1"))
        lc = _loc_coords(loc)
        if tc and lc:
            d = haversine_mi((tc[2], tc[3]), lc)
            return d <= radius, d
        if loc.get("city") and fold(loc["city"]) == fold(t["name"]):
            return True, 0.0
        return (None if not loc.get("city") else False), None
    if k == "postcode":
        if iso != t["iso"]:
            return False, None
        oc = g.outcode_by_code.get(t["outcode"])
        lc = _loc_coords(loc)
        if oc and lc:
            d = haversine_mi((oc[1], oc[2]), lc)
            return d <= radius, d
        return None, None
    if k == "region":
        if iso != t["iso"]:
            return False, None
        a = _loc_admin1(loc)
        return (None if a is None else a == t["admin1"]), None
    if k == "county":
        if iso != "GB":
            return False, None
        lc = _loc_coords(loc)
        if not lc:
            return None, None
        o, d = g.nearest_outcode(*lc)
        if d > 25:
            return None, None
        return bool(re.search(t["county_re"], fold(o[4]))), d
    if k == "country":
        return iso == t["iso"], None
    if k == "continent":
        return g.country_cont.get(iso) == t["cont"], None
    return None, None


_WIDEN_PLACES = [("scotland", ("region", "GB", "SCT")), ("wales", ("region", "GB", "WLS")), ("england", ("region", "GB", "ENG")),
                 ("northern ireland", ("region", "GB", "NIR"))]


def widened_scope(text: str) -> dict:
    """What the reply itself says it widened to: {'miles': N} / {'isos': {...}} / {'regions': [(iso, admin1)]} / {'unparsed': True}."""
    t = fold(text)
    if not WIDEN_RE.search(t):
        return {}
    out: dict = {"noted": True}
    m = re.search(r"within (\d+) miles", t)
    if m:
        out["miles"] = float(m.group(1))
    isos = set()
    for m in re.finditer(r"(?:all of|across|anywhere in|jobs in|here['’]?s all of|elsewhere in) (?:the )?([a-z. ]{2,25}?)(?=[.,_!?\n]| so | check|$)", t):
        name = m.group(1).strip()
        # '<US state>, USA' names the state, never the country of the same name (Georgia, USA is not Georgia, GE)
        tail = t[m.end(1):m.end(1) + 16]
        if re.match(r"\s*,\s*(?:usa|us|u\.s\.a?\.?|united states)\b", tail) and ("US", name) in geo().admin1_code:
            continue
        c = geo().country_name.get(name)
        if c:
            isos.add(c)
    if isos:
        out["isos"] = isos
    regs = [v[1:] for n, v in _WIDEN_PLACES if re.search(r"\b" + n + r"\b", t)]
    if regs:
        out["regions"] = regs
    return out


def location_verdict(place: dict, jp: dict, shown: dict, scope: dict) -> tuple[str, str]:
    """('ok'|'remote_ok'|'widened_ok'|'unverifiable'|'out', reason). jp = job label; shown = displayed job; scope = widened_scope()."""
    if jp.get("confidence") == "low" or jp.get("unknown"):
        return "unverifiable", "low_confidence_or_unknown_key"
    targets = place_spec_targets(place)
    disp = fold(" ".join([shown["loc"], shown["why"], " ".join(shown["badges"]), shown["title"]]))
    labelled_remote = bool(re.search(r"\bremote\b|work from home|anywhere|relocat", disp))
    radius = CITY_RADIUS_MI
    if scope.get("miles"):
        radius = max(radius, scope["miles"] + WIDEN_SLACK_MI)
    locs = jp.get("locs") or []
    # remote searches
    if place["kind"] == "remote":
        if jp.get("remote"):
            rs = jp.get("remote_scope")
            want = place.get("iso")
            if want in (None,) or rs in (None, "worldwide", "WORLDWIDE"):
                return "remote_ok", ""
            isos = rs if isinstance(rs, list) else [rs]
            if want == "EU":
                ok = any(i in ("EU", "EMEA") or geo().country_cont.get(i) == "EU" for i in isos)
            else:
                ok = want in isos or any(i in ("EU", "EMEA") for i in isos) and want == "GB"
            return ("remote_ok", "") if ok else ("out", f"remote_wrong_scope {rs}->{want}")
        if scope.get("noted") and not scope.get("miles"):
            return "widened_ok", ""
        if labelled_remote:
            return "remote_ok", ""
        return "out", "onsite_in_remote_search"
    # on-site searches
    if not locs:
        if jp.get("remote"):
            return ("remote_ok", "") if labelled_remote or scope.get("noted") else ("out", "remote_unlabelled")
        return "unverifiable", "unknown_location"
    unknown_seen = False
    best_far = None
    for loc in locs:
        for t in targets:
            r, d = _loc_in_target(loc, t, radius, set())
            if r:
                return ("ok" if (d is None or d <= CITY_RADIUS_MI or not scope.get("noted")) else "widened_ok"), ""
            if r is None:
                unknown_seen = True
            if d is not None and (best_far is None or d < best_far):
                best_far = d
    if re.search(r"relocat", disp):
        return "widened_ok", ""
    # honest widening: the reply said where it widened to, and the job is there
    if scope.get("noted"):
        for loc in locs:
            if loc.get("country") in (scope.get("isos") or set()):
                return "widened_ok", ""
            for iso, a1 in scope.get("regions") or []:
                if loc.get("country") == iso and _loc_admin1(loc) == a1:
                    return "widened_ok", ""
            if scope.get("miles") is None and not scope.get("isos") and not scope.get("regions"):
                return "widened_ok", ""  # a note, but not parseable: accept, counted separately
    if jp.get("remote") and labelled_remote:
        isos = {t.get("iso") for t in targets if t.get("iso")}
        rs = jp.get("remote_scope")
        if rs in (None, "worldwide", "WORLDWIDE") or (isinstance(rs, list) and isos & set(rs)):
            return "remote_ok", ""
        return "out", f"remote_wrong_scope {rs}"
    if unknown_seen and best_far is None:
        return "unverifiable", "no_coordinates"
    want_isos = sorted({t.get("iso") or t.get("cont") or "?" for t in targets})
    got = sorted({l.get("country") or "?" for l in locs})
    if set(got) & set(want_isos):
        return "out", f"same_country_far({int(best_far) if best_far is not None else '?'}mi)" if best_far is not None else "same_country_other_region"
    return "out", f"other_country {'/'.join(want_isos)}->{'/'.join(got)}"


# --------------------------------------------------------------------------------------------------- the checks
def check_no_crash(text: str, exc: str | None):
    if exc:
        return False, "exception", exc[:200]
    if TRACE_RE.search(text):
        return False, "traceback_in_reply", TRACE_RE.search(text).group(0)
    return True, "", ""


def check_latency(dt_s: float):
    return dt_s < LATENCY_MAX_S, "slow_reply", f"{dt_s:.1f}s (limit {LATENCY_MAX_S:.0f}s)"


ITEM_LINE_RE = re.compile(r"^\s*(?:[-*•]\s|\d+[.)]\s|\*\*\d+[.)])|\]\(https?://|% fit|Apply at ", re.I)


def prose_text(reply: dict) -> str:
    """The agent's own words: title, actions and text lines, minus job, recruiter and event item lines (an employer
    called OpenAI is data, not a chatbot slip)."""
    lines = [ln for ln in str(reply.get("text", "")).split("\n") if not ITEM_LINE_RE.search(ln)]
    return "\n".join([str(reply.get("title", ""))] + lines + [str(a) for a in reply.get("actions") or []])


def check_no_fallthrough(reply: dict):
    t = prose_text(reply)
    if not str(reply.get("title", "")).startswith("Job Elf"):
        return False, "not_job_elf_title", f"title={reply.get('title')!r}"
    m = GENERIC_RE.search(t)
    if m:
        return False, "generic_assistant_text", f"matched {m.group(0)!r}"
    return True, "", ""


def place_echo(place: dict, say: str, reply: dict) -> tuple[bool, str, str]:
    hay = fold(reply_text(reply) + "\n" + card_text(reply))
    toks = [fold(x) for x in place.get("echo") or [place["name"]]] + [fold(place["say"])]
    toks += [fold(w) for w in re.findall(r"[A-Za-z]{4,}", say)][:0]
    for t in toks:
        if t and re.search(r"(?<![a-z0-9])" + re.escape(t) + r"(?![a-z])", hay):
            return True, "", ""
    # a typo'd place the agent corrected or echoed as typed: accept the typed form
    typed = fold(say)
    for w in re.findall(r"[a-z]{5,}", hay):
        if w in typed and any(w[:5] == t[:5] for t in toks if len(t) >= 5):
            return True, "", ""
    return False, f"place_not_echoed:{place['cat']}", f"wanted one of {toks[:3]}"


def parent_label(job: dict, role: dict) -> str | None:
    """The 'Teacher · maths not in title' label the card carries for an approved parent-role widen, when it is about
    this role and the title is that parent role. Returns the qualifier (e.g. 'maths') or None."""
    blob = " ".join(list(job.get("badges") or []) + [str(job.get("why", ""))])
    m = re.search(D.PARENT_LABEL_RE, blob)
    if not m:
        return None
    qual, parent = m.group("qual").strip().lower(), m.group("parent").strip().lower().split()[-1]
    if not re.search(r"\b" + re.escape(parent), job["title"], re.I):
        return None
    if not all(w in fold(role["role"]) for w in re.findall(r"[a-z]+", fold(qual)) if len(w) > 2):
        return None  # the label is about another specialism than the role asked
    return qual


def role_title_ok(role: dict, job: dict, remote_asked: bool = False) -> tuple[bool, str]:
    """(ok, reason) for one shown job: family regex, then the strict rules in agent_eval_data.ROLE_RULES (head-noun
    `require`, generic-word `deny`), then the two global rules (recruiter listing, on-site role shown remote).
    A job carrying the honest parent-role label skips the family and head-noun tests (the agent says the specialism is
    not in the title) but must not name a sibling specialism and still meets every deny rule."""
    title = job["title"]
    qual = parent_label(job, role)
    if qual is None and not re.search(role["family"], title, re.I):
        return False, "outside_family"
    name = role["role"]
    if name not in D.RECRUITER_ROLES and re.search(D.RECRUITER_TITLE_RE, title, re.I):
        return False, "recruiter_listing"
    rule = D.ROLE_RULES.get(name) or {}
    if qual is not None:
        others = [w for w in re.findall(D.SUBJECT_WORDS, fold(title), re.I) if not re.search(re.escape(w), fold(qual + " " + name), re.I)]
        if others:
            return False, "sibling_specialism"
    elif rule.get("require") and not re.search(rule["require"], title, re.I):
        return False, "missing_head_term"
    if rule.get("deny") and re.search(rule["deny"], title, re.I):
        return False, "denied_shared_word"
    if role["group"] in D.ONSITE_GROUPS and re.search(D.ONSITE_TITLE_RE, title, re.I) \
            and re.search(r"\bremote\b|work from home|anywhere", str(job.get("loc", "")) + " " + title, re.I):
        return False, "onsite_role_shown_remote"  # a shop or kitchen job is never remote, even when the user typed 'remote'
    return True, ""


def check_role(role: dict, jobs: list[dict], remote_asked: bool = False):
    bad = [(j, r) for j in jobs for ok, r in [role_title_ok(role, j, remote_asked)] if not ok]
    if not bad:
        return True, "", ""
    return False, f"role:{role['group']}/{role['role']}", "; ".join(f"{j['title']!r} @ {j['company']} [{r}]" for j, r in bad[:3])


def check_level(level: str | None, jobs: list[dict]):
    if level == "entry":
        bad = [j for j in jobs if SENIOR_RE.search(j["title"])]
        if bad:
            return False, "senior_for_entry", "; ".join(repr(j["title"]) for j in bad[:3])
    elif level == "senior":
        bad = [j for j in jobs if JUNIOR_RE.search(j["title"])]
        if bad:
            return False, "junior_for_senior", "; ".join(repr(j["title"]) for j in bad[:3])
    return True, "", ""


def check_gap(card: str, has_cv: bool):
    if not has_cv and re.search(r"Biggest gap:\s*none", card, re.I):
        return False, "gap_none_without_cv", "Biggest gap: none shown with no CV"
    return True, "", ""


def check_buttons(reply: dict):
    per_job = re.compile(r"prep me|not for me|^apply|why \d|why \d+%", re.I)
    n = [b for b in buttons(reply) if not per_job.search(b["label"])]
    return len(n) <= MAX_BUTTONS, "too_many_buttons", f"{len(n)} buttons (max {MAX_BUTTONS}): " + ", ".join(b["label"][:18] for b in n[:14])


def _norm_url(u: str) -> str:
    u = re.sub(r"^https?://(?:www\.)?", "", str(u).strip().lower())
    return re.split(r"[?#]", u)[0].rstrip("/")


@lru_cache(maxsize=1)
def recruiter_desk_urls() -> frozenset:
    """Normalised URLs of agency desk/team pages in data/recruiters.json (any string in the file that is a URL)."""
    if not os.path.isfile(RECRUITERS_FILE):
        return frozenset()
    try:
        with open(RECRUITERS_FILE, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return frozenset()
    out = set()

    def walk_(x):
        if isinstance(x, str):
            if re.match(r"https?://", x.strip(), re.I):
                out.add(_norm_url(x))
        elif isinstance(x, dict):
            for v in x.values():
                walk_(v)
        elif isinstance(x, list):
            for v in x:
                walk_(v)
    walk_(data)
    return frozenset(out)


def is_desk_link(url: str) -> bool:
    n = _norm_url(url)
    return any(n == d or n.startswith(d + "/") for d in recruiter_desk_urls() if d)


def check_recruiter_links(reply: dict):
    bad = [l for l in all_links(reply) if SEARCH_URL_RE.search(l["url"]) and not is_desk_link(l["url"])]
    if not bad:
        return True, "", ""
    kinds = sorted({("linkedin_search" if "linkedin" in l["url"] else "google_search" if "google" in l["url"] else "other_search") for l in bad})
    return False, "search_page_links:" + "+".join(kinds), f"{len(bad)} search-page links, e.g. {bad[0]['label'][:30]!r} -> {bad[0]['url'][:90]}"


def check_recruiter_match(reply: dict, place: dict, role: dict):
    links = recruiter_links(reply)
    if not links:
        return True, "", ""
    toks = [fold(x) for x in place.get("echo") or [place["name"]]] + [fold(place["say"])]
    rx = re.compile(role["family"], re.I)
    group_rx = re.compile(GROUP_KW.get(role["group"], "career|job"), re.I)
    no_city, no_role = [], []
    for l in links:
        h = fold(urllib.parse.unquote_plus(l["label"] + " " + l["url"]))
        if not any(t and t in h for t in toks):
            no_city.append(l["label"])
        if not (rx.search(h) or group_rx.search(h) or re.search(r"recruit|staffing|agency", h)):
            no_role.append(l["label"])
        elif not (rx.search(h) or group_rx.search(h)) and False:
            pass
    if no_city:
        return False, "recruiter_link_wrong_city", f"{len(no_city)}/{len(links)} links lack {toks[0]!r}: {no_city[:3]}"
    desk_rx = D.DESK_RULES.get(role["role"])
    if desk_rx:
        wrong_desk = [l["label"] for l in links if not re.search(desk_rx, re.sub(r"^[^·]*·", "", l["label"]) if "·" in l["label"] else l["label"], re.I)]
        if wrong_desk:
            return False, "recruiter_desk_wrong_field", f"{len(wrong_desk)}/{len(links)} desks do not cover {role['role']}: {wrong_desk[:3]}"
    if no_role:
        return False, "recruiter_link_wrong_role", f"{len(no_role)}/{len(links)} links lack role words: {no_role[:3]}"
    return True, "", ""


_MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def event_date(when: str, today: dt.date) -> dt.date | None:
    m = re.search(r"(\d{1,2})\s+([A-Za-z]{3})[a-z]*", when) or None
    if m and m.group(2).lower() in _MONTHS:
        day, mon = int(m.group(1)), _MONTHS[m.group(2).lower()]
    else:
        m = re.search(r"([A-Za-z]{3})[a-z]*\s+(\d{1,2})\b", when)
        if not (m and m.group(1).lower() in _MONTHS):
            if re.search(r"\btoday\b", when, re.I):
                return today
            if re.search(r"\btomorrow\b", when, re.I):
                return today + dt.timedelta(days=1)
            return None
        mon, day = _MONTHS[m.group(1).lower()], int(m.group(2))
    for yr in (today.year, today.year + 1):
        try:
            d = dt.date(yr, mon, day)
        except ValueError:
            return None
        if d >= today - dt.timedelta(days=30):
            return d
    return None


def check_events(reply: dict, role: dict, place: dict, today: dt.date):
    """Returns a list of (check, ok, sig, detail) for the events shown, [] if none shown."""
    evs = shown_events(reply)
    if not evs:
        return []
    res = []
    bad_date, bad_time, bad_where, bad_rel, dup = [], [], [], [], []
    seen = set()
    rx = re.compile(role["family"], re.I)
    gk = re.compile(GROUP_KW.get(role["group"], "career"), re.I)
    for e in evs:
        d = event_date(e["when"], today)
        if d is None:
            bad_date.append((e["title"], "no_date"))
        elif not (today <= d <= today + dt.timedelta(days=EVENT_WINDOW_DAYS)):
            bad_date.append((e["title"], f"{(d - today).days}d"))
        if not re.search(r"\b\d{1,2}[:.]\d{2}\b|\b\d{1,2}\s?(?:am|pm)\b", e["when"], re.I):
            bad_time.append(e["title"])
        w = fold(e["where"])
        if not w or "see listing" in w:
            bad_where.append(e["title"])
        hay = e["title"] + " " + e["meta"]
        if not (rx.search(hay) or gk.search(hay) or EVENT_GENERIC.search(hay)):
            bad_rel.append(e["title"])
        key = (fold(e["title"]), e["when"]) if e["when"] else (fold(e["title"]), e["url"])
        if key in seen or (e["url"] and e["url"] in seen):
            dup.append(e["title"])
        seen.add(key)
        if e["url"]:
            seen.add(e["url"])
    date_sig = ""
    if bad_date:
        date_sig = "event_date:no_date" if all(x[1] == "no_date" for x in bad_date) else "event_date:outside_window"
    res.append(("events_date", not bad_date, date_sig,
                f"{len(bad_date)}/{len(evs)} outside next {EVENT_WINDOW_DAYS} days: {bad_date[:3]}" if bad_date else ""))
    no_link = [e["title"] for e in evs if not re.match(r"https?://", e["url"] or "")]
    res.append(("events_link", not no_link, "event_no_link" if no_link else "",
                f"{len(no_link)}/{len(evs)} without an http link: {no_link[:3]}" if no_link else ""))
    res.append(("events_time", not bad_time, "event_no_time" if bad_time else "", f"{len(bad_time)}/{len(evs)} without a time: {bad_time[:3]}" if bad_time else ""))
    res.append(("events_where", not bad_where, "event_no_venue" if bad_where else "", f"{len(bad_where)}/{len(evs)} neither local nor online: {bad_where[:3]}" if bad_where else ""))
    res.append(("events_relevance", not bad_rel, "event_irrelevant" if bad_rel else "", f"{len(bad_rel)}/{len(evs)} not role-relevant: {bad_rel[:3]}" if bad_rel else ""))
    res.append(("events_dupes", not dup, "event_duplicate" if dup else "", f"duplicates: {dup[:3]}" if dup else ""))
    return res
