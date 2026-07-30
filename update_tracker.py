#!/usr/bin/env python3
"""
update_tracker.py  —  Dedupe a new nvoids CSV against your master CSV.

WHAT IT DOES
  - Reads your master CSV (the running list of everyone you've contacted).
  - Reads a new nvoids CSV you just downloaded.
  - For every row in the new file it builds a key = (email + job title).
      * If that exact email+title already exists in the master  -> SKIP (duplicate)
      * If it's new                                             -> ADD to master
  - (Optional) filters out off-profile roles before adding.
  - Saves the updated master, makes a timestamped backup first,
    and writes a separate "new_to_contact_<date>.csv" with just the
    rows that were added (handy for drafting / mail-merge).

HOW TO RUN
    python update_tracker.py new_jobs.csv
    python update_tracker.py new_jobs.csv --master my_master.csv

If the master file doesn't exist yet, it is created from the first file you run.
"""

import csv, json, sys, os, re, shutil, argparse
from datetime import date, timedelta

# ----------------------------- CONFIG -----------------------------
HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(HERE, "config.json")


def load_config():
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


_CFG = load_config()
MASTER_DEFAULT = _CFG.get("master", "master_tracker.csv")  # your running list
BACKUP_RETENTION_DAYS = int(_CFG.get("cache_days", 14))    # matches nvoids_scraper.py's default
EMAIL_COL = "email_1"                   # column holding the recruiter email
TITLE_COL = "job_title"                 # column holding the role title

# Set to False if you want EVERY new email added (no profile filtering).
APPLY_PROFILE_FILTER = True

# Roles to DROP (off-profile). Edit freely.
OFF_PROFILE = re.compile(
    r"\bSDET\b|\bQA\b|PHP|UiPath|Adobe|Network Engineer|Mechanical|Firewall|"
    r"\bSRE\b|Reliability Engineer|DevOps|Platform Engineer|\bIAM\b|\bPAM\b|Kotlin|"
    r"Front[- ]?End|React Engineer|Scrum|Project Manager|Program Manager|"
    r"Principal Architect|Enterprise.*Architect|Security Architect|Security Engineer|"
    r"Salesforce|\.NET|Java Developer|\bGo Developer\b|Golang|ServiceNow|Tableau|"
    r"Power ?BI|Business Analyst|Embedded|\biOS\b|Android|Cloud Architect|"
    r"Infrastructure Engineer|Hardware|Validation|Neo4j", re.I)

# Roles to KEEP (on-profile). A row is kept only if it matches ON and not OFF.
ON_PROFILE = re.compile(
    r"\bAI\b|\bML\b|Machine Learning|GenAI|Gen AI|\bLLM\b|Agentic|Agent|"
    r"Data Engineer|Data Scientist|MLOps|Python|Snowflake|Databricks|GCP|AWS|Azure|"
    r"Lakehouse|Migration|Hadoop|Data Platform|NLP|Vertex|Bedrock", re.I)

# Columns the master keeps. Extra columns from nvoids are preserved if present.
BASE_COLS = ["job_title", "location", "posted", "search_terms", "url", "phones", "email_1"]
EXTRA_COLS = ["raw_title", "firm", "date_added", "status"]

# Free / generic email hosts -> labelled "Independent recruiter"
FREE_PROVIDERS = {
    "gmail.com", "googlemail.com", "yahoo.com", "ymail.com", "outlook.com",
    "hotmail.com", "live.com", "aol.com", "icloud.com", "protonmail.com",
    "googlegroups.com", "rediffmail.com", "msn.com", "mail.com",
}
# ------------------------------------------------------------------


def norm(s):
    """Lowercase, strip, collapse internal whitespace — for fair comparison."""
    return re.sub(r"\s+", " ", (s or "").strip().lower())


# noise fragments to drop from a title segment (whole-segment match)
_NOISE_SEGMENT = re.compile(
    r"^\s*(c2c|w2|c2h|usc|gc|h1b|h4|ead|opt|cpt|onsite|remote|hybrid|local(s)?|"
    r"day\s*1|f2f|face to face|skype|urgent|immediate|hot|locals? only|contract|"
    r"on contract|only( locals?)?|need(ed)?|hiring|new opening|new requirement|"
    r"\d+\+?\s*(yrs?|years?)( exp(erience)?)?|.*\bexp(erience)?\b.*|"
    r"no\s+(opt|cpt|h1b|gc|ead)|.*visa.*|.*\bus\b citizen.*)\s*$", re.I)

# leading filler words recruiters bolt onto the front of a title
_PREFIX = re.compile(
    r"^\s*(now hiring|we are hiring( for)?|hiring( for)?|need(ed)?|"
    r"urgent(ly)?( requirement| need| hiring| opening| job)?|requirement( for)?|"
    r"immediate(ly)?( need| requirement| job( required)?)?|job opening( for)?|"
    r"new opening|new requirement|looking for|required|role of|role|position|"
    r"client is looking for|job title|job role|opportunity|re|req|for)"
    r"\b[\s:,\-!.…]*", re.I)

# inline noise to strip wherever it appears
_NOISE_INLINE = re.compile(
    r"\b(\d+\+?\s*(yrs?|years?))\b|\bc2c\b|\bw2\b|\bonly\b|\bremote\b|\bonsite\b|"
    r"\bhybrid\b|\burgent\b|\bimmediate\b|\bf2f\b|\bday\s*1\b|\bon contract\b|"
    r"\bcontract\b", re.I)

# trailing " in/at <Location...>" fragment
_TRAIL_LOC = re.compile(
    r"\s+(in|at|for)\s+[A-Z][\w .,/&'-]*$", re.I)

# trailing "- <Location / onsite / N days>" fragment (hyphen-attached tail)
_TRAIL_DASH = re.compile(
    r"\s*[-–—]{1,2}\s*[^-–—]*?"
    r"(\b(?-i:[A-Z]{2})\b|California|Texas|Georgia|Carolina|Jersey|York|Arizona|Illinois|"
    r"Ohio|Virginia|Pennsylvania|Florida|Washington|Indiana|Missouri|Colorado|"
    r"Michigan|Bay Area|Silicon Valley|onsite|remote|hybrid|\d+\s*days?)"
    r"[^-–—]*$", re.I)

_ROLE_WORD = re.compile(
    r"engineer|architect|developer|scientist|\blead\b|mlops|analyst|manager|"
    r"consultant|programmer|administrator|specialist|sme", re.I)

# US state names / abbreviations used to spot location fragments
_LOC_HINT = re.compile(
    r"\b(?-i:[A-Z]{2})\b|California|Texas|Georgia|Carolina|Jersey|York|Arizona|"
    r"Illinois|Ohio|Virginia|Pennsylvania|Florida|Washington|Indiana|Missouri|"
    r"Colorado|Michigan|Bay Area|Silicon Valley", re.I)

# a segment that's mostly a skills list (no role word)
_SKILLS_HINT = re.compile(
    r"python|langchain|langgraph|aws|azure|gcp|docker|kubernetes|snowflake|"
    r"databricks|kafka|spark|java\b|react|node", re.I)


# segments that are only tax/visa terms glued together, e.g. "W2/C2C", "C2C or W2"
_NOISE_COMBO = re.compile(
    r"^\s*(?:(?:c2c|w2|c2h|1099|corp to corp)\s*(?:[/&+,]|or|and)?\s*)+$", re.I)


def clean_title(raw):
    """Reduce a noisy recruiter subject line to just the role.
    e.g. 'C2C || AI and Automation Lead | Architect || Bay Area, CA || 15+yrs'
         -> 'AI and Automation Lead / Architect'"""
    if not raw:
        return raw
    t = re.sub(r"\([^)]*\)", " ", raw.strip())          # drop parentheticals
    t = re.sub(r"\s*_+\s+|\s+_+\s*", " | ", t)          # spaced underscores = fences
    t = re.sub(r"_+", " ", t)                           # snake_case = plain spaces
    parts = re.split(r"\s*(?:\|\||::|//|–|—|\||:)\s*", t)  # split on fences
    parts = [p.strip(" |:-–—") for p in parts if p.strip(" |:-–—")]
    kept = []
    for p in parts:
        for _ in range(3):                              # peel stacked prefixes
            np = _PREFIX.sub("", p)
            if np == p:
                break
            p = np.strip()
        if not p or _NOISE_SEGMENT.match(p) or _NOISE_COMBO.match(p):
            continue
        has_role = _ROLE_WORD.search(p)
        # drop pure-location segments
        if _LOC_HINT.search(p) and not has_role:
            continue
        # drop pure skills-list segments
        if not has_role and (_SKILLS_HINT.search(p) or p.count(",") >= 2 or "&" in p):
            continue
        kept.append(p)
    role = " / ".join(kept) if kept else (parts[0] if parts else t)
    role = _NOISE_INLINE.sub("", role)                  # remove onsite/contract/etc first
    role = re.sub(r"\s*[-–—/|,;:@]+\s*$", "", role)      # clear dangling tail seps
    role = _TRAIL_LOC.sub("", role)                     # trailing "in/at <Loc>"
    role = _TRAIL_DASH.sub("", role)                    # trailing "- <Loc/onsite/Ndays>"
    role = _TRAIL_DASH.sub("", role)                    # again for stacked tails
    role = re.sub(r"\s*[/|,;:@-]\s*$", "", role)         # trailing separators
    role = re.sub(r"^\s*[/|,;:-]\s*", "", role)         # leading separators
    role = re.sub(r"\s{2,}", " ", role).strip(" |:-–—,@")
    return role or t.strip()


def firm_from_email(email):
    """Derive a readable firm name from the email domain.
    Free / generic hosts -> 'Independent recruiter'."""
    email = (email or "").strip().lower()
    if "@" not in email:
        return ""
    domain = email.split("@", 1)[1]
    if domain in FREE_PROVIDERS:
        return "Independent recruiter"
    # take the registrable label (second-level), drop TLD and any subdomain
    parts = domain.split(".")
    label = parts[-2] if len(parts) >= 2 else parts[0]
    name = re.sub(r"[-_]+", " ", label).strip()   # hyphens/underscores -> spaces
    return name.title() if name else domain


def is_on_profile(title):
    if not APPLY_PROFILE_FILTER:
        return True
    if OFF_PROFILE.search(title):
        return False
    return bool(ON_PROFILE.search(title))


def read_csv(path):
    if not os.path.exists(path):
        return [], []
    with open(path, encoding="utf-8-sig", newline="") as f:
        r = csv.DictReader(f)
        return list(r), (r.fieldnames or [])


def safe_write_csv(path, fieldnames, rows):
    """Write a CSV; if the file is locked (open in Excel / OneDrive sync),
    save to a rescue file instead and tell the user. Returns the path used."""
    try:
        with open(path, "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
            w.writeheader()
            w.writerows(rows)
        return path
    except PermissionError:
        base, ext = os.path.splitext(path)
        rescue = f"{base}.RESCUE_{date.today().isoformat()}{ext}"
        with open(rescue, "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
            w.writeheader()
            w.writerows(rows)
        print(f"\n  ⚠  Could not write '{os.path.basename(path)}' — it is locked,")
        print(f"     almost certainly open in Excel (close it there!).")
        print(f"     Nothing was lost: the full updated file was saved as:")
        print(f"       {rescue}")
        print(f"     Close Excel, then replace the old file with the rescue file.\n")
        return rescue


_BACKUP_DATE_RE = re.compile(r"\.bak_(\d{4}-\d{2}-\d{2})$")


def prune_backups(master_path, retention_days=BACKUP_RETENTION_DAYS):
    """Delete .bak_<date> files for master_path older than retention_days.
    Returns the number of files deleted."""
    folder = os.path.dirname(os.path.abspath(master_path)) or "."
    base = os.path.basename(master_path)
    cutoff = date.today() - timedelta(days=retention_days)
    deleted = 0
    try:
        entries = os.listdir(folder)
    except OSError:
        return 0
    for name in entries:
        if not name.startswith(base + ".bak_"):
            continue
        m = _BACKUP_DATE_RE.search(name)
        if not m:
            continue
        try:
            backup_date = date.fromisoformat(m.group(1))
        except ValueError:
            continue
        if backup_date < cutoff:
            try:
                os.remove(os.path.join(folder, name))
                deleted += 1
            except OSError as e:
                print(f"  ⚠  Could not prune old backup {name}: {e}")
    return deleted


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("new_csv", help="the new nvoids CSV to process")
    ap.add_argument("--master", default=MASTER_DEFAULT, help="master CSV path")
    args = ap.parse_args()

    new_rows, new_fields = read_csv(args.new_csv)
    if not new_rows:
        print(f"!! No rows found in {args.new_csv}")
        sys.exit(1)

    master_rows, master_fields = read_csv(args.master)
    out_fields = list(master_fields) if master_fields else (BASE_COLS + EXTRA_COLS)
    # make sure the derived columns exist in the output schema
    for c in EXTRA_COLS:
        if c not in out_fields:
            out_fields.append(c)
    # backfill firm for any existing master rows missing it
    for row in master_rows:
        if not (row.get("firm") or "").strip():
            row["firm"] = firm_from_email(row.get(EMAIL_COL))

    # build the set of keys (email + title) already in the master
    seen = set()
    for row in master_rows:
        seen.add((norm(row.get(EMAIL_COL)), norm(row.get(TITLE_COL))))

    today = date.today().isoformat()
    added, skipped_dupe, skipped_off, skipped_noemail = [], 0, 0, 0

    for row in new_rows:
        email = norm(row.get(EMAIL_COL))
        raw_title = row.get(TITLE_COL, "")
        clean = clean_title(raw_title)
        title = norm(clean)                  # dedupe on the CLEANED title
        if not email or "@" not in email:
            skipped_noemail += 1
            continue
        key = (email, title)
        if key in seen:                      # same email + same (cleaned) title
            skipped_dupe += 1
            continue
        if not is_on_profile(raw_title):     # filter on raw title (more keywords)
            skipped_off += 1
            continue
        # it's new -> stamp and add
        out = {c: row.get(c, "") for c in out_fields}
        out[EMAIL_COL] = row.get(EMAIL_COL, "").strip()
        out[TITLE_COL] = clean               # store the CLEAN title
        out["raw_title"] = raw_title.strip() # keep the original for reference
        out["firm"] = firm_from_email(email)
        out["date_added"] = today
        out["status"] = "Draft created"
        added.append(out)
        seen.add(key)                        # also dedupe within this batch

    # ---- write outputs ----
    master_written = args.master
    if added:
        # backup master before overwriting
        if os.path.exists(args.master):
            try:
                shutil.copy(args.master, args.master + f".bak_{today}")
            except PermissionError as e:
                print(f"  ⚠  Could not create today's backup ({os.path.basename(args.master)}"
                      f".bak_{today}) — file locked: {e}")
        prune_backups(args.master)
        # append and save master (rescue file if locked by Excel/OneDrive)
        all_rows = master_rows + added
        master_written = safe_write_csv(args.master, out_fields, all_rows)
        # write just-the-new-ones for emailing
        new_out = safe_write_csv(f"new_to_contact_{today}.csv", out_fields, added)
    else:
        new_out = "(none)"

    # ---- same-title-across-firms warning (right-to-represent) ----
    clusters = {}
    for r in added:
        clusters.setdefault(norm(r.get(TITLE_COL)), []).append(r.get(EMAIL_COL))
    multi = {t: e for t, e in clusters.items() if len(e) > 1}

    # ---- summary ----
    print("=" * 60)
    print(f"  Processed : {args.new_csv}")
    print(f"  Master    : {master_written}")
    print("-" * 60)
    print(f"  Added (new)        : {len(added)}")
    print(f"  Skipped duplicate  : {skipped_dupe}")
    print(f"  Skipped off-profile: {skipped_off}  (filter {'ON' if APPLY_PROFILE_FILTER else 'OFF'})")
    print(f"  Skipped no-email   : {skipped_noemail}")
    print(f"  Master total now   : {len(master_rows) + len(added)}")
    print(f"  New-rows file      : {new_out}")
    if multi:
        print("-" * 60)
        print("  ⚠  Same role across multiple new recruiters (possible")
        print("     right-to-represent clash — let only ONE submit you):")
        for t, emails in multi.items():
            print(f"     • {t[:45]} -> {', '.join(emails)}")
    print("=" * 60)


if __name__ == "__main__":
    main()
