""""Step 1: download each podcast's RSS feed into data/{folder_name}/feed.xml.

Run from the repo root:
    python phase_0_command_line_search/s1_discover.py
"""

import json
import urllib.request
from pathlib import Path

# Paths are relative to this file, so the script works no matter where it's run from.
REPO_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = REPO_ROOT / "data"
PODCASTS_FILE = DATA_DIR / "podcasts.json"

# Some feed hosts reject Python's default User-Agent, so send a generic one.
HEADERS = {"User-Agent": "podcast-feed-downloader/1.0"}
TIMEOUT_SECONDS = 60


def load_podcasts(path):
    """Read the list of podcasts from podcasts.json."""
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def download_feed(url):
    """Fetch a feed URL and return the raw bytes (raises on HTTP errors)."""
    request = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
        return response.read()


def save_feed(content, folder):
    """Write feed bytes to folder/feed.xml, creating the folder if needed."""
    folder.mkdir(parents=True, exist_ok=True)
    feed_path = folder / "feed.xml"
    # Write to a temp file first, then swap it in, so a crash mid-write
    # never leaves a half-written feed.xml behind.
    tmp_path = feed_path.with_suffix(".xml.tmp")
    tmp_path.write_bytes(content)
    tmp_path.replace(feed_path)
    return feed_path


def main():
    podcasts = load_podcasts(PODCASTS_FILE)
    failures = 0

    for podcast in podcasts:
        name = podcast["folder_name"]
        url = podcast.get("feed_url", "")

        if not url:
            print(f"[skip] {name}: no feed_url")
            continue

        try:
            content = download_feed(url)
        except Exception as e:
            # Keep going so one bad feed doesn't stop the others.
            print(f"[fail] {name}: {e}")
            failures += 1
            continue

        feed_path = save_feed(content, DATA_DIR / name)
        print(f"[ok]   {name}: {len(content):,} bytes -> {feed_path.relative_to(REPO_ROOT)}")

    print(f"\nDone: {len(podcasts) - failures} ok/skipped, {failures} failed.")


if __name__ == "__main__":
    main()
