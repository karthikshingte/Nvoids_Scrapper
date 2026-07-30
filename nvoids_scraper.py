#!/usr/bin/env python3
"""
nvoids.com job scraper
----------------------
Searches nvoids.com for a keyword, keeps only jobs posted in the last N hours,
and saves the job title plus every email address found on each job page
(each email in its own CSV column).

Usage:
    python nvoids_scraper.py "java spring"
    python nvoids_scraper.py "ai engineer" --hours 24 --hotlist exclude --out jobs.csv

Notes:
- Emails on this site are Cloudflare-obfuscated; this script decodes them.
- Be polite: a small delay is added between requests. Don't hammer the site.
"""

import argparse
import csv
import json
import os
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import requests
from bs4 import BeautifulSoup

CONFIG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json")


def load_config():
    """Shared settings for the scraper and the app. Missing file = defaults."""
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


# ---------------- seen-jobs cache (incremental scraping) ----------------
def job_id_from_url(url):
    m = re.search(r"[?&]id=(\d+)", url)
    return m.group(1) if m else url


def load_cache(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_cache(path, cache, keep_days):
    """Persist the cache, dropping entries older than keep_days."""
    floor = (datetime.now() - timedelta(days=keep_days)).strftime("%Y-%m-%d")
    pruned = {k: v for k, v in cache.items() if v.get("seen", "") >= floor}
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(pruned, f)
    os.replace(tmp, path)

BASE = "https://nvoids.com"
SEARCH_URL = f"{BASE}/search_sph.jsp"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                  "AppleWebKit/537.36 (KHTML, like Gecko) "
                  "Chrome/124.0 Safari/537.36"
}
HOTLIST_MAP = {"include": "0", "exclude": "1", "only": "2"}

# Site's own / non-recruiter addresses we don't want in the output.
NOISE_EMAIL_DOMAINS = {"nvoids.com"}

# Jobs whose text contains any of these phrases are treated as W2-only and skipped.
# These are matched case-insensitively with flexible spacing. Add more via --skip.
DEFAULT_SKIP = [
    "no c2c", "no c2 c", "no corp to corp", "no corp-to-corp", "no corp 2 corp",
    "w2 only", "only w2", "w2 candidates only", "w2 position", "must be on w2",
    "w2 role", "strictly w2", "w2 employment", "no third party", "no third-party",
    "no third parties", "no vendors", "no sub vendors", "no subcontracting",
]

EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")
DATE_RE = re.compile(r"(\d{1,2}:\d{2}\s*[AP]M\s*\d{1,2}-[A-Za-z]{3}-\d{2})")
# US phone formats with separators or parens; avoids matching ids/zips/dates.
PHONE_RE = re.compile(
    r"(?<!\d)(?:\+?1[\s.\-]?)?(?:\(\d{3}\)\s?|\d{3}[\s.\-])\d{3}[\s.\-]\d{4}(?!\d)")


def extract_phones(text):
    """Return de-duplicated phone numbers found in page text (rare on nvoids)."""
    seen, out = set(), []
    for m in PHONE_RE.finditer(text):
        digits = re.sub(r"\D", "", m.group(0))
        if len(digits) in (10, 11) and digits.lstrip("1")[0] not in "01":
            if digits not in seen:
                seen.add(digits)
                out.append(m.group(0).strip())
    return out


def progress_bar(done, total, kept, start_time, width=28):
    """Print an in-place progress bar to the terminal (no extra packages)."""
    total = max(total, 1)
    frac = done / total
    filled = int(width * frac)
    bar = "#" * filled + "-" * (width - filled)
    elapsed = time.time() - start_time
    rate = done / elapsed if elapsed > 0 else 0
    eta = (total - done) / rate if rate > 0 else 0
    msg = (f"\r  [{bar}] {done}/{total} ({frac*100:4.0f}%)  "
           f"kept:{kept}  eta:{int(eta)//60:d}m{int(eta)%60:02d}s ")
    # Carriage return redraws the same line; flush so it shows immediately.
    sys.stderr.write(msg)
    sys.stderr.flush()


def cf_decode(hexstr):
    """Decode a Cloudflare data-cfemail / email-protection hex string."""
    try:
        raw = bytes.fromhex(hexstr)
        key = raw[0]
        return "".join(chr(b ^ key) for b in raw[1:])
    except Exception:
        return None


def extract_emails(soup, raw_html):
    """Return a de-duplicated, ordered list of real emails on the page."""
    found = []

    # 1) Cloudflare-obfuscated emails (the common case on this site)
    for span in soup.select("span.__cf_email__[data-cfemail]"):
        dec = cf_decode(span["data-cfemail"])
        if dec:
            found.append(dec)
    for a in soup.select('a[href*="/cdn-cgi/l/email-protection#"]'):
        h = a["href"].split("#", 1)[1]
        dec = cf_decode(h)
        if dec:
            found.append(dec)

    # 2) Plain-text emails anywhere in the HTML (body, mailto links, View-All links)
    found.extend(EMAIL_RE.findall(raw_html))

    # De-dupe (case-insensitive), preserve order, drop the site's own addresses
    seen, clean = set(), []
    for e in found:
        e = e.strip().strip(".")
        key = e.lower()
        domain = key.split("@")[-1]
        if key in seen or domain in NOISE_EMAIL_DOMAINS:
            continue
        seen.add(key)
        clean.append(e)
    return clean


def parse_post_date(raw_html):
    """Return a datetime from the 'hh:MM AM/PM dd-MMM-yy' stamp, or None."""
    m = DATE_RE.search(raw_html)
    if not m:
        return None
    stamp = re.sub(r"\s+", " ", m.group(1)).strip()
    try:
        return datetime.strptime(stamp, "%I:%M %p %d-%b-%y")
    except ValueError:
        return None


def search_jobs(session, keyword, hotlist):
    """POST the search and return list of (title, location, detail_url)."""
    resp = session.post(
        SEARCH_URL,
        data={"search_val": keyword, "hotlist": HOTLIST_MAP[hotlist]},
        headers=HEADERS,
        timeout=30,
    )
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")
    jobs = []
    for a in soup.select('a[href^="job_details.jsp"]'):
        row = a.find_parent("tr")
        cells = row.find_all("td") if row else []
        location = cells[1].get_text(strip=True) if len(cells) > 1 else ""
        jobs.append({
            "title": a.get_text(strip=True),
            "location": location,
            "url": BASE + "/" + a["href"],
        })
    if not jobs and "Invalid Page" in resp.text:
        raise RuntimeError(
            "nvoids returned 'Invalid Page' — the site is rate-limiting or "
            "blocking this IP right now. Wait a while, lower --workers, or "
            "switch to the Browser engine (nvoids_scraper_browser.py).")
    return jobs


_TLS = threading.local()


def get_session():
    """One persistent Session per worker thread = reused TCP/TLS connections."""
    if not hasattr(_TLS, "s"):
        _TLS.s = requests.Session()
        _TLS.s.headers.update(HEADERS)
    return _TLS.s


def fetch_job(session, url):
    """Fetch a job page; return (post_date, emails, text_for_matching, phones)."""
    resp = session.get(url, headers=HEADERS, timeout=30)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")
    # Visible text, lowercased with collapsed whitespace, for phrase matching.
    text = re.sub(r"\s+", " ", soup.get_text(" ")).lower()
    return (parse_post_date(resp.text), extract_emails(soup, resp.text),
            text, extract_phones(text))


def title_matches_keywords(title, keywords):
    """True if ALL words of at least one keyword appear in the title."""
    t = title.lower()
    for kw in keywords:
        words = [w for w in re.split(r"\W+", kw.lower()) if w]
        if words and all(re.search(rf"\b{re.escape(w)}", t) for w in words):
            return True
    return False


def matched_skip_phrase(text, skip_phrases):
    """Return the first skip phrase found in the text, or None."""
    for p in skip_phrases:
        # Normalize spacing in the phrase too, so 'no c2c' matches 'no  c2c'.
        if re.sub(r"\s+", " ", p.strip().lower()) in text:
            return p
    return None


def main():
    cfg = load_config()
    ap = argparse.ArgumentParser(description="Scrape recent nvoids.com jobs to CSV.")
    ap.add_argument("keyword", nargs="*", default=[],
                    help='One or more search keywords, e.g. "AI Engineer" "GenAI Architect". '
                         'If omitted, the "keywords" list in config.json is used.')
    ap.add_argument("--hours", type=int, default=cfg.get("hours", 24),
                    help="Keep jobs posted within the last N hours (default 24)")
    ap.add_argument("--hotlist", choices=HOTLIST_MAP, default=cfg.get("hotlist", "exclude"),
                    help="include / exclude / only hotlists (default exclude)")
    ap.add_argument("--out", default=None, help="Output CSV path")
    ap.add_argument("--limit", type=int, default=0,
                    help="Stop after N detail pages (0 = no limit; useful for testing)")
    ap.add_argument("--delay", type=float, default=cfg.get("delay", 0.5),
                    help="Seconds each worker waits after a request (be polite)")
    ap.add_argument("--workers", type=int, default=cfg.get("workers", 8),
                    help="Number of parallel fetchers (default 8; keep it modest)")
    ap.add_argument("--skip", nargs="*", default=cfg.get("skip_extra", []), metavar="PHRASE",
                    help='Extra phrases that mark a job to skip (added to the '
                         'built-in W2-only list), e.g. --skip "usc only" "1099 only"')
    ap.add_argument("--no-default-skip", action="store_true",
                    help="Turn off the built-in W2-only skip list (use only --skip phrases)")
    ap.add_argument("--strict", action="store_true", default=cfg.get("strict", False),
                    help="Keep only jobs whose TITLE matches one of your keywords "
                         "(all words of a keyword must appear in the title)")
    ap.add_argument("--no-cache", action="store_true",
                    help="Ignore the seen-jobs cache and fetch everything again")
    ap.add_argument("--cache-file", default=cfg.get("cache_file", "seen_cache.json"),
                    help="Path of the seen-jobs cache (default seen_cache.json)")
    args = ap.parse_args()

    keywords = args.keyword or cfg.get("keywords", [])
    if not keywords:
        ap.error("no keywords given (pass them on the command line or put a "
                 '"keywords" list in config.json)')

    # Build the active skip list: built-in defaults (unless disabled) plus user phrases.
    skip_phrases = ([] if args.no_default_skip else list(DEFAULT_SKIP)) + args.skip

    if args.out:
        out = args.out
    elif len(keywords) == 1:
        out = f"nvoids_{re.sub(r'[^a-z0-9]+','_',keywords[0].lower())}.csv"
    else:
        out = "nvoids_jobs.csv"
    cutoff = datetime.now() - timedelta(hours=args.hours)

    session = requests.Session()

    # 1) Search every keyword, collecting unique jobs by URL.
    #    If several keywords surface the same job, we remember all of them.
    #    We also keep each keyword's ordered list: nvoids returns newest-first,
    #    which lets us stop early once we're past the time window.
    found = {}      # url -> {title, location, url, terms:set}
    kw_lists = []   # [(kw, [url, url, ...]) ...] in site order (newest first)
    for kw in keywords:
        print(f"Searching '{kw}' (hotlist={args.hotlist}) ...", file=sys.stderr)
        try:
            jobs = search_jobs(session, kw, args.hotlist)
        except Exception as e:
            print(f"  ! search failed for '{kw}': {e}", file=sys.stderr)
            continue
        print(f"  {len(jobs)} listings returned.", file=sys.stderr)
        urls = []
        for j in jobs:
            entry = found.setdefault(j["url"], {**j, "terms": set()})
            entry["terms"].add(kw)
            urls.append(j["url"])
        kw_lists.append((kw, urls))

    print(f"{len(found)} unique jobs across {len(keywords)} search(es). "
          f"Fetching detail pages ...", file=sys.stderr)

    # 2) Fetch job pages in parallel — per keyword, in order, chunk by chunk.
    #    nvoids lists newest first, so when a whole chunk is older than the
    #    cutoff we stop that keyword instead of fetching hundreds of stale pages.
    #    Jobs already in the seen-cache are skipped entirely (their cached
    #    posted-dates still feed the early-stop check).
    cache = {} if args.no_cache else load_cache(args.cache_file)
    cache_days = max(int(cfg.get("cache_days", 14)), args.hours // 24 + 2)
    today_str = datetime.now().strftime("%Y-%m-%d")

    total = len(found)
    start = time.time()
    rows, max_emails, checked, skipped_w2, skipped_title = [], 0, 0, 0, 0
    cache_hits = 0
    processed = set()
    hit_limit = False

    def worker(j):
        s = get_session()               # persistent per-thread connection
        last_err = None
        for attempt in (1, 2):          # one retry on transient failures
            try:
                result = fetch_job(s, j["url"])
                break
            except Exception as e:
                last_err = e
                if attempt == 1:
                    time.sleep(1.5)
        else:
            raise last_err
        time.sleep(args.delay)          # per-worker politeness pause
        return j, result

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        for kw, urls in kw_lists:
            stopped_early = False
            for i in range(0, len(urls), args.workers):
                chunk_urls = [u for u in urls[i:i + args.workers]
                              if u not in processed]
                processed.update(chunk_urls)
                chunk_dates, to_fetch = [], []
                # Split the chunk: cached jobs are counted without fetching.
                for u in chunk_urls:
                    ent = cache.get(job_id_from_url(u))
                    if ent is not None:
                        checked += 1
                        cache_hits += 1
                        if ent.get("posted"):
                            try:
                                chunk_dates.append(
                                    datetime.strptime(ent["posted"], "%Y-%m-%d %H:%M"))
                            except ValueError:
                                pass
                        progress_bar(checked, total, len(rows), start)
                    else:
                        to_fetch.append(found[u])
                if args.limit:
                    to_fetch = to_fetch[:max(0, args.limit - (checked - cache_hits))]
                    if not to_fetch and checked - cache_hits >= args.limit:
                        hit_limit = True
                        break
                for fut in [pool.submit(worker, j) for j in to_fetch]:
                    try:
                        j, (post_date, emails, text, phones) = fut.result()
                    except Exception as e:
                        checked += 1
                        sys.stderr.write(f"\r  ! skip: {e}\n")
                        progress_bar(checked, total, len(rows), start)
                        continue
                    checked += 1
                    if post_date:
                        chunk_dates.append(post_date)
                    # Remember this job so tomorrow's run skips it.
                    cache[job_id_from_url(j["url"])] = {
                        "posted": post_date.strftime("%Y-%m-%d %H:%M") if post_date else "",
                        "seen": today_str,
                    }
                    hit = matched_skip_phrase(text, skip_phrases)
                    in_window = not (post_date and post_date < cutoff)
                    off_title = args.strict and not title_matches_keywords(
                        j["title"], keywords)
                    if hit or off_title:
                        skipped_w2 += hit is not None
                        skipped_title += off_title
                    elif in_window:
                        max_emails = max(max_emails, len(emails))
                        rows.append({
                            "job_title": j["title"],
                            "location": j["location"],
                            "posted": post_date.strftime("%Y-%m-%d %H:%M") if post_date else "",
                            "search_terms": ", ".join(sorted(j["terms"])),
                            "url": j["url"],
                            "phones": " | ".join(phones),
                            "emails": emails,
                        })
                    progress_bar(checked, total, len(rows), start)
                # Every dated job in this chunk is older than the window ->
                # everything further down this keyword's list is older still.
                if chunk_dates and all(d < cutoff for d in chunk_dates):
                    stopped_early = True
                    break
            if stopped_early:
                sys.stderr.write(f"\r  '{kw}': reached listings older than "
                                 f"{args.hours}h — stopped early.{' ' * 20}\n")
            if hit_limit:
                break
    if not args.no_cache:
        save_cache(args.cache_file, cache, cache_days)
    sys.stderr.write("\n")  # finish the progress line
    if cache_hits:
        print(f"Skipped {cache_hits} already-seen jobs via cache "
              f"({args.cache_file}).", file=sys.stderr)
    if checked < total:
        print(f"Checked {checked} of {total} listings "
              f"(skipped {total - checked} older ones without fetching).",
              file=sys.stderr)

    # Results arrive in completion order; sort newest-posted first for the CSV.
    rows.sort(key=lambda r: r["posted"], reverse=True)

    # Write CSV with one column per email
    headers = ["job_title", "location", "posted", "search_terms", "url", "phones"] + \
              [f"email_{i+1}" for i in range(max_emails)]
    with open(out, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(headers)
        for r in rows:
            w.writerow([r["job_title"], r["location"], r["posted"],
                        r["search_terms"], r["url"], r["phones"]]
                       + r["emails"]
                       + [""] * (max_emails - len(r["emails"])))

    extra = f", {skipped_title} off-keyword titles" if args.strict else ""
    print(f"Done. {len(rows)} recent jobs -> {out}"
          f"  (skipped {skipped_w2} as W2-only/excluded{extra})", file=sys.stderr)


if __name__ == "__main__":
    main()
