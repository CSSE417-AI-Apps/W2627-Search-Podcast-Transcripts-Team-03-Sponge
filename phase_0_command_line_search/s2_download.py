"""Step 2: download one source file per episode: its VTT captions if it has them, else its audio.

For every episode in data/{folder_name}/episodes.json this writes one of:
    data/{folder_name}/raw_transcripts/{filename}.vtt   if the episode has a vtt_url
    data/{folder_name}/audio/{filename}.{ext}           otherwise (s3 transcribes it with Whisper)

Never redoes work: an episode is skipped if transcripts/{filename}.json already exists,
or if its audio or VTT was already downloaded (unless --force).

Run from the repo root:
    python phase_0_command_line_search/s2_download.py                  # every podcast
    python phase_0_command_line_search/s2_download.py darknet-diaries  # one podcast
    python phase_0_command_line_search/s2_download.py --limit 2        # at most 2 downloads in total
    python phase_0_command_line_search/s2_download.py --force          # download again anyway
"""

import argparse
import json
import sys
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

# Paths are relative to this file, so the script works no matter where it's run from.
REPO_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = REPO_ROOT / "data"
PODCASTS_FILE = DATA_DIR / "podcasts.json"

# Some hosts reject Python's default User-Agent, so send a generic one.
HEADERS = {"User-Agent": "podcast-feed-downloader/1.0"}
TIMEOUT_SECONDS = 60          # max wait for the server to answer / send the next bytes
CHUNK_BYTES = 1024 * 1024     # stream 1 MB at a time, so a 100 MB mp3 never sits in memory

# The feed's <enclosure type="..."> tells us the audio format.
AUDIO_EXTENSIONS = {
    "audio/mpeg": ".mp3",
    "audio/mp3": ".mp3",
    "audio/x-m4a": ".m4a",
    "audio/m4a": ".m4a",
    "audio/mp4": ".m4a",
    "audio/aac": ".aac",
    "audio/ogg": ".ogg",
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
}


# ---------- Choosing podcasts ----------

def load_podcasts(path):
    """Read the list of podcasts from podcasts.json."""
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def select_podcasts(podcasts, name):
    """Return every podcast, or just the one named. An unknown name prints the valid ones and exits."""
    if name is None:
        return podcasts
    for podcast in podcasts:
        if podcast["folder_name"] == name:
            return [podcast]
    print(f"Unknown podcast {name!r}. Valid names (from data/podcasts.json):")
    for podcast in podcasts:
        print(f"  {podcast['folder_name']}")
    sys.exit(1)


# ---------- Deciding what each episode needs ----------

def audio_extension(episode):
    """Pick a file extension from audio_type, falling back to the URL's own extension, then .mp3."""
    audio_type = (episode.get("audio_type") or "").split(";")[0].strip().lower()
    if audio_type in AUDIO_EXTENSIONS:
        return AUDIO_EXTENSIONS[audio_type]
    suffix = Path(urlparse(episode.get("audio_url") or "").path).suffix.lower()
    return suffix if suffix in AUDIO_EXTENSIONS.values() else ".mp3"


def existing_audio(folder, filename):
    """Return a finished audio file for this episode (any extension), or None. Ignores .part files."""
    for path in (folder / "audio").glob(f"{filename}.*"):
        if path.suffix != ".part":
            return path
    return None


def episode_status(folder, episode, force):
    """Return "done" (already transcribed), "have" (source already downloaded) or "todo"."""
    if force:
        return "todo"
    filename = episode["filename"]
    # Check in this order: a finished transcript means we never need the source again.
    if (folder / "transcripts" / f"{filename}.json").exists():
        return "done"
    if (folder / "raw_transcripts" / f"{filename}.vtt").exists() or existing_audio(folder, filename):
        return "have"
    return "todo"


def download_target(folder, episode):
    """Return (kind, url, destination path) for an episode: its VTT if it has one, else its audio."""
    filename = episode["filename"]
    if episode.get("vtt_url"):
        return "vtt", episode["vtt_url"], folder / "raw_transcripts" / f"{filename}.vtt"
    return "audio", episode["audio_url"], folder / "audio" / f"{filename}{audio_extension(episode)}"


def plan_podcast(podcast, force):
    """Read one podcast's episodes.json and sort its episodes into skipped / bad / to-download.

    Returns a dict of counts and the list of episodes to download, or None if there is no episodes.json.
    """
    name = podcast["folder_name"]
    folder = DATA_DIR / name
    episodes_path = folder / "episodes.json"
    if not episodes_path.exists():
        print(f"[skip] {name}: no episodes.json, run s1_discover.py first")
        return None

    with open(episodes_path, encoding="utf-8") as f:
        episodes = json.load(f)

    plan = {"name": name, "folder": folder, "episodes": len(episodes),
            "skipped": 0, "failed": 0, "downloaded": 0, "bytes": 0, "todo": []}
    for episode in episodes:
        if not episode.get("vtt_url") and not episode.get("audio_url"):
            print(f"[warn] {name}: no vtt_url or audio_url, skipping: {episode.get('title')!r}")
            plan["failed"] += 1
            continue
        if episode_status(folder, episode, force) == "todo":
            plan["todo"].append(episode)
        else:
            plan["skipped"] += 1
    return plan


def apply_limit(plans, limit):
    """Cut each podcast's to-download list so the total is at most `limit`, shared round-robin.

    E.g. limit 5 over 3 podcasts gives 2/2/1. A podcast with fewer episodes left
    than its share gives the rest to the others.
    """
    if limit is None:
        return
    quotas = {plan["name"]: 0 for plan in plans}
    remaining = limit
    while remaining > 0:
        gave_any = False
        for plan in plans:
            if remaining > 0 and quotas[plan["name"]] < len(plan["todo"]):
                quotas[plan["name"]] += 1
                remaining -= 1
                gave_any = True
        if not gave_any:
            break  # every podcast is out of episodes to download
    for plan in plans:
        plan["todo"] = plan["todo"][:quotas[plan["name"]]]


# ---------- Downloading ----------

def download_file(url, dest):
    """Stream url to dest via a .part file, renamed only when complete. Returns bytes written."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    request = urllib.request.Request(url, headers=HEADERS)
    written = 0
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response, open(part, "wb") as f:
            while chunk := response.read(CHUNK_BYTES):
                f.write(chunk)
                written += len(chunk)
    except BaseException:
        # Includes Ctrl+C: never leave a half file behind. A rerun starts this one over.
        part.unlink(missing_ok=True)
        raise
    # The rename is the "commit": a file with the real name is always complete.
    part.replace(dest)
    return written


def format_size(num_bytes):
    """Return a short human-readable size like '41 KB' or '87.3 MB'."""
    if num_bytes < 1024 * 1024:
        return f"{num_bytes / 1024:.0f} KB"
    if num_bytes < 1024 ** 3:
        return f"{num_bytes / 1024 ** 2:.1f} MB"
    return f"{num_bytes / 1024 ** 3:.2f} GB"


def download_all(plans):
    """Download every planned episode, printing [i/total] progress. One failure never stops the run."""
    total = sum(len(plan["todo"]) for plan in plans)
    count = 0
    for plan in plans:
        for episode in plan["todo"]:
            count += 1
            kind, url, dest = download_target(plan["folder"], episode)
            prefix = f"[{count}/{total}] {plan['name']} {kind:<5} {episode['filename']}"
            started = time.time()
            try:
                size = download_file(url, dest)
            except Exception as e:  # bad URL, HTTP error, timeout, ...
                plan["failed"] += 1
                print(f"{prefix} FAILED: {e}  ({episode.get('title')!r})")
                continue
            plan["downloaded"] += 1
            plan["bytes"] += size
            print(f"{prefix} {format_size(size):>9} in {time.time() - started:5.1f}s  {episode.get('title')!r}")


# ---------- Summary ----------

def print_summary(plans, seconds):
    """Print one row per podcast, then total run time and GB downloaded."""
    header = f"{'podcast':<22}{'episodes':>9}{'downloaded':>12}{'skipped':>9}{'failed':>8}"
    print()
    print(header)
    print("-" * len(header))
    for p in plans:
        print(f"{p['name']:<22}{p['episodes']:>9}{p['downloaded']:>12}{p['skipped']:>9}{p['failed']:>8}")
    total_bytes = sum(p["bytes"] for p in plans)
    minutes, secs = divmod(int(seconds), 60)
    print()
    print(f"Run time: {minutes}m {secs}s")
    print(f"Downloaded this run: {total_bytes / 1024 ** 3:.3f} GB")


def parse_args():
    """Read the podcast name, --limit and --force from the command line."""
    parser = argparse.ArgumentParser(description="Download VTT captions or audio for each episode.")
    parser.add_argument("podcast", nargs="?", help="folder_name of one podcast in podcasts.json (default: all)")
    parser.add_argument("--limit", type=int, help="download at most N episodes in total, split across podcasts")
    parser.add_argument("--force", action="store_true", help="download again even if the file or transcript exists")
    args = parser.parse_args()
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be at least 1")
    return args


def main():
    args = parse_args()
    started = time.time()

    podcasts = select_podcasts(load_podcasts(PODCASTS_FILE), args.podcast)
    plans = [plan for podcast in podcasts if (plan := plan_podcast(podcast, args.force))]
    apply_limit(plans, args.limit)

    for plan in plans:
        print(f"{plan['name']}: {plan['episodes']} episodes, {plan['skipped']} already have a file, "
              f"{len(plan['todo'])} to download this run")
    print()

    try:
        download_all(plans)
    except KeyboardInterrupt:
        print("\nInterrupted. Rerun the same command to continue where it stopped.")
    print_summary(plans, time.time() - started)


if __name__ == "__main__":
    main()
