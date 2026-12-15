"""Place parsing in what users type (geo.parse_place + matcher._find_location + agent._pick_city).

(a) misspelt places fuzzy-match the gazetteer (population-weighted, only when one place clearly wins)
(b) US ZIP codes and UK postcodes after 'jobs in ...'
(c) 'jobs <state>' / '<role> <state>' with no 'in'
(d) a town name several places share: the likeliest is searched and shown, with how to ask for the other
plus: one scan of the index per role per message (sources.role_scan_cache)."""
from __future__ import annotations

import re
import time
import unittest
from unittest.mock import patch

import agent
import geo
import matcher
import sources


def loc(text: str):
    return matcher.parse_request(text).get("location")


class TypoPlaces(unittest.TestCase):
    def test_misspelt_big_places_are_fixed(self):
        self.assertEqual(loc("barista jobs in Las Veegas"), "Las Vegas")
        self.assertEqual(loc("nurse jobs in Manchster"), "Manchester")
        self.assertEqual(loc("teacher Edinbrugh"), "Edinburgh")
        self.assertEqual(geo.parse_place("Califrnia")["kind"], "admin1")
        self.assertEqual(geo.parse_place("Germnay")["country"], "DE")

    def test_job_words_are_never_turned_into_places(self):
        for word in ("Teacher", "Nursing", "Barista", "Retail", "Plumber"):
            self.assertIsNone(geo.parse_place(word).get("corrected"), word)
        self.assertIsNone(loc("marketing manager"))
        self.assertIsNone(loc("python developer"))
        self.assertIsNone(loc("kitchen porter"))  # never 'Portel' (a Brazilian town one letter away)
        self.assertIsNone(geo.parse_place("Porter").get("corrected"))

    def test_one_swapped_letter_in_a_county(self):
        self.assertEqual(loc("kicthen porter in Surery"), "Surrey")
        self.assertEqual(loc("payroll admnistrator jobs in Coclhester"), "Colchester")

    def test_a_close_call_between_two_places_is_not_guessed(self):
        self.assertIsNone(geo._fuzzy(geo._db(), "zzzzzz"))
        self.assertIsNone(geo._fuzzy(geo._db(), "lond"))  # too short to correct safely


class Postcodes(unittest.TestCase):
    def test_us_zip_codes(self):
        self.assertEqual(loc("jobs in 10001"), "New York")
        self.assertEqual(loc("barista 94105"), "San Francisco")
        p = geo.parse_place("60601")
        self.assertEqual((p["kind"], p["country"], p["admin1"], p["postcode"]), ("city", "US", "IL", "60601"))

    def test_uk_postcodes_name_their_town(self):
        self.assertEqual(loc("retail jobs in SW1A 1AA"), "London")
        self.assertEqual(loc("nurse jobs near M1 1AE"), "Manchester")
        self.assertEqual(loc("jobs in EH1 1YZ"), "Edinburgh")
        self.assertEqual(loc("barista jobs in CF10 1AA"), "Cardiff")

    def test_a_full_postcode_needs_no_in(self):
        self.assertEqual(loc("ux designer L1 8JQ"), "Liverpool")
        self.assertEqual(loc("systems administrator - L1 8JQ"), "Liverpool")


class StateWithoutIn(unittest.TestCase):
    def test_role_then_state(self):
        self.assertEqual(loc("jobs texas"), "Texas")
        self.assertEqual(loc("nurse California"), "California")
        self.assertEqual(loc("software engineer Ohio"), "Ohio")
        self.assertEqual(loc("plumber Ontario"), "Ontario")
        self.assertEqual(loc("civil engineer jobs West Yorkshire"), "West Yorkshire")
        self.assertEqual(matcher.parse_request("nurse California").get("role"), "nurse")

    def test_country_and_name_words(self):
        self.assertEqual(loc("retail assistant Germany"), "Germany")
        self.assertIsNone(loc("sales Jordan"))  # a name far more often than the country


class AmbiguousTowns(unittest.TestCase):
    def pick(self, text):
        return agent._pick_city(matcher.parse_request(text))

    def test_portland_is_pinned_to_oregon_and_says_so(self):
        req, note = self.pick("data analyst jobs in Portland")
        self.assertEqual(req["location"], "Portland, Oregon")
        self.assertIn("Portland, Oregon", note)
        self.assertIn("jobs in Portland, Maine", note)

    def test_other_country_towns_are_named_with_how_to_switch(self):
        req, note = self.pick("barista jobs in Cambridge")  # 146k vs Cambridge, Ontario 130k: near the same size
        self.assertEqual(req["location"], "Cambridge")  # the UK search stands; the note says which
        self.assertIn("Cambridge, England", note)
        self.assertIn("Cambridge, Ontario", note)

    def test_no_note_for_a_far_smaller_namesake_abroad(self):
        # release blocker (RC 18e6f16): 'I read Manchester as Manchester, England. For Richmond, Virginia, ...'
        for text in ("nurse jobs in Manchester", "nurse jobs in Birmingham", "teacher jobs in Boston"):
            req, note = self.pick(text)
            self.assertEqual(note, "", text)
            self.assertNotIn(",", req["location"], text)

    def test_a_former_name_is_never_a_rival(self):
        # GeoNames lists 'Manchester' among Richmond, Virginia's alternate names (an annexed town)
        names = {(c["name"], c["country"]) for c in geo.parse_place("Manchester")["candidates"]}
        self.assertNotIn(("Richmond", "US"), names)
        self.assertNotIn(("Paterson", "US"), names)
        self.assertIn(("Manchester", "US"), names)  # Manchester, New Hampshire is a real one, named as itself
        self.assertEqual(geo.parse_place("Newcastle", "GB")["name"], "Newcastle upon Tyne")  # a short name still is

    def test_a_district_is_never_picked_over_a_real_town(self):
        # Gravesend, New York is a Brooklyn neighbourhood (PPLX): the Kent town is the one
        self.assertEqual(geo.parse_place("Gravesend")["country"], "GB")
        self.assertEqual(geo.parse_place("Kensington")["kind"], "city")  # all-district names are still found

    def test_uk_towns_win_a_near_tie(self):
        req, note = self.pick("nurse jobs in Gloucester")  # England 132k vs Gloucester, Ontario 150k
        self.assertEqual(req["location"], "Gloucester, England")
        self.assertIn("For Gloucester, Ontario", note)
        # review 3b: with no home country the note never names a town the results aren't in. Lancaster's UK town is
        # searched (pinned) and California named; it was 'Lancaster, California' over UK jobs
        req, note = self.pick("nurse jobs in Lancaster")
        self.assertEqual(req["location"], "Lancaster, England")
        self.assertIn("For Lancaster, California", note)
        req, note = self.pick("nurse jobs in Worcester")
        self.assertEqual(req["location"], "Worcester, England")
        self.assertNotIn("as Worcester, Massachusetts", note)

    def test_no_note_when_no_town_can_be_told_apart(self):
        # no home country and no UK or US town of the name: every Kingston is searched, so no note names one
        req, note = self.pick("nurse jobs in Kingston")
        self.assertEqual((req["location"], note), ("Kingston", ""))
        req, note = self.pick("nurse jobs in Edmonton")  # Alberta 1M dwarfs Edmonton in London: no UK pin
        self.assertNotIn("England", req["location"] + note)

    def test_bristol_never_names_independence_missouri(self):
        req, note = self.pick("nurse jobs in Bristol")  # review 3a: an alternate-name town, as with Richmond
        self.assertNotIn("Independence", note)

    def test_birmingham_alabama_typed_out_still_works(self):
        import places

        self.assertEqual(loc("nurse jobs in Birmingham, Alabama"), "Birmingham, Alabama")
        req, note = self.pick("nurse jobs in Birmingham, Alabama")
        self.assertEqual((req["location"], note), ("Birmingham, Alabama", ""))
        self.assertTrue(places.in_place("Birmingham, AL", "Birmingham, Alabama"))
        self.assertFalse(places.in_place("Birmingham, B1 1AA, United Kingdom", "Birmingham, Alabama"))
        self.assertTrue(places.in_place("Birmingham, B1 1AA, United Kingdom", "Birmingham"))
        self.assertFalse(places.in_place("Birmingham, AL", "Birmingham"))

    def test_washington_is_dc_and_says_so(self):
        req, note = self.pick("nurse jobs in Washington")  # review LOW: live's DC note came back
        self.assertEqual(req["location"], "Washington DC")
        self.assertIn("Washington DC", note)
        self.assertIn("jobs in Washington state", note)

    def test_every_rival_is_a_real_town_named_as_itself(self):
        for name in ("Manchester", "Cambridge", "Portland", "Lincoln", "Worcester", "Perth", "Richmond", "Columbus",
                     "Springfield", "Santa Maria", "Hamilton", "Reading", "York", "Plymouth"):
            req, note = agent._pick_city({"role": "nurse", "location": name})
            m = re.match(r"I read (.+?) as (.+?)\. For (.+?), send: nurse jobs in (.+?)\.$", note) if note else None
            if note:
                self.assertTrue(m, note)
                self.assertNotEqual(m.group(2), m.group(3), note)
                self.assertEqual(m.group(3), m.group(4), note)
                self.assertEqual(m.group(3).split(",")[0], name, note)  # the rival carries the name asked for

    def test_the_correction_is_understood(self):
        self.assertEqual(loc("data analyst jobs in Portland, Maine"), "Portland, Maine")
        req, note = self.pick("data analyst jobs in Portland, Maine")
        self.assertEqual((req["location"], note), ("Portland, Maine", ""))

    def test_region_after_the_town_without_a_comma(self):
        self.assertEqual(loc("junior developer jobs in London Ontario"), "London, Ontario")
        self.assertEqual(loc("security guard jobs in Cambridge MA?"), "Cambridge, MA")

    def test_a_uk_nation_after_the_town_is_kept_and_obeyed(self):
        import places

        self.assertEqual(loc("receptionist job near Newport, Wales"), "Newport, Wales")
        self.assertTrue(places.in_place("Newport, NP20 1AA", "Newport, Wales"))
        self.assertFalse(places.in_place("Newport, PO30 5QT, United Kingdom", "Newport, Wales"))  # Isle of Wight

    def test_no_note_when_one_place_dwarfs_the_rest(self):
        self.assertEqual(self.pick("nurse jobs in London")[1], "")
        self.assertEqual(self.pick("nurse jobs in Paris")[1], "")

    def test_newcastle_is_newcastle_upon_tyne_in_the_uk(self):
        self.assertEqual(geo.parse_place("Newcastle", "GB")["name"], "Newcastle upon Tyne")


class ReviewPlaceFindings(unittest.TestCase):
    """The RC review's place findings (18e6f16): each one stays fixed."""

    def test_a_salary_is_never_a_zip(self):
        for text, want in (("nurse jobs in Leeds 30000", "Leeds"), ("nurse jobs in Leeds £30000", "Leeds"),
                           ("data analyst London 45000", "London"), ("band 5 nurse Leeds 28407", "Leeds"),
                           ("nurse 30000", None), ("teacher 45k", None), ("chef salary 32000", None)):
            self.assertEqual(loc(text), want, text)
        self.assertEqual(loc("barista 10001"), "New York")  # a real ZIP said last still works
        self.assertEqual(loc("jobs in 10001"), "New York")

    def test_chat_words_are_never_misspelt_places(self):
        for text in ("maybe later", "see you later", "talk later", "ok thank", "I'm hungry", "nurse later"):
            self.assertIsNone(loc(text), text)
        self.assertEqual(loc("teacher edinbrugh"), "Edinburgh")  # after a job, a misspelt town is still fixed
        self.assertEqual(loc("nurse jobs manchster"), "Manchester")

    def test_a_uk_town_by_the_first_part_of_its_name(self):
        import places

        self.assertTrue(places.in_place("Kingston upon Thames, United Kingdom", "Kingston"))
        self.assertTrue(places.in_place("Stoke-on-Trent, ST1 1AA", "Stoke"))
        self.assertTrue(places.in_place("Burton upon Trent", "Burton"))
        self.assertFalse(places.in_place("Kingston upon Thames", "Kingston, Jamaica"))
        self.assertNotIn(("Kingston upon Hull", "GB"),
                         {(c["name"], c["country"]) for c in geo.parse_place("Kingston")["candidates"]})
        # re-review N2: Hull is never 'Kingston' (200 miles from Kingston upon Thames)
        self.assertFalse(places.in_place("Kingston upon Hull, United Kingdom", "Kingston"))
        self.assertTrue(places.in_place("Kingston upon Hull, United Kingdom", "Hull"))

    def test_uk_places_are_never_pinned_to_a_town_abroad(self):
        # re-review N1: 'nurse jobs in Richmond' was pinned to Richmond, Virginia and lost the Richmond, London job
        import places

        for text in ("nurse jobs in Richmond", "nurse jobs in Westminster", "nurse jobs in Newark",
                     "nurse jobs in Waterford", "nurse jobs in St John's"):
            req, note = agent._pick_city(matcher.parse_request(text))
            self.assertEqual(req["location"], matcher.parse_request(text)["location"], text)
            self.assertEqual(note, "", text)
        self.assertTrue(places.in_place("Richmond, London, TW9 1AA, United Kingdom", "Richmond"))

    def test_sweep_every_uk_place_name(self):
        """Every GB place name in the gazetteer: a pin never moves the search out of the country the name is
        searched in by default (country_of), and with no default it only ever pins the UK town."""
        import places

        db = geo._db()
        names = {db.name(i) for i in range(len(db.c_name)) if db.c_cc[i] == "GB"}
        gb = re.compile(r", (?:England|Scotland|Wales|Northern Ireland|UK)$")
        bad = []
        for name in sorted(names):
            req, _ = agent._pick_city({"role": "nurse", "location": name})
            pin = req["location"]
            if pin == name or gb.search(pin):
                continue
            home = places.iso_country(places.country_of(name) or "")
            pinned = places.iso_country(places.country_of(pin) or "") or geo.parse_place(pin).get("country")
            if name == "Washington" and pin == "Washington DC":
                continue  # asked for (RC review): a bare 'Washington' is DC, as live searched it
            if not home or pinned != home:
                bad.append((name, pin))
        self.assertEqual(bad, [])


class UkCounties(unittest.TestCase):
    """Metro counties and counties are searched and echoed as the county, never collapsed to a city in them."""

    def test_county_is_the_place(self):
        for text, want in (("cashier positions in Greater Manchester", "Greater Manchester"),
                           ("nurse jobs in West Midlands", "West Midlands"), ("jobs in Merseyside", "Merseyside"),
                           ("teacher jobs in West Yorkshire", "West Yorkshire"), ("care jobs Tyne and Wear", "Tyne and Wear"),
                           ("jobs South Yorkshire", "South Yorkshire"), ("it support, Cornwall", "Cornwall"),
                           ("Veterinary nurse Lancashire", "Lancashire"), ("support worker in Essex", "Essex")):
            self.assertEqual(loc(text), want, text)

    def test_county_search_covers_its_towns(self):
        import places

        self.assertTrue(places.in_place("Bolton, BL1 1AA, United Kingdom", "Greater Manchester"))
        self.assertTrue(places.in_place("Manchester", "Greater Manchester"))
        self.assertFalse(places.in_place("Leeds", "Greater Manchester"))
        self.assertTrue(places.in_place("Truro, TR1 2AA, United Kingdom", "Cornwall"))
        self.assertTrue(places.in_place("Birmingham, B1 1AA", "West Midlands"))
        self.assertTrue(places.in_place("Leeds", "West Yorkshire"))

    def test_a_town_named_like_its_county_stays_the_town(self):
        import places

        self.assertTrue(places.in_place("Durham, DH1 1AA, United Kingdom", "Durham"))
        self.assertFalse(places.in_place("Trimdon Station, TS29 6AA, United Kingdom", "Durham"))


class OneScanPerRole(unittest.TestCase):
    def test_the_index_is_scanned_once_per_role_per_message(self):
        jobs = [{"id": f"j{i}", "title": "Accountant", "company": f"C{i}", "location": loc_,
                 "url": f"https://x/{i}", "created": "2026-12-10"}
                for i, loc_ in enumerate(["Glasgow, United Kingdom", "Leeds, United Kingdom", "Austin, TX"])]
        feeds = {"f": {"label": "f", "jobs": jobs, "fetched": time.time()}}
        calls = []
        real = sources.match_title

        def counted(j):
            calls.append(j["id"])
            return real(j)

        with patch.dict(sources._FEEDS, feeds, clear=True), patch.object(sources, "match_title", counted):
            with sources.role_scan_cache():
                a = sources.search_index("accountant", "Glasgow")
                b = sources.search_index("accountant", "United Kingdom", near="Glasgow")
                c = sources.search_index("accountant", "United Kingdom")
            self.assertEqual(len(calls), len(jobs))  # one pass, three searches
            self.assertEqual(a[0]["location"], "Glasgow, United Kingdom")  # the city first (then the UK top-up)
            self.assertNotIn("Austin, TX", [j["location"] for j in a])
            self.assertEqual(len(b), 2)
            self.assertEqual(len(c), 2)
            calls.clear()
            sources.search_index("accountant", "Glasgow")  # outside a message: no cache, a fresh scan
            self.assertEqual(len(calls), len(jobs))

    def test_one_apply_link_in_two_feeds_is_one_job(self):
        same = {"title": "Lecturer", "company": "Uni", "location": "Preston, United Kingdom", "url": "https://u/1",
                "created": "2026-12-10"}
        feeds = {"a": {"label": "a", "jobs": [{**same, "id": "a1"}], "fetched": time.time()},
                 "b": {"label": "b", "jobs": [{**same, "id": "b1"}], "fetched": time.time()}}
        with patch.dict(sources._FEEDS, feeds, clear=True):
            self.assertEqual(len(sources.search_index("lecturer", "Preston")), 1)


class HandedOverMisses(unittest.TestCase):
    """Place misses round-a handed over after its follow-up work."""

    def test_big_cities_are_read_and_never_spell_checked(self):
        for text, want in (("nurse jobs in Miami", "Miami"), ("waiter jobs in Los Angeles", "Los Angeles"),
                           ("barista Los Angeles", "Los Angeles"), ("teacher jobs in Boston", "Boston"),
                           ("developer jobs in Vienna", "Vienna"), ("warehouse jobs in Chester", "Chester"),
                           ("payroll administrator vacancies in Las Vegas", "Las Vegas")):
            self.assertEqual(loc(text), want, text)
            self.assertEqual(agent._typo_fixed(text)[1], [], text)  # never 'I read *Los* as *loss*'

    def test_each_city_means_the_usual_one(self):
        import places

        self.assertTrue(places.in_place("Vienna, Austria", "Vienna"))
        self.assertFalse(places.in_place("Vienna, VA", "Vienna"))
        self.assertTrue(places.in_place("Chester, CH1 1AA, United Kingdom", "Chester"))
        self.assertFalse(places.in_place("Chester, PA", "Chester"))
        self.assertTrue(places.in_place("Boston, MA", "Boston"))
        self.assertFalse(places.in_place("Boston, PE21 7TW, United Kingdom", "Boston"))

    def test_oceania_is_a_region(self):
        import places

        self.assertEqual(loc("designer jobs Oceania"), "Oceania")
        self.assertEqual(loc("jobs in Oceania"), "Oceania")
        self.assertTrue(places.in_place("Auckland, New Zealand", "Oceania"))
        self.assertTrue(places.in_place("Sydney, NSW", "Oceania"))

    def test_dublin_ohio_is_not_a_dublin_search(self):
        import places

        self.assertFalse(places.in_place("Dublin, Ohio", "Dublin"))  # a bare 'Dublin' is Dublin, Ireland
        self.assertTrue(places.in_place("Dublin, Ohio", "Dublin, Ohio"))
        self.assertTrue(places.in_city("Dublin, OH", "Dublin"))  # string-level: any Dublin (golden file)


class NearbyJobsBeatTheHitLimit(unittest.TestCase):
    """100 newer jobs far away must never push 3 local ones out of the capped hit list."""

    @staticmethod
    def job(i, where, days):
        day = time.strftime("%Y-%m-%d", time.gmtime(time.time() - days * 86400))
        return {"id": f"x{i}", "title": "Customer Service Advisor", "company": f"Co{i}", "location": where,
                "url": f"https://x/{i}", "created": day, "source": "fixture"}

    def test_local_jobs_survive_100_newer_far_ones(self):
        far = [self.job(i, "London, EC2A 4NE, United Kingdom", 1) for i in range(100)]
        local = [self.job(200, "Sheffield, S1 2HE, United Kingdom", 6), self.job(201, "Rotherham, S60 1AA, United Kingdom", 6),
                 self.job(202, "Barnsley, S70 1AA, United Kingdom", 7)]
        feeds = {"f": {"label": "f", "jobs": far + local, "fetched": time.time()}}
        with patch.dict(sources._FEEDS, feeds, clear=True):
            for place, near in (("Sheffield", None), ("United Kingdom", "Sheffield")):
                hits = sources.search_index("customer service", place, near=near)
                self.assertLessEqual(len(hits), sources.INDEX_HITS_LIMIT)
                got = {j["id"] for j in hits}
                self.assertTrue({"x200", "x201", "x202"} <= got, (place, near))
                self.assertEqual(hits[0]["id"], "x200")  # the city's own job first


class GatePlaceClusters(unittest.TestCase):
    """Gate clusters (rc2): a place said on its own is read, and a first message that is only a place is
    echoed and answered with the job question."""

    def test_a_place_on_its_own_is_read(self):
        for text, want in (("Europe", "Europe"), ("Asia", "Asia"), ("South America", "South America"),
                           ("Ireland", "Ireland"), ("Pennsylvania", "Pennsylvania"), ("jobs Llanelli", "Llanelli"),
                           ("jobs Hamilton", "Hamilton"), ("Springfield", "Springfield"), ("Llanelli", "Llanelli"),
                           ("jobs in Yorkshire", "Yorkshire"), ("jobs Hampshire", "Hampshire")):
            self.assertEqual(loc(text), want, text)
        for text in ("nurse", "barista", "hello", "thanks", "maybe later", "chef"):
            self.assertIsNone(loc(text), text)

    def test_misspelt_regions(self):
        self.assertEqual(loc("radiograper jobs Nortehrn Ireland"), "Northern Ireland")

    def test_states_counties_and_regions_resolve(self):
        for text in ("North Carolina", "Pennsylvania", "West Yorkshire", "Hampshire", "Yorkshire", "Georgia",
                     "Europe", "Asia", "Oceania", "South America"):
            self.assertIsNotNone(agent._resolve_place(text), text)
        self.assertEqual(agent._resolve_place("North Carolina")["country"], "United States")
        self.assertEqual(agent._resolve_place("West Yorkshire")["country"], "United Kingdom")

    def test_a_place_alone_gets_the_job_question(self):
        for i, text in enumerate(("Europe", "Asia", "Pennsylvania", "jobs in North Carolina", "jobs Hampshire",
                                  "looking for work in West Yorkshire", "jobs in Yorkshire", "jobs Llanelli",
                                  "jobs Hamilton", "looking for work in Oceania", "I want to work in South America")):
            sender = f"gate-place-{i}"
            agent.forget_sender(sender)
            r = agent.route_message(text, sender)
            blob = str(r.get("title")) + " " + str(r.get("text"))
            self.assertRegex(blob, r"Step \d+ · Job", text)
            self.assertNotRegex(blob, r"Step \d+ · Place", text)


class JudgeLocationFindings(unittest.TestCase):
    """Judge-found location bugs the checker missed."""

    def test_a_uk_board_job_keeps_the_nation(self):  # ae2032: Newport, PO30 is the Isle of Wight, never Wales
        iow = {"location": "Newport, PO30 5QT, United Kingdom", "source": "Teaching Vacancies"}
        wales = {"location": "Newport, NP20 1AA, United Kingdom", "source": "Teaching Vacancies"}
        bare = {"location": "Perth", "source": "NHS Jobs"}
        self.assertFalse(agent._in_place(iow, "Newport, Wales", "the UK"))
        self.assertTrue(agent._in_place(wales, "Newport, Wales", "the UK"))
        self.assertTrue(agent._in_place(bare, "Perth, Scotland", "the UK"))

    def test_recruiters_follow_the_qualified_town(self):  # ae1666: London, Ontario never lists London UK agencies
        import extras

        for country in (None, "Canada"):
            names = [a["name"] for a in extras.role_recruiters("painter and decorator", "London, Ontario",
                                                               country)["agencies"]]
            self.assertFalse([n for n in names if "Blue Arrow" in n or "Randstad UK" in n], (country, names))
        self.assertTrue(extras.role_recruiters("Data analyst", "Manchester")["agencies"])  # a UK town still works

    def test_german_homeoffice_is_not_worldwide_remote(self):  # ae2013, ae2521: an Arbeitnow 'Homeoffice (Remote)'
        import places

        for loc in ("Homeoffice (Remote)", "Remote / Homeoffice"):
            self.assertFalse(places.remote_open_to(loc, "United States"), loc)
            self.assertFalse(places.remote_open_to(loc, "United Kingdom"), loc)
            self.assertFalse(places.remote_open_to(loc), loc)
            self.assertTrue(places.remote_open_to(loc, "Germany"), loc)
        self.assertTrue(places.remote_open_to("Remote", "United States"))
        self.assertTrue(places.remote_open_to("Remote (Worldwide)", "United Kingdom"))

    def test_hands_on_jobs_are_never_remote(self):  # L5 ae3805: an on-site Coventry care job in 'remote Europe'
        import places

        loc = "Styvechale, Cheylesmore & Earlsdon, England, United Kingdom (Remote)"
        on_site = ("Home Care Support Worker", "Support Worker", "Care Worker", "Carer", "Healthcare Assistant",
                   "Staff Nurse", "Registered Nurse", "Chef de Partie", "Cook", "Cleaner", "Warehouse Operative",
                   "Picker Packer", "Delivery Driver", "Retail Assistant", "Shop Assistant", "Store Assistant",
                   "Barista", "Waiter", "Waitress")
        for title in on_site:
            jobs = [{"title": title, "location": loc, "company": "Home Instead"}]
            sources.add_geo("fixture-hands-on", jobs)
            self.assertFalse(places.is_remote(jobs[0]["location"]), title)
            self.assertFalse(places.remote_open_to(jobs[0]["location"], "Europe"), title)
            self.assertTrue(places.in_place(jobs[0]["location"], "Coventry", "United Kingdom"), title)  # still local
        remote = ("Remote Care Coordinator (office admin)", "Virtual Nurse", "Telehealth Nurse", "Nurse Triage (Telephone)",
                  "Device Driver Engineer", "IT Support Analyst", "Customer Support Worker")
        for title in remote:
            jobs = [{"title": title, "location": loc, "company": "Co"}]
            sources.add_geo("fixture-hands-on", jobs)
            self.assertTrue(places.is_remote(jobs[0]["location"]), title)
        bare = [{"title": "Support Worker", "location": "Remote", "company": "Co"}]  # nowhere to put it: left alone
        sources.add_geo("fixture-hands-on", bare)
        self.assertEqual(bare[0]["location"], "Remote")

    def test_unpinned_town_with_nothing_anywhere_falls_back_to_the_uk_one(self):
        # ae0827: 'any it support jobs in Richmond?' (unpinned: Virginia, London, BC...) with no Richmond hit
        # anywhere searches around Richmond, England; never the whole US, never a bare 'no matches'
        day = time.strftime("%Y-%m-%d", time.gmtime(time.time() - 2 * 86400))

        def job(i, where):
            return {"id": f"r{i}", "title": "IT Support Analyst", "company": f"Co{i}", "location": where,
                    "description": "IT support helpdesk", "created": day, "url": f"https://x/r{i}", "source": "fixture"}

        feeds = {"t": {"label": "t", "fetched": time.time(),
                       "jobs": [job(1, "Guildford, GU1 4AA, United Kingdom"), job(2, "Arlington, VA"),
                                job(3, "Newark, NJ"), job(4, "Woking, GU21 6AA, United Kingdom")]}}
        from matcher import AdzunaConfigError

        with patch.dict(sources._FEEDS, feeds, clear=True), \
                patch.object(sources, "enabled", return_value=True), \
                patch.object(sources, "network_enabled", return_value=False), \
                patch.object(sources, "live_search", return_value=([], [])), \
                patch.object(matcher, "adzuna_search", side_effect=AdzunaConfigError("off")), \
                patch.object(matcher, "resolve_llm_config", return_value={}), \
                patch.object(agent, "_auto_extras", return_value=""), \
                patch.object(agent.memory, "shown_ids", return_value=set()):
            agent.forget_sender("rich")
            r = agent.route_message("any it support jobs in Richmond?", "rich")
        text = r["title"] + r["text"]
        self.assertNotIn("Arlington", text)
        self.assertNotIn("Newark", text)
        self.assertIn("Guildford", text)


if __name__ == "__main__":
    unittest.main()
