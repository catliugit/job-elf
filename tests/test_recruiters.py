"""Recruiters by role family and city: real, named agencies with a desk for the field, an office in or near the
city, and a direct link to the agency's own branch / team / desk page (never a search page)."""
import json
import os
import re
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import recruiters  # noqa: E402

ROLE_CASES = {
    "Staff nurse": "health", "Registered mental health nurse": "health", "Midwife": "health",
    "Care worker": "social_care", "Healthcare assistant": "social_care", "Support worker": "social_care",
    "Social worker": "social_care", "Primary teacher": "education", "Teaching assistant": "education",
    "Nursery nurse": "education", "Sous chef": "hospitality", "Barista": "hospitality", "Waiter": "hospitality",
    "Sales assistant": "retail", "Store manager": "retail", "Electrician": "trades", "Plumber": "trades",
    "Labourer": "trades", "Mechanical engineer": "engineering", "Software engineer": "tech",
    "Frontend developer": "tech", "IT support": "tech", "Data analyst": "data", "Data scientist": "data",
    "Accountant": "finance", "Payroll officer": "finance", "Marketing executive": "marketing",
    "Graphic designer": "marketing", "Receptionist": "admin", "Office administrator": "admin",
    "Legal secretary": "legal", "Paralegal": "legal", "Warehouse operative": "logistics",
    "HGV driver": "logistics", "Customer service advisor": "customer_service", "Call centre agent":
    "customer_service", "HR advisor": "hr", "Sales executive": "sales", "Business development manager": "sales",
    "Lab technician": "science", "Clinical research associate": "science", "finance": "finance",
    "Data entry clerk": "admin", "Data entry": "admin", "Health and safety officer": "trades",
    "HSE advisor": "trades", "Health & Safety Manager": "trades",
    "social care": "social_care",
}

SAMPLES = [("Nurse", "Birmingham", None), ("Chef", "Bristol", None), ("Electrician", "Newcastle", None),
           ("Data analyst", "Manchester", None), ("Teacher", "Leeds", None), ("Care worker", "Cardiff", None),
           ("Retail assistant", "Glasgow", None), ("Accountant", "London", None),
           ("Software engineer", "Edinburgh", None), ("Nurse", "Dublin", "Ireland")]


class RoleFamilyTest(unittest.TestCase):
    def test_role_families(self):
        for role, fam in ROLE_CASES.items():
            self.assertEqual(recruiters.role_family(role), fam, role)

    def test_unclear_role_gives_nothing(self):
        self.assertIsNone(recruiters.role_family(""))
        self.assertIsNone(recruiters.role_family("something interesting"))
        self.assertEqual(recruiters.recruiters_for("something interesting", "London"), [])


class DatasetTest(unittest.TestCase):
    def test_every_entry_is_complete_and_verified(self):
        data = json.loads(recruiters.DATA.read_text())
        fams = set(data["families"])
        self.assertGreater(len(data["entries"]), 300)
        for e in data["entries"]:
            self.assertIn(e["family"], fams)
            self.assertTrue(e["agency"] and e["specialism"])
            self.assertRegex(e["link"], r"^https://")
            self.assertFalse(recruiters.is_search_url(e["link"]), e["link"])
            self.assertIn(e.get("link_kind"), ("branch", "desk", "city"))
            self.assertRegex(e.get("verified", ""), r"^\d{4}-\d{2}-\d{2}$")
            for k in ("office_url", "contact_url", "desk_url"):
                if e.get(k):
                    self.assertRegex(e[k], r"^https?://")
            self.assertTrue(e.get("national") or e.get("city") or e.get("covers"), e)

    def test_no_personal_data(self):
        text = recruiters.DATA.read_text()
        self.assertNotRegex(text, r"\b07\d{3} ?\d{6}\b")  # no UK mobiles (consultants' own phones)
        self.assertNotRegex(text, r"linkedin\.")  # nothing from LinkedIn
        for e in recruiters.entries():
            names = [p["name"] for p in e.get("people") or []]
            emails = re.findall(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", json.dumps(e))
            self.assertEqual(emails, [e["email"]] if e.get("email") else [], "only the branch/desk inbox field")
            if e.get("email"):  # business inboxes only (leeds@, info@), never a person's own
                self.assertFalse(recruiters.is_personal_email(e["email"], names), e["email"])
            for p in e.get("people") or []:  # name, desk, title, agency profile, source, checked: nothing else
                self.assertLessEqual(set(p), {"name", "desk", "title", "profile_url", "source_url", "checked"}, p)
                self.assertTrue(p["source_url"].startswith("https://") and p.get("checked"), p)
                self.assertEqual(p["desk"], e["family"], p)
                for u in (p["source_url"], p.get("profile_url")):
                    if u:
                        self.assertFalse(recruiters.is_search_url(u), u)

    def test_personal_email_detector(self):
        for ok in ("leeds@randstad.co.uk", "info@hays.com", "birmingham.care@agency.co.uk", "3219-br@expresspros.com",
                   "london.education@agency.com", "milton.keynes@agency.com", "hello@agency.com"):
            self.assertFalse(recruiters.is_personal_email(ok), ok)
        for bad in ("jane.smith@hays.com", "sam_jones@reed.co.uk", "anyone@gmail.com", "x@hotmail.co.uk"):
            self.assertTrue(recruiters.is_personal_email(bad), bad)
        self.assertTrue(recruiters.is_personal_email("jsmith@agency.com", ["Jane Smith"]))
        self.assertFalse(recruiters.is_personal_email("sheffield@agency.com", ["Jane Smith"]))


class RecruitersForTest(unittest.TestCase):
    def test_samples_return_named_agencies_with_direct_links(self):
        for role, city, country in SAMPLES:
            fam = recruiters.role_family(role)
            out = recruiters.recruiters_for(role, city, country)
            self.assertGreaterEqual(len(out), 2 if country else 3, (role, city))  # fewer abroad: honest, unpadded
            self.assertLessEqual(len(out), 8)
            self.assertEqual(len({o["agency"] for o in out}), len(out), "one row per agency")
            for o in out:
                self.assertEqual(o["family"], fam)
                self.assertFalse(recruiters.is_search_url(o["link"]))
                self.assertTrue(o["label"].startswith(f"Open {o['agency']} "))
                self.assertIn(o["match"], ("local", "nearby", "covers"))
                self.assertTrue(o["why"])

    def test_uk_big_cities_have_four_or_more(self):
        for role, city in [("Nurse", "Birmingham"), ("Accountant", "London"), ("Data analyst", "Manchester"),
                           ("Teacher", "Leeds"), ("Software engineer", "Edinburgh")]:
            self.assertGreaterEqual(len(recruiters.recruiters_for(role, city)), 4, (role, city))

    def test_local_offices_come_first(self):
        out = recruiters.recruiters_for("Accountant", "Leeds")
        matches = [o["match"] for o in out]
        self.assertEqual(matches, sorted(matches, key=["local", "nearby", "covers"].index))
        self.assertEqual(out[0]["match"], "local")

    def test_nearby_city_is_covered_with_a_note(self):
        out = recruiters.recruiters_for("Accountant", "Wolverhampton")
        near = [o for o in out if o["match"] in ("nearby", "local")]
        self.assertTrue(near)
        self.assertTrue(any(re.search(r"miles from Wolverhampton", o["why"]) for o in near if o["match"] == "nearby")
                        or all(o["match"] == "local" for o in near))

    def test_never_padded_with_far_or_country_wide_agencies(self):
        for o in recruiters.recruiters_for("Nurse", "Inverness"):
            self.assertIn(o["match"], ("local", "nearby", "covers"))
        for o in recruiters.recruiters_for("Accountant", "Aberdeen"):
            self.assertNotIn("UK-wide", o["why"])

    def test_only_agencies_with_the_desk(self):
        data = recruiters.entries()
        desks = {(e["agency"], e["family"]) for e in data}
        for role, city, country in SAMPLES:
            fam = recruiters.role_family(role)
            for o in recruiters.recruiters_for(role, city, country):
                self.assertIn((o["agency"], fam), desks)

    def test_country_kept_apart(self):
        for o in recruiters.recruiters_for("Nurse", "Dublin", "Ireland"):
            self.assertNotEqual(o.get("town"), "Birmingham")
            self.assertIn(o["match"], ("local", "nearby", "covers"))
        uk = recruiters.recruiters_for("Nurse", "Birmingham", "United Kingdom")
        self.assertFalse(any(o["agency"] == "Kate Cowhig" for o in uk))

    def test_dublin_inferred_from_city(self):
        self.assertEqual(recruiters._country_key(None, "Dublin"), "ie")
        self.assertEqual(recruiters._country_key("", "Leeds"), "uk")

    def test_no_city_gives_national_pages(self):
        out = recruiters.recruiters_for("Electrician", None)
        self.assertTrue(out)
        self.assertTrue(all(o["match"] == "national" for o in out))

    def test_unknown_country_gives_nothing(self):
        self.assertEqual(recruiters.recruiters_for("Nurse", "Lagos", "Nigeria"), [])

    def test_broken_entries_hidden(self):
        fake = {"families": {"health": "Health"}, "entries": [
            {"agency": "A", "specialism": "Nursing", "family": "health", "city": "leeds", "town": "Leeds",
             "country": "uk", "link": "https://a.example/n", "verified": "2026-12-14", "broken": "HTTP 404"},
            {"agency": "B", "specialism": "Nursing", "family": "health", "city": "leeds", "town": "Leeds",
             "country": "uk", "link": "https://b.example/n", "verified": "2026-12-14"}]}
        with mock.patch.object(recruiters, "_data", return_value=fake), \
                mock.patch.object(recruiters, "_breadth", return_value={}):
            out = recruiters.recruiters_for("Nurse", "Leeds")
        self.assertEqual([o["agency"] for o in out], ["B"])

    def test_search_pages_detected(self):
        for u in ["https://www.linkedin.com/search/results/people/?keywords=x", "https://www.google.com/search?q=x",
                  "https://uk.indeed.com/jobs?q=nurse", "https://www.hays.co.uk/job-search/it-jobs-in-leeds-uk",
                  "https://www.bluearrow.co.uk/jobs/warehouse/?place=Leeds", "https://x.example/jobs#/list"]:
            self.assertTrue(recruiters.is_search_url(u), u)
        for u in ["https://www.michaelpage.co.uk/contact-us/leeds-office", "https://www.hays.co.uk/jobs/it"]:
            self.assertFalse(recruiters.is_search_url(u), u)

    def test_summary_is_honest(self):
        s = recruiters.recruiters_summary("something interesting", "Leeds")
        self.assertEqual(s["items"], [])
        self.assertIn("not guessing", s["message"])
        s = recruiters.recruiters_summary("Nurse", "Lagos", "Nigeria")
        self.assertIn("none are shown", s["message"])


if __name__ == "__main__":
    unittest.main()


class DeskAccuracyTest(unittest.TestCase):
    def test_design_roles_get_design_desks(self):
        out = recruiters.recruiters_for("UX designer", "Sheffield")
        if len([o for o in out if re.search(r"design|creative|digital|\bux\b", o["specialism"], re.I)]) >= 3:
            for o in out:
                self.assertRegex(o["specialism"], r"(?i)design|creative|digital|\bux\b|\bui\b", o)

    def test_desk_naming_the_job_comes_first(self):
        fake = [dict(agency="A", family="finance", specialism="Accountancy", city="leeds", town="Leeds", link="https://a.example/leeds"),
                dict(agency="B", family="finance", specialism="Payroll", city="leeds", town="Leeds", link="https://b.example/leeds")]
        with mock.patch.object(recruiters, "entries", return_value=fake), \
                mock.patch.object(recruiters, "_breadth", return_value={"A": 1, "B": 1}):
            out = recruiters.recruiters_for("Payroll administrator", "Leeds")
        self.assertEqual([o["agency"] for o in out], ["B", "A"])

    def test_items_carry_people_email_and_team(self):
        fake = [dict(agency="A", family="retail", specialism="Retail (stores)", city="leeds", town="Leeds",
                     link="https://a.example/leeds", email="leeds@a.example", team_url="https://a.example/leeds/team",
                     people=[{"name": "Jane Smith", "desk": "retail", "profile_url": "https://a.example/p/jane",
                              "source_url": "https://a.example/leeds/team", "checked": "2026-12-15"}])]
        with mock.patch.object(recruiters, "entries", return_value=fake):
            it = recruiters.recruiters_for("Retail assistant", "Leeds")[0]
        self.assertEqual(it["email"], "leeds@a.example")
        self.assertEqual(it["team_url"], "https://a.example/leeds/team")
        self.assertEqual(it["people"][0]["name"], "Jane Smith")
        self.assertEqual(it["people"][0]["desk"], "Retail desk")
        import cards
        el = cards.role_recruiters_element({"heading": "h", "message": "m", "place": "Leeds", "items": [it]})
        texts = [k.get("value") for k in el["children"] if k.get("type") == "text"]
        self.assertTrue(any("Ask for: Jane Smith (Retail desk)" in (t or "") for t in texts), texts)
        import extras
        self.assertIn("Ask for: [Jane Smith](https://a.example/p/jane) (Retail desk)", extras._ask_for(it))

    def test_button_desk_word_names_the_field(self):
        import cards
        self.assertEqual(cards._desk_word("Business & financial operations", "finance"), "Financial operations")
        self.assertEqual(cards._desk_word("Nurses (RGN/RMN), healthcare assistants", "health"), "Nurses")


class ProfessionTest(unittest.TestCase):
    """Doctors, pharmacists, social workers and site trades only see desks that hire them (22 Dec 2026)."""

    def labels(self, role, city, country="United Kingdom"):
        import cards
        rr = recruiters.recruiters_summary(role, city, country)
        el = cards.role_recruiters_element(dict(rr, heading="h", place=city or ""))
        return rr, [b["label"] for k in el["children"] for b in k.get("children") or []]

    def test_doctor_gets_doctor_pages_and_buttons(self):
        for role in ("Doctor", "GP", "Locum doctor"):
            rr, labels = self.labels(role, "Birmingham")
            self.assertTrue(labels, role)
            for it, label in zip(rr["items"], labels):
                self.assertIn("Doctors", label)
                self.assertNotRegex(it["link"], r"nurs", label)
                self.assertNotRegex(it["why"], r"(?i)nurs", label)
            self.assertIn("doctor", rr["message"])

    def test_pharmacist_gets_pharmacy_pages_never_retail_or_nursing(self):
        for role in ("Pharmacist", "Pharmacy technician"):
            rr, labels = self.labels(role, "London")
            self.assertTrue(labels, role)
            for it, label in zip(rr["items"], labels):
                self.assertIn("Pharmacy", label)
                self.assertRegex(it["link"], r"pharmac")
                self.assertEqual(it["family"], "health")
        self.assertIn("pharmacy agencies", recruiters.recruiters_summary("Pharmacist", "Houston", "United States")["message"])

    def test_social_worker_never_gets_a_care_staff_desk(self):
        for city, country in (("London", "United Kingdom"), ("Bristol", "United Kingdom"), ("Dublin", "Ireland"), ("Chicago", "United States")):
            for it in recruiters.recruiters_for("Social worker", city, country, 20):
                self.assertNotRegex(f"{it['specialism']} {it['link']}", r"(?i)support worker(?!.*social worker)|care-staff|complex-care|caregiver|^social care workers")
        self.assertIn("Social work", self.labels("Social worker", "Bristol")[1][0])  # the desk that names it comes first

    def test_support_worker_is_unchanged(self):
        self.assertGreaterEqual(len(recruiters.recruiters_for("Support worker", "Bristol", "United Kingdom")), 5)

    def test_bricklayer_gets_construction_or_trades_only(self):
        for role in ("Bricklayer", "Plasterer", "Labourer", "Carpenter"):
            for it in recruiters.recruiters_for(role, "Houston", "United States"):
                self.assertRegex(it["specialism"], r"(?i)construct|trade|build|property", role)
        self.assertIn("Skilled technical", [i["specialism"] for i in recruiters.recruiters_for("Maintenance technician", "Houston", "United States")])

    def test_other_jobs_with_doctor_words_never_get_doctor_desks(self):
        for role in ("GP receptionist", "GP practice nurse", "Dental surgeon", "Medical secretary"):
            for it in recruiters.recruiters_for(role, "Leeds", "United Kingdom"):
                self.assertNotIn("Doctors", it["desk"], role)
        self.assertEqual(recruiters.role_family("GP receptionist"), "admin")
        for role in ("Veterinary surgeon", "Tree surgeon", "Veterinary nurse"):
            self.assertEqual(recruiters.recruiters_for(role, "Leeds", "United Kingdom"), [], role)

    def test_dentist_never_gets_a_nurses_only_desk(self):
        for it in recruiters.recruiters_for("Dentist", "Manchester", "United Kingdom"):
            self.assertNotRegex(it["specialism"], r"^Nurses \(")

    def test_profession_pages_are_checked_links(self):
        pages = recruiters._data()["profession_pages"]
        agencies = {e["agency"] for e in recruiters.entries()}
        for key in ("doctor", "pharmacist", "social_worker"):
            for agency, url in pages[key].items():
                self.assertIn(agency, agencies)
                self.assertFalse(recruiters.is_search_url(url), url)


class AutoExtrasWordingTest(unittest.TestCase):
    """'Recruitment agencies near you' only when the agencies are in or near the user's place."""

    def _line(self, state):
        import agent
        import extras
        with mock.patch.object(extras, "events_reply", return_value={"markdown": ""}):
            out = agent._auto_extras(state)
        return next((l for l in out.splitlines() if "Recruitment agencies" in l), "")

    def test_local_list_says_near_you(self):
        line = self._line({"role": "Accountant", "location": "Leeds", "ranked": []})
        self.assertIn("Recruitment agencies near you:", line)

    def test_country_wide_list_does_not_say_near_you(self):
        line = self._line({"role": "Nurse", "location": "the UK", "ranked": []})
        self.assertTrue(line)
        self.assertNotIn("near you", line)
