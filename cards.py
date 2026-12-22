"""
ASI:One Interactive Cards for Job Elf.

A card = ChatMessage content [TextContent(narration), MetadataContent(metadata)] where metadata is
dict[str, str]: card_protocol_version, requires_card_interaction, card_kind, card_payload (JSON string,
payload at top level, <= 64 KB, custom cards nest <= 8 levels).

Each builder returns (narration_text, metadata). The narration holds the full plain-text version because
ASI:One silently falls back to text if a card is rejected.
"""

from __future__ import annotations

import json
import re
from typing import Any

from matcher import results_markdown, scanned_line, where_phrase
import visa

CARD_PROTOCOL_VERSION = "1"
MAX_PAYLOAD_BYTES = 64 * 1024
MAX_DEPTH = 8

CITY_OPTIONS = ["London", "Manchester", "Birmingham", "Leeds", "Bristol", "Edinburgh", "Glasgow", "Remote UK"]
LEVEL_OPTIONS = ["Entry / Junior", "Mid (2-5 yrs)", "Senior (5+ yrs)"]
CV_FIELD_LABEL = "Paste your CV or LinkedIn 'About + Experience' (optional)"
# Default action buttons under results: (label, selection action). The same words work typed as plain text.
# The agent builds the real set from state (agent._action_buttons); this is the fallback.
QUICK_ACTIONS = [
    ("Next 3 jobs", "more"),
    ("Remote only", "remote"),
    ("Change search", "refine"),
]
MAX_ACTION_BUTTONS = 4

def _metadata(kind: str, payload: dict[str, Any]) -> dict[str, str]:
    return {
        "card_protocol_version": CARD_PROTOCOL_VERSION,
        "requires_card_interaction": "true",
        "card_kind": kind,
        "card_payload": json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
    }


def element_depth(element: Any) -> int:
    """Nesting depth of a custom-card element tree (root = 1)."""
    if not isinstance(element, dict):
        return 0
    kids: list[Any] = list(element.get("children") or [])
    for item in element.get("items") or []:
        if isinstance(item, dict):
            kids.extend(item.get("children") or [])
    return 1 + max((element_depth(k) for k in kids), default=0)


def search_form_card(narration: str = "") -> tuple[str, dict[str, str]]:
    payload = {
        "title": "Find my top 3 jobs",
        "fields": [
            {"name": "role", "kind": "text", "label": "Job (e.g. Data analyst)", "required": True},
            {"name": "city", "kind": "text", "label": "City or country, or 'Remote' (optional, any country)", "required": False},
            {
                "name": "level",
                "kind": "select",
                "label": "Level",
                "required": False,
                "options": [{"value": lv, "label": lv} for lv in LEVEL_OPTIONS],
            },
            {"name": "skills", "kind": "text", "label": "Key skills (optional, comma separated)", "required": False},
            {"name": "cv", "kind": "text", "label": CV_FIELD_LABEL, "required": False},
        ],
        "submit_cta": {"label": "🔎 Find my top 3", "selection": {"action": "search"}},
    }
    text = narration or (
        "Tell me the job and the place and I'll find your top 3 live jobs. "
        "You can also just type one line, e.g. *Data analyst jobs in Manchester, SQL and Python*."
    )
    return text, _metadata("form", payload)


def _button(label: str, action: Any) -> dict[str, Any]:
    """action: a selection dict ({'action': 'more'}), a plain action name, or an http(s) URL (opens a website)."""
    if isinstance(action, str) and action.startswith(("http://", "https://")):
        return {"type": "button", "label": label, "action": {"redirect": action}}
    sel = action if isinstance(action, dict) else {"action": str(action)}
    return {"type": "button", "label": label, "action": {"selection": sel}}


MAX_CARD_BUTTONS = 12  # more than this on one card is a wall of choices on a phone
# Buttons that belong to one job (several jobs on a card each have their own) and the way out of a card: never cut.
_PER_JOB_BUTTON_RE = re.compile(r"prep me|not for me|^apply|^read post|^why \d", re.I)
_KEEP_BUTTON_RE = re.compile(r"\bback\b|start over|new search|my jobs", re.I)


def cap_buttons(metadata: dict[str, Any] | None, limit: int = MAX_CARD_BUTTONS) -> dict[str, Any] | None:
    """At most `limit` action buttons on a card (per-job Apply / Prep / Not for me don't count). The first choices
    and Back / Start over stay; the extra ones at the end go."""
    if not metadata or not metadata.get("card_payload"):
        return metadata
    try:
        payload = json.loads(metadata["card_payload"])
    except (TypeError, ValueError):
        return metadata
    found: list[dict[str, Any]] = []

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            if node.get("type") == "button" and not _PER_JOB_BUTTON_RE.search(str(node.get("label") or "")):
                found.append(node)
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(payload)
    if len(found) <= limit:
        return metadata
    keep = [b for b in found if _KEEP_BUTTON_RE.search(str(b.get("label") or ""))][:limit]
    room = limit - len(keep)
    keep_ids = {id(b) for b in keep} | {id(b) for b in [b for b in found if id(b) not in {id(k) for k in keep}][:room]}
    drop = {id(b) for b in found} - keep_ids

    def prune(node: Any) -> Any:
        if isinstance(node, dict):
            for k, v in list(node.items()):
                node[k] = prune(v)
            return node
        if isinstance(node, list):
            out = [prune(v) for v in node if not (isinstance(v, dict) and id(v) in drop)]
            # a row or column left empty after the cut goes too
            return [v for v in out if not (isinstance(v, dict) and v.get("type") == "group" and not v.get("children"))]
        return node

    metadata["card_payload"] = json.dumps(prune(payload), ensure_ascii=False, separators=(",", ":"))
    return metadata


def button_rows(buttons: list[tuple[str, Any]], per_row: int = 2) -> dict[str, Any]:
    """Buttons in rows of 2 (a 320px ASI:One drawer can't fit 4+ buttons in one row)."""
    btns = [_button(label, action) for label, action in buttons]
    rows = [{"type": "group", "direction": "row", "gap": 1, "children": btns[i:i + per_row]}
            for i in range(0, len(btns), per_row)]
    return rows[0] if len(rows) == 1 else {"type": "group", "direction": "column", "gap": 1, "children": rows}


def _location_badge(job: dict[str, Any]) -> dict[str, Any] | None:
    """Who can take a remote job: '🌍 Remote, open worldwide' / '🏠 Remote · Only for: India'."""
    import places

    loc = str(job.get("location") or "")
    if not places.is_remote(loc):
        return None
    if places.remote_open_to(loc):
        return {"type": "badge", "label": "🌍 Remote, open worldwide", "variant": "info"}
    only = places.remote_country(loc)
    label = (f"🏠 Remote · Only for: {places.country_display(only).replace('the ', '', 1)}" if only
             else "🏠 Remote, some countries only")
    return {"type": "badge", "label": label, "variant": "warning"}


def fit_variant(job: dict[str, Any]) -> str:
    """Badge colour that matches the explainer: green 80%+ = strong, blue 70-79% = worth a look, amber below 70
    or a related (not exact) role."""
    score = int(job.get("score", 0) or 0)
    if job.get("related") or score < 70:
        return "warning"
    return "success" if score >= 80 else "info"


def why_accordion(job: dict[str, Any], profile: dict[str, Any], search_location: str | None = None,
                  sponsors: bool = False) -> dict[str, Any]:
    """'Why 84%? · Prep · Not for me': the per-criterion ticks, the biggest gap and a tip, inline (no round trip, so
    a locked card still explains itself), with this job's 'Prep me' and 'Not for me' buttons inside."""
    from matcher import breakdown_lines, fit_breakdown

    bd = fit_breakdown(job, profile, sponsors=sponsors, search_location=search_location)
    kids: list[dict[str, Any]] = [{"type": "text", "value": line, "style": "muted" if i >= len(bd["rows"]) else "body"}
                                  for i, line in enumerate(breakdown_lines(bd))]
    jid = str(job.get("id") or "")
    if jid:
        kids.append(button_rows([("🎤 Prep me", {"action": "prep", "value": jid}),
                                 ("👎 Not for me", {"action": "notforme", "value": jid})]))
    return {"type": "accordion", "items": [{"label": f"Why {bd['score']}%? · Prep · Not for me", "children": kids}]}


def _job_element(job: dict[str, Any], search_location: str | None = None, show_visa: bool = False,
                 profile: dict[str, Any] | None = None) -> dict[str, Any]:
    from matcher import (CLOSING_SOON_DAYS, apply_label, closes_text, days_to_close, distance_text, fit_label,
                         fresh_variant, posted_text, salary_text, short_location)

    badges: list[dict[str, Any]] = [{"type": "badge", "label": fit_label(job), "variant": fit_variant(job)}]
    sal = salary_text(job, search_location)
    badges.append({"type": "badge", "label": sal.split(" ", 1)[1] if sal[:1] in "💷💶💵💰" else sal, "variant": "info"})
    if show_visa:
        visa_badge = visa.badge_for(job, search_location)
        if visa_badge:
            badges.append({"type": "badge", "label": visa_badge,
                           "variant": visa.BADGE_VARIANTS.get(visa_badge, "info")})
    loc_badge = _location_badge(job)
    if loc_badge:
        badges.append(loc_badge)
    badges.append({"type": "badge", "label": "🕒 " + posted_text(job.get("created")),
                   "variant": fresh_variant(job.get("created"))})
    close = closes_text(job.get("closes"))
    if close:
        left = days_to_close(job.get("closes"))
        badges.append({"type": "badge", "label": "⏳ " + close,
                       "variant": "warning" if left is not None and left <= CLOSING_SOON_DAYS else "info"})
    where = short_location(job.get("location"), prefer=search_location)
    children: list[dict[str, Any]] = [
        {"type": "heading", "value": str(job.get("title", "")), "level": 3},
        {
            "type": "text",
            "value": " · ".join(x for x in [job.get("company"), where, distance_text(job)] if x) or "UK",
            "style": "muted",
        },
        {"type": "group", "direction": "row", "gap": 1, "children": badges},
    ]
    from matcher import SEEN_BEFORE, tier_line
    if job.get("seen_before"):
        badges.append({"type": "badge", "label": SEEN_BEFORE, "variant": "info"})
    children.append({"type": "text", "value": tier_line(job)})  # 'Top pick · <one-line reason>'

    url = str(job.get("url", ""))
    if url.startswith(("http://", "https://")):
        children.append({"type": "button", "label": apply_label(job), "primary": True, "action": {"redirect": url}})
    if profile is not None:
        children.append(why_accordion(job, profile, search_location, show_visa))
    return {"type": "group", "direction": "column", "gap": 1, "children": children}


def results_title(result: dict[str, Any]) -> str:
    """'Your top 3 · Data analyst jobs in the UK', 'Your best match · Graphic designer jobs in the UK',
    'No graphic designer jobs in London today · closest: brand designer', '... · visa sponsors only'.
    A 'card_title' given by the agent wins (it is the same wording as the reply's heading)."""
    from matcher import jobs_phrase

    matches = result.get("matches") or []
    if result.get("card_title"):
        title = str(result["card_title"])
    elif len(matches) == 1:
        title = f"Your best match · {jobs_phrase(result.get('role'), result.get('location'), 1)}"
    else:
        title = f"Your top {len(matches)} · {jobs_phrase(result.get('role'), result.get('location'))}"
    title = title[:1].upper() + title[1:]
    if result.get("show_visa") and "sponsor" not in title.lower():
        title += " · visa sponsors only"
    return title


def results_card(result: dict[str, Any], *, heading: str | None = None,
                 buttons: list[tuple[str, Any]] | None = None, note: str = "") -> tuple[str, dict[str, str]]:
    md, meta = _results_card(result, heading=heading, buttons=buttons, note=note, why=True)
    if len(meta["card_payload"].encode("utf-8")) > MAX_PAYLOAD_BYTES - 4096:
        # a long list (Top 20 with long ads) must still fit ASI:One's 64 KB card: drop the fold-outs, keep every job
        md, meta = _results_card(result, heading=heading, buttons=buttons, note=note, why=False)
    return md, meta


def _results_card(result: dict[str, Any], *, heading: str | None, buttons: list[tuple[str, Any]] | None,
                  note: str, why: bool) -> tuple[str, dict[str, str]]:
    from matcher import FIT_EXPLAINER, gap_line, scanned_line

    matches = result.get("matches") or []
    where = result.get("requested_location") or result.get("location")
    show_visa = bool(result.get("show_visa"))
    children: list[dict[str, Any]] = []
    if note.strip():  # a swapped role or widened place is the first thing on the card, not a footnote
        children.append({"type": "text", "value": "⚠️ " + note.strip().replace("**", "").replace("_", ""),
                         "style": "emphasis"})
    if result.get("lead"):
        children.append({"type": "text", "value": str(result["lead"]), "style": "muted"})
    for idx, job in enumerate(matches):
        if idx or children:
            children.append({"type": "divider"})
        children.append(_job_element(job, where, show_visa, result.get("profile") if why else None))
    if result.get("typical_pay"):
        children.append({"type": "text", "value": str(result["typical_pay"]), "style": "muted"})
    shown_badges = {visa.badge_for(j, where) for j in matches} if show_visa else set()
    if shown_badges - {None}:
        foot = visa.FOOTNOTE if visa.BADGES["licensed"] in shown_badges else ""
        if visa.BADGES["possible"] in shown_badges:
            foot = (foot + " " + visa.POSSIBLE_NOTE).strip()
        children.append({"type": "text", "value": foot + " " + visa.SALARY_NOTE, "style": "muted"})
    gap = gap_line(result)
    if gap:
        children.append({"type": "text", "value": gap, "style": "muted"})
    children.append({"type": "text", "value": FIT_EXPLAINER, "style": "muted"})
    btns = list(buttons if buttons is not None else QUICK_ACTIONS)[:MAX_ACTION_BUTTONS + 2]
    if btns:
        children.append(button_rows(btns))
    if result.get("extras"):  # events and people to contact are always visible, never tucked away
        children.append(button_rows(list(result["extras"])))
    if result.get("quick_links"):
        children.append({"type": "text", "value": "Quick links: recruiters for this kind of job, and events",
                         "style": "muted"})
        children.append(button_rows([(label, url) for label, url in result["quick_links"]]))
    if result.get("tools"):  # tucked away so the main buttons stay short: preferences, check a job link
        children.append({"type": "accordion", "items": [{"label": "⚙️ More: what I'm using · check a job",
                                                         "children": [button_rows(list(result["tools"]))]}]})
    root = {
        "type": "section",
        "title": results_title(result),
        "subtitle": scanned_line(result).strip("_."),
        "children": children,
    }
    return results_markdown(result, heading=heading), _metadata("custom", {"root": root})


def question_card(title: str, prompt: str, options: list[str], icons: dict[str, str] | None = None, *,
                  step: str | None = None, prefix: str = "", back: bool = False,
                  values: dict[str, str] | None = None) -> dict[str, str]:
    """One guided-intake question: optional prefix line (why it's asked again), prompt text, one button per option
    (selection action 'intake', stamped with the step so an old tap from an earlier question is caught), and
    '← Back' from step 2 on. Card text is plain (no markdown), so * is stripped."""
    icons, values = icons or {}, values or {}
    children: list[dict[str, Any]] = []
    plain_prefix = " ".join(prefix.replace("**", "").replace("_", "").split())
    if plain_prefix:
        children.append({"type": "text", "value": plain_prefix, "style": "emphasis"})
    children.append({"type": "text", "value": prompt.replace("**", "").replace("*", "")})
    btns = []
    for o in options:
        sel: dict[str, Any] = {"action": "intake", "value": values.get(o, o)}
        if step:
            sel["step"] = step
        btns.append((f"{icons[o]} {o}" if icons.get(o) else o, sel))
    if back:
        btns.append(("← Back", {"action": "intake_back"}))
    if btns:
        children.append(button_rows(btns))
    return _metadata("custom", {"root": {"type": "section", "title": title, "children": children}})


def quick_actions_card(title: str = "What next?", buttons: list[tuple[str, Any]] | None = None,
                       text: str = "") -> dict[str, str]:
    """Fresh action buttons, attached to replies that have no card (ASI:One locks a card after one tap)."""
    children: list[dict[str, Any]] = []
    if text:
        children.append({"type": "text", "value": text.replace("**", "").replace("*", "")})
    children.append(button_rows(list(buttons if buttons is not None else QUICK_ACTIONS)))
    return _metadata("custom", {"root": {"type": "section", "title": title, "children": children}})


def events_card(title: str, events: list[dict[str, Any]], *, intro: str = "", links: list[dict[str, Any]] | None = None,
                buttons: list[tuple[str, Any]] | None = None) -> dict[str, str]:
    """Real upcoming events (title, when, where, source) each with an 'Open' button; then search links to browse,
    tucked in a fold-out; then the usual next-step buttons."""
    children: list[dict[str, Any]] = []
    if intro:
        children.append({"type": "text", "value": intro.replace("**", "").replace("_", ""), "style": "muted"})
    for i, e in enumerate(events):
        if i:
            children.append({"type": "divider"})
        venue = str(e.get("where") or "") or ("Online" if e.get("online") or str(e.get("venue") or "").lower() == "online"
                                              else ", ".join(x for x in [str(e.get("venue") or "")[:40],
                                                                         str(e.get("city") or "")] if x) or "See listing")
        kids: list[dict[str, Any]] = [
            {"type": "heading", "value": str(e.get("title") or "Event")[:90], "level": 3},
            {"type": "text", "value": " · ".join(x for x in [str(e.get("when") or e.get("date") or ""), venue,
                                                             str(e.get("price_label") or "")] if x),
             "style": "muted"},
            {"type": "group", "direction": "row", "gap": 1,
             "children": [{"type": "badge", "label": str(e.get("source") or "Listing"), "variant": "info"}]},
        ]
        url = str(e.get("url") or "")
        if url.startswith(("http://", "https://")):
            label = str(e.get("button_label") or "Open event")  # 'Open: Nurses Careers Fair', one per event
            kids.append({"type": "button", "label": label + " ↗", "primary": True, "action": {"redirect": url}})
        children.append({"type": "group", "direction": "column", "gap": 1, "children": kids})
    link_btns = [(str(l.get("name"))[:40] + " ↗", str(l.get("link"))) for l in (links or [])
                 if str(l.get("link") or "").startswith(("http://", "https://"))][:4]
    if link_btns:
        children.append({"type": "accordion", "items": [{"label": "🔎 Browse more events",
                                                         "children": [button_rows(link_btns)]}]})
    if buttons:
        children.append(button_rows(list(buttons)))
    return _metadata("custom", {"root": {"type": "section", "title": title, "children": children}})


_FAMILY_STEMS = {"health": "health|nurs|medic|clinic|care", "social_care": "care|social|support", "education": "educat|teach|school",
                 "hospitality": "hospit|cater|chef|hotel", "retail": "retail|store", "trades": "construct|trade|build|property",
                 "engineering": "engineer|technical", "tech": "tech|it\\b|digital|software", "data": "data|analyt",
                 "finance": "financ|account|payroll|tax", "marketing": "market|creative|digital|design",
                 "admin": "admin|office|business support|secretar", "legal": "legal|law", "logistics": "logist|driv|warehouse|transport|industrial",
                 "customer_service": "customer|contact cent|call cent", "hr": "\\bhr\\b|human|people", "sales": "sales",
                 "science": "scien|pharma|life|lab", "design": "design|creative|\\bux\\b|\\bui\\b"}


def _desk_word(spec: str, family: str) -> str:
    """The short desk name for a button: the part of the agency's label that names the field ('Business & financial
    operations' -> 'Financial operations' for a finance job), cut at a word, at most 20 characters."""
    parts = [p for p in re.split(r"\s*(?:[(,:;&/]| and )\s*", spec) if p.strip()] or [""]
    rx = re.compile(_FAMILY_STEMS.get(family, "$^"), re.I)
    best = next((p for p in parts if rx.search(p)), parts[0]).strip()
    if len(best) <= 3 and len(spec) <= 20:  # 'IT' alone says less than 'IT & technology'
        best = spec.strip()
    best = best[:1].upper() + best[1:]
    return best if len(best) <= 20 else best[:20].rsplit(" ", 1)[0]


def role_recruiters_element(rr: dict[str, Any], limit: int = 8) -> dict[str, Any]:
    """'Recruiters who hire for nurse jobs in Birmingham': a list to pick from, one row per real agency (name, why
    it matches, branch phone) with one button to its own branch / desk page. An honest line when there are few or
    none; never a search page."""
    place = str(rr.get("place") or "")
    kids: list[dict[str, Any]] = [
        {"type": "heading", "value": str(rr.get("heading") or "Recruiters for this kind of job"), "level": 3},
        {"type": "text", "value": str(rr.get("message") or ""), "style": "muted"},
    ]
    for it in (rr.get("items") or [])[:limit]:
        link = str(it.get("link") or "")
        if not link.startswith(("http://", "https://")):
            continue
        spec = it.get("desk_word") or _desk_word(str(it.get("specialism") or ""), str(it.get("focus") or it.get("family") or ""))
        where = f"near {place}" if it.get("match") == "nearby" and place else place
        label = " ".join(x for x in (str(it.get("agency") or "")[:22], where[:26]) if x) + (f" · {spec}" if spec else "")
        line = f"{it.get('agency')} · {it.get('why')}" + (f" · ☎ {it['phone']}" if it.get("phone") else "")
        kids.append({"type": "text", "value": line})
        ask = [f"{p['name']} ({p.get('desk') or 'desk'})" for p in (it.get("people") or [])[:2] if p.get("name")]
        if ask or it.get("email"):
            kids.append({"type": "text", "style": "muted", "value": " · ".join(
                ([f"Ask for: {', '.join(ask)}"] if ask else []) + ([f"✉ {it['email']}"] if it.get("email") else []))})
        kids.append(button_rows([("🏢 " + label + " ↗", link)]))
    return {"type": "group", "direction": "column", "gap": 1, "children": kids}


def people_card(title: str, contacts: list[dict[str, Any]], *, intro: str = "",
                buttons: list[tuple[str, Any]] | None = None,
                role_recruiters: dict[str, Any] | None = None) -> dict[str, str]:
    """Who to contact: first the recruitment agencies for this kind of job in this place (any employer), then each
    top job's employer, the note to copy, and link buttons (advert contact, careers page)."""
    children: list[dict[str, Any]] = []
    if intro:
        children.append({"type": "text", "value": intro.replace("**", "").replace("_", ""), "style": "muted"})
    if role_recruiters:  # fewer agencies when employer rows follow, so the card stays under the button cap
        children.append(role_recruiters_element(role_recruiters, limit=5 if contacts else 8))
        if contacts:
            children.append({"type": "divider"})
            children.append({"type": "text", "value": "At the employers on your list", "style": "emphasis"})
    for i, c in enumerate(contacts):
        if i:
            children.append({"type": "divider"})
        btns: list[tuple[str, Any]] = []
        if c.get("advert_contact"):
            btns.append(("📄 Contact in the advert ↗", c["advert_contact"]["link"]))
        if (c.get("careers") or {}).get("link"):
            btns.append(("🏢 Careers page ↗", c["careers"]["link"]))
        kids: list[dict[str, Any]] = [
            {"type": "heading", "value": f"{c.get('company')}", "level": 3},
            {"type": "text", "value": str(c.get("job_title") or ""), "style": "muted"},
            {"type": "text", "value": "Note to copy: " + str(c.get("message") or "")},
        ]
        btns = [(lbl, link) for lbl, link in btns if str(link or "").startswith(("http://", "https://"))]
        if btns:
            kids.append(button_rows(btns))
        children.append({"type": "group", "direction": "column", "gap": 1, "children": kids})
    if buttons:
        children.append(button_rows(list(buttons)))
    return _metadata("custom", {"root": {"type": "section", "title": title, "children": children}})
