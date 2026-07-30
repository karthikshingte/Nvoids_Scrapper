#!/usr/bin/env python3
"""
sheet_sync.py — talk to the Outreach Tracker Google Sheet via the
Apps Script webhook (see sheet_webhook.gs).

Push: appends NEW contacts (deduped by email+role on the sheet side) with
      Date Contacted left blank, so the daily Apps Script drafts them.
Pull: reads Status / dates back and updates master_tracker.csv statuses.

CLI:
    python sheet_sync.py push new_to_contact_2026-07-12.csv
    python sheet_sync.py pull
Webhook URL + token come from %USERPROFILE%\\.nvoids\\.env (see .env.example).
Everything else comes from config.json.
"""
import csv
import json
import os
import re
import sys
from datetime import date

import requests
from dotenv import load_dotenv

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(HERE, "config.json")
ENV_PATH = os.path.join(os.path.expanduser("~"), ".nvoids", ".env")

load_dotenv(ENV_PATH)  # explicit absolute path — never cwd-relative discovery


def load_config():
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            cfg = json.load(f)
    except Exception:
        cfg = {}
    webhook_url = os.environ.get("WEBHOOK_URL")
    webhook_token = os.environ.get("WEBHOOK_TOKEN")
    if webhook_url:
        cfg["webhook_url"] = webhook_url
    if webhook_token:
        cfg["webhook_token"] = webhook_token
    return cfg


def _call(webhook_url, payload, timeout=60):
    r = requests.post(webhook_url, json=payload, timeout=timeout)
    r.raise_for_status()
    try:
        return r.json()
    except Exception:
        raise RuntimeError("Webhook did not return JSON — check the deployment "
                           "(Web app, access: Anyone) and the URL. First 200 chars:\n"
                           + r.text[:200])


def push_contacts(csv_path, webhook_url, token):
    """Send rows from a new_to_contact CSV to the sheet. Returns result dict."""
    with open(csv_path, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    payload_rows = [{
        "Role": r.get("job_title", ""),
        "Recruiter Email": r.get("email_1", ""),
        "Location": r.get("location", ""),
        "Firm": r.get("firm", ""),
        "Job URL": r.get("url", ""),
    } for r in rows if r.get("email_1", "").strip()]
    if not payload_rows:
        return {"added": 0, "skipped": 0, "note": "no rows with emails to push"}
    return _call(webhook_url, {"token": token, "action": "push",
                               "rows": payload_rows})


def pull_statuses(webhook_url, token):
    """Fetch all rows' Role/Email/Status/dates from the sheet."""
    res = _call(webhook_url, {"token": token, "action": "pull"})
    if "rows" not in res:
        raise RuntimeError(f"Unexpected webhook reply: {res}")
    return res["rows"]


def norm(s):
    return re.sub(r"\s+", " ", (s or "").strip().lower())


def merge_statuses(master_path, sheet_rows):
    """Copy Status from sheet rows into the master CSV by (email, title).
    Returns (updated_count, total_master_rows, written_path)."""
    with open(master_path, encoding="utf-8-sig", newline="") as f:
        rdr = csv.DictReader(f)
        master = list(rdr)
        fields = rdr.fieldnames or []
    by_key = {}
    for r in sheet_rows:
        k = (norm(r.get("Recruiter Email")), norm(r.get("Role")))
        if r.get("Status"):
            by_key[k] = r
    updated = 0
    for m in master:
        k = (norm(m.get("email_1")), norm(m.get("job_title")))
        s = by_key.get(k)
        if s and s.get("Status") and m.get("status") != s["Status"]:
            m["status"] = s["Status"]
            updated += 1
    # write back, with an Excel-lock rescue like update_tracker
    try:
        path = master_path
        with open(path, "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
            w.writeheader()
            w.writerows(master)
    except PermissionError:
        base, ext = os.path.splitext(master_path)
        path = f"{base}.RESCUE_{date.today().isoformat()}{ext}"
        with open(path, "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
            w.writeheader()
            w.writerows(master)
    return updated, len(master), path


def main():
    cfg = load_config()
    url, token = cfg.get("webhook_url", ""), cfg.get("webhook_token", "")
    if not url or not token:
        sys.exit("Set webhook_url and webhook_token in config.json first "
                 "(see sheet_webhook.gs for setup).")
    if len(sys.argv) >= 3 and sys.argv[1] == "push":
        res = push_contacts(sys.argv[2], url, token)
        print(f"Pushed: {res.get('added', 0)} added, "
              f"{res.get('skipped', 0)} already on sheet.")
    elif len(sys.argv) >= 2 and sys.argv[1] == "pull":
        rows = pull_statuses(url, token)
        updated, total, path = merge_statuses(cfg.get("master", "master_tracker.csv"), rows)
        print(f"Pulled {len(rows)} sheet rows; updated {updated} of {total} "
              f"master rows -> {path}")
    else:
        sys.exit("Usage: python sheet_sync.py push <new_to_contact.csv> | pull")


if __name__ == "__main__":
    main()
