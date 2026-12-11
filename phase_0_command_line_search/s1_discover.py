"""Step 1: download each podcast's RSS feed and pull out its show info.

For every podcast in data/podcasts.json this writes:
    data/{folder_name}/feed.xml   the raw RSS feed (downloaded)
    data/{folder_name}/show.json  title, description, image, link (parsed from feed.xml)

Run from the repo root:
    python phase_0_command_line_search/s1_discover.py
"""

import html
import json
import re
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

# Paths are relative to this file, so the script works no matter where it's run from.
REPO_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = REPO_ROOT / "data"
PODCASTS_FILE = DATA_DIR / "podcasts.json"

# Some feed hosts reject Python's default User-Agent, so send a generic one.
HEADERS = {"User-Agent": "podcast-feed-downloader/1.0"}
TIMEOUT_SECONDS = 60

# ElementTree writes namespaced tags as {namespace-url}tag, e.g. <itunes:image>.
ITUNES_NS = "{http://www.itunes.com/dtds/podcast-1.0.dtd}"


# ---------- Step A: download feed.xml ----------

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


def fetch_and_save_feed(name, url):
    """Download one podcast's feed into data/{name}/feed.xml. Returns True on success."""
    if not url:
        print(f"[skip] {name}: no feed_url")
        return False

    try:
        content = download_feed(url)
    except Exception as e:
        # Keep going so one bad feed doesn't stop the others.
        print(f"[fail] {name}: download failed: {e}")
        return False

    feed_path = save_feed(content, DATA_DIR / name)
    print(f"[ok]   {name}: {len(content):,} bytes -> {feed_path.relative_to(REPO_ROOT)}")
    return True


# ---------- Step B: feed.xml -> show.json (no network) ----------

def strip_html(text):
    """Remove HTML tags, keeping <p> and <br> breaks as newlines."""
    if not text:
        return ""
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"</p\s*>", "\n\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", "", text)  # drop every other tag
    # Unescape *after* removing tags, so an escaped "&lt;b&gt;" in the text
    # becomes a literal "<b>" instead of being mistaken for a tag.
    text = html.unescape(text)
    # Tidy whitespace: trim each line, and allow at most one blank line in a row.
    text = "\n".join(line.strip() for line in text.splitlines())
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def parse_show_info(channel):
    """Return the show's title, description, image and link from the <channel> element."""
    # Prefer <itunes:image href="...">: Apple requires it, so podcast feeds almost
    # always have it. Fall back to the plain RSS <image><url>.
    image = ""
    itunes_image = channel.find(f"{ITUNES_NS}image")
    if itunes_image is not None:
        image = itunes_image.get("href", "")
    if not image:
        image = channel.findtext("image/url", default="")

    return {
        "title": channel.findtext("title", default="").strip(),
        "description": strip_html(channel.findtext("description", default="")),
        "image": image.strip(),
        "link": channel.findtext("link", default="").strip(),
    }


def write_json(data, path):
    """Write data to path as pretty-printed UTF-8 JSON."""
    with open(path, "w", encoding="utf-8") as f:
        # ensure_ascii=False keeps characters like ’ and ¿ readable instead of ’.
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")


def write_show_json(name):
    """Read data/{name}/feed.xml (no network) and write data/{name}/show.json."""
    folder = DATA_DIR / name
    feed_path = folder / "feed.xml"

    # An empty feed.xml is the placeholder from `touch`: nothing to parse yet.
    if not feed_path.exists() or feed_path.stat().st_size == 0:
        print(f"[skip] {name}: no feed.xml to parse")
        return

    try:
        channel = ET.parse(feed_path).getroot().find("channel")
    except ET.ParseError as e:
        print(f"[fail] {name}: feed.xml is not valid XML: {e}")
        return
    if channel is None:
        print(f"[fail] {name}: feed.xml has no <channel> element")
        return

    show = parse_show_info(channel)
    show_path = folder / "show.json"
    write_json(show, show_path)
    print(f"[ok]   {name}: \"{show['title']}\" -> {show_path.relative_to(REPO_ROOT)}")


# ---------- Run all steps ----------

def process_podcast(podcast):
    """Run every step for one podcast: download feed.xml, then write show.json."""
    name = podcast["folder_name"]
    fetch_and_save_feed(name, podcast.get("feed_url", ""))
    # Runs even if the download failed, so an older feed.xml still gets parsed.
    write_show_json(name)


def main():
    podcasts = load_podcasts(PODCASTS_FILE)
    for podcast in podcasts:
        process_podcast(podcast)


if __name__ == "__main__":
    main()
