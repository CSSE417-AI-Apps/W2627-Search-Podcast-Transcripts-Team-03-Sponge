"""Step 1: download each podcast's RSS feed and pull out its show and episode info.

For every podcast in data/podcasts.json this writes:
    data/{folder_name}/feed.xml       the raw RSS feed (downloaded)
    data/{folder_name}/show.json      title, description, image, link (parsed from feed.xml)
    data/{folder_name}/episodes.json  one entry per episode, oldest first (parsed from feed.xml)

Run from the repo root:
    python phase_0_command_line_search/s1_discover.py
"""

import hashlib
import html
import json
import re
import urllib.request
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from datetime import timezone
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
PODCAST_NS = "{https://podcastindex.org/namespace/1.0}"  # <podcast:transcript>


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


def load_channel(name):
    """Parse data/{name}/feed.xml (no network) and return its <channel>, or None."""
    feed_path = DATA_DIR / name / "feed.xml"

    # An empty feed.xml is the placeholder from `touch`: nothing to parse yet.
    if not feed_path.exists() or feed_path.stat().st_size == 0:
        print(f"[skip] {name}: no feed.xml to parse")
        return None

    try:
        channel = ET.parse(feed_path).getroot().find("channel")
    except ET.ParseError as e:
        print(f"[fail] {name}: feed.xml is not valid XML: {e}")
        return None
    if channel is None:
        print(f"[fail] {name}: feed.xml has no <channel> element")
    return channel


def write_show_json(name, channel):
    """Write data/{name}/show.json from an already-parsed <channel>."""
    show = parse_show_info(channel)
    show_path = DATA_DIR / name / "show.json"
    write_json(show, show_path)
    print(f"[ok]   {name}: \"{show['title']}\" -> {show_path.relative_to(REPO_ROOT)}")


# ---------- Step C: feed.xml -> episodes.json (no network) ----------

def make_filename(guid):
    """Return a short, stable, filesystem-safe name for an episode, derived from its guid."""
    # Hashing means odd characters in a guid (/, :, spaces) can never reach a filename,
    # and the same guid always gives the same name on every run.
    return hashlib.blake2b(guid.encode("utf-8"), digest_size=8).hexdigest()


def parse_pub_date(text):
    """Parse an RSS <pubDate> (RFC 2822) into a timezone-aware datetime, or None."""
    if not text:
        return None
    try:
        dt = parsedate_to_datetime(text.strip())
    except (TypeError, ValueError):
        return None
    # A "-0000" offset parses as a naive datetime; treat it as UTC so every
    # date can be compared with every other one when sorting.
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def parse_duration(text):
    """Convert <itunes:duration> ("4239", "64:46" or "01:04:46") to whole seconds, or None."""
    if not text or not text.strip():
        return None
    try:
        seconds = 0
        # "01:04:46" -> [1, 4, 46]: each step multiplies what came before by 60.
        for part in text.strip().split(":"):
            seconds = seconds * 60 + float(part)
        return int(seconds)
    except ValueError:
        return None


def find_vtt_url(item):
    """Return the URL of the item's WebVTT transcript, or None if it has none."""
    for transcript in item.findall(f"{PODCAST_NS}transcript"):
        if transcript.get("type", "").strip().lower() == "text/vtt":
            return transcript.get("url")
    return None


def parse_episode(item, guid, pub_date):
    """Build the episodes.json dict for one <item>."""
    enclosure = item.find("enclosure")  # the audio file
    return {
        "guid": guid,
        "filename": make_filename(guid),
        "title": (item.findtext("title") or "").strip(),
        # The date as written in the feed's own timezone, e.g. "2026-12-10".
        "date": pub_date.date().isoformat(),
        "description": strip_html(item.findtext("description")),
        "audio_url": enclosure.get("url") if enclosure is not None else None,
        "audio_type": enclosure.get("type") if enclosure is not None else None,
        "duration_seconds": parse_duration(item.findtext(f"{ITUNES_NS}duration")),
        "vtt_url": find_vtt_url(item),
    }


def parse_episodes(channel, name):
    """Return every episode in the <channel> as a dict, oldest first.

    Skips trailers, and episodes with a missing or duplicate guid (with a warning).
    """
    episodes = []  # (pub_date, episode) pairs, so we can sort by the full timestamp
    seen_guids = set()

    for item in channel.findall("item"):
        title = (item.findtext("title") or "").strip()

        episode_type = (item.findtext(f"{ITUNES_NS}episodeType") or "").strip().lower()
        if episode_type == "trailer":
            continue  # skipped on purpose, so no warning

        guid = (item.findtext("guid") or "").strip()
        if not guid:
            print(f"[warn] {name}: skipping episode with no guid: {title!r}")
            continue
        if guid in seen_guids:
            # Feeds are newest first, so this keeps the newest copy.
            print(f"[warn] {name}: skipping duplicate guid {guid!r}: {title!r}")
            continue
        seen_guids.add(guid)

        # Skip rather than write a null date, so "date" is always a "YYYY-MM-DD" string.
        pub_date = parse_pub_date(item.findtext("pubDate"))
        if pub_date is None:
            print(f"[warn] {name}: skipping episode with no valid pubDate: {title!r}")
            continue
        episodes.append((pub_date, parse_episode(item, guid, pub_date)))

    # Sort by the full timestamp, not the date string, so two episodes on the same
    # day stay in the right order.
    episodes.sort(key=lambda pair: pair[0])
    return [episode for _, episode in episodes]


def write_episodes_json(name, channel):
    """Write data/{name}/episodes.json from an already-parsed <channel>."""
    episodes = parse_episodes(channel, name)
    episodes_path = DATA_DIR / name / "episodes.json"
    write_json(episodes, episodes_path)
    print(f"[ok]   {name}: {len(episodes)} episodes -> {episodes_path.relative_to(REPO_ROOT)}")


# ---------- Run all steps ----------

def process_podcast(podcast):
    """Run every step for one podcast: download feed.xml, then write show.json and episodes.json."""
    name = podcast["folder_name"]
    fetch_and_save_feed(name, podcast.get("feed_url", ""))

    # Runs even if the download failed, so an older feed.xml still gets parsed.
    channel = load_channel(name)
    if channel is None:
        return
    write_show_json(name, channel)
    write_episodes_json(name, channel)


def main():
    podcasts = load_podcasts(PODCASTS_FILE)
    for podcast in podcasts:
        process_podcast(podcast)


if __name__ == "__main__":
    main()
