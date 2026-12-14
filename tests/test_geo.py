"""geo.py: the gazetteer-backed location engine. Every expected answer here is written by hand (never computed
with places.py). The first two classes are the golden rows from docs/qa-2026-12-14/location-root-causes.md."""
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import geo  # noqa: E402


def norm(s, hint=None):
    return geo.normalize(s, hint)


def cities(s, hint=None):
    return [(lc["city"], lc["country"]) for lc in norm(s, hint)["locs"]]


def countries(s):
    return {lc["country"] for lc in norm(s)["locs"]}


def rc(s):
    return norm(s)["remote_countries"]


def place(text, home=None):
    return geo.parse_place(text, home)


def match(job_location, text, home=None, radius=0, include_remote=False):
    return geo.matches(norm(job_location), place(text, home), radius, include_remote)


class GoldenJobStrings(unittest.TestCase):
    def test_yakima_wa_is_us(self):
        g = norm("Yakima, WA, United States")
        self.assertEqual([(lc["city"], lc["admin1"], lc["country"]) for lc in g["locs"]], [("Yakima", "WA", "US")])

    def test_fremantle_wa_is_australia(self):
        self.assertEqual(cities("Fremantle, WA"), [("Fremantle", "AU")])

    def test_boston_uk_postcode_is_uk(self):
        g = norm("Boston, PE21 7TW, United Kingdom")
        self.assertEqual(countries("Boston, PE21 7TW, United Kingdom"), {"GB"})
        self.assertEqual(g["locs"][0]["postcode"], "PE21")
        self.assertAlmostEqual(g["locs"][0]["lat"], 52.98, delta=0.2)  # Lincolnshire, not Massachusetts

    def test_perth_perthshire_is_scotland(self):
        lc = norm("Perth, Perthshire, United Kingdom")["locs"][0]
        self.assertEqual((lc["city"], lc["admin1"], lc["country"]), ("Perth", "SCT", "GB"))

    def test_berlin_de_is_germany(self):
        self.assertEqual(cities("Berlin, DE"), [("Berlin", "DE")])

    def test_bengaluru_is_india(self):
        self.assertEqual(countries("Bengaluru"), {"IN"})
        self.assertIsNotNone(norm("Bengaluru")["locs"][0]["lat"])

    def test_washington_dc(self):
        lc = norm("Washington, D.C.")["locs"][0]
        self.assertEqual((lc["city"], lc["admin1"], lc["country"]), ("Washington", "DC", "US"))

    def test_sf_nyc_sea_three_us_cities(self):
        self.assertEqual(cities("SF, NYC, SEA"),
                         [("San Francisco", "US"), ("New York City", "US"), ("Seattle", "US")])

    def test_seoul_remote_is_korea_only(self):
        g = norm("Seoul (Remote)")
        self.assertTrue(g["remote"])
        self.assertEqual(g["remote_countries"], frozenset({"KR"}))

    def test_remote_amer(self):
        r = rc("Remote, AMER")
        self.assertTrue({"US", "CA", "BR", "MX", "AR"} <= r)
        self.assertNotIn("GB", r)

    def test_remote_latin_america_not_us(self):
        r = rc("Remote (Latin America)")
        self.assertIn("BR", r)
        self.assertIn("MX", r)
        self.assertNotIn("US", r)
        self.assertNotIn("CA", r)

    def test_hybrid_is_unknown(self):
        g = norm("Hybrid")
        self.assertTrue(g["unknown"])
        self.assertEqual(g["locs"], [])
        self.assertFalse(g["remote"])

    def test_aberystwyth_is_wales(self):
        lc = norm("Aberystwyth, SY23")["locs"][0]
        self.assertEqual((lc["admin1"], lc["country"]), ("WLS", "GB"))

    def test_three_city_list(self):
        self.assertEqual(cities("London; Kyiv; Barcelona"), [("London", "GB"), ("Kyiv", "UA"), ("Barcelona", "ES")])


class GoldenSearches(unittest.TestCase):
    """Golden searches, at the geo level (the agent wiring is phase 2)."""

    def test_texas_finds_austin(self):
        p = place("Texas", "US")
        self.assertEqual((p["kind"], p["country"], p["admin1"]), ("admin1", "US", "TX"))
        self.assertTrue(match("Austin, TX", "Texas", "US"))
        self.assertFalse(match("Austin, MN, United States", "Texas", "US"))

    def test_washington_state_is_seattle(self):
        p = place("Washington state")
        self.assertEqual((p["kind"], p["admin1"]), ("admin1", "WA"))
        self.assertTrue(match("Seattle, WA", "Washington state"))
        self.assertFalse(match("Washington, D.C.", "Washington state"))

    def test_st_louis_never_uk(self):
        p = place("St. Louis", "US")
        self.assertEqual((p["kind"], p["country"], p["admin1"]), ("city", "US", "MO"))
        self.assertFalse(match("Bury St Edmunds, IP33 3ND, United Kingdom", "St. Louis", "US", radius=50))
        self.assertTrue(match("St. Louis, MO", "St. Louis", "US"))

    def test_new_south_wales_whole(self):
        p = place("New South Wales")
        self.assertEqual((p["kind"], p["country"], p["admin1"]), ("admin1", "AU", "02"))
        self.assertTrue(match("Sydney, NSW, Australia", "New South Wales"))

    def test_perth_is_ambiguous(self):
        for home in (None, "GB"):
            p = place("Perth", home)
            self.assertTrue(p["ambiguous"], home)
            self.assertEqual({c["country"] for c in p["candidates"][:2]}, {"AU", "GB"})
        self.assertEqual(place("Perth", "GB")["country"], "GB")  # home country first

    def test_perth_scotland_ring(self):
        p = place("Perth, Scotland")
        self.assertEqual((p["country"], p["admin1"]), ("GB", "SCT"))
        self.assertFalse(p["ambiguous"])
        self.assertTrue(match("Dundee, DD1 4HN, United Kingdom", "Perth, Scotland", radius=50))
        self.assertFalse(match("London, United Kingdom", "Perth, Scotland", radius=50))
        self.assertFalse(match("Macclesfield, SK10 3BL, United Kingdom", "Perth, Scotland", radius=50))

    def test_seattle_retail_near_ring(self):
        self.assertTrue(match("Bellevue, Washington", "Seattle", "US", radius=25))
        self.assertTrue(match("Seattle, WA", "Seattle", "US"))
        self.assertFalse(match("Brooklyn, NY, United States", "Seattle", "US", radius=50))

    def test_pittsburgh_widen_has_miles(self):
        p = place("Pittsburgh", "US")
        near = geo.min_miles(norm("Cranberry Township, PA"), p["lat"], p["lon"])
        far = geo.min_miles(norm("New York, NY"), p["lat"], p["lon"])
        self.assertIsNotNone(near)
        self.assertLess(near, 30)
        self.assertGreater(far, 60)  # a Relocation-tier job, never a Top pick

    def test_wales_finds_cardiff(self):
        self.assertTrue(match("Cardiff, United Kingdom", "Wales", "GB"))
        self.assertTrue(match("London; Cardiff", "Wales", "GB"))
        self.assertFalse(match("Bristol, BS1 4DJ, United Kingdom", "Wales", "GB"))

    def test_kent_uk_user_never_kent_wa(self):
        p = place("Kent", "GB")
        self.assertEqual((p["kind"], p["country"]), ("admin2", "GB"))
        self.assertFalse(match("Kent, WA, United States", "Kent", "GB"))
        self.assertTrue(match("Maidstone, ME16 9QQ, United Kingdom", "Kent", "GB"))

    def test_remote_wales_never_namer_only(self):
        p = place("remote UK")
        self.assertFalse(geo.matches(norm("NAMER (Remote)"), p))
        self.assertTrue(geo.matches(norm("Remote (UK)"), p))
        self.assertTrue(geo.matches(norm("Remote"), p))


class MoreJobStrings(unittest.TestCase):
    def test_iso_prefixes(self):
        self.assertEqual(cities("KR - Seoul"), [("Seoul", "KR")])
        self.assertEqual(cities("MY - Kuala Lumpur"), [("Kuala Lumpur", "MY")])
        self.assertEqual(cities("GBR - LON Metro"), [("London", "GB")])

    def test_neighbourhood_nicknames(self):
        self.assertEqual(cities("Tysons Corner"), [("Tysons", "US")])
        self.assertEqual(cities("Flatiron"), [("New York City", "US")])

    def test_abbreviation_inside_text(self):
        self.assertEqual(cities("Strava SF"), [("San Francisco", "US")])
        self.assertEqual(cities("Retail - LA"), [("Los Angeles", "US")])

    def test_la_after_a_louisiana_town_is_the_state(self):
        lc = norm("Baton Rouge, LA")["locs"][0]
        self.assertEqual((lc["city"], lc["admin1"]), ("Baton Rouge", "LA"))

    def test_full_state_name(self):
        lc = norm("Bellevue, Washington")["locs"][0]
        self.assertEqual((lc["city"], lc["admin1"], lc["country"]), ("Bellevue", "WA", "US"))

    def test_town_named_like_a_country(self):
        lc = norm("Mexico, NY")["locs"][0]
        self.assertEqual((lc["city"], lc["admin1"], lc["country"]), ("Mexico", "NY", "US"))

    def test_remote_turkiye(self):
        self.assertEqual(rc("Remote (Türkiye)"), frozenset({"TR"}))

    def test_remote_time_zone(self):
        self.assertEqual(rc("Remote (PST)"), frozenset({"US", "CA"}))

    def test_plain_remote_is_worldwide(self):
        self.assertEqual(rc("Remote"), "*")
        self.assertEqual(rc("Remote (Anywhere)"), "*")

    def test_remote_unknown_restriction(self):
        g = norm("Remote (UTC+2)")
        self.assertIsNone(g["remote_countries"])
        self.assertTrue(g["unknown"])

    def test_district_of_columbia(self):
        lc = norm("Washington, District of Columbia, USA")["locs"][0]
        self.assertEqual((lc["city"], lc["admin1"]), ("Washington", "DC"))

    def test_ny_in_a_city_list(self):
        self.assertEqual(cities("San Francisco, NY, Seattle"),
                         [("San Francisco", "US"), ("New York City", "US"), ("Seattle", "US")])

    def test_kent_wa(self):
        lc = norm("Kent, WA, United States")["locs"][0]
        self.assertEqual((lc["city"], lc["admin1"], lc["country"]), ("Kent", "WA", "US"))

    def test_newport_isle_of_wight(self):
        lc = norm("Newport, PO30 5QT")["locs"][0]
        self.assertEqual((lc["city"], lc["admin2"]), ("Newport", "Isle of Wight"))

    def test_german_state_codes(self):
        self.assertEqual(cities("Germany - Berlin"), [("Berlin", "DE")])
        self.assertEqual(cities("Homburg, SL, Germany"), [("Homburg", "DE")])

    def test_australian_postcode_after_wa(self):
        self.assertEqual(cities("Bunbury, WA 6230"), [("Bunbury", "AU")])

    def test_city_state(self):
        g = norm("Singapore, Singapore (Remote)")
        self.assertEqual(g["remote_countries"], frozenset({"SG"}))
        self.assertIsNotNone(g["locs"][0]["lat"])

    def test_remote_country_list(self):
        self.assertEqual(rc("Remote (United Kingdom, Andorra, Belarus, Belgium)"),
                         frozenset({"GB", "AD", "BY", "BE"}))
        locs = norm("Remote (United Kingdom, Andorra, Belarus, Belgium)")["locs"]
        self.assertEqual({lc["country"] for lc in locs}, {"GB", "AD", "BY", "BE"})
        self.assertTrue(all(lc["remote"] for lc in locs))  # countries to live in, not offices
        self.assertFalse(match("Remote (United Kingdom, Andorra, Belarus, Belgium)", "United Kingdom"))

    def test_office_plus_remote(self):
        g = norm("New York, NY; USA Remote")
        self.assertEqual(cities("New York, NY; USA Remote"), [("New York City", "US")])
        self.assertEqual(g["remote_countries"], frozenset({"US"}))

    def test_welsh_village(self):
        lc = norm("Usk, United Kingdom")["locs"][0]
        self.assertEqual((lc["city"], lc["admin1"]), ("Usk", "WLS"))
        self.assertEqual(norm("Llanelli")["locs"][0]["admin1"], "WLS")

    def test_country_aliases(self):
        self.assertEqual(countries("Korea"), {"KR"})
        self.assertEqual(countries("Seoul, South Korea"), {"KR"})
        self.assertEqual(countries("Kuala Lumpur, Malaysia"), {"MY"})

    def test_city_alternate_names(self):
        self.assertEqual(cities("Gurugram"), [("Gurugram", "IN")])
        self.assertEqual(cities("Gurgaon"), [("Gurugram", "IN")])
        self.assertEqual(cities("München"), [("Munich", "DE")])
        self.assertEqual(cities("Bangalore"), [("Bengaluru", "IN")])

    def test_georgia_state_vs_country(self):
        self.assertEqual(norm("Atlanta, Georgia")["locs"][0]["country"], "US")
        self.assertEqual(norm("Tbilisi, Georgia")["locs"][0]["country"], "GE")

    def test_state_only(self):
        lc = norm("Texas")["locs"][0]
        self.assertEqual((lc["city"], lc["admin1"], lc["country"]), (None, "TX", "US"))
        lc = norm("California, USA")["locs"][0]
        self.assertEqual((lc["city"], lc["admin1"]), (None, "CA"))  # not the village of California, Maryland

    def test_state_name_after_city_from_other_country(self):
        self.assertEqual(cities("Victoria, BC"), [("Victoria", "CA")])
        self.assertEqual(norm("Oregon, United States")["locs"][0]["admin1"], "OR")

    def test_postcode_district_refines_town(self):
        lc = norm("Purley, CR8 2AA, United Kingdom")["locs"][0]
        self.assertEqual(lc["postcode"], "CR8")
        self.assertEqual(lc["admin2"], "Greater London")

    def test_typo_before_real_town(self):
        self.assertEqual(cities("Sheffiled, Sheffield S5 7AU, United Kingdom"), [("Sheffield", "GB")])

    def test_two_towns_postcode_decides(self):
        self.assertEqual(cities("Durham Darlington, DL3 6HX, United Kingdom"), [("Darlington", "GB")])

    def test_state_prefix_street_address(self):
        lc = norm("CT - 5 Greenwich Office Park")["locs"][0]
        self.assertEqual((lc["city"], lc["admin1"], lc["country"]), ("Greenwich", "CT", "US"))

    def test_province_code_not_a_town(self):
        self.assertEqual(cities("Prato, PO, Italy"), [("Prato", "IT")])

    def test_prose_after_remote_names_no_town(self):
        g = norm("REMOTE (worldwide) · Commission only, 40% per sale")
        self.assertEqual(g["locs"], [])
        self.assertEqual(g["remote_countries"], "*")

    def test_unknown_town_in_known_state(self):
        g = norm("Chicago, IL; Denver, CO; Westlake, TX")
        self.assertEqual([(lc["city"], lc["admin1"]) for lc in g["locs"]],
                         [("Chicago", "IL"), ("Denver", "CO"), ("Westlake", "TX")])

    def test_country_list(self):
        self.assertEqual(countries("Mexico, Colombia, El Salvador, Argentina"), {"MX", "CO", "SV", "AR"})

    def test_code_dash_lists(self):
        g = norm("US-Remote; US-Chicago; US-Atlanta; CA-Toronto; CA-Remote")
        self.assertEqual(cities("US-Remote; US-Chicago; US-Atlanta; CA-Toronto; CA-Remote"),
                         [("Chicago", "US"), ("Atlanta", "US"), ("Toronto", "CA")])
        self.assertEqual(g["remote_countries"], frozenset({"US", "CA"}))

    def test_remote_with_country_words(self):
        self.assertEqual(rc("Remote US"), frozenset({"US"}))
        self.assertEqual(rc("Remote within the UK"), frozenset({"GB"}))
        self.assertEqual(rc("Netherlands (Remote)"), frozenset({"NL"}))

    def test_work_mode_only_strings(self):
        for s in ("", "N/A", "In-Office", "Hybrid; In-Office"):
            self.assertTrue(norm(s)["unknown"], s)
            self.assertEqual(norm(s)["locs"], [], s)

    def test_and_surrounding_areas(self):
        g = norm("Leicester & Surrounding Areas, LE1 7RY, United Kingdom")
        self.assertEqual({lc["city"] for lc in g["locs"]}, {"Leicester"})

    def test_hint_country_breaks_ties(self):
        self.assertEqual(cities("Perth"), [("Perth", "AU")])
        self.assertEqual(cities("Perth", "GB"), [("Perth", "GB")])  # NHS Jobs / Teaching Vacancies feed

    def test_regions_from_continents(self):
        europe = place("Europe")["countries"]
        self.assertTrue({"RO", "GR", "BG", "GB", "DE"} <= europe)
        asia = place("Asia")["countries"]
        self.assertTrue({"KR", "CN", "MY", "IN", "SG"} <= asia)
        self.assertTrue({"US", "CA"} <= place("North America")["countries"])
        self.assertNotIn("US", place("Latin America")["countries"])


class MorePlaces(unittest.TestCase):
    def test_home_country_resolves_big_homonyms(self):
        p = place("London", "GB")
        self.assertEqual((p["country"], p["ambiguous"]), ("GB", False))
        p = place("Birmingham", "GB")
        self.assertEqual((p["country"], p["ambiguous"]), ("GB", False))
        self.assertEqual(place("Birmingham", "US")["admin1"], "AL")

    def test_qualified_places(self):
        self.assertEqual((place("London, Ontario")["country"], place("London, Ontario")["admin1"]), ("CA", "08"))
        self.assertEqual(place("Cambridge, MA")["admin1"], "MA")
        self.assertEqual(place("Dublin, OH")["admin1"], "OH")
        self.assertEqual(place("Kent, UK")["kind"], "admin2")

    def test_two_places_same_country(self):
        self.assertTrue(place("Portland", "US")["ambiguous"])
        self.assertEqual(place("Portland", "US")["admin1"], "OR")

    def test_georgia(self):
        self.assertEqual(place("Georgia", "US")["kind"], "admin1")
        self.assertTrue(place("Georgia")["ambiguous"])

    def test_province_over_small_city(self):
        p = place("Ontario", "CA")
        self.assertEqual((p["kind"], p["admin1"]), ("admin1", "08"))
        self.assertTrue(match("Toronto, ON", "Ontario", "CA"))

    def test_uk_nations(self):
        self.assertEqual(place("Scotland")["admin1"], "SCT")
        self.assertTrue(match("Glasgow, G1 1AA, United Kingdom", "Scotland"))
        self.assertFalse(match("Carlisle, CA1 1AA, United Kingdom", "Scotland"))
        self.assertTrue(match("Belfast, BT1 1AA, United Kingdom", "Northern Ireland"))

    def test_yorkshire_covers_its_counties(self):
        self.assertTrue(match("Leeds, LS1 3EB, United Kingdom", "Yorkshire", "GB"))
        self.assertTrue(match("Sheffield, S1 2HE, United Kingdom", "Yorkshire", "GB"))
        self.assertFalse(match("Manchester, M1 1AA, United Kingdom", "Yorkshire", "GB"))

    def test_nicknames(self):
        p = place("Bay Area")
        self.assertEqual((p["kind"], p["country"], p["admin1"]), ("city", "US", "CA"))
        self.assertEqual(place("NYC")["city"], "New York City")
        self.assertEqual(place("Bangalore")["city"], "Bengaluru")

    def test_postcode_place(self):
        p = place("CR0")
        self.assertEqual((p["kind"], p["country"], p["postcode"]), ("city", "GB", "CR0"))
        self.assertTrue(match("Purley, CR8 2AA, United Kingdom", "CR0", radius=5))

    def test_croydon_finds_purley(self):
        self.assertTrue(match("Purley, CR8 2AA, United Kingdom", "Croydon", "GB"))
        self.assertTrue(match("London, CR4 1JP, United Kingdom", "Croydon", "GB"))

    def test_remote_and_anywhere(self):
        self.assertEqual(place("remote")["kind"], "remote")
        self.assertEqual(place("anywhere")["kind"], "anywhere")
        self.assertTrue(geo.matches(norm("Berlin, Germany"), place("anywhere")))
        self.assertFalse(geo.matches(norm("Berlin, Germany"), place("remote")))

    def test_country_search(self):
        self.assertEqual(place("Ireland")["kind"], "country")
        self.assertTrue(match("Dublin, Ireland", "Ireland"))
        self.assertFalse(match("Dublin, OH", "Ireland"))

    def test_region_search(self):
        self.assertTrue(match("Sofia, Bulgaria", "Europe"))
        self.assertTrue(match("Kuala Lumpur, Malaysia", "Asia"))
        self.assertFalse(match("Toronto, Canada", "Europe"))

    def test_onsite_search_skips_remote_unless_asked(self):
        self.assertFalse(match("Remote (UK)", "United Kingdom"))
        self.assertTrue(match("Remote (UK)", "United Kingdom", include_remote=True))
        self.assertFalse(match("Remote (US)", "United Kingdom", include_remote=True))

    def test_multi_location_any_match(self):
        self.assertTrue(match("Atlanta; Austin; Chicago; New York City", "Chicago", "US"))
        self.assertFalse(match("Atlanta; Austin; New York City", "Chicago", "US"))

    def test_unknown_place(self):
        self.assertEqual(place("Xyzzyville")["kind"], "unknown")

    def test_miles_and_nearest_towns(self):
        lon_, man = place("London", "GB"), place("Manchester", "GB")
        self.assertAlmostEqual(geo.miles(lon_, man), 163, delta=8)
        self.assertIsNone(geo.miles(lon_, {"lat": None, "lon": None}))
        sea = place("Seattle", "US")
        names = [t["city"] for t in geo.nearest_towns(sea["lat"], sea["lon"], radius_miles=15, min_pop=50000)]
        self.assertIn("Bellevue", names)
        self.assertNotIn("Portland", names)

    def test_city_radius_grows_with_size(self):
        self.assertEqual(geo.city_radius(20000), 5.0)
        self.assertGreater(geo.city_radius(8_900_000), geo.city_radius(750_000))


class Speed(unittest.TestCase):
    def test_load_and_normalise_fast(self):
        t = time.time()
        geo.load()
        self.assertLess(time.time() - t, 3.0)
        strings = [f"Town{i}, {st}" for i, st in enumerate(["TX", "CA", "United Kingdom", "Germany"] * 250)]
        t = time.time()
        for s in strings:
            geo.normalize(s)
        self.assertLess(time.time() - t, 1.0)  # 1,000 new strings; the live index (11.3k) takes ~0.7 s


if __name__ == "__main__":
    unittest.main()
