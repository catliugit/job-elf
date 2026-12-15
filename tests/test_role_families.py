"""Related-title families: an everyday job with nothing exact in the user's city gets the closest similar job in that
city as a one-tap offer ('cashier' -> 'Show customer assistant jobs (closest)'), never shown unasked (option A; see
test_related_offer.py), never a bare generic word and never a word that also names tech jobs."""
import os
import re
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import agent  # noqa: E402
import sources  # noqa: E402

FAM = agent._ROLE_FAMILY
# the first-round tech families: their values are tech titles on purpose
TECH_KEYS = {"frontend developer", "front end developer", "backend developer", "full stack developer",
             "software developer", "web developer", "bi analyst", "data analyst", "graphic designer", "ux designer",
             "ui designer", "product designer", "ux researcher"}


def _job(title, loc):
    return {"title": title, "location": loc, "company": "Co", "url": "https://x.test/" + title.replace(" ", "-")}


class FamilyShape(unittest.TestCase):
    def test_covers_the_common_everyday_jobs(self):
        everyday = [
            # office and admin, customer service
            "admin assistant", "administrative assistant", "receptionist", "secretary", "office manager",
            "data entry", "executive assistant", "personal assistant", "customer service", "call centre",
            "call center", "customer service representative",
            # retail and sales
            "cashier", "sales assistant", "retail assistant", "sales associate", "store manager", "stocker",
            "merchandiser", "sales representative", "account executive", "real estate agent", "estate agent",
            "telesales",
            # hospitality
            "waiter", "waitress", "server", "bartender", "barista", "chef", "cook", "line cook", "kitchen porter",
            "dishwasher", "restaurant manager", "hotel receptionist", "housekeeper", "concierge",
            # healthcare and social care
            "nurse", "registered nurse", "healthcare assistant", "nursing assistant", "care assistant", "caregiver",
            "carer", "support worker", "medical assistant", "dental nurse", "pharmacy assistant", "phlebotomist",
            "physiotherapist", "physical therapist", "paramedic", "doctor", "social worker", "youth worker",
            "counsellor", "counselor",
            # education and childcare
            "teacher", "teaching assistant", "teacher assistant", "substitute teacher", "supply teacher", "tutor",
            "lecturer", "nanny", "au pair", "childminder", "nursery nurse", "preschool teacher",
            "childcare assistant",
            # logistics and driving
            "warehouse operative", "warehouse associate", "picker packer", "forklift driver", "delivery driver",
            "courier", "van driver", "hgv driver", "truck driver", "bus driver", "taxi driver", "dispatcher",
            "logistics coordinator", "postman", "mail carrier",
            # trades, maintenance, production
            "electrician", "plumber", "carpenter", "joiner", "handyman", "maintenance technician", "painter",
            "labourer", "laborer", "welder", "mechanic", "gardener", "landscaper", "machine operator",
            "factory worker",
            # finance, HR, marketing, legal, operations
            "accountant", "bookkeeper", "accounts payable", "payroll administrator", "financial analyst",
            "bank teller", "teller", "claims handler", "hr assistant", "hr generalist", "recruiter",
            "recruitment consultant", "marketing assistant", "marketing coordinator", "marketing executive",
            "social media manager", "content writer", "copywriter", "event planner", "paralegal",
            "legal assistant", "legal secretary", "lawyer", "attorney", "solicitor", "operations manager",
            "project manager", "program manager", "programme manager", "project coordinator", "buyer",
            # cleaning, facilities, security, beauty, fitness
            "cleaner", "janitor", "custodian", "caretaker", "facilities manager", "security guard",
            "security officer", "door supervisor", "hairdresser", "hair stylist", "barber", "beauty therapist",
            "esthetician", "nail technician", "massage therapist", "personal trainer", "fitness instructor",
            "lifeguard", "yoga instructor",
        ]
        self.assertGreaterEqual(len(set(everyday)), 120)
        missing = [r for r in everyday if not FAM.get(r)]
        self.assertEqual(missing, [])

    def test_never_a_bare_generic_word(self):
        for key, family in FAM.items():
            for val in family:
                self.assertNotIn(val, agent._GENERIC_HEADS, key)  # 'assistant', 'manager'...
                self.assertNotIn(val.rstrip("s"), agent._GENERIC_HEADS, key)  # 'operations', 'services'...

    def test_never_a_word_that_also_names_tech_jobs(self):
        # each of these alone also finds 'Backend Server Engineer', 'Driver Experience', 'Principal Engineer',
        # 'Game Controller...', 'Open Source...', 'Battery Pack...', 'Data Warehouse...', 'Business Partner'
        risky = {"server", "driver", "principal", "controller", "porter", "sourcer", "packer", "stocker", "teller",
                 "reporter", "partner", "business partner", "team leader", "team member", "loss prevention",
                 "custodial", "communications", "payroll", "collections", "seo", "warehouse", "gardener", "joiner",
                 "laborer", "general"}
        for key, family in FAM.items():
            self.assertFalse(risky & set(family), f"{key}: {sorted(risky & set(family))}")

    def test_lowercase_no_duplicates_no_self(self):
        for key, family in FAM.items():
            self.assertEqual(key, key.lower())
            self.assertTrue(family, key)
            self.assertEqual(len(family), len(set(family)), key)
            for val in family:
                self.assertEqual(val, val.strip().lower(), key)
            if not key.endswith(" tutor"):  # subject tutors are built after the dict
                self.assertNotIn(key, family)

    def test_us_uk_names_and_spellings(self):
        pairs = [("cashier", "customer assistant"), ("cashier", "checkout assistant"),
                 ("paralegal", "legal assistant"), ("legal assistant", "paralegal"),
                 ("waiter", "waitress"), ("waitress", "waiting staff"), ("server", "waiter"),
                 ("call centre", "call center"), ("call center", "call centre"),
                 ("program manager", "programme manager"), ("programme manager", "program manager"),
                 ("labourer", "construction laborer"), ("laborer", "labourer"),
                 ("hgv driver", "truck driver"), ("truck driver", "hgv driver"), ("lorry driver", "hgv driver"),
                 ("teacher assistant", "teaching assistant"), ("teaching assistant", "teacher assistant"),
                 ("substitute teacher", "supply teacher"), ("supply teacher", "substitute teacher"),
                 ("physiotherapist", "physical therapist"), ("physical therapist", "physiotherapist"),
                 ("realtor", "estate agent"), ("estate agent", "real estate agent"),
                 ("counsellor", "counselor"), ("counselor", "counsellor"),
                 ("esthetician", "aesthetician"), ("hairdresser", "hair stylist"),
                 ("postman", "mail carrier"), ("mail carrier", "postman"),
                 ("janitor", "cleaner"), ("custodian", "janitor"), ("caretaker", "janitor"),
                 ("caregiver", "carer"), ("carer", "caregiver"),
                 ("cna", "certified nursing assistant"), ("nursing assistant", "healthcare assistant"),
                 ("lawyer", "solicitor"), ("solicitor", "attorney"), ("attorney", "lawyer"),
                 ("bank teller", "bank cashier"), ("hr advisor", "hr adviser"),
                 ("financial advisor", "financial adviser"), ("lettings negotiator", "estate agent"),
                 ("leasing agent", "lettings agent"), ("preschool teacher", "nursery practitioner"),
                 ("nursery nurse", "preschool teacher"), ("forklift driver", "forklift operator"),
                 ("warehouse associate", "warehouse operative"), ("receptionist", "front desk"),
                 ("bartender", "bar staff"), ("kitchen porter", "dishwasher"), ("dishwasher", "kitchen porter")]
        for key, related in pairs:
            self.assertIn(related, FAM[key], key)

    def test_closest_first(self):
        # the same job under another name comes before a neighbouring job
        fam = FAM["cashier"]
        self.assertLess(fam.index("customer assistant"), fam.index("crew member"))
        fam = FAM["paralegal"]
        self.assertEqual(fam[0], "legal assistant")
        fam = FAM["nanny"]
        self.assertLess(fam.index("au pair"), fam.index("nursery nurse"))


class BroaderRoles(unittest.TestCase):
    def test_family_key_never_falls_back_to_another_job_with_its_head_noun(self):
        for role, head in [("kitchen porter", "porter"), ("yoga teacher", "teacher"),
                           ("school principal", "principal"), ("delivery driver", "driver"),
                           ("credit controller", "controller"), ("data entry", "entry"), ("hotel porter", "porter"),
                           ("swimming teacher", "teacher"), ("personal banker", "banker"),
                           ("front desk", "desk"), ("dog walker", "walker"), ("flight attendant", "attendant")]:
            self.assertNotIn(head, agent._broader_roles(role), role)

    def test_same_job_head_noun_kept_when_listed_or_not_a_key(self):
        self.assertIn("nurse", agent._broader_roles("registered nurse"))
        self.assertIn("accountant", agent._broader_roles("assistant accountant"))
        self.assertIn("teacher", agent._broader_roles("physics teacher"))
        self.assertIn("nurse", agent._broader_roles("mental health nurse"))  # not a key: the head noun rule
        self.assertIn("registered nurse", agent._broader_roles("junior registered nurse"))

    def test_existing_family_behaviour_kept(self):
        self.assertNotIn("nurse", agent._broader_roles("nursery nurse"))
        self.assertIn("software engineer", agent._broader_roles("frontend developer"))
        for t in ("executive assistant", "office manager", "receptionist", "administrative assistant"):
            self.assertIn(t, agent._broader_roles("admin assistant"))


class OfferNotAutoShow(unittest.TestCase):
    def test_related_role_from_the_family_becomes_an_offer(self):
        agent._SENDER_STATE.clear()
        note = "No live cashier jobs in Leeds right now, so these are the closest match: customer assistant jobs in Leeds."
        with mock.patch.object(agent, "_localize", return_value=("customer assistant", "Leeds", note)), \
                mock.patch.object(agent, "_localize_ring", return_value=None), \
                mock.patch.object(agent.sources, "enabled", return_value=True), \
                mock.patch.object(agent, "find_matches") as fm:
            r = agent._place_search("fam-user", {"role": "cashier", "location": "Leeds"}, {}, city="Leeds",
                                    country="United Kingdom")
        fm.assert_not_called()
        self.assertIn("No live **cashier** jobs in **Leeds** right now", r["text"])
        self.assertIn("Show customer assistant jobs (closest)", r["metadata"]["card_payload"])


class TechTitlesStayOut(unittest.TestCase):
    """The matcher reads words in any order inside one part of a title, so a family value must not also name
    these tech or unrelated titles (seen in the live index)."""
    TITLES = ["Software Development Manager", "Site Reliability Engineering Manager", "Senior Product Manager",
              "Assistant Manager, Medical Underwriting", "Join the Lottie Talent Community",
              "Store Opening | Covent Garden", "Senior Labor Relations Partner", "Mechanical Design Engineer, Battery Pack",
              "Manager, Developer Relations - Open Source", "Software Engineer - Figma Weave (Tel Aviv, Israel)",
              "Data Loss Prevention Engineer", "Developer Relations Manager, Claude Platform",
              "Business Technology Partner", "Founding Team Member", "Team Lead - Software Engineer",
              "Backend Server Engineer", "Principal Engineer", "Staff Software Engineer, Data Warehouse",
              "Senior Product Manager (Customer Agent Team)", "In-House Recruitment Manager",
              "Real Estate Transactions Manager", "Professional Services Engineer", "Podcast Media Manager",
              "Research Engineer, Production Model Post-Training", "Branch Support Officer"]

    def test_everyday_families_do_not_match_tech_titles(self):
        bad = []
        for key, family in FAM.items():
            if key in TECH_KEYS:
                continue
            for val in family:
                bad += [(key, val, t) for t in self.TITLES if sources.role_matches(val, t)]
        self.assertEqual(bad, [])


class LocalFirst(unittest.TestCase):
    """With nothing exact in the city, the related role offered is the closest similar job in that city, before the
    whole country. The localizer picks it; _place_search turns it into the 'Show {related} jobs (closest)' button."""
    INDEX = [_job("Customer Assistant", "Leeds, UK"), _job("Cashier", "Bristol, UK"),
             _job("Legal Assistant", "New York, NY"), _job("Paralegal", "Boston, MA"),
             _job("Executive Assistant", "New York, NY"), _job("Administrative Assistant", "Dallas, TX"),
             _job("Waiting Staff", "Manchester, UK"), _job("Waitress", "Leeds, UK"),
             _job("Kitchen Assistant", "London, UK"), _job("Kitchen Porter", "Leeds, UK"),
             _job("Teaching Assistant", "Chicago, IL"), _job("Paraprofessional", "Denver, CO")]

    def _run(self, role, city, country):
        def hits(r, place, near=None):  # near: the nearby-towns ring (sorts the index hits)
            return [j for j in self.INDEX if sources.role_matches(r, j["title"])
                    and (place == country or place.lower() in j["location"].lower())]
        with mock.patch.object(agent, "_index_hits", side_effect=hits), \
             mock.patch.object(agent, "_in_place", side_effect=lambda j, place, c=None: True), \
             mock.patch.object(agent, "_near_cities", return_value=False), \
             mock.patch.object(agent, "_strong_hits", side_effect=lambda h, *a, **k: bool(h)):
            return agent._localize_ring(role, city, country)

    def test_cashier_gets_customer_assistant_in_the_city(self):
        role, place, note, near = self._run("cashier", "Leeds", "United Kingdom")
        self.assertEqual((role, place), ("customer assistant", "Leeds"))
        self.assertIn("closest match", note)

    def test_paralegal_gets_legal_assistant_in_the_city(self):
        role, place, note, near = self._run("paralegal", "New York", "United States")
        self.assertEqual((role, place), ("legal assistant", "New York"))

    def test_secretary_gets_executive_assistant_in_the_city(self):
        role, place, note, near = self._run("secretary", "New York", "United States")
        self.assertEqual((role, place), ("executive assistant", "New York"))

    def test_server_gets_waiting_staff_in_the_city(self):
        role, place, note, near = self._run("server", "Manchester", "United Kingdom")
        self.assertEqual((role, place), ("waiter", "Manchester"))

    def test_dishwasher_gets_kitchen_porter_in_the_city(self):
        role, place, note, near = self._run("dishwasher", "London", "United Kingdom")
        self.assertEqual(place, "London")
        self.assertIn(role, ("kitchen porter", "kitchen assistant"))

    def test_teacher_aide_gets_teaching_assistant_in_the_city(self):
        role, place, note, near = self._run("teacher aide", "Chicago", "United States")
        self.assertEqual((role, place), ("teacher assistant", "Chicago"))


if __name__ == "__main__":
    unittest.main()
