# Phase 0: command-line search

Run every script from the repo root. Each stage reads the previous stage's output and skips work that is already done.

| Stage | Script | Reads | Writes |
|---|---|---|---|
| 1 | `s1_discover.py` | `data/podcasts.json` | `data/<podcast>/feed.xml`, `show.json`, `episodes.json` |
| 2 | `s2_download.py` | `data/<podcast>/episodes.json` | `raw_transcripts/*.vtt` or `audio/*.mp3` |

## s2_download.py

For each episode in `data/<podcast>/episodes.json`, it downloads **one** source file:

- the episode's VTT captions to `data/<podcast>/raw_transcripts/<filename>.vtt` if it has a `vtt_url`
- otherwise its audio to `data/<podcast>/audio/<filename>.<ext>` (`.mp3` for `audio/mpeg`, `.m4a` for `audio/x-m4a`, ...), which `s3_transcribe.py` will transcribe with Whisper

Both folders are gitignored: the audio can add up to many GB.

### Which episodes it skips

Before downloading, it checks for each episode, in this order:

1. `transcripts/<filename>.json` exists: the episode is already done, so it is skipped.
2. `audio/<filename>.*` or `raw_transcripts/<filename>.vtt` exists: the source is already downloaded, so it is skipped.

Only when neither exists does it download. Files are written to `<name>.part` first and renamed when complete, so an interrupted download never looks finished. **After a crash or Ctrl+C, run the same command again** and it continues where it stopped.

Errors never stop the run. A podcast with no `episodes.json` prints "run s1_discover.py first". An episode with no URL, or a download that fails (bad URL, timeout), is printed and counted as failed. A rerun tries the failed downloads again.

### Options

| Option | Meaning |
|---|---|
| `<podcast>` (optional) | A `folder_name` from `data/podcasts.json`. Without it, it downloads every podcast. An unknown name prints the valid names. |
| `--limit N` | Download at most N episodes **in total**, shared round-robin across the podcasts (e.g. 5 over 3 podcasts gives 2/2/1). Skipped episodes don't count, so each rerun gets the *next* N. |
| `--force` | Download again even if the file (or its transcript) already exists. |

### Examples

```bash
python phase_0_command_line_search/s2_download.py                          # every podcast
python phase_0_command_line_search/s2_download.py rosepod                  # just one podcast
python phase_0_command_line_search/s2_download.py darknet-diaries --limit 2  # a small test
python phase_0_command_line_search/s2_download.py --limit 6                # 2 from each of 3 podcasts
python phase_0_command_line_search/s2_download.py practical-ai --force     # download again
```

### Long runs

A full run can download many GB and take hours. Keep a log so you can check it later:

```powershell
# PowerShell (Windows)
python -u phase_0_command_line_search/s2_download.py *>&1 | Tee-Object -FilePath s2_download.log
```

```bash
# bash (Mac/Linux/Git Bash); nohup keeps it running if you close the terminal
nohup python -u phase_0_command_line_search/s2_download.py > s2_download.log 2>&1 &
tail -f s2_download.log
```

`-u` makes Python print each progress line right away instead of buffering it. At the end it prints a table (episodes / downloaded / skipped / failed per podcast), the run time and the total GB downloaded.
