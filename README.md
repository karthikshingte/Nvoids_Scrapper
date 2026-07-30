# Nvoids_Scrapper

An end-to-end recruiter-outreach pipeline for contract job boards. It scrapes recent
job postings, extracts recruiter emails, deduplicates them against a running master
list, pushes new contacts to a Google Sheet, and lets Google Apps Script send a cold
email plus a two-day follow-up cadence — all driven from a Streamlit dashboard.

```
┌─────────────────┐     ┌───────────────────┐     ┌───────────────────┐
│  Job board      │────▶│  Scraper          │────▶│  nvoids_jobs.csv  │
│  search pages   │     │  (requests or     │     │  title, location, │
└─────────────────┘     │   headless Chrome)│     │  emails, url      │
                        └───────────────────┘     └─────────┬─────────┘
                                                            │
                        ┌──────────────────┐                ▼
                        │ master_tracker   │◀────┬──────────────────────┐
                        │ .csv (your       │     │  update_tracker.py   │
                        │  running list)   │────▶│  dedupe + profile    │
                        └──────────────────┘     │  filter + backup     │
                                 ▲               └──────────┬───────────┘
                                 │                          │
                       status sync (pull)                   ▼
                                 │              ┌───────────────────────────┐
                        ┌────────┴─────────┐    │ new_to_contact_<date>.csv │
                        │  sheet_sync.py   │◀───┴───────────────────────────┘
                        │  push / pull     │
                        └────────┬─────────┘
                                 │ HTTPS + token
                                 ▼
                     ┌────────────────────────────┐
                     │  Google Sheet              │
                     │  "Outreach Tracker"        │
                     │  + Apps Script (V7)        │
                     │  Day 1 send, Day 2-3 draft │
                     └────────────────────────────┘
```

---

## Table of contents

1. [What each file does](#1-what-each-file-does)
2. [Requirements](#2-requirements)
3. [Step-by-step setup](#3-step-by-step-setup)
4. [Configuration reference](#4-configuration-reference)
5. [Running the dashboard](#5-running-the-dashboard)
6. [Running from the command line](#6-running-from-the-command-line)
7. [Google Sheet + Apps Script setup](#7-google-sheet--apps-script-setup)
8. [The daily workflow](#8-the-daily-workflow)
9. [Data files this creates](#9-data-files-this-creates)
10. [Tests](#10-tests)
11. [Troubleshooting](#11-troubleshooting)
12. [Security notes](#12-security-notes)

---

## 1. What each file does

### Python

| File | Purpose |
|------|---------|
| `app.py` | Streamlit dashboard. Four tabs: scrape, dedupe, master tracker, analytics. Wraps every other script so you never need the terminal. |
| `nvoids_scraper.py` | Fast scraper using `requests` + BeautifulSoup. Parallel workers, seen-jobs cache, Cloudflare email de-obfuscation, W2-only filtering. The default engine. |
| `nvoids_scraper_browser.py` | Fallback scraper driving headless Chrome via Selenium. Slower, but survives the 403s that eventually hit the fast engine. |
| `update_tracker.py` | Deduplicates a fresh scrape against `master_tracker.csv` using an `email + job_title` key. Applies an on/off-profile role filter, backs up the master, and writes `new_to_contact_<date>.csv`. |
| `sheet_sync.py` | Pushes new contacts to the Google Sheet and pulls statuses back into the master CSV. Talks to the Apps Script webhook. |
| `check_config.py` | Preflight validator. Confirms `config.json` and `~/.nvoids/.env` have every key each script needs, and never prints secret values. |

### Google Apps Script (paste into the Sheet's script editor)

| File | Purpose |
|------|---------|
| `V7_fixed.gs` | **Current version.** Day 1 auto-sends the cold email with a role-matched resume attached; Days 2 and 3 create drafts you review. Randomized 3-8s send delays, Gmail quota handling, reply detection, activity log. |
| `V6.txt` | Previous version, kept for reference. Drafts-only — never sends anything automatically. Use this one if you want a human in the loop on every single email. |
| `sheet_webhook.gs` | Add as a second script file in the same project. Exposes `push` and `pull` actions over a token-protected web app so the Python side can sync. |

### Config and support

| File | Purpose |
|------|---------|
| `config.json` | Non-secret settings: search keywords, time window, worker count, skip phrases, file paths. Safe to commit. |
| `.env.example` | Template for the two secrets. Copy it outside the repo — see step 5. |
| `requirements.txt` | Python dependencies. |
| `.gitignore` | Keeps secrets, CSVs, caches, and generated documents out of git. |
| `tests/` | Pytest suite for `check_config.py` and `update_tracker.py`. |
| `COMPLETE_README.html` | Older long-form walkthrough, kept for reference. This file supersedes it. |

---

## 2. Requirements

- **Python 3.9 or newer** (3.11+ recommended)
- **Google Chrome** — only if you plan to use the browser fallback engine
- **A Google account** — only for the Sheet + Apps Script outreach half

The scraping and deduplication half works with no Google account and no `.env` file
at all. The Google Sheet integration is optional and hides itself when unconfigured.

---

## 3. Step-by-step setup

### Step 1 — Clone the repository

```bash
git clone https://github.com/<your-username>/Nvoids_Scrapper.git
cd Nvoids_Scrapper
```

### Step 2 — Create a virtual environment

**Windows (PowerShell):**

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

If PowerShell blocks the activation script, run this once:

```powershell
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
```

**macOS / Linux:**

```bash
python3 -m venv .venv
source .venv/bin/activate
```

Your prompt should now start with `(.venv)`.

### Step 3 — Install dependencies

```bash
pip install --upgrade pip
pip install -r requirements.txt
```

This installs `streamlit`, `pandas`, `requests`, `beautifulsoup4`, `selenium`, and
`python-dotenv`.

### Step 4 — Edit `config.json`

Open it and replace the `keywords` list with the roles you actually want:

```json
{
  "keywords": ["AI Engineer", "GenAI", "MLOps Engineer", "Python"],
  "hours": 24,
  "workers": 4,
  "delay": 0.4,
  "strict": false,
  "skip_extra": ["Architect", "Manager"],
  "hotlist": "exclude",
  "cache_file": "seen_cache.json",
  "master": "master_tracker.csv"
}
```

Every key is explained in [section 4](#4-configuration-reference). You can also edit
these from the dashboard sidebar and click **Save these as defaults**.

### Step 5 — Set up secrets (optional, only for Google Sheet sync)

Secrets deliberately live **outside** the repository, in your home directory. This
means a stray `git add .` can never leak them, and the folder stays safe to sync to
OneDrive or Dropbox.

**Windows (PowerShell):**

```powershell
New-Item -ItemType Directory -Force "$env:USERPROFILE\.nvoids"
Copy-Item .env.example "$env:USERPROFILE\.nvoids\.env"
notepad "$env:USERPROFILE\.nvoids\.env"
```

**macOS / Linux:**

```bash
mkdir -p ~/.nvoids
cp .env.example ~/.nvoids/.env
nano ~/.nvoids/.env
```

Fill in the two values (you'll get the URL in [section 7](#7-google-sheet--apps-script-setup)):

```
WEBHOOK_URL=https://script.google.com/macros/s/YOUR_SCRIPT_ID/exec
WEBHOOK_TOKEN=your-long-random-token-here
```

Generate a strong token with:

```bash
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

> **Skipping this step is fine.** Without `.env`, the push/pull buttons simply don't
> appear and everything else works normally.

### Step 6 — Verify your setup

```bash
python check_config.py
```

Expected output:

```
✅ nvoids_scraper.py: config OK
✅ nvoids_scraper_browser.py: config OK
✅ update_tracker.py: config OK
✅ app.py: config OK
✅ sheet_sync.py: config OK
```

Any missing key is reported by name, with the script that needs it. To check just one
script: `python check_config.py app.py`. If you skipped step 5, `app.py` and
`sheet_sync.py` will report the missing `.env` along with setup instructions — that's
expected and harmless.

### Step 7 — Launch the dashboard

```bash
streamlit run app.py
```

It opens at `http://localhost:8501`. Running plain `python app.py` also works —
the script detects it and relaunches itself through Streamlit.

---

## 4. Configuration reference

### `config.json`

| Key | Type | Default | What it controls |
|-----|------|---------|------------------|
| `keywords` | list | — | Search terms, one search per term. Results are merged and deduplicated by URL. |
| `hours` | int | `24` | Only keep jobs posted within this many hours. |
| `workers` | int | `8` | Parallel fetchers for the fast engine. Keep this modest — 4 to 8 is polite. |
| `delay` | float | `0.5` | Seconds each worker waits after a request. |
| `strict` | bool | `false` | When true, drops jobs whose **title** doesn't contain one of your keywords. Cleaner but can lose adjacent titles (e.g. "Generative AI Developer" when searching "AI Engineer"). |
| `skip_extra` | list | `[]` | Extra phrases marking a job to skip, added to the built-in W2-only list. |
| `hotlist` | string | `exclude` | `include`, `exclude`, or `only` — how to treat hotlist postings. |
| `cache_file` | string | `seen_cache.json` | Where the seen-jobs cache lives. |
| `cache_days` | int | `14` | How long cache entries and master backups are retained. |
| `master` | string | `master_tracker.csv` | Your running contact list. |

### `~/.nvoids/.env`

| Key | Required for | What it is |
|-----|--------------|------------|
| `WEBHOOK_URL` | `app.py`, `sheet_sync.py` | The Apps Script web app `/exec` URL. |
| `WEBHOOK_TOKEN` | `app.py`, `sheet_sync.py` | Shared secret. Must exactly match `WEBHOOK_TOKEN` in `sheet_webhook.gs`. |

Secrets are read from the environment only and are never written back into
`config.json` — `save_cfg()` strips them before saving.

### Built-in skip filter

Jobs whose page text contains W2-only or no-C2C wording are dropped automatically.
The built-in list covers phrasings like `no c2c`, `w2 only`, `must be on w2`,
`no third party`, and `no vendors`, matched case-insensitively with flexible spacing.
Add your own with `--skip` or `skip_extra`; disable the built-ins with
`--no-default-skip`.

### Profile filter

`update_tracker.py` carries two regexes near the top of the file. A row is kept only
if it matches `ON_PROFILE` and does **not** match `OFF_PROFILE`. Both are meant to be
edited for your own target roles. Set `APPLY_PROFILE_FILTER = False` to add every
contact with no filtering at all.

---

## 5. Running the dashboard

### Sidebar controls

| Control | Effect |
|---------|--------|
| **Engine** | `Fast (requests)` by default. Switch to `Browser (Chrome)` only after you start seeing 403 errors. |
| **Roles to search** | One role per line. |
| **Posted within (hours)** | 1 to 96. |
| **Parallel** | Workers for the fast engine, batch size for the browser engine. |
| **Limit** | Stop after N detail pages. `0` means no limit. Useful for a quick test. |
| **Extra skip phrases** | Comma-separated, added to the built-in W2 list. |
| **Only titles matching my keywords** | Enables strict title matching. |
| **Skip already-seen jobs (cache)** | On by default, so daily runs only fetch genuinely new postings. Untick for a full re-pull. |
| **Save these as defaults** | Writes the current sidebar state back to `config.json`. |

### Tab 1 — Scrape & Results

- **Run scrape** — scrape only, with a live progress bar showing pages checked and rows kept.
- **Morning run** — the full chain: scrape, then dedupe into the master, then optionally push new contacts to the Sheet. This is the button you'll use most days.
- Results table supports filtering by title, search term, and location, and exports either the filtered view as CSV or just the email addresses as a text file.

### Tab 2 — Dedupe into Tracker

Runs `update_tracker.py` against any CSV you name. Shows the new contacts with a
clickable `✉ compose` mailto link per row, offers a CSV download, and — if the
webhook is configured — a **Push these to Google Sheet** button.

### Tab 3 — Master Tracker

Metrics for total contacts, contacts added today, and distinct firms. Searchable
across title, email, and firm. The `status` column is editable via dropdown
(`Draft created`, `Emailed`, `Followed up`, `Replied`, `Submitted`, `Interview`,
`Rejected`, `Closed`); everything else is read-only so you can't corrupt scraped data
by accident. **Sync statuses from Google Sheet** pulls the Apps Script's progress back
into the CSV.

### Tab 4 — Analytics

Contacts added per day, which search keywords actually produce contacts, pipeline
status breakdown, most-contacted firms, reply rate, and a per-firm reply-rate table
for firms with at least two contacts.

---

## 6. Running from the command line

Every piece works headless, which makes the whole thing cron- or Task Scheduler-friendly.

### Scrape

```bash
# Use the keywords from config.json
python nvoids_scraper.py

# Explicit keywords
python nvoids_scraper.py "AI Engineer" "MLOps Engineer"

# Last 48 hours, 6 workers, custom output
python nvoids_scraper.py "GenAI" --hours 48 --workers 6 --out today.csv

# Quick smoke test — only 20 detail pages
python nvoids_scraper.py "Python" --limit 20

# Full re-pull, ignoring the seen-jobs cache
python nvoids_scraper.py "Data Engineer" --no-cache

# Strict title matching, plus extra skip phrases
python nvoids_scraper.py "AI Engineer" --strict --skip "usc only" "1099 only"
```

| Flag | Default | Meaning |
|------|---------|---------|
| `--hours N` | `24` | Time window. |
| `--hotlist include\|exclude\|only` | `exclude` | Hotlist handling. |
| `--out PATH` | auto | Output CSV. Auto-names from the keyword when there's only one. |
| `--limit N` | `0` | Stop after N detail pages. |
| `--delay SECONDS` | `0.5` | Politeness delay per worker. |
| `--workers N` | `8` | Parallel fetchers. |
| `--skip PHRASE...` | from config | Extra skip phrases. |
| `--no-default-skip` | off | Disable the built-in W2-only list. |
| `--strict` | from config | Require the title to match a keyword. |
| `--no-cache` | off | Ignore the seen-jobs cache. |
| `--cache-file PATH` | `seen_cache.json` | Cache location. |

Progress goes to stderr as a live bar with an ETA, so it stays out of piped output.

### Browser engine

```bash
python nvoids_scraper_browser.py "AI Engineer" --hours 24 --batch 10 --headless
```

Flags: `--hours`, `--hotlist`, `--out`, `--limit`, `--batch`, `--delay`, `--headless`,
`--skip`, `--no-default-skip`.

### Dedupe

```bash
python update_tracker.py nvoids_jobs.csv
python update_tracker.py nvoids_jobs.csv --master my_master.csv
```

If the master doesn't exist yet, it's created from the first file you run.

### Sheet sync

```bash
python sheet_sync.py push new_to_contact_2026-07-30.csv
python sheet_sync.py pull
```

### A fully automated morning run

**Windows** — save as `morning.bat` and point Task Scheduler at it:

```bat
@echo off
cd /d "C:\path\to\Nvoids_Scrapper"
call .venv\Scripts\activate.bat
python nvoids_scraper.py
python update_tracker.py nvoids_jobs.csv
python sheet_sync.py push new_to_contact_%date:~-4%-%date:~4,2%-%date:~7,2%.csv
```

**macOS / Linux** — add to `crontab -e` for 7am daily:

```cron
0 7 * * * cd /path/to/Nvoids_Scrapper && .venv/bin/python nvoids_scraper.py && .venv/bin/python update_tracker.py nvoids_jobs.csv && .venv/bin/python sheet_sync.py push "new_to_contact_$(date +\%F).csv"
```

---

## 7. Google Sheet + Apps Script setup

This half handles the actual outreach. Budget about 15 minutes.

### Step 1 — Create the Sheet

Make a new Google Sheet with a tab named exactly **`Outreach Tracker`**. Add these
headers in row 1:

| Column | Required | Filled by |
|--------|----------|-----------|
| `Role` | ✅ | Push from Python |
| `Recruiter Email` | ✅ | Push from Python |
| `Location` | ✅ | Push from Python |
| `Status` | ✅ | Apps Script, or you |
| `Date Contacted` | ✅ | Apps Script |
| `Firm` | optional | Push from Python |
| `Job URL` | optional | Push from Python |

The script auto-creates `Day 1 Draft`, `Day 2 Draft`, `Day 3 Draft`,
`Reply Detected`, and `Email Sent` on its first run. The five required columns must
exist or the script throws a clear error naming the missing header.

### Step 2 — Upload your resumes to Drive

Upload one resume per category. Open each, and copy the ID out of the URL:

```
https://drive.google.com/file/d/[THIS_PART_IS_THE_FILE_ID]/view
```

### Step 3 — Paste the outreach script

In the Sheet: **Extensions → Apps Script**. Delete the placeholder code and paste
all of `V7_fixed.gs`. Then fill in the `CONFIG` block and `RESUME_MAP`:

```javascript
const CONFIG = {
  sheetName: 'Outreach Tracker',
  logSheetName: 'Activity Log',
  location: 'Your City, ST',
  signature:
    'Best regards,\n' +
    'Your Name\n' +
    'Your Title\n' +
    '555-555-5555 | your.email@example.com',
  ...
};

const RESUME_MAP = {
  ai:     { fileId: 'PASTE_ID_HERE', keywords: ['AI', 'LLM', 'Agentic', 'GenAI'], name: 'AI_Engineer' },
  data:   { fileId: 'PASTE_ID_HERE', keywords: ['Data', 'ETL', 'Pipeline'],       name: 'DataEngineer' },
  devops: { fileId: 'PASTE_ID_HERE', keywords: ['DevOps', 'Backend', 'Python'],   name: 'DevOps' },
  master: { fileId: 'PASTE_ID_HERE', keywords: [],                               name: 'Master' }
};
```

The role title is matched against each category's `keywords`; `master` is the
fallback when nothing matches.

### Step 4 — Add the webhook script

**File → New → Script file**, name it `sheet_webhook`, and paste all of
`sheet_webhook.gs`. Change the token at the top:

```javascript
const WEBHOOK_TOKEN = 'paste-the-same-token-from-your-.env-file';
```

It must match `WEBHOOK_TOKEN` in `~/.nvoids/.env` exactly.

### Step 5 — Deploy the web app

1. **Deploy → New deployment**
2. Type: **Web app**
3. Execute as: **Me**
4. Who has access: **Anyone**
5. **Deploy**, then authorize when prompted
6. Copy the web app URL — it ends in `/exec`
7. Paste it as `WEBHOOK_URL` in `~/.nvoids/.env`

> **On "Anyone":** this means anyone holding both the URL *and* the token can append
> rows. Keep both private. The webhook can only append contacts or read statuses —
> it cannot send email or delete data. Redeploy after any script edit, or your
> changes won't go live.

### Step 6 — Test before automating

In the Apps Script editor, run `testRunNow()` once with two or three test rows on the
sheet. Watch the `Activity Log` tab fill in and confirm the emails look right.
**Do this before pointing it at real recruiters** — V7 genuinely sends on Day 1.

### Step 7 — Install the daily trigger

Run `installDailyTrigger()` once. It clears any old `dailyFollowups` triggers and
schedules a fresh daily run at 8am in the script's timezone.

### V6 vs V7 — which to use

| | `V6.txt` | `V7_fixed.gs` |
|---|---|---|
| Day 1 | Creates a draft | **Auto-sends** |
| Days 2-3 | Drafts | Drafts |
| Resumes | One, fixed | Four, keyword-matched |
| Send delays | n/a | Randomized 3-8s |
| Greeting variations | No | Yes |
| Best for | Reviewing every email before it goes | Volume outreach |

Both detect replies anchored to each row's `Date Contacted`, so older mass-blast
emails can't false-trigger a `Replied` status. Both handle Gmail quota errors by
stopping cleanly and deferring the remaining rows. Invalid-looking addresses are
skipped and marked `Bad email` rather than failing the run.

---

## 8. The daily workflow

1. `streamlit run app.py`
2. Click **Morning run**. The scraper pulls only postings newer than your window and not already in the cache.
3. Rows are deduped by `email + job_title` against the master; off-profile roles are dropped; the master is backed up first.
4. New contacts land in `new_to_contact_<date>.csv` and are pushed to the Sheet with `Date Contacted` blank.
5. Overnight the Apps Script trigger picks up blank-date rows, sends the Day 1 cold email with the matched resume, and marks `Email Sent`.
6. Days 2 and 3 it creates follow-up drafts for rows that haven't replied. You review and hit send.
7. When a recruiter replies, the script marks `Replied` and stops the cadence.
8. Back in the dashboard, **Sync statuses from Google Sheet** pulls that progress into the master so the analytics tab reflects reality.

---

## 9. Data files this creates

None of these are committed — `.gitignore` covers them all.

| File | What it is |
|------|-----------|
| `nvoids_jobs.csv` | Latest scrape. Columns: `job_title`, `location`, `posted`, `search_terms`, `url`, `phones`, `email_1`…`email_N`. |
| `master_tracker.csv` | Your running contact list, plus `raw_title`, `firm`, `date_added`, `status`. |
| `master_tracker.csv.bak_<date>` | Automatic backup made before every dedupe. Pruned after `cache_days`. |
| `new_to_contact_<date>.csv` | Just the rows added on that run. |
| `seen_cache.json` | Job IDs already fetched, so daily runs stay fast. Entries expire after `cache_days`. |
| `*.RESCUE_<date>.csv` | Written when the master is locked by Excel so a sync is never lost. |

Free-mail domains (gmail, yahoo, outlook, and similar) are labelled
`Independent recruiter` in the `firm` column; corporate domains get the firm name
derived from the domain.

---

## 10. Tests

```bash
pip install pytest
pytest
```

Covers `check_config.py`'s validation paths — including a test asserting it never
prints an actual token value — and `update_tracker.py`'s backup pruning logic.

---

## 11. Troubleshooting

| Symptom | Cause and fix |
|---------|---------------|
| **403 errors mid-scrape** | Rate limiting. Switch **Engine** to `Browser (Chrome)`, lower `workers`, or raise `delay`. |
| **`Invalid Page` in the log** | Same thing — the site is throttling you. Use the browser engine. |
| **0 new jobs, no error** | Normal with the cache on: nothing new was posted. Untick **Skip already-seen jobs** for a full re-pull. |
| **`PermissionError` writing the master** | The CSV is open in Excel, or OneDrive is mid-sync. Close it. The script writes a `.RESCUE_` copy so nothing is lost. |
| **Webhook buttons missing** | No `.env`, or it's missing a key. Run `python check_config.py`. |
| **"Webhook did not return JSON"** | Deployment isn't a Web app with access set to **Anyone**, or the URL is wrong. Confirm it ends in `/exec` and redeploy. |
| **`{"error": "bad token"}`** | Token mismatch between `sheet_webhook.gs` and `~/.nvoids/.env`. |
| **`Missing required column header: "X"`** | Add that exact header to row 1 of `Outreach Tracker`. Spelling and spacing must match. |
| **Apps Script stops partway** | Gmail daily quota. It defers the remaining rows and logs it — they'll go out tomorrow. |
| **`UnicodeEncodeError` on Windows** | Legacy console encoding. `check_config.py` handles this itself; for others, run `chcp 65001` first. |
| **Selenium can't find Chrome** | Install Chrome, or make sure it's on `PATH`. Selenium 4.6+ downloads the driver automatically. |
| **Streamlit doesn't open** | Visit `http://localhost:8501` manually, or run `streamlit run app.py --server.port 8502` if the port is taken. |

---

## 12. Security notes

- **Secrets never enter the repo.** They live in `~/.nvoids/.env`, loaded by absolute path — never by cwd-relative discovery. `save_cfg()` strips `webhook_url` and `webhook_token` before writing `config.json`.
- **`.gitignore` covers** `.env`, all CSVs, `seen_cache.json`, generated documents, `__pycache__`, and archives.
- **The webhook is append- and read-only.** It cannot send email or delete rows. Its access model is "anyone with the URL and token," so treat both as passwords and rotate the token if either leaks.
- **Scraped emails are personal data.** `master_tracker.csv` and every `new_to_contact_*.csv` contain real recruiters' addresses. Keep them out of git and off shared drives.
- **Be polite to the source site.** Keep `workers` modest and `delay` non-zero. The defaults are deliberately conservative.
- **V7 sends real email automatically.** Always run `testRunNow()` against a few test rows before installing the daily trigger. Use `V6.txt` if you'd rather approve every message.

---

## License

No license specified. Add one before making this public if you want others to be
able to use it.
