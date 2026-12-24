#!/usr/bin/env python3
"""External sources for the La Crosse Council Transparency App (Phase 1).

Run after collect.py. Collects, with the standard library only:

  * City of La Crosse news / police-news / fire listing pages (HTML).
    These are best-effort: the city site sits behind a bot filter (Akamai)
    and regularly answers automated requests with 403. A blocked listing
    is recorded in external_meta and the run continues -- this collector
    never fails the nightly build. When the pages do load, only the
    headline and link are stored; full text is fetched in a later phase.
  * The WXOW RSS feed (headlines only, link out). The feed is not
    La Crosse-filtered, so items are kept only when the title, link or
    description mentions La Crosse.
  * facebook_import.json at the repo root: posts copied by hand from the
    official city / mayor / police / fire Facebook pages. There is no
    public API for those pages, so this manual import is deliberate.

Every row keeps its source URL and fetched_at, so a reader can always
check the original. Nothing here is published as a finding: cross-source
comparisons belong in site_builder/review_flags.py, flagged for review.

Usage:
    python3 collector/external.py              # all sources
    python3 collector/external.py --manual-only  # only facebook_import.json
"""
import argparse, datetime as dt, hashlib, json, os, re, sqlite3, sys, time
import urllib.error, urllib.parse, urllib.request
import xml.etree.ElementTree as ET
from html.parser import HTMLParser

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from collect import DB, CACHE  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MANUAL_PATH = os.path.join(ROOT, "facebook_import.json")
EXTERNAL_CACHE = os.path.join(CACHE, "external")
USER_AGENT = ("Mozilla/5.0 (compatible; council-transparency-collector/1.0; "
              "+https://github.com/Casper54601/lacrosse-council-tracker)")

# source name -> listing URL. Host is checked by parse_listing().
CITY_LISTINGS = {
    "city-news":   "https://www.cityoflacrosse.org/News-articles",
    "police-news": "https://www.cityoflacrosse.org/Your-Government/Departments/Police/Police-News",
    "fire":        "https://www.cityoflacrosse.org/Your-Government/Departments/Fire",
}
WXOW_RSS = "https://www.wxow.com/search/?f=rss&t=article&l=50&s=start_time&sd=desc"

# A La Crosse mention in the title, link or description. News about the
# county, the school district and the UW campus all count; pure state
# or national stories do not.
LA_CROSSE_TERMS = re.compile(
    r"la[\s_-]?crosse|lacrosse\s+(?:county|tribune|area|city)|city of la", re.I)

MONTHS = {m.lower(): i for i, m in enumerate(
    ["January", "February", "March", "April", "May", "June", "July", "August",
     "September", "October", "November", "December"], 1)}
DATE_RE = re.compile(r"\b(January|February|March|April|May|June|July|August|"
                     r"September|October|November|December)\s+(\d{1,2}),?\s+(\d{4})\b")

SCHEMA = """
DROP TABLE IF EXISTS external_posts; DROP TABLE IF EXISTS external_meta;
CREATE TABLE external_posts (
  id INTEGER PRIMARY KEY AUTOINCREMENT, source TEXT, source_type TEXT,
  url TEXT, title TEXT, published_at TEXT, fetched_at TEXT, text TEXT,
  content_hash TEXT, UNIQUE(source, url));
CREATE TABLE external_meta (key TEXT PRIMARY KEY, value TEXT);
CREATE INDEX idx_external_source ON external_posts(source);
"""

ERRORS = []  # (source, url, repr) -- reported, never fatal (see module docstring)


def now():
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def fetch_text(url, refresh=False):
    """GET a URL as text, cached under data/cache/external/ by URL hash.

    Returns None (and records the error) instead of raising, so one
    blocked source cannot stop the others or the nightly build.
    """
    h = hashlib.sha1(url.encode()).hexdigest()
    path = os.path.join(EXTERNAL_CACHE, h + ".txt")
    if not refresh and os.path.exists(path):
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    last = None
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT,
                                                       "Accept": "text/html,application/rss+xml,*/*"})
            with urllib.request.urlopen(req, timeout=60) as r:
                body = r.read().decode("utf-8", errors="replace")
            if "Access Denied" in body[:200] or "<title>Access Denied" in body[:300]:
                raise urllib.error.URLError("403-style Access Denied page")
            os.makedirs(EXTERNAL_CACHE, exist_ok=True)
            with open(path + ".tmp", "w", encoding="utf-8") as f:
                f.write(body)
            os.replace(path + ".tmp", path)
            return body
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            last = e
            time.sleep(2 ** attempt)
    ERRORS.append((url, repr(last)))
    return None


def extract_date(text):
    """First 'Month D, YYYY' date in text, as YYYY-MM-DD, or None."""
    m = DATE_RE.search(text or "")
    if not m:
        return None
    try:
        return dt.date(int(m.group(3)), MONTHS[m.group(1).lower()], int(m.group(2))).isoformat()
    except ValueError:
        return None


# ------------------------------------------------------------------ HTML
class _LinkParser(HTMLParser):
    """Collect (href, text) for every <a> on the page."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links, self._href, self._text = [], None, []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self._href = dict(attrs).get("href")
            self._text = []

    def handle_data(self, data):
        if self._href is not None:
            self._text.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self._href is not None:
            self.links.append((self._href, " ".join(self._text)))
            self._href, self._text = None, []


def parse_listing(html, listing_url):
    """Headline links from a city listing page.

    Tolerant by design: keep only same-host links with real headline
    text, drop the listing itself, anchors, PDFs and navigation. The
    CivicPlus layout changes over time, so this deliberately does not
    depend on any CSS class. Returns [{url, title, published_at}].
    """
    parser = _LinkParser()
    parser.feed(html or "")
    host = urllib.parse.urlparse(listing_url).netloc.lower()
    out, seen = [], set()
    for href, raw in parser.links:
        if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
            continue
        url = urllib.parse.urljoin(listing_url, href)
        parsed = urllib.parse.urlparse(url)
        if parsed.netloc.lower() != host or url.rstrip("/") == listing_url.rstrip("/"):
            continue
        if parsed.path.lower().endswith((".pdf", ".zip")):
            continue
        # Headlines live under /News-articles/<category>/<slug>. Anything else
        # (nav, footer, department pages) is site chrome, not a headline.
        if not re.match(r"^/News-articles/[^/]+/.+", parsed.path):
            continue
        title = re.sub(r"\s+", " ", raw).strip()
        if len(title) < 12 or url in seen:
            continue
        seen.add(url)
        out.append({"url": url, "title": title, "published_at": extract_date(title)})
    return out


# -------------------------------------------------------------------- RSS
def parse_rss(xml_text):
    """RSS 2.0 items from an XML string -> [{url, title, published_at, text}].

    published_at is kept as the feed's raw pubDate string (unparsed),
    because feeds use several date formats. Bad XML returns [].
    """
    try:
        root = ET.fromstring(xml_text or "")
    except ET.ParseError:
        return []
    out = []
    for item in root.iter("item"):
        url = (item.findtext("link") or "").strip()
        if not url:
            continue
        out.append({"url": url, "title": (item.findtext("title") or "").strip(),
                    "published_at": (item.findtext("pubDate") or "").strip() or None,
                    "text": re.sub(r"<[^>]+>", " ", item.findtext("description") or "").strip()})
    return out


def is_la_crosse(item):
    """True when the item mentions La Crosse in title, link or text."""
    return bool(LA_CROSSE_TERMS.search(
        " ".join(str(item.get(k) or "") for k in ("title", "url", "text"))))


# --------------------------------------------------------------- database
def insert_posts(db, source, source_type, posts, fetched_at):
    """Insert posts, ignoring duplicates by (source, url). Returns new count."""
    n = 0
    for p in posts:
        if not p.get("url"):
            continue
        body = " ".join(str(p.get(k) or "") for k in ("title", "text"))
        cur = db.execute(
            "INSERT OR IGNORE INTO external_posts VALUES (NULL,?,?,?,?,?,?,?,?)",
            (source, source_type, p["url"], p.get("title") or "",
             p.get("published_at"), fetched_at, p.get("text") or "",
             hashlib.sha256(body.encode()).hexdigest()))
        n += cur.rowcount
    return n


def collect_city_listings(db, fetched_at):
    """Fetch each city listing page; a 403 is recorded, not raised."""
    for source, url in CITY_LISTINGS.items():
        html = fetch_text(url)
        if html is None:
            print(f"  SKIP {source}: {url} unavailable (see external_meta)")
            continue
        posts = parse_listing(html, url)
        print(f"  {source}: {len(posts)} headline links")
        insert_posts(db, source, "city_listing", posts, fetched_at)


def collect_wxow(db, fetched_at):
    xml_text = fetch_text(WXOW_RSS)
    if xml_text is None:
        print("  SKIP wxow: feed unavailable (see external_meta)")
        return
    items = [i for i in parse_rss(xml_text) if is_la_crosse(i)]
    print(f"  wxow: {len(items)} La Crosse items (headlines only)")
    insert_posts(db, "wxow", "news_rss", items, fetched_at)


# --------------------------------------------------------- manual Facebook
PAGES = ("city", "mayor", "police", "fire")


def load_manual_import(path):
    """Validate facebook_import.json -> (posts, errors).

    Each entry needs date (YYYY-MM-DD), page (one of PAGES), url and
    text. Bad entries are reported and skipped, never fatal. A missing
    file is not an error -- manual capture is optional.
    """
    if not os.path.exists(path):
        return [], []
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError) as e:
        return [], [f"{path}: {e!r}"]
    if not isinstance(data, list):
        return [], [f"{path}: top level must be a JSON list"]
    posts, errors = [], []
    for i, entry in enumerate(data):
        if not isinstance(entry, dict):
            errors.append(f"entry {i}: not an object")
            continue
        missing = [k for k in ("date", "page", "url", "text") if not entry.get(k)]
        if missing:
            errors.append(f"entry {i}: missing {', '.join(missing)}")
        elif entry["page"] not in PAGES:
            errors.append(f"entry {i}: page {entry['page']!r} not one of {PAGES}")
        else:
            posts.append({"url": entry["url"], "title": f"{entry['page'].title()} Facebook post",
                          "published_at": entry["date"], "text": entry["text"]})
    return posts, errors


def collect_manual(db, fetched_at):
    posts, errors = load_manual_import(MANUAL_PATH)
    for e in errors:
        print(f"  manual import: {e}")
    if posts:
        print(f"  manual import: {len(posts)} Facebook post(s)")
    return insert_posts(db, "facebook_manual", "facebook_manual", posts, fetched_at)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manual-only", action="store_true",
                    help="only import facebook_import.json (offline-safe)")
    args = ap.parse_args()
    fetched_at = now()
    if not os.path.exists(DB):
        print(f"  external: {DB} not found yet (run collector/collect.py first); skipping")
        return 0  # never fail the nightly build over an external source
    db = sqlite3.connect(DB)
    db.executescript(SCHEMA)
    if not args.manual_only:
        collect_city_listings(db, fetched_at)
        collect_wxow(db, fetched_at)
    collect_manual(db, fetched_at)
    db.execute("INSERT OR REPLACE INTO external_meta VALUES (?,?)", ("last_run", fetched_at))
    db.execute("INSERT OR REPLACE INTO external_meta VALUES (?,?)",
               ("fetch_errors", json.dumps(ERRORS)))
    db.commit()
    print(f"  external_posts: {db.execute('SELECT COUNT(*) FROM external_posts').fetchone()[0]} rows")
    if ERRORS:
        print(f"  note: {len(ERRORS)} source(s) unavailable this run; recorded in external_meta")
    db.close()
    return 0  # never fail the nightly build over an external source


if __name__ == "__main__":
    sys.exit(main())
