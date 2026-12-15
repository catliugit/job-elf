"""Chaos tests: sources die, hang or rate-limit and Job Elf still answers honestly within its time budget.

    cd /Users/catliu/code/job-elf && .venv/bin/python -m unittest tests.test_chaos -v

Everything is mocked (no network). Replies are driven through agent.route_message over a small fixed index; the
failure is injected at the lowest public seam: sources.LIVE_SOURCES, matcher.adzuna_search, sources._index_tasks,
events_live._http_get, visa index, matcher.llm_score. Budget = 12 s per reply (the regression-suite latency limit).
Also covers watchdog.Streak: restart only on a sustained mailbox failure.
"""
from __future__ import annotations

import io
import logging
import time
import unittest
import urllib.error
from unittest.mock import patch

import agent
import events_live
import matcher
import sources
import visa
import watchdog

BUDGET_S = 12.0


def _job(i, title, company, location):
    return {"id": f"ch{i}", "title": title, "company": company, "location": location,
            "url": f"https://example.test/{i}", "description": f"{company} hiring {title}. SQL Python.",
            "created": time.strftime("%Y-%m-%d", time.gmtime(time.time() - 2 * 86400)), "source": "fixture"}


FIXTURE = [_job(1, "Data Analyst", "Zopa", "London, United Kingdom"),
           _job(2, "Data Analyst", "Monzo", "London, United Kingdom"),
           _job(3, "Data Analyst", "Wise", "Manchester, United Kingdom"),
           _job(4, "Registered Nurse", "NHS Co", "Leeds, United Kingdom")]
ASK = "Data analyst jobs in London"


def _boom(*a, **k):
    raise ConnectionError("source is down")


def _http_error(code):
    return urllib.error.HTTPError("https://example.test", code, "chaos", {}, io.BytesIO(b""))


class ChaosBase(unittest.TestCase):
    index_jobs = FIXTURE

    def setUp(self):
        agent.reset_history()
        agent._SENDER_STATE.clear()
        sources._LIVE_PAUSED.clear()
        events_live.clear_cache()
        feeds = {"fixture": {"label": "fixture", "jobs": [dict(j) for j in self.index_jobs], "fetched": time.time()}}
        was = sources.enabled()
        sources.set_enabled(True)
        self.addCleanup(sources.set_enabled, was)
        self.addCleanup(sources._LIVE_PAUSED.clear)
        self.addCleanup(events_live.clear_cache)
        for p in (patch.dict(sources._FEEDS, feeds, clear=True),
                  patch.dict(sources.LIVE_SOURCES, {}, clear=True),
                  patch.object(sources, "save_snapshot", lambda *a, **k: None),
                  patch.object(matcher, "adzuna_search", return_value=[]),
                  patch.object(matcher, "llm_score", side_effect=RuntimeError("offline")),
                  patch.object(agent, "_auto_extras", return_value="")):
            p.start()
            self.addCleanup(p.stop)
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)

    def ask(self, text=ASK, sender="chaos"):
        t = time.perf_counter()
        reply = agent.route_message(text, sender)
        self.elapsed = time.perf_counter() - t
        self.assertIsInstance(reply, dict)
        self.assertLess(self.elapsed, BUDGET_S, f"reply took {self.elapsed:.1f}s")
        body = f"{reply.get('title') or ''}\n{reply.get('text') or ''}"
        self.assertTrue(body.strip(), "empty reply")
        return reply, body


class SourcesDownTests(ChaosBase):
    def test_every_live_source_raising_still_returns_index_jobs(self):
        with patch.dict(sources.LIVE_SOURCES, {"The Muse": _boom, "NHS Jobs": _boom}, clear=True):
            _, body = self.ask()
        self.assertIn("Zopa", body)

    def test_every_live_source_raising_does_not_hide_the_failure_from_later_searches(self):
        with patch.dict(sources.LIVE_SOURCES, {"The Muse": _boom}, clear=True):
            self.ask()
            _, body = self.ask(sender="chaos2")  # second user while the source is paused
        self.assertIn("Zopa", body)

    def test_adzuna_raising_does_not_break_a_search(self):
        with patch.object(matcher, "adzuna_search", side_effect=ConnectionError("down")):
            _, body = self.ask()
        self.assertIn("Zopa", body)

    def test_live_source_that_hangs_is_not_waited_on_past_the_budget(self):
        def hang(*a, **k):
            time.sleep(BUDGET_S + 3)
            return []
        with patch.dict(sources.LIVE_SOURCES, {"The Muse": hang}, clear=True):
            _, body = self.ask()
        self.assertIn("Zopa", body)

    def test_slow_network_source_that_answers_late_still_gets_a_reply_in_budget(self):
        def slow(*a, **k):
            time.sleep(2.0)
            return []
        with patch.dict(sources.LIVE_SOURCES, {"The Muse": slow, "NHS Jobs": slow}, clear=True):
            _, body = self.ask()
        self.assertLess(self.elapsed, BUDGET_S)
        self.assertIn("Zopa", body)

    def test_slow_adzuna_does_not_blow_the_budget(self):
        def slow(*a, **k):
            time.sleep(BUDGET_S + 2)
            return []
        with patch.object(matcher, "adzuna_search", slow):
            _, body = self.ask()
        self.assertTrue(body.strip())

    def test_llm_down_falls_back_to_rule_based_matches(self):
        with patch.object(matcher, "llm_score", side_effect=TimeoutError("llm timeout")):
            _, body = self.ask()
        self.assertIn("Zopa", body)


class EmptyIndexHonestyTests(ChaosBase):
    index_jobs: list = []

    def test_everything_down_says_so_instead_of_inventing_jobs(self):
        with patch.dict(sources.LIVE_SOURCES, {"The Muse": _boom}, clear=True), \
                patch.object(matcher, "adzuna_search", side_effect=ConnectionError("down")):
            reply, body = self.ask()
        self.assertNotIn("Zopa", body)
        self.assertNotRegex(body, r"(?m)^\*\*\d+\. ", "a numbered job card was shown with no jobs behind it")
        low = body.lower()
        self.assertTrue(any(w in low for w in ("can't reach", "cannot reach", "no live", "couldn't", "no jobs",
                                               "didn't find", "nothing", "try again", "in a minute", "slow",
                                               "didn't answer")), body[:300])

    def test_everything_down_still_returns_valid_reply_for_a_second_message(self):
        with patch.object(matcher, "adzuna_search", side_effect=ConnectionError("down")):
            self.ask()
            _, body = self.ask("help", sender="chaos")
        self.assertTrue(body.strip())


class HalfTheFeedsDownTests(unittest.TestCase):
    """sources.refresh_index with ten feeds, five of them raising or hanging."""

    def setUp(self):
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        self.jobs = {f"f{i}": [_job(100 + i, "Data Analyst", f"Co{i}", "London, United Kingdom")] for i in range(10)}

    def _tasks(self, hang=False):
        def good(i):
            return lambda: self.jobs[f"f{i}"]

        def bad(i):
            def fn():
                if hang:
                    time.sleep(3)
                raise ConnectionError("feed down")
            return fn
        return [(f"f{i}", f"Feed {i}", good(i) if i % 2 == 0 else bad(i), 3600) for i in range(10)]

    def _refresh(self, tasks, wait=None):
        with patch.dict(sources._FEEDS, {}, clear=True), \
                patch.object(sources, "_index_tasks", return_value=tasks), \
                patch.object(sources, "save_snapshot", lambda *a, **k: None):
            ok = sources.refresh_index(wait)
            with sources._LOCK:
                stored = {k: len(v["jobs"]) for k, v in sources._FEEDS.items()}
        return ok, stored

    def test_failing_feeds_do_not_stop_the_working_ones(self):
        ok, stored = self._refresh(self._tasks())
        self.assertEqual(ok, 5)
        self.assertEqual(sorted(stored), ["f0", "f2", "f4", "f6", "f8"])

    def test_failing_feeds_leave_no_half_written_feed(self):
        _, stored = self._refresh(self._tasks())
        self.assertNotIn("f1", stored)

    def test_hanging_feeds_do_not_hold_the_refresh_past_its_wait(self):
        t = time.perf_counter()
        ok, stored = self._refresh(self._tasks(hang=True), wait=1.0)
        self.assertLess(time.perf_counter() - t, 2.5)
        self.assertEqual(ok, 5)

    def test_search_over_a_half_dead_index_still_answers(self):
        with patch.dict(sources._FEEDS, {}, clear=True):
            for i in range(0, 10, 2):
                sources._store(f"f{i}", f"Feed {i}", self.jobs[f"f{i}"])
            hits = sources.search_index("Data analyst", "London")
        self.assertEqual(len(hits), 5)


class VisaDataMissingTests(ChaosBase):
    def setUp(self):
        super().setUp()
        with visa._lock:
            saved = (visa._index, visa._prefix)
        self.addCleanup(visa.set_index, *saved)
        visa.set_index({}, {})

    def test_visa_register_missing_still_answers_a_sponsorship_question(self):
        _, body = self.ask("I'm an international student and need visa sponsorship. Data analyst jobs in London")
        self.assertTrue(body.strip())

    def test_visa_register_missing_never_claims_a_company_sponsors(self):
        _, body = self.ask("Data analyst jobs in London that sponsor a visa")
        self.assertNotIn("🛂 Sponsors UK visas", body)

    def test_visa_register_missing_gives_no_sponsor_status(self):
        self.assertIsNone(visa.sponsor_status("Zopa"))
        self.assertFalse(visa.is_loaded())

    def test_visa_download_failing_does_not_crash_a_search(self):
        with patch.object(visa, "download", side_effect=ConnectionError("gov.uk down")):
            _, body = self.ask()
        self.assertIn("Zopa", body)


class EventsRateLimitedTests(ChaosBase):
    def test_events_source_answering_429_returns_no_events_not_an_exception(self):
        with patch.object(events_live, "_http_get", side_effect=_http_error(429)):
            result = events_live.find_events("data analyst", "London", budget=5)
        self.assertEqual(result["events"], [])
        self.assertTrue(result["sources_failed"], result)

    def test_events_429_pauses_the_whole_source(self):
        with patch.object(events_live, "_http_get", side_effect=_http_error(429)) as get:
            events_live.find_events("data analyst", "London", budget=5)
            first = get.call_count
            events_live.find_events("data analyst", "Leeds", budget=5)  # a different city: same source is paused
        self.assertEqual(get.call_count, first, "429 should pause the source for every URL, not retry per city")

    def test_events_question_in_chat_while_rate_limited_gets_an_honest_reply(self):
        with patch.object(events_live, "_http_get", side_effect=_http_error(429)):
            self.ask(ASK)
            _, body = self.ask("any events or meetups for me?")
        self.assertTrue(body.strip())

    def test_events_source_hanging_is_cut_off_by_the_budget(self):
        def hang(*a, **k):
            time.sleep(4)
            return ""
        with patch.object(events_live, "_http_get", hang):
            t = time.perf_counter()
            result = events_live.find_events("data analyst", "London", budget=1.0)
        self.assertLess(time.perf_counter() - t, 3.0)
        self.assertEqual(result["events"], [])


class WatchdogChaosTests(unittest.TestCase):
    def test_a_poll_failing_every_second_for_over_five_minutes_restarts(self):
        s = watchdog.Streak(300, 60, 20)
        fired = [s.fail(float(t)) for t in range(0, 320)]
        self.assertTrue(any(fired))
        self.assertFalse(any(fired[:299]), "must not restart before five minutes")

    def test_failures_every_two_minutes_forever_never_restart(self):
        s = watchdog.Streak(300, 60, 20)
        self.assertFalse(any(s.fail(float(t)) for t in range(0, 24 * 3600, 120)))

    def test_flapping_mailbox_never_restarts(self):
        s = watchdog.Streak(300, 60, 20)
        fired = []
        t = 0.0
        for _ in range(200):  # 4 min of failures, 90 s of quiet, repeat
            for _ in range(240):
                fired.append(s.fail(t))
                t += 1
            t += 90
        self.assertFalse(any(fired))

    def test_one_short_blip_never_restarts(self):
        s = watchdog.Streak(300, 60, 20)
        self.assertFalse(any(s.fail(float(t)) for t in range(100, 130)))

    def test_slow_failures_over_the_streak_window_need_min_fails(self):
        s = watchdog.Streak(300, 60, 20)
        self.assertFalse(any(s.fail(float(t)) for t in range(0, 600, 50)))  # 12 fails over 10 min

    def test_recovery_then_new_outage_restarts_only_after_a_full_new_streak(self):
        s = watchdog.Streak(300, 60, 20)
        for t in range(0, 200):
            self.assertFalse(s.fail(float(t)))
        fired = [s.fail(float(t)) for t in range(400, 600)]  # a >60 s gap in between: a new streak starts at 400
        self.assertFalse(any(fired))

    def test_restart_callback_fires_from_the_log_handler_only_on_mailbox_errors(self):
        calls = []
        h = watchdog._Handler(watchdog.Streak(0, 60, 3), lambda: calls.append(1))
        log = logging.getLogger("chaos-watchdog")
        log.propagate = False
        log.addHandler(h)
        self.addCleanup(log.removeHandler, h)
        for _ in range(10):
            log.warning("Agentverse registration failed")  # not the mailbox line
            log.warning("source feed failed")
        self.assertEqual(calls, [])
        for _ in range(3):
            log.warning("Failed to connect to mailbox server: boom")
        self.assertEqual(calls, [1])

    def test_watchdog_off_switch_installs_nothing(self):
        with patch.dict("os.environ", {"JOB_ELF_WATCHDOG": "off"}):
            self.assertIsNone(watchdog.install("chaos-off"))


if __name__ == "__main__":
    unittest.main()
