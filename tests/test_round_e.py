"""Round E (more free job sources): offline tests with small inline payloads, no network."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import sources  # noqa: E402
import sources_uk  # noqa: E402
import sources_us  # noqa: E402

# Pinpoint postings.json, shaped like helpinghands.pinpointhq.com (Dec 2026)
PINPOINT_CARE = {"data": [
    {"id": "538581", "title": "Care Assistant", "url": "https://helpinghands.pinpointhq.com/en/postings/3637",
     "compensation_minimum": 15.9, "compensation_maximum": 15.9, "compensation_currency": "GBP",
     "compensation_frequency": "hour", "compensation_visible": True, "deadline_at": None,
     "description": "<div><strong>Extraordinary Care.</strong> Visit customers in their homes.</div>",
     "workplace_type": "onsite", "published_at": "2026-12-10T09:00:00.000Z",
     "location": {"id": "85508", "city": "Wickford", "name": "Basildon", "postal_code": "SS12 0RA",
                  "province": "Essex"}},
    {"id": "2", "title": "Scheduler", "url": "https://homeinstead.pinpointhq.com/en/postings/2",
     "compensation_visible": False, "compensation_minimum": 99999, "location": {"city": "Warrington",
                                                                              "postal_code": "WA2 8HE"}},
    {"id": "3", "title": "No link"},
]}

# Teamtailor jobs.rss, shaped like jojomamanbebe.teamtailor.com (one UK store, one Irish store)
TEAMTAILOR_RETAIL = b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:tt="https://teamtailor.com/locations"><channel><title>JoJo Maman Bebe</title>
<item><title>Sales  Assistant</title><description>&lt;p&gt;Join our store team&lt;/p&gt;</description>
<pubDate>Thu, 10 Dec 2026 09:30:00 +0000</pubDate><link>https://jojomamanbebe.teamtailor.com/jobs/1-sales</link>
<guid>jj-1</guid><tt:locations><tt:location><tt:city>Bath</tt:city><tt:zip>BA1 1AA</tt:zip>
<tt:country>United Kingdom</tt:country></tt:location></tt:locations></item>
<item><title>Store Manager</title><description>Dublin store</description>
<pubDate>Wed, 09 Dec 2026 09:30:00 +0000</pubDate><link>https://jojomamanbebe.teamtailor.com/jobs/2-mgr</link>
<guid>jj-2</guid><tt:locations><tt:location><tt:city>Dublin</tt:city><tt:country>Ireland</tt:country>
</tt:location></tt:locations></item>
</channel></rss>"""

# Stonefish university feed, shaped like hr-jobs.lancs.ac.uk (ISO-8859-1, ref in the title)
STONEFISH_LANCASTER = """<?xml version="1.0" encoding="ISO-8859-1" ?>
<rss version="2.0"><channel><title>Lancaster University</title>
<item>
  <title><![CDATA[Senior Mechanical Workshop Technician, Physics (1164-26-R)]]></title>
  <link>https://hr-jobs.lancs.ac.uk/rss/click.aspx?ref=1164-26-R</link>
  <guid>https://hr-jobs.lancs.ac.uk/rss/click.aspx?ref=1164-26-R</guid>
  <description><![CDATA[<p>\xa334,610 to \xa338,674 per annum.</p><p> Closing Date: 11 Jan 2027</p>]]></description>
  <category><![CDATA[Support - Technical]]></category>
  <pubDate>Mon, 14 Dec 2026 00:00:00 GMT</pubDate>
</item>
</channel></rss>""".encode("iso-8859-1")


def _sr_page(n: int, total: int) -> dict:
    return {"totalFound": total, "content": [
        {"id": f"{n}-{i}", "name": f"Room Attendant {n}-{i}", "location": {"city": "London", "country": "gb"},
         "releasedDate": "2026-12-10T00:00:00.000Z"} for i in range(100)]}


class PinpointTeamtailorUniTest(unittest.TestCase):
    def test_pinpoint_home_care(self) -> None:
        jobs = sources_uk.parse_pinpoint(PINPOINT_CARE, "Helping Hands", "helpinghands")
        self.assertEqual(len(jobs), 2)
        care = jobs[0]
        self.assertEqual(care["title"], "Care Assistant")
        self.assertIn("Wickford", care["location"])
        self.assertIn("SS12 0RA", care["location"])
        self.assertIn("£16", care["salary"])
        self.assertIn("hour", care["salary"])
        self.assertTrue(care["created"].startswith("2026-12-10"))
        self.assertEqual(care["source"], "Pinpoint · Helping Hands")
        self.assertNotIn("<", care["description"])
        self.assertEqual(jobs[1]["salary"], "")  # compensation hidden

    def test_teamtailor_retail_uk_and_ireland(self) -> None:
        jobs = sources_uk.parse_teamtailor_rss(TEAMTAILOR_RETAIL, "JoJo Maman Bébé", "jojomamanbebe")
        self.assertEqual([j["title"] for j in jobs], ["Sales Assistant", "Store Manager"])
        self.assertIn("Bath", jobs[0]["location"])
        self.assertIn("United Kingdom", jobs[0]["location"])
        self.assertEqual(jobs[1]["location"], "Dublin, Ireland")
        self.assertTrue(jobs[0]["created"].startswith("2026-12-10"))

    def test_stonefish_lancaster(self) -> None:
        jobs = sources_uk.parse_stonefish_rss(STONEFISH_LANCASTER, "Lancaster University", "Lancaster",
                                              "hr-jobs.lancs.ac.uk")
        self.assertEqual(len(jobs), 1)
        job = jobs[0]
        self.assertEqual(job["title"], "Senior Mechanical Workshop Technician, Physics")
        self.assertEqual(job["id"], "uni-hr-jobs.lancs.ac.uk-1164-26-R")
        self.assertEqual(job["closes"], "2027-01-11")
        self.assertEqual(job["salary"], "£35k–£39k")
        self.assertIn("Lancaster", job["location"])

    def test_new_boards_registered(self) -> None:
        keys = {k for k, *_ in sources_uk.index_tasks()}
        for key in ("pinpoint:helpinghands", "pinpoint:homeinstead", "pinpoint:lush", "pinpoint:pod-point",
                    "teamtailor:whitestuff", "teamtailor:jojomamanbebe", "teamtailor:oatly",
                    "uni:hr-jobs.lancs.ac.uk", "uni:jobs.lancashire.ac.uk"):
            self.assertIn(key, keys)
        self.assertNotIn("uni:jobs.uclan.ac.uk", keys)  # old host only redirects
        self.assertNotIn("pinpoint:mariecurie", keys)  # demo board


class SmartRecruitersUkTest(unittest.TestCase):
    def test_accor_uk_board_and_no_sodexo(self) -> None:
        companies = {c["name"]: c for c in sources.load_companies()}
        self.assertEqual(companies["Accor"]["slug"], "AccorHotel")
        self.assertEqual(companies["Accor"]["country"], "gb")
        self.assertNotIn("Sodexo", companies)  # the Sodexo board has no UK jobs (Australia only)

    def test_country_board_pages_up_to_cap(self) -> None:
        urls: list[str] = []

        def fake(url: str, timeout: float) -> dict:
            urls.append(url)
            return _sr_page(len(urls), 478)

        with patch.object(sources, "fetch_json", side_effect=fake):
            jobs = sources.fetch_board({"name": "Aramark", "ats": "smartrecruiters", "slug": "Aramark", "country": "gb"})
        self.assertEqual(len(urls), 5)  # 478 jobs -> 5 pages of 100
        self.assertTrue(all("country=gb" in u for u in urls))
        self.assertIn("offset=400", urls[-1])
        self.assertEqual(len(jobs), 500)

    def test_country_board_never_beyond_cap(self) -> None:
        with patch.object(sources, "fetch_json", side_effect=lambda u, t: _sr_page(0, 4000)) as m:
            sources.fetch_board({"name": "GK", "ats": "smartrecruiters", "slug": "GreeneKing", "country": "gb"})
        self.assertEqual(m.call_count, sources.SR_MAX_PAGES_COUNTRY)

    def test_global_board_keeps_small_cap(self) -> None:
        with patch.object(sources, "fetch_json", side_effect=lambda u, t: _sr_page(0, 4000)) as m:
            sources.fetch_board({"name": "Wise", "ats": "smartrecruiters", "slug": "Wise"})
        self.assertEqual(m.call_count, sources.SR_MAX_PAGES)


class AggregatorDedupeTest(unittest.TestCase):
    def _job(self, jid: str, source: str, title: str = "Barista", company: str = "Pret A Manger") -> dict:
        return {"id": jid, "title": title, "company": company, "source": source}

    def test_employer_posting_beats_arbeitnow(self) -> None:
        agg = self._job("an-1", "Arbeitnow")
        own = self._job("tt-pret-1", "Teamtailor · Pret A Manger")
        other = self._job("gh-x", "Greenhouse · X", title="Chef", company="X")
        for lists in (([agg, other, own],), ([agg], [other], [own]), ([own, agg, other],)):
            out = sources.merge_jobs(*lists)
            self.assertEqual({j["id"] for j in out}, {"tt-pret-1", "gh-x"})
        # order otherwise kept: the employer job takes its own place in the list
        self.assertEqual([j["id"] for j in sources.merge_jobs([agg, other, own])], ["gh-x", "tt-pret-1"])

    def test_aggregator_kept_when_alone(self) -> None:
        out = sources.merge_jobs([self._job("an-1", "Arbeitnow"), self._job("an-2", "Arbeitnow", title="Chef")])
        self.assertEqual([j["id"] for j in out], ["an-1", "an-2"])

    def test_is_aggregator(self) -> None:
        self.assertTrue(sources.is_aggregator({"source": "Arbeitnow"}))
        self.assertTrue(sources.is_aggregator({"source": "via Remote OK"}))
        self.assertFalse(sources.is_aggregator({"source": "Pinpoint · Helping Hands"}))
        self.assertFalse(sources.is_aggregator({}))


class UnpublishedSwitchTest(unittest.TestCase):
    def test_off_drops_every_unpublished_feed_uk_and_us(self) -> None:
        # owner decision 14 Dec 2026: governmentjobs.com (NEOGOV) bans scraping, so it is behind the switch too
        unpublished = ("oracle:", "workday:", "workday-us:", "amazon", "neogov")
        with patch.object(sources_uk, "UNPUBLISHED_SOURCES", False):
            keys = [k for k, *_ in sources_uk.index_tasks() + sources_us.index_tasks()]
        self.assertFalse([k for k in keys if k.startswith(unpublished)])
        self.assertIn("nyc-jobs", keys)  # published open data stays on
        with patch.object(sources_uk, "UNPUBLISHED_SOURCES", True):
            keys = [k for k, *_ in sources_uk.index_tasks() + sources_us.index_tasks()]
        for prefix in unpublished:
            self.assertTrue(any(k.startswith(prefix) for k in keys), prefix)


if __name__ == "__main__":
    unittest.main()
