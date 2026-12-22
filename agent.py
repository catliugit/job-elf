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
import threading
import time
import urllib.parse
from collections import OrderedDict
from datetime import datetime, timezone
from typing import Awaitable, Callable, Sequence
from uuid import uuid4

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    pass

import coach
import cv_reader
import matcher
import memory
import places
import role_ideas
import sources
import visa
from cards import (button_rows, cap_buttons, events_card, people_card, question_card, quick_actions_card, results_card,
                   search_form_card)
from fetch_users_ping import track_shipmas_user
from llm_client import resolve_llm_config
from matcher import (SKILL_VOCAB, _LEVEL_WORDS, _biggest_gap, _level_from, _looks_like_role, _vocab_skills, find_matches,
                     is_forum_post,
                     jobs_phrase, keyword_score, level_ok, next_unseen, parse_request, results_markdown, salary_label,
                     where_phrase)
from matcher import (WANT_MORE, WANT_MORE_WORDS, breakdown_lines, fit_breakdown, fresh_first, parse_pay, pay_median,
                     typical_pay_line, want_more_hit)
from matcher import age_days, apply_label, closes_text, days_to_close, salary_text, short_location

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
    memory.clear()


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
    """'Forget me': the chat state, the chat history and the longer memory (preferences, feedback, saved search)."""
    _SENDER_STATE.pop(sender, None)
    _CONVERSATION_HISTORY.pop(sender, None)
    memory.forget(sender)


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
    has_card: bool = False,
) -> str:
    """The text a user sees. Telemetry (status, model, path, latency) goes to the log, never into the chat.
    With a card the card carries the buttons, so no action bullets; without one, at most one 'Next' line."""
    extra = f" | {footer_extra}" if footer_extra else ""
    LOGGER.info("reply status: %s | model: %s%s | latency: %d ms", status, model, extra, latency_ms)
    lines = [f"### {title}", "", summary.strip()]
    if actions and not has_card and actions[0].strip() and actions[0].strip() not in summary:  # never say it twice
        lines += ["", f"👉 {actions[0]}"]
    return "\n".join(lines)


# Example searches that reliably return live jobs (one tech, one not), so nobody copies a dead end.
EXAMPLE_SEARCH = "*Data analyst jobs in London* or *Barista jobs in Leeds*"
HELP_TEXT = (
    "I'm **Job Elf** 🧝. I find live jobs that fit you and show your **top 3** with a fit %, salary and an Apply link. "
    "I'm free, and I work only for you. "
    f"Tap a place below to start, or type one line like {EXAMPLE_SEARCH}. "
    "You can also paste a job link and I'll tell you if it's worth applying."
)
INTRO_LINE = "👋 Hi, I'm **Job Elf**. I find live jobs that fit you. I'm free and I work only for you. "
NEED_SEARCH = "I don't have your last search any more. Where do you want to work?"
NO_ROLE_PROMPT = "What job are you after? e.g. *Data analyst in London*"
SEARCH_ACTIONS = [
    f"Say **more**, **remote only**, or a new search like {EXAMPLE_SEARCH}.",
]
CV_PROMPT = (
    "📝 Paste your CV text in your next message (copy it from Word, or your LinkedIn **About + Experience**). "
    "I only keep your skills and level."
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
    "Send one line, e.g. *Nurse jobs in Birmingham* or *Software engineer jobs in London, Python*.",
]
FIT_HELP = ("Fit % = how well the job title and skills match what you told me. Add your CV for a sharper score. "
            "🌟 **Top pick** = 80%+ fit, ✅ **Good fit** = 70-79%, 🧳 **Relocation** = a good job that means moving, "
            "🎯 **Long shot** = under 70% (only when you ask for weaker matches). "
            "Your top list only has jobs at 70% fit or more, so you don't waste time on poor matches.")
OFF_TOPIC = "Ha, I'm only good at jobs 🧝. "

_GREETING_RE = re.compile(
    r"^\s*(?:(?:hi|hello|hey|hiya|yo|howdy|good (?:morning|afternoon|evening))(?:\s+(?:again|there|job\s*elf|elf))?|"
    r"help|start|menu|refine|"
    r"refine search|what can you do|who are you|what do you do|how does (?:this|it) work)\b[\s!?.]*$",
    re.IGNORECASE,
)
_TOP10_RE = re.compile(r"^\s*(?:show (?:me )?(?:the |my )?|see (?:the |my )?)?(?:top\s*(?:10|20)|top (?:ten|twenty)|best (?:10|20)|"
                       r"(?:10|20) best|all (?:my )?good matches)(?: jobs| matches)?\s*[!.?]*\s*$", re.I)
_MORE_RE = re.compile(r"^\s*(?:(?:ok|okay|yes|please|pls)[\s,!]+)?(?:more(?:[\s,!]+more)*|mo+a?r+|more jobs|show (?:me )?more(?: jobs)?|"
                      r"next|nxt|next (?:3|three|page|ones?|jobs)|more please|more pls|see more|any more|"
                      r"more of them|keep going|go on)\s*[!.?]*\s*$", re.I)
# 'delete my data', 'forget me', 'please erase everything you know about me', 'delete everything'
_DELETE_RE = re.compile(
    r"\b(?:(?:delete|erase|wipe|remove|destroy)\s+(?:all\s+)?(?:of\s+)?(?:my\s+(?:data|info\w*|details|history|"
    r"personal\s+data|search\s+history)|everything(?:\s+(?:you\s+(?:know|have|hold|keep|store|saved?)\w*))?"
    r"(?:\s+(?:about|on|of)\s+me)?|(?:the\s+)?(?:data|info\w*)\s+(?:you\s+\w+\s+)?(?:about|on|of)\s+me)|"
    r"forget\s+(?:me|about\s+me|everything(?:\s+about\s+me)?|my\s+data))\b", re.I)
_NO_RE = re.compile(r"^\s*(?:no+|nope|nah|no thanks?|don'?t|do not|keep(?: it| them| everything| my data)?|cancel|"
                    r"never ?mind|not now)\s*[!.]*\s*$", re.I)
_STOP_RE = re.compile(r"^\s*(?:cancel|stop|stop it|never ?mind|nvm)\s*[.!]*\s*$", re.I)
_WIDEN_RE = re.compile(r"^\s*(?:widen|widen (?:it|the search|my search|search)|search wider|go wider|wider|"
                       r"(?:search )?(?:all of )?the (?:whole )?(?:uk|country)|anywhere in the (?:uk|country))\s*[.!]*\s*$",
                       re.I)
_LINKEDIN_RE = re.compile(r"(?:https?://)?(?:[a-z]{2,3}\.)?linkedin\.com/in/[^\s]*", re.I)
_CV_ASK_RE = re.compile(r"^\s*(?:paste my cv|paste cv|add my cv|my cv|cv)\s*[!.]*\s*$", re.I)
_EVENTS_RE = re.compile(r"^\s*(?:events|events near me)\s*[!.?]*\s*$", re.I)
_RECRUITERS_RE = re.compile(r"^\s*(?:(?:any|some)\s+)?(?:recruiters|recruiter\?|10 people to contact|people to contact|"
                            r"(?:recruitment\s+)?agenc(?:y|ies)|who['’]?s\s+hiring)\s*[!.?]*\s*$", re.I)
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


_EMOJI_ACK_RE = re.compile(r"^[\s\U0001F44D\U0001F44C\U0001F64F\U0001F60A\U0001F600-\U0001F606\U0001F642\U0001F917"
                           r"\u2764\uFE0F\U0001F496\U0001F49B\U0001F49A\U0001F499\U0001F49C\U0001F389\u2705\u2B50\U0001F31F"
                           r"\U0001F525\U0001F64C\U0001F44F!.]+$")


def _is_thanks(text: str) -> bool:
    """'thanks!', 'thank you so much', 'lol ok', 'cool, cheers', 'bye', '👍' (an acknowledgement, not a request)."""
    if (text or "").strip() and _EMOJI_ACK_RE.match(text) and re.search(r"[^\s!.]", text):
        return True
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
           footer_extra: str = "", metadata: dict | None = None, latency_ms: int = 0, narration: str = "") -> dict:
    """text = the full plain-text reply (used when no card can be shown); narration = the short line shown
    above a card (ASI:One puts narration in the bubble above the card, so it must not repeat the card)."""
    return {
        "title": title,
        "text": text,
        "narration": narration,
        "actions": list(actions),
        "model": model,
        "status": status,
        "footer_extra": footer_extra,
        "metadata": metadata,
        "latency_ms": latency_ms,
    }


def _help_reply(prefix: str = "") -> dict:
    text = f"{prefix}\n\n{HELP_TEXT}" if prefix else HELP_TEXT
    return _reply("Job Elf · Find jobs that fit you", text, HELP_ACTIONS, metadata=_start_card(), narration=text)


def _start_card() -> dict:
    """The first guided question (place bubbles); tapping one starts the intake even without saved state."""
    return _intake_question("country", {}, greet=False)["metadata"]


def _need_search_reply(sender: str, state: dict) -> dict:
    """A follow-up with no search behind it (restart, deleted data): ask the first question, no help wall."""
    reply = _intake_start(sender, state, {}, prefix="I don't have your last search any more. ")
    reply["title"] = "Job Elf · Let's start a new search"
    return reply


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


def _extras_reply(kind: str, state: dict, text: str = "", sender: str = "", more: bool = False) -> dict:
    """'events' / 'recruiters'. With no job known yet, ask for it first (never assume the user works in tech).
    more=True ('📅 More events'): the next events for the same role and place, never one already shown."""
    try:
        import extras
    except ImportError:
        extras = None
    if extras is None:
        what = "Local meetups" if kind == "events" else "Recruiter searches"
        return _reply(f"Job Elf · {what} are coming soon",
                      f"**{what}** are coming soon 🧝. For now I can find your top 3 live jobs.",
                      [f"Send a new search, e.g. {EXAMPLE_SEARCH}."])
    asked = _strip_extras_words(text) if text else ""
    req = parse_request(asked) if asked else {}
    if kind == "recruiters" and req.get("role") and req.get("location") and \
            str(req.get("role")).lower() != str(state.get("role") or "").lower():
        # 'who should I message about data analyst jobs in London?': find those jobs first, then who to contact
        _place_search(sender, req, state)
        state = _get_state(sender)
        text = ""
    topic = req.get("role") or (" ".join(re.findall(r"[A-Za-z][\w&+#/-]*", re.sub(
        re.escape(req.get("location") or "\x00"), " ", asked, flags=re.I))) if asked else "")
    topic = re.sub(r"^(?:in|at|near)\b|\b(?:in|at|near)$", "", topic, flags=re.I).strip()
    if topic and not req.get("role"):  # 'are there any job fairs coming up?': question words are never the topic
        topic = re.sub(r"\s+", " ", extras._NOISE_RE.sub(" ", topic)).strip()
        topic = re.sub(r"^(?:are|is|was|were|will|be|there|up)\b\s*|\s*\b(?:are|is|up)$", "", topic, flags=re.I).strip()
    if not state.get("role") and not topic:
        lead = "events" if kind == "events" else "recruiters"
        known = {}
        if req.get("location") and not places.is_remote(req["location"]):
            place = _resolve_place(req["location"])  # 'events in Leeds': keep Leeds, ask only for the job
            if place:
                known = {k: v for k, v in {"country": place.get("country"), "city": place.get("city")}.items() if v}
        return _intake_start(sender, state, known, f"Tell me the job first so I can find the right {lead}. ")
    # The role and place come from the search (or a real job title in the text), never from leftover words:
    # 'who are the recruiters at these trusts?' must not become the role 'are the at trusts', and
    # 'who should I reach out to at Brex?' keeps the searched role.
    real = req.get("role") if req.get("role") and _looks_like_role(re.sub(r"[^\w\s]", " ", str(req["role"]))) else None
    role = (real or state.get("role")) if state.get("role") else (topic or None)
    city = req.get("location") or _home_place(state)
    if city and places.is_remote(city):
        city = _home_place(state) if not places.is_remote(_home_place(state) or "") else None
    if kind == "events" and city and places.is_country(city) and not req.get("location"):
        city = None  # a remote or whole-country search: online events, never 'events in UK' with broken place links
    if kind == "recruiters" and not req.get("location") and places.is_remote(str(state.get("location") or "")) \
            and not state.get("city"):
        city = None  # a remote search with no town: recruiter searches for remote roles, never scoped to a country
    window = " ".join(m.group(0) for m in extras._WINDOW_RE.finditer(text or ""))
    back = [("⬅️ My jobs", "results")] if state.get("ranked") else []
    back.append(("🔎 New search", "start"))
    online_asked = kind == "events" and bool(re.search(r"\b(?:online|virtual(?:ly)?|on\s+zoom|webinars?|from home)\b",
                                                        text or "", re.I))
    if online_asked:
        city = None  # 'any online events?' after a London search: online ones, never the same in-person list
    if kind == "events":
        home_c = _home_country(state)
        # online events for someone in the UK: tell the event finder their country, so US-only fairs stay out
        ev_city = city or (_remote_location(home_c) if home_c and (online_asked or state.get("role")) else None)
        online_only = online_asked or (not city and places.is_remote(str(state.get("location") or "")))
        q = state.get("events_query") if more else None
        if q:  # 'More events': same role, place and window as the page before
            role, city, ev_city, online_only, window = q["role"], q["city"], q["ev_city"], q["online_only"], q["window"]
        seen = list(state.get("events_seen") or []) if q else []
        out = extras.events_reply(window, default_role=role, default_city=ev_city, live=_live_extras(),
                                  online_only=online_only, exclude=seen)
        body = re.sub(r"^\s*#{1,6}[^\n]*\n+", "", out["markdown"], count=1)  # title is added by _reply
        real = out.get("live_events") or []
        state["events_seen"] = seen + [str(e.get("url")) for e in real if e.get("url")]
        state["events_query"] = {"role": role, "city": city, "ev_city": ev_city, "online_only": online_only,
                                 "window": window}
        if sender and not _get_state(sender):
            _set_state(sender, state)
        if out.get("more"):
            back.insert(0, ("📅 More events", "more_events"))
        where = city or "online"
        # a remote or whole-country search gets online events: say so, and still name the place the user gave
        home_label = str(req.get("location") or state.get("location") or state.get("city") or "").strip()
        title = f"Job Elf · {_cap(role)} events in {city}" if city else \
            f"Job Elf · Online events for {_lc(role)}" + (f" · {home_label}" if home_label else "")
        links = [i for i in out.get("items") or [] if i.get("kind") != "event" and str(i.get("link", "")).startswith("http")
                 and "name" in i and "date" not in i]
        if real:
            intro = (f"{len(real)} upcoming {_lc(role)} event{'s' if len(real) != 1 else ''} {'in ' + where if city else 'online'}"
                     f" I found just now. Dates can change, so open the listing before you go.")
            narr = intro + " 👇"
        elif q:
            intro = narr = f"That's every listed {_lc(role)} event I found {'in ' + where if city else 'online'} " \
                           f"this week. The searches below have more."
        else:
            m = re.search(r"^_(I couldn't[^_]*|No open event listings[^_]*)_", body, re.M)
            intro = ((m.group(1) if m else out.get("empty_note") or
                      f"I didn't find listed {_lc(role)} events {'in ' + where if city else 'online'} "
                      f"right now, so here are searches to browse instead")).rstrip(" .") + "."
            narr = intro
        meta = events_card(title.replace("Job Elf · ", ""), real, intro=intro, links=links, buttons=back)
        return _reply(title, body, [], metadata=meta, narration=narr)
    # no strong match on screen: the closest matches shown ('Show weaker') are still real employers to contact
    shown_weak = set(state.get("weak_seen") or [])  # only weaker matches the user has actually seen
    jobs = _page_jobs(state) or (state.get("ranked") or [])[:3] or [j for j in (state.get("weak") or [])
                                                                     if isinstance(j, dict) and j.get("id") in shown_weak][:3]
    named = _named_employer_jobs(state, text)
    if named:
        jobs = named  # 'who at Blank Street should I message?', 'people working at Ramp'
    said, ref = _job_ref(text) if text else (False, None)
    if said and state.get("page") and _job_for_ref(state, ref):
        jobs = [_job_for_ref(state, ref)]  # 'contacts for job 2', 'who do I contact at the first one?'
    skills = list(dict.fromkeys(list(state.get("skills") or []) + list(state.get("cv_skills") or [])))
    # recruiters who hire for this kind of job where the jobs are (any employer), always first
    # (near the user: their own city, else the place they searched)
    rr = extras.role_recruiters(role, city, _home_country(state) or None)
    if jobs:
        out = extras.people_reply(jobs, role=role, skills=skills, city=city, level=state.get("level"))
        contacts = out.get("contacts") or []
        if contacts:
            body = re.sub(r"^\s*#{1,6}[^\n]*\n+", "", out["markdown"], count=1)
            intro = ("Recruiters who hire for this kind of job, then who to contact at each employer with a note "
                     "you can copy. Apply first, then send one note per job.")
            meta = people_card("Who to contact for your top jobs", contacts, intro=intro, buttons=back,
                               role_recruiters=rr)
            return _reply(out["title"], body, [], metadata=meta, narration=intro + " 👇")
    out = extras.recruiters_reply("", [j.get("company") for j in (state.get("ranked") or [])[:10] if j.get("company")],
                                  default_role=role, default_city=city)
    body = re.sub(r"^\s*#{1,6}[^\n]*\n+", "", out["markdown"], count=1)
    intro = "Open these searches, then send one short note per person."
    return _reply(f"Job Elf · {rr['heading']}", body, [f"Send a new search, e.g. {EXAMPLE_SEARCH}."],
                  metadata=people_card("Who to contact", [], intro=intro, buttons=back, role_recruiters=rr),
                  narration=f"{intro} 👇")


def _named_employer_jobs(state: dict, text: str) -> list:
    """Jobs in this search whose employer the user names ('who at Greene King should I message?')."""
    from matcher import _LEGAL_SUFFIX_RE
    low = " " + " ".join(re.findall(r"[a-z0-9]+", places.fold(str(text or "")))) + " "
    if not low.strip():
        return []
    out, seen = [], set()
    for key in ("ranked", "weak"):
        for j in state.get(key) or []:
            if not isinstance(j, dict) or j.get("id") in seen:
                continue
            name = " ".join(re.findall(r"[a-z0-9]+", _LEGAL_SUFFIX_RE.sub(" ", places.fold(str(j.get("company") or "")))))
            if len(name) >= 3 and f" {name} " in low:
                out.append(j)
                seen.add(j.get("id"))
    return out[:3]


_EXTRAS_ASK_RE = re.compile(
    r"\b(?:can|could|would|will)\s+you\b|\b(?:please|pls|suggest|recommend|tell me|show me|find me|give me|list|"
    r"any|some|good|best|local|upcoming|near me|nearby|around here|i\s+should|should\s+i|who|whom|what|which|are there|"
    r"is there|to go to|go to|attend|about|for|on|me|i)\b", re.I)


def _strip_extras_words(text: str) -> str:
    """'can you suggest who I should message about data analyst jobs in London' -> 'data analyst jobs in London':
    what's left after the events/people words and the asking words go (so it never becomes a job title)."""
    import extras

    t = extras._PEOPLE_RE.sub(" ", str(text or ""))
    t = re.sub(r"\b(?:events?|meet-?ups?|networking|conferences?|hackathons?|workshops?|careers? fairs?|"
               r"message|contact|reach out to|email|connect with|talk to|speak to|people|recruiters?|"
               r"hiring managers?|(?:this|next)\s+(?:week|month|weekend)|today|tonight|tomorrow)\b", " ", t, flags=re.I)
    t = _EXTRAS_ASK_RE.sub(" ", t)
    # pointing words ('these jobs', 'those companies', 'them') refer to the results on screen, never a job title
    t = re.sub(r"\b(?:these|those|this|that|the|my|our|your|all|each|every|the\s+top)\s+(?:\d+\s+)?"
               r"(?:jobs?|roles?|positions?|vacanc(?:y|ies)|companies|company|employers?|firms?|places?|"
               r"ads?|adverts?|listings?|results?|ones?)\b", " ", t, flags=re.I)
    t = re.sub(r"\b(?:these|those|them|they|it|ones?|here|there|above|shown|companies|employers)\b", " ", t,
               flags=re.I)
    t = _REF_RE.sub(" ", t)  # 'about job 1', 'the second one': a job on screen, never a topic called 'job'
    t = re.sub(r"\b(?:job|ones?|should|would|could|can|do|does|be|is|are|hires?|hired|hiring|recruits?|recruiting|employs?|network|"
               r"in\s+this\s+field|this\s+field)\b", " ", t, flags=re.I)
    t = re.sub(r"\b(?:how|what|where|when|why|who|which|i|i'?m|me|get|go|start|find|any|some|online|virtual(?:ly)?|"
               r"webinars?|for|to|more|better|best|good|meet|on\s+zoom|from\s+home|please|pls)\b", " ", t, flags=re.I)
    t = re.sub(r"[?!.]+", " ", t)
    t = " ".join(t.split()).strip(" ,")
    return t if re.search(r"[a-z]{3,}", t, re.I) else ""


def _live_extras() -> bool:
    """Real events (Luma, Eventbrite) only when live sources are on: offline tests never touch the network."""
    return sources.network_enabled() and \
        os.environ.get("JOB_ELF_LIVE_EVENTS", "on").strip().lower() not in ("off", "0", "no")


def _cap(s) -> str:
    s = str(s or "")
    return s[:1].upper() + s[1:]


def _page_jobs(state: dict) -> list:
    """The jobs on the page the user is looking at (for 'who to contact')."""
    if not state.get("page") and (state.get("no_strong") or state.get("no_results")):
        return []  # nothing shown for this search: never contacts for hidden weaker matches
    ids = state.get("page") or state.get("seen") or []
    by_id = {j.get("id"): j for j in (state.get("ranked") or []) + (state.get("weak") or []) if isinstance(j, dict)}
    return [by_id[i] for i in ids if i in by_id][:3]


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
            out.append(("🏢 **Recruitment agencies near you:** " if re.search(r" office\b|, covers ", rec) else "🏢 **Recruitment agencies:** ") + " · ".join(links))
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


def _role_recruiters(state: dict) -> dict:
    """Recruiters who hire for this kind of job where the jobs are (any employer): extras.role_recruiters."""
    import extras
    return extras.role_recruiters(state.get("role") or _shown_role(state),
                                  _home_place(state) or _search_place(state), _home_country(state) or None)


def _quick_links(state: dict, batch: list) -> list:
    """1 recruitment agency link (the top verified agency for this kind of job here, its own branch / desk page) and
    1 event link, on every results card so nobody has to find a button. Links only (agency and event pages)."""
    out: list = []
    try:
        rr = _role_recruiters(state)
        if rr["agencies"]:
            out.append(("🏢 " + rr["agencies"][0]["name"][:34], rr["agencies"][0]["link"]))
    except Exception:  # noqa: BLE001
        pass
    try:
        import extras
        ev = extras.events_reply("", None, default_role=state.get("role"), default_city=_home_place(state))["markdown"]
        for label, url in re.findall(r"^\s*(?:\d+\.|[-*])\s*\[([^\]]+)\]\((https://[^)\s]+)\)", ev, re.M)[:1]:
            out.append(("📅 " + (label if len(label) <= 36 else label[:36].rsplit(" ", 1)[0]), url))
    except Exception:  # noqa: BLE001
        pass
    return out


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
    elif not (request.get("location") if isinstance(request, dict) else None) and result.get("role"):
        # anywhere: the general pool is mostly on-site, so add the remote jobs for this role too
        _add_remote_pool(result)
        # strong matches first, best fit first; remote roles anyone can take win a tie, then other remote roles,
        # then on-site jobs (an on-site job abroad never leads a 'Remote / anywhere' list)
        def _tier(j: dict) -> int:
            loc = j.get("location", "")
            return 0 if places.remote_open_to(loc) else (1 if places.is_remote(loc) else 2)

        result["ranked"] = sorted(result["ranked"], key=lambda j: ((_job_fit(j) or 0) < TOP10_MIN_FIT,
                                                                   -(_job_fit(j) or 0), _tier(j)))
        for j in result["ranked"]:  # an on-site job abroad is labelled as such in an 'anywhere' list
            if _tier(j) == 2 and "on-site" not in str(j.get("why") or ""):
                j["why"] = (str(j.get("why") or "").rstrip() + " · on-site").lstrip(" ·")
        result["matches"] = result["ranked"][:3]
        strong_tiers = {_tier(j) for j in result["ranked"] if (_job_fit(j) or 0) >= TOP10_MIN_FIT
                        and level_ok(result.get("level"), j.get("title", ""), result.get("role") or "")}
        if strong_tiers == {2}:  # say so up front instead of letting an on-site job abroad pass as 'remote'
            note = " ".join(n for n in (note, f"No strong remote {_lc(result['role'])} jobs right now, so these are "
                                              f"on-site. Check each job's location.") if n)
        elif strong_tiers:  # there are good remote jobs: an on-site job in another country never pads the list
            result["ranked"] = [j for j in result["ranked"] if _tier(j) < 2]
            result["matches"] = result["ranked"][:3]
            if 0 not in strong_tiers:  # every good remote job is locked to one country or region ('Remote (USA)')
                note = " ".join(n for n in (note, f"No strong {_lc(result['role'])} jobs open to remote workers anywhere "
                                                  f"right now: these are remote for one country or region only, so "
                                                  f"check each job's location.") if n)
        if result["ranked"] and result.get("error") == "no_results":
            result["error"] = None
    near_city = request.get("near_city") if isinstance(request, dict) else None
    if strict:  # only jobs in the place the user picked; never top up with other cities or countries
        kept = [j for j in result.get("ranked") or [] if _in_place(j, strict, request.get("strict_country"))]
        if near_city:  # the nearby ring: only jobs within NEAR_MILES of the user's city
            near = [j for j in kept if (places.miles_between(j.get("location", ""), near_city) or 9999) <= NEAR_MILES]
            if not request.get("near_or_wide") or any(
                    (_job_fit(j) or 0) + matcher.distance_adj(places.miles_between(j.get("location", ""), near_city))
                    >= TOP10_MIN_FIT
                    and level_ok(result.get("level"), j.get("title", ""), result.get("role") or "") for j in near):
                kept = near
                note = request.get("near_note") or note
            else:  # nothing good nearby: the whole country (with its own note)
                near_city = None
        result["ranked"], result["matches"] = kept, kept[:3]
        result["location"], result["widened"] = strict, False
        if not kept and not result.get("error"):
            result["error"] = "no_results"
    home_city = request.get("home_city") if isinstance(request, dict) else None
    if home_city and places.has_coords(home_city) and (strict or "") != home_city:
        for j in result.get("ranked") or []:  # a widened search says how far each job is from the user's city
            miles = places.miles_between(j.get("location", ""), home_city)
            if miles is None and places.is_country(re.sub(r"\+\s*\d+\s+more", "", str(j.get("location") or "")).strip()):
                # 'M&S · United Kingdom': the town is often in the title ('... Lichfield Distribution Centre')
                miles = places.miles_between(", ".join(places.towns_in_text(j.get("title", ""))), home_city)
            if miles is not None:
                j["miles"] = round(miles)
            matcher.apply_wide_place(j, home_city)  # 'in the UK' is no place match for a Cardiff user
            if miles is not None:
                matcher.apply_distance(j)  # 170 miles away is never a 'strong fit', however good the title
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
            for k in ("ranked", "all_hidden", "seen", "search_role", "ranked_all", "note", "page", "page_start", "weak", "weak_seen",
                      "related_offer", "related_shown"):
                state.pop(k, None)  # an old search's jobs are never 'on screen' for this one
            state.pop("no_strong", None)
            state.pop("sponsors_only", None)
            state.update({"role": saved_role, "location": result.get("requested_location"),
                          "skills": result.get("skills") or [], "level": result.get("level"), "no_results": True,
                          "city": request.get("home_city", state.get("city")),
                          "country": request.get("home_country", state.get("country"))})
            _keep_cv(state, state, cv_text)  # a CV is never thrown away because the place has no jobs
            state.pop("remote_wanted", None)
            _set_state(sender, state)
        elif remote_for is not None:  # the results stay, but the user asked for remote: remember it ('my preferences')
            state["remote_wanted"] = True
            _set_state(sender, state)
        view = {**state, "role": saved_role, "location": result.get("requested_location") or result.get("location")}
        return _no_live_reply(view, footer=footer, latency_ms=result["latency_ms"])

    # 70%+ fit, and never above the user's level: a junior never sees Senior/Lead/Manager roles, a 2-4 years
    # user never sees Head/Director/Principal roles (unless their own role names that level)
    def _is_strong(j: dict) -> bool:
        return ((_job_fit(j) if _job_fit(j) is not None else TOP10_MIN_FIT) >= TOP10_MIN_FIT
                and level_ok(result.get("level"), j.get("title", ""), result.get("role") or "")
                # 200+ miles from the user's own city is a move across the country: a weaker match, never top 3
                and not (isinstance(j.get("miles"), (int, float)) and j["miles"] > FAR_MILES))

    related_tap = isinstance(request, dict) and bool(request.get("related_tap"))
    qual = _parent_role(saved_role, result["role"])
    if qual and not related_tap:
        # 'Physics teacher' -> 'teacher': the same profession, so these can be good matches, but a title without the
        # user's specialism says so ('Teacher · physics not in title') and is capped at 79%: never a Top pick
        # a sibling specialism ('Teacher of RE', 'EYFS Teacher' for a physics teacher) is another job: never shown
        result = {**result, "ranked": [_as_parent(j, saved_role, result["role"], qual) for j in result["ranked"]
                                       if not (matcher._role_hit(result["role"], str(j.get("title") or "")) >= 0.99
                                               and matcher._role_hit(saved_role, str(j.get("title") or "")) <= 0.25)]}
    strong = [j for j in result["ranked"] if _is_strong(j)]
    weak = [j for j in result["ranked"] if not _is_strong(j) and (_job_fit(j) or 0) >= WEAK_MIN_FIT]
    if related_tap:  # 'Show {related} jobs (closest)': every job is a related role, under 70%, never a title match
        weak = [_as_related(j) for j in strong + weak]
        strong = []
    # what this user told me: 'Not for me' answers filter, old ads (30+ days) hide, 'more of' nudges the order
    want = ((request.get("want_more") if isinstance(request, dict) else None) or state.get("want_more")
            or memory.prefs(sender).get("want_more"))
    strong = _apply_dislikes(sender, strong, saved_role, result.get("requested_location"))
    if home_city and strict and strict != home_city:
        # widened past the user's city: the fit % already has the distance in it, so the order follows the fit
        # shown (a list never puts 70% above 72%); ties go to the closer job
        strong.sort(key=lambda j: (-(_job_fit(j) or 0), float(j.get("miles") if isinstance(j.get("miles"), (int, float))
                                                                else 9999)))
    strong, n_old = fresh_first(strong)
    if not result.get("level"):
        strong = _plain_first(strong, str(result.get("role") or ""))
    strong = _want_sort(strong, want)
    if want in WANT_MORE and strong:  # say what the 'more of' answer did, even when it changed nothing
        n_hit = sum(bool(j.get("want_hit")) for j in strong[:10])
        n_all = min(len(strong), 10)
        words = WANT_MORE_WORDS.get(want, want.lower())
        if n_hit == 0:
            note = " ".join(n for n in (note, f"None of these ads mention {words}, so they're in fit order.") if n)
        elif n_hit == n_all and n_all > 1:
            note = " ".join(n for n in (note, f"All of these offer {words}, so they're in fit order.") if n)
        else:
            note = " ".join(n for n in (note, f"Jobs that offer {words} come first.") if n)
    strong.sort(key=is_forum_post)  # a forum post never leads company-posted jobs (stable: fit order kept)
    if sum(not is_forum_post(j) for j in strong) >= FIRST_PAGE:
        # enough real job ads: forum 'who's hiring' posts (multi-role, often no clear place) don't pad the list
        strong = [j for j in strong if not is_forum_post(j)]
    weak = _cap_per_company(_weak_order(weak))[:WEAK_MAX]  # nearest first, best fit first in each ring
    all_local = False
    if home_city and strict and strict != home_city and not near_city and places.is_country(strict) and strong:
        # the country-wide fallback found jobs in the user's own city after all (a live source answered with them):
        # those come first, and the note never says 'no jobs in Glasgow' above a Glasgow job
        local = [j for j in strong if _in_place(j, home_city, request.get("home_country"))]
        if local:
            others = [j for j in strong if j not in local]
            strong, all_local = local + others, not others
            note = re.sub(rf"No (?:live|strong) [^.]*? jobs in {re.escape(home_city)} right now, so here's all of "
                          rf"[^.]+\. Check each job's location\.\s*", "", note).strip()
            if others:
                note = " ".join(n for n in (note, f"Your {_lc(saved_role)} jobs in {home_city} come first; the rest "
                                                  f"are elsewhere in {places.country_display(strict)}, so check each "
                                                  f"job's location.") if n)
    if near_city and "{towns}" in note:
        towns = list(dict.fromkeys(t.title() for j in strong[:6] for t in (
            places.location_towns(j.get("location", ""))[:1] or
            [seg for seg in [str(j.get("location") or "").split(",")[0].strip()]
             if seg and not places.is_country(seg) and not re.search(r"\d", seg)][:1])))
        note = note.replace("{towns}", ", ".join(towns[:3]) if towns else "nearby towns")
    if not strong:  # the top list promises 70%+ fit: never pad it with weak or off-role matches
        # the note never announces jobs that the 70% bar then hides ('so these are the closest match: ...')
        note = re.sub(r",?\s*so (?:these are|here are|here's|here is)[^.]*\.(?:\s*Check each job's location\.)?", ".",
                      note).strip()
        for k in ("ranked", "all_hidden", "seen", "no_results", "sponsors_only", "search_role", "ranked_all", "note", "weak",
                  "weak_seen", "near", "remote_wanted", "page", "page_start"):
            state.pop(k, None)
        state.update({"role": saved_role, "location": result.get("requested_location"), "want_more": want,
                      "skills": result.get("skills") or [], "level": result.get("level"), "no_strong": True,
                      "city": request.get("home_city", state.get("city")) if isinstance(request, dict) else state.get("city"),
                      "country": (request.get("home_country", state.get("country")) if isinstance(request, dict)
                                  else state.get("country"))})
        state.update({"n_jobs": result.get("n_jobs", 0), "n_scanned": result.get("n_scanned", 0),
                      "n_sources": result.get("n_sources", 0)})
        state.pop("related_offer", None)
        state.pop("related_shown", None)
        if isinstance(request, dict) and request.get("related_offer"):
            state["related_offer"] = request["related_offer"]
        if weak:
            state.update({"weak": weak, "weak_seen": [], "search_role": result["role"]})
        _keep_cv(state, state, cv_text)
        _set_state(sender, state)
        if related_tap and weak:
            state["related_shown"] = True
            return _weaker_reply(sender, state)
        return _no_strong_reply(state, note=note, footer=footer, latency_ms=result["latency_ms"])
    # never the same job twice: jobs this person was shown before (an earlier search or visit) move to the end,
    # marked 'Seen before', so the first page is new to them (copies: the cached job dicts are never changed)
    before = memory.shown_ids(sender) if sender else set()
    seen_lead = ""
    if before and any(j.get("id") in before for j in strong):
        strong = [{**j, "seen_before": True} if j.get("id") in before else j for j in strong]
        old_jobs = [j for j in strong if j.get("seen_before")]
        strong = [j for j in strong if not j.get("seen_before")] + old_jobs
        k = len(old_jobs)
        seen_lead = (f"🆕 New to you first. {k} job{'s' if k != 1 else ''} you've seen before "
                     f"{'is' if k == 1 else 'are'} at the end, marked 👀." if len(strong) > k else
                     "👀 You've seen all of these before. Nothing new for this search yet, so check back soon.")
    result = {**result, "ranked": strong}

    new_state = {
        "role": saved_role,
        "search_role": result["role"],  # the role these results are for (a fallback role, or the user's own)
        "location": home_city if all_local else result["requested_location"],
        "skills": result["skills"],
        "level": result["level"],
        "ranked": _cap_per_company(result["ranked"]),  # no repeated company + title, max 2 per company
        "seen": [],
        "mode": result["mode"],
        "n_jobs": result["n_jobs"],
        "n_scanned": result.get("n_scanned", 0),
        "n_sources": result.get("n_sources", 0),
        "model": model,
        "path": result["path"],
        "note": note.strip(),
        "weak": weak,
        "weak_seen": [],
        "near": NEAR_MILES if near_city else None,
        # the whole country shown because the user's city had none: 'more' keeps saying so
        "wide_from": request.get("home_city") if isinstance(request, dict) and request.get("home_city") and not near_city
        and f"jobs in {request['home_city']} right now, so here's all of" in note else None,
        "want_more": want,
        "fresh_note": n_old,
        "related_offer": request.get("related_offer") if isinstance(request, dict) else None,
        # the place the user chose stays in state, even while showing remote results
        "city": request.get("home_city", state.get("city")) if isinstance(request, dict) else state.get("city"),
        "country": request.get("home_country", state.get("country")) if isinstance(request, dict) else state.get("country"),
    }
    _keep_cv(new_state, state, cv_text)
    picked = _first_page(new_state["ranked"])  # the product promise: your top 3 (more are one tap away)
    new_state["seen"] = [j["id"] for j in picked]
    _set_state(sender, new_state)
    card_title = ""
    if str(saved_role or "").lower() != str(result["role"] or "").lower():
        home = (request.get("home_city") or request.get("home_country") or result["requested_location"]
                if isinstance(request, dict) else result["requested_location"])
        card_title = (f"No {_lc(saved_role)} jobs {where_phrase(home)} today · closest: {_lc(result['role'])}")
    return _page_reply(new_state, picked, note=note, card_title=card_title, first=True,
                       latency_ms=result["latency_ms"], footer=footer, lead=seen_lead)


def _as_related(j: dict) -> dict:
    """A related-role job: labelled 'Related role', capped under 70% fit, and its why line never says 'title match'."""
    why = re.sub(r"Job title matches your search", "Related role from your search", str(j.get("why") or ""))
    why = re.sub(r"Title match only", "Related role only", why)
    return {**j, "related": True, "score": min(int(j.get("score") or 0), TOP10_MIN_FIT - 1),
            **({"why": why} if j.get("why") else {})}


def _plain_first(jobs: list, role: str) -> list:
    """Level not given: among jobs with the same fit %, the plain job comes before its step-up posts (a Teaching
    Assistant before a Higher Level Teaching Assistant). The fit % and the 70% bar don't change."""
    out, run = [], []
    for j in jobs + [None]:
        if run and (j is None or _job_fit(j) != _job_fit(run[0])):
            out += sorted(run, key=lambda x: matcher.is_step_up(str(x.get("title") or ""), role))
            run = []
        if j is not None:
            run.append(j)
    return out


NEAR_MILES = 50      # the first widening ring around a city with no live jobs
FAR_MILES = 200      # a widened search never puts a job further than this from the user's city in the top list
WEAK_MIN_FIT = 55    # below this a job is off-role, never even a 'weaker match'
WEAK_MAX = 20


def _add_remote_pool(result: dict) -> None:
    """An 'anywhere' search: add the index's remote jobs for this role (the general pool is capped and mostly
    on-site, so a 'Remote / anywhere' user would otherwise see 2-7 jobs)."""
    if not sources.enabled():
        return
    prof = {"role": result.get("role"), "skills": result.get("skills") or [], "level": result.get("level"),
            "location": None}
    have = {j.get("id") for j in result.get("ranked") or []}
    extra = []
    for j in _index_hits(str(result.get("role") or ""), "Remote"):
        if isinstance(j, dict) and j.get("id") not in have and places.is_remote(j.get("location", "")):
            have.add(j.get("id"))
            extra.append({**j, **keyword_score(prof, j)})
    if extra:
        result["ranked"] = list(result.get("ranked") or []) + extra
        result["n_jobs"] = int(result.get("n_jobs") or 0) + len(extra)


def _lc(role) -> str:
    """'Data analyst' -> 'data analyst' mid-sentence; acronyms stay ('UX designer')."""
    r = str(role or "")
    return r if r[:2].isupper() else r[:1].lower() + r[1:]


def _parent_role(user_role, search_role) -> str | None:
    """'physics teacher' -> 'teacher' (a parent role: the same head noun, a proper suffix of the user's role) ->
    the specialism the parent leaves out ('physics'); None for anything else ('nurse' -> 'care assistant')."""
    u = re.findall(r"[a-z]+", str(user_role or "").lower())
    r = re.findall(r"[a-z]+", str(search_role or "").lower())
    if not r or len(r) >= len(u) or u[-len(r):] != r:
        return None
    qual = " ".join(u[:-len(r)])
    if re.search(r"\b(?:sen|send|senco|special|mental|autism|autistic|disabilit\w*|paediatric|pediatric|neonatal|"
                 r"forensic|psychiatric)\b", qual):
        return None  # an SEN teacher or a mental health nurse is its own job: a mainstream teacher is not close
    return qual


def _as_parent(j: dict, user_role: str, parent: str, qual: str) -> dict:
    """A parent-role job: a title that names the user's own role keeps its fit; any other says the specialism isn't
    in the title and is capped at 79% (never a Top pick), and its why line never says 'title match'."""
    if matcher._role_hit(user_role, str(j.get("title") or "")) >= 0.99:
        return j
    label = f"{_cap(_lc(parent))} · {qual} not in title"
    why = str(j.get("why") or "")
    why = re.sub(r"Job title matches your search|Related role from your search", label, why)
    why = re.sub(r"Title match only", f"{qual.capitalize()} not in title", why)
    return {**j, "parent_label": label, "parent_qual": qual,
            "score": min(int(j.get("score") or 0), matcher.TOP_PICK_FIT - 1), **({"why": why} if why else {})}


def _is_head_noun_swap(user_role: str, search_role: str) -> bool:
    """A fallback search for just the head noun of the user's role ('Marine biologist' -> 'biologist')."""
    u = re.findall(r"[a-z]+", str(user_role or "").lower())
    r = re.findall(r"[a-z]+", str(search_role or "").lower())
    return len(u) > 1 and r == u[-1:] and " ".join(u) not in _ROLE_FAMILY


_SENIOR_RE = re.compile(r"\b(?:senior|sr|snr|lead|principal|head|staff|director)\b", re.I)


def _page_reply(state: dict, batch: list, *, note: str = "", card_title: str = "", first: bool = False,
                heading: str = "", latency_ms: int = 0, footer: str = "", lead: str = "", headline: str = "",
                start: int = 1, buttons_kind: str = "results") -> dict:
    """One page of results: a short narration line above a card (title, any swap/widen note first, the jobs,
    a fit % explainer, buttons built from state); the full markdown is kept for text-only clients.
    headline: one wording for the reply title, the card title and the narration (e.g. the visa sponsors view).
    A first page with no jobs on it is never a 'best match' page: it is the honest 'no close matches' reply."""
    if first and not batch:
        return _no_strong_reply(state, note=note, footer=footer, latency_ms=latency_ms)
    role = _shown_role(state) or "your search"
    where = state.get("location") or "anywhere + remote"
    n = len(batch)
    sponsors = bool(state.get("sponsors_only"))
    if first and state.get("fresh_note") and "over a month ago" not in lead:
        lead = " ".join(x for x in (lead, "A few of these were posted over a month ago, so check they're still open.")
                        if x)
    state.pop("checked_focus", None)  # new results: "prep me" means these again
    state["page"], state["page_start"] = [j.get("id") for j in batch], start  # 'why 2' / 'prep 1' / 'not for me 3'
    result = {
        "role": role, "location": where, "requested_location": where, "matches": batch,
        "mode": state.get("mode", "quick match"), "n_jobs": state.get("n_jobs", 0),
        "n_scanned": state.get("n_scanned", 0), "n_sources": state.get("n_sources", 0),
        "biggest_gap": _biggest_gap(batch), "show_visa": sponsors, "card_title": headline or card_title, "lead": lead,
        "start": start, "profile": _profile_of(state),
        "typical_pay": typical_pay_line(_strong_capped(state.get("ranked") or []) or batch),
        "extras": [("📅 Events near me", "events"), ("👥 Who to contact", "recruiters")],
        "quick_links": _quick_links(state, batch),
        "tools": [("⚙️ What I'm using", "prefs"), ("🔍 Check a job link", "check_job")],
    }
    shown_where = f"near {state['city']}" if state.get("near") and state.get("city") else where
    phrase = jobs_phrase(_lc(role), shown_where, n)
    if shown_where != where and not (headline or card_title):  # the nearby ring is never 'in the UK'
        result["card_title"] = (f"Your top {n} · {phrase}" if n > 1 else f"Your best match · {phrase}") if first \
            else f"Next {n} · {phrase}"
    sp = _sponsor_words(state)
    if not heading:
        if headline:
            heading = f"🎯 **{headline}**"
        else:
            heading = (f"🎯 **Your top {n} {phrase}{sp}**" if n > 1 else f"🎯 **Your best match: {phrase}{sp}**") if first \
                else f"**Next {n} {phrase}{sp}**:"
    text = (f"⚠️ _{note.strip()}_\n\n" if note.strip() else "") + results_markdown(result, heading=heading)
    # the narration sits right under the title, so it adds what the title doesn't say (how many good matches in all)
    total = max(len(_paged_order(state.get("ranked") or [])), start + n - 1)
    if headline:
        narr = f"{headline} 👇"
    elif first:
        narr = (f"{n} of {total} good matches, best first 👇" if total > n else
                f"All {n} good matches right now 👇" if n > 1 else "Your one good match right now 👇")
    else:
        narr = (f"Jobs {start}-{start + n - 1} of {total} 👇" if n > 1 else f"Job {start} of {total} 👇")
    narr += " Tap **Apply** on any that look right."
    if note.strip() and not (first and card_title):  # a swap is already in the title and on the card
        narr = f"⚠️ {note.strip()} " + narr
    n_senior = sum(bool(_SENIOR_RE.search(matcher._level_title(str(j.get("title"))))) for j in batch)
    if first and not state.get("level") and n_senior * 2 > n:
        tip = ("This is a senior role. Tell me your level, e.g. *junior* or *2-4 years*." if n == 1 else
               "Most of these are senior roles. Tell me your level, e.g. *junior* or *2-4 years*.")
        narr += " " + tip
        text += "\n\n" + tip
    if headline:
        title = f"Job Elf · {headline}"
    elif first and card_title:  # a same-family swap: the title says what the card says ('No X today · closest: Y')
        title = f"Job Elf · {card_title}"
    else:
        title = (f"Job Elf · Your top {n} {phrase}" if n > 1 else f"Job Elf · Your best match: {phrase}") if first \
            else f"Job Elf · More {jobs_phrase(_lc(role), shown_where)}" + (
                f" (none in {state['wide_from']})" if state.get("wide_from") and shown_where == where else "")
    meta = results_card(result, heading=heading, buttons=_action_buttons(state, buttons_kind), note=note)[1]
    actions = [f"Say **more**, **why 1**, or a new search like *{_cap(_lc(role))} jobs in another city*."]
    return _reply(title, text, actions, model=state.get("model", "none"), footer_extra=footer,
                  metadata=meta, latency_ms=latency_ms, narration=narr)


# ---------- Buttons built from state (never the same 8 everywhere) ----------
_ONSITE_RE = re.compile(r"nurs|carer|care (?:assistant|worker)|support worker|health ?care|midwi|paramedic|doctor|physio|"
                        r"pharmac|dentist|dental|teach|tutor|lectur|classroom|nursery|barista|chef|\bcook|waiter|"
                        r"waitress|bartender|retail|store|shop|cashier|sales assistant|hotel|kitchen|housekeep|cleaner|"
                        r"porter|driver|electrician|plumber|carpenter|joiner|builder|mechanic|warehouse|guard|"
                        r"receptionist|hairdress|beautician|security (?:officer|guard)|door supervisor|steward|picker|packer|"
                        r"operative|forklift|caretaker|groundskeep|gardener|lifeguard|nanny|childcare|crew|"
                        r"customer assistant|waiting staff|bar staff|kitchen staff", re.I)


def _remote_makes_sense(role) -> bool:
    """A ward nurse or a barista can't work remotely: never suggest 'remote only' to them."""
    return not _ONSITE_RE.search(str(role or ""))


_BOARD_SECTORS = [
    ("healthcare", re.compile(r"nurs|health ?care|midwi|paramedic|doctor|physio|pharmac|radiograph|clinic|dental|"
                              r"dentist|surgeon|\bgp\b|occupational therap", re.I)),
    ("education", re.compile(r"teach|tutor|lectur|classroom|school|nursery|early years|senco", re.I)),
    ("care", re.compile(r"carer|care (?:assistant|worker|home)|support worker|social worker|domiciliary", re.I)),
    ("retail", re.compile(r"retail|store|shop|cashier|sales assistant|barista|chef|\bcook|waiter|waitress|bartender|"
                          r"hotel|kitchen|housekeep", re.I)),
    ("hands-on", re.compile(r"security (?:officer|guard|operative)|door supervisor|\bsia\b|warehouse|picker|packer|forklift|\bdriver|courier|"
                            r"clean(?:er|ing)|plumb|electrician|carpent|joiner|bricklay|plaster|labourer|"
                            r"construction|mechanic|handyman|decorator|roofer|welder|gardener|caretaker|porter|"
                            r"factory|operative|machine operator|groundwork|scaffold", re.I)),
]
# The public health service is named only where it exists ('NHS' in the UK, 'HSE' in Ireland).
_HEALTH_SERVICE = {"united kingdom": "NHS", "ireland": "HSE"}
# Indeed's own site for each country (a US link is useless to someone in Dublin or Berlin).
_INDEED_HOSTS = {
    "united kingdom": "uk.indeed.com", "ireland": "ie.indeed.com", "united states": "www.indeed.com",
    "canada": "ca.indeed.com", "australia": "au.indeed.com", "new zealand": "nz.indeed.com",
    "india": "in.indeed.com", "germany": "de.indeed.com", "france": "fr.indeed.com", "netherlands": "nl.indeed.com",
    "spain": "es.indeed.com", "italy": "it.indeed.com", "singapore": "sg.indeed.com", "south africa": "za.indeed.com",
    "united arab emirates": "ae.indeed.com", "mexico": "mx.indeed.com", "brazil": "br.indeed.com",
    "japan": "jp.indeed.com", "hong kong": "hk.indeed.com", "philippines": "ph.indeed.com",
    "poland": "pl.indeed.com", "belgium": "be.indeed.com", "switzerland": "ch.indeed.com",
    "austria": "at.indeed.com", "portugal": "pt.indeed.com", "sweden": "se.indeed.com",
}


def _place_country(place) -> str | None:
    p = re.sub(r"^the\s+", "", str(place or "").strip())
    if not p or places.is_remote(p):
        return None
    if places.is_country(p):
        return places.canonical_country(p)
    # a UK town I have coordinates for ('Smethwick', 'Walsall') is in the UK even when it isn't a listed city
    return places.country_of(p) or ("united kingdom" if places.fold(p).strip() in places.UK_COORDS else None)


def _board_words(sector: str, country: str | None) -> str:
    if sector == "retail":
        return "shop, café and hotel jobs"
    if sector == "hands-on":
        return "trade, warehouse, driving, security and cleaning jobs"
    service = _HEALTH_SERVICE.get(country or "")
    return f"{service}, school and care jobs" if service else "health, school and care jobs"


def _sector_board(role, place) -> tuple[str, str, str] | None:
    """(sector, board name, search URL) for a field my sources barely cover, so the user gets a useful exit."""
    import urllib.parse

    r = str(role or "")
    sector = next((name for name, rx in _BOARD_SECTORS if rx.search(r)), None)
    if not sector:
        return None
    p = re.sub(r"^the\s+", "", str(place or "").strip())
    if places.is_remote(p):
        p = ""
    country = _place_country(p)
    uk = country == "united kingdom"
    q = urllib.parse.quote_plus
    nation = places.uk_nation(p) if uk else None  # NHS Jobs is England and Wales, Teaching Vacancies England only
    if sector == "healthcare" and uk and nation not in ("scotland", "northern ireland"):
        return sector, "NHS Jobs", f"https://www.jobs.nhs.uk/candidate/search/results?keyword={q(r)}&location={q(p)}"
    if sector == "education" and uk and nation in ("england", None):
        return (sector, "Teaching Vacancies (gov.uk)",
                f"https://teaching-vacancies.service.gov.uk/jobs?keyword={q(r)}&location={q(p)}")
    host = _INDEED_HOSTS.get(country or "", "www.indeed.com")
    return sector, "Indeed", f"https://{host}/jobs?q={q(r)}&l={q(p)}"


_RELATED_CACHE: dict = {}
_RELATED_TTL_SECONDS = 600.0


def _related_candidates(role) -> list[str]:
    low = str(role or "").lower().strip()
    rel = [r for r in _broader_roles(low) if r.lower() != low]
    for roles in SECTOR_ROLES.values():
        if any(r.lower() == low for r in roles):
            rel += [r.lower() for r in roles if r.lower() != low]
            break
    return list(dict.fromkeys(rel))


_LEVEL_UP_RE = re.compile(r"\b(?:manager|head|lead|senior|director|supervisor|principal|chief)\b", re.I)


def _related_role(role, place=None, level=None) -> str | None:
    """A real related title to try ('Nurse' -> 'registered nurse'), never an unrelated one, and only one that has at
    least one live 70%+ job in the place (so 'Try: X' never leads to another empty page)."""
    cands = _related_candidates(role)
    if level in ("entry", "junior") or (level is None and not _LEVEL_UP_RE.search(str(role or ""))):
        # a sideways step at the same level: a junior barista is never told to try 'store manager'
        cands = [c for c in cands if not _LEVEL_UP_RE.search(c)]
    if not cands:
        return None
    where = re.sub(r"^the\s+", "", str(place or "").strip()) or None
    if where and places.is_remote(where):
        where = _remote_location(places.remote_country(where))
    key = (str(role or "").lower(), str(where or "").lower(), level)
    hit = _RELATED_CACHE.get(key)
    if hit and time.monotonic() - hit[0] < _RELATED_TTL_SECONDS:
        return hit[1]
    found = None
    for r in cands[:6]:
        hits = _index_hits(r, where)
        if where:
            hits = [j for j in hits if not isinstance(j, dict) or not j.get("location") or _in_place(j, where)]
        # a hit we can't score (no title) gets the benefit of the doubt; a scored one must reach the top list
        if any(not isinstance(j, dict) or not j.get("title") for j in hits) \
                or _strong_hits(hits, {"skills": [], "level": level}, r, where):
            found = r
            break
    if len(_RELATED_CACHE) > 512:
        _RELATED_CACHE.clear()
    _RELATED_CACHE[key] = (time.monotonic(), found)
    return found


def _related_place(state: dict):
    """Where a 'Try: <related role>' search would run: the place the last search covered (a remote search stays
    remote)."""
    loc = str(state.get("location") or "")
    if places.is_remote(loc):
        return loc
    return _search_place(state) or _home_place(state) or state.get("location")


def _state_related(state: dict) -> str | None:
    if state.get("related_offer"):
        return None  # the offer's own 'Show {related} jobs (closest)' button is already there
    rel = _related_role(state.get("role"), _related_place(state), state.get("level"))
    if rel and state.get("weak") and str(state.get("search_role") or "").lower() == rel.lower():
        return None  # those jobs are already behind 'Show weaker matches' (as related roles, under 70%)
    return rel


def _widen_button(state: dict):
    """Results from the nearby ring: one tap to see the whole country instead."""
    if not state.get("near") or not state.get("country"):
        return None
    shown = places.country_display(state["country"]) if places.is_country(state["country"]) else state["country"]
    return (f"🔭 All of {re.sub(r'^the ', 'the ', shown)}", "widen")


def _anywhere(state: dict) -> bool:
    """A 'Remote / anywhere' search (no place at all)."""
    return not str(state.get("location") or "").strip() and not state.get("city") and not state.get("country")


def _related_button(related: str) -> tuple:
    return (f"Show {_lc(related)} jobs (closest)", {"action": "related", "value": related})


def _action_buttons(state: dict, kind: str = "results") -> list:
    """kind: 'results' (jobs on screen), 'exhausted' (every match shown), 'none' (no live / no close match),
    'weaker' (a page of weaker matches)."""
    loc = str(state.get("location") or "")
    remote_now = places.is_remote(loc) or _anywhere(state)  # an 'anywhere' search already includes remote jobs
    remote_btn = ("🏠 Remote only", "remote") if not remote_now and _remote_makes_sense(state.get("role")) else None
    weaker_left = bool(next_unseen(state.get("weak") or [], state.get("weak_seen") or []))
    weaker_btn = ("Show weaker matches (under 70%)", "weaker") if weaker_left else None
    out: list = []
    if kind in ("results", "top"):
        n = len(next_unseen(_strong_capped(state.get("ranked") or []), state.get("seen", []), backfill=True))
        if n:
            out.append((f"See {n} more good match{'es' if n != 1 else ''}", "more"))
        total = len(_paged_order(state.get("ranked") or []))
        if total > FIRST_PAGE and kind == "results":  # the Top 20 shortlist (never on the Top 20 page itself)
            out.append(("🏆 Top 20 (70%+ fit)" if total >= TOP_LIST else f"🏆 All {total} good matches (70%+)", "top10"))
        elif weaker_btn and total <= FIRST_PAGE:  # 3 or fewer good matches: the close ones are one tap away
            out.append(("Show close matches (under 70%)", "weaker"))
        widen = _widen_button(state)
        if widen:
            out.append(widen)
        if state.get("related_offer"):  # the user's own role further out is on screen; the related role is one tap
            out.append(_related_button(state["related_offer"]))
        if state.get("sponsors_only"):
            out.append(("Show all employers", "sponsors_off"))
        elif visa.search_is_uk(loc) and not remote_now:
            out.append(("🛂 Visa sponsors only", "sponsors"))
        if remote_btn:
            out.append(remote_btn)
        out.append(("Change search", "refine"))
        if not state.get("cv") and len(out) < 5:
            out.append(("📝 Add my CV", "cv"))
        return out[:6]
    if kind in ("exhausted", "weaker"):
        widen = _widen_button(state)
        if widen:
            out.append(widen)
        if weaker_btn:
            out.append((weaker_btn[0].replace("Show weaker", "More weaker") if kind == "weaker" else weaker_btn[0],
                        "weaker"))
        if state.get("sponsors_only"):
            out.append(("Show all employers", "sponsors_off"))
        if remote_btn:
            out.append(remote_btn)
        return out[:3] + [("📍 Change place", {"action": "edit", "value": "city"}), ("🔎 New search", "start")]
    if weaker_btn:
        out.append(weaker_btn)
    board = _sector_board(state.get("role"), _home_place(state) or loc)
    if board:
        out.append((f"Search {board[1]} ↗", board[2]))
    rel = _state_related(state)
    if state.get("related_offer"):
        out.insert(0, _related_button(state["related_offer"]))
    elif rel:
        out.append((f"🔁 Try: {rel}", {"action": "role", "value": rel}))
    if state.get("role"):  # nothing good listed today: recruiters for this kind of job often know of more
        out.append(("👥 Recruiters for this job", "recruiters"))
    if remote_btn:
        out.append(remote_btn)
    out.append(("📍 Change place", {"action": "edit", "value": "city"}))
    if not state.get("cv") and not board:
        out.append(("📝 Add my CV", "cv"))
    out = out[:5]
    out.append(("🔎 New search", "start"))  # always a way out
    return out


def _state_card(state: dict) -> dict | None:
    """Fresh buttons for a card-less reply, chosen from what the user can actually do next."""
    if state.get("ranked"):
        kind = "results" if next_unseen(_strong_capped(state["ranked"]), state.get("seen", []), backfill=True) else "exhausted"
    elif state.get("no_results") or state.get("no_strong"):
        kind = "none"
    else:
        return None
    return quick_actions_card("What next?", _action_buttons(state, kind))


def _honest_extra(role, place) -> str:
    """For fields my sources barely cover: say so, and link the job board that field really uses."""
    board = _sector_board(role, place)
    if not board:
        return ""
    sector, name, url = board
    p = re.sub(r"^the\s+", "", str(place or "")).strip()
    where = f" in {p}" if p and not places.is_remote(p) else ""
    link = f"👉 [Search {_lc(role)} jobs{where} on {name} ↗]({url})"
    country = _place_country(p)
    if name == "Indeed" and sector in ("healthcare", "education") and country == "united kingdom":
        return (f"To be honest, the NHS and school job sites I check cover England (and Wales for the NHS), so I see "
                f"very few {_board_words(sector, country)} here. {link}")
    if sector == "hands-on":
        return (f"To be honest, I see very few {_board_words(sector, country)}: most are on Indeed or with local "
                f"agencies. {link}")
    if country == "united kingdom" and sector in ("healthcare", "care"):
        return (f"To be honest, I check NHS Jobs directly, but I still miss some NHS, school and care jobs: many "
                f"care homes and GP practices only advertise on their own sites or Indeed. {link}")
    if country == "united kingdom" and sector == "education":
        return (f"To be honest, I check Teaching Vacancies (gov.uk) directly, but independent schools and "
                f"tutoring agencies often advertise elsewhere. {link}")
    if country == "united kingdom" and sector == "retail":
        return (f"To be honest, I check a few big UK employers directly (supermarkets, high-street shops, pub "
                f"chains), but most shops, cafés and hotels hire through Indeed. {link}")
    return (f"To be honest, I mostly see company career sites and tech job boards, so I see very few "
            f"{_board_words(sector, country)}. {link}")


def _related_tip(role, place, level=None) -> str:
    rel = _related_role(role, place, level)
    p = re.sub(r"^the\s+", "", str(place or "")).strip()
    if not rel:
        return "Try a nearby city or a broader job title."
    return f"Try *{rel} jobs{' in ' + p if p and not places.is_remote(p) else ''}*."


def _no_live_reply(state: dict, where_label: str | None = None, footer: str = "", latency_ms: int = 0) -> dict:
    """Nothing live: an honest 'none', a role-specific tip, and buttons that lead somewhere."""
    role = state.get("role") or "your search"
    loc = state.get("location") or ""
    place = _home_place(state) or loc
    what = (f"{_lc(role)} jobs in {where_label}" if where_label else jobs_phrase(_lc(role), loc))
    text = f"I couldn't find any live **{what}** in my sources today, and I won't pad your results with jobs you can't take."
    if state.get("level") and state.get("role"):  # 'senior pharmacist': the level was not why nothing was found
        text += f" I searched all {_lc(role)} levels."
    extra = _honest_extra(role, place)
    tip = _related_tip(role, _related_place(state) or place, state.get("level"))
    text += "\n\n" + (extra or tip)
    return _reply("Job Elf · No live matches", text, [tip], status="no_results",
                  footer_extra=footer, latency_ms=latency_ms, narration=text,
                  metadata=quick_actions_card("What next?", _action_buttons(state, "none")))


TOP10_MIN_FIT = 70
TOP_LIST = 20  # 'Top 20 (70%+ fit)': the full shortlist, never padded with weaker jobs
FIRST_PAGE = 3
_TOP10_PREFIX_RE = re.compile(r"^\s*(?:show (?:me )?(?:the )?)?(?:top\s*(?:10|20)|top (?:ten|twenty)|best (?:10|20)|(?:10|20) best)"
                              r"\s+(?:of\s+)?(?=\S)", re.I)


def _job_fit(j: dict):
    fit = j.get("score") if j.get("score") is not None else j.get("fit")
    try:
        return int(fit)
    except (TypeError, ValueError):
        return None


def _strong_capped(ranked: list) -> list:
    """TOP10_MIN_FIT%+ jobs, max 2 per company, no repeated company + title, order kept."""
    return [j for j in _cap_per_company(ranked) if _job_fit(j) is None or _job_fit(j) >= TOP10_MIN_FIT]


def _paged_order(ranked: list) -> list:
    """Every good match in the order the pages show them (first page, then each 'more' page: one job per company
    per page). The first page, 'more' and Top 10 all come from this one list, so their counts always agree."""
    strong = _strong_capped(ranked)
    out: list = []
    seen: list = []
    while True:
        page = next_unseen(strong, seen, FIRST_PAGE, backfill=True)
        if not page:
            return out
        out += page
        seen += [j["id"] for j in page]


def _first_page(ranked: list) -> list:
    """The first page of good matches (one job per company, topped up when fewer companies are left)."""
    return next_unseen(_strong_capped(ranked), [], FIRST_PAGE, backfill=True)


def _pick_top10(ranked: list) -> list:
    """The first TOP_LIST (20) good matches, in page order (see _paged_order)."""
    return _paged_order(ranked)[:TOP_LIST]


def _second_roles(ranked: list, picked: list) -> list:
    """Strong 2nd jobs at companies in `picked` (left out of a one-per-company page; 'more' shows them)."""
    ids = {j["id"] for j in picked}
    return [j for j in _strong_capped(ranked) if j["id"] not in ids]


def _no_strong_reply(state: dict, note: str = "", footer: str = "", latency_ms: int = 0) -> dict:
    """Nothing at 70%+ fit: say so plainly, show no weak jobs, keep the search so the buttons still work."""
    role = state.get("role") or "your search"
    where = state.get("location") or "anywhere + remote"
    text = (f"None of the live **{jobs_phrase(_lc(role), where)}** reach {TOP10_MIN_FIT}% fit for you right now, "
            f"and I won't pad your results with weak or off-role matches.")
    if note.strip():
        text = f"_{note.strip()}_\n\n" + text
    far = [j for j in state.get("weak") or [] if isinstance(j, dict) and isinstance(j.get("miles"), (int, float))
           and j["miles"] >= matcher.RELOCATION_MILES and not j.get("related")]
    if far:  # the right job exists, only further away: say where, so the user can decide about moving
        near = min(far, key=lambda j: j["miles"])
        town = (places.location_towns(near.get("location", ""))[:1]
                or [str(near.get("location") or "").split(",")[0].strip()])[0]
        home = _home_place(state) or where
        text = (f"No **{_lc(role)}** jobs near {home} reach {TOP10_MIN_FIT}% fit right now. I found **{len(far)}** "
                f"further away; the nearest is in {town.title()} (~{near['miles']} miles). "
                f"Tap **Show weaker matches** to see them, each marked with its distance.")
        if note.strip():
            text = f"_{note.strip()}_\n\n" + text
    elif state.get("weak"):
        text += " Tap **Show weaker matches** to see the closest ones anyway."
    place = _home_place(state) or where
    rel = _state_related(state)
    p = re.sub(r"^the\s+", "", str(_related_place(state) or place or "")).strip()
    tip = (f"Try *{rel} jobs{' in ' + p if p and not places.is_remote(p) else ''}*." if rel else
           "Try a nearby city or a broader job title." if not state.get("weak") else "")
    extra = _honest_extra(role, place) or tip
    if extra:
        text += "\n\n" + extra
    return _reply("Job Elf · No close matches yet", text, [tip] if tip else [],
                  status="no_results", footer_extra=footer, latency_ms=latency_ms, narration=text,
                  metadata=quick_actions_card("What next?", _action_buttons(state, "none")))


def _nothing_live_reply(state: dict, kind: str = "") -> dict:
    """Follow-up tap after a search that found NO live jobs at all: say so (never 'below 70% fit')."""
    role = state.get("role") or "your search"
    where = state.get("location") or "anywhere + remote"
    what = {"sponsors": "check against the UK visa sponsor register", "more": "show more of",
            "top10": "rank"}.get(kind, "show")
    text = f"There are no live **{jobs_phrase(_lc(role), where)}** right now, so there's nothing to {what}."
    place = _home_place(state) or where
    tip = _related_tip(role, _related_place(state) or place, state.get("level"))
    text += "\n\n" + tip
    return _reply(f"Job Elf · No live {role} jobs to {what.split()[0]}", text, [tip],
                  status="no_results", narration=text,
                  metadata=quick_actions_card("What next?", _action_buttons(state, "none")))


def _no_ranked_reply(state: dict, kind: str, sender: str = "") -> dict:
    if state.get("no_results"):
        return _nothing_live_reply(state, kind)
    if state.get("role") and state.get("all_hidden"):
        text = (f"No more {_lc(_shown_role(state) or state['role'])} matches to show: you've hidden every one from "
                f"this search ({_where_now(state)}). Your search is still saved. Say **my preferences** to undo a hide, or try "
                f"another place or a related job.")
        return _reply("Job Elf · Your search is still here", text, [], narration=text,
                      metadata=quick_actions_card("What next?", _action_buttons(state, "exhausted"), text=text))
    if state.get("role"):
        return _no_strong_reply(state)
    return _need_search_reply(sender, state)


def _sponsor_words(state: dict) -> str:
    if not state.get("sponsors_only"):
        return ""
    ranked = state.get("ranked") or []
    return " at UK visa sponsors" if visa.count_licensed(ranked) == len(ranked) else " at confirmed or possible UK visa sponsors"


def _top10_reply(state: dict, sender: str = "") -> dict:
    """Up to TOP_LIST (20) good matches (70%+) from the sender's last search: the same list, order and cut that
    'more' pages through, so the counts always agree. Fewer than 20 qualify: all of them, said plainly (never
    padded with weaker jobs)."""
    ranked = state.get("ranked") or []
    if not ranked:
        return _no_ranked_reply(state, "top10", sender)
    order = _paged_order(ranked)
    picked = order[:TOP_LIST]
    if not picked:
        return _no_strong_reply(state)
    role = _shown_role(state) or "your search"
    where = state.get("location") or "anywhere + remote"
    n, total = len(picked), len(order)
    phrase = jobs_phrase(_lc(role), where, n)
    sp = _sponsor_words(state)
    if total <= TOP_LIST:
        headline = (f"All {n} good matches: {phrase}{sp}" if n > 1 else f"Your 1 good match: {phrase}{sp}")
        lead = (f"These are all {n} jobs at {TOP10_MIN_FIT}%+ fit right now. I never pad the list with weaker ones."
                if 1 < n < TOP_LIST else "")
    else:
        headline = f"Your top {TOP_LIST} of {total} good matches: {phrase}{sp}"
        lead = ""
    seen_now = set(state.get("seen") or [])
    state["seen"] = list(dict.fromkeys(list(state.get("seen") or []) + [j["id"] for j in picked]))  # 'more' never repeats
    if sender:
        _set_state(sender, state)
    n_new = sum(j.get("id") not in seen_now for j in picked)
    if seen_now and n_new and n_new < n:
        lead = (lead + " " if lead else "") + f"{n_new} of these {'is' if n_new == 1 else 'are'} new to you."
    return _page_reply(state, picked, first=True, headline=headline, lead=lead, buttons_kind="top")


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


def _sponsor_headline(shown: int, n: int, licensed: int, role: str) -> str:
    """'Your top 3 of 11 data analyst jobs at UK visa sponsors' / 'Your 2 data analyst jobs, possibly at visa
    sponsors'. A 'possible' (name close match) employer is never counted as a UK visa sponsor."""
    noun = f"{_lc(role)} job{'s' if n != 1 else ''}"
    if licensed == n:
        core = f"{n} {noun} at UK visa sponsors"
    elif licensed == 0:
        core = f"{n} {noun}, possibly at visa sponsors"
    else:
        core = f"{n} {noun}: {licensed} at UK visa sponsors, {n - licensed} possibly"
    return f"Your top {shown} of {core}" if shown < n else f"Your {core}"


def _sponsors_reply(sender: str, state: dict, first_search: bool = False) -> dict:
    """Filter the last results to UK visa sponsors, best fit first (confirmed and possible sponsors mixed); the
    unfiltered list is kept so 'Show all employers' undoes it."""
    ranked_all = state.get("ranked_all") or state.get("ranked") or []
    if not ranked_all:
        if state.get("role"):  # nothing to filter yet: still remember the choice, so the next search uses it
            state["sponsors_only"] = True
            _set_state(sender, state)
            reply = _no_ranked_reply(state, "sponsors", sender)
            note = "Visa sponsors only is on: I'll use it for your next search."
            reply["narration"] = (note + " " + str(reply.get("narration") or "")).strip()
            reply["text"] = note + "\n\n" + str(reply.get("text") or "")
            return reply
        return _no_ranked_reply(state, "sponsors", sender)
    if not visa.is_loaded():
        return _reply("Job Elf · Sponsor register loading",
                      "The UK visa sponsor register is still loading. Try again in a minute.",
                      ["Tap **Visa sponsors only** again shortly."])
    role = _shown_role(state) or "your search"
    where = state.get("location") or ""
    if not visa.search_is_uk(where):
        what = jobs_phrase(_lc(role), where or "anywhere + remote")
        return _reply("Job Elf · Visa sponsor data covers the UK only",
                      f"My visa sponsor data is the **UK** Home Office register, so it only applies to UK jobs. "
                      f"It can't tell you which **{what}** sponsor visas.",
                      ["Search a UK city (e.g. *" + role + " jobs in London*), then tap **Visa sponsors only**."])
    filtered = _cap_per_company(visa.filter_sponsors(ranked_all))
    if not filtered:
        n = len(ranked_all)
        if first_search:  # nothing shown yet: never 'your other results are still here'
            what = jobs_phrase(_lc(role), where, n)  # 'chef jobs in Cumbria': the place is always said
            text = ((f"I found 1 {what}, but its employer isn't" if n == 1 else
                     f"I found {n} {what}, but {'neither' if n == 2 else 'none'} of the employers "
                     f"{'is' if n == 2 else 'are'}") + " on the UK visa sponsor list, so there are no sponsor jobs "
                    "to show. Tap **Show all employers** to see them anyway, or try a bigger city for sponsor jobs.")
        else:
            text = (f"Your 1 {_lc(role)} match isn't at a UK visa sponsor." if n == 1 else
                    f"None of your {n} {_lc(role)} matches are at a UK visa sponsor.") + " Your other results are still here."
        btns = [("Show all employers", "sponsors_off")]
        uk_search = _place_country(where) == "united kingdom" or (places.is_remote(where)
                                                                 and places.remote_country(where) == "united kingdom")
        if uk_search and not re.search(r"london", where, re.I):
            btns.append(("Try London", {"action": "place", "value": "London"}))
        btns.append(("Change search", "refine"))
        return _reply(f"Job Elf · No visa sponsors in your {role} results", text, [], narration=text,
                      metadata=quick_actions_card("What next?", btns))
    state["ranked_all"], state["ranked"], state["sponsors_only"] = ranked_all, filtered, True
    batch = _first_page(filtered)  # one per company, like "more"
    state["seen"] = [j["id"] for j in batch]
    _set_state(sender, state)
    headline = _sponsor_headline(len(batch), len(_paged_order(filtered)), visa.count_licensed(filtered), role)
    return _page_reply(state, batch, first=True, headline=headline, note=state.get("note") or "",
                       lead="Sponsorship usually also needs a salary of at least £41,700 (check gov.uk).")


def _sponsors_off_reply(sender: str, state: dict) -> dict:
    """Undo 'Visa sponsors only': every employer again, from the top."""
    if state.get("ranked_all"):
        state["ranked"] = state.pop("ranked_all")
    state.pop("sponsors_only", None)
    if not state.get("ranked"):
        return _no_ranked_reply(state, "more", sender)
    batch = _first_page(state["ranked"])
    state["seen"] = [j["id"] for j in batch]
    _set_state(sender, state)
    return _page_reply(state, batch, first=True)


def _more_reply(sender: str, state: dict) -> dict:
    """The next page of good (70%+) matches; never a weaker job under a 'good match' label."""
    started = time.perf_counter()
    if not state.get("ranked"):
        return _no_ranked_reply(state, "more", sender)
    batch = next_unseen(_strong_capped(state["ranked"]), state.get("seen", []), backfill=True)
    footer = f"path: {state.get('path', 'quick')} | scanned {state.get('n_scanned') or state.get('n_jobs', 0)} live jobs"
    if not batch:
        if state.get("near") and state.get("city"):  # the search covered the towns near the city, not the country
            shown = places.country_display(state.get("country") or "") if state.get("country") else ""
            text = (f"That's every good match for **{_lc(_shown_role(state))} jobs within {state['near']} miles of "
                    f"{state['city']}{_sponsor_words(state)}** right now."
                    + (f" Tap **All of {shown}** to search the whole country." if shown else ""))
        else:
            text = (f"That's every good match for **{jobs_phrase(_lc(_shown_role(state)), state.get('location') or 'anywhere + remote')}"
                    f"{_sponsor_words(state)}** right now.")
        if state.get("weak") and next_unseen(state["weak"], state.get("weak_seen") or []):
            text += " Tap **Show weaker matches** to see the ones under 70% fit."
        return _reply("Job Elf · That's every live match", text, [f"Send a new search, e.g. {EXAMPLE_SEARCH}."],
                      model=state.get("model", "none"), footer_extra=footer, narration=text,
                      metadata=quick_actions_card("What next?", _action_buttons(state, "exhausted")))
    start = len(state.get("seen") or []) + 1  # numbering carries on: 4, 5, 6
    state["seen"] = list(state.get("seen", [])) + [j["id"] for j in batch]
    _set_state(sender, state)
    role = _shown_role(state)
    return _page_reply(state, batch, footer=footer, latency_ms=int((time.perf_counter() - started) * 1000),
                       start=start,
                       card_title=f"Next {len(batch)} · {jobs_phrase(role, state.get('location') or 'anywhere + remote', len(batch))}")


def _widen_reply(sender: str, state: dict) -> dict:
    """'All of the UK' after a nearby-ring result: the same search across the whole country (the city is kept)."""
    if not state.get("role"):
        return _need_search_reply(sender, state)
    city, country = state.get("city") or "", state.get("country") or ""
    if not country:
        return _change_search_reply(state)
    shown = places.country_display(country) if places.is_country(country) else country
    request = {"role": state["role"], "user_role": state["role"], "location": country, "level": state.get("level"),
               "skills": list(state.get("skills") or []), "years": None, "strict_place": country,
               "strict_country": country, "home_city": city, "home_country": country}
    note = f"Showing jobs across all of {shown}, beyond {city}. Check each job's location." if city else ""
    had = bool(state.get("sponsors_only"))
    return _carry_sponsors(sender, had, _search_reply(sender, request, state, cv_text=state.get("cv", ""), note=note))


def _weak_order(jobs: list) -> list:
    """Weaker matches nearest first (in town, then within 50, 100 miles, then further), best fit first in each ring:
    a 65% job 300 miles away never comes before a 65% job down the road."""
    def ring(j: dict) -> int:
        m = j.get("miles")
        if not isinstance(m, (int, float)):
            return 1  # place unknown (remote, a county, the whole country): after local jobs, before far ones
        return 0 if m <= 15 else 1 if m <= 50 else 2 if m <= 100 else 3
    return sorted(jobs, key=lambda j: (ring(j), -(_job_fit(j) or 0)))


def _weaker_reply(sender: str, state: dict) -> dict:
    """'Show weaker matches (under 70%)': the closest jobs that missed the 70% cut, clearly labelled as such."""
    weak = _weak_order(state.get("weak") or [])
    batch = next_unseen(weak, state.get("weak_seen") or [])
    role = _shown_role(state) or state.get("role") or "your search"
    where = state.get("location") or "anywhere + remote"
    if not batch:
        text = (f"That's every weaker match for **{jobs_phrase(_lc(role), where)}** too." if weak else
                f"I have no weaker matches for **{jobs_phrase(_lc(role), where)}**.")
        return _reply("Job Elf · No more weaker matches", text, [], narration=text,
                      metadata=quick_actions_card("What next?", _action_buttons(state, "exhausted")))
    start = len(state.get("weak_seen") or []) + 1
    state["weak_seen"] = list(state.get("weak_seen") or []) + [j["id"] for j in batch]
    if state.get("role"):
        _set_state(sender, state)
    headline = f"Weaker matches (under 70%): {jobs_phrase(_lc(role), where, len(batch))}"
    lead = ("These miss the 70% cut (a related role, a higher level, or few of your skills). "
            "Check each ad before you apply.")
    if state.get("related_shown"):  # tapped 'Show {related} jobs (closest)'
        headline = f"Related role: {jobs_phrase(_lc(role), where, len(batch))}"
        lead = (f"No live {_lc(state.get('role') or 'matching')} jobs here, so these are {_lc(role)} jobs, the closest "
                f"related role. Each is capped under 70% fit. Check each ad before you apply.")
    reply = _page_reply(state, batch, headline=headline, start=start, buttons_kind="weaker", lead=lead)
    reply["narration"] = f"{headline} 👇 Check each ad before you apply."
    return reply


_CV_HEADER_RE = re.compile(r"^\s*[A-Z][\w'’.-]+(?:\s+[A-Z][\w'’.-]+){1,3}\s*[-–—|,]\s*\S")


def _cv_on_results(text: str, state: dict, request: dict) -> bool:
    """A short 'about me' pasted once a search exists ('Experienced barista, 3 years at Costa. Latte art, cash
    handling, customer service'): it adds to that search like a CV, never restarts the questions."""
    if not state.get("role") or request.get("location") or len(text) < 60 or _question_not_search(text):
        return False
    skills = {str(x).lower() for x in (request.get("skills") or [])} | {x.lower() for x in _vocab_skills(text)}
    return len(skills) >= 3 and bool(request.get("years") or re.search(r"\bexperience[ds]?\b", text, re.I))


def _looks_like_cv(text: str) -> bool:
    text = str(text or "")
    if re.match(r"^\s*(?:my\s+)?(?:cv|resume)\s*[:\-]", text, re.I):
        return True
    if re.match(r"^\s*(?:(?:hi|hello|hey)[\s,!.]+)?(?:here(?:'s| is)|this is|below is|i'?ll paste|pasting)\s+my\s+"
                r"(?:cv|resume|profile)\b", text, re.I):
        return True
    lines = [ln for ln in text.splitlines() if ln.strip()]
    n_skills = len(_vocab_skills(text[:20000]))
    if len(text) > 80 and _CONTACT_RE.search(text[:4000]) and (n_skills >= 1 or _cv_role(text)):
        return True  # a one-line pitch with an email or phone number: 'Jane, jane@x.com. Data analyst, 3 years...'
    if len(text) > 80 and _CV_SKILLS_LABEL_RE.search(text) and n_skills >= 3 and _cv_role(text):
        return True  # '... Skills: SQL, Python, Tableau, Excel'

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


# Bounded, anchored at the start of a word: an unbounded '[\w.+-]+@' backtracks from every position of a long word
# run (a 40k-char paste took 5s+), so a pasted wall of text could stall the agent for every user.
_CONTACT_RE = re.compile(r"(?<![\w.+-])[\w.+-]{1,64}@[\w-]{1,63}\.[\w.]{1,63}|(?:\+\d{1,3}[\s-]?)?(?:\(?\d{2,5}\)?[\s-]?){2,4}\d{3,4}\b")
_CV_SKILLS_LABEL_RE = re.compile(r"\b(?:key\s+)?skills\s*:", re.I)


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
            # a one-line pitch: only its first sentences ('Jane, jane@x.com. Data analyst with 3 years...')
            line = m.group(1) if m else (line[:200] if _CONTACT_RE.search(line[:200]) else "")
        line = re.sub(r"^\s*(?:(?:hi|hello|hey)[\s,!.]+)?(?:here(?:'s| is)|this is|below is)\s+my\s+(?:cv|resume|profile)"
                      r"\s*[:\-.]?\s*", "", line, flags=re.I)
        for seg in re.split(r"\s+[-–—]\s+|[|•·,;()]|\s[-–—]|[-–—]\s|(?<=[a-z0-9])\.\s", line):
            seg = re.sub(r"\s+(?:at|for|with)\s+.*$|\s+\d{1,2}\s*\+?\s*(?:years?|yrs?)\b.*$", "", seg, flags=re.I)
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
    skills = _vocab_skills(text[:20000])  # skills before the text is cut down for storage
    if "\n" in text.strip():  # a whole CV: cv_reader reads it section by section; anything unclear is asked
        read = cv_reader.read(text, _resolve_place)
        place = read["place"] or {}
        return {"role": read["role"] or _cv_role(text), "place": read["place"], "location": place.get("city"),
                "skills": skills, "level": read["level"]}
    years = re.search(r"(\d{1,2})\s*\+?\s*(?:years?|yrs?)", text, re.I)  # a one-line 'about me'
    where = matcher._find_location(text[:600])
    return {"role": _cv_role(text), "place": _resolve_place(where) if where else None, "location": where,
            "skills": skills, "level": _level_from(text.strip(), int(years.group(1)) if years else None)}


def _is_cv_paste(text: str) -> bool:
    """A pasted CV, whatever words it holds ('event planning', 'recruitment', a portfolio link): read as a CV before
    anything else looks at it. Never a pasted job advert."""
    return len(text) >= 90 and "\n" in text.strip() and (cv_reader.is_cv(text) or _looks_like_cv(text)) \
        and (cv_reader.says_cv(text) or not (cv_reader.is_advert(text) or coach.looks_like_job_ad(text)))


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
INTAKE_STEPS = ("country", "city", "role", "level", "cv")
# First question: the places most people pick, a way out to remote, and 'Other country' for the region list.
TOP_PLACES = ["United Kingdom", "United States", "India", "Germany", "Canada", "Australia", "Remote / anywhere",
              "Other country"]
TOP_PLACE_LABELS = {"United Kingdom": "UK", "United States": "US"}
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
# The job question: popular roles across very different fields (a sector list only if a sector word is typed).
POPULAR_ROLES = ["Nurse", "Teacher", "Care assistant", "Retail assistant", "Chef", "Admin assistant", "Data analyst",
                 "Software engineer"]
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
_HELLO_RE = re.compile(r"^\s*(?:(?:hi|hello|hey|hiya|yo|howdy|good (?:morning|afternoon|evening))(?:\s+(?:again|there|"
                       r"job\s*elf|elf))?|start)\b[\s!?.]*$", re.I)
_CANCEL_RE = re.compile(r"^\s*(?:cancel|stop|restart|start over|reset)\s*[.!]*\s*$", re.I)


# Flags only on country buttons (they help scanning); no icons on regions, cities or roles.
BUTTON_ICONS = {
    "United Kingdom": "🇬🇧", "Germany": "🇩🇪", "Netherlands": "🇳🇱", "France": "🇫🇷", "Ireland": "🇮🇪", "Spain": "🇪🇸",
    "Poland": "🇵🇱", "United States": "🇺🇸", "Canada": "🇨🇦", "Mexico": "🇲🇽", "India": "🇮🇳", "Singapore": "🇸🇬",
    "Japan": "🇯🇵", "Hong Kong": "🇭🇰", "Philippines": "🇵🇭", "Australia": "🇦🇺", "New Zealand": "🇳🇿", "Brazil": "🇧🇷",
    "Argentina": "🇦🇷", "Colombia": "🇨🇴", "South Africa": "🇿🇦", "Nigeria": "🇳🇬", "Kenya": "🇰🇪", "Egypt": "🇪🇬",
    "United Arab Emirates": "🇦🇪", "Saudi Arabia": "🇸🇦", "Israel": "🇮🇱", "Qatar": "🇶🇦",
    "Show my jobs": "🚀",
}
SHOW_JOBS = "Show my jobs"
# The optional reflective question on the last intake card (used lightly in ranking and in the why line).
WANT_MORE_CHIPS = list(WANT_MORE)


def _intake_next(it: dict):
    if it.get("_ideas") and "role" not in it:
        return "role"  # job buttons for what they typed come first, then the other questions
    return next((s for s in INTAKE_STEPS if s not in it), None)


def _index_titles():
    with sources._LOCK:
        pools = [list(f.get("jobs") or []) for f in sources._FEEDS.values()]
    return (j.get("title") for pool in pools for j in pool)


def _has_live_jobs(role: str) -> bool:
    return bool(role_ideas.live_counts(_index_titles, wait=False).get(role.lower()))


def _ideas_from(text: str) -> dict | None:
    """Job buttons for typed text ('scientist or graphic deisgn roles', 'idk', 'i like animals'), or None when it's
    one clear job title or something else. Spelling is fixed first."""
    text = str(text or "")
    if not text.strip() or len(text) > 240 or "\n" in text.strip():
        return None
    has = _has_live_jobs if sources.index_stats()[0] else None
    idea = role_ideas.ideas(text, _looks_like_role, has)
    fixed, fixes = _typo_fixed(text)
    better = role_ideas.ideas(fixed, _looks_like_role, has) if fixes else None
    if better and (idea is None or int(better.get("n") or 0) > int(idea.get("n") or 0)):
        # only when the fix reads more of it: 'animals' is never 'fixed' to 'animal'
        return {**better, "fixed": [[w, new] for w, new in fixes]}
    return idea


def _offer_ideas(it: dict, idea: dict) -> None:
    """Put the choice on the job question. Not sure yet -> what they enjoy; still not sure -> popular jobs."""
    if idea["kind"] == "unsure":
        asked = (it.get("_ideas") or {}).get("kind")
        idea = {"kind": "enjoy" if asked is None else "popular"}
    it["_ideas"] = idea
    it.pop("role", None)


# 'chef or baker full time', 'teacher or tutor near me': never part of a job title
_TAIL_NOISE_RE = re.compile(r"(?:[\s,]+(?:full[\s-]?time|part[\s-]?time|near\s+me|near\s?by|abroad|overseas))+[\s.!?]*$", re.I)


def _split_place(text: str) -> tuple[str, str]:
    """'scientist or graphic designer in London' -> ('scientist or graphic designer', 'London'); no place -> (text, '')."""
    m = re.search(r"^(?P<what>.{3,}?)[\s,]+(?:based\s+)?(?:in|near|around)\s+(?P<where>[^?!]{2,50}?)\s*(?:please|pls|area)?[.!?]*$",
                  text.strip(), re.I)
    if m and not _sector_of(m.group("where")) and _resolve_place(m.group("where")):
        return m.group("what"), m.group("where")
    if re.search(r"\b(?:remote(?:ly)?|from\s+home|anywhere)\b", text, re.I):
        rest = re.sub(r"\b(?:fully\s+)?(?:remote(?:ly)?(?:\s+only)?|(?:working\s+|work\s+)?from\s+home|anywhere)\b", " ", text,
                      flags=re.I)
        return re.sub(r"\s+(?:in|at|from|or|and)$", "", " ".join(rest.split()), flags=re.I), "remote"
    text = _TAIL_NOISE_RE.sub("", text) or text
    ws = text.strip(" .!?").split()  # 'chef or baker Leeds', 'barista, waiter London': a place with no 'in'
    if len(ws) > 1 and ws[-1].lower() == "reading" and _looks_like_role(ws[-2].strip(",")):
        return " ".join(ws[:-1]).rstrip(" ,"), ws[-1]  # 'chef or baker Reading': the town, never the hobby
    for n in (3, 2, 1):
        tail = ws[-n:]
        if len(ws) > n and not any(w.lower().strip(",") in _typo_vocab()[0] or w.lower() in ("or", "and", "in", "with", "reading") for w in tail) \
                and _resolve_place(" ".join(tail)):
            what, where = " ".join(ws[:-n]).rstrip(" ,"), " ".join(tail)
            rest = re.sub(r"[\s,]+(?:or|and)$", "", what, flags=re.I)
            before, first = _split_place(rest)
            if first and first != "remote":  # 'London UK', 'London Ontario': one place; 'leeds or york': the first
                return _TAIL_NOISE_RE.sub("", before), f"{first}, {where}" if rest == what and _resolve_place(f"{first}, {where}") else first
            return _TAIL_NOISE_RE.sub("", what), where
    return text, ""


def _cv_ideas(role: str) -> dict:
    """A CV pasted at the job question: its own job first, then the closest ones."""
    return {"kind": "cv", "said": role, "roles": role_ideas.related(role, _has_live_jobs if sources.index_stats()[0] else None)}


_STEP_TOPICS = {"country": "Place", "city": "City", "role": "Job", "level": "Experience", "cv": "Last step (optional)"}


def _intake_tag(step: str, it: dict) -> str:
    """'Step 2 · Job': the number counts the questions this user has actually seen (+1 per new question, the same on
    a re-ask, never a jump), and the topic says what it's about. No 'of N': a total that shrinks when an answer
    covers two questions ('Leeds' is the country and the city) reads like a glitch."""
    if it.get("_shown") != step:
        it["_n"] = int(it.get("_n") or 0) + 1
        it["_shown"] = step
    return f"Step {int(it.get('_n') or 1)} · {_STEP_TOPICS.get(step, 'Question')}"


def _ideas_question(idea: dict) -> tuple[str, str, list[str], dict[str, str]]:
    """(title, prompt, options, labels) for the job question when there's something to choose from."""
    kind, said = idea.get("kind"), _short(str(idea.get("said") or ""))
    other = [role_ideas.OTHER_LABEL]
    if kind == "enjoy":
        return ("What do you enjoy?", "No problem, let's find you some ideas. What do you **enjoy**? Tap one and I'll "
                "suggest jobs, or paste your CV and I'll read it for you.", list(role_ideas.ENJOY), {})
    if kind == "popular":
        return ("Which job?", "Here are some popular **jobs**. Tap one to see what's out there (you can change it any "
                "time), or type anything you've done or enjoyed.", list(POPULAR_ROLES), {})
    roles = list(idea.get("roles") or [])
    if kind == "cv":
        return ("Which job?", f"Your CV reads like **{_lc(said)}**. Which **job** should I look for? Tap one, or type "
                "any job title.", roles + other, {})
    any_role = idea.get("any")
    labels = {any_role: f"Any {_lc(str(any_role))} job"} if any_role else {}
    lead = f"Jobs for **{_lc(said)}**" if idea.get("felt") else f"You said **{said}**"
    return ("Which job?", f"{lead}. Which **job** is closest? Tap one, or type any job title.",
            roles + ([any_role] if any_role else []) + other, labels)


def _intake_question(step: str, it: dict, prefix: str = "", extra_opts=(), greet: bool | None = None) -> dict:
    tag = _intake_tag(step, it)
    country = it.get("country") or ""
    values: dict[str, str] = {}
    labels: dict[str, str] = {}
    if step == "country":
        continent = (it.get("continent") or "").lower()
        if continent in CONTINENT_COUNTRIES:
            title = "Which country?"
            prompt = f"Which **country** in {it['continent']}? Tap one, or type any country."
            opts = CONTINENT_COUNTRIES[continent] + ["Remote / anywhere"]
        elif it.get("_other"):
            title, prompt = "Which part of the world?", "Which **part of the world**? Tap one, or type any country."
            opts = [c for c in CONTINENT_BUTTONS if c != "Remote / anywhere"]
        else:
            title = "Where do you want to work?"
            if greet is None:
                greet = not prefix and int(it.get("_n") or 1) <= 1
            prompt = (INTRO_LINE if greet else "") + \
                     ("Next, **where** do you want to work? Tap one, or type a city." if prefix and it.get("role")
                      and int(it.get("_n") or 1) > 1 else "First, **where** do you want to work? Tap one, or type a city." if prefix else
                      "**Where** do you want to work? Tap one, or type a city.")
            opts = TOP_PLACES
            labels = TOP_PLACE_LABELS
    elif step == "city":
        opts = CITY_BUTTONS.get(country.lower(), []) + ["Any city"]
        shown = re.sub(r"^the ", "the ", places.country_display(country)) if country and places.is_country(country) else country
        title, prompt = "Which city?", f"Which **city** in {shown}? Tap one, or type any city."
    elif step == "level":
        title, prompt, opts = ("How much experience?",
                               "How many **years of experience** do you have in this kind of work?", LEVEL_BUTTONS)
    elif step == "role" and (it.get("_ideas") or {}).get("kind"):
        title, prompt, opts, labels = _ideas_question(it["_ideas"])
    elif step == "role" and it.get("sector"):
        title = "Which job?"
        prompt = f"Which **{it['sector']}** job? Tap one, or type any job title."
        opts = SECTOR_ROLES.get(it["sector"].lower(), [])
    elif step == "role":
        title, prompt = "Which job?", "What **job** are you looking for? Tap one, or type any job title."
        opts = POPULAR_ROLES[:7] + [role_ideas.UNSURE_LABEL]
    else:
        title = "Last step (optional)"
        prompt = ("Last one, optional: what do you want **more of** in your next job? Tap one, or paste your CV for "
                  "a sharper fit %. Or tap **Show my jobs**.")
        opts = WANT_MORE_CHIPS + [SHOW_JOBS]
    opts = list(dict.fromkeys(list(extra_opts) + list(opts)))
    shown_opts = [labels.get(o, o) for o in opts]
    values = {labels.get(o, o): o for o in opts}
    icons = {labels.get(o, o): BUTTON_ICONS[o] for o in opts if o in BUTTON_ICONS}
    icons.update({o: "📍" for o in extra_opts if o not in BUTTON_ICONS})  # a city from the user's CV
    head = (prefix.rstrip() + "\n\n") if prefix.strip() else ""
    text = head + f"**{tag}** · {prompt}" + (f"\n\n_Options: {', '.join(shown_opts)}_" if shown_opts else "")
    answered = int(it.get("_n") or 1) > 1 or bool(it.get("_undo"))
    meta = question_card(tag, prompt, shown_opts, icons, step=step, prefix=prefix,
                         back=answered and bool(it.get("_undo")), values=values)
    return _reply(f"Job Elf · {title}", text, [], metadata=meta,
                  narration=(prefix.strip() + " " if prefix.strip() else "") + prompt)


def _intake_start(sender: str, state: dict, known: dict, prefix: str = "", extra=(), editing: dict | None = None) -> dict:
    state.pop("edit_from", None)  # only a 'Change …' edit remembers the old answers
    if editing:
        state["edit_from"] = editing
    it = {k: v for k, v in known.items() if v is not None}
    if state.get("cv") and "cv" not in it:  # a CV is already saved: never ask for it again
        it["cv"] = state["cv"]
    state["intake"] = it
    nxt = _intake_next(it)
    if nxt is None:  # everything is known already (e.g. 'Change experience' answered by a typed level)
        return _intake_answer(sender, state, "")
    # a search already exists ('Change search', a question after results): never the first-visit greeting again
    greet = False if (state.get("role") or state.get("ranked")) else None
    reply = _intake_question(nxt, it, prefix, extra, greet=greet)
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


def _place_first_reply(sender: str, state: dict, loc: str, text: str) -> dict:
    """A message with a place and no job: the guided place question answered with that place (its own parser knows
    states, counties, continents and 'remote'), echoed back. A whole country or UK nation is searched country-wide,
    so the job is asked next, never a narrower place."""
    shown = "remote" if places.is_remote(loc) else loc
    hours = re.search(r"(part[- ]?time|full[- ]?time|weekends?|evenings?|nights?)", text, re.I)
    ack = f"Got it: {shown}" + (f", {hours.group(1).lower()}" if hours else "") + ". "
    state["intake"] = {"cv": state["cv"]} if state.get("cv") else {}
    _set_state(sender, state)
    answer = "remote" if places.is_remote(loc) and not re.search(r"remote\s+\w", loc, re.I) else loc
    reply = _intake_answer(sender, state, answer)
    st = _get_state(sender)
    it = st.get("intake")
    if not isinstance(it, dict) or not (it.get("country") is not None or it.get("continent")):
        return reply  # not taken as a place after all (a typo question, 'I don't know X'): that reply stands
    if it.get("continent") and it.get("country") is None:  # 'Europe', 'Asia': the whole region is the search
        it["country"] = it["city"] = it["continent"]
    if "country" in it and "city" not in it:  # 'jobs in Wales', 'jobs France': the whole nation or country
        nation = places.fold(re.sub(r"^the\s+", "", loc, flags=re.I))
        it["city"] = loc.title() if nation in places.UK_NATIONS and nation != "united kingdom" else ""
    st["intake"] = it
    nxt = _intake_next(it)
    if nxt is None:
        return _intake_answer(sender, st, "")
    out = _intake_question(nxt, it, ack, greet=None)
    _set_state(sender, st)
    return out


# 'I want to work with animals in Leeds': an interest with a place, so its jobs are offered; 'marketing jobs in London' searches
_WANTS_TO_RE = re.compile(r"\b(?:work(?:ing)?|jobs?|something|anything)\s+(?:with|involving|around)\b|\b(?:i\s+(?:really\s+)?(?:like|love|enjoy))\b", re.I)


def _job_then_skills(text: str) -> bool:
    """'Store manager Munich, customer service, leadership and retail': one job, then their skills. That's a search,
    never a choice of jobs ('chef, baker or barista' is)."""
    first, *rest = [p for p in re.split(r"\s*,\s*|\s+and\s+", text) if p.strip()]
    if not rest or "," not in text or re.search(r"\bor\b|/", text, re.I):
        return False
    req = parse_request(first)
    return bool(req.get("role") and _looks_like_role(str(req["role"]))) and (
        bool(req.get("location")) or any(not role_ideas._parts(p, _looks_like_role) for p in rest))


def _ideas_first_reply(sender: str, state: dict, text: str) -> dict | None:
    """A message that opens a choice of jobs, outside the questions: the job buttons first, keeping any place and
    level it names; the other questions follow. None for one clear job, or anything that isn't about a job."""
    if len(text) > 240 or "\n" in text.strip() or _faq_answer(text):
        return None
    what, where = _split_place(text)
    what = visa.SPONSOR_QUERY_RE.sub(" ", what).strip() or what  # 'visa sponsor data analyst or engineer jobs'
    idea = _ideas_from(what)
    if idea is None or (idea["kind"] == "pick" and not idea.get("felt") and _job_then_skills(text)):
        return None
    searched = bool(state.get("role"))
    if idea["kind"] == "unsure":
        wants_job = bool(re.search(r"\b(?:jobs?|roles?|careers?|work)\b", what, re.I))
        lost = re.search(r"\b(?:idk|dunno|unsure|undecided|not\s+(?:\w+\s+)?sure|no\s+(?:idea|clue)|do\s*n[o']?t\s+know|dont\s+know)\b", what, re.I)
        if (where and not lost) or (searched and not wants_job) or _SKIP_RE.match(text):
            return None
    elif idea.get("n") == 1 and not idea.get("felt") and not _WANTS_TO_RE.search(what) and (where or searched or visa.SPONSOR_QUERY_RE.search(text)):
        return None  # 'marketing jobs in London': one field and a place is a search already
    known: dict = {}
    if where:
        place = {"country": "", "city": ""} if places.is_remote(where) else _resolve_place(where) or {}
        known["country"] = place.get("country") or ""
        if place.get("city") is not None:
            known["city"] = "Remote" if places.is_remote(where) else place["city"]
    elif searched and (state.get("city") or state.get("country")):
        known["country"], known["city"] = state.get("country") or "", state.get("city") or ""
    level = parse_request(what).get("level") or (state.get("level") if searched else None)
    if level:
        known["level"] = level
    if visa.SPONSOR_QUERY_RE.search(text):
        known["sponsors"] = True
    fixed = idea.pop("fixed", None)
    note = "I read " + ", ".join(f"*{a}* as *{b}*" for a, b in fixed) + ". " if fixed else ""
    _offer_ideas(known, idea)
    known["sector"] = ""
    return _intake_start(sender, state, known, ("" if searched else INTRO_LINE) + note)


def _trailing_place(text: str, request: dict) -> dict:
    """'acccount manager jobs Columbus', 'Veterinary nurse Lancashire': a role and a bare place with no 'in' parse the
    place as a skill. The last skill, when it ends the message, is capitalised, is no known skill and names a town,
    county, state or country, is the place."""
    skills = list(request.get("skills") or [])
    if not request.get("role") or request.get("location") or not skills:
        return request
    last = str(skills[-1]).strip()
    if not last[:1].isupper() or last.lower() in {s.lower() for s in SKILL_VOCAB} or _vocab_skills(last) \
            or not re.search(rf"{re.escape(last)}\W*$", str(text or "")):
        return request
    import geo
    p = geo.parse_place(last)
    if p.get("corrected") or p.get("kind") not in ("city", "admin1", "admin2", "country"):
        return request
    return {**request, "location": last, "skills": skills[:-1]}


_GENERIC_ROLE_WORDS = {"other", "others", "similar", "better", "more", "local", "agency", "any", "some", "different",
                       "new", "another", "alternative", "good", "best", "nearby", "jobs", "job", "work", "roles",
                       "role", "positions", "openings", "vacancies", "options"}


def _generic_role(role) -> bool:
    """'other jobs', 'similar', 'agency work': only generic words, never a job title."""
    words = re.findall(r"[a-z]+", str(role or "").lower())
    return bool(words) and all(w in _GENERIC_ROLE_WORDS for w in words)


# 'can you suggest recruiters…', 'show me…': a request, never a role-only search to rerun in the saved place
_ASK_START_RE = re.compile(r"^\s*(?:can|could|would|will|please|pls|do|does|did|is|are|who|what|how|why|where|when|"
                           r"tell|give|suggest|help)\b", re.I)
_PLACE_HEAD_FILLER_RE = re.compile(r"[\s,;:–-]*\b(?:jobs?|roles?|vacanc(?:y|ies)|positions?|openings?|work)?\s*"
                                   r"(?:in|near|around|at)?\s*$", re.I)
_PLACE_HEAD_NOT_ROLE_RE = re.compile(r"\b(?:i|i'?m|me|my|we|looking|want|wanna|need|find|any|some|got|get|for)\b", re.I)


def _role_before_place(text: str, request: dict) -> dict:
    """'support worker in Essex', 'senior legal secretary in Dublin': a job title the parser doesn't know, in front of
    the place, is the role (never a sentence: 'I want to work in Wales' stays a place-only message)."""
    loc = str(request.get("location") or "")
    if request.get("role") or not loc:
        return request
    i = str(text or "").lower().rfind(loc.lower())
    if i <= 0:
        return request
    head = _PLACE_HEAD_FILLER_RE.sub("", text[:i]).strip(" ,.-")
    head = re.sub(r"^(?:(?:entry|junior|mid|senior)[- ]level|entry|junior|senior|graduate|grad)\s+", "", head,
                  flags=re.I).strip()
    if not head or len(head.split()) > 4 or _PLACE_HEAD_NOT_ROLE_RE.search(head):
        return request
    role = _role_from(head)
    return {**request, "role": role} if role else request


def _role_from(text: str, raw_ok: bool = True) -> str | None:
    """A job title from typed text, or None when there isn't a believable one (sentences, numbers, places)."""
    a = text.strip(" .!?")
    if not a or len(a.split()) > 10 or "\n" in a or _question_not_search(text):
        return None  # a question ('are these real jobs?', 'save this job') is never a job title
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
    if last.lower() in cv_reader._NOUNS or re.match(r"^(?:head|director|vp)\s+of\s+\w{2,}", a, re.I):
        return True  # 'Tailor', 'Deputy ward sister', 'Head of Copy'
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
    c = places.country_of(city) or WORLD_CITIES.get(city) or _place_country(city) or ""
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
        nation = places.fold(tail) in places.UK_NATIONS
        if not places.is_country(tail) or (nation and not _city_display(head)):
            import geo  # 'London, Ontario', 'Portland, Maine', 'Newport, Wales': the state or nation picks the town

            full, alone = geo.parse_place(a), geo.parse_place(head)
            by_name = _resolve_place(head) or {}  # what the bare name means here: the UK town when there is one
            if full.get("kind") == "city" and full.get("country") in geo._db().countries and (
                    nation or alone.get("kind") != "city"
                    or (full.get("country"), full.get("admin1")) != (alone.get("country"), alone.get("admin1"))
                    # 'Halifax, Nova Scotia', 'Hamilton, Ontario', 'Richmond, Virginia': never the UK namesake
                    or (by_name.get("city") and places.fold(by_name.get("country") or "")
                        != places.fold(_country_name(geo._db().countries[full["country"]][1])))):
                town = head.title() if head.islower() else head
                return {"city": f"{town}, {tail.title() if tail.islower() else tail}",
                        "country": _country_name(geo._db().countries[full["country"]][1])}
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
    # a US state, a UK county or a part of the world ('North Carolina', 'West Yorkshire', 'Europe'): searched like a
    # city (places.in_place reads all three), in its country when it has one
    region = places.PLACE_REGIONS.get(places.fold(a).strip())
    if region:  # the region stands for its countries too: intake never asks 'which country?' after 'Europe'
        name = matcher._region_display(region)
        return {"city": name, "country": name}
    import geo

    p = geo.parse_place(a)
    if p.get("kind") == "city" and a[:1].isupper() and not p.get("corrected") and not matcher._looks_like_role(a) \
            and not matcher._vocab_skills(a):
        # any real town ('Llanelli', 'Hamilton', 'Springfield'): the UK one when there is one, else the biggest
        towns = [c for c in p.get("candidates") or [] if c.get("kind") == "city" and c.get("country")
                 and (c.get("pop") or 0) >= 5000 or (c.get("kind") == "city" and c.get("country") == "GB")]
        town = next((c for c in towns if c["country"] == "GB"), towns[0] if towns else None)
        if town and town["country"] in geo._db().countries:
            return {"city": a, "country": _country_name(geo._db().countries[town["country"]][1])}
    if p.get("kind") == "country":  # 'Georgia': a country I don't search, so the US state of that name
        p = next((c for c in p.get("candidates") or [] if c.get("kind") == "admin1"), p)
    if p.get("kind") in ("admin1", "admin2") and not p.get("corrected") and p.get("country") in geo._db().countries \
            and not matcher._looks_like_role(a):
        name = p.get("name") or a
        name = a.title() if " / " in name and a.islower() else a if " / " in name else name
        return {"city": name, "country": _country_name(geo._db().countries[p["country"]][1])}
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
_UNSURE_RE = re.compile(r"^\s*(?:i don'?t know|idk|dunno|not sure|no idea|none|no experience|zero|n/?a|"
                        r"anywhere is fine|don'?t mind|doesn'?t matter|no preference|whatever)\s*[.!]*\s*$", re.I)
_CV_SKIP_RE = re.compile(r"^\s*(?:nah|done|go|search|ok|okay|continue|that'?s it|no cv|later|not now|"
                         r"i don'?t have (?:one|a cv)|no,? thanks?)\s*[.!]*\s*$", re.I)
_BACK_RE = re.compile(r"^\s*(?:back|go back|undo|previous|oops|wrong|← back)\s*[.!]*\s*$", re.I)
_CORRECTION_RE = re.compile(r"^\s*(?:actually|no|sorry|oops|i mean|i meant|wait)\b[\s,:-]*", re.I)
_ENTRY_WORDS_RE = re.compile(r"\b(?:student|graduate|grad|new grad|intern|internship|school leaver|placement|"
                             r"no experience|none|zero|just starting)\b", re.I)


# Questions and 'save' requests are never a job title or a place.
_QUESTION_START_RE = re.compile(r"^\s*(?:are|is|isn'?t|can|could|how|why|what|which|do|does|did|will|would|should|"
                                r"where|who|when|save|bookmark|track|keep track)\b", re.I)
_REAL_Q_RE = re.compile(r"\b(?:real|legit\w*|scams?|scammy|fake|genuine|trust\w*|verified|actual(?:ly)? (?:open|live)|"
                        r"still open|out ?of ?date|up ?to ?date)\b", re.I)
_SAVE_Q_RE = re.compile(r"\b(?:save|saved|saving|bookmark\w*|track(?:ing)?|favou?rite\w*|shortlist\w*|"
                        r"remember (?:this|these|it|them)|email (?:me )?(?:this|these|it|them))\b", re.I)
FAQ_REAL = ("Yes. Every job comes from the company's own careers page or a public job board, checked today. "
            "Tap **Apply** to see the original ad.")
FAQ_SAVE = "I can't save jobs yet. Tap **Apply** and bookmark the page, or copy the link into a note."
_LEVEL_ANSWER_RE = re.compile(
    r"^\s*(?:i'?m |i am |im )?(?:an? )?(?:recent |new |fresh )?(graduate|grad|entry[- ]?level|junior|intern(?:ship)?|"
    r"student|school leaver|trainee|apprentice(?:ship)?)(?: level| role| roles| jobs?| please)?\s*[.!]*\s*$", re.I)


def _is_question(text: str) -> bool:
    t = str(text or "").strip()
    return "?" in t or bool(_QUESTION_START_RE.match(t))


def _faq_answer(text: str) -> str:
    """A short answer to the trust/save questions people ask about their results ('' when it isn't one)."""
    t = str(text or "")
    if _SAVE_Q_RE.search(t) and (_is_question(t) or len(t.split()) <= 6):
        return FAQ_SAVE
    if _REAL_Q_RE.search(t) and _is_question(t):
        return FAQ_REAL
    for rx, answer in _FAQ_MORE:
        if rx.search(t) and (_is_question(t) or len(t.split()) <= 8):
            return answer
    return ""


# Everyday questions about what's on screen or what comes next: a short, honest answer, never 'still here'
_FAQ_MORE = [
    (re.compile(r"\bwhat\s+(?:does|do|is)\s+['\"*_]*est\.?['\"*_]*\s*(?:mean|stand)|\best\.?\s+mean", re.I),
     "*est.* means **estimated**: the ad gave no pay, so the figure is a rough guide for this kind of job. "
     "Check the real pay with the employer before you accept."),
    (re.compile(r"\bwhat\s+(?:does|do|is)\s+['\"*_]*(?:fit|%|fit\s*%)['\"*_]*\s+mean", re.I),
     "The fit % is how well the job matches what you told me: the title, your skills, your level and the place. "
     "Type **why 1** to see how it adds up."),
    (re.compile(r"\bwhat\s+(?:should|do|can)\s+i\s+wear\b|\b(?:dress\s+code|outfit)\b.{0,30}\binterview|"
                r"\binterview\b.{0,30}\b(?:wear|dress|outfit)\b", re.I),
     "Dress one step smarter than the staff you'll work with: clean, neat and comfortable. For shops, cafés and care "
     "jobs, smart-casual (plain top, trousers or a skirt, clean shoes) is right; for offices, a shirt or blouse and "
     "smart trousers. If unsure, ask the person who invited you: it's a normal question."),
    (re.compile(r"\bwhat\s+(?:salary|pay|wage|rate)\s+(?:should|do|can|could)\s+i\s+(?:ask|go|aim|expect|negotiate)|"
                r"\bhow\s+much\s+(?:should|can|do)\s+i\s+ask\s+for\b|\bnegotiat\w*\s+(?:my\s+)?(?:salary|pay)", re.I),
     "Start from the pay in the ads for this job and place (I show it on each card when the ad lists it). If the "
     "ad gives a range, ask for the middle or top of it when you meet most of what it asks for. Hourly jobs "
     "usually have a set rate, so ask about extras instead: hours, overtime and training."),
]


def _question_not_search(text: str) -> bool:
    """'are these real jobs?', 'can I save this?': a question about the results, not a new search. A question that
    names a real job or place ('can you find nurse jobs in Leeds?') is still a search."""
    if not _is_question(text) or _looks_like_cv(text):
        return False
    req = parse_request(text)
    if req.get("location"):
        return False
    role = str(req.get("role") or "")
    return not role or _QUESTION_START_RE.match(role) is not None or not _looks_like_role(role)


def _faq_reply(state: dict, text: str) -> dict:
    """Trust and save questions once a search exists: answer in one line, keep the results and their buttons."""
    answer = _faq_answer(text)
    role = _shown_role(state) or state.get("role")
    keep = f"Your **{_lc(role)}** search is still here." if role else ""
    body = f"{answer} {keep}".strip() if answer else (keep or "I'm here to help you find jobs.")
    return _reply("Job Elf · Still here when you need me", body, [], narration=body, metadata=_state_card(state))


# ---------- Follow-up questions about the jobs on screen ('is this remote?', 'how much does it pay?') ----------
_JQ_REMOTE_RE = re.compile(r"\b(?:remote(?:ly)?|work(?:ing)? from home|wfh|hybrid|on-?site|in (?:the )?office|in person)\b", re.I)
_JQ_PAY_RE = re.compile(r"\b(?:pay|pays|paid|salary|salaries|wages?|how much|money|hourly|per hour|rate)\b", re.I)
_JQ_WHERE_RE = re.compile(r"\b(?:where|location|located|how far|commute|distance|which (?:city|town|area))\b", re.I)
_JQ_DATE_RE = re.compile(r"\b(?:when|posted|deadline|clos(?:e|es|ing)(?: date)?|still open|how old|how new|expire\w*)\b", re.I)
_JQ_HOURS_RE = re.compile(r"\b(?:part[- ]?time|full[- ]?time|hours|shifts?|weekends?|nights?|temporary|temp|permanent|"
                          r"contract|fixed[- ]term|bank)\b", re.I)
_JQ_VISA_RE = re.compile(r"\b(?:visas?|sponsor\w*)\b", re.I)
_JQ_APPLY_RE = re.compile(r"\bhow (?:do|can|should) i apply\b|\bwhere (?:do|can) i apply\b", re.I)
_JQ_BEST_RE = re.compile(r"\bwhich (?:one|job|of these|is (?:the )?best)\b|\bbest (?:one|fit|match)\b|"
                         r"\bwhich should i\b", re.I)
_JQ_NUM_RE = re.compile(r"(?:#|\b(?:job|number|no\.?)\s*)(\d{1,2})\b|\b(first|second|third|1st|2nd|3rd|last)\b", re.I)
_ORDINALS = {"first": 1, "1st": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3}
_HOURS_WORDS_RE = re.compile(r"\b(part[- ]?time|full[- ]?time|permanent|temporary|fixed[- ]term|contract|bank|"
                             r"zero[- ]hours?|night shifts?|weekends?)\b", re.I)


def _jq_jobs(state: dict, text: str) -> list:
    """The jobs a follow-up question is about: 'is job 2 remote?' -> job 2; 'is this remote?' -> the page."""
    page = [j for j in (_find_job(state, i) for i in (state.get("page") or [])) if j]
    m = _JQ_NUM_RE.search(text or "")
    if m and page:
        if m.group(1):
            job = _job_by_number(state, int(m.group(1)))
        else:
            word = m.group(2).lower()
            job = page[-1] if word == "last" else _job_by_number(state, _ORDINALS[word] + int(state.get("page_start") or 1) - 1)
        return [job] if job else page
    return page


def _jq_remote(job: dict) -> str:
    loc = str(job.get("location") or "")
    hay = f"{job.get('title', '')} {loc} {job.get('description', '')}"
    if places.is_remote(loc):
        if places.remote_open_to(loc):
            return "Remote, open worldwide"
        only = places.remote_country(loc)
        return f"Remote, but only for people in {places.country_display(only)}" if only else "Remote (some countries only)"
    if re.search(r"\bhybrid\b", hay, re.I):
        return f"Hybrid: part office ({short_location(loc)}), part home"
    if re.search(r"\b(?:remote|work from home|wfh)\b", str(job.get("description") or ""), re.I):
        return f"Based in {short_location(loc)}; the ad mentions remote working, so check the details"
    return f"On-site in {short_location(loc)}" if loc else "The ad doesn't say"


def _jq_hours(job: dict) -> str:
    found = list(dict.fromkeys(m.group(1).lower().replace(" ", "-") for m in
                               _HOURS_WORDS_RE.finditer(f"{job.get('title', '')} {job.get('description', '')}")))
    return ", ".join(found[:3]).capitalize() if found else "The part of the ad I have doesn't say: check the full ad"


def _jq_visa(job: dict, state: dict) -> str:
    if not visa.is_loaded() or not visa.search_is_uk(state.get("location") or job.get("location") or ""):
        return "I can only check the UK sponsor register, so check the ad"
    status = visa.sponsor_status(str(job.get("company") or ""))
    return {"licensed": "On the UK visa sponsor register", "possible": "Possibly on the register (similar name): check"}\
        .get(status or "", "Not on the UK visa sponsor register")


_JQ_NEED_RE = re.compile(r"\b(?:need|needs|require|requires|requirement for|ask for|asks for|want|wants)\s+"
                         r"(?:an?\s+|my\s+|the\s+|any\s+)?(?P<thing>[a-z0-9][\w &/-]{1,30}?)\s*[?!.]*\s*$", re.I)
_JQ_CLOSEST_RE = re.compile(r"\b(?:closest|nearest|near(?:est)? to me|shortest commute)\b(?:\s+(?:to|from)\s+"
                            r"(?P<place>[a-z][\w' -]{1,30}?))?\s*[?!.]*\s*$", re.I)
_ONLY_HOURS_RE = re.compile(r"^\s*(?:(?:please|pls)\s+)?(?:show|give|find)?\s*(?:me\s+)?(?:only\s+)?(?:the\s+)?"
                            r"(?P<kind>part[- ]?time|full[- ]?time|permanent|temporary|temp|weekend|night)"
                            r"(?:\s+(?:jobs?|roles?|ones?|work))?(?:\s+only)?(?:\s+please)?\s*[?!.]*\s*$", re.I)


def _only_hours_reply(sender: str, state: dict, kind: str) -> dict:
    """'show me only part time': the saved results whose ad says so (a filter on what's already ranked)."""
    want = kind.lower().replace(" ", "-").replace("temp", "temporary").replace("temporaryorary", "temporary")
    rx = re.compile(r"part[- ]?time" if want.startswith("part") else r"full[- ]?time" if want.startswith("full")
                    else re.escape(want.split("-")[0]), re.I)
    pool = _strong_capped(state.get("ranked") or []) + list(state.get("weak") or [])
    hits = [j for j in pool if rx.search(f"{j.get('title', '')} {j.get('description', '')}")]
    role = _lc(_shown_role(state) or state.get("role") or "job")
    if not hits:
        msg = (f"None of your {role} results says **{kind.lower()}** in the part of the ad I have. "
               f"Many ads only give the hours on the full page, so open the ones you like to check.")
        return _reply("Job Elf · No match for that filter", msg, [], narration=msg, metadata=_state_card(state))
    batch = hits[:FIRST_PAGE]
    return _page_reply(state, batch, headline=f"{len(hits)} {kind.lower()} {role} job{'s' if len(hits) != 1 else ''}",
                       lead=f"Only the jobs whose ad says {kind.lower()}.")


def _job_question_reply(sender: str, state: dict, text: str) -> dict | None:
    """A question about the jobs on screen: answer it from the ads, one line per job (None = not such a question)."""
    jobs = _jq_jobs(state, text)
    if not jobs:
        return None
    m = _JQ_NUM_RE.search(text)
    if m and m.group(1) and _job_by_number(state, int(m.group(1))) is None:
        return _no_job_reply(state, int(m.group(1)))  # 'how much does job 2 pay?' with one job: never answer for job 1
    m = _JQ_CLOSEST_RE.search(text)
    if m:
        place = (m.group("place") or "").strip() or state.get("city") or _search_place(state) or ""
        dist = [(places.miles_between(j.get("location", ""), place) if place else j.get("miles"), j) for j in jobs]
        known = sorted([d for d in dist if isinstance(d[0], (int, float))], key=lambda d: d[0])
        if not known:
            body = f"I can't tell the distances to {place or 'you'} from these ads. Their places: " + "; ".join(
                f"**{j.get('title')}**: {short_location(j.get('location'))}" for j in jobs)
        else:
            d, j = known[0]
            body = (f"Closest to {place.title()}: **{j.get('title')}** at {j.get('company')} "
                    f"({short_location(j.get('location'))}, about {round(d)} miles).")
        return _reply("Job Elf · Closest job", body, [], narration=body, metadata=_state_card(state))
    m = _JQ_NEED_RE.search(text)
    if m and not _JQ_PAY_RE.search(text):
        thing = m.group("thing").strip()
        word = re.sub(r"\b(?:licen[cs]e|certificate|qualification|check|card)s?\b", "", thing, flags=re.I).strip() or thing
        lines = []
        for j in jobs:
            hay = f"{j.get('title', '')} {j.get('description', '')}"
            said = re.search(rf"\b{re.escape(word)}", hay, re.I)
            whole = matcher.desc_complete(j)
            lines.append(f"**{j.get('title')}** · {j.get('company')}: " + (
                f"yes, the ad mentions {word}" if said else
                f"the ad doesn't mention {word}" if whole else
                f"I can't see {word} in the part of the ad I have: check the full ad"))
        body = "\n".join(f"- {ln}" for ln in lines)
        return _reply(f"Job Elf · {thing[:30]}?", body, [], narration=body[:600], metadata=_state_card(state))
    where = state.get("location")
    if _JQ_APPLY_RE.search(text):
        role = _shown_role(state) or state.get("role")
        body = ("Tap **Apply** under a job: it opens the employer's own ad, where you apply. Tip: tap **🎤 Prep me** "
                "first for likely interview questions." + (f" Your **{_lc(role)}** search is still here." if role else ""))
        return _reply("Job Elf · How to apply", body, [], narration=body, metadata=_state_card(state))
    if _JQ_BEST_RE.search(text):
        best = max(jobs, key=lambda j: _job_fit(j) or 0)
        n = (state.get("page") or []).index(best["id"]) + int(state.get("page_start") or 1) \
            if best.get("id") in (state.get("page") or []) else 1
        body = (f"On fit alone, **{best.get('title')}** at {best.get('company')} ({_job_fit(best)}% fit). "
                f"Type **why {n}** to see what it's based on, or **prep {n}** to get ready for it.")
        return _reply("Job Elf · Your best fit", body, [], narration=body, metadata=_state_card(state))
    asks = [(rx, label, fn) for rx, label, fn in (
        (_JQ_REMOTE_RE, "Remote?", _jq_remote),
        (_JQ_PAY_RE, "Pay", lambda j: salary_text(j, where).split(" ", 1)[-1] if str(j.get("salary") or "").strip()
         else "Not listed in the ad"),
        (_JQ_DATE_RE, "Dates", lambda j: dates_text_of(j) + ("" if closes_text(j.get("closes")) else
                                                             (" · " if dates_text_of(j) else "") + "no closing date listed")),
        (_JQ_WHERE_RE, "Where", lambda j: " · ".join(x for x in [short_location(j.get("location")),
                                                                  f"~{j['miles']} miles away" if j.get("miles") else ""] if x)),
        (_JQ_HOURS_RE, "Hours / contract", _jq_hours),
        (_JQ_VISA_RE, "Visa", lambda j: _jq_visa(j, state)),
    ) if rx.search(text)]
    if not asks:
        return None
    rx, label, fn = asks[0]
    lines = []
    start = int(state.get("page_start") or 1)
    ids = list(state.get("page") or [])
    for j in jobs:
        n = ids.index(j["id"]) + start if j.get("id") in ids else ""
        lines.append(f"{n}. **{j.get('title')}** · {j.get('company')}: {fn(j)}")
    body = "Here's what the ads say:\n\n" + "\n".join(lines) + "\n\n_Always check the full ad before you apply._"
    narr = "Here's what the ads say 👇 " + " · ".join(f"{l.split('**')[1]}: {fn(j)}" for l, j in zip(lines, jobs))
    return _reply(f"Job Elf · {label}", body, [], narration=narr[:600], metadata=_state_card(state))


def dates_text_of(job: dict) -> str:
    from matcher import dates_text
    return dates_text(job)


def _intake_back(sender: str, state: dict) -> dict:
    """'back' / '← Back': undo the last answer (and anything it filled in) and ask that question again."""
    it = state.get("intake")
    if it is None:
        return _need_search_reply(sender, state) if not state.get("role") else _change_search_reply(state)
    undo = list(it.get("_undo") or [])
    if not undo:
        return _intake_question(_intake_next(it), it, "You're at the first question. ")
    prev = undo.pop()
    prev["_undo"] = undo
    state["intake"] = prev
    _set_state(sender, state)
    return _intake_question(_intake_next(prev), prev, "OK, back one step. ")


def _intake_answer(sender: str, state: dict, answer: str) -> dict:
    """Apply one answer to the guided questions; remembers the state before it so 'back' can undo it."""
    it = state.get("intake")
    if it is None:
        it = state["intake"] = {}
    keys = INTAKE_STEPS + ("continent", "_other", "sector", "skills", "sponsors", "_ideas")
    before = {k: it.get(k, "<unset>") for k in keys}
    snap = {k: (list(v) if isinstance(v, list) else v) for k, v in it.items() if k != "_undo"}
    undo = it.setdefault("_undo", [])
    undo.append(snap)
    del undo[:-40]  # 'back' goes 40 answers deep; an endless chat never grows the memory
    reply = _intake_answer_step(sender, state, answer)
    cur = state.get("intake")
    if cur is it and {k: it.get(k, "<unset>") for k in keys} == before and undo and undo[-1] is snap:
        undo.pop()  # nothing changed (a re-ask): nothing to undo
    return reply


def _intake_answer_step(sender: str, state: dict, answer: str) -> dict:
    it = state.get("intake") or {}
    step = _intake_next(it)
    a = re.sub(r"^[^\w(]+", "", (answer or "").strip())  # drop a leading emoji/flag if the label text comes back
    if step in ("country", "city"):
        a = _CORRECTION_RE.sub("", a).strip() or a  # 'actually UK', 'no, Germany'
    if step in ("country", "city", "role"):
        m = _FOLLOW_UP_RE.match(a)  # 'how about Brussels?', 'what about nursing?' answer the question asked
        x = _FOLLOW_TAIL_RE.sub("", m.group("x")).strip(" ,.?!") if m else ""
        if x and (_resolve_place(x) if step != "role" else _looks_like_role(x)):
            a = x
    if step in ("country", "city") and len(a.split()) >= 3 and not _looks_like_cv(a) \
            and not re.search(r"\b(?:worked|used\s+to|have\s+been|i'?ve\s+been|was\s+an?|including)\b", a, re.I):
        whole = parse_request(a)
        if whole.get("role") and _looks_like_role(str(whole["role"])) and whole.get("location") \
                and places.fold(str(whole["location"])) != places.fold(a):  # 'Perth, Scotland' alone stays a place
            # 'I'm looking for digital marketing executive work in Bristol' at 'Where?': a whole search, run it
            state.pop("intake", None)
            _set_state(sender, state)
            return _route_message(a, sender)
    skip = bool(_SKIP_RE.match(a))
    if not a and step:
        return _intake_question(step, it)
    cv_paste = _is_cv_paste(str(answer or ""))

    def ask(prefix: str = "", extra=()) -> dict:
        nxt = _intake_next(it)
        state["intake"] = it
        _set_state(sender, state)
        return _intake_question(nxt, it, prefix, extra)

    if step == "role" and not cv_paste:
        picked = _ideas_answer(it, a)
        if picked is not None:  # buttons to choose from, first; the other questions follow
            return ask(picked)
        choice = it.get("_ideas") or {}
        if "country" not in it and _ANYWHERE_RE.search(a) and not parse_request(a).get("role"):
            it["country"] = it["city"] = ""  # 'remote' typed at the job question: that's the place
            return ask("Got it: remote or anywhere. ")
        if "country" not in it and not _looks_like_role(a) and _resolve_place(a):
            place = _resolve_place(a) or {}  # 'London' typed at the job question: noted, the job is still open
            it["country"] = place.get("country") or ""
            if place.get("city"):
                it["city"] = place["city"]
            return ask(f"Got it: **{_short(place.get('city') or places.country_display(place.get('country') or a))}**. ")
        offered = [*(choice.get("roles") or []), *(POPULAR_ROLES if choice.get("kind") == "popular" else []),
                   *([choice["any"]] if choice.get("any") else [])]
        tapped = next((r for r in offered if r.lower() == a.lower().strip(" .!")), None)
        if tapped:
            return _role_chosen(sender, state, it, tapped, ask)
    elif step in ("country", "city") and not cv_paste and "role" not in it and not _resolve_place(a):
        idea = _ideas_from(a)
        wants_job = bool(re.search(r"\b(?:jobs?|roles?|careers?|work)\b", a, re.I))
        if idea and (idea["kind"] == "pick" and not _sector_of(a) or idea["kind"] == "unsure" and wants_job and not skip):
            # 'scientist or graphic design', 'idk what job i want' at 'Where?': the job buttons now, the place next
            idea.pop("fixed", None)
            _offer_ideas(it, idea)
            it.setdefault("sector", "")
            return ask()

    faq = _faq_answer(a) if step and step != "cv" else ""
    if faq:  # 'are these real jobs?', 'save this job': answer, then ask the same question again
        return ask(faq + " ")
    if step and step != "cv" and _question_not_search(a) and not _HELP_MID_RE.match(a) \
            and not (step in ("country", "city") and _resolve_place(a)):
        return ask("Let's find out. ")  # the question comes next ('Where do you want to work?')
    typo_from = ""
    if step in ("country", "city", "role") and not _looks_like_cv(a) and not _resolve_place(a) \
            and not _LEVEL_ANSWER_RE.match(a) and not _sector_of(a):
        fixed, fixes = _typo_fixed(a)
        fixed_role = _role_from(fixed, raw_ok=False) if fixes else None
        # a misspelt job ('desiner') is fixed here; a misspelt place alone ('Grmany') gets 'Did you mean...?'
        if fixed_role and any(w.lower() in fixed_role.lower() for _, w in fixes):
            typo_from = ", ".join(w for w, _ in fixes)
            a = fixed
    if step == "role" and len(a.split()) <= 4 and not _looks_like_cv(a) and not _sector_of(a):  # 'grafic desiner'
        loose, loose_fixes = _role_words_fixed(a)
        if loose_fixes:
            typo_from = ", ".join(dict.fromkeys([w for w in typo_from.split(", ") if w] + [w for w, _ in loose_fixes]))
            a = loose
    years_m = _YEARS_ANSWER_RE.match(a)
    if step in ("country", "city", "role") and years_m and "level" not in it:
        # '3 years' typed at the place or job question: that's the experience; keep it and ask this question again
        n = years_m.group(1)
        years = int(n) if n.isdigit() else _NUM_WORDS.index(n.lower()) + 1 if n.lower() in _NUM_WORDS else None
        it["level"] = _level_from(a, years) or ("entry" if years is not None and years < 1 else "")
        return ask(f"Noted: **{_short(a)}** of experience. ")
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
    unsure_place = step in ("country", "city") and bool(_UNSURE_RE.match(a) or (
        role_ideas.is_unsure(a) and not re.search(r"\b(?:other|else|these|those|them)\b", a, re.I)))
    if step and step != "cv" and (_is_thanks(a) or _is_chitchat(a)) and not skip and not _ANYWHERE_RE.search(a) \
            and not unsure_place and not (step == "level" and (_UNSURE_RE.match(a) or role_ideas.is_unsure(a))) \
            and not parse_request(a).get("role") and not (step in ("country", "city") and _resolve_place(a)):
        return ask(OFF_TOPIC + "Let's keep going. ")

    if step != "cv" and (cv_paste or (_looks_like_cv(a) and len(_vocab_skills(a[:20000])) >= 2)):
        # a CV pasted early: keep it for the % fit (no CV step later) and let it answer what it can
        if step == "country" and not it.get("continent") and cv_paste:
            kept = {k: it[k] for k in ("role", "level", "sponsors", "sector") if k in it}
            return _cv_reply(sender, state, str(answer), known=kept)
        profile = _save_cv(state, str(answer) if cv_paste else a)
        it["cv"] = state["cv"]
        if profile["role"] and "role" not in it:
            it["_cv_role"], it["_cv_level"] = profile["role"], profile["level"]
            if step == "role":
                it["_ideas"] = _cv_ideas(profile["role"])
        extra = []
        place = profile.get("place") or {}
        if step == "city" and place.get("city") and places.fold(place.get("country") or "") == places.fold(it.get("country") or ""):
            extra = [place["city"]]
        return ask("📝 Thanks, I've saved your CV for your personal % fit. ", extra)
    if step == "level":  # "two years" -> "2 years"
        nums = ["one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"]
        a = re.sub(r"\b(" + "|".join(nums) + r")\b", lambda m: str(nums.index(m.group(1).lower()) + 1), a, flags=re.I)

    done_prefix = ""
    if step in ("country", "city"):
        if unsure_place:
            done_prefix = "No problem, I'll look everywhere, including remote. 👍 "
        if skip or unsure_place or _ANYWHERE_RE.search(a):
            if step == "country":
                if it.get("continent") and not unsure_place and not _ANYWHERE_RE.search(a):
                    it["country"], it["city"] = it["continent"], ""  # 'skip' at a region's countries: the region
                else:
                    it["country"], it["city"] = "", ""
            else:
                it["city"] = "" if (skip or unsure_place) else a.title() if a.islower() else a  # "Remote" keeps the country
        elif step == "country" and a.lower() in {"other country", "other", "other countries", "somewhere else"}:
            it["_other"] = True
            return ask()
        elif step == "city" and a.lower() == DIFFERENT_JOB.lower() and it.get("role"):
            it["_cv_role"], it["_cv_level"], it["_cv_again"] = it["role"], it.pop("level", None), True
            it["_ideas"] = _cv_ideas(it.pop("role"))
            return ask()
        elif step == "city" and a.lower() in {"somewhere else", "other country", "another country"}:
            it.pop("country", None)
            it.pop("city", None)
            return ask()
        elif step == "country" and a.lower() in CONTINENT_COUNTRIES:
            it["continent"] = a
            return ask()
        elif step == "city" and it.get("_cv_city") and it.get("country") and int(it.get("_cv_stale") or 0) < 2 and (
                a.lower() in CONTINENT_COUNTRIES or (_resolve_place(a) or {}).get("city") is None
                and places.fold((_resolve_place(a) or {}).get("country") or "") == places.fold(it["country"])):
            # the country came from the CV, so an old region/country button ('Europe', 'United Kingdom') tapped
            # now is a stale tap, not 'anywhere in the UK': keep everything and ask for the city once more
            it["_cv_stale"] = int(it.get("_cv_stale") or 0) + 1  # the region, then the country; a 3rd time it counts
            return ask(f"Got it: **{places.country_display(it['country'])}**. ")
        else:
            place = _resolve_place(a)
            if place is None:
                sector, role = _sector_of(a), _role_from(a, raw_ok=False)
                if (sector or role) and "role" not in it:  # "product manager" at "where?": note it, ask again
                    if sector:
                        it["sector"] = sector
                    else:
                        it["sector"], it["role"] = "", role
                    lvl = parse_request(a).get("level")
                    if lvl and "level" not in it:
                        it["level"] = lvl
                    return ask(f"Noted: **{_short(sector or role)}**" + (f" (from {typo_from})" if typo_from else "")
                               + ". ")
                guess = _suggest_place(a)
                if guess:
                    return _typo_question(sender, state, step, a, guess)
                return ask(f"Sorry, I don't know **{_short(a)}** as a place. ")
            same_country = (step == "city" and place["city"] is None
                            and places.fold(place["country"]) == places.fold(it.get("country") or ""))
            if same_country:  # 'Singapore' at 'Which city in Singapore?', 'UK' at the UK's city question
                it["city"] = ""
            elif place["city"] is None:  # a country (at the city step: a new country, so ask its city)
                it["country"] = place["country"]
                it.pop("city", None)
            else:
                keep = it.get("country") if step == "city" and not place["country"] else ""
                it["country"], it["city"] = place["country"] or keep or "", place["city"]
    elif step == "level":
        m = re.search(r"(\d+)", a)
        years = int(m.group(1)) if m else None
        level = _level_from(a, years) or ("entry" if _ENTRY_WORDS_RE.search(a) else None)
        role = None if (skip or level) else _role_from(a, raw_ok=False)
        if role:  # a job title typed at the years step: it updates the role, then we ask the years again
            it["role"] = role
            return ask(f"Got it: **{_short(role)}**. ")
        it["level"] = level or ""  # chit-chat was re-asked above; anything else unparsed moves on (no loop)
    elif step == "role":
        sector = _sector_of(a)
        level_word = _LEVEL_ANSWER_RE.match(a)
        if level_word:  # 'graduate' / 'junior' / 'student' at the job question: that's the level, not the job
            it["level"] = "junior"
            return ask(f"Noted: **{level_word.group(1).lower()}** level. ")
        if skip or not a:
            if it.get("sector") or it.get("level"):
                return ask("Pick a job (or type one) so I can search. ")
            return _intake_question("role", it)
        if sector and sector != it.get("sector"):
            it["sector"] = sector
            return ask()
        role = _role_from(a)
        if not role:
            return ask(f"Sorry, I couldn't spot a job title in **{_short(a)}**. ")
        it["role"] = role
        it.pop("_ideas", None)
        _cv_level_for(it, role)
        parsed = parse_request(a)
        if parsed.get("level") and "level" not in it:  # 'graduate marketing assistant': the level is answered too
            it["level"] = parsed["level"]
        it["skills"] = list(dict.fromkeys(list(it.get("skills") or []) + list(parsed.get("skills") or [])))
        if typo_from:
            done_prefix = f"Noted: **{_short(role)}** (from {typo_from}). "
    elif step == "cv":
        want = _want_more_of(a)
        if want is not None:  # a 'more of' chip: noted, and it's the last step (the CV stays optional)
            it["want_more"], it["cv"] = want, ""
        elif skip or _CV_SKIP_RE.match(a) or _SHOW_JOBS_RE.match(a) or _UNSURE_RE.match(a) or role_ideas.is_unsure(a):
            it["cv"] = ""  # 'idk' at an optional question: straight to the jobs
        elif len(a) >= 40 and (_looks_like_cv(a) or _vocab_skills(a) or len(a) >= 120):
            # the chosen role, place and level stay; the CV only adds skills (pulled from all of it)
            _save_cv(state, a)
            it["cv"] = state["cv"]
        else:
            role = _role_from(a, raw_ok=False)
            if role and role.lower() != str(it.get("role") or "").lower():  # changed their mind about the role
                it["role"] = role
                return ask(f"Got it: **{_short(role)}**. ")
            return ask("Paste your CV text here, or tap **Show my jobs**. ")
    if _intake_next(it):
        return ask(done_prefix)
    return _intake_finish(sender, state, it)


def _intake_finish(sender: str, state: dict, it: dict) -> dict:
    """Every question answered: search."""
    state.pop("intake", None)
    edit_from = state.pop("edit_from", None)
    if edit_from and edit_from.get("what") == "level" and not it.get("level"):
        it["level"] = (edit_from.get("known") or {}).get("level")  # skipped the edited question: keep the old level
    location = it.get("city") or it.get("country") or None
    cv = it.get("cv") or ""
    skills = list(it.get("skills") or [])
    level = it.get("level") or None
    if cv:
        cv_skills = state.get("cv_skills") if state.get("cv") == cv else None
        skills = list(dict.fromkeys(skills + list(cv_skills or _vocab_skills(cv))))[:8]
        level = level or _level_from(cv, None)
    request = {"role": it["role"], "location": location, "level": level, "skills": skills[:8], "years": None}
    if it.get("want_more"):
        request["want_more"] = it["want_more"]
    reply = _place_search(sender, request, state, cv_text=cv, city=it.get("city") or "",
                          country=it.get("country") or "", note=it.get("_note") or "")
    if it.get("sponsors"):  # asked for visa sponsors during the questions
        new_state = _get_state(sender)
        if new_state.get("ranked") and visa.is_loaded() and visa.search_is_uk(new_state.get("location") or ""):
            return _sponsors_reply(sender, new_state)
    return reply


def _ideas_answer(it: dict, a: str) -> str | None:
    """At the job question: turn what was typed into a set of job buttons on `it`. Returns the line to say first
    ('' for none), or None when the answer is an ordinary one (a job title, a tap on an offered job)."""
    choice = it.get("_ideas") or {}
    low = a.lower().strip(" .!")
    offered = [r.lower() for r in [*(choice.get("roles") or []), choice.get("any") or ""] if r]
    if choice.get("any") and low in (f"any {choice['any']} job".lower(), f"any {choice['any']}".lower()):
        return None
    if low in offered or (choice.get("kind") == "popular" and low in {r.lower() for r in POPULAR_ROLES}):
        return None
    if low == role_ideas.OTHER_LABEL.lower():
        it["_ideas"] = {"kind": "popular"}
        return "No problem. "
    if _sector_of(a) and low not in {e.lower() for e in role_ideas.ENJOY}:
        it.pop("_ideas", None)  # one industry word ('tech', 'healthcare') has its own list
        return None
    idea = _ideas_from(a)
    if idea is None or (idea["kind"] == "unsure" and _SKIP_RE.match(a) and not re.search(r"\bany\b", a, re.I)):
        return None
    _offer_ideas(it, idea)
    level = parse_request(a).get("level") if idea["kind"] == "pick" else None
    if level and "level" not in it:
        it["level"] = level
    fixed = idea.pop("fixed", None)
    return f"Noted: **{_short(idea['said'])}** (from {', '.join(w for w, _ in fixed)}). " if fixed and idea.get("said") else ""


def _cv_level_for(it: dict, role: str) -> None:
    """The experience read from their CV counts when they pick the same kind of job; any other job: it's asked."""
    if it.get("_cv_level") and "level" not in it and cv_reader._same_field(role, str(it.get("_cv_role") or "")):
        it["level"] = it["_cv_level"]


def _role_chosen(sender: str, state: dict, it: dict, role: str, ask: Callable) -> dict:
    """A job tapped (or typed) from the buttons: taken exactly as it reads, then the next question."""
    it["role"] = role
    it.pop("_ideas", None)
    it.setdefault("sector", "")
    _cv_level_for(it, role)
    if _intake_next(it) is None:
        return _intake_finish(sender, state, it)
    if it.get("_cv_again") and it.get("_cv_city") and _intake_next(it) == "city":
        it.pop("_cv_again")
        state["intake"] = it
        _set_state(sender, state)
        return _cv_city_question(it, f"Got it: **{_lc(role)}** in **{it['_cv_city']}**. Search there? ", it["_cv_city"])
    return ask(f"Got it: **{_lc(role)}**. ")


_NUM_WORDS = ["one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"]
_YEARS_ANSWER_RE = re.compile(r"^\s*(?:about |around |over |nearly |almost )?(\d{1,2}|" + "|".join(_NUM_WORDS) +
                              r")\s*\+?\s*(?:years?|yrs?)(?:\s+(?:of\s+)?(?:experience|exp))?\s*[.!]*\s*$", re.I)


def _role_words_fixed(text: str) -> tuple[str, list[tuple[str, str]]]:
    """A looser spell fix for a job title answer ('grafic' -> 'graphic'): only words I don't know, only to job words."""
    import difflib

    vocab, vocab_sorted, known = _typo_vocab()
    fixes, out = [], text
    for w in dict.fromkeys(re.findall(r"[A-Za-z]{5,}", text[:120])):
        low = w.lower()
        if low in known or low in _COMMON_WORDS or (low == "chief" and _CHIEF_OF_RE.search(text)):
            continue
        hit = difflib.get_close_matches(low, vocab_sorted, n=1, cutoff=0.74)
        if hit and hit[0] != low and hit[0][0] == low[0] and not low.startswith(hit[0]) and not hit[0].startswith(low):
            fixes.append((w, hit[0]))
            out = re.sub(rf"\b{re.escape(w)}\b", hit[0], out)
    return out, fixes


def _typo_question(sender: str, state: dict, step: str, typed: str, guess: str) -> dict:
    """'Grmany' -> 'Did you mean Germany?' with just [Yes, Germany] [No, I'll type it]."""
    it = state["intake"]
    _set_state(sender, state)
    tag = _intake_tag(step, it)
    prompt = f"Sorry, I don't know **{_short(typed)}** as a place. Did you mean **{guess}**?"
    flag = BUTTON_ICONS.get(guess, "📍")
    meta = question_card(f"{tag}: did you mean {guess}?", prompt, [f"Yes, {guess}"], {f"Yes, {guess}": flag},
                         step=step, values={f"Yes, {guess}": guess}, back=bool(it.get("_undo")))
    card = json.loads(meta["card_payload"])
    row = card["root"]["children"][-1]
    row.setdefault("children", []).append({"type": "button", "label": "No, I'll type it",
                                           "action": {"selection": {"action": "intake_retype", "step": step}}})
    meta["card_payload"] = json.dumps(card, ensure_ascii=False, separators=(",", ":"))
    return _reply("Job Elf · Did you mean " + guess + "?", f"**{tag}** · {prompt}", [], metadata=meta, narration=prompt)


def _in_place(job: dict, place: str, country: str | None = None) -> bool:
    """Strict location check: the job is in this city (inside `country`) or country. No remote top-ups.
    City aliases and accents fold (Bengaluru = Bangalore, München = Munich); 'Cambridge, MA' is not UK."""
    loc = str(job.get("location") or "")
    if not (place or "").strip():
        return True
    hint = job.get("geo_hint")
    if places.in_place(loc, place, country or None, hint):
        return True
    if places.uk_board_city(job, place):
        return True  # 'Perth' on NHS Jobs (a UK-only board) is Perth, Scotland
    if not places.is_country(place) and not places.is_remote(place) and not places.is_remote(loc):
        home = places.canonical_country(country) if country else places.country_of(place)
        miles = places.miles_between(loc, place, hint) if home and places.in_country(loc, home, hint) else None
        if miles is not None and miles < 5:
            return True  # 'Smethwick, B66' is part of Birmingham's built-up area (the fit breakdown says so too)
    if places.UK_NATIONS.get(places.fold(re.sub(r"^the\s+", "", place.strip()))):
        return False  # 'Scotland': only jobs placed in Scotland (never a London job via the UK's city list)
    return places.is_country(place) and any(places.in_city(loc, c, place)
                                            for c in CITY_BUTTONS.get(places.canonical_country(place) or "", []))


def _place_known(place: str) -> bool:
    """Is this a real place we can search? Known countries/cities, or a whole location segment of a live job."""
    return _resolve_place(place) is not None


def _strong_hits(hits: list, profile: dict | None, role: str, place: str | None, near: str | None = None) -> bool:
    """Would any of these index hits reach the 70% top list (fit and level) for this user? In the nearby-towns ring
    the commute counts too (matcher.distance_adj), exactly as it will on the results."""
    if profile is None:
        return bool(hits)
    prof = {**profile, "role": role, "location": place}

    def commute(j: dict) -> int:
        return matcher.distance_adj(places.miles_between(j.get("location", ""), near)) if near else 0

    def listable(j: dict) -> bool:  # the results drop closed ads and 120+ day old ones (fresh_first): so does this
        return not matcher.is_closed(j) and (age_days(j.get("created")) or 0) <= matcher.STALE_MAX_DAYS

    return any(isinstance(j, dict) and listable(j) and keyword_score(prof, j)["score"] + commute(j) >= TOP10_MIN_FIT
               and level_ok(prof.get("level"), j.get("title", ""), role) for j in hits)


def _near_cities(city: str, country: str) -> bool:
    """Can we widen this city search to a ring of nearby towns? (We know where the city is.)"""
    return bool(city and places.has_coords(city)
                and _place_country(country or city) in ("united kingdom", "united states"))


def _middle_ring(city: str, country: str) -> str | None:
    """Between the nearby towns and the whole country: the city's UK nation ('Scotland') or US state
    ('Washington state'), so an Edinburgh search tries Scotland before England, Seattle tries Washington state."""
    home = _place_country(country or city)
    if not city or places.is_country(city):
        return None
    if home == "united kingdom":  # England is most of the UK: an English city goes straight to the whole UK
        nation = places.uk_nation(city)
        return nation.title() if nation and nation != "england" else None
    if home == "united states":
        code = places.state_of(city)
        return places.state_place(code) if code else None
    return None


class _Local(tuple):
    """(role, location, note); .near = the user's city when the search is the nearby ring around it."""
    near: str | None = None


CLOSE_MILES = 20  # an easy commute: the exact role this close beats a related role in the city


def _localize(role: str, city: str, country: str, profile: dict | None = None):
    """(role, location, note) or None; the result's .near is the city for a nearby-ring search (see _localize_ring)."""
    out = _localize_ring(role, city, country, profile)
    if not out:
        return None
    local = _Local(out[:3])
    local.near = out[3]
    return local


def _localize_ring(role: str, city: str, country: str, profile: dict | None = None):
    """Stay where the user chose, widening in rings: the city (role, then same family) -> towns within NEAR_MILES
    (same) -> the whole country (same). Never jump abroad. Exact-role hits that can't reach 70% fit for this user
    (e.g. only a Senior role for a junior) fall through to the next option.
    Returns (role, location, note, near_city) or None when nothing is live there."""
    where = [p for p in (city, country) if p]
    if not where:
        return role, None, "", None
    middle = _middle_ring(city, country) if len(where) > 1 else None

    def here(r: str, place: str, near: str | None = None, radius: float = NEAR_MILES) -> list:
        if place == middle:  # the nation/state ring: filter the country searches this message makes anyway
            # (cached per message), so it costs no extra scan of the whole index
            both = _index_hits(r, country, city if _near_cities(city, country) else None) + _index_hits(r, country)
            hits = list({str(j.get("id")) if isinstance(j, dict) else str(j): j for j in both}.values())
        else:
            hits = _index_hits(r, place, near)
        hits = [j for j in hits if not isinstance(j, dict) or not j.get("location") or _in_place(j, place, country)]
        if near:
            hits = [j for j in hits if isinstance(j, dict)
                    and (places.miles_between(j.get("location", ""), near) or 9999) <= radius]
        return hits

    first, exact_here = None, None
    rings = [(where[0], None)]
    if city and country and _near_cities(city, country):
        rings.append((country, city))
    if middle:
        rings.append((middle, None))  # the nation / state before the whole country
    if len(where) > 1:
        rings.append((country, None))
    # the exact role close by beats a broader role in the city: 'Staff nurse' in Smethwick (4 miles) is a better
    # answer than 'Practice nurse' in Birmingham shown as a related role; the country ring comes last either way
    # 'Search wider' (exact_only): the user's own role in wider rings, never a related role
    broader = [] if (profile or {}).get("exact_only") else _broader_roles(role)
    sources.prefetch_roles([role] + list(broader))  # one pass over the index for every role and ring below
    local_rings = [rg for rg in rings if rg[0] == where[0] or rg[1]]
    wide_rings = [rg for rg in rings if rg not in local_rings]
    # ...but only a short commute away: a related role in the city ('brand designer' in London) beats the exact role
    # 36 miles out in Reading. So: exact role in the city, then within CLOSE_MILES, then related roles in the city,
    # then the exact and related roles in the full nearby ring, then the whole country.
    city_rings = [(p, near) for p, near in local_rings if not near]
    near_rings = [(p, near) for p, near in local_rings if near]
    options = ([(role, p, near, NEAR_MILES) for p, near in city_rings]
               + [(role, p, near, CLOSE_MILES) for p, near in near_rings]
               + [(r, p, near, NEAR_MILES) for p, near in city_rings for r in broader]
               + [(r, p, near, CLOSE_MILES) for p, near in near_rings for r in broader]
               + [(r, p, near, NEAR_MILES) for p, near in near_rings for r in [role] + broader]
               + [(r, p, near, NEAR_MILES) for p, near in wide_rings for r in [role] + broader])
    for r, place, near, radius in options:
        hits = here(r, place, near, radius)
        if r == role and place == where[0] and not near:
            exact_here = bool(hits)
        if not hits:
            continue
        none_word = "strong" if exact_here else "live"
        shown = places.country_display(place) if places.is_country(place) else place  # 'United Kingdom' = 'the UK'
        if near:
            note = (f"No {none_word} {_lc(role)} jobs in {city} right now, so here are "
                    f"{'jobs' if r == role else r + ' jobs'} within {NEAR_MILES} miles: {{towns}}.")
        elif r == role:
            note = "" if place == where[0] else (f"No {none_word} {_lc(role)} jobs in {where[0]} right now, so here's "
                                                 f"all of {shown}. Check each job's location.")
        else:
            note = (f"No {none_word} {_lc(role)} jobs in {where[0]} right now, so these are the closest match: "
                    f"{r} jobs in {shown}.")
        if first is None and not near and place != middle:  # the nearby ring and the nation/state ring are
            # only used when they have a good match (else the whole country, where remote jobs count too)
            first = (r, place, note, near)
        # the nation/state ring counts the commute from the city too, exactly as the results will
        if _strong_hits(hits, profile, r, place, near or (city if place == middle else None)):
            return r, place, note, near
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
# Same-family titles to try when the exact role has nothing live in the chosen place, closest first. Each list names
# the same everyday job under other names (US/UK: 'cashier' ~ 'customer assistant', 'paralegal' ~ 'legal assistant')
# and then the nearest neighbouring jobs. Never a bare generic head word ('assistant', 'manager'), and never a word
# that also names tech jobs on its own ('server', 'driver', 'principal', 'controller'). A key's own head noun is only
# tried when it is listed here (see _broader_roles): 'kitchen porter' never falls back to any 'porter'.
_ROLE_FAMILY = {
    # --- office and admin ---
    "admin": ["admin assistant", "administrative assistant", "office administrator", "office assistant",
              "executive assistant", "office manager", "receptionist", "administrative partner", "office coordinator",
              "operations assistant", "front desk"],
    "admin assistant": ["administrative assistant", "office administrator", "office assistant", "executive assistant",
                        "office manager", "receptionist", "administrative partner", "office coordinator",
                        "operations assistant", "front desk"],
    "administrative assistant": ["admin assistant", "office administrator", "office assistant", "executive assistant",
                                 "office manager", "receptionist", "administrative partner", "office coordinator",
                                 "operations assistant", "front desk"],
    "administration assistant": ["admin assistant", "administrative assistant", "office administrator",
                                 "office assistant", "executive assistant", "receptionist", "office coordinator"],
    "office administrator": ["admin assistant", "administrative assistant", "office manager", "office coordinator",
                             "office assistant", "receptionist"],
    "office assistant": ["admin assistant", "administrative assistant", "receptionist", "office coordinator",
                         "office administrator", "front desk"],
    "office coordinator": ["office administrator", "office manager", "admin assistant", "administrative assistant",
                           "workplace coordinator", "workplace experience"],
    "office clerk": ["office assistant", "admin assistant", "administrative assistant", "office administrator",
                     "data entry"],
    "receptionist": ["front desk", "front of house", "guest services", "office assistant", "administrative assistant",
                     "admin assistant"],
    "front desk": ["receptionist", "front of house", "guest services", "concierge"],
    "secretary": ["administrative assistant", "admin assistant", "personal assistant", "executive assistant",
                  "receptionist", "office administrator"],
    "medical receptionist": ["receptionist", "patient coordinator", "medical secretary", "medical administrator",
                             "front desk"],
    "medical secretary": ["medical administrator", "medical receptionist", "patient coordinator", "secretary",
                          "administrative assistant"],
    "data entry": ["admin assistant", "administrative assistant", "office assistant"],
    "data entry clerk": ["data entry", "admin assistant", "administrative assistant", "office assistant"],
    "executive assistant": ["personal assistant", "administrative partner", "administrative assistant",
                            "office manager"],
    "personal assistant": ["executive assistant", "administrative assistant", "administrative partner",
                           "office manager"],
    "virtual assistant": ["executive assistant", "personal assistant", "administrative assistant", "admin assistant"],
    "office manager": ["office administrator", "workplace manager", "operations coordinator", "executive assistant",
                       "office coordinator", "facilities manager"],
    # --- customer service ---
    "customer service": ["customer service advisor", "customer service representative", "customer support",
                         "customer experience", "customer success", "call centre", "contact center"],
    "customer service representative": ["customer support", "customer service advisor", "customer success",
                                        "customer experience", "call center", "contact centre"],
    "customer service advisor": ["customer service representative", "customer support", "customer experience",
                                 "contact centre", "call centre"],
    "customer service agent": ["customer service representative", "customer service advisor", "customer support",
                               "customer experience", "call center", "contact centre"],
    "customer support": ["customer service", "customer experience", "customer success"],
    "customer experience": ["customer service", "customer support", "customer success", "guest experience",
                            "guest services"],
    "customer success": ["customer support", "customer service", "customer experience", "account manager"],
    "call centre": ["call center", "contact centre", "contact center", "customer service", "customer support"],
    "call center": ["call centre", "contact center", "contact centre", "customer service", "customer support"],
    "call centre agent": ["call center", "contact centre", "customer service advisor",
                          "customer service representative", "customer support"],
    "call center agent": ["call centre", "contact center", "customer service representative",
                          "customer service advisor", "customer support"],
    "contact centre": ["contact center", "call centre", "call center", "customer service", "customer support"],
    "contact center": ["contact centre", "call center", "call centre", "customer service", "customer support"],
    # --- retail ---
    "cashier": ["customer assistant", "checkout assistant", "checkout operator", "retail assistant", "sales associate",
                "store associate", "crew member"],
    "checkout assistant": ["checkout operator", "cashier", "customer assistant", "retail assistant"],
    "checkout operator": ["checkout assistant", "cashier", "customer assistant", "retail assistant"],
    "customer assistant": ["retail assistant", "cashier", "checkout assistant", "store associate"],
    "sales assistant": ["retail assistant", "store assistant", "shop assistant", "customer assistant",
                        "sales associate", "cashier", "sales advisor"],
    "retail assistant": ["sales assistant", "store assistant", "customer assistant", "sales associate", "cashier",
                         "store associate"],
    "shop assistant": ["retail assistant", "sales assistant", "customer assistant", "cashier", "store associate"],
    "store assistant": ["retail assistant", "sales assistant", "customer assistant", "cashier", "store associate"],
    "sales associate": ["retail assistant", "sales assistant", "store associate", "customer assistant", "cashier",
                        "sales advisor"],
    "retail associate": ["sales associate", "store associate", "retail assistant", "cashier", "stock associate"],
    "store associate": ["sales associate", "retail associate", "retail assistant", "cashier", "stock associate"],
    "stock assistant": ["stock associate", "replenishment assistant", "merchandising assistant", "warehouse assistant",
                        "retail assistant"],
    "stocker": ["stock associate", "stock assistant", "replenishment assistant", "merchandising assistant",
                "store associate", "warehouse associate"],
    "shelf stacker": ["replenishment assistant", "stock assistant", "night replenishment", "retail assistant"],
    "grocery clerk": ["grocery associate", "store associate", "stock associate", "cashier", "customer assistant"],
    "merchandiser": ["visual merchandiser", "merchandising assistant", "stock assistant", "retail assistant"],
    "visual merchandiser": ["merchandising assistant", "visual merchandising", "window dresser", "display designer",
                            "retail assistant"],
    "store manager": ["shop manager", "deputy store manager", "retail manager", "branch manager"],
    "assistant store manager": ["deputy store manager", "store manager", "retail supervisor", "store supervisor",
                                "shift manager", "shop manager"],
    "retail manager": ["store manager", "shop manager", "retail supervisor"],
    "shop manager": ["store manager", "retail manager", "deputy store manager"],
    "retail supervisor": ["store supervisor", "sales supervisor", "shift supervisor", "shift manager"],
    "shift supervisor": ["shift manager", "shift leader", "retail supervisor", "store supervisor"],
    "shift manager": ["shift supervisor", "shift leader", "duty manager", "restaurant supervisor", "store supervisor"],
    # --- sales ---
    "sales representative": ["sales executive", "account executive", "sales development representative",
                             "business development representative", "inside sales", "sales consultant",
                             "account manager", "business development"],
    "sales rep": ["sales representative", "sales executive", "account executive", "sales development representative",
                  "business development representative", "inside sales", "sales consultant"],
    "sales executive": ["sales representative", "account executive", "sales consultant",
                        "business development executive", "business development representative",
                        "sales development representative", "account manager"],
    "account executive": ["sales executive", "account manager", "sales representative",
                          "business development representative", "sales development representative"],
    "account manager": ["account executive", "client manager", "customer success", "relationship manager",
                        "client services"],
    "sales development representative": ["business development representative", "sales representative", "inside sales",
                                         "account executive", "sales executive"],
    "business development representative": ["sales development representative", "sales representative", "inside sales",
                                            "account executive", "business development executive"],
    "sdr": ["sales development representative", "business development representative", "inside sales",
            "sales representative"],
    "bdr": ["business development representative", "sales development representative", "inside sales",
            "sales representative"],
    "business development": ["business development representative", "business development executive",
                             "partnerships manager", "sales executive", "account executive"],
    "sales consultant": ["sales executive", "sales advisor", "sales representative", "account executive",
                         "sales associate"],
    "sales advisor": ["sales consultant", "sales assistant", "sales associate", "sales representative",
                      "sales executive"],
    "inside sales": ["sales development representative", "business development representative", "telesales",
                     "sales representative", "account executive"],
    "telesales": ["inside sales", "sales representative", "sales executive", "call centre", "customer service"],
    "telemarketer": ["telesales", "inside sales", "call center", "sales representative",
                     "customer service representative"],
    "sales manager": ["partnerships manager", "sales supervisor", "account manager"],
    "real estate agent": ["realtor", "estate agent", "leasing agent", "lettings negotiator", "sales negotiator",
                          "property consultant"],
    "realtor": ["real estate agent", "estate agent", "leasing agent", "leasing consultant", "property manager"],
    "estate agent": ["lettings negotiator", "sales negotiator", "property consultant", "lettings agent",
                     "real estate agent", "leasing agent"],
    "lettings negotiator": ["lettings agent", "estate agent", "property consultant", "sales negotiator",
                            "lettings administrator"],
    "leasing agent": ["leasing consultant", "leasing specialist", "property manager", "lettings agent",
                      "real estate agent"],
    "property manager": ["property administrator", "leasing manager", "facilities manager", "building manager",
                         "lettings manager"],
    # --- hospitality and food ---
    "waiter": ["waiting staff", "waitress", "waitstaff", "restaurant server", "food server", "food runner",
               "front of house", "bar staff"],
    "waitress": ["waiting staff", "waiter", "waitstaff", "restaurant server", "food server", "food runner",
                 "front of house", "bar staff"],
    "waiting staff": ["waiter", "waitress", "waitstaff", "restaurant server", "food runner", "front of house"],
    "server": ["waiter", "waitress", "waiting staff", "waitstaff", "restaurant server", "food runner", "bartender"],
    "restaurant host": ["hostess", "front of house", "greeter", "waiter", "receptionist"],
    "hostess": ["restaurant host", "front of house", "greeter", "waitress", "receptionist"],
    "food runner": ["waiter", "busser", "waiting staff", "food and beverage assistant", "barback"],
    "busser": ["food runner", "barback", "busboy", "waiter", "dishwasher"],
    "bartender": ["bar staff", "barperson", "mixologist", "barback", "bar supervisor", "barista", "waiter"],
    "bar staff": ["bartender", "barperson", "barback", "bar supervisor", "waiting staff", "barista"],
    "barista": ["cafe assistant", "coffee shop", "crew member", "hospitality assistant"],
    "food and beverage assistant": ["waiter", "bar staff", "catering assistant", "waiting staff"],
    "crew member": ["cashier", "kitchen assistant", "barista"],
    "dishwasher": ["kitchen porter", "kitchen assistant", "kitchen steward", "busser"],
    "kitchen porter": ["kitchen assistant", "dishwasher", "kitchen steward", "catering assistant", "commis chef"],
    "kitchen assistant": ["kitchen porter", "catering assistant", "commis chef", "prep cook", "food preparation"],
    "catering assistant": ["kitchen assistant", "canteen assistant", "kitchen porter", "food and beverage assistant"],
    "chef": ["cook", "commis chef", "chef de partie", "sous chef", "line cook"],
    "cook": ["chef", "line cook", "prep cook", "commis chef", "kitchen assistant"],
    "line cook": ["cook", "prep cook", "chef de partie", "commis chef", "chef"],
    "prep cook": ["line cook", "cook", "kitchen assistant", "commis chef", "food preparation"],
    "commis chef": ["chef de partie", "line cook", "prep cook", "cook", "kitchen assistant", "chef"],
    "chef de partie": ["sous chef", "commis chef", "line cook", "cook", "chef"],
    "sous chef": ["head chef", "chef de partie", "kitchen manager", "chef"],
    "head chef": ["executive chef", "sous chef", "kitchen manager", "chef"],
    "kitchen manager": ["head chef", "sous chef", "catering manager", "restaurant manager"],
    "restaurant manager": ["general manager", "restaurant supervisor", "bar manager", "duty manager",
                           "kitchen manager"],
    "assistant restaurant manager": ["restaurant manager", "restaurant supervisor", "shift manager", "duty manager"],
    "bar manager": ["bar supervisor", "pub manager", "restaurant manager"],
    "pub manager": ["bar manager", "general manager", "restaurant manager", "deputy manager"],
    "hotel manager": ["general manager", "duty manager"],
    "hotel receptionist": ["front desk", "guest services", "receptionist", "night auditor", "concierge"],
    "front desk agent": ["front desk", "hotel receptionist", "guest services", "receptionist", "concierge"],
    "concierge": ["front desk", "guest services", "receptionist", "hotel receptionist", "doorman"],
    "housekeeper": ["room attendant", "housekeeping", "cleaner", "chambermaid"],
    "room attendant": ["housekeeping", "housekeeper", "chambermaid", "cleaner"],
    "hotel porter": ["concierge", "bellhop", "doorman", "guest services", "night porter"],
    # --- healthcare ---
    "nurse": ["registered nurse", "staff nurse", "practice nurse", "clinical nurse", "healthcare assistant"],
    "registered nurse": ["staff nurse", "nurse", "practice nurse", "clinical nurse"],
    "staff nurse": ["registered nurse", "nurse", "practice nurse", "clinical nurse"],
    "licensed practical nurse": ["licensed vocational nurse", "practical nurse", "nursing assistant",
                                 "registered nurse", "medical assistant"],
    "lpn": ["licensed practical nurse", "licensed vocational nurse", "practical nurse", "nursing assistant",
            "medical assistant"],
    "nursing assistant": ["healthcare assistant", "care assistant", "certified nursing assistant",
                          "patient care technician", "nursing associate", "care worker"],
    "certified nursing assistant": ["cna", "nursing assistant", "patient care technician", "home health aide",
                                    "healthcare assistant", "caregiver"],
    "cna": ["certified nursing assistant", "nursing assistant", "patient care technician", "home health aide",
            "caregiver"],
    "healthcare assistant": ["nursing assistant", "care assistant", "clinical support worker", "nursing associate"],
    "health care assistant": ["healthcare assistant", "nursing assistant", "care assistant", "clinical support worker",
                              "nursing associate"],
    "medical assistant": ["clinical assistant", "healthcare assistant", "patient care technician",
                          "medical receptionist", "phlebotomist", "nursing assistant"],
    "patient care technician": ["nursing assistant", "medical assistant", "healthcare assistant"],
    "home health aide": ["home care aide", "caregiver", "personal care aide", "care worker", "home carer",
                         "nursing assistant"],
    "caregiver": ["carer", "care worker", "care assistant", "home health aide", "personal care aide", "support worker",
                  "home carer"],
    "care assistant": ["carer", "support worker", "healthcare assistant", "care worker", "caregiver"],
    "care worker": ["care assistant", "support worker", "carer", "healthcare assistant", "caregiver",
                    "domiciliary care"],
    "carer": ["care assistant", "support worker", "care worker", "caregiver", "home carer", "domiciliary care"],
    "domiciliary care worker": ["home carer", "care worker", "carer", "home care assistant", "support worker"],
    "support worker": ["care worker", "care assistant", "caregiver", "healthcare assistant", "key worker",
                       "youth worker"],
    "dental nurse": ["dental assistant", "orthodontic nurse", "dental receptionist"],
    "dental assistant": ["dental nurse", "orthodontic assistant", "dental receptionist"],
    "dental receptionist": ["dental nurse", "medical receptionist", "receptionist", "patient coordinator"],
    "pharmacist": ["pharmacy technician", "pharmacy assistant"],
    "pharmacy assistant": ["dispensing assistant", "pharmacy technician", "medicines counter assistant",
                           "pharmacy advisor"],
    "pharmacy technician": ["pharmacy assistant", "dispensing assistant", "medicines management technician"],
    "phlebotomist": ["phlebotomy", "healthcare assistant", "clinical support worker", "medical assistant"],
    "physiotherapist": ["physical therapist", "physiotherapy assistant", "physiotherapy", "rehabilitation assistant"],
    "physical therapist": ["physiotherapist", "physical therapy", "occupational therapist", "sports therapist"],
    "occupational therapist": ["occupational therapy", "physiotherapist", "physical therapist", "therapy assistant"],
    "paramedic": ["emergency medical technician", "emt", "ambulance technician"],
    "emt": ["emergency medical technician", "paramedic", "ambulance technician"],
    "midwife": ["midwifery", "neonatal nurse"],
    "doctor": ["physician", "gp", "medical officer", "clinical fellow", "resident doctor"],
    "physician": ["doctor", "general practitioner", "hospitalist", "medical officer"],
    "gp": ["general practitioner", "doctor", "physician"],
    "nurse practitioner": ["advanced clinical practitioner", "physician assistant", "physician associate",
                           "nurse prescriber"],
    "physician assistant": ["physician associate", "nurse practitioner", "advanced clinical practitioner"],
    "physician associate": ["physician assistant", "nurse practitioner", "advanced clinical practitioner"],
    "radiographer": ["radiologic technologist", "radiology technician", "sonographer"],
    "radiologic technologist": ["radiographer", "radiology technician", "sonographer"],
    "optician": ["optical assistant", "dispensing optician", "optometrist", "optical consultant"],
    "optometrist": ["optician", "dispensing optician", "ophthalmic technician"],
    "lab technician": ["laboratory technician", "laboratory assistant", "lab assistant", "research technician"],
    "laboratory technician": ["lab technician", "laboratory assistant", "lab assistant", "research technician",
                              "science technician"],
    "veterinary nurse": ["vet nurse", "veterinary technician", "vet tech", "veterinary assistant", "animal care"],
    "veterinary technician": ["vet tech", "veterinary nurse", "vet nurse", "veterinary assistant"],
    "vet tech": ["veterinary technician", "veterinary nurse", "vet nurse", "veterinary assistant"],
    "veterinary assistant": ["veterinary nurse", "veterinary technician", "animal care", "kennel assistant"],
    "counsellor": ["counselor", "psychotherapist", "mental health practitioner", "wellbeing practitioner"],
    "counselor": ["counsellor", "psychotherapist", "mental health counselor", "mental health practitioner"],
    "psychologist": ["assistant psychologist", "psychotherapist", "counsellor", "counselor",
                     "mental health practitioner"],
    # --- social care and community ---
    "social worker": ["caseworker", "case worker", "case manager", "family support worker", "support worker"],
    "case manager": ["case worker", "caseworker", "care coordinator", "social worker"],
    "caseworker": ["case worker", "case manager", "social worker", "support worker"],
    "case worker": ["caseworker", "case manager", "social worker", "support worker"],
    "youth worker": ["youth practitioner", "youth mentor", "family support worker", "support worker", "play worker"],
    "family support worker": ["youth worker", "support worker"],
    "housing officer": ["housing assistant", "tenancy officer", "housing advisor", "housing coordinator"],
    # --- education ---
    "teacher": ["teaching assistant", "tutor"],
    "substitute teacher": ["supply teacher", "cover supervisor", "teacher", "teaching assistant"],
    "supply teacher": ["substitute teacher", "cover supervisor", "teacher", "teaching assistant"],
    "cover supervisor": ["supply teacher", "substitute teacher", "teaching assistant", "learning support assistant",
                         "exam invigilator"],
    "teaching assistant": ["classroom assistant", "learning support assistant", "teacher assistant", "teacher aide",
                           "paraprofessional"],
    "teacher assistant": ["teaching assistant", "teacher aide", "paraprofessional", "classroom assistant",
                          "learning support assistant", "instructional aide"],
    "teacher aide": ["teacher assistant", "teaching assistant", "paraprofessional", "classroom assistant",
                     "instructional aide"],
    "paraprofessional": ["teacher assistant", "teaching assistant", "teacher aide", "instructional aide",
                         "learning support assistant"],
    "learning support assistant": ["teaching assistant", "special needs assistant", "classroom assistant",
                                   "teacher assistant", "cover supervisor"],
    "sen teaching assistant": ["learning support assistant", "special needs assistant", "teaching assistant",
                               "teacher assistant"],
    "special needs assistant": ["learning support assistant", "sen teaching assistant", "teaching assistant",
                                "paraprofessional"],
    "sen teacher": ["special education teacher", "special needs teacher", "teacher", "learning support assistant"],
    "special education teacher": ["sen teacher", "special needs teacher", "special education", "teacher",
                                  "paraprofessional"],
    "tutor": ["teaching assistant", "teacher"],
    "lecturer": ["teaching fellow", "assistant professor", "professor"],
    "professor": ["lecturer", "teaching fellow", "research fellow"],
    "headteacher": ["head teacher", "deputy headteacher", "assistant headteacher", "deputy head", "school principal",
                    "head of school"],
    "school principal": ["headteacher", "head teacher", "vice principal", "assistant principal", "head of school"],
    "school administrator": ["school office", "school receptionist", "admin assistant", "office administrator",
                             "attendance officer"],
    "exam invigilator": ["invigilator", "cover supervisor", "exams officer", "teaching assistant"],
    # --- childcare ---
    "nanny": ["au pair", "babysitter", "childminder", "childcare assistant", "nursery practitioner", "nursery nurse",
              "early years practitioner"],
    "au pair": ["nanny", "babysitter", "childcare assistant", "childminder"],
    "babysitter": ["nanny", "au pair", "childcare assistant", "childminder"],
    "childminder": ["nanny", "nursery practitioner", "early years practitioner", "childcare assistant",
                    "nursery nurse"],
    "childcare assistant": ["childcare worker", "nursery practitioner", "early years practitioner", "nursery nurse",
                            "preschool teacher", "nanny"],
    "childcare worker": ["childcare assistant", "preschool teacher", "daycare teacher", "nursery practitioner",
                         "early years practitioner", "nanny"],
    "child care worker": ["childcare worker", "childcare assistant", "preschool teacher", "daycare teacher",
                          "nursery practitioner", "nanny"],
    "preschool teacher": ["daycare teacher", "early childhood educator", "childcare worker", "teacher assistant",
                          "nursery practitioner", "early years practitioner"],
    "daycare teacher": ["preschool teacher", "early childhood educator", "childcare worker", "teacher assistant",
                        "nursery practitioner"],
    "early childhood educator": ["early years educator", "preschool teacher", "daycare teacher", "childcare worker",
                                 "early years practitioner", "nursery practitioner"],
    "nursery nurse": ["nursery practitioner", "early years practitioner", "early years educator", "childcare assistant",
                      "preschool teacher"],
    "nursery practitioner": ["early years practitioner", "nursery nurse", "early years educator", "childcare assistant",
                             "preschool teacher"],
    "early years practitioner": ["nursery practitioner", "nursery nurse", "early years educator", "childcare assistant",
                                 "preschool teacher"],
    "camp counselor": ["camp counsellor", "activity leader", "youth worker", "play worker", "kids club"],
    "play worker": ["playworker", "activity leader", "kids club", "youth worker", "childcare assistant"],
    # --- warehouse, logistics and driving ---
    "warehouse": ["warehouse operative", "warehouse assistant", "picker packer", "fulfilment associate",
                  "fulfillment associate", "material handler"],
    "warehouse picker": ["warehouse operative", "picker packer", "warehouse assistant", "fulfilment associate",
                         "fulfillment associate"],
    "warehouse operative": ["warehouse assistant", "warehouse picker", "picker packer", "fulfilment associate",
                            "fulfillment associate", "material handler", "forklift driver"],
    "warehouse associate": ["warehouse operative", "picker packer", "fulfillment associate", "fulfilment associate",
                            "material handler", "package handler", "stock associate", "forklift operator"],
    "warehouse worker": ["warehouse operative", "picker packer", "fulfillment associate", "fulfilment associate",
                         "material handler", "package handler", "forklift operator"],
    "picker packer": ["warehouse operative", "order picker", "packing operative", "fulfillment associate",
                      "fulfilment associate"],
    "packer": ["picker packer", "packing operative", "warehouse operative", "production operative"],
    "package handler": ["material handler", "warehouse associate", "parcel sorter", "warehouse operative"],
    "material handler": ["materials handler", "warehouse associate", "package handler", "forklift operator",
                         "warehouse operative"],
    "forklift driver": ["forklift operator", "flt driver", "reach truck driver", "material handler",
                        "warehouse operative"],
    "forklift operator": ["forklift driver", "flt driver", "reach truck driver", "material handler",
                          "warehouse associate"],
    "delivery driver": ["van driver", "multi drop driver", "courier", "delivery associate", "route driver",
                        "delivery rider"],
    "van driver": ["delivery driver", "multi drop driver", "courier driver", "courier", "route driver"],
    "courier": ["courier driver", "delivery driver", "van driver", "delivery rider", "postal worker"],
    "hgv driver": ["lgv driver", "lorry driver", "truck driver", "class 1 driver", "class 2 driver"],
    "lorry driver": ["hgv driver", "lgv driver", "truck driver", "class 2 driver", "class 1 driver"],
    "truck driver": ["cdl driver", "tractor trailer driver", "box truck driver", "delivery driver", "hgv driver",
                     "lorry driver"],
    "cdl driver": ["truck driver", "tractor trailer driver", "box truck driver", "delivery driver"],
    "bus driver": ["bus operator", "coach driver", "pcv driver", "transit operator", "shuttle driver"],
    "taxi driver": ["private hire driver", "chauffeur", "shuttle driver", "delivery driver"],
    "chauffeur": ["private driver", "executive driver", "taxi driver", "private hire driver", "shuttle driver"],
    "dispatcher": ["transport planner", "logistics coordinator", "dispatch coordinator", "fleet coordinator",
                   "transport coordinator"],
    "logistics coordinator": ["transport coordinator", "logistics administrator", "supply chain coordinator",
                              "shipping coordinator", "dispatch coordinator", "transport planner",
                              "logistics associate"],
    "transport planner": ["transport coordinator", "logistics coordinator", "traffic planner", "fleet coordinator",
                          "dispatcher"],
    "supply chain coordinator": ["logistics coordinator", "supply chain analyst", "supply chain associate",
                                 "procurement coordinator", "planning coordinator"],
    "stock controller": ["inventory controller", "inventory specialist", "stock coordinator", "inventory analyst",
                         "warehouse administrator", "stock assistant"],
    "inventory clerk": ["stock controller", "inventory controller", "inventory specialist", "stock assistant",
                        "warehouse administrator"],
    "mail carrier": ["postal worker", "postman", "postwoman", "courier", "delivery driver", "mail handler"],
    "postman": ["postal worker", "postwoman", "mail carrier", "courier", "delivery driver"],
    "postal worker": ["postman", "mail carrier", "postwoman", "courier", "delivery driver", "mail handler"],
    # --- trades, maintenance and production ---
    "electrician": ["electrical technician", "electrical fitter", "electrical installer"],
    "plumber": ["heating engineer", "gas engineer", "plumbing technician", "pipefitter"],
    "gas engineer": ["heating engineer", "boiler engineer", "plumber", "hvac technician"],
    "hvac technician": ["hvac engineer", "refrigeration engineer", "air conditioning engineer", "heating engineer"],
    "hvac engineer": ["hvac technician", "refrigeration engineer", "air conditioning engineer", "heating engineer"],
    "carpenter": ["carpentry", "joinery", "bench joiner", "site joiner", "cabinet maker", "woodworker"],
    "joiner": ["carpenter", "carpentry", "cabinet maker", "shopfitter"],
    "handyman": ["handyperson", "maintenance technician", "maintenance operative", "maintenance associate",
                 "maintenance worker", "property maintenance"],
    "maintenance technician": ["maintenance operative", "maintenance associate", "maintenance worker",
                               "facilities technician", "handyman"],
    "maintenance worker": ["maintenance technician", "maintenance operative", "maintenance associate", "handyman",
                           "facilities assistant", "janitor"],
    "painter": ["painter and decorator", "decorator", "painting operative", "maintenance operative"],
    "bricklayer": ["mason", "stonemason", "groundworker", "construction worker", "labourer"],
    "construction worker": ["construction labourer", "labourer", "construction laborer", "site operative",
                            "groundworker", "construction operative"],
    "labourer": ["construction laborer", "construction worker", "site operative", "groundworker", "general operative"],
    "laborer": ["labourer", "construction worker", "site operative", "general laborer", "groundworker"],
    "welder": ["fabricator", "metal fabricator", "sheet metal worker", "pipefitter"],
    "mechanic": ["vehicle technician", "automotive technician", "auto technician", "tyre fitter", "tire technician",
                 "fleet technician"],
    "car mechanic": ["mechanic", "vehicle technician", "automotive technician", "auto technician", "tyre fitter"],
    "auto mechanic": ["mechanic", "automotive technician", "auto technician", "vehicle technician", "tire technician"],
    "vehicle technician": ["mechanic", "automotive technician", "auto technician", "mot tester", "fleet technician"],
    "roofer": ["roofing operative", "roofing labourer", "roofing technician", "construction worker"],
    "plasterer": ["dry liner", "drywall installer", "drywaller", "painter and decorator", "labourer"],
    "gardener": ["landscaper", "landscape gardener", "grounds maintenance", "groundskeeper", "horticulturist"],
    "landscaper": ["landscape gardener", "grounds maintenance", "groundskeeper", "lawn care technician"],
    "groundskeeper": ["grounds maintenance", "landscaper", "greenkeeper"],
    "machine operator": ["production operative", "production operator", "machine operative", "production worker",
                         "manufacturing operative", "factory worker"],
    "production operative": ["production operator", "machine operator", "production worker", "factory worker",
                             "manufacturing operative", "assembly worker", "packing operative"],
    "production worker": ["production operative", "production operator", "machine operator", "factory worker",
                          "manufacturing operative", "assembly worker"],
    "factory worker": ["production operative", "production worker", "production operator", "machine operator",
                       "manufacturing operative", "assembly worker", "packing operative"],
    "assembly worker": ["assembly operator", "assembler", "production operative", "production worker",
                        "machine operator", "factory worker"],
    "assembler": ["assembly operator", "assembly worker", "production operative", "production worker",
                  "machine operator"],
    "site manager": ["construction manager", "site supervisor", "construction supervisor", "foreman"],
    "construction manager": ["project manager", "site supervisor", "superintendent"],
    "foreman": ["site supervisor", "construction supervisor", "superintendent", "chargehand"],
    # --- cleaning, facilities and security ---
    "cleaner": ["cleaning operative", "cleaning assistant", "housekeeper", "janitor", "custodian", "domestic assistant",
                "room attendant", "cleaning supervisor"],
    "office cleaner": ["cleaner", "cleaning operative", "janitor", "custodian", "cleaning assistant"],
    "cleaning operative": ["cleaner", "cleaning assistant", "janitor", "domestic assistant", "housekeeper"],
    "janitor": ["custodian", "cleaner", "janitorial", "cleaning operative", "maintenance worker"],
    "custodian": ["janitor", "cleaner", "cleaning operative", "maintenance worker"],
    "caretaker": ["premises officer", "maintenance operative", "janitor", "custodian", "facilities assistant",
                  "handyman"],
    "facilities manager": ["facilities coordinator", "building manager", "workplace manager", "property manager",
                           "maintenance manager", "office manager"],
    "facilities coordinator": ["facilities assistant", "workplace coordinator", "facilities administrator",
                               "office coordinator", "workplace experience"],
    "facilities assistant": ["facilities coordinator", "facilities operative", "workplace assistant",
                             "maintenance assistant", "caretaker", "office assistant"],
    "security guard": ["security officer", "door supervisor", "loss prevention officer", "patrol officer"],
    "security officer": ["security guard", "door supervisor", "loss prevention officer", "patrol officer"],
    "door supervisor": ["security officer", "security guard"],
    "loss prevention officer": ["store detective", "security officer", "security guard"],
    "store detective": ["loss prevention officer", "security officer", "security guard"],
    "cctv operator": ["control room operator", "security officer", "security guard"],
    # --- beauty and wellbeing ---
    "hairdresser": ["hair stylist", "hairstylist", "barber", "salon assistant", "colourist", "colorist"],
    "hair stylist": ["hairdresser", "hairstylist", "barber", "salon assistant", "colorist", "colourist"],
    "hairstylist": ["hair stylist", "hairdresser", "barber", "salon assistant", "colorist", "colourist"],
    "barber": ["hairdresser", "hair stylist", "hairstylist", "salon assistant"],
    "beauty therapist": ["beautician", "esthetician", "aesthetician", "nail technician", "spa therapist",
                         "beauty advisor", "lash technician"],
    "beautician": ["beauty therapist", "esthetician", "aesthetician", "nail technician", "beauty advisor"],
    "esthetician": ["aesthetician", "beauty therapist", "skin therapist", "facialist", "spa therapist", "beautician"],
    "aesthetician": ["esthetician", "beauty therapist", "skin therapist", "facialist", "spa therapist", "beautician"],
    "nail technician": ["nail tech", "manicurist", "beauty therapist", "nail artist", "beautician"],
    "makeup artist": ["make up artist", "beauty advisor", "beauty consultant", "beauty therapist"],
    "beauty advisor": ["beauty consultant", "beauty adviser", "makeup artist", "beauty therapist", "sales advisor"],
    "massage therapist": ["spa therapist", "massage practitioner", "sports therapist", "beauty therapist",
                          "esthetician"],
    "spa therapist": ["massage therapist", "beauty therapist", "esthetician", "spa attendant"],
    # --- fitness and leisure ---
    "personal trainer": ["fitness coach", "fitness instructor", "gym instructor", "strength coach",
                         "pilates instructor", "yoga instructor"],
    "fitness instructor": ["personal trainer", "gym instructor", "fitness coach", "pilates instructor",
                           "yoga instructor", "spin instructor"],
    "gym instructor": ["fitness instructor", "personal trainer", "fitness coach", "gym assistant", "leisure assistant"],
    "yoga instructor": ["yoga teacher", "pilates instructor", "fitness instructor", "personal trainer"],
    "yoga teacher": ["yoga instructor", "pilates instructor", "fitness instructor", "personal trainer"],
    "pilates instructor": ["pilates teacher", "reformer instructor", "yoga instructor", "fitness instructor",
                           "personal trainer"],
    "swimming teacher": ["swimming instructor", "swim instructor", "swim teacher", "swim coach", "lifeguard"],
    "swim instructor": ["swimming instructor", "swimming teacher", "swim teacher", "swim coach", "lifeguard"],
    "lifeguard": ["pool attendant", "leisure assistant", "swim instructor", "swimming teacher", "recreation aide"],
    "leisure assistant": ["lifeguard", "leisure attendant", "gym instructor", "recreation assistant", "pool attendant"],
    "sports coach": ["football coach", "sports instructor", "activity leader", "pe teacher", "fitness coach",
                     "personal trainer"],
    # --- finance and accounting ---
    "accountant": ["management accountant", "financial accountant", "assistant accountant", "accounting associate",
                   "finance associate", "accounting specialist", "bookkeeper", "accounts assistant",
                   "finance assistant", "auditor"],
    "staff accountant": ["accountant", "accounting associate", "assistant accountant", "finance associate",
                         "accounting specialist", "bookkeeper"],
    "assistant accountant": ["accountant", "accounts assistant", "staff accountant", "finance assistant",
                             "accounting associate", "bookkeeper"],
    "management accountant": ["accountant", "financial accountant", "financial analyst", "cost accountant"],
    "financial accountant": ["accountant", "management accountant", "financial reporting", "group accountant"],
    "tax accountant": ["tax associate", "tax analyst", "tax advisor", "tax specialist", "tax manager", "accountant"],
    "bookkeeper": ["accounts assistant", "accounts payable", "finance assistant", "accounting clerk",
                   "accounts receivable", "bookkeeping", "accounting assistant", "payroll administrator"],
    "accounts assistant": ["bookkeeper", "accounts payable", "finance assistant", "accounting clerk",
                           "accounts receivable", "accounting assistant"],
    "accounting clerk": ["accounts assistant", "bookkeeper", "accounts payable", "accounts receivable",
                         "accounting assistant", "finance assistant", "billing specialist"],
    "accounts payable": ["accounts receivable", "purchase ledger", "accounts assistant", "accounting clerk",
                         "billing specialist", "finance assistant"],
    "accounts payable clerk": ["accounts payable", "purchase ledger", "accounts assistant", "accounting clerk",
                               "accounts receivable"],
    "accounts receivable": ["credit controller", "billing specialist", "sales ledger", "accounts payable",
                            "accounts assistant"],
    "credit controller": ["accounts receivable", "collections specialist", "credit control", "sales ledger"],
    "billing specialist": ["billing analyst", "billing coordinator", "billing associate", "accounts receivable",
                           "accounts payable"],
    "payroll administrator": ["payroll specialist", "payroll assistant", "payroll coordinator", "payroll officer",
                              "payroll analyst"],
    "payroll specialist": ["payroll administrator", "payroll analyst", "payroll coordinator", "payroll officer"],
    "payroll clerk": ["payroll administrator", "payroll assistant", "payroll specialist", "payroll coordinator"],
    "finance assistant": ["accounts assistant", "finance associate", "finance administrator", "accounting assistant",
                          "finance officer", "bookkeeper", "accounts payable"],
    "finance manager": ["financial controller", "accounting manager", "fp&a manager"],
    "financial controller": ["finance manager", "accounting manager"],
    "financial analyst": ["finance analyst", "fp&a analyst", "financial planning", "finance associate",
                          "strategic finance"],
    "finance analyst": ["financial analyst", "fp&a analyst", "financial planning", "finance associate",
                        "strategic finance"],
    "auditor": ["audit associate", "audit assistant", "audit senior", "audit analyst", "compliance analyst",
                "accountant"],
    "internal auditor": ["auditor", "internal audit", "audit associate", "risk analyst", "compliance analyst"],
    "bank teller": ["bank cashier", "banking associate", "personal banker", "branch associate",
                    "customer service representative", "cashier"],
    "teller": ["bank teller", "bank cashier", "banking associate", "personal banker", "branch associate", "cashier"],
    "personal banker": ["banking associate", "bank teller", "relationship banker", "banking advisor",
                        "branch associate"],
    "banking advisor": ["personal banker", "bank teller", "banking associate", "relationship banker"],
    "financial advisor": ["financial adviser", "financial planner", "wealth advisor", "wealth manager", "paraplanner",
                          "investment advisor"],
    "financial adviser": ["financial advisor", "financial planner", "wealth adviser", "wealth manager", "paraplanner",
                          "mortgage adviser"],
    "paraplanner": ["financial planner", "financial adviser", "financial advisor", "investment administrator"],
    "mortgage advisor": ["mortgage adviser", "loan officer", "mortgage broker", "mortgage consultant",
                         "financial adviser"],
    "loan officer": ["mortgage advisor", "mortgage adviser", "loan processor", "lending officer", "credit analyst",
                     "underwriting associate"],
    "insurance agent": ["insurance advisor", "insurance adviser", "insurance broker", "insurance sales",
                        "insurance specialist"],
    "claims handler": ["claims adjuster", "claims assessor", "claims specialist", "claims analyst", "claims agent",
                       "claims examiner", "claims advisor"],
    "claims adjuster": ["claims handler", "claims examiner", "claims specialist", "claims assessor", "claims analyst",
                        "insurance adjuster"],
    "underwriter": ["underwriting assistant", "underwriting associate", "underwriting analyst", "credit analyst",
                    "risk analyst"],
    "credit analyst": ["credit risk", "underwriting associate", "risk analyst", "credit associate"],
    "risk analyst": ["risk associate", "risk specialist", "compliance analyst", "fraud analyst", "credit analyst"],
    "compliance analyst": ["compliance officer", "compliance associate", "compliance specialist", "aml analyst",
                           "kyc analyst", "risk analyst", "regulatory analyst"],
    "compliance officer": ["compliance analyst", "compliance associate", "compliance specialist", "compliance manager",
                           "aml analyst", "risk analyst"],
    "kyc analyst": ["aml analyst", "financial crime", "compliance analyst", "onboarding analyst",
                    "transaction monitoring", "due diligence analyst"],
    "aml analyst": ["kyc analyst", "financial crime", "transaction monitoring", "compliance analyst", "fraud analyst"],
    "fraud analyst": ["fraud specialist", "fraud operations", "risk analyst", "aml analyst", "financial crime",
                      "fraud investigator"],
    # --- HR and recruiting ---
    "hr assistant": ["hr coordinator", "people coordinator", "recruitment coordinator", "talent coordinator",
                     "hr administrator", "people operations", "hr associate"],
    "hr coordinator": ["people coordinator", "hr assistant", "recruitment coordinator", "hr administrator",
                       "people operations", "recruiting coordinator"],
    "hr administrator": ["hr assistant", "hr coordinator", "people administrator", "people operations", "hr associate",
                         "recruitment administrator"],
    "hr generalist": ["hr advisor", "hr partner", "people partner", "people operations generalist", "hr manager",
                      "people operations", "hr coordinator"],
    "hr advisor": ["hr adviser", "hr generalist", "hr partner", "people partner", "hr officer", "people advisor",
                   "employee relations"],
    "hr adviser": ["hr advisor", "hr generalist", "hr partner", "people partner", "hr officer", "people advisor",
                   "employee relations"],
    "hr manager": ["hr partner", "people partner", "hr generalist", "people operations"],
    "hr business partner": ["people partner", "hr manager", "hr generalist", "employee relations"],
    "people partner": ["hr partner", "hr generalist", "hr manager", "people operations"],
    "recruiter": ["talent acquisition", "talent partner", "recruitment consultant", "talent sourcer",
                  "recruiting coordinator", "recruitment coordinator", "resourcer"],
    "recruitment consultant": ["recruiter", "talent acquisition", "resourcer", "recruitment resourcer",
                               "recruitment coordinator", "talent sourcer", "talent partner"],
    "talent acquisition": ["recruiter", "talent partner", "recruitment consultant", "talent sourcer",
                           "recruiting coordinator"],
    "talent acquisition specialist": ["talent acquisition", "recruiter", "talent partner", "talent sourcer",
                                      "recruitment consultant", "recruiting coordinator"],
    "recruiting coordinator": ["recruitment coordinator", "recruiting assistant", "talent coordinator",
                               "interview coordinator", "hr coordinator", "recruitment administrator"],
    "recruitment coordinator": ["recruiting coordinator", "recruitment administrator", "talent coordinator",
                                "interview coordinator", "hr coordinator", "resourcer"],
    "recruitment administrator": ["recruitment coordinator", "recruiting coordinator", "resourcer", "hr administrator",
                                  "talent coordinator"],
    "sourcer": ["resourcer", "recruiter", "recruiting coordinator", "talent acquisition"],
    "training coordinator": ["learning and development", "learning coordinator", "training administrator",
                             "hr coordinator", "enablement coordinator"],
    "corporate trainer": ["training specialist", "learning and development", "facilitator", "training coordinator",
                          "instructional designer", "enablement specialist"],
    # --- marketing, comms and creative ---
    "marketing assistant": ["marketing associate", "marketing coordinator", "marketing executive",
                            "marketing administrator", "social media assistant", "communications assistant",
                            "content assistant"],
    "marketing coordinator": ["marketing associate", "marketing assistant", "marketing executive",
                              "marketing specialist", "campaign coordinator", "events coordinator",
                              "communications coordinator"],
    "marketing executive": ["marketing coordinator", "marketing associate", "marketing specialist",
                            "marketing assistant", "campaign executive", "marketing manager"],
    "marketing specialist": ["marketing associate", "marketing coordinator", "marketing executive",
                             "campaign specialist", "digital marketing", "marketing manager"],
    "marketing manager": ["brand manager", "campaign manager", "marketing specialist", "communications manager"],
    "digital marketing": ["performance marketing", "growth marketing", "paid media", "paid social",
                          "marketing executive", "social media"],
    "digital marketing executive": ["digital marketing", "performance marketing", "growth marketing",
                                    "marketing executive", "paid social", "seo executive"],
    "digital marketing specialist": ["digital marketing", "performance marketing", "growth marketing",
                                     "marketing specialist", "paid media", "seo specialist"],
    "digital marketing manager": ["digital marketing", "marketing manager", "seo manager"],
    "seo specialist": ["seo executive", "seo analyst", "content marketing", "digital marketing", "ppc specialist",
                       "performance marketing"],
    "social media manager": ["social media", "social media coordinator", "community manager", "content manager",
                             "content creator"],
    "social media coordinator": ["social media", "community manager", "content creator", "content coordinator",
                                 "marketing coordinator"],
    "social media executive": ["social media", "community manager", "content creator", "content executive",
                               "marketing executive"],
    "social media assistant": ["social media", "social media coordinator", "community assistant", "content creator",
                               "marketing assistant"],
    "content creator": ["content producer", "social media", "content writer", "content specialist", "content manager",
                        "video producer"],
    "content writer": ["copywriter", "content marketing", "content specialist", "content editor", "content creator",
                       "technical writer"],
    "copywriter": ["content writer", "content designer", "brand writer", "content marketing", "technical writer"],
    "communications manager": ["pr manager", "comms manager", "communications specialist", "marketing manager"],
    "communications officer": ["communications coordinator", "communications assistant", "comms officer",
                               "press officer", "communications specialist", "marketing officer"],
    "communications coordinator": ["communications officer", "communications assistant", "communications specialist",
                                   "marketing coordinator", "pr assistant"],
    "pr manager": ["communications manager", "press officer", "media relations", "pr executive", "comms manager"],
    "pr executive": ["public relations", "press officer", "communications officer", "media relations", "pr assistant"],
    "public relations": ["communications manager", "press officer", "media relations", "pr manager", "pr executive"],
    "event planner": ["event coordinator", "events manager", "wedding planner", "event producer",
                      "conference coordinator", "meeting planner"],
    "event coordinator": ["event planner", "events assistant", "events manager", "event producer",
                          "conference coordinator", "marketing coordinator"],
    "events manager": ["event producer", "event planner", "conference manager", "event coordinator",
                       "experiential marketing"],
    "brand manager": ["marketing manager", "brand strategist", "category manager"],
    "video editor": ["video producer", "videographer", "motion designer", "content producer"],
    "photographer": ["videographer", "photo editor", "content creator", "photography assistant", "retoucher"],
    "videographer": ["video producer", "video editor", "photographer", "camera operator", "content producer"],
    "journalist": ["news reporter", "correspondent", "news editor", "content writer", "copy editor"],
    "reporter": ["journalist", "correspondent", "news editor", "content writer", "copy editor"],
    "translator": ["interpreter", "localization specialist", "localisation specialist", "linguist",
                   "language specialist"],
    "interpreter": ["translator", "linguist", "language specialist", "localization specialist"],
    "librarian": ["library assistant", "library technician", "information specialist", "archivist"],
    "library assistant": ["librarian", "library technician", "archives assistant"],
    # --- legal ---
    "paralegal": ["legal assistant", "legal secretary", "legal administrator", "legal operations",
                  "litigation assistant", "legal analyst", "conveyancing assistant", "legal executive"],
    "legal assistant": ["paralegal", "legal secretary", "legal administrator", "legal executive", "legal operations",
                        "litigation assistant", "legal analyst"],
    "legal secretary": ["legal assistant", "paralegal", "legal administrator", "secretary"],
    "legal executive": ["paralegal", "solicitor", "conveyancer", "legal assistant", "litigation executive"],
    "lawyer": ["attorney", "solicitor", "counsel", "legal counsel", "barrister", "legal advisor"],
    "attorney": ["lawyer", "counsel", "legal counsel", "solicitor", "barrister"],
    "solicitor": ["lawyer", "legal counsel", "counsel", "attorney", "legal executive", "conveyancer"],
    "legal counsel": ["counsel", "lawyer", "attorney", "solicitor", "legal advisor"],
    "conveyancer": ["conveyancing assistant", "conveyancing executive", "property lawyer", "legal executive",
                    "paralegal"],
    "contract manager": ["contracts manager", "contract administrator", "contracts specialist", "contract analyst",
                         "legal operations", "commercial manager"],
    "contracts manager": ["contract manager", "contract administrator", "contracts specialist", "contract analyst",
                          "legal operations", "commercial manager"],
    # --- operations, projects and purchasing ---
    "operations manager": ["business operations", "strategy and operations", "operations specialist",
                           "general manager"],
    "operations coordinator": ["operations assistant", "operations associate", "operations specialist",
                               "project coordinator", "office coordinator", "logistics coordinator",
                               "business operations"],
    "operations assistant": ["operations coordinator", "operations associate", "admin assistant",
                             "operations specialist", "office assistant", "administrative assistant"],
    "operations associate": ["operations specialist", "operations analyst", "operations coordinator",
                             "business operations", "operations assistant"],
    "operations specialist": ["operations associate", "operations analyst", "operations coordinator",
                              "business operations"],
    "operations analyst": ["operations specialist", "business analyst", "operations associate", "business operations",
                           "strategy and operations"],
    "project coordinator": ["project manager", "operations coordinator", "programme coordinator", "program coordinator",
                            "project assistant", "project administrator", "pmo analyst"],
    "project manager": ["program manager", "programme manager", "project coordinator"],
    "program manager": ["programme manager", "project manager"],
    "programme manager": ["program manager", "project manager"],
    "program coordinator": ["programme coordinator", "project coordinator", "program assistant", "program associate",
                            "operations coordinator"],
    "programme coordinator": ["program coordinator", "project coordinator", "programme officer", "programme assistant",
                              "operations coordinator"],
    "business analyst": ["business systems analyst", "operations analyst", "process analyst", "product analyst",
                         "data analyst", "requirements analyst"],
    "procurement specialist": ["procurement analyst", "purchasing agent", "buyer", "procurement officer",
                               "sourcing specialist", "procurement associate", "purchasing assistant"],
    "buyer": ["purchasing agent", "procurement specialist", "buying assistant", "category manager",
              "sourcing specialist", "purchasing officer"],
    "purchasing agent": ["buyer", "procurement specialist", "purchasing assistant", "procurement officer",
                         "purchasing officer"],
    "purchasing assistant": ["buying assistant", "procurement assistant", "purchasing coordinator", "buyer",
                             "procurement coordinator"],
    "estimator": ["quantity surveyor", "cost consultant", "bid manager"],
    "quantity surveyor": ["estimator", "cost consultant", "cost manager"],
    # --- animals, land and travel ---
    "dog walker": ["pet sitter", "dog sitter", "kennel assistant", "animal care", "dog groomer"],
    "dog groomer": ["pet groomer", "grooming assistant", "kennel assistant", "animal care"],
    "kennel assistant": ["animal care", "kennel hand", "veterinary assistant", "dog walker"],
    "animal care assistant": ["kennel assistant", "animal care", "veterinary assistant", "zookeeper", "dog walker"],
    "farm worker": ["farmhand", "farm hand", "agricultural worker", "farm assistant", "stockperson"],
    "flight attendant": ["cabin crew", "air hostess", "air steward", "guest services"],
    "cabin crew": ["flight attendant", "air steward", "air hostess", "guest services"],
    # --- tech, data and design (first-round families) ---
    "frontend developer": ["frontend engineer", "web developer", "software engineer"],
    "front end developer": ["frontend engineer", "web developer", "software engineer"],
    "backend developer": ["backend engineer", "software engineer"],
    "full stack developer": ["full stack engineer", "software engineer"],
    "software developer": ["software engineer"],
    "web developer": ["frontend developer", "software engineer"],
    "bi analyst": ["business intelligence analyst", "data analyst"],
    "data analyst": ["reporting analyst", "insight analyst", "bi analyst"],
    "graphic designer": ["brand designer", "visual designer", "marketing designer", "digital designer"],
    "ux designer": ["product designer", "ui designer", "ux ui designer"],
    "ui designer": ["ux ui designer", "product designer", "visual designer"],
    "product designer": ["ux designer", "ui designer"],
    "ux researcher": ["user researcher", "design researcher"],
}


# School subjects: a 'physics teacher' ad is often 'Teacher of Science'; with no subject jobs, any teacher job in the
# same schools is the next best (said in the note), never 'no jobs' while teachers are hired down the road
_SCIENCES = ("physics", "chemistry", "biology", "science")
_SUBJECT_FAMILY = {"maths": ["teacher of mathematics", "mathematics teacher"],
                   "math": ["teacher of mathematics", "mathematics teacher"],
                   "english": ["teacher of english"], "computing": ["computer science teacher", "teacher of computing"],
                   "history": ["teacher of history", "humanities teacher"],
                   "geography": ["teacher of geography", "humanities teacher"],
                   "music": ["teacher of music"], "art": ["teacher of art", "art and design teacher"],
                   "drama": ["teacher of drama"], "french": ["mfl teacher", "languages teacher"],
                   "spanish": ["mfl teacher", "languages teacher"], "german": ["mfl teacher", "languages teacher"]}
for _subj in _SCIENCES + tuple(_SUBJECT_FAMILY):
    _fam = ["teacher of science", "science teacher"] if _subj in _SCIENCES else list(_SUBJECT_FAMILY[_subj])
    _ROLE_FAMILY.setdefault(f"{_subj} teacher", [f for f in _fam if f != f"{_subj} teacher"] + ["teacher"])
    _ROLE_FAMILY.setdefault(f"{_subj} tutor", [f"{'science' if _subj in _SCIENCES else _subj} tutor", "tutor"])


_SOFT_QUALIFIERS = {"experienced", "qualified", "registered", "newly", "part", "time", "full", "temporary", "temp",
                    "permanent", "bank", "relief", "locum", "freelance", "contract", "remote", "hybrid", "trainee",
                    "paediatric", "community", "general", "mid", "level", "entry", "chartered", "secondary", "primary"}


def _broader_roles(role: str) -> list:
    """Fallback roles in the same job family; never a generic head noun on its own."""
    words = re.findall(r"[a-z&]+", (role or "").lower())
    out = list(_ROLE_FAMILY.get(" ".join(words), []))
    for i in range(1, len(words) - 1):  # drop leading level words: "junior data analyst" -> "data analyst"
        if words[i - 1] not in _LEVEL_WORDS and words[i - 1] not in _SOFT_QUALIFIERS:
            break  # 'social media manager' is never 'media manager': a field word changes the job
        tail = " ".join(words[i:])
        out += [tail] + _ROLE_FAMILY.get(tail, [])
    other_kind = set(matcher._OTHER_KIND.get(words[-1], set())) if words else set()
    # a role with its own family lists its head noun there when that is the same job ('registered nurse' -> 'nurse');
    # otherwise the bare head is another job: 'kitchen porter' is not any 'porter', 'yoga teacher' not a school teacher
    if " ".join(words) in _ROLE_FAMILY:
        return list(dict.fromkeys(out))
    if len(words) > 1 and len(words[-1]) > 3 and words[-1] not in _GENERIC_HEADS and not (other_kind & set(words)):
        # "Mental health nurse" -> "nurse", "Primary teacher" -> "teacher"; never "Nursery nurse" -> "nurse"
        # (a different job with a different registration)
        out.append(words[-1])
    return list(dict.fromkeys(out))


def _absorb_live_sources(role: str, city: str, country: str) -> None:
    """A health/care search in a UK town: ask NHS Jobs live (cached 20 min) and keep its results in the index, so the
    city check below sees local NHS jobs even in towns the background pull doesn't cover (Nottingham, Exeter...)."""
    if not (sources.network_enabled() and city and "NHS Jobs" in sources.LIVE_SOURCES):
        return
    if _place_country(country or city) != "united kingdom":
        return
    try:
        import sources_uk
    except ImportError:
        return
    if not sources_uk.is_health_role(role):
        return
    if sources_uk.absorb_nhs_live(role, city) and getattr(_REQUEST, "hits", None) is not None:
        _REQUEST.hits = {}  # the index changed: searches made earlier in this message are out of date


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
                return [j for j in _index_hits(r, rloc) if places.remote_open_to(j.get("location", ""), target or None)]
            if not request.get("related_tap") and not _strong_hits(remote_hits(role), prof, role, rloc):
                for broader in _broader_roles(role):
                    if _strong_hits(remote_hits(broader), prof, broader, rloc):
                        if _parent_role(role, broader):  # the same profession: shown, labelled (see _as_parent)
                            role, rnote = broader, (f"No strong remote {request['role']} matches right now, so here "
                                                    f"are remote {broader} jobs.")
                            break
                        # a related role is never shown unasked: an honest 'none' with a one-tap offer
                        return _related_offer(
                            sender, state, request, broader, what=f"remote **{_lc(role)}** jobs",
                            none_word="strong" if remote_hits(role) else "live", cv_text=cv_text,
                            keep={"location": rloc, "remote_for": target or "", "city": home_city or "",
                                  "country": home_country or ""})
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
            inferred = _place_country(loc)  # a listed city, or a UK town I have coordinates for
            city, country = loc, (places.country_display(inferred) if inferred else "")
    _absorb_live_sources(request["role"], city or "", country or "")
    local = _localize(request["role"], city or "", country or "", profile=request)
    if local is None and sources.index_stats()[0] == 0:
        local = (request["role"], city or country, "")  # index not loaded yet: let the live search report why
    if local is None and city and not country and _uk_namesake(city):
        # a town several countries share, unpinned ('Richmond'), with no job in any of them: the UK one's
        # surroundings, then the UK (most users are in the UK), never the whole US
        country = "the UK"
        local = _localize(request["role"], city, country, profile=request)
    if local is None:
        label = f"{city} or anywhere else in {places.country_display(country)}" if city and country else None
        state["city"], state["country"] = city or "", country or ""
        _keep_cv(state, state, cv_text)
        return _intake_none(sender, state, {"role": request["role"], "level": request.get("level")}, city or country,
                            label)
    role, location, place_note = local[:3]
    near = getattr(local, "near", None)
    if str(role).lower() != str(request["role"]).lower() and not request.get("related_tap") \
            and not _parent_role(request["role"], role) and matcher.adzuna_configured():
        # the index has no exact match, but a keyed live feed (Adzuna) might: search the user's own role there
        role, location, place_note, near = request["role"], city or country or location, "", None
    if str(role).lower() != str(request["role"]).lower() and not request.get("related_tap") \
            and not _parent_role(request["role"], role):
        # a related role is never shown unasked (a parent role with the same head noun is the same profession). The user's own role further out (nearby towns, the whole country)
        # comes first, with the related role one tap away; with nothing exact anywhere, an honest 'none' + the offer
        wider = None
        if city and country:
            wider = _localize_ring(request["role"], city, country, {**request, "exact_only": True})
        if wider and (wider[1] != city or wider[3]):
            request = {**request, "related_offer": role}
            role, location, place_note, near = wider
        else:
            shown = places.country_display(country) if places.is_country(country) else country
            where = city or shown or location
            return _related_offer(sender, state, request, role,
                                  what=f"**{_lc(request['role'])}** jobs in **{where}**",
                                  none_word="strong" if re.match(r"No strong\b", place_note or "") else "live",
                                  cv_text=cv_text,
                                  keep={"location": city or country, "city": city or "", "country": country or ""})
    request = {**request, "role": role, "user_role": request.get("user_role") or request["role"],
               "location": location, "strict_place": location, "near_city": near,
               "strict_country": country or None, "home_city": city or "", "home_country": country or ""}
    search_note = " ".join(n for n in (note, place_note) if n)
    if near:  # nothing good nearby after all (too old, filtered): the whole country, with its own note
        shown = places.country_display(country) if places.is_country(country) else country
        what = (f"so here's all of {shown}. Check each job's location." if role == request["user_role"] else
                f"so these are the closest match: {role} jobs in {shown}.")
        request.update({"near_or_wide": True, "near_note": search_note})
        search_note = " ".join(n for n in (note, f"No live {_lc(request['user_role'])} jobs in {city} right now, {what}")
                               if n)
    reply = _search_reply(sender, request, state, cv_text=cv_text, note=search_note)
    st = _get_state(sender)
    if city and country and location == city and st.get("no_results") and not st.get("ranked"):
        # the city's index hits were all filtered out (too old, another 'London'): try the whole country, say so
        shown = places.country_display(country) if places.is_country(country) else country
        wide_note = f"No live {_lc(request['user_role'])} jobs in {city} right now, so here's all of {shown}. Check each job's location."
        near_note = (f"No live {_lc(request['user_role'])} jobs in {city} right now, so here are jobs within "
                     f"{NEAR_MILES} miles: {{towns}}.")
        # one country search: the towns within NEAR_MILES if any good match is there, else the whole country
        wider = {**request, "location": country, "strict_place": country,
                 "near_city": city if _near_cities(city, country) else None,
                 "near_or_wide": True, "near_note": " ".join(n for n in (note, near_note) if n)}
        wide = _search_reply(sender, wider, state, cv_text=cv_text, note=" ".join(n for n in (note, wide_note) if n))
        if _get_state(sender).get("ranked") or _get_state(sender).get("no_strong"):
            return wide
        st = _get_state(sender)
        st["location"] = city
        _set_state(sender, st)
        return _no_live_reply(st, where_label=f"{city} or anywhere else in {shown}")
    return reply


def _related_offer(sender: str, state: dict, request: dict, related: str, *, what: str, none_word: str = "live",
                   cv_text: str = "", keep: dict | None = None) -> dict:
    """Nothing live for the user's own role here: say so plainly and offer the closest related role as one tap
    (never shown unasked)."""
    for k in ("ranked", "all_hidden", "seen", "search_role", "ranked_all", "note", "page", "page_start", "weak",
              "weak_seen", "no_strong", "sponsors_only", "near", "remote_wanted", "related_shown"):
        state.pop(k, None)
    state.update({"role": request["role"], "level": request.get("level"), "skills": list(request.get("skills") or []),
                  "no_results": True, "related_offer": related, **(keep or {})})
    _keep_cv(state, state, cv_text)
    _set_state(sender, state)
    text = (f"No {none_word} {what} right now, and I won't pad your results with other jobs. The closest related job "
            f"with live ads is **{_lc(related)}**: tap below to see those, each marked *Related role*.")
    return _reply("Job Elf · No live matches", text, [], status="no_results", narration=text,
                  metadata=quick_actions_card("What next?", _action_buttons(state, "none")))


def _related_tap(sender: str, state: dict, related: str) -> dict:
    """'Show {related} jobs (closest)': those jobs, each labelled 'Related role' and capped under 70% fit. Only the
    role this user was offered is accepted, and the user's own job stays saved even when the tap finds nothing."""
    offered = str(state.get("related_offer") or "")
    if not offered or related.strip().lower() != offered.lower():
        return _keep_reply(state)  # an old or forged button: nothing searched, nothing changed
    user_role = state["role"]
    loc = str(state.get("location") or "")
    req = {"role": offered, "user_role": user_role, "level": state.get("level"),
           "skills": list(state.get("skills") or []), "years": None, "related_tap": True}
    city, country = state.get("city") or "", state.get("country") or ""
    if places.is_remote(loc):
        reply = _place_search(sender, {**req, "location": loc}, state, cv_text=state.get("cv", ""))
    elif city or country:
        req["location"] = city or country
        reply = _place_search(sender, req, state, cv_text=state.get("cv", ""), city=city, country=country)
    else:
        reply = _place_search(sender, {**req, "location": loc}, state, cv_text=state.get("cv", ""))
    st = _get_state(sender)
    if st.get("role") != user_role:  # nothing found for the related role: the user's own job is still theirs
        st.update({"role": user_role, "related_offer": offered})
        st.pop("intake", None)
        _set_state(sender, st)
    return reply


def _cv_reply(sender: str, state: dict, text: str, known: dict | None = None) -> dict:
    """A pasted CV. Only its extracted skills/level/title are used, never the raw text in a job search.
    - after a search: same role and the place the user chose, re-ranked with the CV's skills;
    - no search yet: the title comes from the CV header (not the person's name), then we ask where."""
    profile = _save_cv(state, text)
    if not _looks_like_cv(text):  # a short 'about me': its typed skills count too ('Latte art, cash handling')
        profile["skills"] = list(dict.fromkeys(list(profile["skills"]) + list(parse_request(text).get("skills") or [])))
        state["cv_skills"] = profile["skills"]
    cv_role = re.sub(r"^(?:experienced|skilled|qualified)\s+", "", str(profile["role"] or ""), flags=re.I) or None
    if not state.get("role"):
        answered = dict(known or {})  # what they already told me wins over the CV
        cv_role = answered.get("role") or cv_role
        known = {"cv": state["cv"], "skills": list(profile["skills"])}
        if cv_role:
            known.update({"sector": "", "role": cv_role})
        if profile["level"]:
            known["level"] = profile["level"]
        known.update(answered)
        place = profile.get("place") or (_resolve_place(profile["location"]) if profile["location"] else None)
        if place and place.get("city"):
            # 'Got your CV: junior data analyst in London. Search there?' -> one tap to jobs
            lvl = {"entry": "entry-level ", "junior": "junior ", "mid": "mid-level ", "senior": "senior "}.get(
                known.get("level") or "", "")
            known.update({"country": place["country"] or _city_country(place["city"]), "_cv_city": place["city"]})
            what = f"**{lvl}{_lc(cv_role)}**" if cv_role else "your CV"
            prefix = f"📝 Thanks, I've saved your CV: {what} in **{place['city']}**. Search there? "
            state["intake"] = {k: v for k, v in known.items() if v is not None}
            state["intake"]["cv"] = state["cv"]
            _set_state(sender, state)
            return _cv_city_question(state["intake"], prefix, place["city"])
        got = f"Thanks, I've saved your CV" + (f": you look like a **{_lc(cv_role)}**" if cv_role else "") + ". "
        return _intake_start(sender, state, known, "📝 " + got)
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


DIFFERENT_JOB = "Different job"


def _cv_city_question(it: dict, prefix: str, city: str) -> dict:
    """CV pasted first: 'Search there?' [📍 Yes, London] [🏠 Remote] [🌍 Somewhere else]."""
    _intake_tag("city", it)
    meta = question_card(f"Search in {city}?", "Tap one, or type another city.",
                         [f"Yes, {city}", "Remote", "Somewhere else"] + ([DIFFERENT_JOB] if it.get("role") else []),
                         {f"Yes, {city}": "📍", "Remote": "🏠", "Somewhere else": "🌍", DIFFERENT_JOB: "🔁"}, step="city", prefix=prefix,
                         values={f"Yes, {city}": city})
    return _reply("Job Elf · Search there?", prefix + "\n\n" + "Tap one, or type another city.", [],
                  metadata=meta, narration=prefix)


def _intake_none(sender: str, state: dict, it: dict, where: str, label: str | None = None) -> dict:
    """Nothing live in the chosen place: say so honestly, keep the answers, offer next steps."""
    state.pop("intake", None)
    state.pop("edit_from", None)
    for k in ("ranked", "all_hidden", "seen", "no_strong", "sponsors_only", "search_role", "ranked_all", "note", "page",
              "page_start", "weak", "weak_seen"):
        state.pop(k, None)
    state["role"], state["location"], state["no_results"] = it.get("role"), where, True
    if "level" in it:
        state["level"] = it.get("level")
    _set_state(sender, state)
    if label is None and where and places.is_country(where):
        label = re.sub(r"^the\s+", "the ", places.country_display(where))
    return _no_live_reply(state, where_label=label)


def _intake_known_from(request: dict, state: dict) -> dict:
    """Pre-fill intake from a one-liner so we only ask what's missing."""
    known: dict = {"role": request.get("role"), "skills": list(request.get("skills") or [])}
    if request.get("role"):
        known["sector"] = ""
    if request.get("location"):
        known["country"], known["city"] = request["location"], ""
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


def _carry_sponsors(sender: str, had_sponsors: bool, reply: dict) -> dict:
    """A user who turned on 'Visa sponsors only' keeps it when they change the city, level or skills; outside the UK
    (where the register doesn't apply) they're told it was switched off."""
    if not had_sponsors:
        return reply
    st = _get_state(sender)
    if not st.get("ranked"):
        return reply
    if visa.is_loaded() and visa.search_is_uk(st.get("location") or "") and not _anywhere(st):
        return _sponsors_reply(sender, st)
    msg = "Visa sponsors filter is off: my sponsor list covers UK jobs only."
    reply["narration"] = f"{msg} {reply.get('narration') or ''}".strip()
    reply["text"] = f"_{msg}_\n\n{reply.get('text') or ''}"
    return reply


def _refine_reply(sender: str, state: dict, *, level: str | None = None, skills: list | None = None,
                  role: str | None = None, note: str = "") -> dict:
    """Re-run the last search with a new level, extra skills or a related role; the place the user chose stays
    (and so does the visa sponsors filter)."""
    had = bool(state.get("sponsors_only"))
    return _carry_sponsors(sender, had, _refine_search(sender, state, level=level, skills=skills, role=role, note=note))


def _refine_search(sender: str, state: dict, *, level: str | None = None, skills: list | None = None,
                   role: str | None = None, note: str = "") -> dict:
    request = {"role": role or state["role"], "location": state.get("location"),
               "level": level or state.get("level"),
               "skills": list(dict.fromkeys(list(state.get("skills") or []) + list(skills or [])))[:8], "years": None}
    city, country = state.get("city"), state.get("country")
    if not (city or country):
        city = country = None
    if city and places.is_remote(city):
        city = ""
    if not request["location"] and (city or country):
        request["location"] = city or country
    return _place_search(sender, request, state, cv_text=state.get("cv", ""), city=city, country=country, note=note)


def _smalltalk_reply(state: dict, text: str) -> dict:
    """Thanks / chit-chat once a search exists: a short on-brand reply that keeps the results and buttons."""
    role = state.get("role")
    if _is_thanks(text):
        lead = "Anytime! Want to look for more? 🧝 " + (f"Your **{role}** search is still here." if role else "")
    else:
        lead = OFF_TOPIC + (f"Your **{role}** search is still here." if role else "")
    actions = ["Type a level (*junior*), skills (*Tableau and Excel*), or another city (*in Leeds*)."]
    return _reply("Job Elf · Still here when you need me", lead, actions, metadata=_state_card(state), narration=lead)


# Everyday words that are never typos for a job title or a place ('much' is not 'Munich', 'research' is a skill).
_COMMON_WORDS = set("""much thanks thank please looking openings opening research researching working hybrid skills
skill know knows experience entry level years roles positions vacancies hiring need needs want find help about also some
them their there where which what when would could should like love have been good great nice sure okay every anywhere
somewhere else other another maybe start again more show next back cool best team lead work jobs sponsor sponsorship
visa visas graduate international student people contact events meetups asap urgently really interested currently
based open fine right today week month year time part full stuff things something anything""".split())


def _swapped_letters(word: str, vocab) -> list[str]:
    """'ttuor' -> 'tutor', 'recriuter' -> 'recruiter': same letters, one pair of neighbours swapped."""
    for i in range(len(word) - 1):
        cand = word[:i] + word[i + 1] + word[i] + word[i + 2:]
        if cand != word and cand in vocab:
            return [cand]
    return []


_TYPO_MAX_CHARS = 300   # longer text is a paste (ad, CV), not a one-liner with typos
_TYPO_MAX_WORDS = 40
_TYPO_MAX_FIXES = 8     # unknown words checked per message
_TYPO_VOCAB: list = []


# Real words one letter away from a job word: never 'fix' them ('Nursery nurse' is a childcare job, not 'nurse nurse')
_REAL_WORDS = {"nursery", "nurseries", "nursing", "teaching", "caring", "cleaning", "driving", "cooking", "baking",
               "school", "schools", "primary", "secondary", "infant", "early", "years", "children", "childcare",
               "hospital", "kitchen", "store", "shop", "night", "nights", "days", "weekend", "weekends", "evening",
               "evenings", "shifts", "band", "trust", "dental", "veterinary", "packer", "picker", "door", "porter",
               "carer", "carers", "barista", "baristas", "waiter", "waitress", "steward", "housekeeper", "leaver",
               "leavers", "network", "networking", "weekend", "career", "careers",  # 'Career change' is never 'carer'
               # school subjects: 'physics teacher' is never 'physicist teacher'
               "physics", "chemistry", "biology", "geography", "history", "maths", "math", "mathematics", "english",
               "science", "sciences", "music", "drama", "economics", "psychology", "sociology", "french", "spanish",
               "german", "computing", "religious", "philosophy", "politics", "physical", "education", "latin",
               "statistics", "geology", "ecology", "engineering", "accounting", "nutrition", "dance", "media",
               # everyday words near a job word: 'underwater welder', 'I worked in retail', 'less physical'
               "underwater", "worked", "working", "workers", "hurt", "less", "office", "offices", "studying",
               "degree", "finished", "finishing", "summer", "winter", "really", "into", "something", "lifeguard"}


# 'chief of staff', 'chief executive' are real; a lone 'chief' or 'sous chief' still means chef
_CHIEF_OF_RE = re.compile(r"\bchief\s+(?!jobs?\b|roles?\b|work\b|in\b|at\b|near\b|for\b|or\b|and\b)\w+", re.I)


def _job_title_words() -> set:
    """Real words from live job titles (data/job_words.txt): 'law' is never 'lawn', 'freelance' never 'France'."""
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "job_words.txt"), encoding="utf-8") as fh:
            lines = fh.read().splitlines()
    except OSError:
        return set()
    return {w for ln in lines if not ln.startswith("#") for w in ln.split()}


def _typo_vocab() -> tuple:
    """(job words, the same sorted, every word never to 'fix'), built once."""
    if not _TYPO_VOCAB:
        from matcher import _JOB_NOUNS, _ROLE_STOPWORDS

        vocab = set(_JOB_NOUNS)
        for roles in list(SECTOR_ROLES.values()) + [[k] + v for k, v in _ROLE_FAMILY.items()]:
            for r in roles:
                vocab.update(w for w in re.findall(r"[a-z]+", r.lower()) if len(w) > 3)
        known = vocab | set(_ROLE_STOPWORDS) | set(_LEVEL_WORDS) | set(SKILL_VOCAB) | places.known_place_names() \
            | {"with", "and", "near", "around", "from", "only", "jobs", "senior", "junior", "remote"} \
            | _REAL_WORDS | _job_title_words()
        _TYPO_VOCAB[:] = [vocab, sorted(vocab), known]
    return tuple(_TYPO_VOCAB)


def _one_letter_missing(word: str, vocab) -> list[str]:
    """'dta' -> 'data': one letter left out (never the first one)."""
    for i in range(1, len(word) + 1):
        for ch in "abcdefghijklmnopqrstuvwxyz":
            cand = word[:i] + ch + word[i:]
            if cand in vocab:
                return [cand]
    return []


def _one_letter_off(word: str, vocab) -> list[str]:
    """'nurce' -> 'nurse': same length (5+ letters), same first letter, exactly one letter different."""
    if len(word) < 5:
        return []
    for cand in vocab:
        if len(cand) == len(word) and cand[0] == word[0] and sum(a != b for a, b in zip(cand, word)) == 1:
            return [cand]
    return []


def _real_place_word(word: str) -> bool:
    """A word the gazetteer knows by this very name as a country, state/province or city of 100k+ people
    ('Londn' is only another spelling of London there, so it is still a typo)."""
    import geo

    w = places.fold(word).strip()
    return any(places.fold(c.get("name") or "") == w and (c.get("kind") in ("country", "admin1") or (
        c.get("kind") == "city" and (c.get("pop") or 0) >= 100000)) for c in geo.parse_place(word).get("candidates") or [])


def _typo_fixed(text: str) -> tuple[str, list[tuple[str, str]]]:
    """Fix one-liner typos against known job words and places: 'data analist jobs in manchster' ->
    'data analyst jobs in Manchester'. Known words (skills, places, stop words) are never touched."""
    import difflib

    if len(text) > _TYPO_MAX_CHARS or len(text.split()) > _TYPO_MAX_WORDS:
        return text, []  # a pasted ad or CV is not a one-line search: never spell-check thousands of words
    vocab, vocab_sorted, known = _typo_vocab()
    fixes, out = [], text
    place_words = set(places.fold(str(matcher._find_location(text) or "")).split())  # 'Los' in 'Los Angeles'
    words = [w for w in dict.fromkeys(re.findall(r"[A-Za-z]{3,}", text))
             if not (w.lower() in known or places.fold(w.lower()) in known or w.lower() in _COMMON_WORDS
                     or places.fold(w) in place_words)]
    for w in words[:_TYPO_MAX_FIXES]:
        low = w.lower()
        if low == "chief" and _CHIEF_OF_RE.search(text):
            continue
        swapped = _swapped_letters(low, _COMMON_WORDS)
        if swapped:  # 'jbos' -> 'jobs': a common word, fixed quietly (never saved as a skill)
            out = re.sub(rf"\b{re.escape(w)}\b", swapped[0], out)
            continue
        if len(low) >= 5 and low.endswith(("ed", "ly")):
            continue  # 'worked', 'friendly': a real English form, never a misspelt job noun
        if len(low) == 3:  # 'dta' -> 'data': a short word only ever gets its one missing letter back
            hit = _one_letter_missing(low, vocab)
        else:
            phon = low.replace("ph", "f").replace("f", "ph") if "f" in low else ""  # 'grafic' -> 'graphic'
            # a typo keeps its first letter: 'zookeeper' is a real job, never 'bookkeeper'
            hit = ([phon] if phon in vocab else []) or [c for c in difflib.get_close_matches(
                low, vocab_sorted, n=3, cutoff=0.82) if c[0] == low[0]][:1] or _swapped_letters(low, vocab) \
                or _one_letter_off(low, vocab_sorted)
        if not hit and len(low) == 3:
            continue
        if not hit and _real_place_word(w):
            continue  # 'Washington' (state), 'Saskatchewan': a real place, never a misspelt one
        new = hit[0] if hit else (_suggest_place(low) if len(low) >= 5 and low not in _COMMON_WORDS else None)
        if new and new.lower() != low:
            fixes.append((w, new))
            out = re.sub(rf"\b{re.escape(w)}\b", new, out)
    return out, fixes


# ---------- Jack-and-Jill-level conversation tools: why %, not for me, preferences, welcome back, check, prep ----------
def _profile_of(state: dict, sender: str = "") -> dict:
    """What I'm using to score jobs for this user: the live search, else what I remember."""
    mem = memory.prefs(sender) if sender else {}
    skills = list(state.get("skills") or state.get("cv_skills") or mem.get("skills") or mem.get("cv_skills") or [])
    return {"role": _shown_role(state) or mem.get("role"), "user_role": state.get("role"), "skills": skills[:8],
            "has_cv": bool(state.get("cv") or state.get("cv_skills") or mem.get("cv_skills")),
            "level": state.get("level") if state.get("role") else mem.get("level"),
            "location": state.get("location") if state.get("role") else mem.get("location")}


def _want_more_of(text: str) -> str | None:
    """A 'What do you want more of?' chip (or the same words typed) -> its label; '' for 'Skip'; None otherwise."""
    t = re.sub(r"^[^\w]+", "", str(text or "")).strip(" .!").lower()
    for label in WANT_MORE:
        if t == label.lower():
            return label
    return None


def _want_sort(jobs: list, want: str | None) -> list:
    """Lightly favour jobs that offer what the user wants more of (+3 for ordering only: the fit % shown is never
    changed), and say so in the why line."""
    if not want or want not in WANT_MORE or not jobs:
        return jobs
    floor = pay_median(jobs)
    out = []
    for j in jobs:
        if want_more_hit(j, want, floor):
            note = f"Offers {WANT_MORE_WORDS[want]}"
            why = str(j.get("why") or "")
            j = {**j, "want_hit": True, "why": why if note in why else (f"{why} · {note}" if why else note)}
        out.append(j)
    return sorted(out, key=lambda j: -((_job_fit(j) or 0) + (3 if j.get("want_hit") else 0)))


_NFM_REASONS = ["Too senior", "Too junior", "Wrong place", "Not my field", "Pay too low", "Seen it already"]
# Reasons that can be typed but have no chip: 'I don't want to work weekends', 'it just isn't for me'
_NFM_EXTRA = ["Wrong hours", "Something else"]
_NFM_ALL = _NFM_REASONS + _NFM_EXTRA
_NFM_SAID = {"Too senior": "fewer senior roles", "Too junior": "fewer junior roles",
             "Wrong place": "no more jobs in that place", "Not my field": "no more jobs like that one",
             "Pay too low": "only jobs that pay more (or don't say)", "Seen it already": "I've hidden that one",
             "Wrong hours": "I've hidden that one (check the hours on each ad: they're not always listed)",
             "Something else": "I've hidden that one"}
# Typed 'not for me' reasons in the user's own words ('too far away', 'wrong location', 'already applied').
# Order matters: pay before 'too junior' ('the pay is too low' is about money, never the level).
_NFM_TYPED = [
    ("Wrong place", re.compile(r"\b(?:too\s+far|far\s+away|(?:wrong|bad)\s+(?:place|location|area|city|town|county)|"
                               r"location|commute|distance|miles|not\s+(?:near|close|local)|travel)\b", re.I)),
    ("Pay too low", re.compile(r"\b(?:pay|paid|pays|salary|wage|wages|money|underpaid|too\s+cheap|"
                               r"not\s+enough\s+money)\b", re.I)),
    ("Wrong hours", re.compile(r"\b(?:weekends?|nights?|night\s+shifts?|shifts?|hours|rota|early\s+starts?|"
                               r"late\s+finish\w*|part[- ]?time|full[- ]?time|zero[- ]hours?|evenings?)\b", re.I)),
    ("Too senior", re.compile(r"\b(?:too\s+(?:senior|advanced|experienced|high(?:\s+level)?)|over\s+my\s+head|"
                              r"under-?qualified|not\s+(?:enough|qualified)|need(?:s)?\s+more\s+experience|"
                              r"more\s+experience\s+than|senior)\b", re.I)),
    ("Too junior", re.compile(r"\b(?:too\s+(?:junior|basic|easy|low\s+level|low-level)|over-?qualified|beneath\s+me|"
                              r"entry[- ]level|junior)\b", re.I)),
    ("Seen it already", re.compile(r"\b(?:seen|already\s+(?:applied|seen|saw)|applied\s+already|i\s+applied|"
                                   r"duplicate)\b", re.I)),
    ("Not my field", re.compile(r"\b(?:field|area\s+of\s+work|sector|industry|not\s+relevant|irrelevant|"
                                r"wrong\s+(?:job|role|type|kind|field)|different\s+(?:job|role|field)|not\s+my\s+"
                                r"(?:thing|type|kind|area|job)|not\s+what\s+i\s+(?:want|do))\b", re.I)),
]


def _nfm_reason_from(text: str) -> str | None:
    """A 'not for me' reason from typed text: an exact chip label first, then the user's own words."""
    low = re.sub(r"[^a-z ]", "", str(text or "").lower()).strip()
    exact = next((r for r in _NFM_ALL if r.lower() == low or (len(low) >= 6 and r.lower().startswith(low))), None)
    if exact or len(low.split()) > 12:
        return exact
    return next((r for r, rx in _NFM_TYPED if rx.search(text)), None)


# A typed 'not for me' about a numbered job: 'not for me 2, the pay is too low', 'hide 3, too far away',
# 'number 2 isn't for me, wrong field', 'job 1 is too senior for me', "I don't want job 3"
_NFM_SAY_RE = re.compile(
    r"\bnot\s+for\s+me\b|\b(?:isn'?t|is\s+not|wasn'?t|aren'?t)\s+(?:really\s+)?(?:for\s+me|my\s+thing|right)\b|"
    r"\bnot\s+interested\b|\b(?:don'?t|do\s+not)\s+(?:want|like|fancy)\b|^\s*(?:please\s+)?(?:hide|remove|drop|"
    r"skip|bin|get\s+rid\s+of)\b|\bno\s+(?:to|thanks\s+to)\b|\btoo\s+(?:senior|junior|far|basic|advanced|"
    r"experienced|low|high|much|little)\b|\b(?:pay|salary|wage)\s+(?:is|was|'s)\s+(?:too\s+low|rubbish|bad|poor|"
    r"terrible|awful|low|crap)\b|\bwrong\s+(?:field|place|area|location|job|role|type|kind|hours)\b|"
    r"\balready\s+(?:applied|seen)\b|\bover-?qualified\b|\bunder-?qualified\b|"
    # 'nah not number 1', 'not the second one'
    r"^\s*(?:(?:nah|no|nope|hmm)[\s,]+)?not\s+(?:job|number|no\.?|#|the\s+(?:first|second|third|last|top)\b|\d)", re.I)
# 'not for me 2 because...', '2 isn't for me', 'nah not number 1': the job number said up front
_NFM_LEAD_NUM_RE = re.compile(
    r"^\s*(?:(?:nah|no|nope|hmm)[\s,]+)?(?:(?:not\s+for\s+me|hide|not\s+interested(?:\s+in)?|remove|skip|not)\s*"
    r"(?:job\s*|number\s*|no\.?\s*|#\s*)?(?P<a>\d{1,2})\b|(?:job\s*|number\s*|no\.?\s*|#\s*)?(?P<b>\d{1,2})\s+"
    r"(?:isn'?t|is\s+not|wasn'?t|was\s+not|is\s+too|'?s\s+too|doesn'?t|is\s+wrong)\b)", re.I)


def _nfm_lead_num(text: str) -> int | None:
    m = _NFM_LEAD_NUM_RE.match(str(text or ""))
    return int(m.group("a") or m.group("b")) if m else None


# the words that only say 'not for me' and which job: what's left is the reason
_NFM_STRIP_RE = re.compile(
    r"\bnot\s+for\s+me\b|\b(?:isn'?t|is\s+not|wasn'?t|aren'?t)\s+(?:really\s+)?for\s+me\b|\bfor\s+me\b|"
    r"\bnot\s+interested(?:\s+in)?\b|\bi\s+(?:don'?t|do\s+not)\s+(?:want|like|fancy)\b|^\s*(?:please\s+)?(?:hide|"
    r"remove|drop|skip|bin|get\s+rid\s+of)\b|\b(?:because|cos|cause|coz|as|since)\b|"
    r"(?:#\s*|\b(?:job|number|no\.?|option|result|ad)\s*)\d{1,2}\b|\b(?:the\s+)?(?:first|second|third|1st|2nd|3rd|"
    r"last|top)(?:\s+(?:one|job|ad|result))?\b|^\s*\d{1,2}\b", re.I)


def _typed_nfm(state: dict, text: str):
    """(job number or 'last', reason or None) for a typed 'not for me' about one job on screen; None otherwise."""
    t = str(text or "").strip()
    if not state.get("page") or not t or len(t) > 200 or not _NFM_SAY_RE.search(t):
        return None
    said, ref = _job_ref(t)
    lead = _nfm_lead_num(t)
    if lead is not None:
        ref = lead  # 'not for me 2 because ...' / '2 isn't for me': the number said up front
    elif not said:
        return None
    if t.endswith("?") and not re.search(r"\bnot\s+for\s+me\b|\bisn'?t\s+for\s+me\b", t, re.I):
        return None  # 'is job 2 too far?' is a question about the job, never a dislike
    rest = _NFM_STRIP_RE.sub(" ", t)
    rest = re.sub(r"\b(?:it'?s|it\s+is|its|is|was|the|a|that|this|one|just|really|me)\b|[^\w\s']", " ", rest, flags=re.I)
    rest = " ".join(rest.split())
    reason = _nfm_reason_from(rest) if rest else None
    if reason is None and re.search(r"\btoo\s+(?:senior|advanced|experienced|high)\b", t, re.I):
        reason = "Too senior"
    return ref, reason


def _nfm_free_reason(text: str) -> bool:
    """A typed answer to 'What's wrong with it?' that names no known reason but is clearly an answer
    ('it's boring', 'just not for me'), never a new search or a command."""
    t = str(text or "").strip()
    if not t or len(t) > 160 or _URL_RE.search(t):
        return False
    req = parse_request(t)
    if req.get("location") or (req.get("role") and _looks_like_role(str(req.get("role")))):
        return False
    return bool(re.match(r"^\s*(?:it'?s|its|it\s+is|it\s+was|the|because|cos|too|they|i\s+(?:don'?t|do\s+not|can'?t|"
                         r"cannot|wouldn'?t|won'?t|need|want|prefer|hate|dislike)|not|no|nah|wrong|just|boring|meh|"
                         r"don'?t|can'?t|doesn'?t|looks?|sounds?|seems?)\b", t, re.I))


_LEVEL_WORD_RE = re.compile(r"\b(?:senior|sr|snr|lead|principal|head|staff|director|vp|chief|junior|jr|graduate|grad|"
                            r"entry|level|trainee|intern|internship|apprentice|ii|iii|iv|i|mid|midweight)\b", re.I)
_FIELD_STOP = {"and", "the", "with", "for", "of", "in", "at", "to", "a", "an", "remote", "hybrid", "contract",
               "permanent", "full", "time", "part", "temporary", "temp", "fixed", "term", "months", "month", "uk",
               "london", "team", "role", "job", "new", "based"}


def _dislike_rule(d: dict, role: str, where: str) -> Callable[[dict], bool]:
    """A 'Not for me' answer -> a test that returns True for jobs to hide (only rules that make sense for the
    current search: 'Wrong place: Manchester' never hides a Manchester search's own jobs)."""
    from matcher import _JUNIOR_TITLE_RE, _level_title, company_stem
    reason, title = d.get("reason"), str(d.get("title") or "")
    same = (company_stem(d.get("company") or ""), re.sub(r"\W+", " ", title.lower()).strip())
    role_low = str(role or "").lower()

    def is_same(j: dict) -> bool:
        return (j.get("id") and j.get("id") == d.get("id")) or \
            (company_stem(j.get("company") or ""), re.sub(r"\W+", " ", str(j.get("title") or "").lower()).strip()) == same

    extra = None
    if d.get("narrow"):
        reason = None  # only that job: its broader rule would have hidden every match
    if reason == "Too senior":
        rx = re.compile(r"\b(?:senior|sr|snr|lead|principal|head|staff|director|vp|chief|manager)\b", re.I)
        # 'Staff Nurse' / 'Kitchen Staff' are not senior titles ('staff' there means crew): the level reading only
        from matcher import _SENIOR_BAND_RE  # 'Charge Nurse', 'Band 6', 'Ward Sister' are senior posts too

        def extra(j: dict) -> bool:
            t = _level_title(str(j.get("title") or ""))
            return any(w.lower() not in role_low for w in rx.findall(t) + _SENIOR_BAND_RE.findall(t))
    elif reason == "Too junior":
        extra = lambda j: bool(_JUNIOR_TITLE_RE.search(str(j.get("title") or "")))  # noqa: E731
    elif reason == "Wrong place":
        loc = str(d.get("location") or "")
        if places.is_remote(loc):
            extra = None if places.is_remote(where) else (lambda j: places.is_remote(str(j.get("location") or "")))
        else:
            town = places.fold(re.split(r"[,;|/(\n]", loc)[0]).strip()
            if places.is_country(town) or town in {"uk", "gb", "england", "scotland", "wales", "northern ireland",
                                                   "great britain", "britain", "various", "multiple locations"}:
                town = ""  # 'United Kingdom' says nothing about the town: blocking it would block every UK job
            near = None
            miles = d.get("miles")
            if isinstance(miles, (int, float)) and miles >= 3 and d.get("where") \
                    and places.fold(str(d["where"])) == places.fold(str(where or "")):
                # too far from this search's city: hide every job at least that far away, not just that town
                near = lambda j, m=miles: isinstance(j.get("miles"), (int, float)) and j["miles"] >= m  # noqa: E731
            if town and len(town) > 2 and town not in places.fold(where or "") and town not in role_low:
                extra = lambda j: bool(town in places.fold(str(j.get("location") or "")) or (near and near(j)))  # noqa: E731
            elif near:
                extra = near
    elif reason == "Not my field":
        words = {w for w in re.findall(r"[a-z]+", _LEVEL_WORD_RE.sub(" ", title.lower()))
                 if len(w) >= 4 and w not in _FIELD_STOP and w not in role_low}
        if words:
            extra = lambda j: bool(words & set(re.findall(r"[a-z]+", str(j.get("title") or "").lower())))  # noqa: E731
    elif reason == "Pay too low":
        p = parse_pay(d.get("salary"))
        if p:
            def extra(j: dict, p=p) -> bool:
                q = parse_pay(j.get("salary"))
                return bool(q and q[0] == p[0] and q[3] == p[3] and q[2] <= p[2])
    return (lambda j: bool(is_same(j) or (extra and extra(j))))


def _apply_dislikes(sender: str, jobs: list, role=None, where=None) -> list:
    """Hide what this user said 'Not for me' to (for the rest of the session); a 'Pay too low' on an ad with no pay
    moves ads that list pay first."""
    dl = memory.dislikes(sender) if sender else []
    if not dl or not jobs:
        return jobs
    rules = [_dislike_rule(d, str(role or ""), str(where or "")) for d in dl]
    kept = [j for j in jobs if not any(r(j) for r in rules)]
    if any(d.get("reason") == "Pay too low" and not parse_pay(d.get("salary")) for d in dl):
        kept.sort(key=lambda j: parse_pay(j.get("salary")) is None)
    return kept


def _find_job(state: dict, jid: str) -> dict | None:
    if not jid:
        return None
    if jid == "checked" and state.get("checked_job"):
        return state["checked_job"]
    for key in ("ranked", "ranked_all", "weak", "ranked_full"):
        for j in state.get(key) or []:
            if isinstance(j, dict) and str(j.get("id")) == str(jid):
                return j
    return None


def _job_by_number(state: dict, n: int | None) -> dict | None:
    """'why 2' / 'prep 1': the job numbered n on the last page (no number: the first one on it)."""
    page = list(state.get("page") or [])
    if not page:
        return None
    start = int(state.get("page_start") or 1)
    idx = 0 if n is None else n - start
    if not 0 <= idx < len(page):
        idx = n - 1 if n is not None and 0 <= n - 1 < len(page) else -1
    return _find_job(state, page[idx]) if idx >= 0 else None


def _job_line(job: dict) -> str:
    at = f" at {job['company']}" if job.get("company") else ""
    return f"{job.get('title') or 'this job'}{at}"


def _no_job_reply(state: dict, n: int | None = None) -> dict:
    page = list(state.get("page") or [])
    if n is not None and page:  # 'not for me 3' with one job on screen: the search is still here, the number isn't
        start = int(state.get("page_start") or 1)
        nums = f"job {start}" if len(page) == 1 else f"jobs {start} to {start + len(page) - 1}"
        text = f"There's no job {n} on screen right now: you're looking at {nums}. Pick one of those."
        return _reply("Job Elf · Which job?", text, [], narration=text, metadata=_state_card(state))
    text = "I can't find that job in your results any more. Run a search and I'll show your top 3 again."
    return _reply("Job Elf · That job isn't in my list", text, [], narration=text, metadata=_state_card(state))


def _why_reply(sender: str, state: dict, job: dict | None) -> dict:
    """'Why this %': per-criterion ticks, how the % adds up, the ONE biggest gap and one tip."""
    if not job:
        return _no_job_reply(state)
    bd = fit_breakdown(job, _profile_of(state, sender), sponsors=bool(state.get("sponsors_only")),
                       search_location=state.get("location"))
    lines = breakdown_lines(bd)
    want = state.get("want_more") or (memory.prefs(sender).get("want_more") if sender else None)
    if want in WANT_MORE_WORDS:  # the 'What do you want more of?' answer changes the order: say how, here too
        words = WANT_MORE_WORDS[want]
        hit = bool(job.get("want_hit")) or want_more_hit(job, want, pay_median(_strong_capped(state.get("ranked") or [])
                                                                                or [job]))
        lines.insert(len(bd["rows"]), f"💡 You want {words}: " + (
            "this job offers it, so I moved it up a little (the % doesn't change)" if hit else
            "the ad doesn't say it offers this, so it wasn't moved up"))
    text = f"Here's why **{_job_line(job)}** is a **{bd['score']}% fit** for you:\n\n" + "\n".join(
        f"- {ln}" for ln in lines)
    jid = str(job.get("id") or "")
    btns = [("🎤 Prep me", {"action": "prep", "value": jid}), ("👎 Not for me", {"action": "notforme", "value": jid})]
    url = str(job.get("url") or "")
    if url.startswith(("http://", "https://")):
        btns.insert(0, ("Open the ad ↗", url))
    btns.append(("⬅️ My jobs", "results"))
    kids = [{"type": "text", "value": ln, "style": "muted" if i >= len(bd["rows"]) else "body"}
            for i, ln in enumerate(lines)]
    kids.append(button_rows(btns))
    meta = {"card_protocol_version": "1", "requires_card_interaction": "true", "card_kind": "custom",
            "card_payload": json.dumps({"root": {"type": "section", "title": f"Why {bd['score']}% · {_short(job.get('title'), 40)}",
                                                 "children": kids}}, ensure_ascii=False, separators=(",", ":"))}
    narr = f"Here's how I scored {_short(_job_line(job), 60)} 👇 " + (
        f"Biggest gap: {bd['gap']}." if bd["gap"] else
        "No big gaps I can see from your CV." if bd.get("has_cv") else "Add your CV to see your gaps.")
    return _reply(f"Job Elf · Why {bd['score']}% fit", text, [], narration=narr, metadata=meta)


def _nfm_ask_reply(sender: str, state: dict, job: dict | None) -> dict:
    """'Not for me': ask why with chips, so the next jobs are better."""
    if not job:
        return _no_job_reply(state)
    jid = str(job.get("id") or "")
    state["nfm_job"] = jid  # a typed answer ('pay too low') counts like a tap
    _set_state(sender, state)
    text = f"No problem. What's wrong with **{_job_line(job)}**? I'll use it to pick better jobs."
    btns = [(r, {"action": "nfm_reason", "value": r, "job": jid}) for r in _NFM_REASONS]
    btns.append(("↩️ Keep it", "keep"))
    return _reply("Job Elf · Not for me", text, [], narration=text,
                  metadata=quick_actions_card("Why not this one?", btns, text=text))


def _nfm_reason_reply(sender: str, state: dict, reason: str, jid: str) -> dict:
    """Store the reason, re-filter the results right away, and show the same page without the hidden job(s),
    topped up with the next unseen match (numbering stays the same, so 'why 1' still means the first one shown)."""
    job = _find_job(state, jid)
    if not job or reason not in _NFM_ALL:
        return _no_job_reply(state)
    role, where = state.get("role"), state.get("location")
    before = _strong_capped(state.get("ranked") or [])
    memory.add_dislike(sender, reason, {**job, "_search_where": state.get("location") or ""})
    narrowed = False
    if reason in ("Wrong place", "Pay too low", "Not my field", "Too senior", "Too junior", "Wrong hours"):
        others = [j for j in before if j.get("id") != job.get("id")]
        if others and not _strong_capped(_apply_dislikes(sender, before, role, where)):
            # the broad rule would hide every match: hide just this job and keep the rest on screen
            memory.narrow_last_dislike(sender)
            narrowed = True
    for key in ("ranked", "ranked_all"):
        if state.get(key):
            state[key] = _apply_dislikes(sender, state[key], role, where)
    page_ids = list(state.get("page") or [])
    page_start = int(state.get("page_start") or 1)
    remaining = _strong_capped(state.get("ranked") or [])
    left = {j.get("id"): j for j in remaining}
    kept = [left[i] for i in page_ids if i in left]
    size = max(len(page_ids), 1) if page_ids else FIRST_PAGE
    seen = list(state.get("seen") or [])
    top_up = next_unseen(remaining, seen, k=max(1, size - len(kept)), backfill=True) if len(kept) < size else []
    top_up = [j for j in top_up if j.get("id") not in {k.get("id") for k in kept}]
    batch = kept + top_up
    said = _NFM_SAID[reason]
    if reason == "Pay too low" and not parse_pay(job.get("salary")):
        said = "jobs that list their pay come first"
    lead = f"Got it: {said}. I'll remember that while we chat (say **my preferences** to undo it)."
    if reason == "Wrong place" and not narrowed and not isinstance(job.get("miles"), (int, float)) and (
            places.is_country(places.fold(re.split(r"[,;|/(\n]", str(job.get("location") or ""))[0]).strip())
            or not str(job.get("location") or "").strip()):
        lead = ("Got it: I've hidden that one. Its ad only gives the country (no town), so I can't hide a place "
                "for you. I'll remember that while we chat (say **my preferences** to undo it).")
    if reason == "Wrong place" and not narrowed and where and not places.is_remote(where) and \
            places.fold(str(where).split(",")[0]).strip() in places.fold(str(job.get("location") or "")):
        # 'too far' about a job in the city they searched: never block their own city
        lead = (f"Got it: I've hidden that one. It's in {where}, where you searched, so I'll still show other "
                f"{where} jobs. Type a closer area (e.g. *in <your area>*) to narrow it down.")
    if narrowed:
        lead = ("Got it. Hiding every job like that one would leave you with none, so I've hidden just that job and "
                "kept your other matches.")
    if not batch:
        state["page"] = []
        state["all_hidden"] = True  # the search (and its preferences) stays: 'hi' / 'what's new' still know it
        _set_state(sender, state)
        text = (f"{lead}\n\nThat was the last good match for this search. Your **{_lc(_shown_role(state) or 'job')}** "
                f"search is still saved: try another place, a related job, or **show weaker matches**.")
        return _reply("Job Elf · Noted", text, [], narration=text,
                      metadata=quick_actions_card("What next?", _action_buttons(state, "exhausted")))
    if top_up:
        state["seen"] = list(dict.fromkeys(seen + [j["id"] for j in top_up]))
    n, role = len(batch), _lc(_shown_role(state) or "job")
    gone = len(page_ids) - len(kept)
    headline = f"Your {n} {role} match{'es' if n != 1 else ''}"
    if narrowed:
        more = "Here's your updated list 👇"
    elif top_up:
        more = (f"I've hidden {'that one' if gone <= 1 else f'{gone} like it'} and added "
                f"{len(top_up)} new match{'es' if len(top_up) != 1 else ''} 👇")
    else:
        more = f"I've hidden {'that one' if gone <= 1 else f'{gone} like it'}: here's what's left 👇"
    _set_state(sender, state)
    # the search's own note stays on the page ('no live chef jobs in Manchester, so here are jobs within 50 miles')
    reply = _page_reply(state, batch, headline=headline, lead=lead, start=page_start, note=str(state.get("note") or ""))
    reply["narration"] = f"{lead} {more}"
    return reply


def _level_words(level) -> str:
    return _LEVEL_SHOWN.get(level or "", "not set")


def _prefs_reply(sender: str, state: dict, prefix: str = "") -> dict:
    """'What I'm using': everything I use to pick jobs, each editable, plus 'Forget me'."""
    mem = memory.prefs(sender)
    role = state.get("role") or mem.get("role")
    if not role and not mem and not state.get("cv"):
        text = (prefix + "I don't know anything about you yet, and that's on purpose: I only use what you tell me "
                "in this chat, and I never share it. Tell me the job you want to start.").strip()
        return _reply("Job Elf · What I'm using", text, [], narration=text, metadata=_start_card())
    loc = state.get("location") if state.get("role") else mem.get("location")
    where = _where_now({"location": loc}) if loc else "anywhere"
    city = state.get("city") if state.get("role") else mem.get("city")
    if city and not places.is_remote(city) and places.fold(city) != places.fold(where):
        where = f"{city} ({where})"
    remote = places.is_remote(str(loc or "")) or bool(state.get("remote_wanted") if state.get("role")
                                                      else mem.get("remote"))
    visa_on = bool(state.get("sponsors_only") or (not state.get("role") and mem.get("sponsors")))
    skills = list(state.get("skills") or mem.get("skills") or [])
    cv_skills = list(state.get("cv_skills") or mem.get("cv_skills") or [])
    want = state.get("want_more") or mem.get("want_more")
    dl = memory.dislikes(sender)
    lines = [f"💼 **Job:** {role or 'not set'}",
             f"📍 **Place:** {where}",
             f"📈 **Experience:** {_level_words(state.get('level') if state.get('role') else mem.get('level'))}",
             f"🏠 **Remote only:** {'yes' if remote else 'no'}",
             f"🛂 **Visa sponsor needed:** {'yes' if visa_on else 'no'}",
             f"🧰 **Skills:** {', '.join(skills[:8]) if skills else 'none yet'}"
             + (f" (from your CV: {', '.join(cv_skills[:6])})" if cv_skills else ""),
             f"💡 **Want more of:** {WANT_MORE_WORDS.get(want, 'not set') if want else 'not set'}"]
    if dl:
        shown = "; ".join(f"{d['reason'].lower()} ({_short(d.get('title'), 30)})" for d in dl[-3:])
        lines.append(f"👎 **Not for me:** {shown}" + (f" +{len(dl) - 3} more" if len(dl) > 3 else ""))
    else:
        lines.append("👎 **Not for me:** nothing yet")
    head = (prefix + "Here's everything I'm using to pick your jobs. I only keep it while we chat, and I never "
            "share it. Tap one to change it.").strip()
    text = head + "\n\n" + "\n".join(f"- {ln}" for ln in lines)
    btns: list = [("💼 Job", {"action": "edit", "value": "role"}), ("📍 Place", {"action": "edit", "value": "city"}),
                  ("📈 Experience", {"action": "edit", "value": "level"})]
    if state.get("role"):
        if remote:
            back = state.get("city") or state.get("country")
            if back and not places.is_remote(back):
                btns.append(("🏢 Not remote", {"action": "place", "value": back}))
        elif _remote_makes_sense(role):
            btns.append(("🏠 Remote only", "remote"))
        if visa_on:
            btns.append(("🛂 Visa: off", "sponsors_off"))
        elif visa.search_is_uk(str(loc or "")) and not remote:
            btns.append(("🛂 Visa sponsors", "sponsors"))
    btns.append(("📝 Skills / CV", "cv"))
    btns.append(("💡 More of…", "pref_want"))
    if dl:
        btns.append(("🧹 Clear 'not for me'", "clear_dislikes"))
    btns.append(("🗑️ Forget me", "forget"))
    return _reply("Job Elf · What I'm using", text, [], narration=head,
                  metadata=quick_actions_card("What I'm using", btns[:10], text="\n".join(lines)))


def _want_pick_reply(state: dict) -> dict:
    text = "What do you want **more of** in your next job? I'll nudge those jobs up (your fit % stays the same)."
    btns = [(w, {"action": "want_more", "value": w}) for w in WANT_MORE] + [("Skip", {"action": "want_more", "value": ""})]
    return _reply("Job Elf · More of…", text, [], narration=text,
                  metadata=quick_actions_card("What do you want more of?", btns, text=text))


def _want_set_reply(sender: str, state: dict, value: str) -> dict:
    want = value if value in WANT_MORE else None
    state["want_more"] = want
    memory.set_pref(sender, "want_more", want)
    said = f"I'll favour jobs with {WANT_MORE_WORDS[want]}." if want else "OK, no preference."
    if state.get("ranked"):
        state["ranked"] = _want_sort([{**j, "why": re.sub(r"\s*·?\s*Offers [^·]+$", "", str(j.get("why") or ""))}
                                      for j in state["ranked"]], want)
        batch = _first_page(state["ranked"])
        state["seen"] = [j["id"] for j in batch]
        _set_state(sender, state)
        reply = _page_reply(state, batch, first=True, lead=said)
        reply["narration"] = f"{said} {reply.get('narration') or ''}".strip()
        return reply
    _set_state(sender, state)
    return _reply("Job Elf · Noted", said, [], narration=said, metadata=_state_card(state))


def _day_word(ts: float) -> str:
    then = datetime.fromtimestamp(ts)
    today = datetime.now().date()
    days = (today - then.date()).days
    if days <= 0:
        return "earlier today"
    if days == 1:
        return "yesterday"
    if days < 7:
        return then.strftime("%A")
    return f"{then.day} {then.strftime('%b')}"


_NEW_RE = re.compile(r"^\s*(?:(?:so|ok|okay|and|hi|hey|hello)[\s,!]+)?(?:what'?s new|what is new|"
                     r"(?:are there |is there )?(?:any|anything)\s+new(?:\s+(?:ones?|jobs?|matches|today|yet|since|"
                     r"posted|this week))*|new (?:jobs|ones|matches)(?:\s+(?:today|yet))?|any more new ones|"
                     r"show (?:me )?new (?:jobs|matches)|since my last visit)\s*[?!.]*\s*$", re.I)


def _welcome_back(sender: str, saved: dict, state: dict) -> dict:
    """A returning user (same sender, a search remembered from before): rerun the saved search and offer only the
    jobs they haven't seen."""
    shown = memory.shown_ids(sender) | memory.hidden_ids(sender)
    day = _day_word(float(saved.get("ts") or time.time()))
    request = {"role": saved["role"], "location": saved.get("location"), "level": saved.get("level"),
               "skills": list(saved.get("skills") or []), "years": None}
    city, country = saved.get("city"), saved.get("country")
    if not (city or country):
        city = country = None
    _place_search(sender, request, state, city=city, country=country)
    st = _get_state(sender)
    what = jobs_phrase(_lc(saved["role"]), saved.get("location") or "anywhere + remote")
    ranked = st.get("ranked") or []
    since = float(saved.get("ts") or time.time())
    since_days = max(0, int((time.time() - since) // 86400)) + 1  # posted on or after the day before the last visit

    def _is_new(j: dict) -> bool:  # 'new since Friday' = posted since then (an undated ad: not shown before)
        age = age_days(j.get("created"))
        return j.get("id") not in shown and (age is None or age <= since_days)

    new = [j for j in _strong_capped(ranked) if _is_new(j)]
    if saved.get("sponsors") and visa.is_loaded() and visa.search_is_uk(st.get("location") or ""):
        new = visa.filter_sponsors(new)
    if not new:
        st.pop("since_ids", None)  # a stale '🆕 Show N new' tap must not relabel seen jobs as new
        _set_state(sender, st)
        text = (f"👋 Welcome back! No new **{what}** since {day} yet. I'll keep looking. "
                f"Want your saved search again, or something new?")
        btns = [("🔁 My saved search", "top10")] if ranked else []
        btns += [("🔎 New search", "start"), ("⚙️ What I'm using", "prefs")]
        return _reply("Job Elf · Welcome back", text, [], narration=text,
                      metadata=quick_actions_card("Welcome back", btns, text=text))
    st["ranked_full"], st["ranked"], st["seen"] = ranked, new, []
    st["since_day"] = day
    st["since_ids"] = [j.get("id") for j in new]
    _set_state(sender, st)
    n = len(new)
    text = (f"👋 Welcome back! I found **{n} new {what}** since {day}, ones you haven't seen. "
            f"Want to see them?")
    btns = [(f"🆕 Show {min(n, FIRST_PAGE)} new", "since_last"), ("🔎 New search", "start"),
            ("⚙️ What I'm using", "prefs")]
    return _reply("Job Elf · Welcome back", text, [], narration=text,
                  metadata=quick_actions_card("Welcome back", btns, text=text))


def _since_last_reply(sender: str, state: dict) -> dict:
    """'🆕 Show N new': only the jobs from the saved search this user hasn't been shown before."""
    if not state.get("ranked"):
        saved = memory.saved_search(sender)
        if saved and saved.get("role"):
            return _welcome_back(sender, saved, state)
        return _need_search_reply(sender, state)
    fresh_ids = set(state.get("since_ids") or [])
    new = [j for j in state["ranked"] if j.get("id") in fresh_ids]
    if not new:
        text = (f"Nothing new since your last visit yet. Your **{_lc(_shown_role(state) or 'job')}** search is "
                f"still here.")
        btns = [("🔁 My saved search", "top10"), ("🔎 New search", "start")]
        return _reply("Job Elf · Nothing new yet", text, [], narration=text,
                      metadata=quick_actions_card("Nothing new yet", btns, text=text))
    batch = _first_page(new)
    state["seen"] = [j["id"] for j in batch]
    _set_state(sender, state)
    n = len(_strong_capped(new))
    role = _lc(_shown_role(state) or "job")
    headline = f"{n} new {role} match{'es' if n != 1 else ''} since {state.get('since_day') or 'your last visit'}"
    return _page_reply(state, batch, first=True, headline=headline)


_URL_RE = re.compile(r"https?://\S+", re.I)
_CHECK_CMD_RE = re.compile(r"^\s*(?:(?:hi|hey|hello)[\s,!]+)?(?:(?:(?:can|could|would|will) (?:you|u) (?:please )?|please |pls )?"
                           r"(?:check|rate|review|assess|look at|look over|have a look at|take a look at|go over)\s+"
                           r"(?:(?:this|a|my|the)\s+(?:job|role|ad|advert|posting|vacancy|listing)"
                           r"(?:\s+(?:for me|link|ad|post|advert))?|"
                           # 'can you check this for me' + the ad on the next line (never 'check the events')
                           r"this(?:\s+one)?(?:\s+(?:for me|please|pls))*(?=\s*(?:[:\-?!.\n]|$)|\s+[A-Z][\s\S]{80,}))|"
                           # a bare question in front of a pasted ad: 'is this any good? <ad>', 'thoughts? <ad>'
                           r"(?:is\s+this\s+(?:any\s+good|good|worth\s+(?:it|applying))|thoughts|what\s+do\s+(?:you|u)\s+"
                           r"(?:think|reckon)|worth\s+applying)(?=\s*[?:!.\-]+\s*\S[\s\S]{80,})|"
                           r"is this (?:job|role) (?:any good|good|worth it|"
                           r"for me|right for me)|should i apply(?: to| for)?(?: this)?(?: job| role)?|"
                           # 'is this a good job for me?', 'what do you think of this job:', 'thoughts on this one?'
                           r"(?:is|would)\s+this\s+(?:be\s+)?(?:an?\s+)?(?:good|decent|right|ok|okay|great)\s+"
                           r"(?:job|role|fit|one|match)(?:\s+for\s+me)?|"
                           r"is\s+this\s+(?:one|ad|advert)\s+(?:any\s+good|good|worth\s+(?:it|applying)|for\s+me)|"
                           r"what\s+do\s+(?:you|u|ya)\s+think\s+(?:of|about)\s+this(?:\s+(?:job|role|one|ad|advert))?|"
                           r"(?:any\s+)?thoughts\s+on\s+this(?:\s+(?:job|role|one|ad|advert))?|"
                           r"(?:would|does)\s+this\s+(?:job|role|one)\s+suit\s+me|am\s+i\s+a\s+good\s+fit\s+for\s+"
                           r"this(?:\s+(?:job|role|one))?)\s*[:\-?!.]*",
                           re.I)


def _wants_job_check(text: str) -> bool:
    t = str(text or "")
    url = _URL_RE.search(t)
    if url and not _LINKEDIN_RE.search(t) and len(_URL_RE.sub("", t).strip()) <= 200:
        return True
    if _CHECK_CMD_RE.match(t):
        return True
    return coach.looks_like_job_ad(t) and not (_looks_like_cv(t) and re.match(r"^\s*(?:my\s+)?(?:cv|resume)\b", t, re.I))


def _check_prompt_reply(sender: str, state: dict) -> dict:
    state["awaiting_job"] = True
    _set_state(sender, state)
    text = ("🔍 Paste a job link (or the job ad text) in your next message and I'll tell you if it's worth "
            "applying: your fit %, missing skills and any red flags.")
    return _reply("Job Elf · Check a job", text, [], narration=text,
                  metadata=quick_actions_card("Check a job", [("Cancel", "keep")]))


_VERDICT_ICON = {"Apply": "✅", "Maybe": "🤔", "Skip": "⛔"}


def _check_job_reply(sender: str, state: dict, text: str) -> dict:
    """'Check a job for me': a pasted link (fetched once, short timeout) or ad text -> fit, skills, level, red
    flags, verdict, one tip."""
    t = _CHECK_CMD_RE.sub("", str(text or ""), count=1).strip()
    m = _URL_RE.search(t)
    rest = _URL_RE.sub("", t).strip() if m else t
    if m and (len(rest) >= 250 or (len(rest) >= 120 and len(set(
            x.group(0).lower() for x in coach._AD_MARKERS.finditer(rest))) >= 2)):
        # a pasted ad that happens to contain links: check the text, never fetch or promote its links
        job = coach.parse_text(t)
        own = (urllib.parse.urlparse(m.group(0)).hostname or "").lower()
        if own and not any(own.endswith(h) for h in _KNOWN_JOB_HOSTS):
            job["off_site_link"] = True
        m = None
    elif m:
        url = m.group(0).rstrip(".,;)")
        job = _known_job_by_url(state, url)  # one of my own results or index jobs: same fit, same date, no fetch
        err = ""
        if job is None:
            job, err = coach.fetch_job(url)
            if job is not None and not job.get("is_posting") and not coach.looks_like_job_ad(
                    f"{job.get('title', '')}\n{job.get('description', '')}"):
                msg = ("That page doesn't look like a job ad, so I can't rate it. Send the link to the job itself, "
                       "or paste the ad text here.")
                state["awaiting_job"] = True
                _set_state(sender, state)
                return _reply("Job Elf · That isn't a job ad", msg, [], narration=msg,
                              metadata=quick_actions_card("Check a job", [("Cancel", "keep")]))
        if job is None:
            state["awaiting_job"] = True
            _set_state(sender, state)
            if err == "dead_link":
                msg = ("That job link is dead (page not found), so the job has probably closed. Paste the ad text "
                       "if you still have it, or search for jobs like it.")
                return _reply("Job Elf · That job link is dead", msg, [], narration=msg,
                              metadata=quick_actions_card("Check a job", [("Cancel", "keep")]))
            why = ("That site doesn't let me read its pages" if err == "blocked_site" else
                   "That doesn't look like a public web page" if err in ("not_public", "not_a_link") else
                   "I couldn't open that page (some sites block job agents)")
            msg = f"{why}. Paste the job ad text here instead and I'll check it."
            return _reply("Job Elf · Paste the job text", msg, [], narration=msg,
                          metadata=quick_actions_card("Check a job", [("Cancel", "keep")]))
    elif len(t) >= 120 or (len(t) >= (25 if t != str(text or "").strip() else 50) and (
            "\n" in t or re.search(r"[£$€]\s?\d", t))):
        # 'check this job for me: Barista - Full time\n...£11.80 per hour': a short ad after the command is still an ad
        job = coach.parse_text(t)
    else:
        return _check_prompt_reply(sender, state)
    return _render_check(sender, state, job)


def _render_check(sender: str, state: dict, job: dict) -> dict:
    """The job-check card (verdict, fit, skills, level, pay, red flags, one tip) for a pasted ad or a job on screen."""
    res = coach.check_job(job, _profile_of(state, sender))
    checked = {**res["job"], "id": "checked"}
    state["checked_job"] = checked
    state["checked_focus"] = True  # 'prep me' now means this job, until new results are shown
    _set_state(sender, state)
    title = _short(checked.get("title") or "This job", 70)
    at = f" at {checked['company']}" if checked.get("company") else ""
    icon = _VERDICT_ICON[res["verdict"]]
    fit = f"{res['fit']}% fit for you" if res["fit"] is not None else "tell me your job and skills for a fit %"
    from matcher import _JUNIOR_TITLE_RE
    side = "below" if _JUNIOR_TITLE_RE.search(str(checked.get("title") or "")) else "above"
    lvl = ("not set (tell me your experience)" if not res["level"] else
           "fits you" if res["level_ok"] else f"looks {side} yours")
    lines = [f"{icon} Verdict: {res['verdict']} · {fit}"]
    if res["matched"]:
        lines.append(f"✅ Your skills in the ad: {', '.join(res['matched'][:5])}")
    if res["missing"]:
        lines.append(f"⚠️ Missing: {', '.join(res['missing'][:4])}")
    if not res["matched"] and not res["missing"]:
        lines.append("➖ I only have a summary of this ad: open it to see the skills it asks for"
                     if res.get("summary_only") else
                     "➖ I couldn't see named skills in the part of the ad I have: open it to check"
                     if res.get("partial") else "➖ The ad names no specific skills I can match")
    elif not res["matched"] and res["missing"] and not _profile_of(state, sender).get("skills"):
        lines[-1] = f"📝 The ad asks for: {', '.join(res['missing'][:4])}"  # nothing to compare yet: not 'missing'

    lines.append(f"📈 Level: {lvl}")
    when = "" if checked.get("pasted") and not checked.get("created") else f"🕒 {matcher_posted(checked)} · "
    if checked.get("location"):
        lines.append(f"📍 {short_location(checked['location'], 50)}")
    lines.append(f"{when}💷 " + (checked.get("salary") or "Salary not listed"))
    lines.append("🚩 Red flags: " + ("; ".join(res["flags"]) if res["flags"] else "none spotted"))
    lines.append(f"💡 Tip: {res['tip']}")
    body = f"🔍 **{title}**{at}\n\n" + "\n".join(f"- {ln}" for ln in lines)
    btns = [("🎤 Prep me", {"action": "prep", "value": "checked"})]
    url = str(checked.get("url") or "")
    if url.startswith(("http://", "https://")):
        btns.append(("Open the ad ↗", url))
    btns.append(("🔍 Check another", "check_job"))
    if state.get("ranked"):
        btns.append(("⬅️ My jobs", "results"))
    elif str(checked.get("title") or "").strip():  # never a 'Find jobs like it' that searches for nothing
        btns.append(("🔎 Find jobs like it", {"action": "similar", "value": _short(checked.get('title') or '', 60)}))
    kids = [{"type": "text", "value": ln.replace("**", "")} for ln in lines]
    kids.append(button_rows(btns))
    meta = {"card_protocol_version": "1", "requires_card_interaction": "true", "card_kind": "custom",
            "card_payload": json.dumps({"root": {"type": "section", "title": f"Job check · {title}"[:80],
                                                 "subtitle": checked.get("company") or "",
                                                 "children": kids}}, ensure_ascii=False, separators=(",", ":"))}
    what = f"{_short(title, 50)}{at}" if checked.get("title") else "this job"
    narr = f"{icon} My verdict on {what}: **{res['verdict']}**. Details 👇"
    return _reply(f"Job Elf · Job check: {res['verdict']}", body, [], narration=narr, metadata=meta)


_KNOWN_JOB_HOSTS = ("greenhouse.io", "lever.co", "ashbyhq.com", "workable.com", "smartrecruiters.com", "jobs.nhs.uk",
                    "teaching-vacancies.service.gov.uk", "myworkdayjobs.com", "oraclecloud.com", "amazon.jobs",
                    "teamtailor.com", "pinpointhq.com", "recruitee.com")


def _known_job_by_url(state: dict, url: str) -> dict | None:
    """A job link that's already in my results (with its fit %) or in the live index (with its posted date)."""
    want = url.rstrip("/").lower()
    for j in list(state.get("ranked") or []) + list(state.get("weak") or []):
        if isinstance(j, dict) and str(j.get("url") or "").rstrip("/").lower() == want:
            return dict(j)
    with sources._LOCK:
        pool = [j for f in sources._FEEDS.values() for j in f.get("jobs") or []]
    for j in pool:
        if str(j.get("url") or "").rstrip("/").lower() == want:
            return dict(j)
    return None


def matcher_posted(job: dict) -> str:
    from matcher import dates_text
    return dates_text(job)


def _prep_reply(sender: str, state: dict, job: dict | None) -> dict:
    """'Prep me': 5 likely questions, a 2-line answer for the biggest gap, 2 questions to ask them."""
    if not job:
        return _no_job_reply(state)
    p = coach.prep_for(job, _profile_of(state, sender))
    at = f" at {p['company']}" if p["company"] else ""
    gap_head = f"Your biggest gap: {p['gap']}. Say it like this:" if p["gap"] else "How to land your answers:"
    md = [f"🎤 **Interview prep: {p['title']}{at}**", "", "**5 likely questions**"]
    md += [f"{i}. {q}" for i, q in enumerate(p["questions"], 1)]
    md += ["", f"**{gap_head}**"] + [f"> {ln}" for ln in p["gap_answer"]]
    md += ["", "**2 questions to ask them**"] + [f"- {q}" for q in p["ask_them"]]
    close = closes_text(job.get("closes"))
    deadline = (f"⏳ {close}: send your application first, then prep." if close and
                (days_to_close(job.get("closes")) or 0) <= 7 else "")
    if deadline:
        md = [deadline, ""] + md
    kids: list = ([{"type": "text", "value": deadline, "style": "emphasis"}] if deadline else []) + \
        [{"type": "text", "value": "5 likely questions", "style": "emphasis"}]
    kids += [{"type": "text", "value": f"{i}. {q}"} for i, q in enumerate(p["questions"], 1)]
    kids += [{"type": "divider"}, {"type": "text", "value": gap_head, "style": "emphasis"}]
    kids += [{"type": "text", "value": ln} for ln in p["gap_answer"]]
    kids += [{"type": "divider"}, {"type": "text", "value": "2 questions to ask them", "style": "emphasis"}]
    kids += [{"type": "text", "value": f"• {q}"} for q in p["ask_them"]]
    btns = []
    url = str(job.get("url") or "")
    if url.startswith(("http://", "https://")):
        btns.append(("Open the ad ↗", url))
    if state.get("page"):
        btns.append(("⬅️ My jobs", "results"))
    btns.append(("🔍 Check a job link", "check_job"))
    kids.append(button_rows(btns))
    meta = {"card_protocol_version": "1", "requires_card_interaction": "true", "card_kind": "custom",
            "card_payload": json.dumps({"root": {"type": "section", "title": f"Interview prep · {_short(p['title'], 50)}",
                                                 "children": kids}}, ensure_ascii=False, separators=(",", ":"))}
    narr = f"🎤 Here's your prep for {_short(p['title'], 50)}{at}. You've got this 👇"
    return _reply("Job Elf · Interview prep", "\n".join(md), [], narration=narr, metadata=meta)


def _results_again_reply(sender: str, state: dict) -> dict:
    """'⬅️ My jobs': the last page of results again."""
    batch = [j for j in (_find_job(state, i) for i in state.get("page") or []) if j]
    if not batch:
        return _no_ranked_reply(state, "more", sender) if state.get("role") else _need_search_reply(sender, state)
    # jobs shown again keep their 'outside your city' note: a Slough job on a London search always says why
    note = re.sub(r"\s*I read \*[^.]*?\*\.\s*", " ", str(state.get("note") or "")).strip()  # said once only
    return _page_reply(state, batch, note=note, first=int(state.get("page_start") or 1) == 1,
                       start=int(state.get("page_start") or 1))


_PREFS_RE = re.compile(r"^\s*(?:(?:show |see )?(?:my )?(?:preferences|prefs|settings|profile)|what do you know about me|"
                       r"what (?:are you|you'?re|r u) using|what i'?m using|what you know about me|"
                       r"what have you (?:saved|remembered|kept)(?: about me)?)\s*[?!.]*\s*$", re.I)
_WHY_RE = re.compile(r"^\s*(?:why|explain|how come)(?:\s+(?:is|was|does|did|this|that|the|it|job|number|no\.?|"
                     r"result|option))*\s*"
                     r"(?:#?\s*(?P<n>[1-9]\d?)\b(?!\s*%)|(?P<pct>\d{1,3})\s*%(?:\s*fit)?|%|score|fit|match|rating)"
                     r"(?:\s+(?:(?:a|an|such a|so)\s+)?(?:(?:good|great|strong|high|low|bad|weak|poor)\s+)?"
                     r"(?:fit|score|match|rating|one|for me|ranked\s+\w+))*\s*[?!.]*\s*$", re.I)
_PREP_RE = re.compile(r"^\s*(?:prep(?:are)?(?: me)?(?: for)?|interview prep(?: for)?|help me prepare(?: for)?)"
                      r"(?:\s+(?:job|the|number|no\.?|#))*\s*(?P<n>[1-9]\d?)?\s*(?:interview)?\s*[?!.]*\s*$", re.I)
_NFM_TEXT_RE = re.compile(r"^\s*(?:not for me|hide|not interested(?: in)?)(?:\s+(?:job|number|no\.?|#))*\s*"
                          r"(?P<n>[1-9]\d?)?\s*[!.]*\s*$", re.I)


def _num(m) -> int | None:
    try:
        return int(m.group("n")) if m and m.group("n") else None
    except (IndexError, ValueError):
        return None


def _why_by_text(sender: str, state: dict, m) -> dict:
    n = _num(m)
    pct = m.group("pct") if m and "pct" in m.re.groupindex else None
    job = None
    if pct:
        job = next((_find_job(state, i) for i in state.get("page") or []
                    if str((_find_job(state, i) or {}).get("score")) == pct), None)
        if job is None:  # no job on screen has that %: say so, never quietly explain another one
            fits = [f"{k}. {(_find_job(state, i) or {}).get('score')}%" for k, i in
                    enumerate(state.get("page") or [], int(state.get("page_start") or 1))]
            msg = (f"None of the jobs on screen is at {pct}% (they're {', '.join(fits)}). "
                   f"Type **why 1**, **why 2** or **why 3** for the one you mean.")
            return _reply("Job Elf · Which job?", msg, [], narration=msg)
    job = job or _job_by_number(state, n)
    return _why_reply(sender, state, job) if job else _no_job_reply(state, n)


_REF_RE = re.compile(r"(?:#\s*|\b(?:job|number|no\.?|option|result|ad)\s*)(?P<n>\d{1,2})\b|"
                     r"\b(?P<w>first|second|third|1st|2nd|3rd|last|top)\b(?:\s+(?:one|job|ad|result))?|"
                     r"\b(?P<t>\d)\s*[?!.]*\s*$", re.I)
# 'interview questions for job 3', 'how do I prepare for the interview for number 3?', 'prep me for an interview'
_PREP_ANY_RE = re.compile(r"\b(?:prep(?:are)?|get)\s+(?:me\s+)?(?:ready\s+)?for\s+(?:the|an|my|this|that|your|job|number|"
                          r"no\.?|#|\d)|\bprep(?:are)?\s+me\b|\bhelp\s+me\s+prep|\binterview\s+(?:questions?|prep|"
                          r"preparation|tips?|practi[cs]e|help)\b|\bmock\s+interview\b|\bpracti[cs]e\s+(?:for\s+)?"
                          r"(?:the|an|my)\s+interview\b|\bprepar(?:e|ing)\s+for\s+(?:the|an|my|this)\s+interview\b", re.I)
# 'tell me more about job 2', 'more details on the second one', 'why is the second one a good fit?'
_MORE_ABOUT_RE = re.compile(r"^\s*(?:(?:can|could)\s+you\s+|please\s+)?(?:tell\s+me\s+(?:a\s+bit\s+)?(?:more\s+)?about|"
                            r"more\s+(?:info(?:rmation)?|details?)\s+(?:on|about|for)|(?:show\s+me\s+)?(?:the\s+)?details\s+"
                            r"(?:of|for|on)|what\s+about|describe|explain|why)\b", re.I)
_LOOKS_SEARCH_RE = re.compile(r"\b(?:jobs|roles|vacancies|positions)\b|\bjobs?\s+(?:in|near|around)\b", re.I)


def _job_ref(text: str) -> tuple[bool, int | str | None]:
    """(said a job, which): 'job 2' / '#2' / 'the second one' / 'the last one' / 'prep 3'."""
    m = _REF_RE.search(str(text or ""))
    if not m:
        return False, None
    if m.group("n") or m.group("t"):
        return True, int(m.group("n") or m.group("t"))
    w = m.group("w").lower()
    return True, ("last" if w == "last" else 1 if w == "top" else _ORDINALS[w])


def _job_for_ref(state: dict, ref) -> dict | None:
    """The job a reference points at ('the second one' = the 2nd on screen, 'the last one' = the last)."""
    page = list(state.get("page") or [])
    if not page or ref is None:
        return None
    if ref == "last":
        return _find_job(state, page[-1])
    if isinstance(ref, int):
        start = int(state.get("page_start") or 1)
        return _find_job(state, page[ref - start]) if 0 <= ref - start < len(page) else \
            (_find_job(state, page[ref - 1]) if 0 <= ref - 1 < len(page) else None)
    return None


def _search_first_reply(sender: str, state: dict, what: str, known: dict | None = None) -> dict:
    """'why 1' / 'prep me' with no jobs found: say so honestly and ask for the search (keeping what we know)."""
    role = state.get("role")
    if role and not state.get("page"):
        text = (f"Your **{_lc(role)}** search didn't give me jobs to {what} yet. Tap **Show weaker matches** to see the "
                f"closest ones, or try a nearby place or a related job.")
        return _reply("Job Elf · No jobs on screen yet", text, [], narration=text, metadata=_state_card(state))
    prefix = (f"To {what}, I need a job first. Tell me the job you want and where, or tap **Check a job** and paste "
              f"an ad. ")
    return _intake_start(sender, state, dict(known or {}), prefix)


# ---------- Advice follow-ups: 'apply for me', cover letter, CV for job N, should I apply, networking tips ----------
_JOBREF_TAIL = (r"(?:\s+(?:to|for|on|about|with))?(?:\s+(?:it|this(?:\s+(?:one|job|role))?|that(?:\s+(?:one|job|role))?|"
                r"them|all(?:\s+of\s+them)?|these|those|the\s+(?:first|second|third|last|top)(?:\s+(?:one|job))?|"
                r"(?:job|number|no\.?|#)\s*\d{1,2}|\d{1,2}))?")
_APPLY_FOR_ME_RE = re.compile(
    r"^\s*(?:(?:can|could|will|would)\s+(?:you|u)\s+(?:please\s+)?|please\s+|pls\s+)?"
    r"(?:apply|send\s+(?:my\s+|an?\s+)?applications?|submit\s+(?:my\s+|an?\s+)?applications?)" + _JOBREF_TAIL +
    r"(?:\s+for\s+me)?(?:\s+please)?\s*[?!.]*\s*$", re.I)
_COVER_RE = re.compile(r"\bcover(?:ing)?\s+(?:letter|note|email)\b|\bpersonal\s+statement\b|\bsupporting\s+statement\b",
                       re.I)
_CV_FOR_JOB_RE = re.compile(r"\b(?:cv|resume|résumé)\b", re.I)
_CV_ACTION_RE = re.compile(r"\b(?:put|tailor\w*|change|add|write|include|highlight|mention|adapt|update|edit|tweak|"
                           r"help|check|review|fix|look\s+(?:at|over)|"
                           r"focus|say|improve|stand\s+out|noticed|better|tips?|advice|format|long|length|look\s+like|"
                           r"should)\b", re.I)
# 'is job 1 any good?', 'what do you think?', 'which one is best?': my honest take on a job on screen
_JOB_OPINION_RE = re.compile(
    r"^\s*(?:so\s+|and\s+|ok\s+)?(?:(?:is|are)\s+(?:job\s*#?\d+|number\s+\d+|#\d+|the\s+(?:first|second|third|last|"
    r"top)\s+(?:one|job)|this\s+one|that\s+one|it)\s+(?:any\s+good|good|ok(?:ay)?|worth\s+(?:it|applying)|decent|"
    r"a\s+good\s+(?:one|fit|job|match))|what\s+do\s+(?:you|u)\s+(?:think|reckon)(?:\s+(?:of|about)\s+(?:them|these|"
    r"(?:job|number)\s*#?\d+|the\s+(?:first|top)\s+one))?|thoughts|your\s+thoughts|which\s+(?:one|job)\s+(?:is|looks)\s+"
    r"(?:the\s+)?best)\s*[?!.]*\s*$", re.I)
_SHOULD_APPLY_RE = re.compile(r"^\s*(?:so\s+)?(?:should|shall|would\s+you|do\s+you\s+think\s+i\s+should|is\s+it\s+worth)\s+"
                              r"(?:i\s+)?(?:apply|applying|go\s+for)" + _JOBREF_TAIL + r"\s*[?!.]*\s*$", re.I)
_HOW_SCORED_RE = re.compile(r"\bhow\s+(?:did|do|was|is|were|does)\s+(?:you\s+)?(?:score|scored|scoring|rate|rated|rank|"
                            r"ranked|calculate|calculated|work\s+out|get|come\s+up\s+with|decide)\b|"
                            r"\b(?:score|fit)\s+breakdown\b|\bbreak\s*down\s+(?:the\s+)?(?:score|fit)\b", re.I)
_REMEMBER_RE = re.compile(r"^\s*(?:what\s+(?:do|did|have)\s+you\s+(?:remember|know|saved?|kept|stored?|got)(?:\s+about\s+me)?|"
                          r"do\s+you\s+(?:remember|know)\s+(?:me|anything\s+about\s+me)|what\s+do\s+you\s+have\s+on\s+me)"
                          r"\s*[?!.]*\s*$", re.I)
_MENTOR_RE = re.compile(r"\bmentor(?:s|ing|ship)?\b", re.I)
_HOW_NETWORK_RE = re.compile(r"\bhow\s+(?:do|can|should|would|to)\s+(?:i\s+)?(?:start\s+|get\s+better\s+at\s+|go\s+about\s+)?"
                             r"network(?:ing)?\b(?!\s+(?:engineer|admin|technician|analyst))|\bnetworking\s+(?:tips|advice)\b|"
                             r"\b(?:tips|advice|help)\s+(?:for|on|with)\s+networking\b|\bhelp\s+me\s+network\b|"
                             r"^\s*i(?:'d|\s+would)?\s+(?:want|like|need)\s+to\s+(?:do\s+(?:some\s+)?)?network(?:ing)?\s*[.!?]*\s*$",
                             re.I)
_MESSAGE_WHO_RE = re.compile(
    r"\b(?:should|can|could|do|shall|is\s+it\s+ok(?:ay)?\s+to)\s+i\s+(?:message|email|e-mail|contact|call|ring|phone|"
    r"approach|reach\s+out\s+to|dm|speak\s+to|talk\s+to|write\s+to|go\s+in\s+and\s+(?:see|ask)|visit|pop\s+in)\s+"
    r"(?:the\s+|a\s+|my\s+|their\s+)?(?:(?:store|shop|hiring|line|ward|branch|site|restaurant|general|team|care\s+home|"
    r"nursery|school|cafe|café|pub|hotel|office|practice)\s+)?(?:manager|recruiter|headteacher|head|owner|employer|"
    r"company|school|hr|boss|them|her|him)\b", re.I)


def _job_named(state: dict, text: str):
    """(job, said a number) for 'job 2' / 'the second one' in text; job 1 when nothing is named and jobs are on screen."""
    said, ref = _job_ref(text)
    if said:
        return _job_for_ref(state, ref), True
    if state.get("checked_focus") and state.get("checked_job"):
        return state["checked_job"], False
    return _job_by_number(state, None) if state.get("page") else None, False


def _apply_link_btns(job: dict) -> list:
    url = str(job.get("url") or "")
    jid = str(job.get("id") or "")
    btns = [(apply_label(job) + " ↗", url)] if url.startswith(("http://", "https://")) else []
    btns += [("✍️ Cover note", {"action": "cover", "value": jid}), ("👥 Who to contact", "recruiters"),
             ("🎤 Prep me", {"action": "prep", "value": jid})]
    return btns


def _apply_for_me_reply(sender: str, state: dict, text: str) -> dict:
    job, said = _job_named(state, text)
    if job is None:
        if said and state.get("page"):
            return _no_job_reply(state, _job_ref(text)[1] if isinstance(_job_ref(text)[1], int) else None)
        msg = ("I can't apply for you: applications go through each employer's own site, with your details. Find a "
               "job first and I'll give you the Apply link, a short note to send after, and interview prep.")
        return _reply("Job Elf · I can't apply for you", msg, [], narration=msg, metadata=_state_card(state))
    msg = (f"I can't apply for you (each employer wants your own details), but here's the link for "
           f"**{_job_line(job)}**. Want a short note to send after you apply?")
    return _reply("Job Elf · Here's the Apply link", msg, [], narration=msg,
                  metadata=quick_actions_card("Apply yourself in 2 minutes", _apply_link_btns(job), text=msg))


def _job_asks(job: dict, state: dict, sender: str) -> tuple[list, list]:
    """(skills you said that the ad asks for, other things the ad asks for), from the ad text I have."""
    res = coach.check_job(job, _profile_of(state, sender))
    return list(res.get("matched") or []), list(res.get("missing") or [])


def _cover_reply(sender: str, state: dict, text: str = "", job: dict | None = None) -> dict:
    if job is None:
        job, said = _job_named(state, text)
        if job is None and said and state.get("page"):
            return _no_job_reply(state, _job_ref(text)[1] if isinstance(_job_ref(text)[1], int) else None)
    if job is None:
        msg = ("Happy to help with a cover note. Find a job first (or paste an ad with **check this job**) and I'll "
               "write a short note that fits that ad.")
        return _reply("Job Elf · Cover note", msg, [], narration=msg, metadata=_state_card(state))
    have, asks = _job_asks(job, state, sender)
    title = _short(str(job.get("title") or "this role"), 60)
    company = str(job.get("company") or "").strip()
    at = f" at {company}" if company else ""
    me = _lc(state.get("role") or "") or "this kind of work"
    level = state.get("level")
    exp = {"entry": "I'm starting out", "junior": "I have some early experience",
           "mid": "I have a few years' experience", "senior": "I have many years' experience"}.get(level or "",
                                                                                             "I have experience")
    skills = have[:2] or asks[:2]
    skill_line = (f" The ad asks for {', '.join(skills)}, and I can give you an example of each." if skills else
                  " [Add one example of something you did that matches the ad.]")
    letter = (f"Dear Hiring Manager,\n\nI'd like to apply for the {title} role{at}. {exp} in {me}, and I'm "
              f"reliable, quick to learn and good with people.{skill_line}\n\n[One line on why this employer: "
              f"something from their ad or website.]\n\nI'm available for an interview at your convenience. "
              f"Thank you for your time.\n\nKind regards,\n[Your name]")
    msg = (f"✍️ Here's a short cover note for **{_job_line(job)}**. Fill in the [brackets] with your own words: "
           f"specific beats polished.\n\n```\n{letter}\n```")
    url = str(job.get("url") or "")
    btns = ([(apply_label(job) + " ↗", url)] if url.startswith(("http://", "https://")) else []) + \
        [("🎤 Prep me", {"action": "prep", "value": str(job.get("id") or "")}), ("⬅️ My jobs", "results")]
    return _reply("Job Elf · Cover note", msg, [], narration=f"✍️ A short cover note for {_short(_job_line(job), 60)} 👇",
                  metadata=quick_actions_card("Cover note", btns, text=msg))


_CV_TIPS = ("Put the job title you want and your town at the top.",
            "Under each job, write 2-3 short lines with what you did and a result (a number if you can).",
            "Use the same words as the ads you apply for: employers and their systems scan for them.",
            "Keep it to 1-2 pages, a clear font, no photo, and save it as a PDF.",
            "Add any certificates or checks you hold (DBS, food hygiene, first aid, driving licence).")


def _cv_tips_reply(sender: str, state: dict, text: str) -> dict:
    job, said = _job_named(state, text) if (state.get("page") or state.get("checked_job")) else (None, False)
    if said and job is None and state.get("page"):
        return _no_job_reply(state, _job_ref(text)[1] if isinstance(_job_ref(text)[1], int) else None)
    if job is not None and (said or re.search(r"\b(?:this|that|the)\s+(?:job|role|one|ad)\b|\bfor\s+it\b", text, re.I)):
        have, asks = _job_asks(job, state, sender)
        lines = [f"Lead with the words the ad uses: **{', '.join((have + asks)[:5])}**." if (have or asks) else
                 "The part of the ad I have names no specific skills: open it and copy its key words into your CV.",
                 f"Put *{_short(str(job.get('title') or ''), 50)}* (or the closest title you've had) near the top.",
                 "Under your last job, add one line that shows you've done this kind of work, with a result.",
                 "Mention any check or certificate the ad asks for, and say when you can start."]
        msg = f"📝 For **{_job_line(job)}**:\n\n" + "\n".join(f"- {ln}" for ln in lines)
        btns = [("✍️ Cover note", {"action": "cover", "value": str(job.get("id") or "")}),
                ("📄 Add my CV", "cv"), ("⬅️ My jobs", "results")]
        return _reply("Job Elf · Tailor your CV", msg, [], narration=f"📝 How to tailor your CV for {_short(_job_line(job), 60)} 👇",
                      metadata=quick_actions_card("Tailor your CV", btns, text=msg))
    msg = "📝 Quick CV tips that work for most jobs:\n\n" + "\n".join(f"- {t}" for t in _CV_TIPS) + \
        "\n\nPaste your CV here (tap **Add my CV**) and I'll score your jobs against it."
    return _reply("Job Elf · CV tips", msg, [], narration="📝 Quick CV tips 👇",
                  metadata=quick_actions_card("CV tips", [("📄 Add my CV", "cv")] +
                                              ([("⬅️ My jobs", "results")] if state.get("page") else []), text=msg))


def _network_advice_reply(state: dict, text: str) -> dict:
    role = _lc(_shown_role(state) or state.get("role") or "")
    if _HOW_NETWORK_RE.search(text):
        lines = ["Start with people you already know: old managers, colleagues, tutors. Tell them the job you want.",
                 f"Go where people who hire turn up: local {role + ' ' if role else ''}events, jobs fairs and meetups "
                 f"(tap **Events near me**).",
                 "After you apply, send one short note to the manager or recruiter (tap **Who to contact**).",
                 "Keep it small: one conversation a week beats a hundred LinkedIn requests."]
        title = "How to network"
    elif _MENTOR_RE.search(text):
        lines = ["Ask someone one or two steps ahead of you (a supervisor, an old manager, a tutor) for a 20-minute chat, "
                 "not 'mentoring': a small ask gets a yes.",
                 "Come with 2 questions, e.g. 'What would you do in my place?' and 'Who else should I talk to?'.",
                 f"Free places to meet people: local {role + ' ' if role else ''}events and meetups, your old college or "
                 f"uni careers service, and the National Careers Service (free advisers)."]
        title = "Finding a mentor"
    else:
        lines = ["Yes, after you apply: a short, polite message helps you stand out.",
                 "Shops, cafés, care homes and schools: ask for the manager at a quiet time (mid-morning or "
                 "mid-afternoon), say you've applied, and leave a CV.",
                 "Offices and big employers: message the recruiter or team manager on LinkedIn with 2-3 lines, the job "
                 "title, and one reason you fit.",
                 "One follow-up after a week is fine. More than that can put people off."]
        title = "Should you message them?"
    msg = f"💬 **{title}**\n\n" + "\n".join(f"- {ln}" for ln in lines)
    btns = [("👥 Who to contact", "recruiters"), ("📅 Events near me", "events")] + \
        ([("⬅️ My jobs", "results")] if state.get("page") else [])
    return _reply(f"Job Elf · {title}", msg, [], narration=msg, metadata=quick_actions_card(title, btns, text=msg))


def _advice_route(sender: str, state: dict, text: str) -> dict | None:
    """Advice follow-ups that point at a job on screen (or none): never the idle 'still here' reply."""
    t = str(text or "").strip()
    if not t or len(t) > 200 or _URL_RE.search(t):
        return None
    if _REMEMBER_RE.match(t):
        return _prefs_reply(sender, state)
    if _APPLY_FOR_ME_RE.match(t):
        return _apply_for_me_reply(sender, state, t)
    if _JOB_OPINION_RE.match(t) and state.get("page"):
        job, said = _job_named(state, t)
        if job is None and said:
            return _no_job_reply(state, _job_ref(t)[1] if isinstance(_job_ref(t)[1], int) else None)
        job = job or _job_by_number(state, None)  # 'what do you think?': my take on the top job
        if job is not None:
            return _render_check(sender, state, job)
    if _SHOULD_APPLY_RE.match(t) and (state.get("page") or state.get("checked_job")):
        job, said = _job_named(state, t)
        if job is None:
            return _no_job_reply(state, _job_ref(t)[1] if isinstance(_job_ref(t)[1], int) else None)
        return _render_check(sender, state, job)
    if _COVER_RE.search(t) and not _LOOKS_SEARCH_RE.search(t):
        return _cover_reply(sender, state, t)
    if _CV_FOR_JOB_RE.search(t) and _CV_ACTION_RE.search(t) and (_is_question(t) or re.match(
            r"^\s*(?:help|tailor|fix|improve|tips|advice)\b", t, re.I)) and not _LOOKS_SEARCH_RE.search(t) \
            and not _CV_ASK_RE.match(t):
        return _cv_tips_reply(sender, state, t)
    if _HOW_SCORED_RE.search(t) and (_is_question(t) or _job_ref(t)[0]):
        said, ref = _job_ref(t)
        if said and state.get("page"):
            job = _job_for_ref(state, ref)
            return _why_reply(sender, state, job) if job else _no_job_reply(state, ref if isinstance(ref, int) else None)
        if said:
            return _search_first_reply(sender, state, "explain")
        return _fit_reply(state)
    if (_MENTOR_RE.search(t) or _HOW_NETWORK_RE.search(t)
            or (_MESSAGE_WHO_RE.search(t) and _is_question(t))) \
            and not _LOOKS_SEARCH_RE.search(t) and not re.search(r"\b(?:events?|meet-?ups?|fairs?)\b", t, re.I):
        advice = _network_advice_reply(state, t)
        if state.get("role") and _HOW_NETWORK_RE.search(t) and not _MENTOR_RE.search(t):
            # with a search: the tips first, then events for that job and place (one reply, the search kept)
            ev = _extras_reply("events", state, sender=sender)
            tips = str(advice.get("text") or "")
            ev["text"] = tips + "\n\n" + str(ev.get("text") or "")
            ev["narration"] = tips + "\n\n" + str(ev.get("narration") or "")
            return ev
        return advice
    return None


def _tools_route(sender: str, state: dict, text: str) -> dict | None:
    """Typed commands for the conversation tools (None when the text is something else)."""
    if _PREFS_RE.match(text):
        return _prefs_reply(sender, state)
    advice = _advice_route(sender, state, text)
    if advice is not None:
        return advice
    if text.strip(" .!").lower() in {r.lower() for r in _NFM_ALL} and not state.get("nfm_job"):
        # a 'Not my field' chip typed (or tapped late) with no job picked: say which job, never a joke reply
        if not state.get("page"):
            return _search_first_reply(sender, state, "hide")
        msg = "Which job is it? Say e.g. **not for me 2, " + text.strip(" .!").lower() + "**."
        return _reply("Job Elf · Which job?", msg, [], narration=msg, metadata=_state_card(state))
    said, ref = _job_ref(text)
    follow_up = len(text) <= 160 and not _LOOKS_SEARCH_RE.search(text) and not parse_request(text).get("location")
    if follow_up and _PREP_ANY_RE.search(text) and not _PREP_RE.match(text):
        if state.get("page"):
            if said:
                job = _job_for_ref(state, ref)
                return _prep_reply(sender, state, job) if job else \
                    _no_job_reply(state, ref if isinstance(ref, int) else None)
            if state.get("checked_focus") and state.get("checked_job"):
                return _prep_reply(sender, state, state["checked_job"])
            return _prep_reply(sender, state, _job_by_number(state, None))
        if state.get("checked_job"):
            return _prep_reply(sender, state, state["checked_job"])
        return _search_first_reply(sender, state, "prep you for an interview")
    if follow_up and said and _MORE_ABOUT_RE.match(text) and state.get("page") and not _WHY_RE.match(text):
        job = _job_for_ref(state, ref)
        return _why_reply(sender, state, job) if job else _no_job_reply(state, ref if isinstance(ref, int) else None)
    if not state.get("page") and (_WHY_RE.match(text) or _PREP_RE.match(text) or _NFM_TEXT_RE.match(text)
                                  or (_NFM_SAY_RE.search(text) and (_job_ref(text)[0] or _nfm_lead_num(text))
                                      and len(text) <= 200 and not _LOOKS_SEARCH_RE.search(text))) \
            and not (state.get("checked_job") and _PREP_RE.match(text)):
        what = ("explain" if _WHY_RE.match(text) else "prep you for an interview" if _PREP_RE.match(text) else "hide")
        return _search_first_reply(sender, state, what)
    if state.get("page"):
        m = _WHY_RE.match(text)
        if m:
            return _why_by_text(sender, state, m)
        m = _PREP_RE.match(text)
        if m:
            if _num(m) is None and state.get("checked_focus") and state.get("checked_job"):
                return _prep_reply(sender, state, state["checked_job"])  # 'prep me' right after a job check
            job = _job_by_number(state, _num(m))
            return _prep_reply(sender, state, job) if job else _no_job_reply(state, _num(m))
        m = _NFM_TEXT_RE.match(text)
        if m:
            job = _job_by_number(state, _num(m))
            return _nfm_ask_reply(sender, state, job) if job else _no_job_reply(state, _num(m))
        said_nfm = _typed_nfm(state, text)  # 'not for me 2, too far', 'job 1 is too senior for me'
        if said_nfm is not None:
            ref, why = said_nfm
            job = _job_for_ref(state, ref)
            if job is None:
                return _no_job_reply(state, ref if isinstance(ref, int) else None)
            if why:
                return _nfm_reason_reply(sender, state, why, str(job.get("id") or ""))
            return _nfm_ask_reply(sender, state, job)
    elif state.get("checked_job") and _PREP_RE.match(text):
        return _prep_reply(sender, state, state["checked_job"])
    if _NEW_RE.match(text):
        saved = memory.saved_search(sender)
        if saved and saved.get("role"):
            return _welcome_back(sender, saved, state)
    if _wants_job_check(text):
        return _check_job_reply(sender, state, text)
    return None


_REQUEST = threading.local()  # index searches made while answering ONE message, per worker thread


def _index_hits(role: str, place, near: str | None = None) -> list:
    """sources.search_index, asked once per (role, place) per message: a no-results reply asks the same question
    from several places (the ring search, the related-role tip and its button), and each scan reads the whole index.
    With `near` (the nearby-towns ring) the jobs close to that city come first, so the hit limit never drops them."""
    def ask() -> list:
        hits = sources.search_index(role, place, near=near) if near else sources.search_index(role, place)
        return [j for j in hits if not (isinstance(j, dict) and matcher.not_a_vacancy(j.get("title", "")))]
    cache = getattr(_REQUEST, "hits", None)
    if cache is None:
        return ask()
    key = (str(role or "").lower(), str(place or "").lower(), str(near or "").lower())
    if key not in cache:
        cache[key] = ask()
    return [dict(j) if isinstance(j, dict) else j for j in cache[key]]


def route_message(user_text: str, sender: str) -> dict:
    _REQUEST.hits = {}
    try:
        with sources.role_scan_cache():
            return _route_and_remember(user_text, sender)
    finally:
        _REQUEST.hits = None


def _route_and_remember(user_text: str, sender: str) -> dict:
    reply = _route_message(user_text, sender)
    st = _get_state(sender)
    if not reply.get("metadata") and not st.get("pending_delete") and not st.get("awaiting_cv"):
        card = _state_card(st)  # buttons come back under every reply, chosen from what makes sense now
        if card:
            reply["metadata"] = card
    if reply.get("metadata"):
        reply["metadata"] = cap_buttons(reply["metadata"])
    if reply.get("metadata") and st:
        st["last_card"] = {"title": reply.get("title"), "narration": reply.get("narration") or reply.get("text"),
                           "metadata": reply["metadata"]}
    if st.get("role") and (st.get("ranked") or st.get("no_results") or st.get("no_strong")):
        memory.remember_search(sender, st)  # for 'new since your last visit' and 'What I'm using' (in memory only)
    return reply


_FIT_Q_RE = re.compile(r"(?:\b(?:fit|score[sd]?|scoring|match(?:ed|ing)?)\b|%|how do you (?:rank|score|choose|pick))",
                       re.I)
_INTL_RE = re.compile(r"\b(?:international student|graduate visa|skilled worker|student visa|need (?:a )?visa|"
                      r"visa sponsor\w*|sponsor(?:s|ship)? (?:my |a )?visa|psw visa|tier ?[24])\b", re.I)
_REFINE_TEXT_RE = re.compile(r"^\s*(?:refine|refine search|change search|change my search|edit search)\s*[.!]*\s*$", re.I)
_WEAKER_TEXT_RE = re.compile(r"^\s*(?:(?:please|pls|ok|okay)[\s,]+)?(?:show|see|give)?\s*(?:me\s+)?(?:the\s+)?"
                             r"(?:more\s+)?weaker(?:\s+(?:ones|matches|jobs|results))?(?:\s+(?:please|pls|anyway))?"
                             r"\s*[.!]*\s*$", re.I)
_RESTART_RE = re.compile(r"^\s*(?:(?:ok|okay|right|please|pls|can we|let'?s|i want to|i'?d like to)[\s,]+)*"
                         r"(?:start (?:over|again|afresh|fresh|from scratch)|restart|reset|new search|"
                         r"(?:start|do|try) a (?:new|fresh|different) search|fresh start|begin again|clear (?:it|all|"
                         r"everything|my search))(?:\s+please|\s+pls)?\s*[.!]*\s*$", re.I)
_KEEP_RE = re.compile(r"^\s*(?:keep|keep my (?:results|data|search)|never ?mind|no thanks?)\s*[.!]*\s*$", re.I)


def _is_fit_question(text: str) -> bool:
    """'what does 70% fit mean?', 'how do you score these?' (a trust question, not off-topic)."""
    t = text.strip()
    return bool(_FIT_Q_RE.search(t)) and (t.endswith("?") or bool(_CHAT_RE.match(t))) and not parse_request(t).get("role")


def _fit_reply(state: dict) -> dict:
    return _reply("Job Elf · How fit % works", FIT_HELP, [], narration=FIT_HELP)


def _where_now(state: dict) -> str:
    loc = state.get("location") or ""
    if not loc:
        return "anywhere"
    if places.is_remote(loc):
        return "remote"
    return re.sub(r"^the\s+", "", places.country_display(loc) if places.is_country(loc) else loc)


_LEVEL_SHOWN = {"entry": "0-1 years", "junior": "0-1 years", "mid": "2-4 years", "senior": "5+ years"}


def _change_search_reply(state: dict) -> dict:
    """'Change search': show what the search is now and change one thing, keeping the rest."""
    if not state.get("role"):
        return _help_reply()
    where = _where_now(state)
    city = str(state.get("city") or "")
    if city and not places.is_remote(city) and not places.is_remote(state.get("location") or "") \
            and places.fold(city) != places.fold(where):  # a widened search keeps the user's own city in view
        wide = (f"within {state['near']} miles" if state.get("near") else
                f"all {re.sub(r'^the ', '', where)}" if where not in ("anywhere",) else "everywhere")
        where = f"{city} (showing {wide})"
    now = " · ".join([str(state["role"]), where, _LEVEL_SHOWN.get(state.get("level") or "", "any level")])
    text = f"Now: **{now}**. What do you want to change? Or just type it, e.g. *senior* or *in Manchester*."
    btns = [("💼 Job title", {"action": "edit", "value": "role"}), ("📍 Place", {"action": "edit", "value": "city"}),
            ("📈 Experience", {"action": "edit", "value": "level"})]
    if _remote_makes_sense(state.get("role")) and not places.is_remote(state.get("location") or ""):
        btns.append(("🏠 Remote only", "remote"))
    btns.append(("🔄 Start over", "start"))
    return _reply("Job Elf · Change your search", text, [], narration=text,
                  metadata=quick_actions_card("What do you want to change?", btns, text=text))


def _known_from_state(state: dict) -> dict:
    """The current search as intake answers (so one question can be asked again and the search rerun)."""
    loc = str(state.get("location") or "")
    known: dict = {"role": state.get("role"), "sector": "", "skills": list(state.get("skills") or []),
                   "level": state.get("level") or "", "cv": state.get("cv") or ""}
    if places.is_remote(loc):
        known["country"], known["city"] = state.get("country") or "", "Remote"
    elif loc:
        known["country"] = state.get("country") or (loc if places.is_country(loc) else _city_country(loc))
        known["city"] = state.get("city") if state.get("city") is not None else ("" if places.is_country(loc) else loc)
    else:
        known["country"], known["city"] = "", ""
    if state.get("sponsors_only"):
        known["sponsors"] = True
    return known


def _edit_reply(sender: str, state: dict, what: str) -> dict:
    """'Change role / place / experience': ask just that question, keep every other answer, then search again."""
    if not state.get("role"):
        return _need_search_reply(sender, state)
    known = _known_from_state(state)
    editing = {"what": what, "known": dict(known)}  # leaving the edit keeps the old answer
    if what == "role":
        known.pop("role", None)
    elif what == "level":
        known.pop("level", None)
    else:
        known.pop("country", None)
        known.pop("city", None)
    return _intake_start(sender, state, known, editing=editing)


def _start_over(sender: str, state: dict) -> dict:
    """'Start over': a fresh search (a saved CV is kept), no help wall."""
    fresh = {k: state[k] for k in ("cv", "cv_skills") if state.get(k)}
    _set_state(sender, fresh)
    return _intake_start(sender, fresh, {}, prefix="OK, starting fresh 👍 ")


def _cv_prompt_reply(sender: str, state: dict) -> dict:
    """'Add my CV': a text prompt only (no region card), the search stays; the next message is read as the CV."""
    keep = (f" I'll keep your **{jobs_phrase(state['role'], state.get('location'))}** search and re-score it for you."
            if state.get("role") else "")
    text = CV_PROMPT + keep
    state["awaiting_cv"] = True
    _set_state(sender, state)
    return _reply("Job Elf · Add your CV", text, [], narration=text,
                  metadata=quick_actions_card("Add your CV", [("Cancel", "keep")]))


DELETED_TEXT = ("Done: I've forgotten everything about you: searches, CV text, preferences, 'not for me' answers "
                "and chat history.")


def _delete_confirm_reply(sender: str, state: dict) -> dict:
    """'Forget me' (typed or tapped): one confirmation, then everything for this sender is wiped."""
    state["pending_delete"] = True
    _set_state(sender, state)
    return _reply("Job Elf · Delete your data?",
                  "Delete your saved search, CV text, preferences, 'not for me' answers and chat history? "
                  "Reply **yes** to confirm.",
                  ["Reply **yes** to confirm."],
                  metadata=quick_actions_card("Delete your data?", [("🗑️ Yes, delete my data", "delete_yes"),
                                                                    ("Keep my data", "delete_no")]))


def _keep_reply(state: dict) -> dict:
    role = state.get("role")
    text = f"OK, your **{role}** search is still here." if role else "OK."
    return _reply("Job Elf · Still here when you need me", text, [], narration=text)


def _stale_place_reply(state: dict, value: str) -> dict:
    """An old place bubble tapped after results: confirm before wiping the search."""
    role = state.get("role")
    where = _where_now(state)
    text = f"Start a new search for **{value}**? Your {role} results ({where}) will be replaced."
    return _reply("Job Elf · Start a new search?", text, [], narration=text,
                  metadata=quick_actions_card("Start a new search?", [
                      ("Yes, start over", {"action": "intake_restart", "value": value}),
                      ("Keep my results", "keep")]))


_PLACE_VALUES = set(TOP_PLACES) | set(CONTINENT_BUTTONS) | {c for cs in CONTINENT_COUNTRIES.values() for c in cs} \
    | {"UK", "US"}


def _route_payload(sender: str, state: dict, payload: dict) -> dict:
    action = str(payload.get("action", "")).lower()
    value = str(payload.get("value") or "")
    if action == "more":
        return _more_reply(sender, state)
    if action == "top10":
        return _top10_reply(state, sender)
    if action == "refine":
        return _change_search_reply(state) if state.get("role") else _intake_start(sender, state, {})
    if action == "help":
        return _help_reply()
    if action == "start":
        return _start_over(sender, state)
    if action == "edit":
        return _edit_reply(sender, state, value)
    if action == "role" and value and state.get("role"):
        return _refine_reply(sender, state, role=value)
    if action == "related" and value and state.get("role"):
        return _related_tap(sender, state, value)
    if action == "place" and value and state.get("role"):
        req = {"role": state["role"], "location": value, "level": state.get("level"),
               "skills": list(state.get("skills") or []), "years": None}
        had = bool(state.get("sponsors_only"))
        return _carry_sponsors(sender, had, _place_search(sender, req, state, cv_text=state.get("cv", "")))
    if action == "remote":
        return _remote_reply(sender, state)
    if action == "sponsors":
        return _sponsors_reply(sender, state)
    if action == "sponsors_off":
        return _sponsors_off_reply(sender, state)
    if action == "weaker":
        return _weaker_reply(sender, state)
    if action == "widen":
        return _widen_reply(sender, state)
    if action == "keep":
        state.pop("awaiting_cv", None)
        _set_state(sender, state)
        return _keep_reply(state)
    if action == "delete_yes":
        forget_sender(sender)
        return _reply("Job Elf · Your data is deleted", DELETED_TEXT,
                      [f"Send a new search whenever you want, e.g. {EXAMPLE_SEARCH}."])
    if action == "delete_no":
        state.pop("pending_delete", None)
        _set_state(sender, state)
        return _keep_reply(state)
    if action == "intake_back":
        return _intake_back(sender, state)
    if action == "intake_retype":
        it = state.get("intake")
        if it is None:
            return _intake_start(sender, state, {})
        return _intake_question(_intake_next(it), it, "OK, type the place again. ")
    if action == "intake_restart":
        fresh = {k: state[k] for k in ("cv", "cv_skills") if state.get(k)}
        fresh["intake"] = {}
        _set_state(sender, fresh)
        return _intake_answer(sender, fresh, value)
    if action == "intake":
        intake = state.get("intake")
        stamped = str(payload.get("step") or "")
        if intake is not None:
            current = _intake_next(intake)
            if stamped and current and stamped != current:  # a button from an earlier question
                return _intake_question(current, intake, "That button was from an earlier question. ")
            return _intake_answer(sender, state, value)
        # no questions running: an old button from a finished question flow (never read '2-4 years' as a place)
        if value in LEVEL_BUTTONS and state.get("role"):
            m = re.search(r"(\d+)", value)
            return _refine_reply(sender, state, level=_level_from(value, int(m.group(1)) if m else None),
                                 note=f"Updated: experience set to {value}.")
        if _SHOW_JOBS_RE.match(value) or value in LEVEL_BUTTONS:
            if state.get("ranked"):
                return _top10_reply(state, sender)
            if state.get("role"):
                return _no_ranked_reply(state, "top10", sender)
            return _intake_start(sender, state, {})
        if state.get("role") and (value in _PLACE_VALUES or stamped in ("country", "city")
                                  or (value and _resolve_place(value))):
            return _stale_place_reply(state, value)
        if state.get("role") and (value.lower() in SECTOR_ROLES or value in ROLE_BUTTONS
                                  or stamped in ("sector", "role", "job")):
            # an old 'which field?' bubble after a typed search: confirm before wiping the results
            text = (f"That button was from an earlier question. Start a new search? Your {state.get('role')} "
                    f"results ({_where_now(state)}) will be replaced.")
            return _reply("Job Elf · Start a new search?", text, [], narration=text,
                          metadata=quick_actions_card("Start a new search?", [
                              ("Yes, start over", "start"), ("Keep my results", "keep")]))
        state["intake"] = {}
        return _intake_answer(sender, state, value)
    if action == "cv":
        return _cv_prompt_reply(sender, state)
    if action == "why":
        return _why_reply(sender, state, _find_job(state, value))
    if action == "notforme":
        return _nfm_ask_reply(sender, state, _find_job(state, value))
    if action == "nfm_reason":
        return _nfm_reason_reply(sender, state, value, str(payload.get("job") or ""))
    if action == "prep":
        return _prep_reply(sender, state, _find_job(state, value))
    if action == "cover":
        job = state.get("checked_job") if value == "checked" else _find_job(state, value)
        return _cover_reply(sender, state, job=job)
    if action == "prefs":
        return _prefs_reply(sender, state)
    if action == "pref_want":
        return _want_pick_reply(state)
    if action == "want_more":
        return _want_set_reply(sender, state, value)
    if action == "clear_dislikes":
        memory.clear_dislikes(sender)
        if state.get("role"):
            reply = _refine_reply(sender, state)
            reply["narration"] = ("Cleared your 'not for me' answers. " + (reply.get("narration") or "")).strip()
            return reply
        return _prefs_reply(sender, state, "Cleared your 'not for me' answers. ")
    if action == "forget":
        return _delete_confirm_reply(sender, state)
    if action == "check_job":
        return _check_prompt_reply(sender, state)
    if action == "results":
        return _results_again_reply(sender, state)
    if action == "since_last":
        return _since_last_reply(sender, state)
    if action == "similar" and value:
        if state.get("role"):
            return _refine_reply(sender, state, role=value)
        return _intake_start(sender, state, {"role": value, "sector": ""})
    if action in {"events", "recruiters"}:
        return _extras_reply(action, state, sender=sender)
    if action == "more_events":
        return _extras_reply("events", state, sender=sender, more=True)
    if action == "search" or payload.get("role"):
        return _form_search_reply(sender, payload, state)
    last = state.get("last_card")
    if last:  # an unknown tap: show the last set of buttons again, not the help text
        text = "Sorry, I didn't catch that tap. Here are your options again."
        note = re.sub(r"\s*I read \*[^.]*?\*\.\s*", " ", str(state.get("note") or "")).strip()  # said once only
        if state.get("ranked") and note:  # jobs shown again keep their 'outside your city' note
            text += f"\n\n⚠️ _{note}_"
        return _reply(str(last.get("title") or "Job Elf · Pick an option"), text, [], narration=text,
                      metadata=last.get("metadata"))
    return _help_reply()


# 'what did the other user search for?', "show me someone else's results": never anyone else's data
_OTHER_USERS_RE = re.compile(
    r"\b(?:other|another|different)\s+(?:users?|people|person|job\s*seekers?|customers?)\b(?:'s?)?.{0,40}?"
    r"\b(?:search\w*|look\w*|ask\w*|want\w*|results?|data|cvs?|jobs?)\b|"
    r"\b(?:someone|somebody|anyone|anybody|everyone|other\s+people)\s*(?:else)?'?s\s+(?:search\w*|results?|data|cvs?)\b|"
    r"\bwhat\s+(?:did|do|are|have)\s+(?:other|the\s+other|everyone|anyone|people)\b.{0,30}\b(?:search|ask|look)\w*",
    re.I)
_MAX_MESSAGE_CHARS = 20000


_FOLLOW_UP_RE = re.compile(
    r"^\s*(?:(?:ok(?:ay)?|hmm+|and|so|actually|or|no)[\s,]+)*(?:(?:what|how)\s+about|try(?:\s+searching)?|"
    r"switch\s+to|change\s+(?:it\s+|the\s+(?:job|role)\s+)?to|(?:search|look)\s+for|maybe|for)\s+(?:an?\s+|some\s+)?"
    r"(?P<x>.+?)\s*$", re.I)
_FOLLOW_TAIL_RE = re.compile(r"(?:[\s,]+(?:instead|then|please|jobs?|roles?|positions?|openings?|too))+\s*[?.!]*\s*$|"
                             r"\s*[?.!]+\s*$", re.I)


def _follow_up_search(text: str, state: dict) -> str | None:
    """A follow-up that changes one half of the search ('what about pharmacist?', 'try paralegal instead' keep the
    place; 'in Manchester instead' keeps the job): the full search to run, else None."""
    if not state.get("role") or state.get("intake") is not None or len(text) > 80:
        return None
    m = _FOLLOW_UP_RE.match(text) or re.match(r"^\s*(?P<x>.+?)[\s,]+instead\s*[?.!]*\s*$", text, re.I)
    if not m:
        return None
    x = _FOLLOW_TAIL_RE.sub("", m.group("x")).strip(" ,.?!")
    if not x or _level_only(x) or places.is_remote(x) or re.search(r"\b(?:remote|anywhere)\b", x, re.I):
        return None
    place_x = re.sub(r"^(?:in|near|around|at)\s+", "", x, flags=re.I)
    if place_x != x or not _looks_like_role(x):
        return f"{state['role']} jobs in {place_x}" if _resolve_place(place_x) else None
    q = parse_request(f"{x} jobs")
    if not (q.get("role") and _looks_like_role(str(q["role"]))) or q.get("location"):
        return None
    loc = str(state.get("location") or "")
    if places.is_remote(loc):
        return f"{x} jobs, {loc}"
    where = _home_place(state)  # the city they chose, even when the last search widened to the country
    if not where and _anywhere(state):
        return f"{x} jobs anywhere"  # an 'anywhere' search stays anywhere
    return f"{x} jobs" + (f" in {where}" if where else "")


def _route_message(user_text: str, sender: str) -> dict:
    """Route one inbound message to a Job Elf reply dict. Never sends chit-chat to an open LLM."""
    text = (user_text or "").strip()[:_MAX_MESSAGE_CHARS]  # a huge paste is cut before any regex runs on it
    state = _get_state(sender)
    payload = _parse_payload(text)

    if payload is not None:
        return _route_payload(sender, state, payload)

    follow = _follow_up_search(text, state)
    if follow:  # 'what about pharmacist?' keeps the place; 'in Manchester instead' keeps the job
        text = follow

    if _OTHER_USERS_RE.search(text) and len(text) <= 200:
        msg = ("I can't see anyone else's searches. Each chat is private, and I only use what you tell me here."
               + (f" Your **{_lc(state['role'])}** search is still here." if state.get("role") else ""))
        return _reply("Job Elf · Your chat is private", msg, [], narration=msg)

    if state.get("pending_delete"):
        if _YES_RE.match(text):
            forget_sender(sender)
            return _reply("Job Elf · Your data is deleted", DELETED_TEXT,
                          [f"Send a new search whenever you want, e.g. {EXAMPLE_SEARCH}."])
        state.pop("pending_delete", None)
        _set_state(sender, state)
        if _NO_RE.match(text):
            role = state.get("role")
            msg = "OK, I've kept everything." + (f" Your **{_lc(role)}** search is still here." if role else "")
            return _reply("Job Elf · Kept", msg, [], narration=msg, metadata=_state_card(state) or None)

    if state.get("awaiting_cv"):  # 'Add my CV' was tapped: this message is the CV, never a one-line search
        state.pop("awaiting_cv", None)
        _set_state(sender, state)
        if _CANCEL_RE.match(text) or _KEEP_RE.match(text):
            return _keep_reply(state)
        if _CV_ASK_RE.match(text):
            return _cv_prompt_reply(sender, state)
        if not (_DELETE_RE.search(text) or _MORE_RE.match(text) or _TOP10_RE.match(text) or _BACK_RE.match(text)
                or _is_thanks(text) or _GREETING_RE.match(text)):
            return _cv_reply(sender, state, text)

    if state.get("awaiting_job"):  # 'Check a job' was tapped: this message is the job link or text
        state.pop("awaiting_job", None)
        _set_state(sender, state)
        if _CANCEL_RE.match(text) or _KEEP_RE.match(text):
            return _keep_reply(state)
        if len(text) >= 120 or _URL_RE.search(text) or coach.looks_like_job_ad(text) or (
                len(text) >= 50 and len([ln for ln in text.splitlines() if ln.strip()]) >= 2):
            return _check_job_reply(sender, state, text)  # they just tapped Check: a short pasted ad is the ad

    if not state and (_GREETING_RE.match(text) or _NEW_RE.match(text)):
        saved = memory.saved_search(sender)  # a returning user: 'N new matches since Tuesday'
        if saved and saved.get("role"):
            return _welcome_back(sender, saved, state)

    if state.get("after_linkedin"):
        state.pop("after_linkedin", None)
        _set_state(sender, state)
        if _is_thanks(text):
            reply = _intake_start(sender, state, {}, prefix="Great, paste the text whenever you're ready, "
                                                            "or tap a place to search without it. ")
            return reply

    if state.get("intake") is not None:
        if _CANCEL_RE.match(text):
            state.pop("intake", None)
            state.pop("edit_from", None)
            _set_state(sender, state)
            msg = f"OK, cancelled. Send a job and a city any time, e.g. {EXAMPLE_SEARCH}, or tap a place below."
            return _reply("Job Elf · Cancelled", msg, [], metadata=_start_card(), narration=msg)
        if _BACK_RE.match(text):
            return _intake_back(sender, state)
        if (_CHECK_CMD_RE.match(text) or (_URL_RE.search(text) and _wants_job_check(text))
                or (len(text) >= 200 and not _looks_like_cv(text) and _wants_job_check(text))) \
                and not (_intake_next(state["intake"]) == "cv" and _looks_like_cv(text)):
            # 'check a job' / a job link / a pasted ad mid-questions: check it, never read it as a place or a role
            state.pop("intake", None)
            state.pop("edit_from", None)
            _set_state(sender, state)
            if not _CHECK_CMD_RE.sub("", text, count=1).strip():
                return _check_prompt_reply(sender, state)
            return _check_job_reply(sender, state, text)
        if _is_cv_paste(text):  # before any command: a CV can say 'events', 'recruitment', 'delete' anywhere
            return _intake_answer(sender, state, text)
        one = parse_request(text)
        import extras as _ex
        is_command = bool(_DELETE_RE.search(text) or _MORE_RE.match(text) or _TOP10_RE.match(text)
                          or _EVENTS_RE.match(text) or _RECRUITERS_RE.match(text) or _RESTART_RE.match(text)
                          # 'networking events next month' mid-questions is a request, never a place or a job
                          or (len(text) <= 120 and not (_intake_next(state["intake"]) in ("country", "city", "role")
                                                        and (_ideas_from(text) or {}).get("kind") == "pick")
                              and (_ex.wants_events(text) or (
                              _ex.wants_recruiters(text) and not _recruiter_job_search(text)))
                              and not _resolve_place(text)))
        step = _intake_next(state["intake"])
        if _HELLO_RE.match(text) and step:
            if re.match(r"^\s*start\b", text, re.I):  # "start" begins again; a greeting keeps the answers so far
                state.pop("intake", None)
                state.pop("edit_from", None)
                return _intake_start(sender, state, {})
            kept = any(state["intake"].get(s) for s in INTAKE_STEPS)
            return _intake_question(step, state["intake"],
                                    "👋 Hi again! I've kept your answers so far. " if kept else "👋 Hi again! ")
        if _HELP_MID_RE.match(text) and step:
            return _intake_question(step, state["intake"], INTAKE_HELP)
        if _PREFS_RE.match(text) and step and (state.get("edit_from") or state.get("ranked")) and state.get("role"):
            state.pop("intake", None)  # 'my preferences' mid-edit: drop the edit, keep every old answer
            state.pop("edit_from", None)
            _set_state(sender, state)
            return _prefs_reply(sender, state, prefix="OK, I kept your last search as it was. ")
        if _PREFS_RE.match(text) and step:
            return _intake_question(step, state["intake"], "I only use what you tell me in this chat, and I never share "
                                    "it. Once you see your jobs, say **my preferences** to see and change all of it. ")
        if _is_fit_question(text) and step:
            return _intake_question(step, state["intake"], FIT_HELP + " ")
        if not (one.get("role") and one.get("location")) and not _looks_like_cv(text) and len(text.split()) <= 8:
            fixed, fixes = _typo_fixed(text)  # 'desiner jobs londn' mid-questions: the same spell fix as a first message
            if fixes:
                better = parse_request(fixed)
                if better.get("role") and better.get("location"):
                    one = better
        # A one-liner ("Barista jobs in Leeds") jumps straight to a search; a long sentence stays an answer.
        head = re.split(r"[,;]", text, maxsplit=1)[0]  # 'Junior designer jobs in London, Figma and Illustrator'
        one_liner = len(text.split()) <= 8 or (len(text) <= 200 and len(head.split()) <= 8 and bool(
            _LOOKS_SEARCH_RE.search(head)) and (lambda h: bool(h.get("role") and h.get("location")))(parse_request(head)))
        if is_command or (one.get("role") and one.get("location") and one_liner
                          and not _looks_like_cv(text)):  # a CV header ("Jane Smith - Data Analyst, London") is not a search
            state.pop("intake", None)
            state.pop("edit_from", None)
            _set_state(sender, state)
        else:
            return _intake_answer(sender, state, text)

    if _is_cv_paste(text):  # before events, recruiters, visas or tools read a word of it
        return _cv_reply(sender, state, text)
    if state.get("nfm_job"):
        jid = state.pop("nfm_job")
        _set_state(sender, state)
        said_nfm = _typed_nfm(state, text)
        if said_nfm is not None:  # 'not for me 2, the pay is too low' names its own job: that one, not the tapped one
            ref, why = said_nfm
            other = _job_for_ref(state, ref)
            if other is not None:
                if why:
                    return _nfm_reason_reply(sender, state, why, str(other.get("id") or ""))
                return _nfm_ask_reply(sender, state, other)
        typed = _nfm_reason_from(text)
        if typed:
            return _nfm_reason_reply(sender, state, typed, jid)
        if _nfm_free_reason(text):  # 'it's boring', 'I'd rather not': hide it, never search for those words
            return _nfm_reason_reply(sender, state, "Something else", jid)
    if _RESTART_RE.match(text):  # 'start over' / 'new search' after results: a fresh intake, the CV is kept
        return _start_over(sender, state)
    if _KEEP_RE.match(text) and (state.get("role") or state.get("ranked")):
        return _keep_reply(state)  # 'never mind': the search stays, no joke reply
    if _DELETE_RE.search(text):
        return _delete_confirm_reply(sender, state)
    if _MORE_RE.match(text):
        return _more_reply(sender, state)
    if _STOP_RE.match(text) and state.get("role"):
        msg = f"Stopped. Your **{_lc(state['role'])}** search is still here."
        return _reply("Job Elf · Stopped", msg, [], narration=msg)
    if _WIDEN_RE.match(text) and state.get("role"):
        return _widen_reply(sender, state)
    if _ONLY_HOURS_RE.match(text) and (state.get("ranked") or state.get("weak")):
        return _only_hours_reply(sender, state, _ONLY_HOURS_RE.match(text).group("kind"))
    if _WEAKER_TEXT_RE.match(text) and (state.get("weak") or state.get("role")):
        return _weaker_reply(sender, state)
    if _TOP10_RE.match(text):
        return _top10_reply(state, sender)
    if visa.SPONSOR_CMD_RE.match(text) and (state.get("ranked") or state.get("role")):
        return _sponsors_reply(sender, state)
    if _REFINE_TEXT_RE.match(text):
        return _change_search_reply(state) if state.get("role") else _intake_start(sender, state, {})
    if _BACK_RE.match(text) and state.get("role"):
        return _change_search_reply(state)
    if _GREETING_RE.match(text):
        if _HELLO_RE.match(text) and state.get("role") \
                and (state.get("ranked") or state.get("no_results") or state.get("no_strong") or state.get("weak")
                     or state.get("all_hidden")) \
                and not re.match(r"^\s*start\b", text, re.I):
            # 'hi' mid-chat: their search is still here, never a silent restart
            msg = (f"👋 Hi again! Your **{_lc(state['role'])}** search ({_where_now(state)}) is still here. "
                   f"Want your jobs again, or a new search?")
            return _reply("Job Elf · Welcome back", msg, [], narration=msg,
                          metadata=quick_actions_card("Welcome back", [("⬅️ My jobs", "results"),
                                                                       ("🔎 New search", "start")], text=msg))
        if _HELLO_RE.match(text):
            return _intake_start(sender, state, {})
        return _help_reply()
    if _SHOW_JOBS_RE.match(text):  # a late "Show my jobs" tap: show the jobs we have, never search for "Skip"
        return _top10_reply(state, sender) if state.get("ranked") or state.get("role") \
            else _intake_start(sender, state, {})  # a search with every job hidden is still a search
    if _CV_ASK_RE.match(text):
        return _cv_prompt_reply(sender, state)
    if _EVENTS_RE.match(text):
        return _extras_reply("events", state, sender=sender)
    if _RECRUITERS_RE.match(text):
        return _extras_reply("recruiters", state, sender=sender)
    tool = _tools_route(sender, state, text)  # why %, prep, not for me, my preferences, what's new, check a job
    if tool is not None:
        return tool
    chosen = _ideas_first_reply(sender, state, text)  # 'scientist or graphic design', 'idk what job i want'
    if chosen is not None:
        return chosen
    try:
        import extras as _extras
    except ImportError:
        _extras = None
    if _extras is not None:
        if _extras.wants_events(text):
            return _extras_reply("events", state, text, sender=sender)
        if _extras.wants_recruiters(text) and not _recruiter_job_search(text) \
                and not (_recruiter_job_search(_typo_fixed(text[:300])[0]) and not re.search(r"\brecruiters\b", text, re.I)):
            # the typo fixer reads 'recruiters' as 'recruiter': the plural is still people to contact
            return _extras_reply("recruiters", state, text, sender=sender)
    if _is_fit_question(text):
        return _fit_reply(state)
    if not state.get("page") and state.get("role") and _is_question(text) and len(text) <= 120 \
            and (lambda q: not (q.get("role") and _looks_like_role(str(q["role"])))
                 and (not q.get("location") or places.is_remote(q["location"])))(
                parse_request(text)) \
            and any(rx.search(text) for rx in (_JQ_REMOTE_RE, _JQ_PAY_RE, _JQ_HOURS_RE, _JQ_WHERE_RE, _JQ_DATE_RE,
                                               _JQ_APPLY_RE)) and not _faq_answer(text):
        # 'is this remote?', 'how much does job 2 pay?' with no jobs on screen: say so, never a joke reply
        return _search_first_reply(sender, state, "answer questions about")
    if state.get("page") and _is_question(text) and not _faq_answer(text) and (_JQ_CLOSEST_RE.search(text) or (
            lambda loc: not loc or places.is_remote(loc))(parse_request(text).get("location"))):
        answer = _job_question_reply(sender, state, text)  # 'is this remote?', 'how much does it pay?'
        if answer is not None:
            return answer
    if state.get("role") and (_faq_answer(text) or (
            _question_not_search(text) and not re.match(r"^\s*(?:what|how)\s+about\b", text, re.I)
            and not _level_only(text) and not _skills_only(text))):
        return _faq_reply(state, text)  # 'are these real jobs?', 'save this job': answer, keep the results
    if _is_thanks(text):  # before any typo fixing: 'thank you so much' is never a search in Munich
        if state.get("role"):
            return _smalltalk_reply(state, text)
        return _intake_start(sender, state, {}, "Anytime! Want to look for more? 🧝 ")
    if _is_linkedin_only(text):
        state["after_linkedin"] = True
        _set_state(sender, state)
        return _reply("Job Elf · I can't open LinkedIn links", LINKEDIN_STEPS,
                      ["Paste your CV or About + Experience text here.", "Or send a role and city to search now."])

    top10_wanted = False
    if _TOP10_PREFIX_RE.match(text):
        rest = _TOP10_PREFIX_RE.sub("", text, count=1).strip(" ,.")
        if rest and parse_request(rest).get("role"):
            text, top10_wanted = rest, True
    sponsors_wanted = False
    abroad_note = ""
    if not _looks_like_cv(text) and (visa.SPONSOR_QUERY_RE.search(text) or _INTL_RE.search(text)):
        stripped = _strip_visa_words(text)
        req = parse_request(stripped) if stripped else {}
        by_sentence = _sentence_search(text) if not req.get("role") else None
        if by_sentence:  # '... in Manchester needing sponsorship. Data analyst, SQL and Excel'
            stripped, req = by_sentence, parse_request(by_sentence)
        if not req.get("role"):  # 'I'm an international student ... looking for digital marketing in Leeds'
            whole = parse_request(text)
            if whole.get("role") and _looks_like_role(str(whole["role"])):
                where = req.get("location") or whole.get("location")
                stripped = f"{whole['role']} jobs" + (f" in {where}" if where else "")
                req = parse_request(stripped)
        loc = req.get("location")
        abroad = bool(loc) and not places.is_remote(loc) and _place_country(loc) not in (None, "united kingdom")
        if abroad:
            # the sponsor register I check is the UK's: never turn a Canada search into a UK one, never filter by it
            where = places.country_display(_place_country(loc)) if places.is_country(loc) else loc
            visa_note = (f"The visa sponsor list I check is the UK's, so in {where} I can't filter by sponsor: "
                         f"check each ad for visa support.")
            if req.get("role"):
                text, abroad_note = stripped, visa_note
            else:
                place = _resolve_place(loc) or {"country": loc, "city": None}
                known = {"country": place.get("country") or loc, "city": place.get("city")}
                return _intake_start(sender, state, {k: v for k, v in known.items() if v is not None},
                                     f"🛂 Got it. {visa_note} ")
        elif req.get("role"):
            text, sponsors_wanted = stripped, True
        elif not state.get("role") or not req.get("location"):
            # 'I'm an international student, I need a job that sponsors my visa': no job title yet, so ask,
            # and remember the sponsor filter
            known = {"sponsors": True, "country": "United Kingdom"}
            if loc and not places.is_remote(loc):
                place = _resolve_place(loc)
                if place and places.fold(place.get("country") or "") in {"united kingdom", ""}:
                    known["city"] = place.get("city") or ""
            return _intake_start(sender, state, known,
                                 "🛂 Got it: I'll only show jobs at companies that sponsor UK visas. ")
    if len(text) > 350 and not _looks_like_cv(text):  # a long one-line search: the first sentence is the search
        text = text[:300]
    request = parse_request(text)
    if _question_not_search(text):  # 'are these real jobs?' never becomes the job title 'are these real'
        request = {**request, "role": None}
    typo_note = ""
    if not _looks_like_cv(text) and not (state.get("role") and not request.get("role")
                                         and (_level_only(text) or _skills_only(text))):
        fixed, fixes = _typo_fixed(text)
        better = parse_request(fixed) if fixes else {}
        gained = (bool(better.get("role")) + bool(better.get("location"))
                  > bool(request.get("role")) + bool(request.get("location")))
        changed = bool(better.get("role")) and bool(request.get("role")) and (
            str(better.get("role")).lower() != str(request.get("role")).lower()
            or str(better.get("location") or "").lower() != str(request.get("location") or "").lower())
        shrank = bool(request.get("role")) and bool(better.get("role")) and \
            len(str(better["role"]).split()) < len(str(request["role"]).split())  # 'underwater basket weaver' !-> 'underwriter'
        if fixes and (gained or changed) and not shrank:
            text, request = fixed, better
            typo_note = "I read " + ", ".join(f"*{a}* as *{b}*" for a, b in fixes) + "."
    request = _role_before_place(text, _trailing_place(text, request))
    if top10_wanted:
        reply = _place_search(sender, request, state)
        new_state = _get_state(sender)
        return _top10_reply(new_state, sender) if new_state.get("ranked") else reply
    if sponsors_wanted:
        reply = _place_search(sender, request, state, note=typo_note)
        new_state = _get_state(sender)
        if new_state.get("ranked") and visa.is_loaded():
            return _sponsors_reply(sender, new_state, first_search=True)  # outside the UK: the register is UK-only
        return reply
    if _looks_like_cv(text) or _cv_on_results(text, state, request):
        return _cv_reply(sender, state, text)
    if not _looks_like_cv(text) and len(text) <= 300 and (not request.get("role") or _FOREIGN_RE.search(text)):
        foreign = _foreign_reply(sender, state, text, request)  # 'enfermera en Madrid', 'Pflegekraft Berlin'
        if foreign is not None:
            return foreign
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
        had = bool(state.get("sponsors_only"))
        return _carry_sponsors(sender, had, _place_search(sender, request, state))
    if not request.get("role") and state.get("role") and not request.get("location"):
        level, skills = _level_only(text), _skills_only(text)
        if not level and not skills and request.get("level") and len(text.split()) <= 8 \
                and not _question_not_search(text):
            level = request.get("level")  # "I'm senior, 10 years", 'I have 3 years experience'
        if level and not skills and request.get("skills"):
            skills = list(request.get("skills") or [])
        if level or skills:  # 'junior', 'senior please', 'Tableau and Excel' after a search: refine it
            said = [f"level {_level_words(level)}"] if level and level != state.get("level") else []
            said += [f"skills {', '.join(skills)}"] if skills else []
            ack = f"Noted: {' and '.join(said)}. I've re-ranked your jobs." if said else ""
            return _with_note(_refine_reply(sender, state, level=level, skills=skills), ack)
        return _smalltalk_reply(state, text)  # 'tell me a joke': keep the search, never restart
    if not request.get("role"):  # off-topic or unclear: start the guided questions (with bubbles)
        if _faq_answer(text):  # 'what should I wear to an interview?': answer it, then the questions
            return _intake_start(sender, state, {}, _faq_answer(text) + "\n\n")
        if _is_chitchat(text) and not _GREETING_RE.match(text):
            return _intake_start(sender, state, {}, OFF_TOPIC)
        loc = request.get("location") or ("anywhere" if _ANYWHERE_RE.search(text) else None)
        if loc and not state.get("role"):
            # 'jobs Leeds', 'California', 'Europe', 'remote', 'I'm from Nigeria ... part time job in Coventry': the
            # place question is answered with it and echoed; the next question follows
            return _place_first_reply(sender, state, loc, text)
        return _intake_start(sender, state, {})
    if not request.get("location") and state.get("role") and (state.get("city") or _search_place(state)) \
            and matcher.CORRECTION_PREFIX_RE.match(text) and len(text.split()) <= 8:
        # 'I meant teacher', 'actually barista' after a search: the new role, same place and level
        request = {**request, "location": state.get("city") or _search_place(state),
                   "level": request.get("level") or state.get("level"),
                   "skills": list(request.get("skills") or [])}
        note = typo_note
        return _with_note(_place_search(sender, request, state, note=note), note)
    if not request.get("location") and _WORLDWIDE_WORDS_RE.search(text):
        # 'Marketing jobs anywhere': the same search as the 'Remote / anywhere' button (remote first, on-site labelled)
        return _with_note(_place_search(sender, {**request, "location": None}, state, cv_text=state.get("cv", ""),
                                        city="", country="", note=typo_note), typo_note)
    saved_place = state.get("city") or _search_place(state)
    if not request.get("location") and state.get("role") and _generic_role(request.get("role")):
        # 'other jobs', 'similar jobs', 'agency work' after a search: no junk search, the saved job stays
        return _change_search_reply(state)
    if not request.get("location") and state.get("role") and saved_place and len(text.split()) <= 8 \
            and not _question_not_search(text) and not _ASK_START_RE.match(text) \
            and _looks_like_role(str(request.get("role") or "")):
        # 'compliance officer jobs' after a search: the new role in the place already chosen, never 'Where?' again
        request = {**request, "location": saved_place, "level": request.get("level") or state.get("level"),
                   "skills": list(request.get("skills") or [])}
        note = " ".join(n for n in (typo_note, f"Same place as your last search: {saved_place}.") if n)
        return _with_note(_place_search(sender, request, state, note=note), note)
    if not request.get("location"):  # role only: ask where -> experience -> CV before searching
        known = _intake_known_from(request, state)
        ack = f"Got it: **{_lc(_tidy_role(str(request['role'])))}** jobs. " if known.get("role") else ""
        if typo_note:
            ack = typo_note + " " + ack
        first = not (state.get("role") or state.get("ranked") or state.get("intake"))
        return _intake_start(sender, state, known, ((INTRO_LINE if first else "") + ack) if ack else "")
    request = _fix_remote(request, text, state)
    request, city_note = _pick_city(request)
    note = " ".join(n for n in (typo_note, abroad_note, city_note) if n)
    return _with_note(_place_search(sender, request, state, note=note), note)


# A city name two countries share where I pick one: say which, and how to ask for the other ('Perth, Scotland').
_TWO_PLACE_CITIES = {"perth": ("Perth, Australia", "Perth, Scotland"),
                     "washington": ("Washington DC", "Washington state")}  # a bare 'Washington' searches DC


def _which_city_note(request: dict) -> str:
    pair = _TWO_PLACE_CITIES.get(places.fold(str(request.get("location") or "")).strip())
    if not pair:
        return ""
    return f"I read {request['location']} as {pair[0]}. For {pair[1]}, send: {_lc(request.get('role'))} jobs in {pair[1]}."


_US_LIKE = ("US", "CA", "AU")  # countries whose towns are told apart by state/province ('Portland, Oregon')
_NATION_NAME = {"ENG": "England", "SCT": "Scotland", "WLS": "Wales", "NIR": "Northern Ireland"}


def _city_label(c: dict) -> str:
    """'Portland, Oregon', 'Cambridge, England', 'Cambridge, Massachusetts', 'Perth, Australia'."""
    import geo

    db = geo._db()
    if c["country"] in _US_LIKE and c.get("admin1"):
        region = db.a1_name.get((c["country"], c["admin1"])) or c["admin1"]
        if c["country"] != "US" and places.is_country(db.countries[c["country"]][1]):
            region = db.countries[c["country"]][1] if c["country"] == "AU" else region
    elif c["country"] == "GB":
        region = _NATION_NAME.get(c.get("admin1") or "", "UK")
    else:
        region = db.countries.get(c["country"], (None, c["country"]))[1]
    return f"{c.get('city') or c.get('name')}, {region}"


def _uk_namesake(town: str) -> bool:
    """A town name shared abroad that is also a real UK town of 20k+ ('Richmond', 'Hamilton')."""
    import geo

    p = geo.parse_place(town)
    return p.get("kind") == "city" and any(c.get("kind") == "city" and c.get("country") == "GB"
                                           and (c.get("pop") or 0) >= 20000 for c in p.get("candidates") or [])


def _pick_city(request: dict) -> tuple[dict, str]:
    """A town name several real places share ('Portland', 'Cambridge', 'Birmingham'): search the likeliest one and
    say which, with how to ask for the other ('I read Portland as Portland, Oregon. For Portland, Maine, send: ...').
    When both are in the same country, the search is pinned to the chosen one (the country can't tell them apart)."""
    note = _which_city_note(request)
    loc = str(request.get("location") or "").strip()
    if note and places.fold(loc) == "washington":
        return {**request, "location": "Washington DC"}, note  # searched as said: never Washington, Tyne and Wear
    if note or not loc or "," in loc or places.is_country(loc) or places.is_remote(loc):
        return request, note
    import geo

    p = geo.parse_place(loc)
    cands = [c for c in p.get("candidates") or [] if c.get("kind") == "city" and c.get("country")]
    if p.get("kind") != "city" or not p.get("ambiguous") or len(cands) < 2:
        return request, ""
    # the town searched must be the town the note names. A name with a home country (country_of) is searched there;
    # with none, every town of the name would be searched, so the note pins one: the UK town when there is a real
    # one (most users are in the UK: Gloucester is England's, never the Ottawa suburb); otherwise no note and no pin
    # (a guess abroad would lose UK jobs: 'Richmond' is a London district too, never pinned to Virginia)
    home = places.iso_country(places.country_of(loc) or "")
    known = bool(home)
    if not home:
        top = cands[0].get("pop", 0)
        if any(c["country"] == "GB" and c.get("pop", 0) >= 20000 and c.get("pop", 0) * 10 >= top for c in cands):
            home = "GB"
    chosen = next((c for c in cands if c["country"] == home), None)
    if chosen is None:
        return request, ""
    rivals = [c for c in cands if c is not chosen and c.get("pop", 0) >= 40000 and not c.get("gone")
              and (c["country"], c.get("admin1")) != (chosen["country"], chosen.get("admin1"))]
    # the other place named is the UK one when there is one ('For Lancaster, England'), else the biggest
    alt = next((c for c in rivals if c["country"] == "GB"), rivals[0] if rivals else None)
    # a namesake abroad is worth a note only when it is near the same size (Cambridge: 145k vs Cambridge, MA 118k);
    # Manchester (570k) never sends a UK user to Manchester, New Hampshire (110k). In one country the search is
    # pinned to the chosen town, so say so unless it dwarfs the other ('Portland' -> Oregon, Maine named)
    same = alt is not None and alt["country"] == chosen["country"]
    if alt is None or chosen.get("pop", 0) >= (20 if same else 4) * alt.get("pop", 1):
        return request, ""  # 'London': London, Ontario is far smaller, no need to say
    mine, other = _city_label(chosen), _city_label(alt)
    if mine == other:  # two Santa Marias in Brazil: a note naming the same place twice says nothing
        return request, ""
    if not known or (alt["country"] == chosen["country"] and chosen["country"] in _US_LIKE):
        request = {**request, "location": mine}  # pinned: a bare name would search the other one too
    role = _lc(request.get("role") or "")
    return request, f"I read {loc} as {mine}. For {other}, send: {role + ' ' if role else ''}jobs in {other}."


# Words that say 'I'm looking for a job' in other languages (French, Spanish, Portuguese, Italian, German, Dutch,
# Polish): the search is in another language, so the English job title, if there is one, is the role.
_FOREIGN_RE = re.compile(r"\b(?:je\s+cherche|cherche|emploi|travail|boulot|busco|buscando|trabajo|empleo|"
                         r"ich\s+suche|suche|arbeit|stelle|cerco|lavoro|procuro|emprego|trabalho|vaga|zoek|baan|"
                         r"werk|szukam|pracy|praca|enfermer[oa]|camarer[oa]|cociner[oa]|krankenschwester|"
                         r"pflegekraft|infirmi[eè]re?|serveur|serveuse|cuisinier|vendeur|vendeuse|kellner\w*|"
                         r"verk[aä]ufer\w*|lehrer\w*)\b", re.I)
_ENGLISH_FILLER = {"in", "near", "around", "at", "the", "a", "an", "and", "or", "for", "of", "to", "me", "my", "i",
                   "what", "about", "how", "try", "instead", "please", "pls", "jobs", "job", "work", "now", "then",
                   "ok", "okay", "yes", "no", "too", "also", "maybe", "only", "just", "there", "here", "city", "town",
                   "same", "but", "so", "actually", "hmm", "um", "change", "move", "switch", "location", "place",
                   "area", "search", "again", "any", "show", "see", "look", "find", "get", "is", "are", "it",
                   # a changed mind: 'no wait, London', 'actually make it Leeds', 'sorry, I meant Bristol'
                   "wait", "nope", "nah", "sorry", "oops", "hold", "on", "make", "that", "meant", "mean", "rather",
                   "let's", "lets", "do", "scratch", "go", "with", "hmm", "erm", "uh", "oh", "ah"}


def _foreign_words(text: str, location: str | None) -> list[str]:
    """Words in a short search that aren't English I know ('Pflegekraft Berlin', 'enfermera en Madrid')."""
    t = str(text or "")
    if location:
        t = re.sub(re.escape(location), " ", t, flags=re.I)
        for part in re.split(r"[\s,]+", location):
            if len(part) > 2:
                t = re.sub(r"\b" + re.escape(part) + r"\b", " ", t, flags=re.I)
    vocab = _typo_vocab()[2]
    out = []
    for w in re.findall(r"[^\W\d_][^\W\d_'’-]*", t):
        lw = w.lower()
        if lw in _ENGLISH_FILLER or lw in _COMMON_WORDS or lw in vocab or lw.rstrip("s") in vocab \
                or len(lw) <= 2 or places.is_country(w) or _resolve_place(w):
            continue
        out.append(w)
    return out


def _english_role_in(text: str) -> str | None:
    """'Je cherche un emploi de data analyst à Paris' -> 'data analyst' (an English job title inside)."""
    from matcher import _JOB_NOUNS
    toks = re.findall(r"[A-Za-z][A-Za-z'-]*", str(text or ""))
    vocab = _typo_vocab()[0]
    best = None
    for i, w in enumerate(toks):
        lw = w.lower()
        if lw in _JOB_NOUNS or lw.rstrip("s") in _JOB_NOUNS:
            start = i
            while start > 0 and i - start < 2 and (toks[start - 1].lower() in vocab or toks[start - 1].lower() in
                                                   SKILL_VOCAB) and not _FOREIGN_RE.fullmatch(toks[start - 1]):
                start -= 1
            best = " ".join(toks[start:i + 1])
    return best


def _foreign_reply(sender: str, state: dict, text: str, request: dict) -> dict | None:
    """A search in another language: use the English job title in it if there is one; otherwise say honestly that
    I only understand English job titles, keep the place, and ask for the job (never reuse the last search's role)."""
    loc = request.get("location")
    marked = bool(_FOREIGN_RE.search(text))
    unknown = _foreign_words(text, loc) if loc else []
    if not marked and not (loc and not request.get("role") and unknown and len(text.split()) <= 6):
        return None
    english = _english_role_in(_FOREIGN_RE.sub(" ", text))
    if english and loc:
        req = {"role": english, "location": loc, "level": request.get("level"),
               "skills": list(request.get("skills") or []), "years": request.get("years")}
        return _place_search(sender, req, state)
    known = {}
    if loc and not places.is_remote(loc):
        place = _resolve_place(loc)
        if place:
            known = {k: v for k, v in {"country": place.get("country"), "city": place.get("city")}.items() if v}
    if english:
        known["role"] = english
    where = f" in {known.get('city') or known.get('country')}" if known.get("city") or known.get("country") else ""
    prefix = ("I only understand English job titles for now. What's the job in English (for example *nurse*, "
              f"*chef* or *shop assistant*)? I'll search{where}. ") if not english else ""
    state.pop("intake", None)
    state.pop("edit_from", None)
    return _intake_start(sender, state, known, prefix)


_VISA_FILLER_RE = re.compile(r"\b(?:i'?m|i am|im)\s+(?:an?\s+)?|\b(?:looking|searching|hoping)\s+(?:for|to find)\b|"
                             r"\b(?:i\s+)?(?:need|want|would like|require)\s+(?:an?\s+)?|\bbased\b|\bcurrently\b", re.I)


def _sentence_search(text: str) -> str | None:
    """A visa/student message in sentences ('International student in Manchester needing sponsorship. Data analyst,
    SQL and Excel'): the sentence that names a job is the search, with the place and skills said anywhere in it."""
    parts = [p for p in re.split(r"(?<=[.!?;])\s+|\n+", str(text or "")) if p.strip()]
    if len(parts) < 2:
        return None
    role, loc, skills = None, None, []
    for part in parts:
        q = parse_request(_strip_visa_words(part) or part)
        if not role and q.get("role") and _looks_like_role(str(q["role"])):
            lvl = {"entry": "entry-level", "junior": "junior", "mid": "mid-level", "senior": "senior"}.get(q.get("level") or "")
            role = f"{lvl} {q['role']}" if lvl and lvl.split("-")[0] not in str(q["role"]).lower() else str(q["role"])
            skills += list(q.get("skills") or [])
        loc = loc or q.get("location")
    if not role:
        return None
    return f"{role} jobs" + (f" in {loc}" if loc else "") + (f", {', '.join(skills)}" if skills else "")


def _strip_visa_words(text: str) -> str:
    """'I'm an international student in Canada looking for data analyst jobs' -> 'data analyst jobs in Canada':
    the visa words and filler go, and a place said first moves to the end (where the search parser expects it)."""
    s = _VISA_FILLER_RE.sub(" ", _INTL_RE.sub(" ", visa.SPONSOR_QUERY_RE.sub(" ", text)))
    s = " ".join(s.split()).strip(" ,.")
    s = re.sub(r"^(?:and|with|for|,)\s+", "", s, flags=re.I)
    s = re.sub(r"\b(?:an?|and|with|my|for|that|which|job|a job)\s*[,.]?\s*$", "", s, flags=re.I).strip(" ,.")
    m = re.match(r"^\s*(?:in|from)\s+(?:the\s+)?(.*)$", s, re.I)
    if m:
        toks = m.group(1).replace(",", " , ").split()
        for k in (3, 2, 1):
            cand = " ".join(toks[:k])
            if "," not in cand and (places.is_country(cand) or places.is_known_city(cand)):
                s = (" ".join(toks[k:]).strip(" ,.;") + " in " + cand).strip()
                break
    return s


_WORLDWIDE_WORDS_RE = re.compile(r"\b(?:anywhere|worldwide|world ?wide|global(?:ly)?|any country|international(?:ly)?)\b",
                                 re.I)
_UK_WORDS_RE = re.compile(r"\b(?:uk|u\.k\.|united kingdom|britain|england|scotland|wales)\b", re.I)


def _fix_remote(request: dict, text: str, state: dict) -> dict:
    """The parser reads a bare 'remote' as 'Remote UK'. With no country named or chosen it means open worldwide (never
    jobs locked to one country, never assumed UK); a user who already chose a country means remote there.
    'anywhere' is never a skill."""
    skills = [k for k in request.get("skills") or [] if not re.search(r"\b(?:anywhere|worldwide|remote|global)\b", k, re.I)]
    request = {**request, "skills": skills}
    if str(request.get("location") or "") != "Remote UK" or _UK_WORDS_RE.search(text or ""):
        return request
    if _WORLDWIDE_WORDS_RE.search(text or ""):
        return {**request, "location": "Remote"}
    home = _home_country(state)
    if home and places.canonical_country(home):  # the country they chose before (the UK too)
        return {**request, "location": _remote_location(places.canonical_country(home))}
    return {**request, "location": "Remote"}  # no country named or chosen: remote jobs open to anyone


def _with_note(reply: dict, note: str) -> dict:
    """Make sure a spelling fix ('I read *underwatr* as *underwater*') is said, even on a no-results reply."""
    if note and note not in str(reply.get("text") or ""):
        reply["text"] = f"_{note}_\n\n" + str(reply.get("text") or "")
        if reply.get("narration"):
            reply["narration"] = f"{note} {reply['narration']}"
    return reply


def _recruiter_job_search(text: str) -> bool:
    """'Mid level recruiter Paris' is a job search for recruiter roles, not a request for recruiters to contact."""
    role = str(parse_request(text).get("role") or "")
    if not re.search(r"\brecruit|talent acquisition", role, re.I):
        return False
    if re.search(r"\b(?:find|get|need|want|recommend|suggest|give)\s+(?:me\s+)?(?:with\s+)?(?:an?|some|any)\s+"
                 r"(?:good\s+|local\s+)?recruiters?\b(?!\s+(?:jobs?|roles?|positions?|vacanc|openings?|in\s+\w+\s+jobs))",
                 text, re.I) and not re.search(r"\b(?:jobs?|roles?|positions?|vacanc\w*)\b", text, re.I):
        return False  # 'find me a recruiter': someone to talk to, never a search for recruiter jobs
    return not re.search(r"\brecruiters\b|\brecruiters?\s+(?:for|at|that|who|which)\b|\b(?:contact|message|reach out|who|"
                         r"which|people|talk to|speak to|connect with)\b|"
                         r"\brecruiters?\s+(?:who\s+|that\s+)?(?:hire|hires|hiring)\b", text, re.I)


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
    text_only: bool = False,
) -> tuple[str, dict | None]:
    """Core async query handler enforcing the <15s SLA guard and telemetry ping.

    Returns (reply_text, card_metadata_or_None). With a card the text is the short narration (the card shows
    the jobs and buttons); text_only=True returns the full plain-text reply and no card.
    Timeout/error fallbacks are text only.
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
        metadata = None if text_only else result.get("metadata")
        if metadata and str(result.get("narration") or "").strip():
            reply_summary = str(result["narration"]).strip()  # the card shows the rest; never say it twice
        text = format_structured_reply(
            title=str(result.get("title") or "Job Elf · Result"),
            summary=reply_summary,
            has_card=bool(metadata),
            actions=result.get("actions") or [
                "Send a role and city in one line, e.g. 'Data analyst jobs in Manchester, SQL and Python'.",
            ],
            model=str(result.get("model") or cfg["model_id"] or "none"),
            latency_ms=int(result.get("latency_ms") or elapsed_ms),
            status=str(result.get("status") or "completed"),
            footer_extra=str(result.get("footer_extra") or ""),
        )
        return text, metadata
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
            actions=["Try again in a few seconds with a role and city, e.g. 'Data analyst jobs in London'."],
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
        user_text, sender=sender, sla_seconds=sla_seconds, worker=worker, track_usage=track_usage, text_only=True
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
    import watchdog

    watchdog.install(agent.name)  # restart in place if the mailbox stays unreachable
    print(f"Starting Fetch.ai agent: {agent.name}")
    print(f"Agentverse address: {agent.address}")
    print(f"Agentverse profile: https://agentverse.ai/agents/details/{agent.address}/profile")
    agent.run()


if __name__ == "__main__":
    main()
