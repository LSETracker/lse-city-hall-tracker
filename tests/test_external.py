"""Tests for collector/external.py -- parsers only, no network access.

Fixture HTML/RSS are made up. The city listing parser is deliberately
class-independent, because the CivicPlus layout changes over time and
the real site blocks automated fetches with 403s.
"""
import json, os, sqlite3, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "collector"))
import external  # noqa: E402

LISTING = "https://www.cityoflacrosse.org/News-articles"
HTML = """<html><body>
<a href="/News-articles">News</a>
<a href="/Home">Home</a>
<a href="/Your-Government/Departments/Finance/Treasurer">Make a Payment</a>
<a href="/News-articles">News articles index page</a>
<a href="https://www.cityoflacrosse.org/News-articles/road-work-on-main-street">
  Road work on Main Street begins Monday, March 3, 2026</a>
<a href="https://www.cityoflacrosse.org/News-articles/road-work-on-main-street">duplicate</a>
<a href="https://example.org/other">External site headline that should be skipped</a>
<a href="/documents/report.pdf">A PDF document</a>
<a href="#top">Back to top</a>
<a href="/News-articles/fire-station-open-house">Fire station open house</a>
</body></html>"""

RSS = """<?xml version="1.0"?><rss version="2.0"><channel>
<item><title>La Crosse council votes on budget</title>
<link>https://www.wxow.com/news/la-crosse/council-vote.html</link>
<pubDate>Mon, 02 Mar 2026 18:00:00 -0600</pubDate>
<description>The council met Monday.</description></item>
<item><title>State weather outlook</title>
<link>https://www.wxow.com/news/weather.html</link>
<pubDate>Mon, 02 Mar 2026 17:00:00 -0600</pubDate>
<description>Rain expected across Wisconsin.</description></item>
<item><title>New vendor in town</title>
<link>https://www.wxow.com/news/business.html</link>
<pubDate>Mon, 02 Mar 2026 16:00:00 -0600</pubDate>
<description>A shop opened on La Crosse's south side.</description></item>
</channel></rss>"""


class TestParseListing(unittest.TestCase):
    def test_keeps_headlines_drops_nav_duplicates_and_pdfs(self):
        posts = external.parse_listing(HTML, LISTING)
        urls = [p["url"] for p in posts]
        self.assertEqual(len(posts), 2)
        self.assertIn("https://www.cityoflacrosse.org/News-articles/road-work-on-main-street", urls)
        self.assertIn("https://www.cityoflacrosse.org/News-articles/fire-station-open-house", urls)
        self.assertFalse(any("example.org" in u or u.endswith(".pdf") for u in urls))

    def test_extracts_date_from_headline(self):
        posts = external.parse_listing(HTML, LISTING)
        road = next(p for p in posts if "road-work" in p["url"])
        self.assertEqual(road["published_at"], "2026-03-03")
        self.assertIsNone(external.extract_date("no date here"))
        self.assertIsNone(external.extract_date("March 99, 2026"))


class TestParseRss(unittest.TestCase):
    def test_parses_items(self):
        items = external.parse_rss(RSS)
        self.assertEqual(len(items), 3)
        self.assertEqual(items[0]["title"], "La Crosse council votes on budget")
        self.assertEqual(items[0]["published_at"], "Mon, 02 Mar 2026 18:00:00 -0600")

    def test_bad_xml_returns_empty(self):
        self.assertEqual(external.parse_rss("<rss><unclosed>"), [])
        self.assertEqual(external.parse_rss(""), [])

    def test_la_crosse_filter(self):
        kept = [i for i in external.parse_rss(RSS) if external.is_la_crosse(i)]
        self.assertEqual(len(kept), 2)  # title match + description match, not the weather story


class TestManualImport(unittest.TestCase):
    def _write(self, data):
        tmp = tempfile.mkdtemp()
        path = os.path.join(tmp, "facebook_import.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f)
        return path

    def test_missing_file_is_not_an_error(self):
        self.assertEqual(external.load_manual_import("/nonexistent/facebook_import.json"), ([], []))

    def test_valid_and_invalid_entries(self):
        path = self._write([
            {"date": "2026-03-01", "page": "mayor", "url": "https://www.facebook.com/x/1", "text": "Hello"},
            {"date": "2026-03-01", "page": "someone", "url": "https://www.facebook.com/x/2", "text": "Not official"},
            {"date": "2026-03-01", "page": "police", "url": "https://www.facebook.com/x/3"},
        ])
        posts, errors = external.load_manual_import(path)
        self.assertEqual(len(posts), 1)
        self.assertEqual(posts[0]["published_at"], "2026-03-01")
        self.assertEqual(len(errors), 2)

    def test_insert_dedupes_by_source_and_url(self):
        db = sqlite3.connect(":memory:")
        db.executescript(external.SCHEMA)
        posts = [{"url": "https://example.org/a", "title": "One", "published_at": None, "text": ""}]
        self.assertEqual(external.insert_posts(db, "wxow", "news_rss", posts, "2026-03-01T00:00:00Z"), 1)
        self.assertEqual(external.insert_posts(db, "wxow", "news_rss", posts, "2026-03-02T00:00:00Z"), 0)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM external_posts").fetchone()[0], 1)


if __name__ == "__main__":
    unittest.main()
