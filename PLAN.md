# The Plan: Using This System to Hold City Hall to Its Numbers

This document is the working plan for the LSE City Hall Tracker: what it proves,
how it is built, how to deploy it, and how to use it. It is written so that anyone
(with or without the author) can pick it up and continue.

## 1. The problem this solves

City spending is documented in public records, but the records are scattered
across meeting packets, PDF bill lists, budget documents and news pages, and no
one has time to cross-check them. The result is that spending happens without a
paper trail anyone can follow, and questions at public meetings are answered
with "that's how it's been done."

The tracker's job is to do the cross-checking continuously and publish what it
finds, so that every question a resident asks comes with the numbers already
attached.

## 2. What the system proves (and what it deliberately does not do)

The system shows **where the money goes and which records look like they need
an explanation**. It does not grade officials or declare "misuse." That verdict
belongs to the reader, the reporter, or the member at the podium. The design
reason: a grade is an opinion that can be dismissed; a fact chain that the city
fails to explain cannot.

Every figure on the site links to its source on the city's Legistar site. The
site says "counts and dollars only" on purpose.

## 3. The review flags

`site_builder/review_flags.py` runs nine published record checks on every build.
Each flag is a place to look, not a finding, and each rule prints what it checks,
why auditors look at it, and the ordinary innocent reasons it can happen.

1. **Contract overrun** — paid this year is more than the contract amount plus
   contingency, per the city's own monthly estimates sheets.
2. **Duplicate lines** — same payee, same amount, listed twice in one monthly
   list (credited-back pairs are skipped).
3. **Large card charge** — a single purchasing-card charge of $5,000 or more.
4. **Card merchant rollup** — year-to-date card total for one merchant at or
   above $50,000. Card statements truncate merchant names and append transaction
   codes ("CDW GOVT #AJ8TD2Q"), so charges are grouped by the first two words of
   the printed name. This turns hundreds of scattered charges into one total the
   city has to explain.
5. **Bidding language** — the city's own wording mentions sole source, waived
   bids or no competition; the matching words are quoted.
6. **Large item, no recorded vote** — a large amount approved by voice or
   consent vote, with no member-by-member record.
7. **Thin paperwork** — a large approved item with no staff report found, or a
   blank fiscal impact section.
8. **Abstentions** — every recorded abstention or recusal on a roll call.
9. **Announcement / record mismatches** — a city announcement about a council
   decision with no matching council item nearby, and a large approved item with
   no announcement in the following month.

Thresholds live in `CONFIG` at the top of `review_flags.py`. They are this
project's choices, not city rules, and they are printed on the page.

### The right of reply

When a flag is posted, the mayor or a council member can send a response, and it
is posted **word for word** next to the flag (`flag_responses.json`). If they
explain it, the public sees the explanation. If they don't, the silence sits
there next to the number. Either way, the record is complete. An accusation you
make about them can be dismissed; a question they fail to answer cannot.

## 4. Using the ammunition

The site loads the questions; the user fires them.

- **At a council meeting:** "The city paid $19,542 over the approved contract
  amount on the sidewalk project — what was the change order?" Every flag has a
  Flag ID and source links, so the question cites its own record.
- **In print:** an op-ed built from the flags page. The count ("212 records meet
  at least one check") is the accumulation that does the accusing — one
  over-budget contract might be a change order; five, plus duplicates, plus
  no-vote approvals, plus no announcements, is a pattern.
- **By request:** a FOIA request for the change orders behind the overruns, the
  invoices behind the duplicate lines, and the card policy behind the rollups.

Framing tip: lead with the verified facts. "This $4.2M contract was sole-sourced
despite the city's competitive-bid threshold, and the vendor's registered
address is in the mayor's district" is airtight. The taxpayer conclusion writes
itself from the facts.

## 5. The screening console (local app)

`screen/app.py` is a local web app for the workstation that holds the data.
It reads the same SQLite database the public site uses and runs the same
review flags, so what you see locally matches what is published. Standard
library only; nothing leaves the machine.

    python3 screen/app.py                 # http://localhost:8787
    python3 screen/app.py --port 9000 --db data/council-2025.sqlite

Pages:

- **Dashboard** (`/`) — what is happening: the latest meeting, money approved
  this month, flags by rule, **new flags since your last check**, upcoming
  agenda items, year-to-date top payees, and watch-list hits.
- **Items** (`/items`) — the full item list, sortable by amount, date, name or
  flag count; filterable by keyword, amount range, body, category, status,
  member, date range, and flagged-only.
- **Item detail** (`/item/<id>`) — official title, amounts, every action with
  roll-call votes, sponsors and movers, staff summary and fiscal impact word
  for word, documents, and all flags on the item.
- **Flags** (`/flags`) — every flag grouped by rule, with facts and source links.
- **Digest** (`/digest`) — a plain-text summary of what has happened since the
  last check: new meetings, approvals, dollars, flags, and announcements.
- **JSON** (`/api/items`, `/api/flags`, `/api/digest`) — the same data for
  scripting, e.g. feeding a weekly email.
- **Watch list** (`/watch?add=plaza&remove=cdw`) — keywords you care about;
  the dashboard shows every matching item, amount and flag.

State (new-since-last-check, watch list) is kept in `data/console_state.json`
and never published.

## 6. Deploying to GitHub

The repo is ready to publish: `run.sh` does collect → test → build, and
`.github/workflows/nightly.yml` rebuilds and publishes to GitHub Pages on every
push to `main`, plus nightly at ~3:30 AM La Crosse time.

**Option A — transfer the existing repo** (keeps full history):
`lsetracker/lse-city-hall-tracker` → Settings → General → Transfer ownership →
your account. The URL becomes `https://<you>.github.io/lse-city-hall-tracker/`.

**Option B — push to a new repo on your account** (keep `lsetracker` as backup):

    gh repo create <you>/lse-city-hall-tracker --public --source . --push

Then on the new repo: Settings → Pages → Build and deployment → Source:
**GitHub Actions** → Save. Push any commit or run the "Nightly rebuild" workflow
manually to force the first build. The new repo starts with an empty Legistar
cache, so the first build re-downloads everything from scratch — expected.

Before pushing, check:

1. Copy any local-only files into the repo: a real `facebook_import.json`,
   `corrections.json`, or `flag_responses.json`.
2. `site_builder/build.py` has `CORRECTIONS_EMAIL = "lsetracker@yahoo.com"`
   (and `tests/test_public.py` asserts it). Update both if the corrections
   address changes.
3. Nothing else is account-specific: the Legistar API uses the client name
   `cityoflacrosse`, not your GitHub identity.

Day-to-day loop: `./run.sh` → preview with `python3 -m http.server -d site 8000`
→ `git add -A && git commit && git push` → live within minutes.

## 7. Roadmap: what is not built yet

**Data completeness.**
- 2025 and the other committees (Board of Estimates, Board of Public Works).
  The collector already accepts `--year 2025 --bodies 138 139 195 186`; the
  site builds one year at a time.
- The capital budget and budget detail below the department level.
- Fiscal-impact figures: staff-report fiscal text is shown word for word, but
  its numbers are not yet added into totals.

**Local AI (Ollama, runs on this Studio, nothing leaves the machine).**
- Plain-English summaries for items that have no staff report (the `items`
  table already has `plain_summary`, `summary_model`, `summary_prompt_version`
  columns for this).
- Number extraction from fiscal-impact text so the totals are checkable.
- A bidding-language scan of full staff reports, not just titles and summaries.

**Cross-year analysis.**
- Cumulative contract payments across years (a $2M contract paid over three
  years can overrun without any single year showing it).
- Announced cost vs. actual cost: match announcement wording ("the $4.2M
  plaza") against the payments that follow, so a project that quietly doubles
  is visible.
- Year-over-year growth by budget line.

**Search and archives.**
- Full-text search over item titles, staff summaries and minutes notes
  (SQLite FTS5 is in the standard library).
- OCR for scanned PDFs that `pdftotext` cannot read.

**Output.**
- A monthly digest email generated from `/api/digest`.
- Per-member spending scorecards from the member pages.

## 8. Testing conventions

- `tests/test_flags.py` builds a made-up database (`tests/fixture.py`) with one
  case that must be flagged and one near-miss that must not be, for every rule.
- If the real database exists, the same test file checks that every flag has
  facts and a source link and that Flag IDs are unique.
- `tests/test_public.py` checks the built site (corrections email, links, pages).
- New rules get a fixture case and a test before they ship.

## 9. Design principles

1. **Facts, not grades.** Counts and dollars, each with a source link. The
   verdict is the reader's.
2. **Every flag is checkable.** Facts, source links, and a Flag ID so a response
   can be pinned to it.
3. **The city gets the last word — on the record.** Responses are posted word
   for word; silence is also on the record.
4. **No Python packages.** Standard library only, so the nightly job and the
   local app run anywhere with Python 3.9+.
5. **Local first.** The screening console and any local AI run on the Studio
   against the local database; the public site is a static build of the same
   data.
