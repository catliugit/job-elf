"""Extra job sources: parsers, index filtering, merge/dedupe, failure isolation (all HTTP mocked)."""

from __future__ import annotations

import io
import json
import os
import sys
import unittest
import urllib.parse
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import agent  # noqa: E402
import cards  # noqa: E402
import matcher  # noqa: E402
import sources  # noqa: E402
from jobs import AdzunaConfigError  # noqa: E402

NO_LLM = {"provider": "local-stub", "api_key": "", "base_url": "", "model_id": ""}

GREENHOUSE = {"jobs": [{
    "id": 101, "title": "Data Analyst", "absolute_url": "https://boards.greenhouse.io/monzo/jobs/101",
    "location": {"name": "London"}, "first_published": "2026-12-01T10:00:00Z",
    "content": "&lt;p&gt;We use &lt;strong&gt;SQL&lt;/strong&gt; and Python&lt;/p&gt;",
}]}
LEVER = [{
    "id": "abc", "text": "Senior Data Analyst", "hostedUrl": "https://jobs.lever.co/zopa/abc",
    "categories": {"location": "London", "team": "Data"}, "createdAt": 1796000000000, "workplaceType": "hybrid",
    "descriptionPlain": "SQL, Looker", "salaryRange": {"min": 60000, "max": 75000, "currency": "GBP", "interval": "per-year-salary"},
}]
ASHBY = {"jobs": [
    {"id": "x1", "title": "Product Designer", "location": "London", "isRemote": True, "workplaceType": "Remote",
     "jobUrl": "https://jobs.ashbyhq.com/synthesia/x1", "descriptionPlain": "Figma", "publishedAt": "2026-12-02",
     "isListed": True, "compensation": {"compensationTierSummary": "£70K – £90K • Offers Equity"}},
    {"id": "x2", "title": "Hidden", "location": "London", "isListed": False, "jobUrl": "https://x"},
]}
HN_ITEM = {"children": [
    {"id": 1, "created_at": "2026-12-01", "text": "Acme (YC S21) | Senior Software Engineer | London, UK | ONSITE | £90k-£120k<p>We build things."},
    {"id": 2, "created_at": "2026-12-01", "text": "Foo | REMOTE (worldwide) | Data Scientist<p>Join us"},
    {"id": 3, "created_at": "2026-12-01", "text": None},
]}
REMOTIVE = {"jobs": [{
    "id": 7, "url": "https://remotive.com/remote-jobs/software-dev/7", "title": "Software Engineer",
    "company_name": "RemoteCo", "candidate_required_location": "Europe", "salary": "$100k",
    "description": "<p>Python</p>", "publication_date": "2026-12-10T00:00:00",
}]}
ARBEITNOW = {"data": [{
    "slug": "dev-berlin-1", "company_name": "BerlinCo", "title": "Software Engineer", "description": "<p>Go</p>",
    "remote": True, "url": "https://www.arbeitnow.com/jobs/dev-berlin-1", "location": "Berlin", "created_at": 1796000000,
}]}
MUSE = {"results": [{
    "id": 55, "name": "Data Analyst", "company": {"name": "MuseCo"}, "locations": [{"name": "London, United Kingdom"}],
    "refs": {"landing_page": "https://www.themuse.com/jobs/museco/data-analyst"}, "contents": "<p>SQL</p>",
    "publication_date": "2026-12-05",
}]}


def fake_urlopen_factory(routes: dict[str, object]):
    class _Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def _urlopen(req, timeout=None):
        url = req.full_url if hasattr(req, "full_url") else str(req)
        for needle, payload in routes.items():
            if needle in url:
                if isinstance(payload, Exception):
                    raise payload
                return _Resp(json.dumps(payload).encode())
        raise OSError("no route")

    return _urlopen


class ParserTests(unittest.TestCase):
    def test_greenhouse(self) -> None:
        with patch("urllib.request.urlopen", side_effect=fake_urlopen_factory({"boards-api.greenhouse.io/v1/boards/monzo": GREENHOUSE})):
            jobs = sources.fetch_board({"name": "Monzo", "ats": "greenhouse", "slug": "monzo"})
        self.assertEqual(len(jobs), 1)
        j = jobs[0]
        self.assertEqual((j["title"], j["company"], j["location"]), ("Data Analyst", "Monzo", "London"))
        self.assertEqual(j["source"], "Greenhouse · Monzo")
        self.assertEqual(j["id"], "gh-monzo-101")
        self.assertIn("SQL", j["description"])
        self.assertNotIn("<", j["description"])

    def test_lever(self) -> None:
        j = sources.parse_lever(LEVER, "Zopa", "zopa")[0]
        self.assertEqual(j["title"], "Senior Data Analyst")
        self.assertEqual(j["salary"], "£60k–£75k")
        self.assertEqual(j["source"], "Lever · Zopa")
        self.assertEqual(j["url"], "https://jobs.lever.co/zopa/abc")
        self.assertTrue(j["created"].startswith("2026"))

    def test_ashby(self) -> None:
        jobs = sources.parse_ashby(ASHBY, "Synthesia", "synthesia")
        self.assertEqual(len(jobs), 1)  # unlisted job skipped
        self.assertEqual(jobs[0]["salary"], "£70K – £90K")
        self.assertIn("Remote", jobs[0]["location"])
        self.assertEqual(jobs[0]["source"], "Ashby · Synthesia")

    def test_hn_first_line(self) -> None:
        p = sources.parse_hn_first_line(HN_ITEM["children"][0]["text"])
        self.assertEqual(p["company"], "Acme")
        self.assertEqual(p["role"], "Senior Software Engineer")
        self.assertIn("London", p["location"])
        self.assertIn("£90k", p["salary"])
        jobs = sources.parse_hn_comments(HN_ITEM)
        self.assertEqual(len(jobs), 2)
        self.assertEqual(jobs[0]["url"], "https://news.ycombinator.com/item?id=1")
        self.assertEqual(jobs[0]["source"], "Hacker News")
        self.assertEqual(jobs[1]["title"], "Data Scientist")
        self.assertIn("REMOTE", jobs[1]["location"])

    def test_hn_fetch_picks_who_is_hiring(self) -> None:
        stories = {"hits": [
            {"title": "Ask HN: Who wants to be hired? (December 2026)", "objectID": "9"},
            {"title": "Ask HN: Who is hiring? (December 2026)", "objectID": "8"},
        ]}
        routes = {"search_by_date": stories, "items/8": HN_ITEM, "items/9": {"children": []}}
        with patch("urllib.request.urlopen", side_effect=fake_urlopen_factory(routes)):
            self.assertEqual(len(sources.fetch_hn()), 2)

    def test_remotive(self) -> None:
        j = sources.parse_remotive(REMOTIVE)[0]
        self.assertEqual(j["location"], "Remote (Europe)")
        self.assertEqual(j["source"], "Remotive")
        self.assertTrue(j["url"].startswith("https://remotive.com/"))  # link back, per their terms

    def test_arbeitnow(self) -> None:
        j = sources.parse_arbeitnow(ARBEITNOW)[0]
        self.assertEqual(j["company"], "BerlinCo")
        self.assertIn("Berlin", j["location"])
        self.assertIn("Remote", j["location"])
        self.assertEqual(j["source"], "Arbeitnow")

    def test_muse(self) -> None:
        with patch("urllib.request.urlopen", side_effect=fake_urlopen_factory({"themuse.com/api/public/jobs": MUSE})) as m:
            jobs = sources.muse_search("Data analyst", "London")
        url = m.call_args.args[0].full_url
        self.assertIn("category=Data+and+Analytics", url)
        self.assertIn(urllib.parse.quote_plus("London, United Kingdom"), url)
        self.assertEqual(jobs[0]["company"], "MuseCo")
        self.assertEqual(jobs[0]["source"], "The Muse")


class IndexTests(unittest.TestCase):
    def setUp(self) -> None:
        sources.clear_index()

    def tearDown(self) -> None:
        sources.clear_index()
        sources.set_enabled(False)

    def test_role_matching(self) -> None:
        self.assertTrue(sources.role_matches("Data analyst", "Senior Data Analyst, Payments"))
        self.assertTrue(sources.role_matches("Nursing", "Staff Nurse"))
        self.assertTrue(sources.role_matches("graphic designer", "Graphic Design Lead"))
        self.assertFalse(sources.role_matches("Data analyst", "Data Engineer"))
        self.assertFalse(sources.role_matches("Software engineer", "Account Executive"))

    def test_location_filter_prefers_city_then_uk_and_remote(self) -> None:
        jobs = [
            {"id": "1", "title": "x", "location": "London"},
            {"id": "2", "title": "x", "location": "Manchester, UK"},
            {"id": "3", "title": "x", "location": "Remote (Europe)"},
            {"id": "4", "title": "x", "location": "San Francisco"},
        ]
        got = [j["id"] for j in sources.location_filter(jobs, "London")]
        self.assertEqual(got[0], "1")
        self.assertIn("2", got)
        self.assertIn("3", got)
        self.assertNotIn("4", got)
        self.assertEqual([j["id"] for j in sources.location_filter(jobs, "Remote UK")], ["3"])
        # a remote top-up must be open to the searcher's country: 'Remote (Europe)' is not, for San Francisco
        self.assertEqual([j["id"] for j in sources.location_filter(jobs, "San Francisco")], ["4"])

    def test_refresh_isolates_failing_feed(self) -> None:
        companies = [{"name": "Monzo", "ats": "greenhouse", "slug": "monzo"}, {"name": "Zopa", "ats": "lever", "slug": "zopa"}]
        routes = {
            "greenhouse.io/v1/boards/monzo": GREENHOUSE,
            "api.lever.co/v0/postings/zopa": TimeoutError("slow"),
            "search_by_date": {"hits": []},
            "arbeitnow.com": ARBEITNOW,
            "remotive.com": OSError("down"),
        }
        with patch.object(sources, "load_companies", return_value=companies), \
             patch.object(sources, "save_snapshot"), \
             patch("urllib.request.urlopen", side_effect=fake_urlopen_factory(routes)), \
             self.assertLogs("job_elf.sources", level="WARNING") as logs:
            ok = sources.refresh_index(wait_seconds=5)
        self.assertEqual(ok, 3)  # monzo, hn (empty), arbeitnow
        n_jobs, n_feeds = sources.index_stats()
        self.assertEqual(n_jobs, 1 + 2)  # 1 Greenhouse + 2 Arbeitnow pages
        self.assertEqual(n_feeds, 2)
        joined = "\n".join(logs.output)
        self.assertIn("Lever · Zopa TimeoutError", joined)
        self.assertIn("Remotive OSError", joined)

    def test_snapshot_roundtrip(self) -> None:
        import tempfile

        sources._store("greenhouse:monzo", "Greenhouse · Monzo", sources.parse_greenhouse(GREENHOUSE, "Monzo", "monzo"))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "index.json"
            sources.save_snapshot(path)
            sources.clear_index()
            self.assertEqual(sources.load_snapshot(path), 1)
        self.assertEqual(sources.index_stats(), (1, 1))

    def test_merge_dedupe(self) -> None:
        a = {"id": "1", "title": "Data Analyst", "company": "Monzo", "source": "Adzuna"}
        b = {"id": "gh-monzo-1", "title": "data analyst ", "company": "MONZO", "source": "Greenhouse · Monzo"}
        c = {"id": "1", "title": "Other", "company": "Other"}
        merged = sources.merge_jobs([a], [b], [c])
        # one copy of the Monzo job, and it is the employer's own posting (Adzuna is an aggregator, round A review)
        self.assertEqual([j.get("source") for j in merged], ["Greenhouse · Monzo", None])
        self.assertEqual(len({j["id"] for j in merged}), len(merged))

    def test_live_source_failure_is_isolated(self) -> None:
        def boom(*_a, **_k):
            raise RuntimeError("down")

        def ok(role, location, timeout):
            return sources.parse_muse(MUSE)

        with patch.dict(sources.LIVE_SOURCES, {"Broken": boom, "The Muse": ok}, clear=True):
            jobs, answered = sources.live_search("Data analyst", "London", timeout=1.0)
        self.assertEqual(answered, ["The Muse"])
        self.assertEqual(len(jobs), 1)


class WhoToMessageTests(unittest.TestCase):
    def test_link(self) -> None:
        url = sources.who_to_message_url("Senior Data Analyst", "Monzo")
        self.assertEqual(url, "https://www.linkedin.com/search/results/people/?keywords=Head%20of%20Data%20%22Monzo%22")
        self.assertIn("Engineering%20Manager", sources.who_to_message_url("Backend Engineer", "Wise"))
        self.assertIn("Recruiter%20%22Acme%22", sources.who_to_message_url("Warehouse Operative", "Acme"))
        self.assertEqual(sources.who_to_message_url("Data Analyst", ""), "")

    def test_head_noun_wins(self) -> None:
        self.assertEqual(sources.hiring_title("Product Designer"), "Head of Design")
        self.assertEqual(sources.hiring_title("Senior Software Engineers (frontend w/ design background)"), "Engineering Manager")
        self.assertEqual(sources.hiring_title("Careers Advisor"), "Recruiter")

    def test_long_hn_title_is_trimmed(self) -> None:
        text = "Bigco | " + ", ".join(f"Software Engineer {i}" for i in range(12)) + " | REMOTE<p>x"
        job = sources.parse_hn_comments({"children": [{"id": 9, "text": text}]})[0]
        self.assertLessEqual(len(job["title"]), 80)
        self.assertTrue(job["title"].startswith("Software Engineer 0"))


class FindMatchesMultiSourceTests(unittest.TestCase):
    def setUp(self) -> None:
        agent.reset_history()
        sources.clear_index()
        sources.set_enabled(True)
        sources._store("greenhouse:monzo", "Greenhouse · Monzo", sources.parse_greenhouse(GREENHOUSE, "Monzo", "monzo"))
        sources._store("lever:zopa", "Lever · Zopa", sources.parse_lever(LEVER, "Zopa", "zopa"))
        self._env = dict(os.environ)
        os.environ["ADZUNA_APP_ID"] = ""
        os.environ["ADZUNA_APP_KEY"] = ""

    def tearDown(self) -> None:
        sources.clear_index()
        sources.set_enabled(False)
        agent.reset_history()
        os.environ.clear()
        os.environ.update(self._env)

    def test_no_adzuna_keys_but_index_has_jobs_gives_normal_results(self) -> None:
        with patch.dict(sources.LIVE_SOURCES, {}, clear=True), \
             patch.object(matcher, "resolve_llm_config", return_value=NO_LLM):
            reply = agent.route_message("Data analyst jobs in London, SQL and Python, junior", "agent1qmulti")
        self.assertTrue(reply["title"].startswith("Job Elf · Your"), reply["title"])
        self.assertNotIn("not connected", reply["title"])
        self.assertIn("Monzo", reply["text"])
        # Zopa (Lever) scores below 70% fit, so it is never listed, not even later under "more"
        ranked = agent._get_state("agent1qmulti")["ranked"]
        self.assertNotIn("via Lever · Zopa", " ".join(f"via {j.get('source')}" for j in ranked))
        self.assertNotIn("Zopa", reply["text"])
        self.assertNotIn("Who to message ↗", reply["text"])  # per-job link removed; people section instead
        self.assertIn("Checked 2 live jobs today", reply["text"])
        payload = json.dumps(reply["metadata"])
        self.assertNotIn("Who to message", payload)

    def test_adzuna_and_live_sources_merge(self) -> None:
        adz = [{"id": "a1", "title": "Data Analyst", "company": "Monzo", "location": "London", "salary": "",
                "url": "https://adzuna/a1", "description": "SQL", "created": ""}]
        with patch.dict(sources.LIVE_SOURCES, {"The Muse": lambda r, l, t: sources.parse_muse(MUSE)}, clear=True), \
             patch.object(matcher, "adzuna_search", return_value=adz), \
             patch.object(matcher, "resolve_llm_config", return_value=NO_LLM):
            res = matcher.find_matches("Data analyst jobs in London, SQL")
        self.assertIsNone(res["error"])
        by_source = {j["source"] for j in res["ranked"]}
        # Monzo deduped: the employer's Greenhouse posting is kept over the Adzuna copy (round A review)
        self.assertEqual(by_source, {"Greenhouse · Monzo", "Lever · Zopa", "The Muse"})
        self.assertEqual(res["n_sources"], 4)
        self.assertEqual(res["n_scanned"], 2 + 1 + 1)

    def test_all_sources_empty_and_no_keys_needs_setup(self) -> None:
        sources.clear_index()
        with patch.dict(sources.LIVE_SOURCES, {}, clear=True), \
             patch.object(matcher, "adzuna_search", side_effect=AdzunaConfigError("no keys")):
            reply = agent.route_message("Data analyst jobs in London, junior", "agent1qmulti2")
        self.assertEqual(reply["status"], "needs_setup")

    def test_card_shows_source(self) -> None:
        result = {"role": "Data analyst", "location": "London", "mode": "quick match", "n_jobs": 1,
                  "n_scanned": 100, "n_sources": 5, "biggest_gap": None,
                  "matches": [{"id": "1", "title": "Data Analyst", "company": "Monzo", "location": "London",
                               "url": "https://x", "score": 80, "why": "w", "source": "Greenhouse · Monzo"}]}
        text, meta = cards.results_card(result)
        self.assertIn("Checked 100 live jobs today", text)
        self.assertNotIn("via Greenhouse", meta["card_payload"])  # source names mean nothing to most users
        self.assertIn("Apply at Monzo", meta["card_payload"])
        self.assertNotIn("linkedin.com/search/results/people", meta["card_payload"])  # per-job link removed


if __name__ == "__main__":
    unittest.main(verbosity=2)


class AdzunaCountryTests(unittest.TestCase):
    def test_country_detection(self):
        from jobs import adzuna_country
        self.assertEqual(adzuna_country("Manchester"), ("gb", "Manchester"))
        self.assertEqual(adzuna_country(None), ("gb", ""))
        self.assertEqual(adzuna_country("New York"), ("us", "New York"))
        self.assertEqual(adzuna_country("Berlin, Germany"), ("de", "Berlin, Germany"))
        self.assertEqual(adzuna_country("Canada"), ("ca", ""))
        self.assertEqual(adzuna_country("Sydney"), ("au", "Sydney"))
        self.assertEqual(adzuna_country("Bangalore"), ("in", "Bangalore"))
