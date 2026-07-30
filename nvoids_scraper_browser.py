#!/usr/bin/env python3
"""
nvoids_scraper_browser.py (v2) — Selenium version for when the plain requests
scraper gets 403'd. Drives real Chrome so requests carry a browser fingerprint.

WHAT'S NEW IN v2 (speed + parity with the requests scraper):
- Job pages are fetched in PARALLEL BATCHES from inside the page using the
  browser's own fetch() (Promise.all). No full page render per job -> many
  times faster than driver.get() per page, while still using Chrome's
  cookies/fingerprint that got you past the 403.
- W2-only / "no C2C" skip filter (same list as nvoids_scraper.py, plus --skip).
- Progress bar with ETA (same as the requests version).
- CSV sorted newest-first.

Usage (same as before):
    python nvoids_scraper_browser.py "AI Engineer" "Data Engineer" --hours 24
    python nvoids_scraper_browser.py "AI Engineer" --batch 12 --headless
"""
import argparse
import csv
import re
import sys
import time
from datetime import datetime, timedelta

from bs4 import BeautifulSoup
from selenium import webdriver
from selenium.webdriver.chrome.options import Options

# Reuse everything already tested in the requests scraper (no rewrite).
from nvoids_scraper import (extract_emails, parse_post_date, matched_skip_phrase,
                            progress_bar, DEFAULT_SKIP, BASE, SEARCH_URL, HOTLIST_MAP,
                            load_config)


def make_driver(headless=False):
    opts = Options()
    if headless:
        opts.add_argument("--headless=new")
    opts.add_argument("--window-size=1300,950")
    opts.add_argument("--disable-blink-features=AutomationControlled")
    opts.add_experimental_option("excludeSwitches", ["enable-automation"])
    opts.add_experimental_option("useAutomationExtension", False)
    d = webdriver.Chrome(options=opts)        # Selenium Manager auto-gets the driver
    d.set_script_timeout(120)                 # batches need more headroom
    d.execute_cdp_cmd("Page.addScriptToEvaluateOnNewDocument", {
        "source": "Object.defineProperty(navigator,'webdriver',{get:()=>undefined})"
    })
    return d


# POST the search from inside the page (carries cookies/headers/fingerprint).
_JS_POST = """
const done = arguments[arguments.length - 1];
const kw = arguments[0], hot = arguments[1], url = arguments[2];
fetch(url, {
  method: 'POST',
  headers: {'Content-Type': 'application/x-www-form-urlencoded'},
  body: 'search_val=' + encodeURIComponent(kw) + '&hotlist=' + hot
}).then(r => r.text()).then(t => done(t)).catch(e => done('ERR:' + e));
"""

# Fetch a BATCH of job-detail URLs in parallel with the page's own fetch().
# Returns an array of HTML strings ('ERR:...' for failures), same order as input.
_JS_BATCH = """
const done = arguments[arguments.length - 1];
const urls = arguments[0];
Promise.all(urls.map(u =>
  fetch(u).then(r => r.text()).catch(e => 'ERR:' + e)
)).then(done);
"""


def search_jobs_browser(driver, keyword, hotlist):
    html = driver.execute_async_script(_JS_POST, keyword, HOTLIST_MAP[hotlist], SEARCH_URL)
    if html.startswith("ERR:"):
        raise RuntimeError(html)
    soup = BeautifulSoup(html, "html.parser")
    jobs = []
    for a in soup.select('a[href^="job_details.jsp"]'):
        row = a.find_parent("tr")
        cells = row.find_all("td") if row else []
        location = cells[1].get_text(strip=True) if len(cells) > 1 else ""
        jobs.append({"title": a.get_text(strip=True), "location": location,
                     "url": BASE + "/" + a["href"]})
    return jobs


def parse_job_html(html):
    """Same outputs as nvoids_scraper.fetch_job, but from an HTML string."""
    soup = BeautifulSoup(html, "html.parser")
    text = re.sub(r"\s+", " ", soup.get_text(" ")).lower()
    return parse_post_date(html), extract_emails(soup, html), text


def main():
    cfg = load_config()
    ap = argparse.ArgumentParser(description="Scrape nvoids via a real browser (parallel).")
    ap.add_argument("keyword", nargs="+")
    ap.add_argument("--hours", type=int, default=cfg.get("hours", 24))
    ap.add_argument("--hotlist", choices=HOTLIST_MAP, default=cfg.get("hotlist", "exclude"))
    ap.add_argument("--out", default=None)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--batch", type=int, default=10,
                    help="Job pages fetched in parallel per batch (default 10)")
    ap.add_argument("--delay", type=float, default=0.8,
                    help="Pause between batches, seconds")
    ap.add_argument("--headless", action="store_true")
    ap.add_argument("--skip", nargs="*", default=[], metavar="PHRASE",
                    help="Extra skip phrases on top of the built-in W2-only list")
    ap.add_argument("--no-default-skip", action="store_true")
    args = ap.parse_args()

    skip_phrases = ([] if args.no_default_skip else list(DEFAULT_SKIP)) + args.skip
    keywords = args.keyword
    out = args.out or (f"nvoids_{re.sub(r'[^a-z0-9]+','_',keywords[0].lower())}.csv"
                       if len(keywords) == 1 else "nvoids_jobs.csv")
    cutoff = datetime.now() - timedelta(hours=args.hours)

    print("Launching Chrome…", file=sys.stderr)
    driver = make_driver(headless=args.headless)
    try:
        # Establish a session on the homepage first (cookies + same-origin fetch).
        driver.get(BASE + "/")
        time.sleep(2)
        print("If a challenge/CAPTCHA is shown, solve it in the window now. "
              "Continuing in 5s…", file=sys.stderr)
        time.sleep(5)

        found = {}
        for kw in keywords:
            print(f"Searching '{kw}'…", file=sys.stderr)
            try:
                for j in search_jobs_browser(driver, kw, args.hotlist):
                    found.setdefault(j["url"], {**j, "terms": set()})["terms"].add(kw)
            except Exception as e:
                print(f"  ! search failed for '{kw}': {e}", file=sys.stderr)

        all_jobs = list(found.values())
        if args.limit:
            all_jobs = all_jobs[:args.limit]
        total = len(all_jobs)
        print(f"{total} unique jobs. Fetching in batches of {args.batch}…", file=sys.stderr)

        rows, max_em, checked, skipped_w2 = [], 0, 0, 0
        start = time.time()
        for i in range(0, total, args.batch):
            chunk = all_jobs[i:i + args.batch]
            try:
                htmls = driver.execute_async_script(_JS_BATCH, [j["url"] for j in chunk])
            except Exception as e:
                sys.stderr.write(f"\r  ! batch failed ({e}); retrying once…\n")
                time.sleep(3)
                try:
                    htmls = driver.execute_async_script(_JS_BATCH, [j["url"] for j in chunk])
                except Exception as e2:
                    sys.stderr.write(f"\r  ! batch failed again, skipping {len(chunk)} jobs: {e2}\n")
                    checked += len(chunk)
                    progress_bar(checked, total, len(rows), start)
                    continue
            for j, html in zip(chunk, htmls):
                checked += 1
                if not isinstance(html, str) or html.startswith("ERR:"):
                    sys.stderr.write(f"\r  ! skip {j['url']}: {str(html)[:80]}\n")
                    continue
                post_date, emails, text = parse_job_html(html)
                hit = matched_skip_phrase(text, skip_phrases)
                in_window = not (post_date and post_date < cutoff)
                if hit:
                    skipped_w2 += 1
                elif in_window:
                    max_em = max(max_em, len(emails))
                    rows.append({"job_title": j["title"], "location": j["location"],
                                 "posted": post_date.strftime("%Y-%m-%d %H:%M") if post_date else "",
                                 "search_terms": ", ".join(sorted(j["terms"])),
                                 "url": j["url"], "emails": emails})
            progress_bar(checked, total, len(rows), start)
            time.sleep(args.delay)
        sys.stderr.write("\n")

        rows.sort(key=lambda r: r["posted"], reverse=True)
        headers = ["job_title", "location", "posted", "search_terms", "url"] + \
                  [f"email_{i+1}" for i in range(max_em)]
        with open(out, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(headers)
            for r in rows:
                w.writerow([r["job_title"], r["location"], r["posted"],
                            r["search_terms"], r["url"]] + r["emails"]
                           + [""] * (max_em - len(r["emails"])))
        print(f"Done. {len(rows)} recent jobs -> {out}"
              f"  (skipped {skipped_w2} as W2-only/excluded)", file=sys.stderr)
    finally:
        driver.quit()


if __name__ == "__main__":
    main()
