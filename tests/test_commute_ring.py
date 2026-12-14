"""The exact role a short commute away beats a related role in the city; a long trip does not."""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import agent  # noqa: E402

MILES = {"Smethwick, UK": 4, "Reading, UK": 36, "London, UK": 0, "Birmingham, UK": 0}


def _job(title, loc):
    return {"title": title, "location": loc, "company": "Co", "url": "https://x.test/" + title}


class CommuteRing(unittest.TestCase):
    def _run(self, role, city, index):
        def hits(r, place, near=None):  # near: the nearby-towns ring (sorts the index hits)
            return [j for (rr, j) in index if rr == r]
        with mock.patch.object(agent, "_index_hits", side_effect=hits), \
             mock.patch.object(agent, "_in_place", side_effect=lambda j, place, c=None: place == "United Kingdom" or place in j["location"]), \
             mock.patch.object(agent, "_near_cities", return_value=True), \
             mock.patch.object(agent, "_strong_hits", side_effect=lambda h, *a, **k: bool(h)), \
             mock.patch.object(agent.places, "miles_between",
                               side_effect=lambda loc, near: MILES.get(loc, 9999)):
            return agent._localize_ring(role, city, "United Kingdom")

    def test_related_role_in_city_beats_far_exact_role(self):
        index = [("graphic designer", _job("Packaging Graphic Designer", "Reading, UK")),
                 ("brand designer", _job("Junior Brand Designer", "London, UK"))]
        with mock.patch.object(agent, "_broader_roles", return_value=["brand designer"]):
            role, place, note, near = self._run("graphic designer", "London", index)
        self.assertEqual(role, "brand designer")
        self.assertIsNone(near)

    def test_close_exact_role_beats_related_role_in_city(self):
        index = [("staff nurse", _job("Staff Nurse", "Smethwick, UK")),
                 ("nurse", _job("Practice Nurse", "Birmingham, UK"))]
        with mock.patch.object(agent, "_broader_roles", return_value=["nurse"]):
            role, place, note, near = self._run("staff nurse", "Birmingham", index)
        self.assertEqual(role, "staff nurse")
        self.assertEqual(near, "Birmingham")

    def test_far_exact_role_still_used_when_nothing_else(self):
        index = [("graphic designer", _job("Packaging Graphic Designer", "Reading, UK"))]
        with mock.patch.object(agent, "_broader_roles", return_value=["brand designer"]):
            role, place, note, near = self._run("graphic designer", "London", index)
        self.assertEqual(role, "graphic designer")
        self.assertEqual(near, "London")


if __name__ == "__main__":
    unittest.main()
