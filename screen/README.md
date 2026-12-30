# Local screening console

A single-file, standard-library-only web app for sorting, screening and digesting
the council record in the same SQLite database the public site uses. It runs the
same review flags as the website, adds a live item table with filters, a plain-text
"what has happened since I last looked" digest, a watch list, and JSON APIs.

Nothing leaves the machine. Optional local-model enrichment (Ollama) is plugged in
when it is running.

## Run it

    python3 screen/app.py
    python3 screen/app.py --db data/council-2026.sqlite --port 9000

Then open http://localhost:8799 (default port 8799).

No Python packages are needed. If you have Ollama running, set which model to use:

    OLLAMA_MODEL=qwen2.5:14b python3 screen/app.py

## Pages

- `/` **Dashboard** - what is happening: latest meeting, upcoming agenda, new flags
  since the last check, money approved this month, top payees year to date, watch
  list hits, and whether the local model is up.
- `/items` **Items** - every agenda item, sortable (name / amount / date / flag
  count) and filterable (keyword, minimum dollar, body, category, status, member,
  flagged-only, date range).
- `/item/<id>` **One item** - the word-for-word staff summary and fiscal impact,
  every action with roll-call votes, documents, sponsors, and every flag that
  fired on it. If a local model is up and no summary exists yet, a button generates
  one (saved with the model name for provenance).
- `/flags` **Flags** - every review flag grouped by rule, with the facts and source
  links.
- `/digest` **Digest** - plain text of what has changed since the last check: new
  meetings, new actions, new flags, new announcements, watch-list hits.
- `/check` - mark *now* as checked; sets the baseline the digest diffs against.
- `/watch?add=plaza&remove=cdw` - manage watch keywords (case-insensitive substring
  match across name, title, summary and fiscal text).

## JSON APIs

- `/api/items` - same filters as `/items`; returns `{count, items: [...]}`.
- `/api/flags` - `{count, flags: [...]}`.
- `/api/digest` - the digest as structured JSON.

## The local model (optional)

`screen/ollama.py` talks to Ollama (default `http://127.0.0.1:11434`). It is purely
additive: the deterministic engine works with or without it. When Ollama is up it can:

- **Summarize** an item in plain English from its word-for-word staff text
  (stored in `items.plain_summary` / `summary_model` - the same columns the public
  site shows, so provenance is kept).
- **Extract dollar figures** from the fiscal-impact text.
- **Scan full staff-report text** for sole-source / non-competitive bidding
  language that the keyword rules might miss.

Configure with `OLLAMA_HOST` and `OLLAMA_MODEL`. If Ollama is down or a call fails,
the functions return `None` and the console falls back to the word-for-word text -
never a hard error.

## State

The baseline (last check), the set of already-seen flags, and the watch list are kept
in `console_state-<db name>.json` next to the database. It is local-only and never
published with the site.

## Docker (optional)

For packaging or handing to someone else, a `Dockerfile` is provided at the repo
root. For single-machine use, running `python3 screen/app.py` directly is simpler.
