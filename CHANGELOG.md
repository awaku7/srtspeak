# Changelog

All notable changes to this project are documented in this file.

## [0.2.2] - 2027-01-02

### Fixed
- Cues that only have symbols, such as “……？” or “♪”, are no longer sent to the API. They are silent, and the result tells which (Grok and Fish Audio). They could stop a build because no audio came back.
- “www” or “ｗ” in Japanese cues now becomes a laugh (`[laugh]`) instead of being sent as letters; subtitles keep “www”. The setting is the one for kaomoji under “More settings”.
- A cue of tags only, such as `[laugh]`, is silent when no audio comes back, instead of stopping the build.
- When a service sends no audio (`TTS returned no usable audio`), it is asked up to 3 times before the build stops. The error then names the cue, its text and what to do.

## [0.2.1] - 2027-01-02

### Added
- Sample subtitles (Japanese and English) come with srtspeak: a talk of about a minute, with a voice for each speaker. Choose one from "Sample" in the Build tab, or copy them with `srtspeak sample`.

## [0.2.0] - 2026-12-29

### Added
- Every setting in the window has a short explanation that appears when the mouse rests on it.
- The manuals start with "Your first audio" and a table to find what you want to do.
- "Listen to this cue" in the SRT editor plays a single cue as a build would speak it, also before saving. A build reuses the audio.
- The SRT editor marks cues whose speech is likely to be too fast for their time, and can select them all.
- Notes on rights and terms before publishing or selling the audio: in the window ("Before you use the audio…" and "Fish Audio voices…"), the README and the manuals.
- "Build several languages…" on the Build tab creates the audio of several SRTs in one go, each with its own language and voice.
- Read subtitles with Fish Audio voices, including a copy of your own voice, mixed with Grok voices cue by cue ("Fish Audio voices…" in the GUI; `--voice-id fish:<ID>`, `--fish-model` and `voices --fish` in the CLI; environment variable `FISH_API_KEY`). Public voices can be found, listened to and added in the GUI.
- Open the audio, translations, glossary, reports and their folders by clicking them in the result window.
- Register the readings of names and other words per language. They apply to all cues, and the subtitles on screen stay the same ("Readings" on the Build tab, `--readings` in the CLI).
- Support speech tags for breathing and sighs (`[breath]`, `[inhale]`, `[exhale]`, `[sigh]`, `[lip-smack]`). The SRT editor inserts pauses and sounds into the TTS text from a list. Translations are asked to keep these tags.
- Set a voice per cue in the SRT editor, and apply a style, voice and speed together to any selected cues. All cues with the same voice or style can be selected at once. Voices are also copied to translated SRTs.
- Preview the selected voice in the GUI with a short sample in the current language and speed. Each combination is synthesized once (paid) and then played from the cache.

- Translations now aim for the length of the source when spoken (length modes `hint` and `enforce`). The time the source takes to say is estimated per cue and passed as a character goal. Results show the estimated spoken length relative to the source.
- Choose how deeply the model thinks for translation (`--reasoning-effort`, "Thinking depth" in the GUI).

### Changed
- Tidier windows: rarely used items of the Build and Translate tabs are under "More settings", which names the items that differ from their initial value even while closed. The tabs scroll on low screens, the API key takes one line once it is set, all target languages are visible, and the cue list of the SRT editor is wider and resizable.
- Translate faster: think at `low` by default and translate several languages at once. Defaults are now 20 cues per request and 4 concurrent requests over all languages. Results show the time and request count. Japanese reading, glossary and language detection also use `low`.
- Translate the remaining English buttons and Japanese-only texts of the GUI.
- Place speech on the timeline much faster (same result).
- Show `[perf]` lines only with `--verbose`.
- SRT editor: stay open after saving, support the English locale, and announce cue renumbering and encoding changes before saving.
- SRT editor: after an SRT was changed elsewhere, its speech settings can be kept, matched by cue number.
- Show each voice's gender in the GUI voice list, and add the gender of the 10 voices that had none so the gender filter and `voices --voice-filter` find them.

### Fixed
- The result of adjusting the volume shows where the audio was saved, with links. After cancelling, finished files are listed; files that no longer exist are reported as errors.
- The window opens at a size that fits the height of the screen.
- "Save SRT as…" in the SRT editor also selects the language from the new file name.
- The result window was sometimes missing after a job, and the window returned to "Ready" or crashed. Closing the window during a build now stores the audio on its way before the app ends.
- Translating again no longer overwrites translations that were edited or have speech settings. The new translation is saved under a name with `_new_` and announced.
- `build-all` still builds the other languages when one fails, and `summary.json` lists the failed languages and reasons.
- Check the shape of a glossary before the paid suggestion. Glossaries of another shape lost their content, and unreadable ones lost the suggestion.
- Report a missing ffmpeg before the Japanese reading pass uses the API.
- Show the cue count on the Translate tab and suggest a glossary also for cues that overlap in time.
- `srtspeak --locale ja gui` now uses the given language.
- Remember when no target language is checked.
- Do not send formatting tags such as `<i>` in TTS text to the speech API.
- A cancelled build is shown as cancelled instead of finished, and result states are translated.
- Cancelled builds, dry runs and runs over the first cues no longer replace the record of complete audio (`report_{name}_{id}.json`). Their records are saved with `_partial`, `_dry_run` and `_firstN`. `report.json` still describes the latest run.
- Repeat a translation request once also when cue numbers are missing or a translation is empty. Translations that contain only tags, and unusable values, no longer fail forever from the cache.
- Translate the warnings and errors of the translation.
- Report when a loudness target was missed to protect loud peaks.
- `build` and `dry-run` explain wrong values and exit with code 2 instead of showing a traceback, also when no API key can be entered. Ctrl+C works while the key is asked for.
- The SRT editor announces and removes typed formatting tags such as `<i>` when saving. They stayed in the file but were hidden the next time.
- Clicking the SRT field and leaving it reset the chosen or detected language to the guess from the file name.
- `--lang JA` and `--lang jp` now use the Japanese reading pass and write to `out/ja`.
- The SRT editor announces when an overwrite discards changes made by another app after the file was opened.
- Do not process SRTs in non-Japanese legacy encodings as garbled text; ask to save them as UTF-8.
- Language detection allows more output tokens, accepts regions such as `en-US`, and reports unsupported languages.
- The progress of a Japanese build no longer drops from 100% to 2%, and the remaining English progress texts are translated.
- Read glossaries in UTF-8 with a BOM and lower-case language keys such as `pt-br`.
- `build-all` rejects two SRTs for one language. An output file that cannot be written and an unusable `voices` response no longer show a traceback.
- A translated SRT such as `talk_ja_en.srt` was taken for the source language. `pt-PT` and `pt-BR` are now told apart.
- Broken or empty audio and empty Japanese readings are no longer kept, so a retry creates them again.
- Cancelling a rebuild or processing only the first cues no longer replaces complete audio or translations. Cancelled audio is saved with `_partial`, and the first N cues with `_firstN`. A trial with `--no-cache` no longer discards the other cached translations.
- Report cues whose narration is cut off because the base WAV is shorter than the SRT.
- Do not send position and format codes such as `{\an8}` to TTS and translation, and keep text such as "1 < 2 and 3 > 2".
- Read SRTs in UTF-16 (with a byte order mark) and SRTs without blank lines between cues.
- Write MP3 files for base WAVs of 96 kHz or 5.1 channels.
- `build-all` checks every SRT before the first request.
- A glossary suggestion can be cancelled while waiting for the response.
- Kaomoji removal dropped ordinary parentheses such as (part-time) and missed faces such as (・∀・).
- Cache Japanese readings by cue text, so that editing one cue or trying `--limit` no longer converts everything again.
- A blank line in a translation made it fail permanently.
- Do not reuse an existing output SRT when the translation cache is missing; it could keep translations of an older source text.
- Translating an SRT of the same name from another folder no longer overwrites the earlier translation.
- Report a missing glossary (`--glossary` / `--merge`, GUI) instead of ignoring it.
- `--help` with `--locale` was shown in the language of the OS.
- Start the GUI even when `gui_settings.json` is broken.
- Reject `--max-speed` below 1 and a negative `--tail-pad-ms`.
- Reject an unreadable `--base-wav` before using the API. ffmpeg failures and Japanese reading API errors exit with code 1 and a message.
- An API key typed in the GUI now takes priority over the environment variable.
- The translation length mode `report-only` reports cues that are too long for their display time (it behaved like `off`). `enforce` also reports cues that remain too long.
- Convert TTS-only text with the Japanese reading pass instead of the unused subtitle text (kanji was sent as is), and include TTS-only text and speech tags in dry-run character counts and costs.
- SRT editor: announce before saving that formatting tags and positions are removed, and ask to save when closing after speech settings were kept or discarded.
- SRT editor: ask before discarding unsaved changes, delete every selected cue, add cues after the current one, and stop Enter in a time field from pressing a button.
- SRT editor: select the cue that has an input error, open SRTs with overlapping cues without changing their times, and never replace an unconfirmed file when saving under a new name.
- Restore both files when saving an SRT or its speech settings fails, and do not repeat a style tag that already encloses the text.
- Stop sending parallel TTS / Japanese-reading requests after cancellation or an error, and cache results already received so a rerun does not pay for them again.
- Place narration correctly when mixing into a mono `--base-wav` (it could start late and play at half speed).
- Match narration level to 8/24/32-bit `--base-wav` files.
- Keep xAI speech tags such as `<whisper>` written in SRT text for TTS and the SRT editor. Other HTML-like tags are still removed, and translation still uses plain text.
- Cache TTS audio as received instead of resampled to the `--base-wav` rate. Entries cached by earlier versions with a low-rate base WAV remain; rebuild with `--no-cache` to replace them.
- Retry temporary errors (429/500/502/503/504 and network failures) for translation, Japanese reading, and glossary requests as well as TTS; retry a read timeout once.

### Documentation
- Add Word user manuals in English and Japanese to `docs`, covering the window and the commands.
- Rewrite the GUI chapter of the README as step-by-step instructions, covering the SRT editor, voice preview, and volume tab.

## [0.1.10] - 2026-11-24

### Added
- Add a GUI SRT editor for cue text/timing and per-cue Grok speech direction, with TTS-only sidecar profiles.
- Support confirmed overwrite as well as Save As in the SRT editor.
- Support applying one delivery style to multiple selected cues in the editor.
- Add one-action style/speed propagation from a reference SRT to multiple structurally matching translated SRTs.
- Expose xAI TTS speed (`0.7`–`1.5`) globally and per cue; support expressive xAI speech tags.

### Tests
- Full test suite passes (269 tests).

## [0.1.9] - 2026-11-18

### Changed
- Add a dedicated GUI volume tab for per-file two-pass LUFS measurement and normalization, with WAV drag-and-drop.
- Add concurrent API request controls for Japanese yomi and TTS in builds; set translation concurrency to 2 by default.
- Display build and translation output naming patterns in the GUI and CLI help.

### Tests
- Full test suite passes (237 tests).

## [0.1.8] - 2026-11-17

### Changed
- Add a voice-gender filter for male and female voices in the GUI.
- Keep voices with undocumented gender available under “all” without guessing.

### Tests
- Full test suite passes (228 tests).

## [0.1.7] - 2026-11-08

### Changed
- Migrate translation, glossary suggestion, Japanese yomi, and language detection to the xAI Responses REST API; default text model is `grok-4.7`.
- Keep Responses requests un-stored and preserve the existing TTS `/v1/tts` integration.
- Add SRT validation and collision-resistant per-input build output names.
- Make replacing a ready API key an explicit GUI action.

### Tests
- Full test suite passes (212 tests).

## [0.1.5] - 2026-07-25

### Changed
- Default work and translate output roots nested under `out/`:
  - `DEFAULT_WORK_DIR` → `out/work`
  - `DEFAULT_SRT_GEN_DIR` → `out/srt_gen`
  - build out root remains `out` (`DEFAULT_OUT_ROOT`)
- CLI/GUI/pipeline/translate use shared constants from `util.py`.
- `.gitignore` keeps ignoring top-level legacy `work/` and `srt_gen/`.

### Documentation
- Sync DESIGN, READMEs, SRT_TRANSLATE_DESIGN, CHANGELOG paths to `out/work` and `out/srt_gen`.
- Repair en/ja gettext catalogs (headers, obsolete entries); work-dir / out help strings.

## [0.1.4] - 2026-07-23

### Changed
- Package version bump to 0.1.4.
- Align `src/srtspeak/__init__.py` `__version__` with `pyproject.toml` (was 0.1.1).
- Core dependencies now include `PySide6>=6.6` and `keyring>=25` (removed optional `[gui]` extra).
- API key whitespace/newlines normalized via `normalize_api_key()` on all resolve/save paths.
- GUI API-key status/placeholder shows load source (env / keyring / DPAPI / session).
- GUI output folders use absolute paths with directory pickers (Build + Translate).
- GUI completion dialog is non-modal; main window stays open after jobs finish.
- Language detect uses the same API-key resolve chain as build/translate.
- CLI/GUI default `PYTHONUTF8=1` and `PYTHONIOENCODING=utf-8` when unset.
- Remove Windows helper scripts `run_gui.bat` / `run_doctor.bat` / `run_srtspeak.bat`.

### Documentation
- Sync `DESIGN.md`, `README.md`, and `README.ja.md` with core GUI deps, key UX, absolute out dirs, UTF-8 defaults, and bat removal.

## [0.1.3] - 2026-03-22

### Added
- Secure API key persistence via OS credential store (`keyring`): Windows Credential Locker, macOS Keychain, Linux Secret Service/KWallet.
- GUI **Save on this PC** / **Clear saved** for the API key (no plaintext in `gui_settings.json`).
- Legacy Windows DPAPI file store kept as read/migrate fallback under `%LOCALAPPDATA%\srtspeak\`.
- Filename language guess: native labels (`日本語`, `ไทย`, `中文`, …) and whole-token codes (`_en`, `-ja`); no false `en` match inside `tenku`.
- GUI applies filename language guess on Browse / path commit (Build language + Translate source language).

### Changed
- `glossary.json` thinned to proper-noun-centric terms (faster translate prompts).
- GUI translate progress uses a thread-safe queue so Chat heartbeats update the status bar live.
- Diagnostic GUI progress log default OFF; when enabled writes `out/work/gui_progress.log` only.
- Optional deps: `keyring>=25` on `[gui]` and `[dev]`.
- Translate cache redesigned: `out/work/translate/by_out/{tgt}__{out_name}.json` (index→`{src,tgt}`), seed from existing output SRT; old per-cue sha256 keys unused.

### Fixed
- Translate tab status stuck on “Running…” while Grok Chat was in flight.
- Live translate cache hits were always 0 (hash key mismatch); fixed by out-filename cache + SRT seed.

## [0.1.2] - 2026-07-19

### Added
- `srtspeak translate`: multi-target SRT→SRT translation via Grok Chat (timing-locked; `TranslateConfig`).
- `srtspeak glossary-suggest`: glossary JSON proposal from source SRT.
- GUI **Translate** tab (targets, glossary + Suggest, length mode, naming, fail-fast, no-cache).
- Build/translate `--no-cache` (skip read; still write after success).
- Build `--strip-emoticons` / `--no-strip-emoticons` (default on): kaomoji stripped for TTS speak text only; emoji kept; SRT unchanged (`core/text_sanitize.py`).

### Changed
- `BuildConfig.strip_emoticons` default **True** (was documented as MVP no-op).
- GUI settings file: `gui_settings.json` (not `gui.json`).
- `doctor` reports translate and glossary-suggest backends.

### Documentation
- Align `DESIGN.md`, `README.md`, and `README.ja.md` with the current implementation (translate, glossary-suggest, strip_emoticons, no_cache, GUI tabs, package layout).
- `docs/SRT_TRANSLATE_DESIGN.md`: mark implemented CLI/GUI/config fields (naming, no_cache, fail_fast, heartbeat).

## [0.1.1] - prior

### Changed
- Version bump 0.1.0 → 0.1.1.

## [0.1.0] - prior

### Added
- Initial Apache-2.0 release prep and PyPI metadata.
- Multilingual SRT TTS pipeline (parse → ja_yomi → TTS → fit → timeline).
- CLI and GUI entry points.
