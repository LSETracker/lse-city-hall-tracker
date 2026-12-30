#!/usr/bin/env python3
"""Local screening console for the LSE City Hall Tracker database.

Reads the same SQLite database the public site uses, runs the same review
flags, and serves a local web app for sorting, screening and digesting what
is happening. Standard library only; nothing leaves the machine.

    python3 screen/app.py
    python3 screen/app.py --port 9000 --db data/council-2025.sqlite

Pages:
    /            dashboard: what is happening, new flags, watch list
    /items       sortable and filterable item table
    /item/<id>   one item: actions, votes, documents, flags
    /flags       every flag grouped by rule
    /digest      plain text: what has happened since the last check
    /check       mark now as checked (sets the digest baseline)
    /watch       add or remove watch keywords (?add=plaza&remove=cdw)
    /api/items   JSON item list (same filters as /items)
    /api/flags   JSON flag list
    /api/digest  JSON digest
    /reload      re-read the database (after a fresh collect)

State (baseline, seen flags, watch list) is kept in
`data/console_state-<db name>.json` and is never published.
"""
import argparse
import html
import json
import os
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlparse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "site_builder"))
import build  # noqa: E402
import review_flags as rf  # noqa: E402
import sqlite3

try:
    import ollama  # noqa: E402  (optional local-model enrichment)
except Exception:  # pragma: no cover - app must run without the model layer
    ollama = None

APPROVING = build.APPROVING

CSS = """
:root{--ink:#1c1e21;--muted:#6b7075;--line:#e3e5e8;--bg:#fafbfc;--card:#fff;--accent:#0b5fff;--warn:#b35900;}
*{box-sizing:border-box}body{margin:0;font:15px/1.5 -apple-system,BlinkMacSystemFont,Segoe UI,Helvetica,Arial,sans-serif;color:var(--ink);background:var(--bg)}
.wrap{max-width:1080px;margin:0 auto;padding:18px}
header{background:var(--card);border-bottom:1px solid var(--line)}
header .wrap{display:flex;gap:18px;align-items:baseline;padding:12px 18px}
.brand{font-weight:700;text-decoration:none;color:var(--ink)}
.brand small{color:var(--muted);font-weight:400}
nav a{margin-right:14px;text-decoration:none;color:var(--accent)}
nav a:hover{text-decoration:underline}
h1{font-size:22px;margin:8px 0 14px}
h2{font-size:17px;margin:22px 0 8px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(240px,1fr));gap:12px;margin:14px 0}
.card{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:12px 14px}
.card b{display:block;font-size:20px}
.card span{color:var(--muted);font-size:13px}
table{border-collapse:collapse;width:100%;background:var(--card);border:1px solid var(--line)}
th,td{border-bottom:1px solid var(--line);padding:7px 9px;text-align:left;vertical-align:top}
th{background:#f3f4f6;font-size:13px;text-transform:uppercase;letter-spacing:.03em}
td.num,th.num{text-align:right;font-variant-numeric:tabular-nums}
tr:hover td{background:#f6f8fb}
a{color:var(--accent);text-decoration:none}a:hover{text-decoration:underline}
.muted{color:var(--muted);font-size:13px}
.tag{display:inline-block;background:#eef3ff;color:var(--accent);border-radius:10px;padding:1px 8px;font-size:12px;margin-right:5px}
.tag.warn{background:#fdf0e2;color:var(--warn)}
pre{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:14px;overflow-x:auto;font:13px/1.5 Menlo,Consolas,monospace;white-space:pre-wrap}
form.inline{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin:10px 0}
input,select{font:inherit;padding:6px 8px;border:1px solid var(--line);border-radius:6px;background:var(--card)}
button{font:inherit;padding:7px 12px;border:1px solid var(--line);border-radius:6px;background:var(--card);cursor:pointer}
button.primary{background:var(--accent);border-color:var(--accent);color:#fff}
ul.plain{margin:6px 0;padding-left:20px}
.flag{border-left:3px solid var(--warn);padding:10px 12px;margin:10px 0;background:var(--card);border-radius:0 8px 8px 0}
.small{font-size:13px}
"""


def esc(s):
    return html.escape(str(s or ""), quote=True)


def money(v):
    return rf.money(v)


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_state(path):
    if os.path.exists(path):
        try:
            with open(path) as f:
                return json.load(f)
        except (ValueError, OSError):
            pass
    return {"last_check": None, "seen_flags": [], "watch": []}


def save_state(path, state):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        json.dump(state, f, indent=1)


class App:
    """Holds the loaded database and the computed flags; renders every page."""

    def __init__(self, db_path):
        self.db_path = db_path
        self.state_path = os.path.join(
            os.path.dirname(db_path), "console_state-" + os.path.basename(db_path) + ".json")
        self.reload()

    def reload(self):
        build.DB = self.db_path
        self.site = build.Site()
        self.rf = rf.compute(self.site)
        self.state = load_state(self.state_path)
        self._rows = None
        self.model_up = bool(ollama) and ollama.available()

    # ------------------------------------------------------------- data helpers
    def item_rows(self):
        """One row per item, with its latest action, sponsors and flag count."""
        if self._rows is not None:
            return self._rows
        s, rows = self.site, []
        for iid, it in s.items.items():
            acts = s.by_item.get(iid, [])
            last = acts[-1] if acts else None
            flags = self.rf["by_item"].get(iid, [])
            sponsors = s.sponsors.get(iid, [])
            bodies = sorted({a["body"] for a in acts if a["body"]})
            rows.append(dict(
                id=iid, file_number=it["file_number"] or "", name=it["name"] or "",
                title=it["title"] or "", type=it["type"] or "", status=it["status"] or "",
                category=it["category"] or "", amount=it["amount"],
                amount_source=it["amount_source"] or "", last_date=last["date"] if last else "",
                last_action=(last["action"] or "") if last else "",
                last_result=(last["result"] or "") if last else "",
                n_actions=len(acts), n_flags=len(flags),
                flag_rules=sorted({f.rule for f in flags}),
                sponsors="; ".join(sorted({x["person"] for x in sponsors})),
                bodies="; ".join(bodies), source_url=it["source_url"] or "",
                staff_summary=it["staff_summary"] or "", fiscal_impact=it["fiscal_impact"] or "",
                plain_summary=it["plain_summary"] or "", summary_model=it["summary_model"] or "",
            ))
        self._rows = rows
        return rows

    def filtered(self, p):
        rows = self.item_rows()
        q = (p.get("q", "") or "").strip().lower()
        try:
            min_amt = float(p["min"]) if p.get("min", "").strip() else None
        except ValueError:
            min_amt = None
        body, cat, status, member = (p.get(k, "").strip() for k in ("body", "category", "status", "member"))
        body, cat, status, member = body.lower(), cat.lower(), status.lower(), member.lower()
        flagged = p.get("flagged", "") == "1"
        dfrom, dto = p.get("from", "").strip(), p.get("to", "").strip()

        def keep(r):
            if q:
                blob = " ".join([r["name"], r["title"], r["file_number"], r["staff_summary"],
                                r["fiscal_impact"], r["sponsors"]]).lower()
                if q not in blob:
                    return False
            if min_amt is not None and (r["amount"] or 0) < min_amt:
                return False
            if body and body not in r["bodies"].lower():
                return False
            if cat and cat not in r["category"].lower():
                return False
            if status and status not in r["status"].lower():
                return False
            if member and member not in r["sponsors"].lower():
                return False
            if flagged and not r["n_flags"]:
                return False
            if dfrom and r["last_date"] < dfrom:
                return False
            if dto and r["last_date"] and r["last_date"] > dto:
                return False
            return True

        out = [r for r in rows if keep(r)]
        sort = p.get("sort", "date")
        keyfn = {
            "name": lambda r: r["name"].lower(),
            "amount": lambda r: r["amount"] or 0,
            "date": lambda r: r["last_date"] or "0000",
            "flags": lambda r: r["n_flags"],
        }.get(sort, lambda r: r["last_date"] or "0000")
        reverse = p.get("dir", "desc" if sort in ("amount", "date", "flags") else "asc") == "desc"
        out.sort(key=keyfn, reverse=reverse)
        return out

    def new_flags(self):
        seen = set(self.state.get("seen_flags", []))
        return [f for f in self.rf["flags"] if f.key not in seen]

    def money_this_month(self):
        ym = self.site.today[:7]
        s = self.site
        out = []
        for iid, a in s.approved.items():
            if a["date"] and a["date"][:7] == ym:
                it = s.items.get(iid)
                if it:
                    out.append((it["amount"] or 0, it["name"], a["date"], iid))
        out.sort(key=lambda x: -x[0])
        return out

    def top_payees(self, n=10):
        return self.site.q("""SELECT vendor, SUM(amount) AS t, COUNT(*) AS n FROM payments
                              WHERE vendor IS NOT NULL AND vendor != ''
                              GROUP BY vendor ORDER BY t DESC LIMIT ?""", n)

    def upcoming(self, n=6):
        today = self.site.today
        ms = [m for m in self.site.meetings.values() if m["date"] and m["date"] >= today]
        ms.sort(key=lambda m: m["date"])
        return ms[:n]

    def watch_hits(self):
        out = []
        for kw in self.state.get("watch", []):
            k = kw.lower()
            hits = [r for r in self.item_rows()
                    if k in (r["name"] + " " + r["title"] + " " + r["staff_summary"]
                             + " " + r["fiscal_impact"]).lower()]
            hits.sort(key=lambda r: -(r["amount"] or 0))
            out.append((kw, hits))
        return out

    def digest(self):
        """Plain-text summary of what has happened since the last check."""
        s = self.site
        since = (self.state.get("last_check") or "")[:10]
        lines = ["LSE City Hall Tracker - what is happening", "=" * 50,
                 f"Data: {s.year} records, updated {s.updated}"]
        if since:
            lines.append(f"Period: since {since} (last check)")
        else:
            lines.append("Period: no baseline yet. Open the dashboard and press 'Mark as checked'.")
        lines.append("")

        def section(title, rows):
            lines.append(title)
            if not rows:
                lines.append("  (none)")
            lines.extend("  " + r for r in rows)
            lines.append("")

        if since:
            new_meetings = sorted((m for m in s.meetings.values() if m["date"] and m["date"] >= since),
                                  key=lambda m: m["date"])
            section("NEW MEETINGS", [
                f"{m['date']} {m['body']} - {m['agenda_status'] or m['minutes_status'] or ''}"
                for m in new_meetings])
            new_actions = [a for a in s.council if a["date"] and a["date"] >= since]
            appr = [a for a in new_actions if a["action"] in APPROVING and a["result"] != "Fail"]
            section("COUNCIL ACTIONS (new)", [
                f"{a['date']} {a['action']} / {a['result']} - {s.items[a['item_id']]['name']}"
                for a in sorted(new_actions, key=lambda a: a["date"])[:20]])
            section("MONEY APPROVED (new)", [
                f"{money(s.items[a['item_id']]['amount'])} {s.items[a['item_id']]['name']} ({a['date']})"
                for a in sorted(appr, key=lambda a: -(s.items[a['item_id']]['amount'] or 0))])
            section("NEW FLAGS", [
                f"[{f.rule}] {f.headline}" for f in self.new_flags()])
            new_posts = s.q("""SELECT source, title, published_at, url FROM external_posts
                               WHERE published_at >= ? ORDER BY published_at DESC LIMIT 20""", since)
            section("NEW ANNOUNCEMENTS", [
                f"{p['published_at']} ({p['source']}) {p['title']}" for p in new_posts])

        rule_short = {r["id"]: r["short"] for r in self.rf["rules"]}
        section("FLAGS BY RULE (all time)", [
            f"{n:3d}  {rule_short.get(r, r)}" for r, n in sorted(
                Counter(f.rule for f in self.rf["flags"]).items(), key=lambda kv: -kv[1])])
        section("MONEY APPROVED THIS MONTH", [
            f"{money(amt)} {name} ({d})" for amt, name, d, _ in self.money_this_month()[:10]])
        section("TOP PAYEES YEAR TO DATE", [
            f"{money(p['t'])}  {p['vendor']} ({p['n']} lines)" for p in self.top_payees()])
        for kw, hits in self.watch_hits():
            section(f"WATCH: {kw.upper()} ({len(hits)} items)", [
                f"{money(r['amount'])} {r['name']} ({r['last_date']})" for r in hits[:5]])
        return "\n".join(lines)

    # ------------------------------------------------------------- pages
    def page(self, title, body, current=""):
        nav = "".join(f'<a href="/{h}"{" style=font-weight:700" if h == current else ""}>{t}</a>'
                      for h, t in [("", "Dashboard"), ("items", "Items"), ("flags", "Flags"),
                                   ("digest", "Digest"), ("api/items", "JSON")])
        return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{esc(title)} | LSE Console</title><style>{CSS}</style></head><body>
<header><div class="wrap"><a class="brand" href="/">LSE Console <small>{esc(self.site.year)} - local screening</small></a>
<nav>{nav}</nav></div></header>
<main class="wrap">{body}</main>
<footer class="wrap muted">Data: {esc(self.site.updated)} - db {esc(os.path.basename(self.db_path))} - flags: {len(self.rf['flags'])}</footer>
</body></html>"""

    def dashboard(self):
        s, rf_ = self.site, self.rf
        total_flags = len(rf_["flags"])
        new = self.new_flags()
        by_rule = Counter(f.rule for f in rf_["flags"])
        rule_short = {r["id"]: r["short"] for r in rf_["rules"]}
        month_money = self.money_this_month()
        month_total = sum(x[0] for x in month_money)
        latest = sorted((m for m in s.meetings.values() if m["date"]), key=lambda m: m["date"])[-1] if s.meetings else None
        up = self.upcoming()
        payees = self.top_payees(8)
        watch = self.watch_hits()
        since = (self.state.get("last_check") or "")[:10]

        model_card = ("ON - " + esc(ollama.MODEL)) if self.model_up else "OFF"
        cards = f"""
<div class="grid">
 <div class="card"><b>{esc(s.year)}</b><span>records, updated {esc(s.updated)}</span></div>
 <div class="card"><b>{total_flags}</b><span>flags on record <a href="/flags">view</a></span></div>
 <div class="card"><b>{len(new)}</b><span>new flags since {esc(since) or 'first check'} <a href="/check">mark checked</a></span></div>
 <div class="card"><b>{money(month_total)}</b><span>approved this month ({len(month_money)} items)</span></div>
 <div class="card"><b>{model_card}</b><span>local model (Ollama) - summaries stay on this machine</span></div>
</div>"""

        latest_html = ""
        if latest:
            acts = s.by_meeting.get(latest["id"], [])
            latest_html = f"""<h2>Latest meeting</h2><div class="card">
<p><b>{esc(latest['date'])} {esc(latest['body'])}</b> - {esc(latest['agenda_status'] or '')} {esc(latest['minutes_status'] or '')}</p>
<p class="muted">{len(acts)} agenda actions recorded in this database. {esc(latest['location'] or '')}</p>
<p><a href="{esc(latest['source_url'] or '#')}" rel="noopener">Source on Legistar</a></p></div>"""

        up_html = ""
        if up:
            up_html = "<h2>Upcoming meetings</h2><div class='card'><ul class='plain'>" + "".join(
                f"<li>{esc(m['date'])} {esc(m['body'])} - {esc(m['agenda_status'] or 'agenda')}"
                f" <span class='muted'>({len(s.by_meeting.get(m['id'], []))} actions in db)</span></li>"
                for m in up) + "</ul></div>"

        flags_html = ""
        if new:
            flags_html = "<h2>New flags since last check</h2>" + "".join(
                f"<div class='flag'><b>{esc(f.headline)}</b> <span class='tag warn'>{esc(f.rule)}</span><br>"
                f"<span class='muted'>Flag ID: {esc(f.key)}</span></div>" for f in new[:12])
        elif since:
            flags_html = "<h2>New flags since last check</h2><div class='card muted'>None.</div>"

        month_html = ""
        if month_money:
            month_html = "<h2>Money approved this month</h2><table><tr><th>Amount</th><th>Item</th><th>Date</th></tr>" + "".join(
                f"<tr><td class='num'>{money(a)}</td><td><a href='/item/{i}'>{esc(n)}</a></td><td>{esc(d)}</td></tr>"
                for a, n, d, i in month_money[:10]) + "</table>"

        watch_html = ""
        if watch:
            watch_html = "<h2>Watch list</h2>" + "".join(
                f"<div class='card'><b>{esc(kw)} - {len(hits)} items</b>" +
                "<ul class='plain'>" + "".join(
                    f"<li>{money(r['amount'])} <a href='/item/{r['id']}'>{esc(r['name'])}</a> <span class='muted'>({r['last_date']})</span>"
                    f"{' <span class=tag>warn</span>' if r['n_flags'] else ''}</li>" for r in hits[:6]) +
                "</ul><p class='muted'><a href='/watch?remove=" + quote(kw) + "'>remove</a></p></div>"
                for kw, hits in watch)
        else:
            watch_html = ("<h2>Watch list</h2><div class='card muted'>Nothing watched yet. "
                          "<a href='/items'>Find an item</a> you care about, then add its keyword here: "
                          "<form class='inline' action='/watch' method='get'><input name='add' placeholder='e.g. plaza, cdw, sidewalk'>"
                          "<button class='primary' type='submit'>Add</button></form></div>")

        pay_html = ""
        if payees:
            pay_html = "<h2>Top payees year to date</h2><table><tr><th>Vendor</th><th>Year to date</th><th>Lines</th></tr>" + "".join(
                f"<tr><td>{esc(p['vendor'])}</td><td class='num'>{money(p['t'])}</td><td class='num'>{p['n']}</td></tr>"
                for p in payees) + "</table>"

        body = cards + latest_html + up_html + flags_html + month_html + watch_html + pay_html
        return self.page("Dashboard", body, "")

    def items_page(self, p):
        rows = self.filtered(p)
        bodies = sorted({b for r in self.item_rows() for b in r["bodies"].split("; ") if b})
        cats = sorted({r["category"] for r in self.item_rows() if r["category"]})
        sts = sorted({x for x in (r["status"] for r in self.item_rows()) if x})
        sort, d = p.get("sort", "date"), p.get("dir", "")

        def opt(v, label=None):
            return f"<option value='{esc(v)}'{' selected' if v == sort else ''}>{esc(label or v)}</option>"

        form = f"""<form class="inline" action="/items" method="get">
<input name="q" value="{esc(p.get('q',''))}" placeholder="Search name, title, summary, fiscal, sponsor...">
<input name="min" value="{esc(p.get('min',''))}" placeholder="Min $" style="width:90px">
<select name="body"><option value=''>Any body</option>{''.join(f"<option value='{esc(b)}'>" for b in bodies)}</select>
<select name="category"><option value=''>Any category</option>{''.join(f"<option value='{esc(c)}'>" for c in cats)}</select>
<select name="status"><option value=''>Any status</option>{''.join(f"<option value='{esc(x)}'>" for x in sts)}</select>
<input name="member" value="{esc(p.get('member',''))}" placeholder="Member (sponsor)" style="width:130px">
<input type="checkbox" name="flagged" value="1"{' checked' if p.get('flagged')=='1' else ''}> flagged only
<input name="from" value="{esc(p.get('from',''))}" placeholder="From date" style="width:110px">
<input name="to" value="{esc(p.get('to',''))}" placeholder="To date" style="width:110px">
<select name="sort">{opt('date')}{opt('name')}{opt('amount')}{opt('flags')}</select>
<select name="dir"><option value=''>default</option><option value='asc'{' selected' if d=='asc' else ''}>asc</option><option value='desc'{' selected' if d=='desc' else ''}>desc</option></select>
<button class="primary" type="submit">Filter</button>
<a href="/items" style="margin-left:8px">reset</a>
</form>"""

        trs = "".join(
            f"""<tr><td><a href="/item/{r['id']}">{esc(r['name'][:90])}</a><br>
            <span class="muted">{esc(r['file_number'])} {esc(r['status'])} {esc(r['category'])}</span></td>
            <td class="num">{money(r['amount'])}</td>
            <td>{esc(r['last_date'])}<br><span class="muted">{esc(r['last_action'])} / {esc(r['last_result'])}</span></td>
            <td class="num">{r['n_flags']}{' <span class=tag>warn</span>' if r['n_flags'] else ''}</td>
            <td class="muted">{esc(r['sponsors'][:60])}</td></tr>""" for r in rows[:400])
        table = f"""<table><tr><th>Item</th><th class="num">Amount</th><th>Last action</th>
<th class="num">Flags</th><th>Sponsor</th></tr>{trs}</table>
<p class="muted">{len(rows)} items match{' (showing first 400)' if len(rows) > 400 else ''}.</p>"""
        return self.page("Items", f"<h1>Items</h1>{form}{table}", "items")

    def item_page(self, iid):
        s = self.site
        it = s.items.get(iid)
        if not it:
            return self.page("Not found", "<h1>Item not found</h1>", "items")
        acts = s.by_item.get(iid, [])
        flags = self.rf["by_item"].get(iid, [])
        docs = s.docs.get(iid, [])
        sponsors = s.sponsors.get(iid, [])
        approved = s.approved.get(iid)

        head = f"""<h1>{esc(it['name'])}</h1>
<p class="muted">{esc(it['file_number'])} - {esc(it['status'] or '')} - {esc(it['category'] or '')} - {esc(it['type'] or '')}</p>
{f'<p>Amount: <b>{money(it["amount"])}</b> <span class="muted">({esc(it["amount_source"])})</span></p>' if it['amount'] else ''}
{f'<p class="muted">Approved by council {esc(approved["date"])} ({esc(approved["action"])})</p>' if approved else ''}
{'<p><a href="' + esc(it["source_url"]) + '" rel="noopener">Source on Legistar</a></p>' if it['source_url'] else ''}"""

        flags_html = ""
        if flags:
            flags_html = "<h2>Flags on this item</h2>" + "".join(
                f"""<div class="flag"><b>{esc(f.headline)}</b> <span class="tag warn">{esc(f.rule)}</span>
<ul class="plain">{''.join(f'<li>{esc(x)}</li>' for x in f.facts)}</ul>
<p class="muted">{' - '.join(f'<a href="{esc(u)}" rel="noopener">{esc(t)}</a>' for t, u in f.links)}</p>
<p class="small muted">Flag ID: {esc(f.key)}</p></div>""" for f in flags)

        acts_html = ""
        if acts:
            acts_html = "<h2>Actions and votes</h2>" + "".join(
                f"""<div class="card"><p><b>{esc(a['date'])} {esc(a['body'])}</b> - {esc(a['action'])} / {esc(a['result'])}</p>
<p class="muted">{esc(a['action_text'] or '')}</p>
{'<p>Mover: ' + esc(a['mover']) + ('; Seconder: ' + esc(a['seconder']) if a['seconder'] else '') + '</p>' if a['mover'] else ''}
{f"<p>Roll call: {a['yes']} yes, {a['no']} no, {a['abstain']} abstain, {a['excused']} excused</p>" if a['has_roll_call'] else ('<p>Voice or consent vote - no individual votes recorded</p>' if a['consent'] else '')}
{'<ul class="plain">' + ''.join(f"<li>{esc(v['person'])}: {esc(v['vote'])}</li>" for v in s.votes.get(a['history_id'], [])) + '</ul>' if s.votes.get(a['history_id']) else ''}
{'<p class="muted">Minutes: ' + esc(a['minutes_note']) + '</p>' if a['minutes_note'] else ''}
{'<p><a href="' + esc(a['source_url']) + '" rel="noopener">Source</a></p>' if a['source_url'] else ''}</div>"""
                for a in acts)

        docs_html = ""
        if docs:
            docs_html = "<h2>Documents</h2><ul class='plain'>" + "".join(
                f'<li><a href="{esc(d["url"])}" rel="noopener">{esc(d["name"])}</a> <span class="muted">({esc(d["kind"])})</span></li>'
                for d in docs) + "</ul>"

        model_html = ""
        if ollama and self.model_up:
            btns = []
            if not it["plain_summary"]:
                btns.append(f"<a href='/summarize/{iid}'><button class='primary' type='button'>Generate plain summary</button></a>")
            if it["staff_summary"] or it["fiscal_impact"]:
                btns.append(f"<a href='/extract/{iid}'><button type='button'>Extract dollar figures</button></a>")
                btns.append(f"<a href='/bidding/{iid}'><button type='button'>Scan for bidding language</button></a>")
            if btns:
                model_html = ("<h2>Local model</h2><div class='card'>"
                              f"<p class='muted'>Ollama is running ({esc(ollama.MODEL)}). "
                              "Output is model-generated - always check the word-for-word text below.</p>"
                              + " ".join(btns) + "</div>")

        text_html = model_html
        if it["staff_summary"] or it["fiscal_impact"] or it["plain_summary"]:
            text_html += ("<h2>Staff report text (word for word)</h2><div class='card'>" +
                          (f"<h3>Summary</h3><p>{esc(it['staff_summary'])}</p>" if it["staff_summary"] else "") +
                          (f"<h3>Fiscal impact</h3><p>{esc(it['fiscal_impact'])}</p>" if it["fiscal_impact"] else "") +
                          (f"<h3>Plain summary <span class='muted'>(model: {esc(it['summary_model'])})</span></h3><p>{esc(it['plain_summary'])}</p>"
                           if it["plain_summary"] else "") + "</div>")
        else:
            text_html += ("<h2>Staff report text (word for word)</h2><div class='card'>"
                          "<p class='muted'>No staff report text was captured for this item.</p></div>")

        body = head + flags_html + acts_html + docs_html + text_html + \
            (f"<p class='muted'>Sponsors: {esc('; '.join(sorted({x['person'] for x in sponsors})))}</p>" if sponsors else "")
        return self.page(it["name"], body, "items")

    def flags_page(self):
        rf_ = self.rf
        by_rule = defaultdict(list)
        for f in rf_["flags"]:
            by_rule[f.rule].append(f)
        rule_meta = {r["id"]: r for r in rf_["rules"]}
        parts = ["<h1>Review flags</h1><p class='muted'>Every record that meets a published test, grouped by rule. "
                 "A flag is a place to look, not a finding.</p>"]
        for r in rf_["rules"]:
            fl = by_rule.get(r["id"], [])
            parts.append(f"<h2 id='r-{esc(r['id'])}'>{esc(r['title'])} <span class='muted'>({len(fl)})</span></h2>")
            parts.append(f"<p class='muted'>Checks: {esc(r['checks'])} Threshold: {esc(r['threshold'])}</p>")
            for f in fl:
                parts.append(f"""<div class="flag"><b>{esc(f.headline)}</b>
<ul class="plain">{''.join(f'<li>{esc(x)}</li>' for x in f.facts)}</ul>
<p class="muted">{' - '.join(f'<a href="{esc(u)}" rel="noopener">{esc(t)}</a>' for t, u in f.links)}</p>
{f"<p><a href='/item/{f.item_id}'>Item page</a></p>" if f.item_id else ''}
<p class="small muted">Flag ID: {esc(f.key)}</p></div>""")
        return self.page("Flags", "".join(parts), "flags")

    # ------------------------------------------------------------- api / misc
    def api_items(self, p):
        rows = self.filtered(p)
        return {"count": len(rows), "items": [
            {k: r[k] for k in ("id", "file_number", "name", "status", "category", "amount",
                               "last_date", "last_action", "last_result", "n_flags", "flag_rules",
                               "sponsors", "source_url")}
            for r in rows]}

    def api_flags(self):
        return {"count": len(self.rf["flags"]), "flags": [
            {"rule": f.rule, "key": f.key, "headline": f.headline, "facts": f.facts,
             "links": f.links, "item_id": f.item_id, "amount": f.amount}
            for f in self.rf["flags"]]}

    def api_digest(self):
        return {"since": (self.state.get("last_check") or "")[:10],
                "new_flags": len(self.new_flags()),
                "digest": self.digest().splitlines()}

    def summarize_item(self, iid):
        """Generate a plain-English summary with Ollama and store it with provenance."""
        it = self.site.items.get(iid)
        if not it or not ollama or not self.model_up:
            return None
        res = ollama.summarize(dict(it))
        if not res:
            return None
        text, model = res
        con = sqlite3.connect(self.db_path)
        con.execute("UPDATE items SET plain_summary=?, summary_model=?, summary_prompt_version=? WHERE id=?",
                    (text, model, "v1", iid))
        con.commit()
        con.close()
        self.reload()
        return text, model

    def extract_item(self, iid):
        it = self.site.items.get(iid)
        if not it or not ollama or not self.model_up:
            return None
        blob = "\n".join(x for x in (it["staff_summary"], it["fiscal_impact"]) if x)
        return ollama.extract_amounts(blob)

    def bidding_item(self, iid):
        it = self.site.items.get(iid)
        if not it or not ollama or not self.model_up:
            return None
        blob = "\n".join(x for x in (it["staff_summary"], it["fiscal_impact"]) if x)
        return ollama.scan_bidding(blob)

    def item_dict(self, iid):
        it = self.site.items.get(iid)
        return dict(it) if it else None

    def mark_checked(self):
        self.state["last_check"] = now_iso()
        self.state["seen_flags"] = [f.key for f in self.rf["flags"]]
        save_state(self.state_path, self.state)
        return self.dashboard()

    def watch_page(self, p):
        for kw in p.get("add", []):
            kw = kw.strip()
            if kw and kw.lower() not in [w.lower() for w in self.state["watch"]]:
                self.state["watch"].append(kw)
        for kw in p.get("remove", []):
            self.state["watch"] = [w for w in self.state["watch"] if w.lower() != kw.strip().lower()]
        save_state(self.state_path, self.state)
        watch = self.watch_hits()
        cards = []
        for kw, hits in watch:
            lis = "".join(
                f"<li>{money(r['amount'])} <a href='/item/{r['id']}'>{esc(r['name'])}</a></li>"
                for r in hits[:10])
            cards.append(
                f"<div class='card'><b>{esc(kw)} - {len(hits)} items</b><ul class='plain'>{lis}</ul>"
                f"<p><a href='/watch?remove={quote(kw)}'>remove</a></p></div>")
        form = ("<form class='inline' action='/watch' method='get'>"
                "<input name='add' placeholder='keyword'>"
                "<button class='primary' type='submit'>Add</button></form>")
        body = "<h1>Watch list</h1>" + "".join(cards) + form
        return self.page("Watch", body, "")


class Handler(BaseHTTPRequestHandler):
    app = None

    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="text/html; charset=utf-8"):
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        u = urlparse(self.path)
        p = {k: v[0] if len(v) == 1 else v for k, v in parse_qs(u.query).items()}
        a = self.app
        try:
            if u.path == "/":
                self._send(200, a.dashboard())
            elif u.path == "/items":
                self._send(200, a.items_page(p))
            elif u.path.startswith("/item/"):
                self._send(200, a.item_page(u.path.split("/")[-1]))
            elif u.path == "/flags":
                self._send(200, a.flags_page())
            elif u.path == "/digest":
                self._send(200, f"<!doctype html><html><head><meta charset='utf-8'><title>Digest</title>"
                            f"<style>{CSS}</style></head><body><main class='wrap'><h1>Digest</h1>"
                            f"<pre>{esc(a.digest())}</pre></main></body></html>", "")
            elif u.path == "/check":
                self._send(200, a.mark_checked())
            elif u.path == "/watch":
                self._send(200, a.watch_page(p))
            elif u.path == "/api/items":
                self._send(200, json.dumps(a.api_items(p), indent=1), "application/json")
            elif u.path == "/api/flags":
                self._send(200, json.dumps(a.api_flags(), indent=1), "application/json")
            elif u.path == "/api/digest":
                self._send(200, json.dumps(a.api_digest(), indent=1), "application/json")
            elif u.path.startswith("/summarize/"):
                iid = u.path.split("/")[-1]
                res = a.summarize_item(iid)
                if res:
                    self.send_response(302)
                    self.send_header("Location", f"/item/{iid}")
                    self.end_headers()
                else:
                    self._send(200, a.page("Summary", "<h1>Summary</h1><div class='card'>"
                                           "Could not generate a summary. Is Ollama running? "
                                           "<a href='/item/" + iid + "'>Back to item</a></div>"))
            elif u.path.startswith("/extract/"):
                self._send(200, json.dumps(a.extract_item(u.path.split("/")[-1]), indent=1),
                           "application/json")
            elif u.path.startswith("/bidding/"):
                self._send(200, json.dumps(a.bidding_item(u.path.split("/")[-1]), indent=1),
                           "application/json")
            elif u.path == "/reload":
                a.reload()
                self._send(200, a.dashboard())
            else:
                self._send(404, "<h1>Not found</h1>")
        except Exception as e:
            self._send(500, f"<h1>Error</h1><pre>{esc(repr(e))}</pre>")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--db", default=os.path.join(ROOT, "data", "council.sqlite"))
    ap.add_argument("--port", type=int, default=8787)
    ap.add_argument("--host", default="127.0.0.1")
    args = ap.parse_args()
    if not os.path.exists(args.db):
        sys.exit(f"Database not found: {args.db}\nRun ./run.sh (or python3 collector/collect.py) first.")
    try:
        app = App(args.db)
    except KeyError as e:
        sys.exit(f"Database is missing the 'meta' key {e}. Is this a tracker database?")
    Handler.app = app
    print(f"LSE Console: {args.db}")
    print(f"  flags: {len(app.rf['flags'])}   items: {len(app.site.items)}")
    print(f"  open http://{args.host}:{args.port}")
    ThreadingHTTPServer((args.host, args.port), Handler).serve_forever()


if __name__ == "main":
    main()
