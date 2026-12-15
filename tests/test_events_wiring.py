"""Events near me, wired into the card, the reply and the chat: per-event button labels, place + price line,
'Remote UK' read as online, the honest empty line + search links, and '📅 More events' that never repeats.
Offline: events_live.find_events is mocked."""
import json
import unittest
from unittest.mock import patch

import agent
import cards
import extras
from test_qa_conversations import S, Base, tap


def _labels(r):
    out = []

    def walk(o):
        if isinstance(o, dict):
            if o.get("type") == "button":
                out.append(o.get("label"))
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    walk(json.loads(r["metadata"]["card_payload"]))
    return out


def _ev(i, **kw):
    e = {"title": f"Data Meetup {i}", "start": "2026-12-17T18:30:00+00:00", "date": "2026-12-17",
         "when": "Thu 17 Dec, 6:30pm", "where": f"Hub {i}, London", "venue": f"Hub {i}", "city": "London",
         "online": False, "url": f"https://luma.com/e{i}", "source": "Luma", "price_label": "Free",
         "button_label": f"Open: Data Meetup {i}"}
    e.update(kw)
    return e


def _out(events, more=False, **kw):
    out = {"events": events, "more": more, "sources_ok": ["Luma"], "sources_failed": [], "extra_failed": [],
           "topic": "data & analytics", "no_sources": False, "search_links": [],
           "empty_note": "" if events else "No open event listings near London this week yet"}
    out.update(kw)
    return out


_UNBLOCK = []


def setUpModule():
    from _offline import block_network
    _UNBLOCK.append(block_network())  # fully offline: a real fetch fails at once instead of hanging


def tearDownModule():
    while _UNBLOCK:
        _UNBLOCK.pop()()


class CardAndLineTests(unittest.TestCase):
    def test_event_line_uses_place_and_price(self):
        self.assertEqual(extras.event_line(_ev(1)),
                         "[Data Meetup 1](https://luma.com/e1) · Thu 17 Dec, 6:30pm · Hub 1, London · Free · Luma")

    def test_event_line_without_where_still_works(self):
        e = {"title": "X", "url": "https://x", "when": "Thu", "venue": "Hall", "city": "Leeds", "source": "S"}
        self.assertEqual(extras.event_line(e), "[X](https://x) · Thu · Hall, Leeds · S")

    def test_card_buttons_are_distinct_and_line_has_price(self):
        meta = cards.events_card("Data events in London", [_ev(1), _ev(2)])
        text = meta["card_payload"]
        self.assertIn("Open: Data Meetup 1 ↗", text)
        self.assertIn("Open: Data Meetup 2 ↗", text)
        self.assertIn("Thu 17 Dec, 6:30pm · Hub 1, London · Free", text)

    def test_remote_city_title_says_online(self):
        out = extras.events_reply("", default_role="data analyst", default_city="Remote UK")
        self.assertIn("· online ·", out["title"])
        self.assertNotIn("Remote UK", out["title"])

    def test_empty_reply_is_honest_and_keeps_links(self):
        none = _out([], no_sources=True, empty_note="No open event listings near Inverness this week yet")
        with patch("events_live.find_events", return_value=none):
            out = extras.events_reply("", default_role="plumber", default_city="Inverness", live=True)
        self.assertIn("No open event listings near Inverness this week yet", out["markdown"])
        self.assertNotIn("didn't answer", out["markdown"])
        self.assertNotIn("couldn't reach", out["markdown"])
        for site in ("Luma", "Meetup", "Eventbrite"):
            self.assertIn(site, out["markdown"])
        self.assertEqual(out["empty_note"], "No open event listings near Inverness this week yet")

    def test_exclude_is_passed_down(self):
        with patch("events_live.find_events", return_value=_out([_ev(4)])) as fe:
            extras.events_reply("", default_role="data analyst", default_city="London", live=True,
                                exclude=["https://luma.com/e1"])
        self.assertEqual(fe.call_args.kwargs["exclude"], {"https://luma.com/e1"})


class OnlineWordingTests(unittest.TestCase):
    def test_remote_empty_note_never_says_near_online(self):
        import events_feeds
        import events_live
        with patch.object(events_feeds, "load_feeds", return_value=[]):
            out = events_live.find_events("data analyst", "Remote UK")
        self.assertNotIn("near online", out["empty_note"])
        self.assertIn("online", out["empty_note"])


class MoreEventsChatTests(Base):
    def test_more_events_pages_without_repeats(self):
        self.say("Data analyst jobs in London")
        first = _out([_ev(1), _ev(2), _ev(3)], more=True)
        second = _out([_ev(4), _ev(5)], more=False)
        with patch.object(agent, "_live_extras", return_value=True), \
                patch("events_live.find_events", side_effect=[first, second]) as fe:
            r1 = self.say(tap("events"))
            self.assertIn("📅 More events", _labels(r1))
            self.assertIn("Open: Data Meetup 1 ↗", _labels(r1))
            r2 = self.say(tap("more_events"))
        self.assertEqual(fe.call_args_list[0].kwargs["exclude"], set())
        self.assertEqual(fe.call_args_list[1].kwargs["exclude"],
                         {"https://luma.com/e1", "https://luma.com/e2", "https://luma.com/e3"})
        page2 = json.dumps(r2["metadata"])
        self.assertIn("Data Meetup 4", page2)
        self.assertNotIn("Data Meetup 1", page2)
        self.assertNotIn("📅 More events", _labels(r2))  # no further page
        self.assertEqual(len(agent._get_state(S)["events_seen"]), 5)
        self.assertLessEqual(len([b for b in _labels(r1)]), cards.MAX_CARD_BUTTONS)

    def test_empty_events_say_no_open_listings(self):
        self.say("Data analyst jobs in London")
        with patch.object(agent, "_live_extras", return_value=True), \
                patch("events_live.find_events", return_value=_out([], no_sources=False)):
            r = self.say(tap("events"))
        self.assertIn("No open event listings near London this week yet", r["narration"])
        self.assertNotIn("📅 More events", _labels(r))


if __name__ == "__main__":
    unittest.main()
