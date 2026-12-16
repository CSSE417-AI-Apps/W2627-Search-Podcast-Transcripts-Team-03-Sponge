"""Step 3: turn every downloaded episode into one timestamped transcript JSON.

For every episode in data/{folder_name}/episodes.json this reads the file s2 downloaded:
    data/{folder_name}/raw_transcripts/{filename}.vtt   captions: converted (fast)
    data/{folder_name}/audio/{filename}.{ext}           audio: transcribed with Whisper (slow)
and writes:
    data/{folder_name}/transcripts/{filename}.json

Run from the repo root:
    python phase_0_command_line_search/s3_transcribe.py
"""

import argparse
import html
import json
import platform
import re
import sys
import time
from pathlib import Path

# Paths are relative to this file, so the script works no matter where it's run from.
REPO_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = REPO_ROOT / "data"
PODCASTS_FILE = DATA_DIR / "podcasts.json"

# Whisper settings (the ones check_whisper.py tested).
WHISPER_MODEL = "large-v3-turbo"
WHISPER_SAMPLE_RATE = 16000        # Whisper works on 16 kHz audio
PROGRESS_EVERY_SECONDS = 10 * 60   # print a progress line every 10 minutes of audio

# A guess at seconds of audio transcribed per second of work, for print_estimate().
# Replace it once you've timed a real episode.
ESTIMATED_SPEED = 5.0

# What kind of work a job is.
KIND_VTT = "vtt"       # convert captions s2 downloaded
KIND_AUDIO = "audio"   # transcribe audio with Whisper

# Statuses. Jobs start PENDING and end SUCCEEDED or FAILED.
# Episodes with nothing to do go in non_jobs as ALREADY_DONE or NO_SOURCE.
PENDING = "pending"
SUCCEEDED = "succeeded"
FAILED = "failed"
ALREADY_DONE = "already done"
NO_SOURCE = "no source"

# Audio file extensions s2 can write (the values of its AUDIO_EXTENSIONS).
AUDIO_SUFFIXES = {".mp3", ".m4a", ".aac", ".ogg", ".wav"}


# ---------- Command line ----------

def parse_args():
    """Read the podcast name (optional), --limit and --force from the command line."""
    parser = argparse.ArgumentParser(description="Turn downloaded VTT captions and audio into transcript JSON.")
    # nargs="?" means zero or one name: args.podcast is that name, or None for "all podcasts".
    parser.add_argument("podcast", nargs="?", help="folder_name of one podcast in data/podcasts.json (default: all)")
    parser.add_argument("--limit", type=int, help="process at most N episodes in total (0 = only print the plan)")
    parser.add_argument("--force", action="store_true", help="transcribe again even if the transcript exists")
    args = parser.parse_args()
    if args.limit is not None and args.limit < 0:
        # parser.error prints the usage line and exits, just like argparse's own errors.
        parser.error("--limit cannot be negative")
    return args


def choose_podcasts(name):
    """Return every podcast in podcasts.json, or a one-item list with just the named one.

    An unknown name prints the valid names and exits.
    """
    with open(PODCASTS_FILE, encoding="utf-8") as f:
        podcasts = json.load(f)
    if name is None:
        return podcasts

    for podcast in podcasts:
        if podcast["folder_name"] == name:
            return [podcast]  # still a list, so main() can loop over it the same way either way

    print(f"Unknown podcast {name!r}. Valid names (from data/podcasts.json):")
    for podcast in podcasts:
        print(f"  {podcast['folder_name']}")
    sys.exit(1)


# ---------- Planning ----------

def find_audio(folder, filename):
    """Return the downloaded audio file for this episode (any of AUDIO_SUFFIXES), or None."""
    # glob finds e.g. audio/de479c8f448cbc9c.mp3 without us knowing the extension.
    # Checking the suffix skips s2's half-downloaded "*.mp3.part" files (their suffix is ".part").
    for path in (folder / "audio").glob(f"{filename}.*"):
        if path.suffix.lower() in AUDIO_SUFFIXES:
            return path
    return None


def plan_podcast(name, force, jobs, non_jobs):
    """Sort one podcast's episodes into jobs (work to do) and non_jobs (nothing to do), appending to both lists.

    Every entry is a dict with "podcast", "episode" (its dict from episodes.json) and "status".
    A job also has "kind" (KIND_VTT or KIND_AUDIO), "source" (the file to read) and "dest" (the JSON to write).
    """
    folder = DATA_DIR / name
    episodes_path = folder / "episodes.json"
    if not episodes_path.exists():
        print(f"[skip] {name}: no episodes.json, run s1_discover.py first")
        return
    with open(episodes_path, encoding="utf-8") as f:
        episodes = json.load(f)

    for episode in episodes:
        filename = episode["filename"]
        dest = folder / "transcripts" / f"{filename}.json"

        # 1. Already transcribed? Then there's nothing to do (unless --force).
        if dest.exists() and not force:
            non_jobs.append({"podcast": name, "episode": episode, "status": ALREADY_DONE})
            continue

        # 2. Pick a source. Captions win over audio: converting them is fast and they're human-checked.
        vtt = folder / "raw_transcripts" / f"{filename}.vtt"
        audio = find_audio(folder, filename)
        if vtt.exists():
            kind, source = KIND_VTT, vtt
        elif audio is not None:
            kind, source = KIND_AUDIO, audio
        else:
            # 3. Neither: s2 hasn't downloaded this episode yet.
            non_jobs.append({"podcast": name, "episode": episode, "status": NO_SOURCE})
            continue

        jobs.append({"podcast": name, "episode": episode, "kind": kind,
                     "source": source, "dest": dest, "status": PENDING})


def count(entries, podcast, key, value):
    """Return how many entries (jobs or non_jobs) belong to podcast and have entry[key] == value."""
    return sum(1 for entry in entries if entry["podcast"] == podcast and entry.get(key) == value)


def print_plan(podcasts, jobs, non_jobs):
    """Print, per podcast, how many episodes are already done, have no source, or are waiting as VTT or audio jobs."""
    header = f"{'podcast':<22}{'already done':>13}{'no source':>11}{'vtt to do':>11}{'audio to do':>13}"
    print(header)
    print("-" * len(header))
    for podcast in podcasts:
        name = podcast["folder_name"]
        print(f"{name:<22}{count(non_jobs, name, 'status', ALREADY_DONE):>13}"
              f"{count(non_jobs, name, 'status', NO_SOURCE):>11}"
              f"{count(jobs, name, 'kind', KIND_VTT):>11}{count(jobs, name, 'kind', KIND_AUDIO):>13}")
    print()


def format_duration(seconds):
    """Return a duration like '1h 05m' or '4m 12s'."""
    minutes, secs = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h {minutes:02d}m" if hours else f"{minutes}m {secs:02d}s"


def print_estimate(jobs):
    """Print how many VTT and audio jobs this run has, the hours of audio, and a rough time using ESTIMATED_SPEED."""
    vtt_count = sum(1 for job in jobs if job["kind"] == KIND_VTT)
    audio_jobs = [job for job in jobs if job["kind"] == KIND_AUDIO]
    # duration_seconds comes from the feed and can be missing (None), so count those as 0.
    audio_seconds = sum(job["episode"].get("duration_seconds") or 0 for job in audio_jobs)
    print(f"This run: {vtt_count} VTT to convert, {len(audio_jobs)} audio to transcribe "
          f"({format_duration(audio_seconds)} of audio)")
    if audio_jobs:
        print(f"Rough Whisper time at {ESTIMATED_SPEED:g}x realtime (a guess): "
              f"{format_duration(audio_seconds / ESTIMATED_SPEED)}")
    print()


# ---------- Whisper ----------

def whisper_devices():
    """Return the (device, compute_type) pairs to try, best first: NVIDIA GPU, Apple GPU, then CPU."""
    import ctranslate2  # the engine faster-whisper runs on; installed with it
    devices = []
    if ctranslate2.get_cuda_device_count() > 0:
        devices.append(("cuda", "float16"))
    if platform.system() == "Darwin" and platform.machine() == "arm64":
        devices.append(("mps", "float16"))
    devices.append(("cpu", "int8"))
    return devices


def load_whisper_model(jobs):
    """Return a loaded Whisper model on the best working device, or None if no job is KIND_AUDIO.

    Loading alone doesn't prove a GPU works: missing CUDA libraries only fail when the model
    first runs. So each device is tested on one second of silence before it's chosen.
    """
    if not any(job["kind"] == KIND_AUDIO for job in jobs):
        return None  # VTT-only and plan-only runs skip the slow model load

    # Imported here, so runs that don't need Whisper never pay for loading it.
    import numpy as np
    from faster_whisper import WhisperModel

    silence = np.zeros(WHISPER_SAMPLE_RATE, dtype=np.float32)  # one second of 16 kHz silence
    for device, compute_type in whisper_devices():
        print(f"Loading Whisper {WHISPER_MODEL} on {device} ({compute_type}) ...")
        try:
            model = WhisperModel(WHISPER_MODEL, device=device, compute_type=compute_type)
            segments, _ = model.transcribe(silence, language="en")
            list(segments)  # transcribe() is lazy: the model only runs while we read the segments
        except Exception as error:
            print(f"  Whisper didn't work on {device}: {error}")
            continue
        print(f"  Using {device}.\n")
        return model
    sys.exit("Whisper didn't work on any device. Try: python phase_0_command_line_search/check_whisper.py")


# ---------- Making one transcript ----------

def parse_timestamp(text):
    """Convert a VTT timestamp ("01:02:03.456" or "02:03.456") to seconds."""
    seconds = 0.0
    for part in text.strip().replace(",", ".").split(":"):
        seconds = seconds * 60 + float(part)
    return seconds


def clean_cue_text(lines):
    """Join a cue's text lines and return (speaker, text). speaker comes from a <v Name> tag, else None."""
    text = " ".join(line.strip() for line in lines)
    match = re.search(r"<v(?:\.[^ >]*)?\s+([^>]+)>", text)  # <v Daniel> or <v.loud Daniel>
    speaker = match.group(1).strip() if match else None
    text = re.sub(r"<[^>]+>", "", text)  # drop every tag: <v ...>, </v>, <i>, <c>, <00:00:01.000> ...
    text = html.unescape(text)           # &amp; -> &
    return speaker, re.sub(r"\s+", " ", text).strip()


def read_vtt(path):
    """Parse a VTT file into a list of segments with start and end seconds, text and (if tagged) speaker.

    Keeps every cue as it is (no merging): s4 decides how to group them.
    """
    raw = path.read_bytes()
    try:
        content = raw.decode("utf-8-sig")   # -sig also removes a byte-order mark if there is one
    except UnicodeDecodeError:
        content = raw.decode("cp1252")      # some older caption files are Windows-encoded

    segments = []
    # Cues are separated by blank lines. A block is a cue if it has a "-->" timing line.
    for block in re.split(r"\n\s*\n", content.replace("\r\n", "\n").replace("\r", "\n")):
        lines = block.strip().split("\n")
        timing_index = next((i for i, line in enumerate(lines) if "-->" in line), None)
        if timing_index is None or lines[0].startswith("NOTE"):
            continue  # the WEBVTT header, a NOTE or a STYLE block
        start_text, end_text = lines[timing_index].split("-->")
        speaker, text = clean_cue_text(lines[timing_index + 1:])
        if not text:
            continue
        segments.append({
            "start": round(parse_timestamp(start_text), 3),
            "end": round(parse_timestamp(end_text.split()[0]), 3),  # split() drops cue settings like "align:start"
            "speaker": speaker,
            "text": text,
        })
    if not segments:
        raise ValueError("no cues found in the VTT file")
    return segments


def run_whisper(path, model):
    """Transcribe an audio file and return its segments, in the same shape read_vtt returns.

    Whisper can't tell speakers apart, so speaker is always None.
    """
    segments_iter, info = model.transcribe(
        str(path),
        language="en",                     # every show is English; skips language detection
        vad_filter=True,                   # skip silence and music: faster, fewer invented lines
        condition_on_previous_text=False,  # stops one mistake from repeating for minutes
    )
    segments = []
    next_progress = PROGRESS_EVERY_SECONDS
    for s in segments_iter:  # Whisper does its work here, one segment at a time
        if s.text.strip():
            segments.append({"start": round(s.start, 3), "end": round(s.end, 3),
                             "speaker": None, "text": s.text.strip()})
        if s.end >= next_progress:
            print(f"    ... {format_duration(s.end)} of {format_duration(info.duration)}")
            next_progress += PROGRESS_EVERY_SECONDS
    return segments


def write_transcript(job, segments):
    """Write the job's transcript JSON to its destination, without ever leaving a half-written file."""
    episode = job["episode"]
    transcript = {
        "podcast": job["podcast"],
        "guid": episode["guid"],
        "filename": episode["filename"],
        "title": episode.get("title"),
        "date": episode.get("date"),
        "source": "whisper" if job["kind"] == KIND_AUDIO else "vtt",
        "model": WHISPER_MODEL if job["kind"] == KIND_AUDIO else None,
        "segments": segments,
    }
    dest = job["dest"]
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(transcript, f, indent=2, ensure_ascii=False)
        f.write("\n")
    tmp.replace(dest)  # the rename is the "commit": a file with the real name is always complete


def transcribe_job(k, jobs, whisper_model):
    """Make the transcript for jobs[k], print a progress line, and set its status. One failure must not stop the run."""
    job = jobs[k]
    episode = job["episode"]
    prefix = f"[{k + 1}/{len(jobs)}] {job['podcast']} {job['kind']:<5} {episode['filename']}"
    if job["kind"] == KIND_AUDIO:
        print(f"{prefix} transcribing {episode.get('title')!r} ...")

    started = time.time()
    try:
        if job["kind"] == KIND_VTT:
            segments = read_vtt(job["source"])
        else:
            segments = run_whisper(job["source"], whisper_model)
        write_transcript(job, segments)
    except Exception as error:  # a bad file, a Whisper error, ... (Ctrl+C is not an Exception, so it still stops the run)
        job["status"] = FAILED
        print(f"{prefix} FAILED: {error}  ({episode.get('title')!r})")
        return
    job["status"] = SUCCEEDED
    seconds = time.time() - started

    line = f"{prefix} {len(segments):>5} segments in {seconds:6.1f}s"
    audio_seconds = episode.get("duration_seconds")
    if job["kind"] == KIND_AUDIO and audio_seconds:
        line += f"  ({audio_seconds / seconds:.1f}x realtime)"  # use this to update ESTIMATED_SPEED
    print(f"{line}  {episode.get('title')!r}")


# ---------- Summary ----------

def print_summary(podcasts, jobs, non_jobs, start_time):
    """Print one row per podcast with how many episodes succeeded, failed, etc., then the total run time."""
    header = (f"{'podcast':<22}{'converted':>10}{'transcribed':>12}{'already done':>13}"
              f"{'no source':>11}{'failed':>8}{'not run':>9}")
    print()
    print(header)
    print("-" * len(header))
    for podcast in podcasts:
        name = podcast["folder_name"]
        mine = [job for job in jobs if job["podcast"] == name]
        converted = sum(1 for j in mine if j["kind"] == KIND_VTT and j["status"] == SUCCEEDED)
        transcribed = sum(1 for j in mine if j["kind"] == KIND_AUDIO and j["status"] == SUCCEEDED)
        # "not run" = still PENDING: stopped early by Ctrl+C.
        print(f"{name:<22}{converted:>10}{transcribed:>12}"
              f"{count(non_jobs, name, 'status', ALREADY_DONE):>13}{count(non_jobs, name, 'status', NO_SOURCE):>11}"
              f"{count(jobs, name, 'status', FAILED):>8}{count(jobs, name, 'status', PENDING):>9}")
    print()
    print(f"Run time: {format_duration(time.time() - start_time)}")


def main():
    args = parse_args()
    start_time = time.time()
    podcasts=choose_podcasts(args.podcast)
    jobs = []
    non_jobs = []
    for podcast in podcasts:
        plan_podcast(podcast["folder_name"], args.force, jobs, non_jobs)
    print_plan(podcasts, jobs, non_jobs)
    if args.limit is not None:
        jobs = jobs[:args.limit]
    print_estimate(jobs)
    whisper_model = load_whisper_model(jobs)
    try:
        for k in range(len(jobs)):
            transcribe_job(k, jobs, whisper_model)
    except KeyboardInterrupt:
        print("\nStopped with Ctrl+C")
    print_summary(podcasts,jobs, non_jobs, start_time)


if __name__ == "__main__":
    main()
