#!/usr/bin/env python3
"""
nvoids Job Hunt Dashboard (Streamlit)
-------------------------------------
One place to: run scrapes (fast requests engine or Chrome engine), watch live
progress, browse/filter results, and dedupe into your master tracker.

Run it:
    streamlit run app.py
"""
import os
import re
import subprocess
import sys
from datetime import date

import pandas as pd
import streamlit as st

# --- Allow `python app.py` to work: relaunch ourselves via `streamlit run`. ---
from streamlit.runtime.scriptrunner import get_script_run_ctx
if get_script_run_ctx() is None:
    import subprocess as _sp
    print(">> Launching Streamlit for you (next time: streamlit run app.py)")
    _sp.call([sys.executable, "-m", "streamlit", "run", os.path.abspath(__file__)])
    raise SystemExit
# ------------------------------------------------------------------------------

HERE = os.path.dirname(os.path.abspath(__file__))
SCRAPER = os.path.join(HERE, "nvoids_scraper.py")
SCRAPER_BROWSER = os.path.join(HERE, "nvoids_scraper_browser.py")
TRACKER = os.path.join(HERE, "update_tracker.py")
CONFIG_PATH = os.path.join(HERE, "config.json")
# Secrets live outside the OneDrive-synced folder — see .env.example.
ENV_PATH = os.path.join(os.path.expanduser("~"), ".nvoids", ".env")

import json
import sheet_sync
from dotenv import load_dotenv

load_dotenv(ENV_PATH)  # explicit absolute path — never cwd-relative discovery


def load_cfg():
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            cfg = json.load(f)
    except Exception:
        cfg = {}
    # Webhook secrets come from .env, not config.json (see .env.example).
    # Missing .env -> webhook_url/webhook_token stay unset -> webhook UI
    # hides itself (decided in eng review: acceptable, not an error).
    webhook_url = os.environ.get("WEBHOOK_URL")
    webhook_token = os.environ.get("WEBHOOK_TOKEN")
    if webhook_url:
        cfg["webhook_url"] = webhook_url
    if webhook_token:
        cfg["webhook_token"] = webhook_token
    return cfg


def save_cfg(cfg):
    # Never persist secrets back into config.json.
    cfg = {k: v for k, v in cfg.items() if k not in ("webhook_url", "webhook_token")}
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)


CFG = load_cfg()
MASTER_DEFAULT = os.path.join(HERE, CFG.get("master", "master_tracker.csv"))

PROG_RE = re.compile(r"(\d+)/(\d+)\s*\(\s*(\d+)%\)\s*kept:(\d+)")
DONE_RE = re.compile(r"Done\.\s*(\d+) recent jobs -> (.+?)(?:\s+\(skipped (\d+)[^)]*\))?\s*$")

st.set_page_config(page_title="nvoids Job Hunt", page_icon="🎯", layout="wide")


# ----------------------------- helpers -----------------------------
def run_scrape(cmd, progress_slot, status_slot):
    """Run a scraper subprocess, stream its stderr, update the progress bar.
    Returns (kept, out_path, skipped) or (None, None, None) on failure."""
    proc = subprocess.Popen(cmd, cwd=HERE, stderr=subprocess.PIPE,
                            stdout=subprocess.DEVNULL, text=False)
    buf, kept, out_path, skipped = b"", None, None, 0
    while True:
        ch = proc.stderr.read(1)
        if not ch:
            break
        buf += ch
        if ch in (b"\r", b"\n"):
            line = buf.decode("utf-8", "replace").strip()
            buf = b""
            if not line:
                continue
            m = PROG_RE.search(line)
            if m:
                done_n, total, pct, k = map(int, m.groups())
                progress_slot.progress(min(pct, 100) / 100.0,
                                       text=f"Checked {done_n}/{total} job pages — kept {k}")
                continue
            d = DONE_RE.search(line)
            if d:
                kept = int(d.group(1))
                out_path = d.group(2).strip()
                skipped = int(d.group(3) or 0)
            # Show searching/errors lines as status
            if line.startswith(("Searching", "!", "Launching")) or "unique jobs" in line:
                status_slot.write(f"`{line}`")
    proc.wait()
    if proc.returncode != 0 and kept is None:
        return None, None, None
    return kept, out_path, skipped


def load_csv(path):
    try:
        return pd.read_csv(path, encoding="utf-8-sig").fillna("")
    except Exception:
        return None


def email_cols(df):
    return [c for c in df.columns if c.startswith("email_")]


# ----------------------------- sidebar -----------------------------
with st.sidebar:
    st.title("🎯 nvoids Job Hunt")
    engine = st.radio("Engine", ["Fast (requests)", "Browser (Chrome)"],
                      help="Use Browser only if the fast engine starts getting 403 errors.")
    kw_text = st.text_area("Roles to search (one per line)",
                           "\n".join(CFG.get("keywords",
                               ["AI Engineer", "GenAI Architect", "MLOps Engineer"])),
                           height=110)
    hours = st.slider("Posted within (hours)", 1, 96, int(CFG.get("hours", 24)))
    colA, colB = st.columns(2)
    with colA:
        workers = st.number_input("Parallel", 1, 16, int(CFG.get("workers", 8)),
                                  help="Workers (fast engine) / batch size (browser engine)")
    with colB:
        limit = st.number_input("Limit (0=all)", 0, 2000, 0, step=10)
    extra_skip = st.text_input("Extra skip phrases (comma-separated)",
                               ", ".join(CFG.get("skip_extra", [])),
                               help='Built-in W2-only phrases are always on, e.g. "no c2c", "w2 only"')
    strict = st.checkbox("Only titles matching my keywords",
                         value=bool(CFG.get("strict", False)),
                         help="Drops jobs whose TITLE doesn't contain one of your "
                              "keywords. Cleaner list, but can drop related titles "
                              "(e.g. 'Generative AI Developer' for 'AI Engineer').")
    use_cache = st.checkbox("Skip already-seen jobs (cache)", value=True,
                            help="Daily runs only fetch genuinely new postings. "
                                 "Untick for a full re-pull.")
    st.caption("Jobs containing W2-only / no-C2C wording are skipped automatically.")
    if st.button("💾 Save these as defaults"):
        CFG.update({
            "keywords": [k.strip() for k in kw_text.splitlines() if k.strip()],
            "hours": int(hours), "workers": int(workers),
            "strict": bool(strict),
            "skip_extra": [s.strip() for s in extra_skip.split(",") if s.strip()],
        })
        save_cfg(CFG)
        st.success("Saved to config.json")
    if CFG.get("webhook_url"):
        st.caption("🔗 Google Sheet webhook: configured")
    else:
        st.caption("🔗 Google Sheet webhook: not set — see sheet_webhook.gs")

keywords = [k.strip() for k in kw_text.splitlines() if k.strip()]

tab_scrape, tab_tracker, tab_master, tab_stats = st.tabs(
    ["🔍 Scrape & Results", "🧹 Dedupe into Tracker", "📒 Master Tracker", "📈 Analytics"])

# ----------------------------- Tab 1: scrape -----------------------------
with tab_scrape:
    left, mid, right = st.columns([1, 1.6, 1.6])
    with left:
        run = st.button("▶ Run scrape", type="secondary", width="stretch",
                        disabled=not keywords)
    with mid:
        morning = st.button("🌅 Morning run (scrape → dedupe → push)",
                            type="primary", width="stretch",
                            disabled=not keywords)
    with right:
        auto_push = st.checkbox("Auto-push new contacts to Google Sheet",
                                value=bool(CFG.get("webhook_url")),
                                disabled=not CFG.get("webhook_url"))
    if not keywords:
        st.info("Add at least one role in the sidebar.")
    out_csv = os.path.join(HERE, "nvoids_jobs.csv")

    if run or morning:
        script = SCRAPER if engine.startswith("Fast") else SCRAPER_BROWSER
        cmd = [sys.executable, script, *keywords,
               "--hours", str(hours), "--out", out_csv]
        if limit:
            cmd += ["--limit", str(limit)]
        cmd += (["--workers", str(workers)] if engine.startswith("Fast")
                else ["--batch", str(workers)])
        skips = [s.strip() for s in extra_skip.split(",") if s.strip()]
        if skips:
            cmd += ["--skip", *skips]
        if strict and engine.startswith("Fast"):
            cmd += ["--strict"]
        if not use_cache and engine.startswith("Fast"):
            cmd += ["--no-cache"]
        st.session_state["last_cmd"] = " ".join(cmd)
        status = st.status("Scraping…", expanded=True)
        with status:
            pbar = st.empty()
            pbar.progress(0.0, text="Searching…")
            info = st.container()
            kept, path, skipped = run_scrape(cmd, pbar, info)
        if kept is None:
            status.update(label="Scrape failed — see messages above. "
                                "If you saw 403 errors, switch Engine to Browser.",
                          state="error")
        else:
            status.update(label=f"Done — {kept} new jobs, {skipped} skipped as W2-only.",
                          state="complete")
            st.session_state["last_csv"] = path or out_csv

        # ---- morning chain: dedupe, show, optionally push ----
        if morning and kept is not None:
            st.subheader("🧹 Dedupe into master")
            r = subprocess.run([sys.executable, TRACKER,
                                st.session_state["last_csv"],
                                "--master", MASTER_DEFAULT],
                               cwd=HERE, capture_output=True, text=True)
            st.code((r.stdout or "") + (r.stderr or ""))
            new_file = os.path.join(HERE, f"new_to_contact_{date.today().isoformat()}.csv")
            if os.path.exists(new_file):
                ndf = load_csv(new_file)
                if ndf is not None and len(ndf):
                    st.subheader(f"New contacts — {len(ndf)}")
                    st.dataframe(ndf, width="stretch", height=280)
                    if auto_push and CFG.get("webhook_url"):
                        try:
                            res = sheet_sync.push_contacts(
                                new_file, CFG["webhook_url"], CFG["webhook_token"])
                            st.success(f"Pushed to Google Sheet: "
                                       f"{res.get('added', 0)} added, "
                                       f"{res.get('skipped', 0)} already there. "
                                       "The daily Apps Script run will draft them.")
                        except Exception as e:
                            st.error(f"Push failed: {e}")
                    elif auto_push:
                        st.warning("Webhook not configured — see sheet_webhook.gs")
                else:
                    st.info("No new contacts today — everything was already "
                            "in the master or filtered out.")

    csv_path = st.session_state.get("last_csv", out_csv if os.path.exists(out_csv) else None)
    if csv_path and os.path.exists(csv_path):
        df = load_csv(csv_path)
        if df is not None and len(df):
            st.subheader(f"Results — {len(df)} jobs")
            f1, f2, f3 = st.columns([2, 1, 1])
            with f1:
                q = st.text_input("Filter title contains", "")
            with f2:
                term = st.selectbox("Search term", ["(all)"] + sorted(
                    {t.strip() for ts in df.get("search_terms", pd.Series(dtype=str))
                     for t in str(ts).split(",") if t.strip()}))
            with f3:
                loc = st.text_input("Location contains", "")
            view = df
            if q:
                view = view[view["job_title"].str.contains(q, case=False, na=False)]
            if term != "(all)":
                view = view[view["search_terms"].str.contains(re.escape(term), case=False, na=False)]
            if loc:
                view = view[view["location"].str.contains(loc, case=False, na=False)]
            st.dataframe(view, width="stretch", height=420,
                         column_config={"url": st.column_config.LinkColumn("url")})
            ec = email_cols(view)
            emails = sorted({e for c in ec for e in view[c] if e})
            c1, c2 = st.columns(2)
            with c1:
                st.download_button("⬇ Download this view (CSV)",
                                   view.to_csv(index=False).encode("utf-8-sig"),
                                   file_name="nvoids_filtered.csv", width="stretch")
            with c2:
                st.download_button(f"⬇ Emails only ({len(emails)})",
                                   "\n".join(emails).encode(),
                                   file_name="emails.txt", width="stretch")
        elif df is not None:
            st.info("0 new jobs this run. With the cache on, that usually just "
                    "means nothing new was posted since your last run — not an "
                    "error. Untick the cache in the sidebar for a full re-pull.")

# ----------------------------- Tab 2: dedupe -----------------------------
with tab_tracker:
    st.write("Runs your `update_tracker.py`: adds only **new** (email + cleaned title) "
             "rows to the master, backs it up first, and writes a "
             "`new_to_contact_<date>.csv` for outreach.")
    src = st.session_state.get("last_csv", "")
    src = st.text_input("New CSV to process", src or "nvoids_jobs.csv")
    master = st.text_input("Master tracker CSV", MASTER_DEFAULT)
    if st.button("🧹 Dedupe & add to master", type="primary"):
        if not os.path.exists(os.path.join(HERE, os.path.basename(src)) if not os.path.isabs(src) else src):
            st.error(f"File not found: {src}")
        else:
            r = subprocess.run([sys.executable, TRACKER, src, "--master", master],
                               cwd=HERE, capture_output=True, text=True)
            st.code((r.stdout or "") + (r.stderr or ""))
            new_file = os.path.join(HERE, f"new_to_contact_{date.today().isoformat()}.csv")
            if os.path.exists(new_file):
                ndf = load_csv(new_file)
                if ndf is not None and len(ndf):
                    st.subheader(f"New contacts today — {len(ndf)}")
                    if "email_1" in ndf and "job_title" in ndf:
                        from urllib.parse import quote
                        ndf.insert(0, "compose", [
                            f"mailto:{e}?subject={quote(str(t))}"
                            for e, t in zip(ndf["email_1"], ndf["job_title"])])
                    st.dataframe(ndf, width="stretch", height=320,
                                 column_config={
                                     "compose": st.column_config.LinkColumn(
                                         "✉ compose", display_text="✉ email"),
                                     "url": st.column_config.LinkColumn("url")})
                    st.download_button("⬇ Download new-to-contact CSV",
                                       ndf.drop(columns=["compose"], errors="ignore")
                                          .to_csv(index=False).encode("utf-8-sig"),
                                       file_name=os.path.basename(new_file))
                    if CFG.get("webhook_url"):
                        if st.button("⬆ Push these to Google Sheet"):
                            try:
                                res = sheet_sync.push_contacts(
                                    new_file, CFG["webhook_url"], CFG["webhook_token"])
                                st.success(f"{res.get('added', 0)} added, "
                                           f"{res.get('skipped', 0)} already on the sheet.")
                            except Exception as e:
                                st.error(f"Push failed: {e}")

# ----------------------------- Tab 3: master -----------------------------
with tab_master:
    mpath = st.text_input("Master path", MASTER_DEFAULT, key="mview")
    if CFG.get("webhook_url") and os.path.exists(mpath):
        if st.button("🔄 Sync statuses from Google Sheet"):
            try:
                sheet_rows = sheet_sync.pull_statuses(
                    CFG["webhook_url"], CFG["webhook_token"])
                upd, tot, written = sheet_sync.merge_statuses(mpath, sheet_rows)
                if written != mpath:
                    st.warning(f"Master was locked (Excel?) — synced copy saved "
                               f"as {os.path.basename(written)}")
                st.success(f"Pulled {len(sheet_rows)} sheet rows; updated "
                           f"{upd} of {tot} master statuses.")
                st.rerun()
            except Exception as e:
                st.error(f"Sync failed: {e}")
    mdf = load_csv(mpath) if os.path.exists(mpath) else None
    if mdf is None:
        st.info("No master tracker yet — run a dedupe first and it will be created.")
    else:
        m1, m2, m3 = st.columns(3)
        m1.metric("Total contacts", len(mdf))
        if "date_added" in mdf:
            m2.metric("Added today", int((mdf["date_added"] == date.today().isoformat()).sum()))
        if "firm" in mdf:
            m3.metric("Distinct firms", mdf["firm"].nunique())
        fq = st.text_input("Search master (title / email / firm contains)", "")
        vdf = mdf
        if fq:
            mask = pd.Series(False, index=mdf.index)
            for c in ("job_title", "raw_title", "email_1", "firm"):
                if c in mdf:
                    mask |= mdf[c].astype(str).str.contains(fq, case=False, na=False)
            vdf = mdf[mask]
        STATUSES = ["Draft created", "Emailed", "Followed up", "Replied",
                    "Submitted", "Interview", "Rejected", "Closed"]
        col_cfg = {"url": st.column_config.LinkColumn("url")}
        if "status" in vdf.columns:
            col_cfg["status"] = st.column_config.SelectboxColumn(
                "status", options=STATUSES, required=False)
        edited = st.data_editor(vdf, width="stretch", height=430,
                                column_config=col_cfg, key="master_editor",
                                disabled=[c for c in vdf.columns if c != "status"])
        if st.button("💾 Save status changes"):
            mdf.loc[edited.index, "status"] = edited["status"]
            mdf.to_csv(mpath, index=False, encoding="utf-8")
            st.success(f"Saved to {os.path.basename(mpath)}")
        if "firm" in mdf and len(mdf):
            top = mdf["firm"].value_counts().head(12)
            st.caption("Most-contacted firms")
            st.bar_chart(top)

# ----------------------------- Tab 4: analytics -----------------------------
with tab_stats:
    adf = load_csv(MASTER_DEFAULT) if os.path.exists(MASTER_DEFAULT) else None
    if adf is None or not len(adf):
        st.info("Analytics appear once the master tracker has data.")
    else:
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Total contacts", len(adf))
        if "date_added" in adf:
            c2.metric("Added today",
                      int((adf["date_added"] == date.today().isoformat()).sum()))
        if "status" in adf:
            replied = int(adf["status"].isin(["Replied", "Interview",
                                              "Submitted", "Offer"]).sum())
            done = int((adf["status"] != "Draft created").sum())
            c3.metric("Replies (incl. later stages)", replied)
            c4.metric("Reply rate", f"{replied / done * 100:.0f}%" if done else "–",
                      help="Replies / rows that finished the cadence")

        colL, colR = st.columns(2)
        with colL:
            if "date_added" in adf:
                st.caption("Contacts added per day")
                per_day = adf.groupby("date_added").size().sort_index()
                st.line_chart(per_day)
            if "search_terms" in adf and adf["search_terms"].astype(str).str.strip().any():
                st.caption("Which search keywords produce contacts")
                terms = (adf["search_terms"].astype(str).str.split(",")
                         .explode().str.strip())
                st.bar_chart(terms[terms != ""].value_counts().head(12))
        with colR:
            if "status" in adf:
                st.caption("Pipeline status")
                st.bar_chart(adf["status"].astype(str).value_counts())
            if "firm" in adf:
                st.caption("Most-contacted firms")
                st.bar_chart(adf["firm"].astype(str).value_counts().head(12))

        if {"status", "firm"}.issubset(adf.columns):
            st.caption("Firms that actually reply (min 2 contacts)")
            g = adf.groupby("firm").agg(
                contacts=("status", "size"),
                replies=("status", lambda s: s.isin(
                    ["Replied", "Interview", "Submitted", "Offer"]).sum()))
            g = g[g["contacts"] >= 2]
            if len(g):
                g["reply %"] = (g["replies"] / g["contacts"] * 100).round(0)
                st.dataframe(g.sort_values(["reply %", "contacts"],
                                           ascending=False).head(20),
                             width="stretch")
            else:
                st.write("Not enough per-firm data yet.")
