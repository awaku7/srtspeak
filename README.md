# srtspeak

Multilingual SRT TTS. Forces each cue into its exact start/end window (xAI Grok or Fish Audio TTS + ffmpeg).

Also includes **SRT→SRT translation** (`translate`) and **glossary suggestion** (`glossary-suggest`) via xAI's **Responses REST API** (default model `grok-4.7`, same `XAI_API_KEY`).

Authoritative design: `DESIGN.md` (implementation-aligned).  
Translate design: `docs/SRT_TRANSLATE_DESIGN.md`.

**Languages:** [English](https://github.com/awaku7/srtspeak/blob/master/README.md) | [日本語](https://github.com/awaku7/srtspeak/blob/master/README.ja.md)

**User manual (Word):** [English](https://github.com/awaku7/srtspeak/raw/master/docs/srtspeak_manual_en.docx) | [日本語](https://github.com/awaku7/srtspeak/raw/master/docs/srtspeak_manual_ja.docx)

## Requirements

| Item | Detail |
|------|--------|
| OS | Windows / macOS / Linux (developed and verified on Windows) |
| Python | 3.11+ |
| ffmpeg / ffprobe | Prefer on `PATH`; optional fallback via `imageio-ffmpeg` |
| API key | `XAI_API_KEY` only for real TTS / translate / glossary / ja_yomi (dry-run makes no text-model request). `FISH_API_KEY` for Fish Audio voices |

Package version: **0.2.2** (`pyproject.toml`).

## Install

From [PyPI](https://pypi.org/project/srtspeak/):

```bat
python -m pip install srtspeak
```

Optional ffmpeg fallback via pip:

```bat
python -m pip install "srtspeak[ffmpeg]"
```

Core install already includes **PySide6** (GUI) and **keyring** (OS credential store).

After install, the `srtspeak` command is available:

```bat
srtspeak --help
srtspeak doctor
```

### From source (development)

Clone the repository, then editable install from the repo root:

```bat
git clone https://github.com/awaku7/srtspeak.git
cd srtspeak
python -m pip install -e ".[ffmpeg,dev]"
```

Dev extras (`[dev]`): pytest / ruff / Babel / keyring.

Without install (repo checkout only):

```bat
set PYTHONPATH=src
python -m srtspeak --help
```

There is **no** `[ja]` extra. Japanese kanji→hiragana preprocess (`ja_yomi`) uses the **Responses REST API** with the same `XAI_API_KEY` (default on for `lang=ja`). Text generation defaults to `grok-4.7`; TTS continues to use the separate `/v1/tts` endpoint. Responses are sent with `store: false`. No xAI SDK or gRPC dependency is required.

## Launch

After `pip install` (PyPI or editable), use the `srtspeak` entry point:

```bat
srtspeak gui
srtspeak doctor
srtspeak --help
srtspeak dry-run --srt GRAN_TENKU_japan.srt --lang ja
```

```bat
python -m srtspeak gui
```

### If the window does not open (Windows)

If you see `DLL load failed while importing QtCore`, install PySide6 again. This can happen after an older PySide6 is updated to 6.12 or later.

```bat
python -m pip install --force-reinstall PySide6
```

Close every srtspeak window first.

## When ffmpeg is missing

Resolution order (`core/ffmpeg_resolve.py`):

1. `ffmpeg` / `ffprobe` on `PATH` (`shutil.which`)
2. Optional dependency `imageio-ffmpeg` bundled binary (`get_ffmpeg_exe()`)
3. Otherwise `FFmpegNotFoundError`

| Situation | Behavior |
|-----------|----------|
| `srtspeak doctor` | Prints `ffmpeg: MISSING (...)`. Exit code **0** (diagnostics only) |
| `dry-run` (build) | ffmpeg **not required** (parse + char count + cost estimate only) |
| Real `build` / `build-all` | Fails before speech synthesis; CLI exit code **2** |
| `translate` / `glossary-suggest` | ffmpeg **not required** |
| `imageio-ffmpeg` only | Works, but `ffprobe` may be `(none)`. Full PATH ffmpeg is **recommended** |

### Install examples (Windows)

WinGet (recommended):

```bat
winget install Gyan.FFmpeg
```

Then in a **new** terminal:

```bat
ffmpeg -version
ffprobe -version
srtspeak doctor
```

If you prefer not to change PATH:

```bat
python -m pip install "srtspeak[ffmpeg]"
srtspeak doctor
```

`doctor` shows `source: path` for system ffmpeg, or `source: imageio_ffmpeg` for the pip bundle.

## xAI (Grok TTS / Responses API) signup and API key

TTS uses **xAI Grok** by default (`POST https://api.x.ai/v1/tts`). For Fish Audio voices see [below](#fish-audio-voices).  
Japanese yomi, SRT translate, glossary-suggest, and language detection use Grok 4.7 via the Responses REST API (`POST /v1/responses`, `store: false`). TTS remains on the separate `/v1/tts` endpoint. Create the key in the console.

### 1. Account

1. Open [https://console.x.ai/](https://console.x.ai/)
2. Sign up / log in (xAI account)
3. Accept terms and set up billing / credits as guided  
   - TTS is usage-based. dry-run estimate uses **$15 / 1M characters** (implementation unit price)
   - ja_yomi / translate / glossary Chat calls are additional usage when enabled

### 2. Create an API key

1. Open **API Keys** (or equivalent) in the console
2. Create a new key
3. Copy the value (often starts with `xai-`)  
   - It may **not be shown again** — put it in an env var immediately
4. Do not put the key in chat, Git, `report.json`, or screenshots

Official docs:

- [Text to Speech](https://docs.x.ai/developers/model-capabilities/audio/text-to-speech)
- [Voice](https://docs.x.ai/developers/model-capabilities/audio/voice)
- API: `https://api.x.ai/v1/tts` / voices: `https://api.x.ai/v1/tts/voices`

### 3. How this tool reads the key

| Rule | Detail |
|------|--------|
| Variable | **`XAI_API_KEY` only** |
| CLI flag | No `--api-key` (avoids shell history) |
| Persistence | No `.env`; never written to report/logs/`gui_settings.json` |
| Resolve order | CLI: env → **OS keyring** → legacy Windows DPAPI (migrate) → `getpass`. GUI: key typed in the window → env → **OS keyring** → legacy Windows DPAPI |
| dry-run | Key optional (text-model requests are skipped if missing) |
| Real TTS / translate / glossary | resolve chain; missing → exit code 2 |
| GUI | Once a key is ready only its state is shown; **Change / Override** lets you enter another key, which takes priority over the environment and the stored key until the app closes. **Save on this PC** writes to OS storage; **Clear saved** removes only the stored key, not environment/session keys. |

Windows cmd (current window only):

```bat
set "XAI_API_KEY=xai-..."
srtspeak doctor
```

PowerShell:

```powershell
$env:XAI_API_KEY = "xai-..."
srtspeak doctor
```

Persist for new terminals (cmd):

```bat
setx XAI_API_KEY "xai-..."
```

`doctor` shows presence only (source label):

```text
XAI_API_KEY: set (env)
```

```text
XAI_API_KEY: set (keyring)
```

```text
XAI_API_KEY: set (dpapi)
```

or:

```text
XAI_API_KEY: missing
```

Invalid key / insufficient balance surfaces as `TTS error: ...` / `translate error: ...` during run (exit code 1).

## Commands

```bat
srtspeak --help
srtspeak doctor
srtspeak languages
srtspeak voices
srtspeak gui
srtspeak build --help
srtspeak build-all --help
srtspeak dry-run --help
srtspeak translate --help
srtspeak glossary-suggest --help
```

| Command | Purpose |
|---------|---------|
| `sample` | Copy sample subtitles (Japanese, English) to `out/samples`, or to the folder specified by `--out`. Existing files are kept |
| `doctor` | Check `XAI_API_KEY`, `FISH_API_KEY`, ffmpeg/ffprobe, ja_yomi, translate, glossary-suggest, PySide6 |
| `languages` | Language codes sendable to the API |
| `voices` | Grok voices (API if key present, else builtin). `--voice-filter female` filters by gender, name or description. `--fish` lists your own Fish Audio voices |
| `dry-run` | Parse + char count + TTS cost estimate (no ffmpeg) |
| `build` | Generate one language (TTS) |
| `build-all` | Generate multiple languages in sequence |
| `translate` | SRT→SRT multi-target translation (Grok 4.7 Responses; timing-locked) |
| `glossary-suggest` | Propose glossary JSON from source SRT via Grok 4.7 Responses |
| `gui` | PySide6 GUI (Build, Translate and Volume tabs) |

Global options:

```text
--locale en|ja     UI locale (default: SRTSPEAK_LOCALE → LC_ALL/LANG → system → en)
--verbose / --quiet
```

Place `--quiet` / `--verbose` **before** the subcommand. `--verbose` also shows processing times (`[perf]`):

```bat
srtspeak --locale ja doctor
srtspeak --verbose build --srt sample.srt --lang ja --dry-run
```

## Input / output layout

### TTS build

`--out` is the **output root**. Artifacts always go under `{out}/{lang}/`.

```text
out/{lang}/
  cues/{source_token}/       per-cue audio (normalized), per input SRT
  fitted/{source_token}/     duration-fitted audio, per input SRT
  {output_stem}_{source_id}_{lang}.wav
  {output_stem}_{source_id}_{lang}.mp3 # if --also-mp3
  *_first{N}.wav             # result of --limit
  *_partial.wav              # audio of a cancelled build
  report_{source_token}.json # report for this input SRT (complete audio)
  report_{source_token}_*.json # reports of _dry_run / _first{N} / _partial
  report.json            # latest-run compatibility report
out/work/{lang}/
  raw/{source_token}/
  cache/
  ja_yomi_cache.json     when ja + ja_yomi
```

- Default root: `out` → e.g. `out/ja/`
- `{source_id}` is the first 12 hex digits of SHA-256 over the normalized absolute SRT path; `{source_token}` is `{input_stem}_{source_id}`.
- `{output_stem}` is the input filename stem with a trailing `_{lang}` removed, if present.
- `--out out/en` with `--lang en` → `out/en/` (no double nesting)
- `--out artifacts` with `--lang pt` → `artifacts/pt/`
- `build-all` writes `summary.json` at the out root. If one language fails, the others are still built; `errors` lists the failed languages and reasons, and the exit code is not 0

### Translate

`--out` default: `out/srt_gen`. Work cache under `out/work/translate/by_out/` (keyed by output SRT file name).

```text
out/srt_gen/
  translate_report.json
  {target}/                         # BCP-47 token (e.g. en, pt-BR)
    {source_stem}_{target}.srt      # naming=stem (default)
    GRAN_TENKU_{target}.srt         # naming=gran_tenku
    *_first{N}.srt                  # result of --limit
out/work/translate/by_out/
  {target}__{out_srt_name}.json   # e.g. en__GRAN_TENKU_en.srt.json
```

## Usage

### Environment check

```bat
srtspeak doctor
```

Before a real build you typically want:

- `XAI_API_KEY: set (env)`
- `ffmpeg:` path with `source: path` (or `imageio_ffmpeg`)
- `ja_yomi: xAI Responses REST (Grok 4.7)`
- `translate: xAI Responses REST (same XAI_API_KEY)`
- `glossary-suggest: xAI Responses REST (same XAI_API_KEY)`

### Cost estimate (no ffmpeg)

```bat
srtspeak dry-run --srt GRAN_TENKU_japan.srt --lang ja
```

### Single-language build

```bat
set "XAI_API_KEY=xai-..."

srtspeak build --srt GRAN_TENKU_japan.srt --lang ja --voice-id leo
srtspeak build --srt GRAN_TENKU_English.srt --lang en --voice-id leo --out out
srtspeak build --srt GRAN_TENKU_Portugus.srt --lang pt --voice-id leo
```

Main options:

| Option | Meaning | Default |
|--------|---------|---------|
| `--srt` | Input SRT | required |
| `--lang` | Language `ja` / `en` / `pt` … (capitals and `jp` also work) | guessed from the end of the filename, else `ja` |
| `--language-code` | BCP-47 sent to API | lang default (`pt`→`pt-BR`) |
| `--out` | Output root (lang appended) | `out` |
| `--work-dir` | Work root | `out/work` |
| `--voice-id` | Voice ID (or `lang=id` for build-all). A voice set per cue takes priority. `fish:<ID>` for a Fish Audio voice | `leo` |
| `--fish-model` | Model for Fish Audio voices: `s3-pro` (paid) or `s3-pro-free` (trials) | `s3-pro` |
| `--short-mode` | `pad` / `stretch` | `pad` |
| `--max-speed` | Cap on atempo product (1 or more); over → hard_trim | none |
| `--tts-speed` | Synthesis speed multiplier (`0.7`–`1.5`); final cue-window fitting still applies | `1.0` |
| `--tail-pad-ms` | Silence after last cue end (no base_wav) | `0` |
| `--base-wav` | Mix narration onto this WAV (keeps base rate/ch). Narration past its end is cut off, with a warning | none |
| `--ja-yomi` / `--no-ja-yomi` | JA kanji→hiragana via Grok 4.7 Responses REST API | **on** |
| `--readings` | JSON with the readings of words (see "Readings of words" below) | none |
| `--strip-emoticons` / `--no-strip-emoticons` | Strip kaomoji, and read “www” in Japanese as a laugh, for TTS only; emoji kept; SRT unchanged | **on** |
| `--no-cache` | Ignore existing TTS/ja_yomi caches (still write after success) | off |
| `--limit N` | First N cues only; saved under a separate name with `_firstN` | all |
| `--dry-run` | Estimate only | off |
| `--also-mp3` | Also write mp3 of final track | off |
| `--target-lufs` | Measure and normalize the finished mix in two passes (e.g. `-14`). True peak is `-1.5 dBTP` | none (off) |
| `--jobs` | Parallel languages in a multi-language build (MVP: **1** only) | `1` |
| `--parallel-requests` | Concurrent API requests for Japanese yomi and TTS (1–4). Fitting and placement run in sequence | `2` |

Smoke a few cues:

```bat
srtspeak build --srt GRAN_TENKU_japan.srt --lang ja --limit 3 --voice-id leo
```

Portuguese as pt-PT:

```bat
srtspeak build --srt GRAN_TENKU_Portugus.srt --lang pt --language-code pt-PT --voice-id leo
```

Mix onto an existing bed:

```bat
srtspeak build --srt GRAN_TENKU_japan.srt --lang ja --base-wav bed.wav --voice-id leo
```

Disable Japanese yomi:

```bat
srtspeak build --srt GRAN_TENKU_japan.srt --lang ja --no-ja-yomi --voice-id leo
```

Force fresh TTS (ignore caches):

```bat
srtspeak build --srt GRAN_TENKU_japan.srt --lang ja --no-cache --voice-id leo
```

### Multi-language batch

```bat
srtspeak build-all ^
  --map ja=GRAN_TENKU_japan.srt ^
  --map en=GRAN_TENKU_English.srt ^
  --map pt=GRAN_TENKU_Portugus.srt ^
  --voice-id leo ^
  --out out
```

Per-language voices:

```bat
srtspeak build-all ^
  --map ja=GRAN_TENKU_japan.srt ^
  --map en=GRAN_TENKU_English.srt ^
  --voice-id ja=leo --voice-id en=orion
```

Each language can have only one `--map`. Every SRT is checked before the first request.

### Translate (SRT→SRT)

Timing-locked multi-target translation. Cue count / index / start-end ms stay identical; only text changes. Provider: xAI Responses REST with structured JSON (`grok-4.7` default, `store: false`). Separate from the TTS pipeline. Translated cues are reused from the cache; pass `--no-cache` to translate again after changing the model.

```bat
set "XAI_API_KEY=xai-..."

srtspeak translate ^
  --srt GRAN_TENKU_japan.srt ^
  --source-lang ja ^
  --to en --to pt-BR --to es ^
  --out out/srt_gen ^
  --glossary glossary.json ^
  --length-mode hint
```

| Option | Meaning | Default |
|--------|---------|---------|
| `--srt` | Source SRT | required |
| `--source-lang` | Source language | filename guess / `ja` |
| `--to` | Target BCP-47 (repeat or comma-separated) | required (≥1) |
| `--out` | Output root | `out/srt_gen` |
| `--work-dir` | Work root | `out/work` |
| `--glossary` | Glossary JSON path | none |
| `--length-mode` | `off`: ignore length / `hint`: ask for a length that takes as long to say as the source / `enforce`: also shorten translations that are too long / `report-only`: only report cues that are too long | `hint` |
| `--on-empty` | `fail` / `keep-source` | `fail` |
| `--batch-size` | Cues per Responses request | `20` |
| `--parallel-requests` | Maximum concurrent requests (1–4) over all targets. Targets are translated side by side, or one at a time with `--fail-fast` | `4` |
| `--reasoning-effort` | How deeply the model thinks (`low` / `medium` / `high`); higher is slower and costs more | `low` |
| `--model` | Grok model id | `grok-4.7` |
| `--limit N` | First N cues only; saved under a separate name with `_firstN` | all |
| `--dry-run` | Cue/character counts, budget-over estimate and batch count only; no API or token/cost estimate | off |
| `--fail-fast` | Stop on first target error | off |
| `--no-cache` | Ignore existing translate caches (still write) | off |
| `--naming` | `stem` → `{source_stem}_{lang}.srt` / `gran_tenku` → `GRAN_TENKU_{lang}.srt` | `stem` |

Dry-run:

```bat
srtspeak translate --srt GRAN_TENKU_japan.srt --to en,pt-BR --dry-run
```

Then TTS the generated SRT:

```bat
srtspeak build-all ^
  --map ja=GRAN_TENKU_japan.srt ^
  --map en=out/srt_gen/en/GRAN_TENKU_japan_en.srt ^
  --voice-id leo --out out
```

(With `--naming gran_tenku`, paths become `out/srt_gen/en/GRAN_TENKU_en.srt`.)

### Glossary suggest

```bat
srtspeak glossary-suggest ^
  --srt GRAN_TENKU_japan.srt ^
  --source-lang ja ^
  --to en --to pt-BR ^
  --out glossary.json
```

| Option | Meaning | Default |
|--------|---------|---------|
| `--srt` | Source SRT | required |
| `--source-lang` | Source language | filename guess / `ja` |
| `--to` | Target BCP-47 (repeat or comma-separated) | required |
| `--out` | Output glossary JSON | `glossary.json` |
| `--merge` | Merge into existing glossary (existing wins on conflict) | none |
| `--force` | Overwrite `--out` without merge | off |
| `--min-count` | Min local term frequency for candidates | `2` |
| `--model` | Grok model id | `grok-4.7` |
| `--limit N` | First N cues only | all |

If `--out` already exists and `--force` is not set, new suggestions are merged with existing terms (existing preferred).

### GUI

```bat
srtspeak gui
```

There are three tabs: **Build** (speech), **Translate**, and **Volume**. The API key field, progress, and **Cancel** are shared. Press **Start** to build and **Translate** to translate; the Volume tab has its own buttons.

No subtitles at hand? Choose one from **Sample** in the Build tab: a talk of about a minute between two speakers, with voices, a whisper and a laugh set for single cues. It uses the voice `eve`, so it needs the xAI API key. It is copied to `samples` in the output folder, so you may change it.

Rest the mouse on the name or the field of an item to see a short explanation.

Rarely used items are under **More settings** on the Build and Translate tabs (base WAV, max cues, parallel requests, ignoring caches and so on). Items that differ from their initial value are named in the heading even while it is closed, as in "Changed: Max cues". Whether it is open is remembered. The tabs scroll when the window is too low.

#### Building

1. Choose the subtitle in **SRT file**. The language is guessed from the file name. If it is wrong, pick it in **Language** or press **Detect** (uses the API).
2. Choose a **Voice**. Press **Preview** to hear it.
3. If needed, press **Edit SRT / speech** to set voices and styles per cue.
4. Check **Dry-run** and press **Start** to estimate characters and cost for free.
5. Uncheck it and press **Start**. Audio is saved in `{lang}/` under the output folder.

Click the audio or report in the result window to open it, or **Open folder** to see where it is.

If you cancel, audio already received stays in the cache. Start again to continue from there.

#### Readings of words

Correct misread names and other words in all cues at once. On the Build tab, press **Register…** next to **Readings**, enter the word and its reading, and save. The subtitles on screen stay the same.

- You edit the list of the language chosen in **Language**. Each language has its own readings.
- They are saved in `readings.json` in the folder the app was started from, and GUI builds use them automatically. For the CLI, pass `--readings readings.json`.

  ```json
  {
    "ja": {"高野山": "こうやさん"},
    "en": {"nginx": "engine x"}
  }
  ```

- They apply to subtitle text and TTS text, before the Japanese yomi pass. Speech tags are not changed.
- The longest matching word wins. Upper and lower case are the same.
- In languages with spaces, only whole words match (`Go` does not match `Google`). In Japanese and similar languages, a word also matches inside a longer one, so register the longer word too if it is read differently.
- Changing a reading creates only the audio of the cues with that word again (paid). Characters and cost are counted after the replacement.

#### Fish Audio voices

Voices of [Fish Audio](https://fish.audio/) can read the subtitles too, including a copy of your own voice made on its website. They can be mixed with Grok voices cue by cue.

1. Prepare the voice and an API key on the Fish Audio website. Voices are made there, not in srtspeak.
2. On the Build tab, press **Fish Audio voices…** and set the API key and the model.
3. Press **Find voices…** to choose from the public voices, or **Load my voices**. You can also paste the address or ID of a voice page and press **Add**. Then press **Save**.
4. Registered voices appear in the voice lists of the Build tab and the SRT editor.

| Item | Detail |
|------|--------|
| API key | `FISH_API_KEY`. The key typed in the window comes first, then the environment, then the one saved on this PC. `XAI_API_KEY` is not needed when all voices are from Fish Audio |
| `s3-pro` | Paid: $15 per 1M bytes (December 2026). A Japanese character is about 3 bytes |
| `s3-pro-free` | Free, for trials. The speech speed is applied to the received audio with ffmpeg |
| Japanese yomi | Cues with Fish Audio voices are sent with their kanji. Correct misread words with **Readings** |
| “www” | In Japanese cues, “www” or “ｗ” becomes a laugh (`[laugh]`); subtitles keep “www”. In a short cue, the laugh makes the speech faster. For a cue without a laugh, put the text without “www” into the TTS text. `--no-strip-emoticons` turns this off |
| Cues of symbols | Cues such as “♪” or “……” have nothing to read. They are not sent to the API but stay silent, and the result tells which (Grok and Fish Audio) |
| Styles and tags | Whisper, emphasis and a few others use the same tags; the rest become directions such as `[speaking loudly]`. Text in `[…]` is taken as a direction, not read aloud |

**Find voices…** searches the public voices by words, language, gender and order. Listen to the sample and add the voice; samples are free of charge. **Only voices licensed by Fish Audio** limits the list to voices whose rights Fish Audio obtained from their owners. Samples are stored in `out/work/voice_preview/`.

Registered voices are saved in `fish_voices.json` in the folder the app was started from. It never contains the key.

```bat
set "FISH_API_KEY=..."
srtspeak voices --fish
srtspeak build --srt talk_ja.srt --lang ja --voice-id fish:<voice ID> --fish-model s3-pro-free
```

Read [Before you use the audio](#before-you-use-the-audio) before publishing or selling it.

#### Voice preview

Plays a short fixed sentence in the selected voice, language, and speed.

- Only the first preview of each combination uses the paid TTS API. After that the sample is played from `out/work/voice_preview/`.
- The button changes to **Cancel** while loading and **Stop** while playing.

#### SRT editor

Choose an SRT in the Build tab and press **Edit SRT / speech**.

**Settings per cue**

| Field | Description |
|-------|-------------|
| Start time, End time | `HH:MM:SS,mmm` |
| Subtitle text | Required. Blank lines inside the text are not allowed |
| TTS text | Spoken instead of the subtitle text. Leave empty to speak the subtitle. Converted by the Japanese yomi option |
| Insert a pause or sound into the TTS text | Puts one of 14 tags, such as a sigh or laugh, at the cursor in the TTS text. If the TTS text is empty, the subtitle text is copied there first |
| Delivery style | 12 styles such as whisper and emphasis. **Normal** sets none |
| Voice | **Voice chosen for the build** uses the voice of the Build tab or `--voice-id` |
| Speed | `0.7`–`1.5`. Unchecked cues use the overall speed (Build tab / `--tts-speed`) |

The list shows a voice set for a cue as `[eve]`.

**Listen to this cue**

Plays the current cue as it is now, also before saving. Language, overall voice and speed, Japanese yomi, readings and so on come from the Build tab.

- Speech longer than the cue is played faster, as in a build, and the factor is shown
- New text uses the paid API. A build reuses the audio, so the same content is not paid twice
- With "ignore existing cache" on, listening again does not make new audio, but a build does

**Marks for fast cues**

Cues whose text is too long for their time, so that speech would be more than 1.25 times faster, have a mark such as `⚠1.6×` in the list. Choose **Likely too fast** in the menu above the list to select them all. The length is estimated from the text; if speech exists already, its real length is used. The marks never prevent saving or building.

**Selecting cues**

| Action | Selected cues |
|--------|---------------|
| Click | That cue, which can be edited on the right |
| Shift + click | A continuous range |
| Ctrl + click (Command on Mac) | Adds or removes single cues |
| **Select cues by voice or style…** above the list | Every cue with the same voice or the same style |

**Changing several cues**

Select cues, choose a style, voice, or speed in **Change selected cues together**, and press **Apply to selected cues**. Items left at **No change** keep the setting of each cue.

Example: change every cue spoken by eve to ara

1. Choose **Voice: eve (n)** above the list
2. Choose ara as the voice in **Change selected cues together** and press **Apply to selected cues**

**Adding and deleting**

- **Add cue after current** adds a cue after the one being edited. It lasts two seconds, or less if the next cue starts sooner.
- **Delete selected cues** deletes every selected cue and asks first when there are two or more. There is no undo.

**Saving**

- Use **Overwrite** or **Save SRT as…**. The editor stays open. After saving under a new name, you are editing the new file.
- SRTs are always saved as UTF-8 with cues numbered from 1. Formatting tags such as `<i>` and positions after the times are removed. You are told before saving when any of this changes the file.
- TTS text, style, voice, and speed are saved in `.srtspeak.json` next to the SRT. Move both files together. CLI builds use it too.
- If you edit the SRT in another app, it no longer matches `.srtspeak.json` and builds fail. Open it in the editor, choose whether to keep the speech settings, and save again. If the file changes while the editor is open, you are told before it is overwritten.
- Version 0.1.10 and earlier cannot read a `.srtspeak.json` that sets voices.

**When saving is refused**

The editor jumps to the cue and shows the reason:

- a time is not valid, or the end is not after the start
- the cue starts before the previous cue starts
- the cue lies entirely within an earlier cue
- the text is empty or contains a blank line

Cues that overlap partly can be saved after a confirmation. A build delays the start of the later cue.

#### Copying speech styles to translations

Applies the styles, voices, and speeds of one SRT to its translations.

1. Set them for the source SRT in the editor and save
2. Press **Copy speech settings to translated SRTs** in the Build tab and choose one or more translated SRTs

- Only SRTs whose cue numbers and times all match are changed. Others are left as they are and reported.
- Styles, voices, and speeds of the translation are replaced. Its subtitle text and TTS text stay the same.

#### Building several languages

**Build several languages…** in the Build tab creates the audio of several SRTs one after another.

1. Choose one or more SRTs with **Add SRTs…**. The language is taken from the file name; correct it if necessary
2. Choose a voice for each SRT. It starts with the voice of the Build tab
3. Press **Start**

- Speed, base WAV, max cues, dry-run and the other settings come from the Build tab
- Errors in the SRTs and missing API keys are found before anything is paid
- If one SRT fails, the others are still built. The result lists every SRT and opens the audio
- The chosen SRTs, languages and voices are kept until srtspeak is closed

#### Volume

Measures and adjusts selected compatible WAV files individually, including WAVs created outside srtspeak (requires ffmpeg). This is separate from the target LUFS option for `build` / `build-all`, which applies to generated final audio.

1. Add WAV files with **Add audio** or drag and drop, and select them in the list
2. Set the **Target loudness** (default `-14` LUFS)
3. Press **Measure selected** or **Adjust selected**

Adjusted audio is saved next to the original under a name such as `{name}_lufs_-14.wav`. The original is not changed. Click the path in the result window to open it.

#### Translate

Choose the source SRT, source language, one or more targets, and an output folder, then press **Translate**. **Suggest** creates a glossary from the SRT. **Length mode** under **More settings** controls how closely the spoken length follows the source; choose **Enforce** for a closer match. See the table in “Translate (SRT→SRT)” for each setting.

#### Settings and logs

- Settings other than the API key are saved in `gui_settings.json` in the folder the app was started from. The key is never written there.
- Spaces and line breaks in the API key are removed automatically.
- To diagnose progress, set `SRTSPEAK_GUI_PROGRESS_LOG=1`; events go to `out/work/gui_progress.log`.

## Processing notes

### TTS build

- Pipeline: parse → limit → **ja_yomi** (ja) → TTS/cache → normalize → fit → timeline → report
- TTS: xAI Grok unary REST, or Fish Audio REST for voices named `fish:<ID>` (`speed` from `--tts-speed` / per-cue settings, default 1.0)
- ja_yomi: Grok 4.7 Responses REST structured JSON, batch 10, cached by text under `out/work/{lang}/` (only changed cues are converted again)
- strip_emoticons: kaomoji stripped, and “www” in Japanese made `[laugh]`, for **TTS speak text only**; emoji kept; stored SRT cues unchanged; default **on**
- Inline speech tags: xAI tags can be written directly in SRT cue text, e.g. `<whisper>It is a secret.</whisper>[pause]`; also `[long-pause]`, `[breath]`, `[inhale]`, `[exhale]`, `[sigh]`, `[laugh]`, `[chuckle]`, `[giggle]`, `[cry]`, `[tsk]`, `[tongue-click]`, `[lip-smack]`, and `[hum-tune]`. The Japanese yomi pass protects these tags and restores them after conversion. Some players show tags written in cue text, so setting them in the SRT editor is recommended.
- Fit: ffmpeg CLI only (`atempo` 0.5–2.0 multi-stage; short cues default to pad)
- Timeline: silence canvas or base_wav; place in half-open `[start, end)`; **PCM add-mix** (clip to the representable range for each sample width; silence-canvas s16le range: `[-32768, 32767]`)
- SRT encodings: UTF-8, UTF-16 (with a BOM), and the Japanese Shift_JIS (CP932) and EUC-JP. Save others as UTF-8 first
- Language guess: the language at the end of the file name wins (`talk_ja_en.srt` is `en`)
- Audio of a cancelled build is saved with `_partial`; complete audio is never replaced by it
- Track length: last cue end + `tail_pad_ms`, or base_wav length when `--base-wav` is set
- Audio (no base): mono s16le 48 kHz WAV; with base: base native rate/channels preserved
- Cost estimate (dry-run): $15 / 1M chars (TTS text; Chat yomi not included in that figure)
- Voices: descriptions and use cases follow the xAI voice catalog; the GUI list shows each gender; it is not guessed for voices outside the built-in list; default `leo`
- `--no-cache`: skip reading TTS/ja_yomi caches; still write after success

### Translate

- Pipeline: parse → limit → per target: cache → Responses API batches → structure lock → write SRT → `translate_report.json`
- Structure lock: cue count / index / start_ms / end_ms identical to source
- Glossary optional (`terms` / `do_not_translate` / `tone`)
- length_mode `hint` (default) estimates how long the source takes to say and passes the matching number of characters for each cue, limited by its display time; `enforce` also shortens translations that are too long
- "Spoken length" in the result is relative to the source. It is estimated from average speaking rates, not measured from audio
- Translated cues come from the cache. To translate again after changing the length mode, model, glossary or thinking depth, use `--no-cache` (GUI: ignore existing translate caches)
- Translating an SRT of the same name from another folder does not overwrite the earlier translation: it is saved as `{source_stem}_{id}_{lang}.srt` with a warning
- Translations that you edited or that have speech settings (`.srtspeak.json`) are never overwritten. A different new translation is saved as `{source_stem}_new_{lang}.srt` with a warning
- Model default `grok-4.7`; batch_size default 20

## Exit codes

| Code | Meaning |
|------|---------|
| 0 | Success (`doctor` is 0 even if ffmpeg is missing) |
| 1 | Runtime errors (e.g. TTS / Japanese yomi / translate / glossary / ffmpeg) |
| 2 | Config/args/invalid SRT/**ffmpeg missing**/key missing |
| 130 | Cancelled (Ctrl+C) |

## Development

```bat
git clone https://github.com/awaku7/srtspeak.git
cd srtspeak
python -m pip install -e ".[dev,ffmpeg]"
set PYTHONPATH=src
python -m pytest -q
python -m ruff check src tests
python -m ruff format src tests
```

i18n (when messages change):

```bat
python scripts/update_i18n.py
```

## Bundled sample subtitles

| File | lang |
|------|------|
| `src/srtspeak/samples/sample_ja.srt` | `ja` |
| `src/srtspeak/samples/sample_en.srt` | `en` |

These bundled samples are available from the GUI's **Sample** menu and `srtspeak sample`. The command copies both files to `out/samples` by default, or to the folder specified by `--out`; it does not overwrite existing files.

## Before you use the audio

Check these points before you publish or sell the audio, or use it for work. The window shows them under **Before you use the audio…** at the top right.

- **Subtitles**: only use text that you may translate and read aloud. Subtitles of films or of other people's videos need the permission of their owner
- **Grok voices**: under the xAI terms the audio is yours. It contains an inaudible watermark that identifies it as made with AI
- **Fish Audio voices**: audio made with the paid model `s3-pro` may be used commercially. The free `s3-pro-free` is for tests and trials: do not use its audio to earn money or for work
- **Rights in a voice**: do not copy another person's voice without permission. Paying does not give you the rights in someone else's voice: for commercial use choose your own voice, one marked "Safe to use" on Fish Audio, or one whose owner allows it
- **Say that it is AI**: Fish Audio encourages you to say that the audio was made with AI. Video sites may require it, so follow their rules too

As of December 2026. Terms change, and this is not legal advice. Check the current terms: [xAI](https://x.ai/legal/terms-of-service-enterprise), [Fish Audio](https://fish.audio/terms/)

## License

Apache License 2.0 (see `LICENSE`). It covers the srtspeak software, not the audio you make.

## Author

Hirofumi Ukawa <hirofumi@ukawa.biz>
