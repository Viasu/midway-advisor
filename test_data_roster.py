import unittest

from midway.data.roster import inspect_roster


class RosterTests(unittest.TestCase):
    def test_only_explicit_same_origin_links_are_pending(self):
        catalog = {"sniper": ["狙击手", "Sniper", "https://midwaystats.com/hero/sniper",
                              "https://dotacounterpick.com/midway-of-madness/sniper"]}
        report = inspect_roster(catalog, "ms", """
            <a href='/hero/sniper/'>Sniper</a>
            <a href='/hero/new-hero'>New <span>Hero</span></a>
            <a href='/hero/new-hero'>Other label</a>
            <a href='/hero/layout/list'>List</a>
            <a href='https://evil.invalid/hero/fake'>Fake</a>
            <a href='/hero/not-confirmed?search=1'>Search</a>
            <a href='/hero/empty'></a>
            """)
        self.assertEqual(report["recognized"], ["sniper"])
        self.assertEqual(report["catalog_not_seen"], [])
        self.assertEqual(report["pending"], [dict(provider="ms", url="https://midwaystats.com/hero/new-hero",
                                                  labels=["New Hero", "Other label"])])
        self.assertEqual(list(catalog), ["sniper"])
