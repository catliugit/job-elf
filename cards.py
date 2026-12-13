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
from typing import Any

from matcher import results_markdown, scanned_line, where_phrase
from sources import who_to_message_url
import visa

CARD_PROTOCOL_VERSION = "1"
MAX_PAYLOAD_BYTES = 64 * 1024
MAX_DEPTH = 8

CITY_OPTIONS = ["London", "Manchester", "Birmingham", "Leeds", "Bristol", "Edinburgh", "Glasgow", "Remote UK"]
LEVEL_OPTIONS = ["Entry / Junior", "Mid (2-5 yrs)", "Senior (5+ yrs)"]
CV_FIELD_LABEL = "Paste your CV or LinkedIn 'About + Experience' (optional)"
# Quick actions under results: (label, selection action). The same words work typed as plain text.
QUICK_ACTIONS = [
    ("More matches", "more"),
    ("Top 10 (70%+ fit)", "top10"),
    ("Visa sponsors only", "sponsors"),
    ("Remote only", "remote"),
    ("Paste my CV", "cv"),
    ("Events near me", "events"),
    ("10 people to contact", "recruiters"),
]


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
            {"name": "role", "kind": "text", "label": "Role (e.g. Data analyst)", "required": True},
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
        "Tell me the role and city and I'll rank your top 3 live UK jobs. "
        "You can also just type one line, e.g. *Data analyst jobs in Manchester, SQL and Python*."
    )
    return text, _metadata("form", payload)


def _job_element(job: dict[str, Any], search_location: str | None = None) -> dict[str, Any]:
    score = int(job.get("score", 0))
    badges: list[dict[str, Any]] = [
        {"type": "badge", "label": f"{score}/100 match", "variant": "success" if score >= 80 else "warning"}
    ]
    if job.get("salary"):
        from matcher import salary_label

        badges.append({"type": "badge", "label": salary_label(job["salary"], search_location).split(" ", 1)[1],
                       "variant": "info"})
    visa_badge = visa.badge_for(job, search_location)
    if visa_badge:
        badges.append({"type": "badge", "label": visa_badge, "variant": "info"})
    children: list[dict[str, Any]] = [
        {"type": "heading", "value": str(job.get("title", "")), "level": 3},
        {
            "type": "text",
            "value": " · ".join(x for x in [job.get("company"), job.get("location")] if x) or "UK",
            "style": "muted",
        },
        {"type": "group", "direction": "row", "gap": 1, "children": badges},
    ]
    if job.get("why"):
        children.append({"type": "text", "value": str(job["why"])})
    if job.get("source"):
        children.append({"type": "text", "value": f"via {job['source']}", "style": "muted"})
    url = str(job.get("url", ""))
    if url.startswith(("http://", "https://")):
        children.append({"type": "button", "label": "Apply ↗", "primary": True, "action": {"redirect": url}})
    return {"type": "group", "direction": "column", "gap": 1, "children": children}


def results_card(result: dict[str, Any], *, heading: str | None = None) -> tuple[str, dict[str, str]]:
    matches = result.get("matches") or []
    where = result.get("requested_location") or result.get("location")
    children: list[dict[str, Any]] = []
    for idx, job in enumerate(matches):
        if idx:
            children.append({"type": "divider"})
        children.append(_job_element(job, where))
    children.append(
        {
            "type": "group",
            "direction": "row",
            "gap": 1,
            "children": [
                {"type": "button", "label": label, "action": {"selection": {"action": action}}}
                for label, action in QUICK_ACTIONS
            ]
            + [{"type": "button", "label": "Refine search", "action": {"selection": {"action": "refine"}}}],
        }
    )
    if any(visa.badge_for(j, where) for j in matches):
        children.append({"type": "text", "value": visa.FOOTNOTE, "style": "muted"})
    if result.get("biggest_gap"):
        children.append({"type": "text", "value": f"💡 Biggest gap: {result['biggest_gap']}", "style": "muted"})
    root = {
        "type": "section",
        "title": f"Your top {len(matches)} · {result.get('role')} {where_phrase(result.get('location'))}",
        "subtitle": f"{result.get('mode', 'quick match')} · {scanned_line(result).strip('_.')}",
        "children": children,
    }
    return results_markdown(result, heading=heading), _metadata("custom", {"root": root})


def question_card(title: str, prompt: str, options: list[str], icons: dict[str, str] | None = None) -> dict[str, str]:
    """One guided-intake question: prompt text + one button per option (selection action 'intake').
    Card text is plain (no markdown), so ** is stripped; button labels get an emoji, the value stays plain."""
    icons = icons or {}
    children: list[dict[str, Any]] = [{"type": "text", "value": prompt.replace("**", "").replace("*", "")}]
    if options:
        children.append({
            "type": "group", "direction": "row", "gap": 1,
            "children": [{"type": "button", "label": f"{icons[o]} {o}" if icons.get(o) else o,
                          "action": {"selection": {"action": "intake", "value": o}}} for o in options],
        })
    return _metadata("custom", {"root": {"type": "section", "title": title, "children": children}})


def quick_actions_card(title: str = "What next?") -> dict[str, str]:
    """Fresh quick-action buttons, attached to replies that have no card (ASI:One locks a card after one tap)."""
    root = {"type": "section", "title": title, "children": [{
        "type": "group", "direction": "row", "gap": 1,
        "children": [{"type": "button", "label": label, "action": {"selection": {"action": action}}}
                     for label, action in QUICK_ACTIONS]
        + [{"type": "button", "label": "New search", "action": {"selection": {"action": "refine"}}}],
    }]}
    return _metadata("custom", {"root": root})
