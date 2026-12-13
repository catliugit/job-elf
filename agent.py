"""
Merry Shipmas Fetch.ai uAgents / Agentverse Starter.

Features:
- Immediate ChatAcknowledgement on every inbound ChatMessage
- Non-blocking Merry Shipmas telemetry via fetch_users_ping.track_shipmas_user(sender)
  (only on non-empty user text messages, never on empty session control frames)
- Hard 15-second SLA guard (asyncio.wait_for) with clean structured fallback
- Bounded in-memory multi-turn conversation history per sender
- Structured ASI:One response helper showing live model + latency proof
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import re
import os
import time
from collections import OrderedDict
from datetime import datetime, timezone
from typing import Awaitable, Callable, Sequence
from uuid import uuid4

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    pass

import places
import sources
import visa
from cards import question_card, quick_actions_card, results_card, search_form_card
from fetch_users_ping import track_shipmas_user
from llm_client import resolve_llm_config
from matcher import (SKILL_VOCAB, _LEVEL_WORDS, _biggest_gap, _level_from, _looks_like_role, _vocab_skills, find_matches,
                     jobs_phrase, keyword_score, level_ok, next_unseen, parse_request, results_markdown, salary_label,
                     where_phrase)

logging.basicConfig(level=logging.INFO, format="[%(levelname)s] %(name)s: %(message)s")
LOGGER = logging.getLogger("shipmas.fetch_agent")

_PLACEHOLDER_SEEDS = {
    "",
    "replace-with-a-unique-random-seed-phrase",
    "replace-with-a-random-seed-phrase",
    "shipmas-dev-seed-change-me",
}

_MAX_HISTORY_TURNS = 4
_MAX_HISTORY_SENDERS = 256
_HISTORY_TTL_SECONDS = 1800.0
_CONVERSATION_HISTORY: OrderedDict[str, tuple[float, list[dict[str, str]]]] = OrderedDict()


def _float_env(name: str, default: float) -> float:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        parsed = float(raw)
        return parsed if parsed > 0 else default
    except ValueError:
        return default


def _int_env(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        parsed = int(raw)
        return parsed if parsed > 0 else default
    except ValueError:
        return default


def is_placeholder_seed(seed: str) -> bool:
    cleaned = (seed or "").strip()
    return cleaned in _PLACEHOLDER_SEEDS or cleaned.startswith("replace-with-")


def _get_history(sender: str) -> list[dict[str, str]]:
    now = time.monotonic()
    entry = _CONVERSATION_HISTORY.get(sender)
    if not entry:
        return []
    ts, turns = entry
    if now - ts > _HISTORY_TTL_SECONDS:
        _CONVERSATION_HISTORY.pop(sender, None)
        return []
    _CONVERSATION_HISTORY.move_to_end(sender)
    return list(turns)


def _append_history(sender: str, user_text: str, reply_text: str) -> None:
    if not sender:
        return
    now = time.monotonic()
    turns = _get_history(sender)
    turns.append({"role": "user", "content": user_text[:600]})
    turns.append({"role": "assistant", "content": reply_text[:600]})
    turns = turns[-(2 * _MAX_HISTORY_TURNS) :]
    _CONVERSATION_HISTORY[sender] = (now, turns)
    _CONVERSATION_HISTORY.move_to_end(sender)
    while len(_CONVERSATION_HISTORY) > _MAX_HISTORY_SENDERS:
        _CONVERSATION_HISTORY.popitem(last=False)


def reset_history() -> None:
    _CONVERSATION_HISTORY.clear()
    _SENDER_STATE.clear()


# Per-sender Job Elf state: last search, ranked jobs, seen ids, pending delete, CV (<=600 chars).
_MAX_STATE_SENDERS = 256
_SENDER_STATE: OrderedDict[str, tuple[float, dict]] = OrderedDict()
_CV_MAX_CHARS = 600


def _get_state(sender: str) -> dict:
    entry = _SENDER_STATE.get(sender)
    if not entry or time.monotonic() - entry[0] > _HISTORY_TTL_SECONDS:
        _SENDER_STATE.pop(sender, None)
        return {}
    _SENDER_STATE.move_to_end(sender)
    return entry[1]


def _set_state(sender: str, state: dict) -> None:
    if not sender:
        return
    _SENDER_STATE[sender] = (time.monotonic(), state)
    _SENDER_STATE.move_to_end(sender)
    while len(_SENDER_STATE) > _MAX_STATE_SENDERS:
        _SENDER_STATE.popitem(last=False)


def forget_sender(sender: str) -> None:
    _SENDER_STATE.pop(sender, None)
    _CONVERSATION_HISTORY.pop(sender, None)


_MENTION_RE = re.compile(r"^(?:\s*@(?:agent1[0-9a-z]{20,}|[A-Za-z0-9_.-]+)[\s,:]*)+")


def strip_mentions(text: str) -> str:
    """ASI:One prefixes messages with '@<agent address or handle>'; drop it before routing."""
    return _MENTION_RE.sub("", text or "").strip()


def extract_user_text(content_items: Sequence[object]) -> str:
    """Extract non-empty text parts while ignoring session control frames."""
    text_parts: list[str] = []
    for item in content_items:
        item_type = getattr(item, "type", "")
        text = getattr(item, "text", None)
        if item_type == "text" and isinstance(text, str) and text.strip():
            text_parts.append(text.strip())
    return "\n".join(text_parts).strip()


def format_structured_reply(
    *,
    title: str,
    summary: str,
    actions: Sequence[str] = (),
    model: str = "unconfigured",
    latency_ms: int = 0,
    status: str = "completed",
    footer_extra: str = "",
) -> str:
    """Build a crisp structured reply readable in ASI:One chat cards."""
    lines = [
        f"### {title}",
        "",
        summary.strip(),
    ]
    if actions:
        lines.append("")
        lines.append("🧝 **Want more?**")
        for action in actions:
            lines.append(f"- {action}")
    lines.append("")
    extra = f" | {footer_extra}" if footer_extra else ""
    lines.append(f"`status: {status} | model: {model}{extra} | latency: {latency_ms} ms`")
    return "\n".join(lines)


HELP_TEXT = (
    "I'm **Job Elf** 🧝: tell me a role (and a city, if you like) in one line and I'll scan live jobs worldwide, "
    "then show your **top 10** matches (70%+ fit) with why each one fits and your biggest skill gap. "
    "Say **hi** and I'll ask you a few quick questions first.\n\n"
    "Try one of these:\n"
    "- *Data analyst jobs in London, SQL and Python*\n"
    "- *Junior graphic designer jobs in London, Figma*\n"
    "- *Software engineer jobs in Berlin, Python*"
)
NEED_SEARCH = "I don't have a recent search for you (I may have restarted). Let's find your jobs: say **hi**."
NO_ROLE_PROMPT = "What role are you after? e.g. Data analyst in London"
SEARCH_ACTIONS = [
    "Want a sharper % fit? Paste your CV or LinkedIn *About + Experience* text.",
    "Only **visa sponsors**, **remote only**, or another city? Just tell me.",
    "Want **events** near you, or **10 people to contact** at these companies?",
    "Say **more** to see the next matches, or **delete my data** any time.",
]
CV_PROMPT = (
    "Paste your CV, or your LinkedIn **About + Experience** sections, as text in this chat "
    "(or use the CV box in the form). I'll pull out your skills and level and re-rank for a personal % fit."
)
LINKEDIN_STEPS = (
    "I can't open LinkedIn links, but you can give me the same info in 30 seconds:\n\n"
    "1. On LinkedIn, go to **your profile**.\n"
    "2. Tap **More** → **Save to PDF**.\n"
    "3. Open the PDF, **copy all the text**.\n"
    "4. **Paste it here.**\n\n"
    "Or just copy your **About** and **Experience** sections and paste them here."
)
HELP_ACTIONS = [
    "Send one line: role + city + skills, e.g. *Junior graphic designer jobs in London, Figma and Adobe*.",
    "Paste a few lines of your CV after a search to sharpen the ranking.",
]

_GREETING_RE = re.compile(
    r"^\s*(?:hi|hello|hey|hiya|yo|howdy|good (?:morning|afternoon|evening)|help|start|menu|refine|"
    r"refine search|what can you do|who are you|what do you do|how does (?:this|it) work)\b[\s!?.]*$",
    re.IGNORECASE,
)
_TOP10_RE = re.compile(r"^\s*(?:top\s*10|top ten|show (?:me )?(?:the )?top\s*10|best 10|10 best)(?: jobs| matches)?\s*[!.?]*\s*$", re.I)
_MORE_RE = re.compile(r"^\s*(?:more|more jobs|show more|next|next 3|more please|see more)\s*[!.]*\s*$", re.I)
_DELETE_RE = re.compile(r"\b(?:delete my data|forget me|delete my info|erase my data|wipe my data)\b", re.I)
_LINKEDIN_RE = re.compile(r"(?:https?://)?(?:[a-z]{2,3}\.)?linkedin\.com/in/[^\s]*", re.I)
_CV_ASK_RE = re.compile(r"^\s*(?:paste my cv|paste cv|add my cv|my cv|cv)\s*[!.]*\s*$", re.I)
_EVENTS_RE = re.compile(r"^\s*(?:events|events near me)\s*[!.?]*\s*$", re.I)
_RECRUITERS_RE = re.compile(r"^\s*(?:recruiters|10 people to contact|people to contact)\s*[!.?]*\s*$", re.I)
_YES_RE = re.compile(r"^\s*(?:yes|y|yep|yeah|confirm|yes please|delete)\s*[!.]*\s*$", re.I)
_THANKS_WORDS = {"thanks", "thank", "you", "thx", "ty", "cheers", "ta", "great", "cool", "nice", "awesome", "perfect",
                 "brilliant", "lovely", "ok", "okay", "k", "kk", "got", "it", "lol", "haha", "bye", "goodbye", "see",
                 "ya", "cya", "so", "much", "a", "lot", "very", "wow", "sweet", "elf", "job", "good", "night",
                 "alright", "yay", "amazing", "helpful", "that's", "thats", "was", "is", "for", "the", "help", "u"}
_THANKS_CORE = {"thanks", "thank", "thx", "ty", "cheers", "ta", "great", "cool", "nice", "awesome", "perfect",
                "brilliant", "lovely", "ok", "okay", "k", "kk", "lol", "haha", "bye", "goodbye", "cya", "wow", "sweet",
                "alright", "yay", "amazing", "helpful"}
_CHAT_RE = re.compile(
    r"^\s*(?:who|what|what's|whats|why|how|when|where's|can you|could you|will you|would you|do you|are you|"
    r"is (?:it|this|that)|tell me|ignore|forget|write|say|i don'?t know|idk|dunno|not sure|you're|youre|you are|"
    r"lol|haha|hmm+|asdf\w*|test(?:ing)?)\b", re.I)


def _is_thanks(text: str) -> bool:
    """'thanks!', 'thank you so much', 'lol ok', 'cool, cheers', 'bye' (an acknowledgement, not a request)."""
    words = re.findall(r"[a-z']+", (text or "").lower())
    return 0 < len(words) <= 7 and set(words) <= _THANKS_WORDS and bool(set(words) & _THANKS_CORE)


def _is_chitchat(text: str) -> bool:
    """Small talk or an off-topic question with no job title or place in it ('tell me a joke', 'who made you?')."""
    t = (text or "").strip()
    if not t or len(t) > 200:
        return False
    if _is_thanks(t) or _GREETING_RE.match(t) or _CHAT_RE.match(t):
        return True
    return t.endswith("?") and not parse_request(t).get("role")


def _reply(title: str, text: str, actions=(), *, model: str = "none", status: str = "completed",
           footer_extra: str = "", metadata: dict | None = None, latency_ms: int = 0) -> dict:
    return {
        "title": title,
        "text": text,
        "actions": list(actions),
        "model": model,
        "status": status,
        "footer_extra": footer_extra,
        "metadata": metadata,
        "latency_ms": latency_ms,
    }


def _help_reply(prefix: str = "") -> dict:
    text = f"{prefix}\n\n{HELP_TEXT}" if prefix else HELP_TEXT
    return _reply("Job Elf · Find jobs that fit you", text, HELP_ACTIONS, metadata=_start_card())


def _start_card() -> dict:
    """The first guided question (region bubbles); tapping one starts the intake even without saved state."""
    return _intake_question("continent", {})["metadata"]


def _form_metadata() -> dict:
    return search_form_card()[1]


def _results_metadata(result: dict) -> dict:
    return results_card(result)[1]


def _parse_payload(text: str):
    if text.startswith("{"):
        try:
            data = json.loads(text)
            if isinstance(data, dict):
                return data
        except json.JSONDecodeError:
            pass
    return None


def _is_linkedin_only(text: str) -> bool:
    """A linkedin.com/in/... URL with little else (we never fetch LinkedIn)."""
    return bool(_LINKEDIN_RE.search(text)) and len(_LINKEDIN_RE.sub("", text).strip()) <= 60


def _extras_reply(kind: str, state: dict, text: str = "") -> dict:
    """'events' / 'recruiters' quick actions. Friendly 'coming soon' when extras.py isn't available."""
    try:
        import extras
    except ImportError:
        extras = None
    if extras is None:
        what = "Events near you" if kind == "events" else "10 people to contact"
        return _reply(f"Job Elf · {what} is coming soon",
                      f"**{what}** is coming soon 🧝. For now I can rank your top 3 live jobs.",
                      ["Reply **more** for the next 3.", "Send a new one-liner to search another role or city."])
    builder = extras.events_reply if kind == "events" else extras.recruiters_reply
    kwargs = {"default_role": state.get("role"), "default_city": _home_place(state)}
    if kind == "recruiters":
        kwargs["companies"] = [j.get("company") for j in state.get("ranked", [])[:10] if j.get("company")]
    out = builder(text, **kwargs)
    body = re.sub(r"^\s*#{1,6}[^\n]*\n+", "", out["markdown"], count=1)  # title is added by _reply
    return _reply(out["title"], body, ["Send a new one-liner to search jobs."])


def _remote_location(country: str | None) -> str:
    """Search location for remote jobs open to `country`: 'Remote UK', 'Remote Germany', or 'Remote' (worldwide)."""
    if not country:
        return "Remote"
    return "Remote " + re.sub(r"^the\s+", "", places.country_display(country))


def _home_country(state: dict) -> str:
    """The country the user chose (kept in state), else worked out from the last searched place."""
    if state.get("country") is not None:
        return state.get("country") or ""
    loc = str(state.get("location") or "")
    if places.is_remote(loc):
        return places.remote_country(loc) or ""
    return (places.country_of(loc) or "") if loc else ""


def _home_place(state: dict) -> str | None:
    """Where the user lives/wants to work (for events and people), even while viewing remote results."""
    loc = state.get("location")
    city = state.get("city")
    if city and not places.is_remote(city):
        return city
    if loc and not places.is_remote(loc):
        return re.sub(r"^the\s+", "", loc)
    return (re.sub(r"^the\s+", "", places.country_display(state["country"]))
            if state.get("country") else None) or loc


def _shown_role(state: dict) -> str | None:
    """The role the saved results are for: a same-family fallback search, else the user's own role."""
    return state.get("search_role") or state.get("role")


def _search_place(state: dict) -> str | None:
    """The place the last search actually covered (None for remote or anywhere searches)."""
    loc = str(state.get("location") or "").strip()
    if not loc or places.is_remote(loc):
        return None
    return re.sub(r"^the\s+", "", places.country_display(loc) if places.is_country(loc) else loc)


def _remote_reply(sender: str, state: dict, country: str | None = None) -> dict:
    """Remote roles open to the user's chosen country (never on-site jobs, never 'UK' for a non-UK user)."""
    if not state.get("role"):
        return _help_reply("Tell me the role first, e.g. *Data analyst, remote*.")
    country = _home_country(state) if country is None else country
    request = {"role": state["role"], "location": _remote_location(country), "level": state.get("level"),
               "skills": list(state.get("skills", [])), "years": None}
    return _place_search(sender, request, state, cv_text=state.get("cv", ""))


def _form_search_reply(sender: str, payload: dict, state: dict) -> dict:
    """Form submit: optional CV text sharpens skills/level the same way pasted CV text does."""
    request = parse_request(payload)
    cv_text = str(payload.get("cv") or "").strip()
    if cv_text and request.get("role"):
        request["skills"] = list(dict.fromkeys(list(request.get("skills") or []) + _vocab_skills(cv_text[:4000])))[:8]
        request["level"] = request.get("level") or _level_from(cv_text[:4000], None)
    return _search_reply(sender, request, state, cv_text=cv_text if request.get("role") else "")


def _auto_extras(state: dict) -> str:
    """Appended to every result: 10 people to contact + 3 events, so nobody has to tap a button."""
    try:
        import extras
    except ImportError:
        return ""
    out = []
    role, city = state.get("role"), _home_place(state)
    try:
        companies = [j.get("company") for j in (state.get("ranked") or [])[:10] if j.get("company")]
        # people: where the jobs shown are (a city search widened to the whole country -> that country)
        rec = extras.recruiters_reply("", companies, default_role=role, default_city=_search_place(state) or city)["markdown"]
        people = [l for l in rec.splitlines() if re.match(r"^\s*\d+\.\s*\[", l)][:10]
        if people:
            links = [re.sub(r"^\s*\d+\.\s*", "", l) for l in people]
            out.append("👥 **People to contact:** " + " · ".join(links))
    except Exception:  # noqa: BLE001
        pass
    try:
        ev = extras.events_reply("", None, default_role=role, default_city=city)["markdown"]
        evs = [l for l in ev.splitlines() if re.match(r"^\s*(?:\d+\.|[-*])\s*\[", l)][:3]
        if evs:
            links = [re.sub(r"^\s*(?:\d+\.|[-*])\s*", "", l) for l in evs]
            out.append("📅 **Events near you:** " + " · ".join(links))
    except Exception:  # noqa: BLE001
        pass
    return ("\n\n" + "\n\n".join(out)) if out else ""


def _keep_cv(new_state: dict, state: dict, cv_text: str = "") -> None:
    """Carry the CV (short copy) and the skills pulled from the whole CV into the next state."""
    if cv_text and cv_text[:_CV_MAX_CHARS] != state.get("cv"):
        new_state["cv"], new_state["cv_skills"] = cv_text[:_CV_MAX_CHARS], _vocab_skills(cv_text[:20000])
    elif state.get("cv"):
        new_state["cv"] = state["cv"]
        new_state["cv_skills"] = state.get("cv_skills") or _vocab_skills(state["cv"])


def _search_reply(sender: str, request, state: dict, cv_text: str = "", note: str = "") -> dict:
    strict = request.get("strict_place") if isinstance(request, dict) else None
    remote_for = request.get("remote_for") if isinstance(request, dict) else None
    result = find_matches(request)
    if remote_for is not None:  # only remote jobs open to the user's country; never on-site or other countries
        kept = [j for j in result.get("ranked") or [] if places.remote_open_to(j.get("location", ""), remote_for or None)]
        result["ranked"], result["matches"] = kept, kept[:3]
        result["location"], result["widened"] = request.get("location"), False
        if not kept and not result.get("error"):
            result["error"] = "no_results"
    elif not (request.get("location") if isinstance(request, dict) else None) and result.get("ranked"):
        # anywhere: strong matches first; among them remote roles anyone can take, then other remote roles,
        # then on-site jobs (an on-site job abroad never leads a 'Remote / anywhere' list)
        def _tier(j: dict) -> int:
            loc = j.get("location", "")
            return 0 if places.remote_open_to(loc) else (1 if places.is_remote(loc) else 2)

        result["ranked"] = sorted(result["ranked"], key=lambda j: ((_job_fit(j) or 0) < TOP10_MIN_FIT, _tier(j)))
        for j in result["ranked"]:  # an on-site job abroad is labelled as such in an 'anywhere' list
            if _tier(j) == 2 and "on-site" not in str(j.get("why") or ""):
                j["why"] = (str(j.get("why") or "").rstrip() + " · on-site").lstrip(" ·")
        result["matches"] = result["ranked"][:3]
        strong_tiers = {_tier(j) for j in result["ranked"] if (_job_fit(j) or 0) >= TOP10_MIN_FIT
                        and level_ok(result.get("level"), j.get("title", ""), result.get("role") or "")}
        if strong_tiers == {2}:  # say so up front instead of letting an on-site job abroad pass as 'remote'
            note = " ".join(n for n in (note, f"No strong remote {result['role']} jobs right now, so these are "
                                              f"on-site (check the location before you apply).") if n)
    if strict:  # only jobs in the place the user picked; never top up with other cities or countries
        kept = [j for j in result.get("ranked") or [] if _in_place(j, strict, request.get("strict_country"))]
        result["ranked"], result["matches"] = kept, kept[:3]
        result["location"], result["widened"] = strict, False
        if not kept and not result.get("error"):
            result["error"] = "no_results"
    # a same-family fallback ('brand designer' for 'Graphic designer') is for this search only: the user's own
    # role stays saved, so 'more' pages this result and a later refinement searches what they asked for
    saved_role = (request.get("user_role") if isinstance(request, dict) else None) or result["role"]
    error = result.get("error")
    footer = f"path: {result['path']} | scanned {result.get('n_scanned') or result['n_jobs']} live jobs"
    model = result.get("model") or ("quick match" if result["path"] == "quick" else "none")
    if error == "no_role":
        return _help_reply(NO_ROLE_PROMPT)
    if error == "missing_keys":
        return _reply(
            "Job Elf · Live job feed not connected yet",
            "I can't reach any job sources right now. Send your one-liner again in a minute and I'll rank your top 3.",
            ["Try again in a few minutes."],
            status="needs_setup", footer_extra=footer, latency_ms=result["latency_ms"],
        )
    if error == "source_error":
        return _reply(
            "Job Elf · Job feed is slow right now",
            "The live job feed didn't answer in time, so I stopped rather than keep you waiting.",
            ["Send the same line again in a few seconds."],
            status="fallback_source", footer_extra=footer, latency_ms=result["latency_ms"],
        )
    if error == "no_results" or not result["matches"]:
        if isinstance(request, dict) and (remote_for is None or not state.get("role")):  # remember the search so "remote only" etc. still work
            for k in ("ranked", "seen", "search_role"):
                state.pop(k, None)
            state.pop("no_strong", None)
            state.pop("sponsors_only", None)
            state.update({"role": saved_role, "location": result.get("requested_location"),
                          "skills": result.get("skills") or [], "level": result.get("level"), "no_results": True,
                          "city": request.get("home_city", state.get("city")),
                          "country": request.get("home_country", state.get("country"))})
            _keep_cv(state, state, cv_text)  # a CV is never thrown away because the place has no jobs
            _set_state(sender, state)
        return _reply(
            "Job Elf · No live matches",
            f"I couldn't find any live **{jobs_phrase(result['role'], result['location'])}** posted in the last 3 weeks, "
            f"and I won't pad your results with jobs you can't take.",
            ["Try a broader title (e.g. 'analyst' instead of 'junior BI analyst').", "Try another city or **remote only**."],
            status="no_results", footer_extra=footer, latency_ms=result["latency_ms"],
        )

    # 70%+ fit, and never above the user's level: a junior never sees Senior/Lead/Manager roles, a 2-4 years
    # user never sees Head/Director/Principal roles (unless their own role names that level)
    strong = [j for j in result["ranked"] if (_job_fit(j) if _job_fit(j) is not None else TOP10_MIN_FIT) >= TOP10_MIN_FIT
              and level_ok(result.get("level"), j.get("title", ""), result.get("role") or "")]
    if not strong:  # the top list promises 70%+ fit: never pad it with weak or off-role matches
        for k in ("ranked", "seen", "no_results", "sponsors_only", "search_role"):
            state.pop(k, None)
        state.update({"role": saved_role, "location": result.get("requested_location"),
                      "skills": result.get("skills") or [], "level": result.get("level"), "no_strong": True,
                      "city": request.get("home_city", state.get("city")) if isinstance(request, dict) else state.get("city"),
                      "country": (request.get("home_country", state.get("country")) if isinstance(request, dict)
                                  else state.get("country"))})
        _keep_cv(state, state, cv_text)
        _set_state(sender, state)
        return _no_strong_reply(state, note=note, footer=footer, latency_ms=result["latency_ms"])
    result = {**result, "ranked": strong}

    new_state = {
        "role": saved_role,
        "search_role": result["role"],  # the role these results are for (a fallback role, or the user's own)
        "location": result["requested_location"],
        "skills": result["skills"],
        "level": result["level"],
        "ranked": result["ranked"],
        "seen": [j["id"] for j in result["matches"]],
        "mode": result["mode"],
        "n_jobs": result["n_jobs"],
        "n_scanned": result.get("n_scanned", 0),
        "n_sources": result.get("n_sources", 0),
        "model": model,
        "path": result["path"],
        # the place the user chose stays in state, even while showing remote results
        "city": request.get("home_city", state.get("city")) if isinstance(request, dict) else state.get("city"),
        "country": request.get("home_country", state.get("country")) if isinstance(request, dict) else state.get("country"),
    }
    _keep_cv(new_state, state, cv_text)
    picked = _pick_top10(strong)
    result = {**result, "matches": picked, "biggest_gap": _biggest_gap(picked)}
    # one job per company on a page. When fewer than 10 show, the only other strong jobs are a 2nd role at a
    # company already shown ("more" shows those); repeats (same company + title, a 3rd job) are marked seen
    every = len(picked) < 10
    later = _second_roles(strong, picked) if every else []
    later_ids = {j["id"] for j in later}
    new_state["seen"] = [j["id"] for j in strong if j["id"] not in later_ids] if every else [j["id"] for j in picked]
    tail = (" · say **more** for other roles at these companies" if later else
            " · that's every one live right now") if every else ""
    if len(picked) >= 3:
        heading = (f"🎯 **Your top {len(picked)} {jobs_phrase(result['role'], result['location'])}** · all {TOP10_MIN_FIT}%+ fit"
                   + tail)
    else:  # 1-2 strong matches: show just those, never pad the top list with weaker ones
        heading = (f"🎯 **{len(picked)} {jobs_phrase(result['role'], result['location'], len(picked))}** "
                   f"at {TOP10_MIN_FIT}%+ fit" + tail)
    _set_state(sender, new_state)
    n_shown = len(result["matches"])
    extras_md = _auto_extras(new_state)
    if extras_md:
        note = (note + "\n\n" if note else "")  # keep any location note first

    return _reply(
        (f"Job Elf · Top {n_shown} {jobs_phrase(result['role'], result['location'])}" if n_shown != 1 else
         f"Job Elf · Top match: {jobs_phrase(result['role'], result['location'], 1)}"),
        (f"_{note.strip()}_\n\n" if note.strip() else "") + results_markdown(result, heading=heading) + extras_md,
        SEARCH_ACTIONS,
        model=model,
        footer_extra=footer,
        metadata=_results_metadata(result),
        latency_ms=result["latency_ms"],
    )


TOP10_MIN_FIT = 70
_TOP10_PREFIX_RE = re.compile(r"^\s*(?:show (?:me )?(?:the )?)?(?:top\s*10|top ten|best 10|10 best)\s+(?:of\s+)?(?=\S)", re.I)


def _job_fit(j: dict):
    fit = j.get("score") if j.get("score") is not None else j.get("fit")
    try:
        return int(fit)
    except (TypeError, ValueError):
        return None


def _strong_capped(ranked: list) -> list:
    """TOP10_MIN_FIT%+ jobs, max 2 per company, no repeated company + title, order kept."""
    return [j for j in _cap_per_company(ranked) if _job_fit(j) is None or _job_fit(j) >= TOP10_MIN_FIT]


def _pick_top10(ranked: list) -> list:
    """Up to 10 jobs with TOP10_MIN_FIT%+ fit, one per company (a company's best job), order kept."""
    from matcher import company_stem
    firsts, stems = [], set()
    for j in _strong_capped(ranked):
        stem = company_stem(j.get("company", "")) or str(j.get("id"))
        if stem not in stems:
            stems.add(stem)
            firsts.append(j)
    return firsts[:10]


def _second_roles(ranked: list, picked: list) -> list:
    """Strong 2nd jobs at companies in `picked` (left out of a one-per-company page; 'more' shows them)."""
    ids = {j["id"] for j in picked}
    return [j for j in _strong_capped(ranked) if j["id"] not in ids]


def _no_strong_reply(state: dict, note: str = "", footer: str = "", latency_ms: int = 0) -> dict:
    """Nothing at 70%+ fit: say so plainly, show no weak jobs, keep the search so the buttons still work."""
    role = state.get("role") or "your search"
    where = state.get("location") or "anywhere + remote"
    text = (f"None of the live **{jobs_phrase(role, where)}** reach {TOP10_MIN_FIT}% fit for you right now, "
            f"and I won't pad your results with weak or off-role matches.")
    if note.strip():
        text = f"_{note.strip()}_\n\n" + text
    return _reply(f"Job Elf · No {TOP10_MIN_FIT}%+ matches yet", text,
                  ["Paste your CV so I can score you properly.",
                   "Try a broader title, a nearby city, or **remote only**."],
                  status="no_results", footer_extra=footer, latency_ms=latency_ms,
                  metadata=quick_actions_card("🧝 What next?"))


def _nothing_live_reply(state: dict, kind: str = "") -> dict:
    """Follow-up tap after a search that found NO live jobs at all: say so (never 'below 70% fit')."""
    role = state.get("role") or "your search"
    where = state.get("location") or "anywhere + remote"
    what = {"sponsors": "check against the UK visa sponsor register", "more": "show more of",
            "top10": "rank"}.get(kind, "show")
    return _reply(f"Job Elf · No live {role} jobs to {what.split()[0]}",
                  f"There are no live **{jobs_phrase(role, where)}** right now, so there's nothing to {what}.",
                  ["Say **remote only**, or try another city.", "Or send a broader or related job title."],
                  status="no_results", metadata=quick_actions_card("🧝 What next?"))


def _no_ranked_reply(state: dict, kind: str) -> dict:
    if state.get("no_results"):
        return _nothing_live_reply(state, kind)
    return _no_strong_reply(state) if state.get("role") else _help_reply(NEED_SEARCH)


def _sponsor_words(state: dict) -> str:
    return " at UK visa sponsors" if state.get("sponsors_only") else ""


def _top10_reply(state: dict) -> dict:
    """Up to 10 matches with TOP10_MIN_FIT%+ fit from the sender's last search (deduped by company + title)."""
    ranked = state.get("ranked") or []
    if not ranked:
        return _no_ranked_reply(state, "top10")
    picked = _pick_top10(ranked)
    role = _shown_role(state) or "your search"
    where = state.get("location") or "anywhere + remote"
    if not picked:
        return _no_strong_reply(state)
    lines = []
    for i, j in enumerate(picked, start=1):
        bits = [b for b in (j.get("company"), j.get("location")) if b]
        fit = _job_fit(j)
        fit_txt = f" · **{fit}% fit**" if fit is not None else ""
        sal = f" · {salary_label(j['salary'], where)}" if j.get("salary") else ""
        badge = ""
        try:
            label = visa.badge_for(j, where) if visa.is_loaded() else None
            badge = f" · {label}" if label else ""
        except Exception:  # noqa: BLE001
            badge = ""
        link = f" · [Apply ↗]({j['url']})" if j.get("url") else ""
        lines.append(f"{i}. **{j.get('title', 'Job')}** · {' · '.join(bits)}{fit_txt}{sal}{badge}{link}")
    n = len(picked)
    sp = _sponsor_words(state)
    head = (f"Your top 10 **{jobs_phrase(role, where)}{sp}**, all {TOP10_MIN_FIT}%+ fit:" if n == 10 else
            f"**{n} {jobs_phrase(role, where, n)}{sp}** hit{'s' if n == 1 else ''} {TOP10_MIN_FIT}%+ fit right now "
            + ("(one per company; I don't pad the list with weak matches):" if _second_roles(ranked, picked) else
               "(that's every one; I don't pad the list with weak matches):"))
    actions = ["Reply **events** for events near you, or **recruiters** for 10 people to contact."]
    if n < 10:
        actions.insert(0, "For more, say **remote only**, try a nearby city, or paste your CV.")
    else:
        actions.append("Send a new one-liner to search another role or city.")
    card = _results_metadata({"role": role, "location": where, "matches": picked,
                              "mode": state.get("mode", "quick match"), "n_jobs": state.get("n_jobs", 0),
                              "n_scanned": state.get("n_scanned", 0), "n_sources": state.get("n_sources", 0)})
    return _reply(f"Job Elf · Top {n} {role} jobs{sp} ({TOP10_MIN_FIT}%+ fit)" if n != 1 else
                  f"Job Elf · Your best {role} match{sp} ({TOP10_MIN_FIT}%+ fit)",
                  head + "\n\n" + "\n".join(lines) + _auto_extras({**state, "ranked": picked}), actions, metadata=card)


def _cap_per_company(jobs: list, cap: int = 2) -> list:
    """Max `cap` jobs per company (and no repeated company + title), order kept."""
    from matcher import company_stem
    out, per, seen = [], {}, set()
    for j in jobs:
        stem = company_stem(j.get("company", ""))
        key = (stem, re.sub(r"\W+", " ", str(j.get("title", "")).lower()).strip())
        if key in seen or per.get(stem, 0) >= cap:
            continue
        seen.add(key)
        per[stem] = per.get(stem, 0) + 1
        out.append(j)
    return out


def _sponsors_reply(sender: str, state: dict) -> dict:
    """Re-filter the last ranked results to UK visa sponsors (licensed first); top 3, 'more' continues."""
    ranked = state.get("ranked") or []
    if not ranked:
        return _no_ranked_reply(state, "sponsors")
    if not visa.is_loaded():
        return _reply("Job Elf · Sponsor register loading",
                      "The UK visa sponsor register is still loading. Try again in a minute.",
                      ["Reply **visa sponsors** again shortly."])
    role = _shown_role(state) or "your search"
    where = state.get("location") or ""
    if not visa.search_is_uk(where):
        return _reply("Job Elf · Visa sponsor data covers the UK only",
                      f"My visa sponsor data is the **UK** Home Office register, so it only applies to UK jobs. "
                      f"It can't tell you which **{jobs_phrase(role, where)}** sponsor visas.",
                      ["Search a UK city (e.g. *" + role + " jobs in London*), then tap **Visa sponsors only**."])
    filtered = _cap_per_company(visa.filter_sponsors(ranked))
    if not filtered:
        return _reply(f"Job Elf · No visa sponsors in your {role} results",
                      f"None of your current **{role}** matches are at companies on the UK sponsor register.",
                      ["Try a broader role or another UK city, then tap **Visa sponsors only**."])
    state["ranked"], state["sponsors_only"] = filtered, True  # top 10 / more now say the filter is on
    batch = next_unseen(filtered, [])  # one per company first, like "more"
    state["seen"] = [j["id"] for j in batch]
    _set_state(sender, state)
    result = {
        "role": role, "location": state.get("location") or "UK", "matches": batch,
        "mode": state.get("mode", "quick match"), "n_jobs": state.get("n_jobs", 0),
        "n_scanned": state.get("n_scanned", 0), "n_sources": state.get("n_sources", 0),
        "biggest_gap": _biggest_gap(batch),
    }
    heading = f"Top {len(batch)} of {len(filtered)} **{role}** jobs at UK visa sponsors:"
    return _reply(f"Job Elf · {role} jobs at visa sponsors", results_markdown(result, heading=heading),
                  SEARCH_ACTIONS, model=state.get("model", "none"), metadata=_results_metadata(result))


def _more_reply(sender: str, state: dict) -> dict:
    started = time.perf_counter()
    if not state.get("ranked"):
        return _no_ranked_reply(state, "more")
    batch = next_unseen(state["ranked"], state.get("seen", []))
    footer = f"path: {state.get('path', 'quick')} | scanned {state.get('n_scanned') or state.get('n_jobs', 0)} live jobs"
    if not batch:
        return _reply(
            "Job Elf · That's every live match",
            f"That's every live {TOP10_MIN_FIT}%+ match for **{jobs_phrase(_shown_role(state), state.get('location') or 'anywhere + remote')}"
            f"{_sponsor_words(state)}** right now.",
            ["Send a new one-liner to search a different role or city."],
            model=state.get("model", "none"), footer_extra=footer,
        )
    state["seen"] = list(state.get("seen", [])) + [j["id"] for j in batch]
    _set_state(sender, state)
    result = {
        "role": _shown_role(state),
        "location": state.get("location") or "anywhere + remote",
        "matches": batch,
        "mode": state.get("mode", "quick match"),
        "n_jobs": state.get("n_jobs", 0),
        "n_scanned": state.get("n_scanned", 0),
        "n_sources": state.get("n_sources", 0),
        "biggest_gap": _biggest_gap(batch),
    }
    heading = f"Next {len(batch)} **{jobs_phrase(result['role'], result['location'], len(batch))}{_sponsor_words(state)}**:"
    return _reply(
        f"Job Elf · More {result['role']} jobs",
        results_markdown(result, heading=heading),
        SEARCH_ACTIONS,
        model=state.get("model", "none"),
        footer_extra=footer,
        metadata=_results_metadata(result),
        latency_ms=int((time.perf_counter() - started) * 1000),
    )


_CV_HEADER_RE = re.compile(r"^\s*[A-Z][\w'’.-]+(?:\s+[A-Z][\w'’.-]+){1,3}\s*[-–—|,]\s*\S")


def _looks_like_cv(text: str) -> bool:
    text = str(text or "")
    if re.match(r"^\s*(?:my\s+)?(?:cv|resume)\s*[:\-]", text, re.I):
        return True
    lines = [ln for ln in text.splitlines() if ln.strip()]
    n_skills = len(_vocab_skills(text[:20000]))
    if len(text) > 350:
        head = text[:250]
        if len(lines) <= 1 and re.search(r"\b(?:jobs?|roles?|positions?|vacanc(?:y|ies))\b", head, re.I) \
                and parse_request(head).get("role"):
            return False  # a long one-line search ('Data analyst jobs in Manchester, SQL ... 🎄🎄🎄')
        return len(lines) >= 2 or n_skills >= 2 or bool(_cv_role(text))
    # a short multi-line CV: 'Tom Okafor - Registered Nurse\nLeeds, UK\n\nRegistered Nurse (NMC) with 6 years...'
    if len(lines) >= 2 and len(text) >= 150 and (n_skills >= 3 or (_CV_HEADER_RE.match(lines[0]) and n_skills >= 1)):
        return True
    # a short "about me": "I'm a data analyst with 3 years in SQL, Python, Tableau..."
    return len(text) > 120 and bool(re.match(r"^\s*(?:i am|i'm|im)\b", text, re.I)) and n_skills >= 3


def _tidy_role(role: str) -> str:
    """'Data Analyst' -> 'Data analyst'; acronyms stay ('UX designer')."""
    words = [w if (w.isupper() and len(w) > 1) else w.lower() for w in role.split()]
    s = " ".join(words)
    return s[:1].upper() + s[1:]


def _cv_role(text: str) -> str | None:
    """The job title in a CV header ('Jane Smith - Data Analyst', 'Tom Lee, UX / Product Designer, Berlin'),
    never the person's name. Only the first few lines count; an 'I'm a data analyst...' about-me works too."""
    lines = [ln.strip() for ln in str(text or "").splitlines() if ln.strip()][:4]
    for line in lines:
        line = re.sub(r"^\s*(?:my\s+)?(?:cv|resume)\s*[:\-]\s*", "", line, flags=re.I)
        if len(line) > 160:
            m = _IAM_TITLE_RE.match(line)
            line = m.group(1) if m else ""
        for seg in re.split(r"\s+[-–—]\s+|[|•·,;()]|\s[-–—]|[-–—]\s", line):
            for part in reversed([p.strip(" .:") for p in seg.split("/")]):  # "UX / Product Designer" -> Product Designer
                if not part or len(part.split()) > 6 or re.search(r"[@\d]", part):
                    continue
                role = (parse_request(part).get("role") or "").strip()
                if role and len(role.split()) <= 5 and not parse_request(part).get("location"):
                    return _tidy_role(role)
    return None


_IAM_TITLE_RE = re.compile(r"^\s*(?:i am|i'm|im)\s+(?:an?\s+)?(.{3,60}?)(?=\s+(?:with|in|at|based|looking|who)\b|[,.;]|$)", re.I)


def _cv_profile(text: str) -> dict:
    """What a pasted CV tells us: header job title, header city, skills from the WHOLE text, level."""
    text = str(text or "")
    header = "\n".join([ln for ln in text.splitlines() if ln.strip()][:4])
    years = re.search(r"(\d{1,2})\s*\+?\s*(?:years?|yrs?)", text, re.I)
    return {"role": _cv_role(text),
            "location": parse_request(header).get("location") if "\n" in text.strip() else None,
            "skills": _vocab_skills(text[:20000]),  # skills before the text is cut down for storage
            "level": _level_from(header, int(years.group(1)) if years else None)}


def _save_cv(state: dict, text: str) -> dict:
    """Keep the CV (short copy) and the skills pulled from all of it; returns the CV profile."""
    profile = _cv_profile(text)
    state["cv"] = str(text)[:_CV_MAX_CHARS]
    state["cv_skills"] = profile["skills"]
    return profile


def _same_role_family(a: str, b: str) -> bool:
    """'Data analyst' ~ 'Senior data analyst' ~ 'BI analyst'; 'Registered nurse' is not 'Data analyst'."""
    wa = {w for w in re.findall(r"[a-z]+", (a or "").lower()) if len(w) > 2}
    wb = {w for w in re.findall(r"[a-z]+", (b or "").lower()) if len(w) > 2}
    return bool(wa & wb) or not wa or not wb



# ---------- Guided intake: country -> city -> experience -> role -> optional CV, then search ----------
INTAKE_STEPS = ("continent", "country", "city", "sector", "role", "level", "cv")
CONTINENT_BUTTONS = ["Europe", "North America", "Asia", "Oceania", "Latin America", "Africa", "Middle East", "Remote / anywhere"]
CONTINENT_COUNTRIES = {
    "europe": ["United Kingdom", "Germany", "Netherlands", "France", "Ireland", "Spain", "Poland"],
    "north america": ["United States", "Canada", "Mexico"],
    "asia": ["India", "Singapore", "Japan", "Hong Kong", "Philippines"],
    "oceania": ["Australia", "New Zealand"],
    "latin america": ["Brazil", "Mexico", "Argentina", "Colombia"],
    "africa": ["South Africa", "Nigeria", "Kenya", "Egypt"],
    "middle east": ["United Arab Emirates", "Saudi Arabia", "Israel", "Qatar"],
}
CITY_BUTTONS = {
    "united kingdom": ["London", "Manchester", "Edinburgh", "Bristol", "Birmingham"],
    "uk": ["London", "Manchester", "Edinburgh", "Bristol", "Birmingham"],
    "united states": ["New York", "San Francisco", "Austin", "Seattle", "Chicago"],
    "usa": ["New York", "San Francisco", "Austin", "Seattle", "Chicago"],
    "canada": ["Toronto", "Vancouver", "Montreal"],
    "germany": ["Berlin", "Munich", "Hamburg"],
    "netherlands": ["Amsterdam", "Rotterdam", "Utrecht"],
    "france": ["Paris", "Lyon"],
    "ireland": ["Dublin", "Cork"],
    "spain": ["Madrid", "Barcelona"],
    "poland": ["Warsaw", "Krakow"],
    "india": ["Bangalore", "Mumbai", "Delhi", "Hyderabad"],
    "singapore": ["Singapore"],
    "japan": ["Tokyo", "Osaka"],
    "australia": ["Sydney", "Melbourne", "Brisbane"],
    "new zealand": ["Auckland", "Wellington"],
    "brazil": ["São Paulo", "Rio de Janeiro"],
    "united arab emirates": ["Dubai", "Abu Dhabi"],
    "south africa": ["Cape Town", "Johannesburg"],
}
LEVEL_BUTTONS = ["0-1 years", "2-4 years", "5+ years"]
ROLE_BUTTONS = ["Tech & engineering", "Data & AI", "Design & creative", "Product", "Marketing & sales",
                "Finance", "Healthcare", "Education", "Operations & HR", "Retail & hospitality"]
SECTOR_ROLES = {
    "tech & engineering": ["Software engineer", "Frontend developer", "Backend engineer", "DevOps engineer", "QA engineer"],
    "data & ai": ["Data analyst", "Data scientist", "Data engineer", "Machine learning engineer", "BI analyst"],
    "design & creative": ["Graphic designer", "UX designer", "Product designer", "Content creator", "Copywriter"],
    "product": ["Product manager", "Product owner", "Product analyst", "Project manager"],
    "marketing & sales": ["Marketing manager", "Social media manager", "Growth marketer", "Account executive", "Sales"],
    "finance": ["Financial analyst", "Accountant", "Investment analyst", "Risk analyst"],
    "healthcare": ["Nurse", "Pharmacist", "Care assistant", "Doctor", "Physiotherapist"],
    "education": ["Teacher", "Teaching assistant", "Tutor", "Lecturer"],
    "operations & hr": ["Operations manager", "Recruiter", "HR manager", "Office manager", "Customer success"],
    "retail & hospitality": ["Store manager", "Sales assistant", "Barista", "Chef", "Hotel manager"],
}
_SKIP_RE = re.compile(r"^\s*(?:skip|no|none|nope|n/?a|any|any city|anywhere|next|no thanks|"
                      r"skip[,\s-]*show (?:me )?(?:my )?jobs|show (?:me )?(?:my )?jobs)\s*[.!]*\s*$", re.I)
_SHOW_JOBS_RE = re.compile(r"^\s*(?:skip|skip[,\s-]*show (?:me )?(?:my )?jobs|show (?:me )?(?:my )?jobs)\s*[.!]*\s*$", re.I)
_ANYWHERE_RE = re.compile(r"\b(?:remote|anywhere|worldwide|any country|global)\b", re.I)
_HELLO_RE = re.compile(r"^\s*(?:hi|hello|hey|hiya|yo|howdy|good (?:morning|afternoon|evening)|start)\b[\s!?.]*$", re.I)
_CANCEL_RE = re.compile(r"^\s*(?:cancel|stop|restart|start over|reset)\s*[.!]*\s*$", re.I)


BUTTON_ICONS = {
    "Europe": "🇪🇺", "North America": "🌎", "Asia": "🌏", "Oceania": "🦘", "Latin America": "🌴", "Africa": "🌍",
    "Middle East": "🕌", "Remote / anywhere": "🏠",
    "United Kingdom": "🇬🇧", "Germany": "🇩🇪", "Netherlands": "🇳🇱", "France": "🇫🇷", "Ireland": "🇮🇪", "Spain": "🇪🇸",
    "Poland": "🇵🇱", "United States": "🇺🇸", "Canada": "🇨🇦", "Mexico": "🇲🇽", "India": "🇮🇳", "Singapore": "🇸🇬",
    "Japan": "🇯🇵", "Hong Kong": "🇭🇰", "Philippines": "🇵🇭", "Australia": "🇦🇺", "New Zealand": "🇳🇿", "Brazil": "🇧🇷",
    "Argentina": "🇦🇷", "Colombia": "🇨🇴", "South Africa": "🇿🇦", "Nigeria": "🇳🇬", "Kenya": "🇰🇪", "Egypt": "🇪🇬",
    "United Arab Emirates": "🇦🇪", "Saudi Arabia": "🇸🇦", "Israel": "🇮🇱", "Qatar": "🇶🇦",
    "Any city": "📍",
    "Tech & engineering": "💻", "Data & AI": "📊", "Design & creative": "🎨", "Product": "🧩", "Marketing & sales": "📣",
    "Finance": "💰", "Healthcare": "🩺", "Education": "🎓", "Operations & HR": "🗂️", "Retail & hospitality": "🛍️",
    "0-1 years": "🌱", "2-4 years": "🌿", "5+ years": "🌳", "Skip, show my jobs": "🚀",
}


def _intake_next(it: dict):
    return next((s for s in INTAKE_STEPS if s not in it), None)


def _intake_question(step: str, it: dict, prefix: str = "", extra_opts=()) -> dict:
    # The total is fixed when the questions start, so it never shrinks mid-flow; steps answered early just get skipped.
    base = set(it.get("_base") or ())
    total = len(INTAKE_STEPS) - len(base)
    n = 1 + sum(1 for s in INTAKE_STEPS[:INTAKE_STEPS.index(step)] if s not in base)
    tag = f"Step {n} of {total}"
    country = it.get("country") or ""
    if step == "continent":
        title = "Where do you want to work?"
        prompt = ("👋 Hi, I'm **Job Elf**. I search live jobs worldwide and find the ones that fit you. "
                  "First, **where** do you want to work? Tap a region, or type any country or city. "
                  "(In a hurry? Send one line, e.g. *Software engineer jobs in Berlin, Python*.)")
        opts = CONTINENT_BUTTONS
    elif step == "country":
        opts = CONTINENT_COUNTRIES.get((it.get("continent") or "").lower(), [])
        title, prompt = "Which country?", "🌍 Which **country**? Tap one, or type any country."
    elif step == "city":
        opts = CITY_BUTTONS.get(country.lower(), []) + ["Any city"]
        title, prompt = "Which city?", f"🏙️ Which **city** in {country}? Type any city, or tap **Any city**."
    elif step == "sector":
        title = "Which industry?"
        prompt = "🏢 Which **industry** are you looking in? Tap one, or just type the job title you want."
        opts = ROLE_BUTTONS
    elif step == "level":
        title, prompt, opts = "How much experience?", "📈 How many **years of experience** do you have in this kind of role?", LEVEL_BUTTONS
    elif step == "role" and it.get("sector"):
        title = "Which role?"
        prompt = f"💼 Which **{it['sector']}** role? Tap one, or type any job title."
        opts = SECTOR_ROLES.get(it["sector"].lower(), [])
    elif step == "role":
        title, prompt = "Which role?", "💼 What **role** are you looking for? Type any job title (e.g. *nurse*, *UX designer*)."
        opts = ["Data analyst", "Software engineer", "Product manager", "Graphic designer", "Marketing manager"]
    else:
        title = "Add your CV? (optional)"
        prompt = ("📝 **Optional:** paste your CV, or your LinkedIn *About + Experience* text, for a personal % fit "
                  "and skill gap. Or tap **Skip, show my jobs**.")
        opts = ["Skip, show my jobs"]
    opts = list(dict.fromkeys(list(extra_opts) + list(opts)))
    # The card shows the bubbles; the text is just the question (options listed only as a plain fallback line).
    text = prefix + f"**{tag}** · {prompt}" + (f"\n\n_Options: {', '.join(opts)}_" if opts else "")
    return _reply(f"Job Elf · {title}", text, [],
                  metadata=question_card(f"{tag} · {title}", prompt, opts, {o: BUTTON_ICONS.get(o, "🏙️" if step == "city" else "💼") for o in opts}))


def _intake_start(sender: str, state: dict, known: dict, prefix: str = "", extra=()) -> dict:
    it = {k: v for k, v in known.items() if v is not None}
    if state.get("cv") and "cv" not in it:  # a CV is already saved: never ask for it again
        it["cv"] = state["cv"]
    it["_base"] = [s for s in INTAKE_STEPS if s in it]
    state["intake"] = it
    nxt = _intake_next(it)
    reply = _intake_question(nxt, it, prefix, extra)
    _set_state(sender, state)
    return reply


# Short words people type for an industry: "tech" -> Tech & engineering, "hospitality" -> Retail & hospitality.
_SECTOR_WORDS = {
    "tech & engineering": {"tech", "technology", "engineering", "software", "it", "coding", "programming", "dev",
                           "development", "computing", "developer"},
    "data & ai": {"data", "ai", "analytics", "data science", "machine learning", "ml"},
    "design & creative": {"design", "creative", "ux", "arts", "art", "media"},
    "product": {"product", "product management"},
    "marketing & sales": {"marketing", "sales", "advertising", "growth", "pr", "communications", "comms"},
    "finance": {"finance", "banking", "accounting", "fintech", "insurance", "financial"},
    "healthcare": {"healthcare", "health", "medical", "medicine", "nursing", "care", "nhs", "pharma"},
    "education": {"education", "teaching", "schools", "academia", "edtech"},
    "operations & hr": {"operations", "ops", "hr", "human resources", "people", "admin", "logistics", "recruitment"},
    "retail & hospitality": {"retail", "hospitality", "hotels", "restaurants", "food", "shops", "tourism"},
}
_SECTOR_FILLER_RE = re.compile(r"\b(?:jobs?|roles?|industry|sector|field|in|the|work|working|please|i like)\b", re.I)
_HELP_MID_RE = re.compile(r"^\s*(?:help|help me|\?+|what can you do|how does (?:this|it) work|what do i do|who are you|"
                          r"what are you|what do you do|what is this|who made you|what's this|whats this)\s*[!?.]*\s*$",
                          re.I)
_NOT_PLACE_WORDS = {"remote", "hybrid", "onsite", "on-site", "office", "home", "job", "jobs", "work", "role", "tech",
                    "help", "skip", "years", "year", "experience", "senior", "junior"}
INTAKE_HELP = ("I'm **Job Elf** 🧝: answer a few quick questions and I'll show your best-fit live jobs. "
               "Tap a button or type your answer. Say **cancel** to stop, or send one line any time, "
               "e.g. *Software engineer jobs in Berlin*.\n\n")


def _short(text: str, n: int = 40) -> str:
    """Echo-safe snippet of user text: one line, at most ~n characters."""
    s = " ".join(str(text or "").split())
    return s if len(s) <= n else s[:n].rstrip() + "…"


def _sector_of(text: str) -> str | None:
    """'tech', 'Marketing', 'retail jobs', 'Tech & engineering' -> the industry button label."""
    low = places.fold(text).strip(" .!?")
    for label in ROLE_BUTTONS:
        if low == label.lower():
            return label
    low = " ".join(_SECTOR_FILLER_RE.sub(" ", low).split())
    parts = [p.strip() for p in re.split(r"\s*(?:&|/|,|\band\b|\+)\s*", low) if p.strip()]
    if not parts:
        return None
    for label in ROLE_BUTTONS:
        words = _SECTOR_WORDS[label.lower()]
        if all(p in words for p in parts):
            return label
    return None


def _role_from(text: str, raw_ok: bool = True) -> str | None:
    """A job title from typed text, or None when there isn't a believable one (sentences, numbers, places)."""
    a = text.strip(" .!?")
    if not a or len(a.split()) > 10 or "\n" in a:
        return None
    parsed = parse_request(a)
    role = (parsed.get("role") or "").strip()
    if role:
        return role if len(role.split()) <= 6 else None
    if raw_ok and not parsed.get("location") and len(a.split()) <= 4 and re.search(r"[^\W\d_]", a) \
            and not re.search(r"\d", a) and not _SKIP_RE.match(a) and _plausible_title(a) and not _resolve_place(a):
        return a
    return None


_TITLE_SUFFIX_RE = re.compile(r"(?:er|or|ist|ian|ant|eer|ive|ary|ess|man|woman|wright|smith|ographer)$", re.I)


def _plausible_title(text: str) -> bool:
    """Could this typed text be a job title we don't know ('Zookeeper', 'Florist')? Never chit-chat
    ('tell me a joke', 'thanks', 'bye'), questions, or gibberish ('asdfgh qwerty')."""
    a = text.strip(" .!?")
    if "?" in text or _is_chitchat(a) or _SPONSOR_MID_RE.search(a):
        return False
    if _looks_like_role(a):
        return True
    last = (re.findall(r"[^\W\d_]+", a) or [""])[-1]
    if len(last) >= 5 and _TITLE_SUFFIX_RE.search(last):
        return True
    n_jobs, _ = sources.index_stats()
    return bool(n_jobs) and bool(sources.search_index(a, None, limit=1))


def _country_name(country: str) -> str:
    """Full country name for display: 'uk' -> 'United Kingdom', 'usa' -> 'United States'."""
    c = places.canonical_country(country) or places.fold(country)
    for name in (n for ns in CONTINENT_COUNTRIES.values() for n in ns):
        if places.fold(name) == c:
            return name
    return c.title()


def _city_display(text: str) -> str | None:
    """Known city (any alias or accent) -> its display name: 'nyc' -> 'New York', 'München' -> 'Munich'."""
    from matcher import UK_CITIES, WORLD_CITIES
    canon = places.canonical_city(text)
    names = ([c for cs in CITY_BUTTONS.values() for c in cs] + [c for cs in places._CITY_COUNTRY_LISTS.values() for c in cs]
             + list(UK_CITIES) + list(WORLD_CITIES))
    return next((n for n in names if places.fold(n) == canon), None)


def _city_country(city: str) -> str:
    from matcher import WORLD_CITIES
    c = places.country_of(city) or WORLD_CITIES.get(city) or ""
    return _country_name(c) if c else ""


def _live_city(text: str) -> bool:
    """A place we don't list but live jobs are located in. Only a whole location segment counts ("Leeds" in
    "Leeds, UK"), never a word inside one, and never job words or numbers ("Manager", "10", "Remote")."""
    p = places.fold(text).strip(" .")
    if len(p) < 3 or re.search(r"\d", p) or len(p.split()) > 4:
        return False
    if set(re.findall(r"[a-z-]+", p)) & (_GENERIC_HEADS | _NOT_PLACE_WORDS) or _sector_of(p) \
            or parse_request(text).get("role"):
        return False
    with sources._LOCK:
        pool = [j for f in sources._FEEDS.values() for j in f.get("jobs") or []]
    for j in pool[:20000]:
        loc = places.fold(str(j.get("location") or ""))
        if p in loc and p in (s.strip() for s in re.split(r"[,|;/()\n\-–]", loc)):
            return True
    return False


def _resolve_place(text: str) -> dict | None:
    """Typed place -> {"city": str | None, "country": str}. city None means a country. None when unknown."""
    a = re.sub(r"^\s*(?:in|at|near)\s+", "", str(text or ""), flags=re.I).strip(" .!?")
    if not a or len(a) > 60 or _HELLO_RE.match(a):
        return None
    if "," in a:  # "Munich, Germany"
        head, tail = a.split(",", 1)[0].strip(), a.rsplit(",", 1)[1].strip()
        if places.is_country(tail):
            country = _country_name(tail)
            city = _city_display(head) or ((head.title() if head.islower() else head) if _live_city(head) else None)
            return {"city": city, "country": country}
        whole = _resolve_place(head)
        return whole if whole and whole["city"] else None
    if places.is_country(a):
        return {"city": None, "country": _country_name(a)}
    city = _city_display(a)
    if city:
        return {"city": city, "country": _city_country(city)}
    if _live_city(a):
        return {"city": a.title() if a.islower() else a, "country": ""}
    return None


def _suggest_place(text: str) -> str | None:
    """Closest known country or city for a typo: 'germny' -> 'Germany', 'londn' -> 'London'."""
    import difflib
    p = places.fold(text).strip(" .!?")
    if len(p) < 4 or len(p) > 30:
        return None
    countries = {places.fold(n): n for ns in CONTINENT_COUNTRIES.values() for n in ns}
    countries.update({c: _country_name(c) for c in places.COUNTRY_WORDS})
    cities = {c: _city_display(c) for c in places.CITY_COUNTRY}
    cities.update({places.fold(c): c for cs in CITY_BUTTONS.values() for c in cs})
    names = {**cities, **countries}
    hit = difflib.get_close_matches(p, list(names), n=1, cutoff=0.8)
    return names[hit[0]] if hit and names[hit[0]] else None


_SPONSOR_MID_RE = re.compile(r"\b(?:visa|sponsor(?:s|ship|ing)?)\b", re.I)
_UNSURE_RE = re.compile(r"^\s*(?:i don'?t know|idk|dunno|not sure|no idea|none|no experience|zero|n/?a)\s*[.!]*\s*$", re.I)
_CV_SKIP_RE = re.compile(r"^\s*(?:nah|done|go|search|ok|okay|continue|that'?s it|no cv|later|not now|"
                         r"i don'?t have (?:one|a cv)|no,? thanks?)\s*[.!]*\s*$", re.I)


def _intake_answer(sender: str, state: dict, answer: str) -> dict:
    it = state.get("intake") or {}
    step = _intake_next(it)
    a = re.sub(r"^[^\w(]+", "", (answer or "").strip())  # drop a leading emoji/flag if the label text comes back
    skip = bool(_SKIP_RE.match(a))
    if not a and step:
        return _intake_question(step, it)

    def ask(prefix: str = "", extra=()) -> dict:
        nxt = _intake_next(it)
        state["intake"] = it
        _set_state(sender, state)
        return _intake_question(nxt, it, prefix, extra)

    if step and _SPONSOR_MID_RE.search(a) and not _resolve_place(re.sub(r"[^\w\s]", " ", a).strip()):
        # "I need a visa sponsor" / "visa sponsors only": keep the answers, filter to sponsors at the end;
        # anything else in the message ("data analyst, needs visa sponsorship") still answers the question
        it["sponsors"] = True
        rest = re.sub(r"\b(?:i|need|needs|want|a|an|visas?|only|please|jobs?|that|which|me|show|must)\b", " ",
                      visa.SPONSOR_QUERY_RE.sub(" ", a), flags=re.I)
        rest = " ".join(rest.split()).strip(" ,.!&-")
        if not rest or not re.search(r"[^\W\d_]{2,}", rest):
            return ask("🛂 Noted: I'll only show jobs at **UK visa sponsors**. ")
        a, skip = rest, bool(_SKIP_RE.match(rest))
    if step and step != "cv" and (_is_thanks(a) or _is_chitchat(a)) and not skip and not _ANYWHERE_RE.search(a) \
            and not (step == "level" and _UNSURE_RE.match(a)) \
            and not parse_request(a).get("role") and not (step in ("continent", "country", "city") and _resolve_place(a)):
        return ask("🧝 I'm **Job Elf**: I only help with job search, so let's keep going. ")

    if step != "cv" and _looks_like_cv(a) and len(_vocab_skills(a[:20000])) >= 2:
        _save_cv(state, a)  # a CV pasted early: keep it for the % fit (no CV step later), carry on with this question
        it["cv"] = state["cv"]
        return ask("📝 Thanks, I've saved your CV for your personal % fit. ")
    if step == "level":  # "two years" -> "2 years"
        nums = ["one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"]
        a = re.sub(r"\b(" + "|".join(nums) + r")\b", lambda m: str(nums.index(m.group(1).lower()) + 1), a, flags=re.I)

    if step in ("continent", "country", "city"):
        if skip or _ANYWHERE_RE.search(a):
            if step == "continent":
                it["continent"], it["country"], it["city"] = "", "", ""
            elif step == "country":
                it["country"], it["city"] = (it.get("continent") or ""), ""
            else:
                it["city"] = "" if skip else a.title() if a.islower() else a  # "Remote" keeps the country
        elif step != "city" and a.lower() in CONTINENT_COUNTRIES:
            it["continent"] = a
            it.pop("country", None)
        else:
            place = _resolve_place(a)
            if place is None:
                sector, role = _sector_of(a), _role_from(a, raw_ok=False)
                if (sector or role) and "role" not in it:  # "product manager" at "where?": note it, ask again
                    if sector:
                        it["sector"] = sector
                    else:
                        it["sector"], it["role"] = "", role
                    return ask(f"Noted: **{_short(sector or role)}**. ")
                guess = _suggest_place(a)
                if guess:
                    return ask(f"Sorry, I don't know **{_short(a)}** as a place. Did you mean **{guess}**? ", [guess])
                return ask(f"Sorry, I don't know **{_short(a)}** as a place. ")
            it.setdefault("continent", "")
            if place["city"] is None:  # a country (at the city step: a new country, so ask its city)
                it["country"] = place["country"]
                it.pop("city", None)
            else:
                keep = it.get("country") if step == "city" and not place["country"] else ""
                it["country"], it["city"] = place["country"] or keep or "", place["city"]
    elif step == "sector":
        sector = _sector_of(a)
        if skip:
            it["sector"] = ""
        elif sector:
            it["sector"] = sector
        elif not parse_request(a).get("role") and parse_request(a).get("location"):
            loc = parse_request(a)["location"]  # "jobs in Paris": new place, ask industry again
            place = _resolve_place(loc) or {"city": loc, "country": ""}
            it["city"], it["country"] = place["city"] or "", place["country"] or ""
        else:  # typed a job title instead of an industry
            role = _role_from(a)
            if not role:
                return ask(f"Sorry, I couldn't spot a job title in **{_short(a)}**. ")
            it["sector"], it["role"] = "", role
            it["skills"] = list(dict.fromkeys(list(it.get("skills") or []) + list(parse_request(a).get("skills") or [])))
    elif step == "level":
        m = re.search(r"(\d+)", a)
        years = int(m.group(1)) if m else None
        level = _level_from(a, years)
        role = None if (skip or level) else _role_from(a, raw_ok=False)
        if role:  # a job title typed at the years step: it updates the role, then we ask the years again
            it["role"] = role
            return ask(f"Got it: **{_short(role)}**. ")
        it["level"] = level or ""  # chit-chat was re-asked above; anything else unparsed moves on (no loop)
    elif step == "role":
        sector = _sector_of(a)
        if skip or not a:
            return _intake_question("role", it)
        if sector and sector != it.get("sector"):
            it["sector"] = sector
            return ask()
        role = _role_from(a)
        if not role:
            return ask(f"Sorry, I couldn't spot a job title in **{_short(a)}**. ")
        it["role"] = role
        it["skills"] = list(dict.fromkeys(list(it.get("skills") or []) + list(parse_request(a).get("skills") or [])))
    elif step == "cv":
        if skip or _CV_SKIP_RE.match(a):
            it["cv"] = ""
        elif len(a) >= 40 and (_looks_like_cv(a) or _vocab_skills(a) or len(a) >= 120):
            # the chosen role, place and level stay; the CV only adds skills (pulled from all of it)
            _save_cv(state, a)
            it["cv"] = state["cv"]
        else:
            role = _role_from(a, raw_ok=False)
            if role and role.lower() != str(it.get("role") or "").lower():  # changed their mind about the role
                it["role"] = role
                return ask(f"Got it: **{_short(role)}**. ")
            return ask("Paste your CV text here, or tap **Skip, show my jobs**. ")
    nxt = _intake_next(it)
    if nxt:
        state["intake"] = it
        reply = _intake_question(nxt, it)
        _set_state(sender, state)
        return reply
    state.pop("intake", None)
    location = it.get("city") or it.get("country") or None
    cv = it.get("cv") or ""
    skills = list(it.get("skills") or [])
    level = it.get("level") or None
    if cv:
        cv_skills = state.get("cv_skills") if state.get("cv") == cv else None
        skills = list(dict.fromkeys(skills + list(cv_skills or _vocab_skills(cv))))[:8]
        level = level or _level_from(cv, None)
    request = {"role": it["role"], "location": location, "level": level, "skills": skills[:8], "years": None}
    reply = _place_search(sender, request, state, cv_text=cv, city=it.get("city") or "",
                          country=it.get("country") or "")
    if it.get("sponsors"):  # asked for visa sponsors during the questions
        new_state = _get_state(sender)
        if new_state.get("ranked") and visa.is_loaded():
            return _sponsors_reply(sender, new_state)
    return reply


def _in_place(job: dict, place: str, country: str | None = None) -> bool:
    """Strict location check: the job is in this city (inside `country`) or country. No remote top-ups.
    City aliases and accents fold (Bengaluru = Bangalore, München = Munich); 'Cambridge, MA' is not UK."""
    loc = str(job.get("location") or "")
    if not (place or "").strip():
        return True
    if places.in_place(loc, place, country or None):
        return True
    return places.is_country(place) and any(places.in_city(loc, c, place)
                                            for c in CITY_BUTTONS.get(places.canonical_country(place) or "", []))


def _place_known(place: str) -> bool:
    """Is this a real place we can search? Known countries/cities, or a whole location segment of a live job."""
    return _resolve_place(place) is not None


def _strong_hits(hits: list, profile: dict | None, role: str, place: str | None) -> bool:
    """Would any of these index hits reach the 70% top list (fit and level) for this user?"""
    if profile is None:
        return bool(hits)
    prof = {**profile, "role": role, "location": place}
    return any(isinstance(j, dict) and keyword_score(prof, j)["score"] >= TOP10_MIN_FIT
               and level_ok(prof.get("level"), j.get("title", ""), role) for j in hits)


def _localize(role: str, city: str, country: str, profile: dict | None = None):
    """Stay where the user chose: city (role, then same family) -> country (same). Never jump abroad.
    Exact-role hits that can't reach 70% fit for this user (e.g. only a Senior role for a junior) fall through
    to the next option. Returns (role, location, note) or None when nothing is live there."""
    where = [p for p in (city, country) if p]
    if not where:
        return role, None, ""
    def here(r: str, place: str) -> list:
        hits = sources.search_index(r, place)
        return [j for j in hits if not isinstance(j, dict) or not j.get("location") or _in_place(j, place, country)]

    first, exact_here = None, None
    # the user's city first (exact role, then the same job family), then their country
    options = [(r, p) for p in where for r in [role] + _broader_roles(role)]
    for r, place in options:
        hits = here(r, place)
        if r == role and place == where[0]:
            exact_here = bool(hits)
        if not hits:
            continue
        none_word = "strong" if exact_here else "live"
        shown = places.country_display(place) if places.is_country(place) else place  # 'United Kingdom' = 'the UK'
        if r == role:
            note = "" if place == where[0] else f"No {none_word} {role} jobs in {where[0]} right now, so here's all of {shown}."
        else:
            note = f"No {none_word} {role} jobs in {where[0]} right now, so here are {r} jobs in {shown}."
        if first is None:
            first = (r, place, note)
        if _strong_hits(hits, profile, r, place):
            return r, place, note
    return first


# Head nouns too generic to search alone: "Store manager" -> "manager" finds GPU programme managers,
# "Care assistant" -> "assistant" finds kitchen assistants. Better an honest "none here".
_GENERIC_HEADS = {
    "manager", "assistant", "analyst", "developer", "engineer", "lead", "leader", "executive", "specialist",
    "officer", "associate", "coordinator", "consultant", "director", "administrator", "admin", "technician",
    "worker", "operative", "advisor", "adviser", "representative", "designer", "head", "partner", "staff",
    "supervisor", "architect", "scientist", "agent", "clerk", "intern", "trainee", "apprentice", "owner",
    "support", "service", "success", "experience", "operations",
}
# Same-family titles to try when the exact role has nothing live in the chosen place.
_ROLE_FAMILY = {
    "frontend developer": ["frontend engineer", "web developer", "software engineer"],
    "front end developer": ["frontend engineer", "web developer", "software engineer"],
    "backend developer": ["backend engineer", "software engineer"],
    "full stack developer": ["full stack engineer", "software engineer"],
    "software developer": ["software engineer"],
    "web developer": ["frontend developer", "software engineer"],
    "financial analyst": ["finance analyst"],
    "care assistant": ["carer", "support worker", "healthcare assistant"],
    "teaching assistant": ["classroom assistant", "learning support assistant"],
    "store manager": ["shop manager"],
    "bi analyst": ["business intelligence analyst", "data analyst"],
    "graphic designer": ["brand designer", "visual designer", "marketing designer", "digital designer"],
    "ux designer": ["product designer", "ui designer", "ux ui designer"],
    "ui designer": ["ux ui designer", "product designer", "visual designer"],
    "product designer": ["ux designer", "ui designer"],
    "ux researcher": ["user researcher", "design researcher"],
    "marketing assistant": ["marketing associate", "marketing coordinator", "marketing executive"],
    "customer success": ["customer support", "customer service", "customer experience"],
    "sales assistant": ["retail assistant", "store assistant", "shop assistant"],
    "retail assistant": ["sales assistant", "store assistant"],
    "nurse": ["registered nurse", "staff nurse", "healthcare assistant"],
    "teacher": ["teaching assistant", "tutor"],
    "pharmacist": ["pharmacy technician", "pharmacy assistant"],
}


def _broader_roles(role: str) -> list:
    """Fallback roles in the same job family; never a generic head noun on its own."""
    words = re.findall(r"[a-z&]+", (role or "").lower())
    out = list(_ROLE_FAMILY.get(" ".join(words), []))
    for i in range(1, len(words) - 1):  # drop leading qualifiers: "junior data analyst" -> "data analyst"
        tail = " ".join(words[i:])
        out += [tail] + _ROLE_FAMILY.get(tail, [])
    if len(words) > 1 and len(words[-1]) > 3 and words[-1] not in _GENERIC_HEADS:
        out.append(words[-1])  # "Mental health nurse" -> "nurse", "Primary teacher" -> "teacher"
    return list(dict.fromkeys(out))


def _place_search(sender: str, request: dict, state: dict, cv_text: str = "", city: str | None = None,
                  country: str | None = None, note: str = "") -> dict:
    """Search that stays where the user asked: the city, then the same country with an honest note, never abroad.
    One-liners ("Nurse jobs in Manchester") and the guided flow both come through here."""
    loc = (request.get("location") or "").strip()
    if request.get("role") and loc and places.is_remote(loc):
        # remote: only roles open to the chosen country ("Remote" typed at the city step keeps the country)
        target = country if country else places.remote_country(loc)
        home_country = country if country is not None else state.get("country", target or "")
        home_city = city if city is not None and not places.is_remote(city) else state.get("city", "")
        rloc = _remote_location(target)
        role, rnote = request["role"], ""
        if sources.enabled() and sources.index_stats()[0]:
            prof = {**request, "location": rloc}
            def remote_hits(r: str) -> list:
                return [j for j in sources.search_index(r, rloc) if places.remote_open_to(j.get("location", ""), target or None)]
            if not _strong_hits(remote_hits(role), prof, role, rloc):
                for broader in _broader_roles(role):
                    if _strong_hits(remote_hits(broader), prof, broader, rloc):
                        role, rnote = broader, f"No strong remote {request['role']} matches right now, so here are remote {broader} jobs."
                        break
        request = {**request, "role": role, "user_role": request.get("user_role") or request["role"],
                   "location": rloc, "remote_for": target or "",
                   "home_city": home_city or "", "home_country": home_country or ""}
        return _search_reply(sender, request, state, cv_text=cv_text, note=" ".join(n for n in (note, rnote) if n))
    if not sources.enabled() or not request.get("role") or not loc or _ANYWHERE_RE.search(loc):
        anywhere = not loc or bool(_ANYWHERE_RE.search(loc))
        home = {"home_city": "" if anywhere or places.is_country(loc) else loc,
                "home_country": "" if anywhere else (places.country_of(loc) or "")}
        return _search_reply(sender, {**request, **home}, state, cv_text=cv_text, note=note)
    if city is None and country is None:  # one-liner: work out the country from the city
        if places.is_country(loc):
            city, country = "", loc
        else:
            inferred = places.country_of(loc)
            city, country = loc, (places.country_display(inferred) if inferred else "")
    local = _localize(request["role"], city or "", country or "", profile=request)
    if local is None and sources.index_stats()[0] == 0:
        local = (request["role"], city or country, "")  # index not loaded yet: let the live search report why
    if local is None:
        label = f"{city} or anywhere else in {country}" if city and country else None
        state["city"], state["country"] = city or "", country or ""
        _keep_cv(state, state, cv_text)
        return _intake_none(sender, state, {"role": request["role"]}, city or country, label)
    role, location, place_note = local
    request = {**request, "role": role, "user_role": request.get("user_role") or request["role"],
               "location": location, "strict_place": location,
               "strict_country": country or None, "home_city": city or "", "home_country": country or ""}
    return _search_reply(sender, request, state, cv_text=cv_text, note=" ".join(n for n in (note, place_note) if n))


def _cv_reply(sender: str, state: dict, text: str) -> dict:
    """A pasted CV. Only its extracted skills/level/title are used, never the raw text in a job search.
    - after a search: same role and the place the user chose, re-ranked with the CV's skills;
    - no search yet: the title comes from the CV header (not the person's name), then we ask where."""
    profile = _save_cv(state, text)
    cv_role = profile["role"]
    if not state.get("role"):
        known = {"cv": state["cv"], "skills": list(profile["skills"])}
        if cv_role:
            known.update({"sector": "", "role": cv_role})
        if profile["level"]:
            known["level"] = profile["level"]
        city = profile["location"] if profile["location"] and _resolve_place(profile["location"]) else None
        got = f"Thanks, I've saved your CV" + (f": you look like a **{cv_role}**" if cv_role else "") + ". "
        return _intake_start(sender, state, known, "📝 " + got, [city] if city else ())
    role = state["role"]
    skills = list(state.get("skills") or [])
    note = ""
    if cv_role and not _same_role_family(cv_role, role):  # a nursing CV is no help ranking data analyst jobs
        where = _home_place(state) or "your area"
        note = (f"Your CV reads like a {cv_role} CV, so I kept your {role} search and didn't mix its skills in. "
                f"For {cv_role} roles, send: {cv_role} jobs in {where}.")
    else:
        skills = list(dict.fromkeys(list(profile["skills"]) + skills))[:8]
    request = {"role": role, "location": state.get("location"), "level": state.get("level") or profile["level"],
               "skills": skills, "years": None}
    city, country = state.get("city"), state.get("country")
    if not (city or country):  # older state without the chosen place: work it out from the last location
        city = country = None
    return _place_search(sender, request, state, cv_text=text, city=city, country=country, note=note)


def _intake_none(sender: str, state: dict, it: dict, where: str, label: str | None = None) -> dict:
    """Nothing live in the chosen place: say so honestly, keep the answers, offer next steps."""
    state.pop("intake", None)
    for k in ("ranked", "seen", "no_strong", "sponsors_only", "search_role"):
        state.pop(k, None)
    state["role"], state["location"], state["no_results"] = it.get("role"), where, True
    _set_state(sender, state)
    text = (f"I couldn't find any live **{it.get('role')}** jobs in **{label or where}** right now, and I won't pad your "
            f"results with jobs from places you didn't pick.")
    related = [r for r in _broader_roles(it.get("role") or "") if r.lower() != str(it.get("role") or "").lower()][:2]
    if not related:  # a role from the same industry list ('Nurse' -> 'Care assistant'), never an unrelated one
        role_low = str(it.get("role") or "").lower()
        for roles in SECTOR_ROLES.values():
            if any(r.lower() == role_low for r in roles):
                related = [r.lower() for r in roles if r.lower() != role_low][:2]
    first = (f"Try a related role: send e.g. *{related[0]} jobs in {where}*" + (f" or *{related[1]} jobs in {where}*." if
             len(related) > 1 else ".")) if related else "Try a nearby city or a broader version of the job title."
    return _reply(f"Job Elf · No live {it.get('role')} jobs in {where} yet", text,
                  [first, f"Or say **remote only** to see remote roles you can do from {where}."],
                  metadata=quick_actions_card("🧝 What next?"))


def _intake_known_from(request: dict, state: dict) -> dict:
    """Pre-fill intake from a one-liner so we only ask what's missing."""
    known: dict = {"role": request.get("role"), "skills": list(request.get("skills") or [])}
    if request.get("role"):
        known["sector"] = ""
    if request.get("location"):
        known["continent"], known["country"], known["city"] = "", request["location"], ""
    if request.get("level"):
        known["level"] = request["level"]
    return known


_REFINE_FILLER = {"please", "only", "roles", "role", "jobs", "job", "level", "make", "it", "i'm", "im", "am", "i", "a", "an",
                  "show", "me", "instead", "actually", "just", "positions", "then", "and", "also", "add", "plus", "know",
                  "my", "skills", "skill", "use", "using", "have", "are", "is", "too", "with", "can", "do", "i've",
                  "experience", "in", "of", "the", "ones", "for", "something", "more"}


def _level_only(text: str) -> str | None:
    """'junior', 'senior please', 'entry level only' -> the level; None if the text says anything else."""
    low = re.sub(r"\b(entry|mid|senior|junior)[\s-]+level\b", r"\1-level", (text or "").lower())
    words = re.findall(r"[a-z'-]+", low)
    levels = [_LEVEL_WORDS[w] for w in words if w in _LEVEL_WORDS]
    if not levels or len(words) > 6 or any(w not in _LEVEL_WORDS and w not in _REFINE_FILLER for w in words):
        return None
    return levels[0]


def _skills_only(text: str) -> list[str]:
    """'Tableau and Excel', 'I also know Figma' -> the skills; [] if the text says anything else."""
    found = _vocab_skills(text or "")
    if not found or len(text) > 120:
        return []
    rest = (text or "").lower()
    for pattern, label in SKILL_VOCAB.items():
        if label in found:
            rest = re.sub(r"(?<![a-z0-9+#])" + re.escape(pattern) + r"(?![a-z0-9+#])", " ", rest)
    words = re.findall(r"[a-z'-]+", rest)
    return found if all(w in _REFINE_FILLER for w in words) else []


def _refine_reply(sender: str, state: dict, *, level: str | None = None, skills: list | None = None) -> dict:
    """Re-run the last search with a new level or extra skills; the role and place the user chose stay."""
    request = {"role": state["role"], "location": state.get("location"),
               "level": level or state.get("level"),
               "skills": list(dict.fromkeys(list(state.get("skills") or []) + list(skills or [])))[:8], "years": None}
    city, country = state.get("city"), state.get("country")
    if not (city or country):
        city = country = None
    if city and places.is_remote(city):
        city = ""
    if not request["location"] and (city or country):
        request["location"] = city or country
    return _place_search(sender, request, state, cv_text=state.get("cv", ""), city=city, country=country)


def _smalltalk_reply(state: dict, text: str) -> dict:
    """Thanks / chit-chat once a search exists: a short on-brand reply that keeps the results and buttons."""
    role = state.get("role")
    if _is_thanks(text):
        lead = "You're welcome! 🧝 " + (f"Your **{role}** search is still here." if role else "")
    else:
        lead = ("I'm **Job Elf** 🧝: I only help with job search, so I'll skip that one. "
                + (f"Your **{role}** search is still here." if role else ""))
    actions = ["Say **more** for the next matches, **remote only**, or **visa sponsors only**.",
               "Or type a level (*junior*), skills (*Tableau and Excel*), or another city (*in Leeds*)."]
    return _reply("Job Elf · Still here when you need me", lead, actions, metadata=quick_actions_card("🧝 What next?"))


def _typo_fixed(text: str) -> tuple[str, list[tuple[str, str]]]:
    """Fix one-liner typos against known job words and places: 'data analist jobs in manchster' ->
    'data analyst jobs in Manchester'. Known words (skills, places, stop words) are never touched."""
    import difflib
    from matcher import _JOB_NOUNS, _ROLE_STOPWORDS

    vocab = set(_JOB_NOUNS)
    for roles in list(SECTOR_ROLES.values()) + [[k] + v for k, v in _ROLE_FAMILY.items()]:
        for r in roles:
            vocab.update(w for w in re.findall(r"[a-z]+", r.lower()) if len(w) > 3)
    known = vocab | set(_ROLE_STOPWORDS) | set(_LEVEL_WORDS) | set(SKILL_VOCAB) | places.known_place_names() \
        | {"with", "and", "near", "around", "from", "only", "jobs", "senior", "junior", "remote"}
    fixes, out = [], text
    for w in dict.fromkeys(re.findall(r"[A-Za-z]{4,}", text)):
        low = w.lower()
        if low in known or places.fold(low) in known:
            continue
        hit = difflib.get_close_matches(low, sorted(vocab), n=1, cutoff=0.82)
        new = hit[0] if hit else _suggest_place(low)
        if new and new.lower() != low:
            fixes.append((w, new))
            out = re.sub(rf"\b{re.escape(w)}\b", new, out)
    return out, fixes


def route_message(user_text: str, sender: str) -> dict:
    reply = _route_message(user_text, sender)
    st = _get_state(sender)
    if not reply.get("metadata") and (st.get("ranked") or st.get("no_strong") or st.get("no_results")):
        reply["metadata"] = quick_actions_card("🧝 What next?")  # buttons come back under every reply
    return reply


def _route_message(user_text: str, sender: str) -> dict:
    """Route one inbound message to a Job Elf reply dict. Never sends chit-chat to an open LLM."""
    text = (user_text or "").strip()
    state = _get_state(sender)
    payload = _parse_payload(text)

    if payload is not None:
        action = str(payload.get("action", "")).lower()
        if action == "more":
            return _more_reply(sender, state)
        if action == "top10":
            return _top10_reply(state)
        if action in {"refine", "help", "start"}:
            return _help_reply()
        if action == "remote":
            return _remote_reply(sender, state)
        if action == "sponsors":
            return _sponsors_reply(sender, state)
        if action == "intake":
            value = str(payload.get("value") or "")
            if state.get("intake") is None:
                # an old button from a finished question flow: never read '2-4 years' as a place
                if value in LEVEL_BUTTONS and state.get("role"):
                    m = re.search(r"(\d+)", value)
                    return _refine_reply(sender, state, level=_level_from(value, int(m.group(1)) if m else None))
                if _SHOW_JOBS_RE.match(value) or value in LEVEL_BUTTONS:
                    if state.get("ranked"):
                        return _top10_reply(state)
                    if state.get("role"):
                        return _no_ranked_reply(state, "top10")
                    return _intake_start(sender, state, {})
                state["intake"] = {}
            return _intake_answer(sender, state, value)
        if action == "cv":
            return _help_reply(CV_PROMPT)
        if action in {"events", "recruiters"}:
            return _extras_reply(action, state)
        if action == "search" or payload.get("role"):
            return _form_search_reply(sender, payload, state)
        return _help_reply()

    if state.get("pending_delete"):
        if _YES_RE.match(text):
            forget_sender(sender)
            return _reply("Job Elf · Your data is deleted", "Done: I've wiped your searches, CV text and chat history.",
                          ["Send a new one-liner whenever you want to search again."])
        state.pop("pending_delete", None)
        _set_state(sender, state)

    if state.get("intake") is not None:
        if _CANCEL_RE.match(text):
            state.pop("intake", None)
            _set_state(sender, state)
            return _help_reply("OK, cancelled.")
        one = parse_request(text)
        is_command = bool(_DELETE_RE.search(text) or _MORE_RE.match(text) or _TOP10_RE.match(text)
                          or _EVENTS_RE.match(text) or _RECRUITERS_RE.match(text))
        step = _intake_next(state["intake"])
        if _HELLO_RE.match(text) and step:
            if re.match(r"^\s*start\b", text, re.I):  # "start" begins again; a greeting keeps the answers so far
                state.pop("intake", None)
                return _intake_start(sender, state, {})
            kept = any(state["intake"].get(s) for s in INTAKE_STEPS)
            return _intake_question(step, state["intake"],
                                    "👋 Hi again! I've kept your answers so far. " if kept else "👋 Hi again! ")
        if _HELP_MID_RE.match(text) and step:
            return _intake_question(step, state["intake"], INTAKE_HELP)
        # A one-liner ("Nurse jobs in Leeds") jumps straight to a search; a long sentence stays an answer.
        if is_command or (one.get("role") and one.get("location") and len(text.split()) <= 8
                          and not _looks_like_cv(text)):  # a CV header ("Jane Smith - Data Analyst, London") is not a search
            state.pop("intake", None)
            _set_state(sender, state)
        else:
            return _intake_answer(sender, state, text)

    if _DELETE_RE.search(text):
        state["pending_delete"] = True
        _set_state(sender, state)
        return _reply("Job Elf · Delete your data?",
                      "Reply **yes** to wipe your saved search, CV text and chat history. Anything else cancels.",
                      ["Reply **yes** to confirm."])
    if _MORE_RE.match(text):
        return _more_reply(sender, state)
    if _TOP10_RE.match(text):
        return _top10_reply(state)
    if visa.SPONSOR_CMD_RE.match(text):
        return _sponsors_reply(sender, state)
    if _GREETING_RE.match(text):
        if _HELLO_RE.match(text):
            return _intake_start(sender, state, {})
        return _help_reply()
    if _SHOW_JOBS_RE.match(text):  # a late "Skip, show my jobs" tap: show the jobs we have, never search for "Skip"
        return _top10_reply(state) if state.get("ranked") else _intake_start(sender, state, {})
    if _CV_ASK_RE.match(text):
        return _help_reply(CV_PROMPT)
    if _EVENTS_RE.match(text):
        return _extras_reply("events", state)
    if _RECRUITERS_RE.match(text):
        return _extras_reply("recruiters", state)
    try:
        import extras as _extras
    except ImportError:
        _extras = None
    if _extras is not None:
        if _extras.wants_events(text):
            return _extras_reply("events", state, text)
        if _extras.wants_recruiters(text):
            return _extras_reply("recruiters", state, text)
    if _is_linkedin_only(text):
        return _reply("Job Elf · I can't open LinkedIn links", LINKEDIN_STEPS,
                      ["Paste your CV or About + Experience text here.", "Or send a role and city to search now."])

    top10_wanted = False
    if _TOP10_PREFIX_RE.match(text):
        rest = _TOP10_PREFIX_RE.sub("", text, count=1).strip(" ,.")
        if rest and parse_request(rest).get("role"):
            text, top10_wanted = rest, True
    sponsors_wanted = False
    if not _looks_like_cv(text) and visa.SPONSOR_QUERY_RE.search(text):
        stripped = visa.SPONSOR_QUERY_RE.sub("", text).strip(" ,.")
        if stripped and parse_request(stripped).get("role"):
            text, sponsors_wanted = stripped, True
    if len(text) > 350 and not _looks_like_cv(text):  # a long one-line search: the first sentence is the search
        text = text[:300]
    request = parse_request(text)
    typo_note = ""
    if not _looks_like_cv(text) and (not request.get("role") or not request.get("location")) \
            and not (state.get("role") and (_level_only(text) or _skills_only(text))):
        fixed, fixes = _typo_fixed(text)
        better = parse_request(fixed) if fixes else {}
        if fixes and (bool(better.get("role")) + bool(better.get("location"))
                      > bool(request.get("role")) + bool(request.get("location"))):
            text, request = fixed, better
            typo_note = "I read " + ", ".join(f"*{a}* as *{b}*" for a, b in fixes) + "."
    if top10_wanted:
        reply = _place_search(sender, request, state)
        new_state = _get_state(sender)
        return _top10_reply(new_state) if new_state.get("ranked") else reply
    if sponsors_wanted:
        reply = _place_search(sender, request, state)
        new_state = _get_state(sender)
        if new_state.get("ranked") and visa.is_loaded():
            return _sponsors_reply(sender, new_state)
        return reply
    if _looks_like_cv(text):
        return _cv_reply(sender, state, text)
    if not request.get("role") and state.get("role") and _CHAT_RE.match(text) \
            and not re.match(r"^\s*(?:what|how)\s+about\b", text, re.I):
        return _smalltalk_reply(state, text)  # "what's the weather in Manchester?" is not a new search
    if not request.get("role") and state.get("role") and places.is_remote(request.get("location") or ""):
        # "remote only" after a search: remote roles open to the user's chosen country, unless they name one
        named = places.remote_country(text)
        return _remote_reply(sender, state, named if named else None)
    if not request.get("role") and state.get("role") and request.get("location"):
        # "in Leeds" after a search: same role and skills, new location.
        request = {
            "role": state["role"], "location": request["location"], "level": state.get("level"),
            "skills": list(state.get("skills", [])), "years": None,
        }
        return _place_search(sender, request, state)
    if not request.get("role") and state.get("role") and not request.get("location"):
        level, skills = _level_only(text), _skills_only(text)
        if level or skills:  # 'junior', 'senior please', 'Tableau and Excel' after a search: refine it
            return _refine_reply(sender, state, level=level, skills=skills)
        return _smalltalk_reply(state, text)  # 'thanks!', 'tell me a joke': keep the search, never restart
    if not request.get("role"):  # off-topic or unclear: start the guided questions (with bubbles)
        if _is_chitchat(text) and not _GREETING_RE.match(text):
            return _intake_start(sender, state, {}, "🧝 I'm **Job Elf**: I only help with job search. ")
        return _intake_start(sender, state, {})
    if not request.get("location"):  # role only: ask country -> city -> experience -> CV before searching
        return _intake_start(sender, state, _intake_known_from(request, state))
    return _place_search(sender, request, state, note=typo_note)


async def run_specialist_task(
    user_text: str,
    *,
    sender: str = "local-tester",
    history: list[dict[str, str]] | None = None,
) -> dict:
    """Job Elf workflow. Runs in a worker thread; the matcher enforces its own 11s internal deadline."""
    return await asyncio.to_thread(route_message, user_text, sender)


async def handle_user_query_with_card(
    user_text: str,
    *,
    sender: str = "local-tester",
    sla_seconds: float | None = None,
    worker: Callable[[str], Awaitable[dict]] | None = None,
    track_usage: bool = True,
) -> tuple[str, dict | None]:
    """Core async query handler enforcing the <15s SLA guard and telemetry ping.

    Returns (reply_text, card_metadata_or_None). Timeout/error fallbacks are text only.
    """
    clean_text = strip_mentions(user_text)
    if not clean_text:
        return "", None

    if track_usage:
        track_shipmas_user(sender)

    deadline = _float_env("AGENT_SLA_SECONDS", 15.0) if sla_seconds is None else sla_seconds
    started = time.perf_counter()
    cfg = resolve_llm_config()

    try:
        if worker is not None:
            result = await asyncio.wait_for(worker(clean_text), timeout=deadline)
        else:
            result = await asyncio.wait_for(
                run_specialist_task(clean_text, sender=sender),
                timeout=deadline,
            )
        reply_summary = str(result.get("text", "")).strip()
        _append_history(sender, clean_text, reply_summary)
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        text = format_structured_reply(
            title=str(result.get("title") or "Job Elf · Result"),
            summary=reply_summary,
            actions=result.get("actions") or [
                "Send a role and city in one line, e.g. 'Data analyst jobs in Manchester, SQL and Python'.",
            ],
            model=str(result.get("model") or cfg["model_id"] or "none"),
            latency_ms=int(result.get("latency_ms") or elapsed_ms),
            status=str(result.get("status") or "completed"),
            footer_extra=str(result.get("footer_extra") or ""),
        )
        return text, result.get("metadata")
    except asyncio.TimeoutError:
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        LOGGER.warning("SLA timeout after %d ms (deadline=%.1fs)", elapsed_ms, deadline)
        return format_structured_reply(
            title="Job Elf · Fast Fallback (SLA Guard Triggered)",
            summary=(
                "The live job search exceeded my reply deadline, "
                "so I returned early instead of hanging."
            ),
            actions=[
                "Send the same line again (results are cached, so it'll be faster).",
                "Try a shorter role title or a single city.",
            ],
            model=cfg["model_id"] or "timeout-guard",
            latency_ms=elapsed_ms,
            status="fallback_timeout",
        ), None
    except Exception as exc:
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        LOGGER.error("Specialist task failed after %d ms: %s", elapsed_ms, type(exc).__name__)
        return format_structured_reply(
            title="Job Elf · Temporary Tool Error",
            summary=f"Could not complete that request right now ({type(exc).__name__}).",
            actions=["Try again in a few seconds with a role and city, e.g. 'Nurse jobs in Leeds'."],
            model=cfg["model_id"] or "error-guard",
            latency_ms=elapsed_ms,
            status="fallback_error",
        ), None


async def handle_user_query(
    user_text: str,
    *,
    sender: str = "local-tester",
    sla_seconds: float | None = None,
    worker: Callable[[str], Awaitable[dict]] | None = None,
    track_usage: bool = True,
) -> str:
    """Text-only wrapper around handle_user_query_with_card."""
    text, _metadata = await handle_user_query_with_card(
        user_text, sender=sender, sla_seconds=sla_seconds, worker=worker, track_usage=track_usage
    )
    return text


def create_uagent():
    """Construct the uAgents Agent + Chat Protocol instance."""
    from uagents import Agent, Context, Protocol
    from uagents_core.contrib.protocols.chat import (
        ChatAcknowledgement,
        ChatMessage,
        EndSessionContent,
        MetadataContent,
        StartSessionContent,
        TextContent,
        chat_protocol_spec,
    )

    seed = os.getenv("AGENT_SEED", "").strip()
    if is_placeholder_seed(seed) and os.getenv("ALLOW_DEV_SEED", "").lower() != "true":
        raise ValueError(
            "Set a unique AGENT_SEED in .env so your agent does not collide on Agentverse. "
            'Generate one with: python3 -c "import secrets; print(secrets.token_hex(24))"'
        )

    agent = Agent(
        name=os.getenv("AGENT_NAME", "shipmas-specialist"),
        seed=seed or "shipmas-dev-seed-change-me",
        port=_int_env("AGENT_PORT", 8001),
        mailbox=os.getenv("AGENT_MAILBOX", "true").lower() == "true",
    )

    visa.start_background()  # cached sponsor register now, daily refresh in a daemon thread
    sources.start_background_index()  # daemon thread: ATS boards + HN index, refreshed every 30 min

    chat_proto = Protocol(spec=chat_protocol_spec)

    @chat_proto.on_message(ChatMessage)
    async def on_chat_message(ctx: Context, sender: str, msg: ChatMessage):
        # 1. Immediate acknowledgement so ASI:One knows the agent is alive
        await ctx.send(
            sender,
            ChatAcknowledgement(
                timestamp=datetime.now(timezone.utc),
                acknowledged_msg_id=msg.msg_id,
            ),
        )

        # 2. Inspect session lifecycle frames and extract user text
        for item in msg.content:
            if isinstance(item, StartSessionContent):
                ctx.logger.info("Chat session started (msg_id=%s)", msg.msg_id)
            elif isinstance(item, EndSessionContent):
                ctx.logger.info("Chat session ended (msg_id=%s)", msg.msg_id)

        user_text = extract_user_text(msg.content)
        if not user_text:
            return

        # 3. Non-blocking Merry Shipmas usage ping (only for real user text messages)
        track_shipmas_user(sender)
        ctx.logger.info("Handling inbound text (%d chars)", len(user_text))

        # 4. Run specialist workflow under the hard <15s SLA guard
        reply_text, card_metadata = await handle_user_query_with_card(
            user_text,
            sender=sender,
            track_usage=False,  # Already tracked in step 3
        )

        content = [TextContent(type="text", text=reply_text)]
        if card_metadata:
            content.append(MetadataContent(type="metadata", metadata=card_metadata))
        await ctx.send(
            sender,
            ChatMessage(
                timestamp=datetime.now(timezone.utc),
                msg_id=uuid4(),
                content=content,
            ),
        )

    @chat_proto.on_message(ChatAcknowledgement)
    async def on_ack(ctx: Context, sender: str, msg: ChatAcknowledgement):
        ctx.logger.debug("Ack for %s", msg.acknowledged_msg_id)

    agent.include(chat_proto, publish_manifest=True)
    return agent


def main() -> None:
    parser = argparse.ArgumentParser(description="Merry Shipmas Fetch.ai uAgent starter")
    parser.add_argument(
        "--local-test",
        type=str,
        default=None,
        help="Run a single query locally and print the structured reply without starting uAgents.",
    )
    args = parser.parse_args()

    if args.local_test is not None:
        if os.path.exists(visa.CACHE_PATH):
            visa.load_csv()
        sources.warm_up(cap_seconds=8.0)
        output, card_metadata = asyncio.run(handle_user_query_with_card(args.local_test, track_usage=False))
        print(output)
        if card_metadata:
            print(f"[card: {card_metadata.get('card_kind', 'unknown')}]")
        return

    agent = create_uagent()
    print(f"Starting Fetch.ai agent: {agent.name}")
    print(f"Agentverse address: {agent.address}")
    print(f"Agentverse profile: https://agentverse.ai/agents/details/{agent.address}/profile")
    agent.run()


if __name__ == "__main__":
    main()
