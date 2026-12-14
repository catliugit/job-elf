"""Deterministic 5,000-scenario generator for the Job Elf agent eval (seeded, stratified, no product imports).

    .venv/bin/python -I evals/agent_eval_scenarios.py        # writes evals/agent_eval_scenarios.json

A scenario: {id, style, role, place, level, cv, turns:[{say, kind, intent:{role?,place?,level?}}]}.
`intent` on a turn says what the user is asking for after that turn (role name, place key, level), so checks always know
the truth. Turn kinds: search, intake_place, intake_role, cv, more, change_role, change_city, events, recruiters, back,
start_over.
"""
from __future__ import annotations

import json
import os
import random
import sys
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import agent_eval_data as D  # noqa: E402

SEED = 20261214
N_SCENARIOS = 5000
OUT = os.path.join(HERE, "agent_eval_scenarios.json")

# style -> number of scenarios (sums to 5000)
STYLE_QUOTA = {"plain": 1200, "bare": 250, "intake": 300, "grad": 500, "senior": 200, "typo": 400, "career_change": 200,
               "visa": 200, "remote": 300, "cv": 300, "followup": 850, "events": 150, "recruiters": 150}
assert sum(STYLE_QUOTA.values()) == N_SCENARIOS

_PLAIN = ["{r} in {p}", "{r} jobs in {p}", "{r} jobs in {p}", "I'm looking for {r} work in {p}", "any {r} jobs in {p}?",
          "{r} job near {p}", "Find me {r} roles in {p}", "{r} vacancies in {p}", "looking for a {r} job in {p}",
          "{r} positions in {p}"]
_BARE = ["{r} {p}", "{R} {P}", "{r}, {p}", "{r} - {p}", "{r}s {p}"]
_GRAD = ["I'm a grad looking for {r} in {p}", "entry level {r} in {p}", "junior {r} jobs in {p}",
         "recent graduate, want a {r} job in {p}", "{r} graduate role in {p}", "no experience, {r} jobs in {p}",
         "first job: {r} in {p}", "entry-level {r} roles in {p}"]
_SENIOR = ["senior {r} jobs in {p}", "I'm a senior {r} looking in {p}", "experienced {r}, 10 years, in {p}",
           "lead {r} role in {p}", "senior {r} in {p}"]
_CHANGE = ["I used to be a {old}, now I want to move into {r} in {p}", "career change from {old} to {r} in {p}",
           "I'm a {old} but want to retrain as a {r}, in {p}", "switching careers: {r} jobs in {p}, I was a {old}"]
_VISA = ["{r} jobs in {p} with visa sponsorship", "I need visa sponsorship, {r} in {p}", "{r} in {p}, sponsor my visa",
         "sponsored {r} jobs in {p}"]
_REMOTE_T = ["remote {r} jobs", "{r} jobs, {p}", "{r} work from home", "fully remote {r}", "{r} {p} remote"]
_CHANGE_ROLE = ["actually, {r2} jobs instead", "what about {r2}?", "{r2} jobs", "try {r2} instead", "show me {r2} roles"]
_CHANGE_CITY = ["what about in {p2}?", "same search in {p2}", "{r} in {p2}", "try {p2} instead", "how about {p2}?"]
_EVENTS = ["events", "any events?", "events near me", "networking events", "what events are on this week?"]
_RECRUIT = ["recruiters", "who to contact", "any recruiters?", "which recruiters should I contact?", "recruiters for this"]


def typo(word: str, rng: random.Random) -> str:
    """One deterministic slip: swap two letters, drop one, or double one. Keeps first letter and len >= 4 words only."""
    if len(word) < 5:
        return word
    i = rng.randrange(1, len(word) - 2)
    k = rng.randrange(3)
    if k == 0:
        return word[:i] + word[i + 1] + word[i] + word[i + 2:]
    if k == 1:
        return word[:i] + word[i + 1:]
    return word[:i] + word[i] + word[i:]


def typo_phrase(phrase: str, rng: random.Random) -> str:
    words = phrase.split()
    idx = [i for i, w in enumerate(words) if len(w) >= 5 and w.isalpha()]
    if not idx:
        return phrase
    i = rng.choice(idx)
    words[i] = typo(words[i], rng)
    return " ".join(words)


class _Pick:
    """Balanced draws: roles cycle through a shuffled deck; places draw a category from the mix, then cycle that category."""

    def __init__(self, rng: random.Random):
        self.rng = rng
        self.role_deck: list[str] = []
        self.cat_decks: dict[str, list[dict]] = {}
        self.slots: list[str] = []
        self.by_cat: dict[str, list[dict]] = {}
        for p in D.PLACES:
            self.by_cat.setdefault(p["cat"], []).append(p)

    def role(self, pool: list[str] | None = None) -> str:
        if pool:
            return self.rng.choice(pool)
        if not self.role_deck:
            self.role_deck = D.ROLE_NAMES[:]
            self.rng.shuffle(self.role_deck)
        return self.role_deck.pop()

    def place(self, cats: list[str] | None = None, exclude: str | None = None) -> dict:
        if not self.slots:
            self.slots = [c for c, n in D.CAT_MIX.items() for _ in range(n)]
            self.rng.shuffle(self.slots)
        cat = self.slots.pop() if not cats else self.rng.choice(cats)
        deck = self.cat_decks.get(cat)
        if not deck:
            deck = self.by_cat[cat][:]
            self.rng.shuffle(deck)
            self.cat_decks[cat] = deck
        p = deck.pop()
        if exclude and p["key"] == exclude:
            return self.place(cats, exclude)
        return p


def _fmt(tpl: str, role: str, place: str, **kw) -> str:
    return tpl.format(r=role.lower(), R=role, p=place, P=place.title(), **kw)


def _tx(place: dict) -> str:
    return place["say"]


def _search_turn(say, role, place, level=None):
    return {"say": say, "kind": "search", "intent": {"role": role, "place": place["key"], "level": level}}


def build() -> list[dict]:
    rng = random.Random(SEED)
    pk = _Pick(rng)
    out: list[dict] = []

    def add(style, turns, role, place, level=None, cv=False, **extra):
        out.append({"style": style, "role": role, "place": place["key"], "level": level, "cv": cv, "turns": turns, **extra})

    for style, n in STYLE_QUOTA.items():
        for _ in range(n):
            role = pk.role(D.GRAD_ROLES if style == "grad" else None)
            place = pk.place(["remote"] if style == "remote" and rng.random() < 0.5 else None)
            rn = role
            if style in ("plain", "bare", "senior"):
                tpl = rng.choice({"plain": _PLAIN, "bare": _BARE, "senior": _SENIOR}[style])
                lvl = "senior" if style == "senior" else None
                add(style, [_search_turn(_fmt(tpl, rn, _tx(place)), role, place, lvl)], role, place, lvl)
            elif style == "grad":
                add(style, [_search_turn(_fmt(rng.choice(_GRAD), rn, _tx(place)), role, place, "entry")], role, place, "entry")
            elif style == "intake":
                say1 = rng.choice(["jobs in {p}", "I want to work in {p}", "looking for work in {p}", "{p}", "jobs {p}"]).format(p=_tx(place))
                turns = [{"say": say1, "kind": "intake_place", "intent": {"place": place["key"]}},
                         {"say": rn.lower() if rng.random() < .6 else rn, "kind": "intake_role", "intent": {"role": role}}]
                add(style, turns, role, place)
            elif style == "typo":
                rt, pt = typo_phrase(rn.lower(), rng), _tx(place)
                if rng.random() < 0.5:
                    pt = typo_phrase(pt, rng)
                if rt == rn.lower() and pt == _tx(place):
                    pt = pt.lower()
                tpl = rng.choice(["{r} in {p}", "{r} jobs in {p}", "{r} jobs {p}"])
                add(style, [_search_turn(tpl.format(r=rt, p=pt), role, place)], role, place)
            elif style == "career_change":
                old = rng.choice(D.CHANGE_FROM)
                add(style, [_search_turn(_fmt(rng.choice(_CHANGE), rn, _tx(place), old=old), role, place)], role, place)
            elif style == "visa":
                add(style, [_search_turn(_fmt(rng.choice(_VISA), rn, _tx(place)), role, place)], role, place, visa=True)
            elif style == "remote":
                if place["kind"] != "remote":
                    place = pk.place(["remote"])
                say = rng.choice(["remote {r} jobs", "{r} jobs, {p}", "fully remote {r}", "{r} {p}", "{r} jobs {p}"]).format(
                    r=rn.lower(), p=_tx(place))
                add(style, [_search_turn(say, role, place)], role, place)
            elif style == "cv":
                place = pk.place(["uk_city", "us_city", "world_city", "uk_town"])
                cv_turn = {"say": D.cv_for(D.ROLES[role]["group"]), "kind": "cv", "intent": {}}
                s = _search_turn(_fmt(rng.choice(_PLAIN), rn, _tx(place)), role, place)
                turns = [cv_turn, s] if rng.random() < 0.6 else [s, cv_turn]
                add(style, turns, role, place, cv=True)
            elif style == "followup":
                add_followup(out, rng, pk, role, place)
            elif style == "events":
                place = pk.place(["uk_city", "uk_city", "us_city", "world_city"])
                turns = [_search_turn(_fmt(rng.choice(_PLAIN), rn, _tx(place)), role, place),
                         {"say": rng.choice(_EVENTS), "kind": "events", "intent": {}}]
                add(style, turns, role, place)
            elif style == "recruiters":
                place = pk.place(["uk_city", "uk_city", "us_city", "world_city", "uk_town"])
                turns = [_search_turn(_fmt(rng.choice(_PLAIN), rn, _tx(place)), role, place),
                         {"say": rng.choice(_RECRUIT), "kind": "recruiters", "intent": {}}]
                add(style, turns, role, place)
    # deterministic order and ids: shuffle once so shards/samples mix strata
    rng.shuffle(out)
    for i, s in enumerate(out):
        s["id"] = f"ae{i + 1:04d}"
        s["group"] = D.ROLES[s["role"]]["group"]
        s["place_cat"] = next(p["cat"] for p in D.PLACES if p["key"] == s["place"])
    return out


def add_followup(out, rng, pk, role, place):
    first = _search_turn(_fmt(rng.choice(_PLAIN), role, _tx(place)), role, place)
    turns = [first]
    cur_role, cur_place = role, place
    kinds = ["more", "change_role", "change_city", "events", "recruiters", "back", "start_over"]
    weights = [25, 15, 15, 15, 15, 7, 8]
    seq = rng.choices(kinds, weights, k=rng.choice([1, 2, 2, 3]))
    seen = []
    for k in seq:
        if k == "more":
            turns.append({"say": rng.choice(["more", "show more", "next", "more jobs"]), "kind": "more", "intent": {}})
        elif k == "change_role":
            r2 = pk.role()
            cur_role = r2
            turns.append({"say": rng.choice(_CHANGE_ROLE).format(r2=r2.lower()), "kind": "change_role", "intent": {"role": r2}})
        elif k == "change_city":
            p2 = pk.place(["uk_city", "us_city", "world_city", "uk_town"], exclude=cur_place["key"])
            cur_place = p2
            turns.append({"say": rng.choice(_CHANGE_CITY).format(p2=_tx(p2), r=cur_role.lower()), "kind": "change_city",
                          "intent": {"place": p2["key"]}})
        elif k == "events":
            turns.append({"say": rng.choice(_EVENTS), "kind": "events", "intent": {}})
        elif k == "recruiters":
            turns.append({"say": rng.choice(_RECRUIT), "kind": "recruiters", "intent": {}})
        elif k == "back":
            turns.append({"say": "back", "kind": "back", "intent": {}})
        elif k == "start_over":
            r2, p2 = pk.role(), pk.place(["uk_city", "us_city"])
            turns.append({"say": "start over", "kind": "start_over", "intent": {"reset": True}})
            turns.append(_search_turn(_fmt(rng.choice(_PLAIN), r2, _tx(p2)), r2, p2))
            cur_role, cur_place = r2, p2
        seen.append(k)
    out.append({"style": "followup", "role": role, "place": place["key"], "level": None, "cv": False, "turns": turns,
                "followups": seen})


def main() -> None:
    sc = build()
    assert len(sc) == N_SCENARIOS
    with open(OUT, "w", encoding="utf-8") as fh:
        json.dump({"seed": SEED, "count": len(sc), "scenarios": sc}, fh, ensure_ascii=False, separators=(",", ":"))
    print(f"wrote {len(sc)} scenarios -> {OUT}")
    print(Counter(s["style"] for s in sc))
    print(Counter(s["place_cat"] for s in sc))
    print(Counter(s["group"] for s in sc))


def load() -> list[dict]:
    with open(OUT, encoding="utf-8") as fh:
        return json.load(fh)["scenarios"]


if __name__ == "__main__":
    main()
