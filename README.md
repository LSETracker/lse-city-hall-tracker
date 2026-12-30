# LSE City Hall Tracker

A plain-English, static website showing what the La Crosse Mayor and Common Council
are doing with tax dollars. Counts and dollars only; every figure links to its source
on the city's Legistar site.

## Run it

Needs Python 3.9 or newer and the `pdftotext` program (package `poppler-utils`;
on a Mac, `brew install poppler`). No Python packages to install.

    ./run.sh                 # collect, test, build
    python3 -m http.server -d site 8000    # then open http://localhost:8000

Steps on their own:

    python3 collector/collect.py --year 2026    # writes data/council.sqlite
    python3 collector/packets.py                # reads staff reports and bill lists (PDFs)
    python3 -m unittest discover tests          # pilot facts as tests
    python3 site_builder/build.py               # writes site/

## Local screening console

A local web app to sort, screen and digest what is happening - separate from the
published site. It reads the same SQLite database, runs the same review flags, and
keeps its own baseline and watch list in `data/` (never published).

    python3 screen/app.py                          # open http://127.0.0.1:8000
    python3 screen/app.py --db data/council-2025.sqlite --port 9000

Pages: `/` (what is happening), `/items` (sortable, filterable), `/item/<id>`
(actions, votes, documents, flags), `/flags`, `/digest` (plain text), `/watch`,
and JSON at `/api/items`, `/api/flags`, `/api/digest`. Press "Mark as checked" on
the dashboard to set the digest baseline. See `screen/README.md`.

Optionally, install [Ollama](https://ollama.com) to add local-model summaries and
dollar-figure extraction (nothing leaves the machine; the app works without it):

    ollama pull qwen4:latest

## How it works

- **Data source.** The Legistar Web API works for La Crosse under the client name
  `cityoflacrosse` (`https://webapi.legistar.com/v1/cityoflacrosse/`). The name
  `lacrosse` returns an error. No HTML scraping is needed.
- **Collector** (`collector/collect.py`). Fetches meetings, agenda items, votes, roll
  calls, item histories, sponsors and office records, four requests at a time. Every
  raw response is cached in `data/cache/`. Meetings older than `--refresh-days` with
  final minutes are read from the cache; newer ones are refetched.
- **Packet reader** (`collector/packets.py`). Downloads staff report PDFs and stores
  their "Summary/Purpose" and "Fiscal Impact" text word for word. Reads the monthly
  "Bills and Estimates" PDFs into `payments` (department, vendor, amount), `pcard`
  (purchasing-card purchases) and `estimates` (contract progress payments). Every
  parsed document is added up and compared with its printed total in `packet_checks`.
- **Budget reader** (`collector/budget.py`). Reads the operating budget and revenue
  summary tables from the budget document attached to the year's Budget item, and
  checks that the rows add up to the printed totals.
- **External sources** (`collector/external.py`). Headline links from the city News,
  Police News and Fire pages, La Crosse items from the WXOW RSS feed (headlines
  only), and hand-copied posts from `facebook_import.json` (copy
  `facebook_import.example.json`; Facebook has no public API for these pages).
  Rows go to `external_posts`, each with its source URL. The city site often
  returns 403 to automated requests, so a blocked source is recorded in
  `external_meta` and the build continues. The headlines are shown on the
  Announcements page, and two cross-source review flags compare them with council
  votes (announcement with no matching record; large decision with no announcement).
- **Two years.** `run.sh` builds the current year at `site/` and the previous year as
  an archive at `site/<year>/`, each from its own database (`COUNCIL_DB`, `SITE_OUT`).
  A bills document that does not add up to its printed total is left off the payments
  page and named there.
- **Database** (`data/council.sqlite`). Tables: `meetings`, `items`, `actions`,
  `votes`, `attendance`, `people`, `sponsors`, `documents`, `meta`. Actions are keyed
  on Legistar's history row ID, so two motions on one item in one night stay separate.
- **Site** (`site_builder/build.py`). Writes static HTML to `site/`.
- **Nightly job** (`.github/workflows/nightly.yml`). Rebuilds and publishes to GitHub
  Pages once the project is pushed to a GitHub repository.

## Issues

`issues.json` lists the "follow an issue" pages. Each entry has a title, a one-line
description and a `match` pattern searched in item names and official titles. Add an
entry to add an issue; the pattern is printed on the issue's page.

## Corrections log

To record a correction, add an entry to `corrections.json` at the repo root:
`[{"date": "2026-11-20", "text": "What changed and why."}]`. It appears on the About page.

## Not built yet

1. Budget detail below the department level, and the capital budget. Staff-report
   fiscal impact text is shown but its figures are not added into totals.
2. Site-written plain-English summaries (the city staff summary is shown where a
   staff report exists). The `items` table has `plain_summary`, `summary_model`
   and `summary_prompt_version` columns, and the site shows a summary next to the
   official title whenever one is present.
3. 2025 data and meetings of the Board of Estimates and Board of Public Works
   (`--year 2025`, `--bodies 138 139 195 186` already work in the collector; the site
   builds one year at a time).

## Review flags

`site_builder/review_flags.py` runs seven published record checks on every build and the site
shows them on `flags.html`: contracts paid past their amount plus contingency, identical payment
lines, large purchasing-card charges, sole-source or waived-bid wording, large items approved with
no recorded vote, large items with thin paperwork, and abstentions. It also writes a payee
concentration table and a "records check" list of places where the PDF reading may be wrong.

- A flag attaches to a record, not to a person's character. Item pages show a "Flagged for review"
  box. Member pages list flagged items where the record names that person as sponsor, mover,
  seconder or abstaining member, with the number of items checked as the denominator.
- Thresholds live in `CONFIG` at the top of `review_flags.py`. They were chosen by this project,
  are not city rules, and are printed on the page. Change one there and the page updates.
- Rules with no results are still listed. Each rule prints what it checks, why auditors look at it,
  and the ordinary reasons it can happen.
- **Right of reply.** Add `flag_responses.json` at the repo root to post a reply word for word next
  to a flag: `{"<Flag ID>": {"from": "Name or office", "date": "2026-11-20", "text": "..."}}`. The Flag ID is
  printed at the bottom of each flag card.
- Tests: `tests/test_flags.py` uses a made-up database (`tests/fixture.py`) with a case that must be
  flagged and a near-miss that must not be for each rule. If it runs against the real database it
  also checks that every flag has facts and a source link and that Flag IDs are unique.
- The payee concentration table leaves out pass-through money by keyword (`PASS_VENDOR`,
  `PASS_DEPT`). The page lists the largest payments it left out so a wrong exclusion is visible.
