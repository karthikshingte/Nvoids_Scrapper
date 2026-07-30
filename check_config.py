#!/usr/bin/env python3
"""
check_config.py — validates that config.json and the .env secrets file have
everything each script needs. Fails with a clear, specific message instead of
a downstream KeyError or a silently-wrong default.

Run it any time:
    python check_config.py
Or check just one script:
    python check_config.py app.py
"""
import json
import os
import sys

# Windows consoles default to cp1252, which can't encode the checkmarks
# below and would crash with UnicodeEncodeError on a plain `python
# check_config.py` run. UTF-8 stdout is available on Python 3.7+; silently
# skip on anything that doesn't support it rather than fail here.
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(HERE, "config.json")
ENV_PATH = os.path.join(os.path.expanduser("~"), ".nvoids", ".env")

# config.json keys each entry point reads. Every script has a fallback
# default for these (cfg.get(key, default)), so a missing key won't crash —
# but you probably meant to set it, so we flag it.
REQUIRED_CONFIG_KEYS = {
    "nvoids_scraper.py": ["keywords", "hours", "workers", "delay", "skip_extra",
                          "hotlist", "cache_file"],
    "nvoids_scraper_browser.py": ["hours", "hotlist"],
    "update_tracker.py": ["master"],
    "app.py": ["master"],
    "sheet_sync.py": ["master"],
}

# .env keys required for the Google Sheet webhook (push/pull). Only app.py
# and sheet_sync.py use these — everything else works with no .env at all.
REQUIRED_ENV_KEYS = ["WEBHOOK_URL", "WEBHOOK_TOKEN"]
SCRIPTS_NEEDING_ENV = {"app.py", "sheet_sync.py"}


def load_config():
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def check_env_setup():
    """Return a list of problems with the .env file (never prints values)."""
    if not os.path.exists(ENV_PATH):
        return [
            f"No .env file found at {ENV_PATH}",
            "First-time setup:",
            f'  1. Create the folder:  mkdir "{os.path.dirname(ENV_PATH)}"',
            f'  2. Copy .env.example (in this folder) to "{ENV_PATH}"',
            "  3. Fill in WEBHOOK_URL and WEBHOOK_TOKEN with your real values",
            "  (webhook push/pull features just stay hidden until this exists —",
            "   that's fine if you don't use them)",
        ]
    found = {}
    with open(ENV_PATH, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            found[key.strip()] = value.strip()
    problems = []
    for key in REQUIRED_ENV_KEYS:
        if not found.get(key):
            problems.append(f"{ENV_PATH} is missing or has an empty '{key}'")
    return problems


def check_script(script_name, cfg):
    """Return a list of problems for one script's required config/env keys."""
    problems = [
        f"config.json is missing key '{key}' (needed by {script_name})"
        for key in REQUIRED_CONFIG_KEYS.get(script_name, [])
        if key not in cfg
    ]
    if script_name in SCRIPTS_NEEDING_ENV:
        problems.extend(check_env_setup())
    return problems


def main():
    cfg = load_config()
    if not cfg:
        print(f"⚠  Could not read {CONFIG_PATH} (missing or invalid JSON).")
        sys.exit(1)

    targets = sys.argv[1:] or list(REQUIRED_CONFIG_KEYS.keys())
    total_problems = 0
    for script_name in targets:
        if script_name not in REQUIRED_CONFIG_KEYS:
            print(f"⚠  Unknown script '{script_name}' — expected one of: "
                  f"{', '.join(REQUIRED_CONFIG_KEYS)}")
            total_problems += 1
            continue
        problems = check_script(script_name, cfg)
        if problems:
            print(f"❌ {script_name}:")
            for p in problems:
                print(f"     {p}")
            total_problems += len(problems)
        else:
            print(f"✅ {script_name}: config OK")

    if total_problems:
        sys.exit(1)


if __name__ == "__main__":
    main()
