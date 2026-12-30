"""Tests for the local screening console (screen/app.py).

Runs the App against the made-up fixture database and checks that every page
renders, the filters and JSON APIs behave, the digest is produced, the watch
list works, and the Ollama layer degrades gracefully when no model answers.
"""
import json
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "screen"))
sys.path.insert(0, os.path.join(ROOT, "site_builder"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build  # noqa: E402
import fixture  # noqa: E402
import app as console  # noqa: E402


class ConsoleOnFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.db_path = fixture.make_db(os.path.join(cls.tmp, "console_test.sqlite"))
        cls._old = (build.DB, build.OUT, build.RESPONSES)
        build.DB, build.OUT = cls.db_path, os.path.join(cls.tmp, "site")
        build.RESPONSES = os.path.join(cls.tmp, "flag_responses.json")
        cls.a = console.App(cls.db_path)

    @classmethod
    def tearDownClass(cls):
        build.DB, build.OUT, build.RESPONSES = cls._old

    def test_rows_and_pages_render(self):
        self.assertGreater(len(self.a.item_rows()), 0)
        for html in (self.a.dashboard(), self.a.items_page({}),
                     self.a.flags_page(), self.a.watch_page({}),
                     self.a.digest()):
            self.assertIsInstance(html, str)
            self.assertTrue(len(html) > 0)

    def test_every_item_page_renders(self):
        for r in self.a.item_rows():
            html = self.a.item_page(r["id"])
            self.assertIn("<html", html)
            self.assertIn("word for word", html)  # verbatim section header always present

    def test_min_amount_filter(self):
        rows = self.a.item_rows()
        expected = [r for r in rows if (r["amount"] or 0) >= 100000]
        got = self.a.filtered({"min": "100000"})
        self.assertEqual(len(got), len(expected))

    def test_flagged_only_filter(self):
        rows = self.a.item_rows()
        flagged = self.a.filtered({"flagged": "1"})
        self.assertTrue(all(r["n_flags"] > 0 for r in flagged))

    def test_sort_by_amount_desc(self):
        rows = self.a.filtered({"sort": "amount", "dir": "desc"})
        amounts = [r["amount"] or 0 for r in rows]
        self.assertEqual(amounts, sorted(amounts, reverse=True))

    def test_api_items_json(self):
        data = json.loads(json.dumps(self.a.api_items({})))
        self.assertEqual(data["count"], len(data["items"]))
        self.assertTrue(all("id" in it and "name" in it for it in data["items"]))

    def test_api_flags_json(self):
        data = json.loads(json.dumps(self.a.api_flags()))
        self.assertEqual(data["count"], len(data["flags"]))

    def test_digest_sections(self):
        dg = self.a.digest()
        self.assertIn("TOP PAYEES", dg)
        self.assertIn("FLAGS BY RULE", dg)
        self.assertIn("LSE City Hall Tracker", dg)

    def test_mark_checked_clears_new_flags(self):
        self.a.mark_checked()
        self.assertEqual(len(self.a.new_flags()), 0)
        self.assertTrue(self.a.state["last_check"])

    def test_watch_list_hits(self):
        self.a.state["watch"] = ["paving"]
        hits = self.a.watch_hits()
        self.assertTrue(any(kw == "paving" for kw, _ in hits))

    def test_ollama_degrades_gracefully(self):
        # Whatever is (or isn't) on the Ollama port, these must not raise.
        iid = self.a.item_rows()[0]["id"]
        self.a.summarize_item(iid)   # returns None or (text, model)
        self.a.extract_item(iid)
        self.a.bidding_item(iid)
        self.assertIsInstance(self.a.model_up, bool)


if __name__ == "__main__":
    unittest.main()
