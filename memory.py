"""
Job Elf's longer memory, per sender, in this process only (a capped dict; nothing is written to disk).

The chat state in agent.py lasts 30 minutes. This keeps, for up to MEMORY_TTL_DAYS, what a returning job seeker
would expect us to remember: their saved search (and which jobs they've already seen, for 'new since your last
visit'), their preferences, and the 'Not for me' reasons they gave. 'Forget me' wipes it.
Never logged, never sent anywhere.
"""

from __future__ import annotations

import time
from collections import OrderedDict

MAX_SENDERS = 1000
MEMORY_TTL_DAYS = 30
MAX_SHOWN = 500
MAX_DISLIKES = 50
PREF_KEYS = ("role", "location", "city", "country", "level", "skills", "cv_skills", "remote", "sponsors", "want_more")

_MEM: OrderedDict[str, dict] = OrderedDict()


def _now() -> float:
    return time.time()


def get(sender: str) -> dict:
    """The sender's memory ({} when none or expired). The dict is live: callers may read it, use the helpers to
    change it."""
    if not sender:
        return {}
    m = _MEM.get(sender)
    if not m:
        return {}
    if _now() - float(m.get("touched") or 0) > MEMORY_TTL_DAYS * 86400:
        _MEM.pop(sender, None)
        return {}
    _MEM.move_to_end(sender)
    return m


def _ensure(sender: str) -> dict:
    m = get(sender)
    if not m and sender:
        m = {"prefs": {}, "dislikes": [], "hidden": [], "shown": [], "search": None, "first_seen": _now()}
        _MEM[sender] = m
        while len(_MEM) > MAX_SENDERS:
            _MEM.popitem(last=False)
    if m:
        m["touched"] = _now()
    return m


def known(sender: str) -> bool:
    return bool(get(sender))


def forget(sender: str) -> None:
    _MEM.pop(sender, None)


def clear() -> None:
    _MEM.clear()


def prefs(sender: str) -> dict:
    return dict(get(sender).get("prefs") or {})


def set_pref(sender: str, key: str, value) -> None:
    m = _ensure(sender)
    if not m:
        return
    if value in (None, "", []):
        m["prefs"].pop(key, None)
    else:
        m["prefs"][key] = value


def remember_search(sender: str, state: dict) -> None:
    """After results: keep the search (role, place, level, skills, sponsors) and every job id shown so far."""
    if not sender or not state.get("role"):
        return
    m = _ensure(sender)
    p = m["prefs"]
    for k in ("role", "location", "city", "country", "level"):
        if state.get(k) is not None:
            p[k] = state.get(k)
    if state.get("skills"):
        p["skills"] = list(state["skills"])[:8]
    if state.get("cv_skills"):
        p["cv_skills"] = list(state["cv_skills"])[:12]
    if state.get("want_more"):
        p["want_more"] = state["want_more"]
    p["sponsors"] = bool(state.get("sponsors_only"))
    import places
    p["remote"] = places.is_remote(str(state.get("location") or "")) or bool(state.get("remote_wanted"))
    shown = [i for i in state.get("seen") or [] if i]
    if shown:
        old = m.get("shown") or []
        new = [i for i in shown if i not in set(old)]
        if new:
            m["shown"] = (old + new)[-MAX_SHOWN:]
            m["shown_at"] = _now()
    search = {"role": state.get("role"), "location": state.get("location"), "level": state.get("level"),
              "skills": list(state.get("skills") or [])[:8], "city": state.get("city"), "country": state.get("country"),
              "sponsors": bool(state.get("sponsors_only"))}
    prev = m.get("search") or {}
    if any(prev.get(k) != search.get(k) for k in ("role", "location", "level")):
        m["search"] = {**search, "ts": _now()}
    elif shown:
        m["search"] = {**prev, **search, "ts": m.get("shown_at") or prev.get("ts") or _now()}


def shown_ids(sender: str) -> set:
    return set(get(sender).get("shown") or [])


def saved_search(sender: str) -> dict | None:
    s = get(sender).get("search")
    return dict(s) if s else None


def add_dislike(sender: str, reason: str, job: dict) -> None:
    m = _ensure(sender)
    if not m:
        return
    m["dislikes"] = (m.get("dislikes") or [])[-(MAX_DISLIKES - 1):] + [{
        "reason": reason, "title": str(job.get("title") or "")[:120], "company": str(job.get("company") or "")[:80],
        "location": str(job.get("location") or "")[:120], "salary": str(job.get("salary") or "")[:60],
        "id": job.get("id"), "ts": _now(),
        # how far it was from the search it was shown in: 'Wrong place' then hides jobs at least that far away
        "miles": job.get("miles") if isinstance(job.get("miles"), (int, float)) else None,
        "where": str(job.get("_search_where") or "")[:80]}]
    if job.get("id"):
        m["hidden"] = ((m.get("hidden") or []) + [job["id"]])[-MAX_SHOWN:]


def narrow_last_dislike(sender: str) -> None:
    """The last 'not for me' hides only that one job (its broader rule would have hidden every match)."""
    m = get(sender)
    if m and m.get("dislikes"):
        m["dislikes"][-1]["narrow"] = True


def dislikes(sender: str) -> list[dict]:
    return list(get(sender).get("dislikes") or [])


def hidden_ids(sender: str) -> set:
    return set(get(sender).get("hidden") or [])


def clear_dislikes(sender: str) -> None:
    m = get(sender)
    if m:
        m["dislikes"], m["hidden"] = [], []
