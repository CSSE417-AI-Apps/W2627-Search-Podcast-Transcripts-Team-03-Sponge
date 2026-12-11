# W2627-Search-Podcast-Transcripts-Team-03-Sponge

Search Podcast Transcripts project for Team 03 (Sponge) in CSSE 417.

## Repository layout

```
data/                          podcast list and everything downloaded/parsed for each show
phase_0_command_line_search/   Phase 0: scripts for a command-line transcript search
```

## `data/`

### `data/podcasts.json`

The list of podcasts we work with. Each entry has:

| Field | Meaning |
|---|---|
| `folder_name` | Name of the show's subfolder under `data/` (e.g. `darknet-diaries`) |
| `title` | Human-readable show name |
| `feed_url` | URL of the show's RSS feed |

Current shows: **Tech Won't Save Us**, **Darknet Diaries**, **Practical AI**.

To add a show, add an entry here and run `s1_discover.py` (below). The script creates the folder.

### `data/{folder_name}/`

One folder per show, filled in by `s1_discover.py`:

| File | What it holds |
|---|---|
| `feed.xml` | The show's raw RSS feed, as downloaded |
| `show.json` | Show info: `title`, `description` (plain text), `image` (cover art URL), `link` (website) |
| `episodes.json` | A list of episodes, **oldest first** (fields below) |

Each episode in `episodes.json`:

| Field | Type | Meaning |
|---|---|---|
| `guid` | string | The episode's unique ID from the feed |
| `filename` | string | Short stable name for this episode's files: `blake2b(guid, digest_size=8)` as 16 hex characters |
| `title` | string | Episode title |
| `date` | string | Publish date, `YYYY-MM-DD` |
| `description` | string | Show notes as plain text (HTML removed) |
| `audio_url` | string or null | URL of the audio file |
| `audio_type` | string or null | Audio MIME type as given in the feed, e.g. `audio/mpeg` |
| `duration_seconds` | int or null | Length in seconds |
| `vtt_url` | string or null | URL of the WebVTT transcript, or `null` if the feed doesn't have one |

Trailers are left out. Episodes with a missing or duplicate `guid`, or no valid publish date, are skipped with a warning.

## `phase_0_command_line_search/`

Phase 0 of the project: a command-line search over podcast transcripts. Scripts are numbered in the order they run (`s1_`, `s2_`, ...).

### `s1_discover.py`: download feeds and list episodes

For every podcast in `data/podcasts.json`, the script:

1. **Downloads** the RSS feed and saves it as `data/{folder_name}/feed.xml`.
2. **Parses** the saved `feed.xml` (no network needed) and writes `show.json`.
3. **Parses** the same feed and writes `episodes.json`.

If a download fails, the script prints the error and still parses the existing `feed.xml`. One bad feed doesn't stop the others.

Run it (Python 3, standard library only, nothing to install):

```bash
python phase_0_command_line_search/s1_discover.py
```

Each step prints a line, for example:

```
[ok]   darknet-diaries: 1,065,662 bytes -> data/darknet-diaries/feed.xml
[ok]   darknet-diaries: "Darknet Diaries" -> data/darknet-diaries/show.json
[ok]   darknet-diaries: 183 episodes -> data/darknet-diaries/episodes.json
```
