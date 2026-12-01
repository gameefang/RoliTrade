"""Whether a newer RoliTrade is out on GitHub. Checked when RoliTrade starts and every few hours while it runs; the
app then shows a popup (once per version) and a notice on the Dashboard, both linking to the release page. Nothing
is downloaded or installed: you get the new RoliTrade.exe from GitHub and replace the old one yourself.

The check asks GitHub's public API (no account, nothing about you is sent), not the RoliTrade server."""
import threading
import time

import requests

import config

LATEST_URL = "https://api.github.com/repos/gameefang/RoliTrade/releases/latest"
PAGE_PREFIX = "https://github.com/gameefang/RoliTrade/releases/"  # a release link must point here to be shown
CHECK_SECONDS = 6 * 3600
NOTES_CHARS = 1500

latest = None  # {"version", "url", "notes"} of the newest release when it's newer than this RoliTrade


def version_tuple(v):
    """(1, 3, 2) for "v1.3.2" or "1.3.2"; None if it isn't a version number."""
    try:
        return tuple(int(x) for x in str(v).strip().lstrip("vV").split("."))
    except ValueError:
        return None


def check():
    """The newest GitHub release if it's newer than this RoliTrade, else None. Network trouble counts as nothing newer."""
    try:
        r = requests.get(LATEST_URL, headers={"Accept": "application/vnd.github+json", "User-Agent": "RoliTrade"},
                         timeout=15)
        rel = r.json() if r.ok else {}
    except (requests.RequestException, ValueError):
        return None
    if not isinstance(rel, dict):
        return None
    version, url = version_tuple(rel.get("tag_name", "")), str(rel.get("html_url", ""))
    if not version or not url.startswith(PAGE_PREFIX) or version <= version_tuple(config.VERSION):
        return None
    return {"version": ".".join(map(str, version)), "url": url, "notes": str(rel.get("body") or "")[:NOTES_CHARS]}


def start(log):
    """Check now and then every CHECK_SECONDS, in the background."""
    def run():
        global latest
        while True:
            found = check()
            if found and (latest is None or found["version"] != latest["version"]):
                log.info(f"RoliTrade {found['version']} is out: {found['url']}")
            if found:
                latest = found
            time.sleep(CHECK_SECONDS)

    threading.Thread(target=run, daemon=True).start()
