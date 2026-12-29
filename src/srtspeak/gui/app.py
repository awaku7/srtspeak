"""PySide6 GUI: Build + Translate tabs (core dependency)."""

from __future__ import annotations

import json
import os
import queue
import sys
import threading
from pathlib import Path


def main(locale: str | None = None) -> int:
    os.environ.setdefault("PYTHONUTF8", "1")
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    try:
        from PySide6.QtCore import QSize, Qt, QTimer, Signal
        from PySide6.QtWidgets import (
            QApplication,
            QCheckBox,
            QComboBox,
            QDoubleSpinBox,
            QDialog,
            QFileDialog,
            QFormLayout,
                QHBoxLayout,
            QLabel,
            QLineEdit,
            QListWidget,
            QListWidgetItem,
            QMainWindow,
            QMenu,
            QMessageBox,
            QProgressBar,
            QPushButton,
            QSpinBox,
            QTabWidget,
            QVBoxLayout,
            QWidget,
        )
    except ImportError as exc:
        print(f"PySide6 required: {exc}", file=sys.stderr)
        return 2

    from srtspeak.core.cancel import BuildCancelled, CancellationToken
    from srtspeak.core.ffmpeg_resolve import resolve_ffmpeg
    from srtspeak.core.languages import (
        closest_language_code,
        guess_lang_from_filename,
        internal_lang_from_code,
        list_language_options,
        normalize_language_code,
        resolve_language_code,
    )
    from srtspeak.core.models import BuildConfig, TranslateConfig
    from srtspeak.core.pipeline import (
        BuildService,
        measure_loudness,
        loudness_notice,
        normalize_loudness_file,
    )
    from srtspeak.core.progress import ProgressEvent
    from srtspeak.core.secrets import (
        api_key_status,
        clear_api_key_secure,
        has_api_key_secure,
        normalize_api_key,
        resolve_api_key,
        resolve_fish_api_key,
        save_api_key_secure,
        secure_store_available,
    )
    from srtspeak.core.readings import (
        DEFAULT_READINGS_FILE,
        load_readings,
    )
    from srtspeak.core.cue_preview import SpeechEstimate, estimate_speech, make_cue_preview
    from srtspeak.core.srt_parser import (
        Cue,
        SrtEncodingError,
        SrtParseError,
        has_dropped_formatting,
        parse_srt,
        read_srt_text,
    )
    from srtspeak.core.speech_profiles import (
        CueSpeechProfile,
        SpeechProfileMismatchError,
        copy_speech_styles,
        load_speech_profiles,
    )
    from srtspeak.core.srt_translate import TranslateError, run_translate
    from srtspeak.core.multi_build import run_builds
    from srtspeak.gui.cue_preview import PreviewJob
    from srtspeak.gui.multi_build_dialog import (
        BuildItem,
        MultiBuildDialog,
        guess_language_code,
    )
    from srtspeak.gui.settings import load_settings, save_settings
    from srtspeak.gui.result_links import set_linked_text
    from srtspeak.gui.fish_dialog import FishVoicesDialog
    from srtspeak.gui.form_parts import (
        DetailsSection,
        Page,
        WheelGuard,
        align_labels,
        field_row,
    )
    from srtspeak.gui.readings_dialog import ReadingsDialog
    from srtspeak.gui.srt_editor import SrtEditorDialog
    from srtspeak.gui.tooltips import explain, explain_rows
    from srtspeak.gui.usage_notes import UsageNotesDialog
    from srtspeak.gui.voice_preview import VoicePreviewButton
    from srtspeak.core.translate_glossary import (
        GlossaryError,
        load_glossary,
        merge_glossary,
        save_glossary,
        suggest_glossary,
    )
    from srtspeak.core.samples import SAMPLE_LANGUAGES, SAMPLES_DIR_NAME, copy_sample
    from srtspeak.core.util import resolve_out_dir, DEFAULT_OUT_ROOT, DEFAULT_WORK_DIR, DEFAULT_SRT_GEN_DIR
    from srtspeak.core.voice_preview import PreviewRequest
    from srtspeak.core.fish_audio import (
        DEFAULT_FISH_MODEL,
        FISH_MODELS,
        load_fish_voices,
        registered_voices,
        voice_name,
    )
    from srtspeak.core.pipeline import required_api_keys
    from srtspeak.core.voices import (
        DEFAULT_VOICE_ID,
        is_fish_voice,
        list_builtin_voices,
        voice_label,
    )
    from srtspeak.core.xai_responses import (
        DEFAULT_GROK_MODEL,
        DEFAULT_REASONING_EFFORT,
        request_responses_text,
    )
    from srtspeak.i18n import _, setup_i18n
    from srtspeak.progress_i18n import format_gui_progress_label, localize_message, localize_stage

    setup_i18n(locale)

    _SETTINGS_FILE = Path("gui_settings.json")

    def _load_settings() -> dict:
        return load_settings(_SETTINGS_FILE)

    class WavDropListWidget(QListWidget):
        files_dropped = Signal(list)
        delete_requested = Signal()

        def __init__(self) -> None:
            super().__init__()
            self.setAcceptDrops(True)
            self.setDropIndicatorShown(True)
            self.setDragDropMode(QListWidget.DragDropMode.DropOnly)

        @staticmethod
        def _has_wav_urls(event: object) -> bool:
            mime_data = event.mimeData()  # type: ignore[attr-defined]
            return mime_data.hasUrls() and any(
                url.isLocalFile()
                and Path(url.toLocalFile()).suffix.lower() == ".wav"
                for url in mime_data.urls()
            )

        def dragEnterEvent(self, event) -> None:  # noqa: N802
            if self._has_wav_urls(event):
                event.acceptProposedAction()
                return
            super().dragEnterEvent(event)

        def dragMoveEvent(self, event) -> None:  # noqa: N802
            if self._has_wav_urls(event):
                event.acceptProposedAction()
                return
            super().dragMoveEvent(event)

        def dropEvent(self, event) -> None:  # noqa: N802
            if not self._has_wav_urls(event):
                super().dropEvent(event)
                return
            files = [
                url.toLocalFile()
                for url in event.mimeData().urls()
                if url.isLocalFile()
                and Path(url.toLocalFile()).suffix.lower() == ".wav"
            ]
            self.files_dropped.emit(files)
            event.acceptProposedAction()

        def keyPressEvent(self, event) -> None:  # noqa: N802
            if event.key() == Qt.Key.Key_Delete:
                self.delete_requested.emit()
                event.accept()
                return
            super().keyPressEvent(event)

    def _save_settings(data: dict) -> None:
        save_settings(_SETTINGS_FILE, data)

    def _status_text(status: str) -> str:
        return {
            "ok": _("succeeded"),
            "ok_with_warnings": _("succeeded, with warnings"),
            "partial": _("partly failed"),
            "error": _("failed"),
            "cancelled": _("cancelled"),
        }.get(status, status)

    def _diag_log_dir() -> Path:
        """Fixed diagnostic log dir under out/work (not process cwd)."""
        return DEFAULT_WORK_DIR

    def _log_crash(err: str) -> None:
        try:
            d = _diag_log_dir()
            d.mkdir(parents=True, exist_ok=True)
            with open(d / "gui_crash_py.log", "a", encoding="utf-8") as f:
                f.write(f"[CRASH] {err}\n")
        except OSError:
            pass

    def _log_progress(msg: str) -> None:
        """Append GUI progress diagnostics when SRTSPEAK_GUI_PROGRESS_LOG=1.

        Default OFF. Path: out/work/gui_progress.log.
        """
        flag = os.environ.get("SRTSPEAK_GUI_PROGRESS_LOG", "0").strip().lower()
        if flag not in ("1", "true", "yes", "on"):
            return
        try:
            import time as _time

            d = _diag_log_dir()
            d.mkdir(parents=True, exist_ok=True)
            with open(d / "gui_progress.log", "a", encoding="utf-8") as f:
                f.write(f"{_time.strftime('%H:%M:%S')} {msg}\n")
        except OSError:
            pass

    class JobWorker:
        """Base of the jobs that run in their own thread.

        A job never touches the window. It leaves progress and its outcome here, and
        a timer of the window fetches them. Qt signals between the threads are not
        used: PySide can run the receiving method in the job's thread, which loses
        results or crashes the app.
        """

        token: CancellationToken
        progress_q: queue.SimpleQueue
        outcome: tuple[str, object] | None = None

        def run(self) -> None:
            raise NotImplementedError

        def _emit_progress(self, ev: object) -> None:
            self.progress_q.put(ev)

        def _succeed(self, report: object) -> None:
            self.outcome = ("ok", report)

        def _fail(self, message: str) -> None:
            self.outcome = ("err", message)

    class BuildWorker(JobWorker):
        def __init__(
            self,
            config: BuildConfig,
            api_key: str | None,
            token: CancellationToken,
            fish_api_key: str | None = None,
        ) -> None:
            self.config = config
            self.api_key = api_key
            self.fish_api_key = fish_api_key
            self.token = token

        def run(self) -> None:
            try:
                svc = BuildService(
                    self.config,
                    api_key=self.api_key,
                    fish_api_key=self.fish_api_key,
                    progress_cb=self._emit_progress,
                    cancel_token=self.token,
                )
                report = svc.run()
                self._succeed(report)
            except BuildCancelled:
                self._fail("cancelled")
            except Exception as exc:  # noqa: BLE001
                import traceback

                _log_crash(traceback.format_exc())
                self._fail(str(exc))

    class MultiBuildWorker(JobWorker):
        def __init__(
            self,
            configs: list[BuildConfig],
            api_key: str,
            fish_api_key: str,
            token: CancellationToken,
        ) -> None:
            self.configs = configs
            self.api_key = api_key
            self.fish_api_key = fish_api_key
            self.token = token

        def run(self) -> None:
            try:
                self._succeed(
                    run_builds(
                        self.configs,
                        api_key=self.api_key,
                        fish_api_key=self.fish_api_key,
                        progress_cb=self._emit_progress,
                        cancel_token=self.token,
                    )
                )
            except Exception as exc:  # noqa: BLE001
                import traceback

                _log_crash(traceback.format_exc())
                self._fail(str(exc))

    class VolumeWorker(JobWorker):
        def __init__(
            self,
            paths: list[Path],
            action: str,
            target_lufs: float,
            token: CancellationToken,
        ) -> None:
            self.paths = paths
            self.action = action
            self.target_lufs = target_lufs
            self.token = token

        def _output_path(self, source: Path) -> Path:
            tag = f"_lufs_{self.target_lufs:g}"
            candidate = source.with_name(f"{source.stem}{tag}.wav")
            number = 2
            while candidate.exists() or candidate.resolve() == source.resolve():
                candidate = source.with_name(f"{source.stem}{tag}_{number}.wav")
                number += 1
            return candidate

        def run(self) -> None:
            try:
                ffmpeg = resolve_ffmpeg().ffmpeg
                results: list[dict[str, object]] = []
                total = len(self.paths)
                status = ""
                for index, source in enumerate(self.paths, start=1):
                    if self.token.cancelled:
                        status = "cancelled"  # show the files that are done
                        break
                    result: dict[str, object] = {"path": str(source)}
                    try:
                        if not source.is_file():
                            raise FileNotFoundError(_("File not found."))
                        if self.action == "measure":
                            result["stats"] = measure_loudness(
                                source,
                                target_lufs=self.target_lufs,
                                ffmpeg=ffmpeg,
                            )
                        else:
                            output_path = self._output_path(source)
                            result["stats"] = normalize_loudness_file(
                                source,
                                output_path,
                                target_lufs=self.target_lufs,
                                ffmpeg=ffmpeg,
                            )
                            result["output_path"] = str(output_path)
                    except Exception as exc:  # noqa: BLE001
                        result["error"] = str(exc)
                    results.append(result)
                    self._emit_progress(
                        ProgressEvent(
                            percent=100.0 * index / total if total else 100.0,
                            stage="volume",
                            current=index,
                            total=total,
                            message=f"{self.action}: {source.name}",
                        )
                    )
                failed = sum("error" in result for result in results)
                if not status and failed:
                    status = "error" if failed == len(results) else "partial"
                self._succeed(
                    {
                        "status": status or "ok",
                        "action": self.action,
                        "target_lufs": self.target_lufs,
                        "results": results,
                    }
                )
            except Exception as exc:  # noqa: BLE001
                self._fail(str(exc))

    class TranslateWorker(JobWorker):
        def __init__(
            self,
            config: TranslateConfig,
            api_key: str,
            token: CancellationToken,
        ) -> None:
            self.config = config
            self.api_key = api_key
            self.token = token

        def run(self) -> None:
            try:
                report = run_translate(
                    self.config,
                    api_key=self.api_key,
                    progress_cb=self._emit_progress,
                    cancel_token=self.token,
                )
                self._succeed(report)
            except BuildCancelled:
                self._fail("cancelled")
            except TranslateError as exc:
                self._fail(str(exc))
            except Exception as exc:  # noqa: BLE001
                import traceback

                _log_crash(traceback.format_exc())
                self._fail(str(exc))

    class GlossaryWorker(JobWorker):
        def __init__(
            self,
            *,
            srt_path: Path,
            source_lang: str,
            targets: list[str],
            out_path: Path,
            api_key: str,
            merge_existing: bool,
            token: CancellationToken,
            limit: int | None,
        ) -> None:
            self.srt_path = srt_path
            self.source_lang = source_lang
            self.targets = targets
            self.out_path = out_path
            self.api_key = api_key
            self.merge_existing = merge_existing
            self.token = token
            self.limit = limit

        def run(self) -> None:
            try:
                from srtspeak.core.srt_parser import apply_limit, parse_srt, read_srt_text

                self.token.check()
                base: dict = {}
                if self.merge_existing and self.out_path.is_file():
                    base = load_glossary(self.out_path)  # before the paid request
                cues = parse_srt(
                    read_srt_text(self.srt_path)[0],
                    fix_overlap=False,
                    keep_speech_tags=False,
                )
                cues = apply_limit(cues, self.limit)
                suggested = suggest_glossary(
                    cues,
                    source_lang=self.source_lang,
                    targets=self.targets,
                    api_key=self.api_key,
                    progress_cb=self._emit_progress,
                    cancel_token=self.token,
                )
                if base:
                    suggested = merge_glossary(base, suggested, prefer="base")
                save_glossary(self.out_path, suggested)
                self._succeed(
                    {
                        "status": "ok",
                        "path": str(self.out_path),
                        "terms": len(suggested.get("terms") or []),
                        "tone": suggested.get("tone") or "",
                    }
                )
            except BuildCancelled:
                self._fail("cancelled")
            except GlossaryError as exc:
                self._fail(str(exc))
            except Exception as exc:  # noqa: BLE001
                import traceback

                _log_crash(traceback.format_exc())
                self._fail(str(exc))

    class MainWindow(QMainWindow):
        def __init__(self) -> None:
            super().__init__()
            self.setWindowTitle("srtspeak")
            self._token = CancellationToken()
            self._thread: threading.Thread | None = None
            self._worker: JobWorker | None = None
            self._session_key: str | None = None
            self._fish_session_key: str | None = None
            self._fish_model = DEFAULT_FISH_MODEL
            self._multi_items: list[BuildItem] = []  # kept while the app runs
            self._key_override_enabled = False
            self._job_kind: str | None = None
            self._last_result_kind: str = "build"
            self._result_boxes: list[QMessageBox] = []
            self._latest_progress: ProgressEvent | None = None
            self._progress_q: queue.SimpleQueue = queue.SimpleQueue()
            self._last_browse_dir: str = ""
            self._progress_timer = QTimer(self)
            self._progress_timer.setInterval(80)
            self._progress_timer.timeout.connect(self._poll_job)

            root = QWidget()
            self.setCentralWidget(root)
            outer = QVBoxLayout(root)

            # Shared API key: one line once a key is ready
            self.key_edit = QLineEdit()
            self.key_edit.setEchoMode(QLineEdit.EchoMode.Password)
            self.key_edit.setMinimumWidth(280)
            self.change_key_btn = QPushButton(_("Change / Override"))
            self.change_key_btn.setVisible(False)
            self.change_key_btn.clicked.connect(self._toggle_key_override)
            self.save_key_btn = QPushButton(_("Save on this PC"))
            self.save_key_btn.setEnabled(secure_store_available())
            explain(
                _("Keeps the key on this PC, so that you need not enter it again")
                if secure_store_available()
                else _(
                    "No secure store. Install: pip install keyring "
                    "(or set XAI_API_KEY)."
                ),
                self.save_key_btn,
            )
            self.clear_key_btn = QPushButton(_("Clear saved"))
            self.clear_key_btn.setEnabled(
                secure_store_available() and has_api_key_secure()
            )
            self.save_key_btn.clicked.connect(self._save_api_key_secure)
            self.clear_key_btn.clicked.connect(self._clear_api_key_secure)
            explain(
                _(
                    "Paste the API key of xAI here. It is used until you close "
                    "srtspeak, unless you save it on this PC."
                ),
                self.key_edit,
            )
            explain(
                _("Use another key than the one that is set, or delete the saved key"),
                self.change_key_btn,
            )
            explain(
                _(
                    "Deletes the key saved on this PC. A key in an environment "
                    "variable stays."
                ),
                self.clear_key_btn,
            )
            self.key_status = QLabel(self._key_status_text())
            self.key_status.setWordWrap(True)
            outer.addWidget(
                field_row(
                    QLabel(_("API key (XAI_API_KEY)")),
                    self.key_status,
                    self.change_key_btn,
                    stretch=1,
                )
            )
            self.key_entry = field_row(
                self.key_edit, self.save_key_btn, self.clear_key_btn
            )
            outer.addWidget(self.key_entry)

            self.tabs = QTabWidget()
            outer.addWidget(self.tabs)

            self._build_tab = Page()
            self._translate_tab = Page()
            self._volume_tab = QWidget()
            self.tabs.addTab(self._build_tab, _("Build"))
            self.tabs.addTab(self._translate_tab, _("Translate"))
            self.tabs.addTab(self._volume_tab, _("Volume"))
            notes_btn = QPushButton(_("Before you use the audio…"))
            notes_btn.setFlat(True)
            explain(
                _("Rights and terms to check before you publish or sell the audio"),
                notes_btn,
            )
            notes_btn.clicked.connect(self._show_usage_notes)
            self.tabs.setCornerWidget(notes_btn)

            self._init_build_tab()
            self._init_translate_tab()
            self._init_volume_tab()
            self._wheel_guard = WheelGuard(self)
            for page in (self._build_tab, self._translate_tab):
                self._wheel_guard.protect(page)

            # Shared progress + actions
            self.bar = QProgressBar()
            self.bar.setRange(0, 1000)
            self.label = QLabel(_("Ready"))
            self.label.setTextFormat(Qt.TextFormat.PlainText)
            self.label.setWordWrap(True)
            self.label.setMinimumHeight(18)
            outer.addWidget(self.bar)
            outer.addWidget(self.label)

            btns = QHBoxLayout()
            self.start_btn = QPushButton(_("Start"))
            self.cancel_btn = QPushButton(_("Cancel"))
            self.cancel_btn.setEnabled(False)
            explain(
                _(
                    "Stops once the requests already sent have finished. The finished "
                    "parts are kept and used the next time."
                ),
                self.cancel_btn,
            )
            self.start_btn.clicked.connect(self._start)
            self.cancel_btn.clicked.connect(self._cancel)
            btns.addWidget(self.start_btn)
            btns.addWidget(self.cancel_btn)
            outer.addLayout(btns)

            self.tabs.currentChanged.connect(self._on_tab_changed)
            self._loading_settings = True
            self._load_and_apply_settings()
            self._loading_settings = False
            self._refresh_volume_action_buttons()
            self._refresh_key_ui()
            self._on_tab_changed(self.tabs.currentIndex())
            screen = self.screen().availableGeometry()
            self.resize(min(880, screen.width()), min(760, screen.height() - 40))

        def _show_usage_notes(self, *_args: object) -> None:
            dialog = UsageNotesDialog(self)
            dialog.exec()
            dialog.deleteLater()

        def _key_status_text(self) -> str:
            # Same priority as _current_api_key: a typed key comes first.
            if self._session_key:
                return _("API key ready (this session)")
            st = api_key_status()
            if st == "set (env)":
                return _("API key ready (from environment)")
            if st == "set (keyring)":
                return _("API key ready (from keyring)")
            if st == "set (dpapi)":
                return _("API key ready (from DPAPI)")
            return _("No API key yet — paste it below")

        def _refresh_key_ui(self) -> None:
            self.key_status.setText(self._key_status_text())
            avail = secure_store_available()
            if hasattr(self, "save_key_btn"):
                self.save_key_btn.setEnabled(avail)
            if hasattr(self, "clear_key_btn"):
                self.clear_key_btn.setEnabled(avail and has_api_key_secure())
            st = api_key_status()
            ready = st in ("set (env)", "set (keyring)", "set (dpapi)") or bool(
                self._session_key
            )
            self.key_edit.setEnabled(not ready or self._key_override_enabled)
            self.key_entry.setVisible(self.key_edit.isEnabled())
            show_change = ready or self._key_override_enabled
            self.change_key_btn.setVisible(show_change)
            self.change_key_btn.setEnabled(show_change)
            self.change_key_btn.setText(
                _("Cancel") if self._key_override_enabled else _("Change / Override")
            )
            if self._key_override_enabled:
                ph = _("Type an API key to override the current key")
            elif ready:
                ph = _("API key ready — use Change / Override to replace")
            else:
                ph = _("Paste API key here")
            self.key_edit.setPlaceholderText(ph)

        def _toggle_key_override(self) -> None:
            self._key_override_enabled = not self._key_override_enabled
            self.key_edit.clear()
            self._refresh_key_ui()
            if self._key_override_enabled:
                self.key_edit.setFocus()

        def _current_api_key(self) -> str:
            """Resolve key for GUI actions: field > session > env > keyring/dpapi."""
            typed = normalize_api_key(self.key_edit.text())
            if self._key_override_enabled and not typed:
                return ""
            if typed:
                self._session_key = typed
                self._key_override_enabled = False
                self.key_edit.clear()
                self._refresh_key_ui()
            return (
                resolve_api_key(
                    prompt=False, session_key=self._session_key, prefer_session=True
                )
                or ""
            )

        def _save_api_key_secure(self) -> None:
            if not secure_store_available():
                QMessageBox.warning(
                    self,
                    _("Error"),
                    _(
                        "No secure store. Install: pip install keyring "
                        "(or set XAI_API_KEY)."
                    ),
                )
                return
            key = self._current_api_key()
            if not key:
                QMessageBox.warning(
                    self,
                    _("Error"),
                    _(
                        "Enter an API key above first "
                        "(or set XAI_API_KEY in the environment)."
                    ),
                )
                return
            try:
                backend = save_api_key_secure(key)
            except (OSError, ValueError) as exc:
                QMessageBox.critical(
                    self,
                    _("Error"),
                    _("Could not save key: ") + str(exc),
                )
                return
            # Keep the session key only while another source would win without it.
            self._session_key = None if resolve_api_key(prompt=False) == key else key
            self._key_override_enabled = False
            # Do not leave plaintext lingering in the field after save.
            self.key_edit.clear()
            self._refresh_key_ui()
            QMessageBox.information(
                self,
                _("Saved"),
                _(
                    "API key saved in the OS credential store "
                    "(this user only).\n"
                    "Backend: "
                )
                + str(backend),
            )

        def _clear_api_key_secure(self) -> None:
            removed = clear_api_key_secure()
            self._refresh_key_ui()
            if removed:
                QMessageBox.information(
                    self,
                    _("Cleared"),
                    _("Saved API key removed from this PC."),
                )
            else:
                QMessageBox.information(
                    self,
                    _("Cleared"),
                    _("No saved API key found."),
                )

        def _on_tab_changed(self, _index: int) -> None:
            if self._job_running():
                return
            tab = self.tabs.currentWidget()
            is_volume_tab = tab is self._volume_tab
            self.start_btn.setVisible(not is_volume_tab)
            self.cancel_btn.setVisible(not is_volume_tab)
            if tab is self._translate_tab:
                self.start_btn.setText(_("Translate"))
            elif not is_volume_tab:
                self.start_btn.setText(_("Start"))

        # ----- Build tab -----
        def _init_build_tab(self) -> None:
            layout = QVBoxLayout(self._build_tab.body)
            form = QFormLayout()

            self.srt_edit = QLineEdit()
            self.srt_edit.editingFinished.connect(self._on_srt_path_changed)
            self.srt_edit.editingFinished.connect(self._save_current_settings)
            browse = QPushButton("…")
            browse.clicked.connect(self._browse_srt)
            edit_srt_btn = QPushButton(_("Edit SRT / speech"))
            edit_srt_btn.clicked.connect(self._edit_srt)
            self.sample_btn = QPushButton(_("Sample"))
            sample_menu = QMenu(self.sample_btn)
            for opt in list_language_options():
                if opt.code in SAMPLE_LANGUAGES:
                    sample_menu.addAction(_(opt.label)).setData(opt.code)
            sample_menu.triggered.connect(lambda a: self._use_sample(a.data()))
            self.sample_btn.setMenu(sample_menu)
            form.addRow(
                _("SRT file"),
                field_row(self.srt_edit, browse, self.sample_btn, edit_srt_btn),
            )
            self.cue_count_label = QLabel(_("Cues: —"))
            form.addRow("", self.cue_count_label)

            self.lang_combo = QComboBox()
            for opt in list_language_options():
                label = _("{name} ({code})").format(name=_(opt.label), code=opt.code)
                self.lang_combo.addItem(label, opt.code)
            self._select_language_code(self.lang_combo, "ja")
            self.lang_combo.currentIndexChanged.connect(self._save_current_settings)
            detect_btn = QPushButton(_("Detect"))
            detect_btn.clicked.connect(self._detect_language_build)
            form.addRow(_("Language"), field_row(self.lang_combo, detect_btn))

            self.voice_gender_combo = QComboBox()
            self.voice_gender_combo.addItem(_("Any gender"), "all")
            explain(_("Show only voices of this gender"), self.voice_gender_combo)
            self.voice_gender_combo.addItem(_("Male"), "male")
            self.voice_gender_combo.addItem(_("Female"), "female")
            self.voice_gender_combo.currentIndexChanged.connect(
                self._refresh_voice_options
            )

            self.voice_combo = QComboBox()
            # Long names, such as those of Fish Audio voices, must not widen the window.
            self.voice_combo.setSizeAdjustPolicy(
                QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
            )
            self.voice_combo.setMinimumContentsLength(16)
            self._refresh_voice_options()
            idx = self.voice_combo.findData(DEFAULT_VOICE_ID)
            if idx >= 0:
                self.voice_combo.setCurrentIndex(idx)
            self.voice_combo.currentIndexChanged.connect(self._save_current_settings)
            self.preview_btn = VoicePreviewButton(
                self._preview_request, self._preview_api_key
            )
            self.preview_btn.failed.connect(self._on_preview_failed)
            fish_btn = QPushButton(_("Fish Audio voices…"))
            explain(
                _("Register voices made on Fish Audio, such as a copy of your own voice"),
                fish_btn,
            )
            fish_btn.clicked.connect(self._edit_fish_voices)
            form.addRow(
                _("Voice"),
                field_row(
                    self.voice_gender_combo,
                    self.voice_combo,
                    self.preview_btn,
                    fish_btn,
                    stretch=1,
                ),
            )
            # A sample of the previous choice would be misleading.
            for changed in (
                self.voice_combo.currentIndexChanged,
                self.lang_combo.currentIndexChanged,
            ):
                changed.connect(lambda *_args: self.preview_btn.stop())

            self.tts_speed_spin = QDoubleSpinBox()
            self.tts_speed_spin.setRange(0.7, 1.5)
            self.tts_speed_spin.setDecimals(2)
            self.tts_speed_spin.setSingleStep(0.05)
            self.tts_speed_spin.setValue(1.0)
            self.tts_speed_spin.setSuffix("×")
            self.tts_speed_spin.valueChanged.connect(self._save_current_settings)
            self.tts_speed_spin.valueChanged.connect(
                lambda *_args: self.preview_btn.stop()
            )
            form.addRow(_("Speaking speed (0.7–1.5)"), self.tts_speed_spin)
            self.readings_btn = QPushButton()
            explain(
                _("Register how names and other words are read aloud"),
                self.readings_btn,
            )
            self.readings_btn.clicked.connect(self._edit_readings)
            self.lang_combo.currentIndexChanged.connect(self._refresh_readings_button)
            self._refresh_readings_button()
            form.addRow(_("Readings"), self.readings_btn)
            self.out_edit = QLineEdit(str((Path.cwd() / DEFAULT_OUT_ROOT).resolve()))
            browse_out = QPushButton("…")
            browse_out.clicked.connect(self._browse_out_dir)
            form.addRow(_("Output folder"), field_row(self.out_edit, browse_out))
            self.dry_run_cb = QCheckBox(_("Dry-run (estimate only, no TTS)"))
            form.addRow("", self.dry_run_cb)

            copy_styles_btn = QPushButton(_("Copy speech settings to translated SRTs"))
            explain(
                _("Copy the style, speed and voice of each cue to translated SRTs with the same cue numbers and times."),
                copy_styles_btn,
            )
            copy_styles_btn.clicked.connect(self._copy_speech_styles)
            multi_btn = QPushButton(_("Build several languages…"))
            explain(
                _("Create the audio of several SRTs, each with its language and voice"),
                multi_btn,
            )
            multi_btn.clicked.connect(self._start_multi_build)
            translated = field_row(copy_styles_btn, multi_btn)
            translated.layout().setStretch(1, 1)
            form.addRow(_("Translated SRTs"), translated)

            details = self.build_details = DetailsSection()
            self.base_wav_edit = QLineEdit()
            browse_bw = QPushButton("…")
            browse_bw.clicked.connect(self._browse_base_wav)
            details.add(
                _("Base WAV (mix onto)"),
                field_row(self.base_wav_edit, browse_bw),
                watch=self.base_wav_edit,
                name=_("Base WAV"),
            )
            self.limit_spin = QSpinBox()
            self.limit_spin.setRange(0, 100000)
            self.limit_spin.setSpecialValueText(_("all"))
            self.limit_spin.setValue(0)
            details.add(_("Max cues (0 = all)"), self.limit_spin, name=_("Max cues"))

            self.build_parallel_spin = QSpinBox()
            self.build_parallel_spin.setRange(1, 4)
            self.build_parallel_spin.setValue(2)
            self.build_parallel_spin.valueChanged.connect(self._save_current_settings)
            details.add(_("Parallel API requests"), self.build_parallel_spin)
            self.ja_yomi_cb = QCheckBox(_("Japanese yomi (kanji → hiragana)"))
            self.ja_yomi_cb.setChecked(True)
            details.add("", self.ja_yomi_cb, name=_("Japanese yomi"))
            self.strip_emoticons_cb = QCheckBox(
                _("Strip kaomoji for TTS only (emoji kept; SRT unchanged)")
            )
            self.strip_emoticons_cb.setChecked(True)
            details.add("", self.strip_emoticons_cb, name=_("Kaomoji"))
            self.no_cache_cb = QCheckBox(
                _("Ignore existing TTS/ja_yomi caches (still write fresh)")
            )
            details.add("", self.no_cache_cb, name=_("Ignore caches"))

            explain(
                _(
                    "Edit the text and the times, and set the voice, style and speed "
                    "of single cues"
                ),
                edit_srt_btn,
            )
            explain(
                _(
                    "Subtitles to try srtspeak with. They are copied to the folder "
                    "“samples” in the output folder, so you may change them."
                ),
                self.sample_btn,
            )
            explain(_("Finds the language from the text (paid API)"), detect_btn)
            explain_rows(
                form,
                (self.srt_edit, _("The subtitles to read aloud")),
                (
                    self.lang_combo,
                    _(
                        "The language to speak. It is taken from the end of the file "
                        "name, such as talk_ja_en.srt. Change it if it is wrong."
                    ),
                ),
                (
                    self.voice_combo,
                    _(
                        "The voice for all cues. Single cues can have another voice, "
                        "which you set in the SRT editor."
                    ),
                ),
                (
                    self.tts_speed_spin,
                    _(
                        "Normally 1.0. Speech that is too long for its cue is sped up "
                        "automatically, whatever you set here."
                    ),
                ),
                (self.readings_btn, _("Register how names and other words are read aloud")),
                (
                    self.out_edit,
                    _(
                        "The audio is saved here, in a folder for each language. The "
                        "12 characters in the file name stand for the place of the SRT, "
                        "so that SRTs with the same name are not mixed up."
                    ),
                ),
                (
                    self.dry_run_cb,
                    _(
                        "Shows the number of characters and the cost first. No audio is "
                        "made and nothing is charged."
                    ),
                ),
                (translated, _("For SRTs that you made on the Translate tab")),
            )
            explain_rows(
                details.form,
                (
                    self.base_wav_edit,
                    _(
                        "Puts the speech onto existing audio, such as music. Leave it "
                        "empty for speech only."
                    ),
                ),
                (
                    self.limit_spin,
                    _(
                        "Only this many cues from the start are made. Use about 3 for a "
                        "cheap trial; 0 means all."
                    ),
                ),
                (
                    self.build_parallel_spin,
                    _(
                        "How many requests are sent at the same time. Lower it when "
                        "“HTTP 429” appears."
                    ),
                ),
                (
                    self.ja_yomi_cb,
                    _(
                        "Changes kanji to hiragana before speaking, so that fewer words "
                        "are misread. For Grok voices only."
                    ),
                ),
                (
                    self.strip_emoticons_cb,
                    _("Faces made of characters, such as (^_^), are not read aloud."),
                ),
                (
                    self.no_cache_cb,
                    _(
                        "Normally off: finished speech is used again at no cost. Turn it "
                        "on to have the same text spoken anew."
                    ),
                ),
            )
            align_labels(form, details.form)
            layout.addLayout(form)
            layout.addWidget(details)
            layout.addStretch(1)
            self._connect_details(self._build_tab, details)

        def _connect_details(self, page: Page, details: DetailsSection) -> None:
            def show(is_open: bool) -> None:
                self._save_current_settings()
                if is_open and not self._loading_settings:
                    # Once the page has its new height.
                    QTimer.singleShot(
                        0, details, lambda: page.ensureWidgetVisible(details, 0, 0)
                    )

            details.toggled.connect(show)

        def _refresh_voice_options(self, *_args) -> None:
            selected_voice = self.voice_combo.currentData() or DEFAULT_VOICE_ID
            gender = self.voice_gender_combo.currentData()
            registered = registered_voices(gender)
            voices = [
                *registered,
                *list_builtin_voices(None if gender == "all" else gender),
            ]
            self.voice_combo.clear()
            for voice in voices:
                self.voice_combo.addItem(voice_label(voice), voice.voice_id)
            idx = self.voice_combo.findData(selected_voice)
            if idx < 0:
                # Never change to another Fish Audio voice, which costs elsewhere.
                idx = self.voice_combo.findData(DEFAULT_VOICE_ID)
            if idx < 0:
                idx = self.voice_combo.findData(voices[len(registered)].voice_id)
            self.voice_combo.setCurrentIndex(idx)

        def _edit_fish_voices(self, *_args: object) -> None:
            self.preview_btn.stop()
            try:
                voices = load_fish_voices()
            except ValueError as exc:
                # Saving would replace what the file holds.
                QMessageBox.warning(self, _("Fish Audio voices"), str(exc))
                return
            dialog = FishVoicesDialog(
                voices,
                self._fish_model,
                self._fish_session_key,
                self,
                language_code=self._current_code(self.lang_combo),
            )
            dialog.exec()
            self._fish_model = dialog.model
            self._fish_session_key = dialog.session_key
            dialog.deleteLater()
            self._refresh_voice_options()
            self._save_current_settings()

        def _preview_api_key(self) -> str:
            if is_fish_voice(str(self.voice_combo.currentData() or "")):
                return resolve_fish_api_key(session_key=self._fish_session_key) or ""
            return self._current_api_key()

        def _refresh_readings_button(self, *_args: object) -> None:
            count = 0
            if DEFAULT_READINGS_FILE.is_file():
                try:
                    readings = load_readings(DEFAULT_READINGS_FILE)
                except ValueError:
                    self.readings_btn.setText(_("Register… (the file is not usable)"))
                    return
                count = len(readings.get(self._current_code(self.lang_combo), {}))
            self.readings_btn.setText(_("Register… ({n} words)").format(n=count))

        def _edit_readings(self) -> None:
            readings = {}
            if DEFAULT_READINGS_FILE.is_file():
                try:
                    readings = load_readings(DEFAULT_READINGS_FILE)
                except ValueError as exc:
                    # Saving would replace what the user wrote by hand.
                    QMessageBox.warning(self, _("Readings"), str(exc))
                    return
            dialog = ReadingsDialog(
                DEFAULT_READINGS_FILE,
                readings,
                self._current_code(self.lang_combo),
                self.lang_combo.currentText(),
                self,
            )
            dialog.exec()
            dialog.deleteLater()
            self._refresh_readings_button()

        def _preview_request(self) -> PreviewRequest:
            code = self._current_code(self.lang_combo)
            return PreviewRequest(
                voice_id=str(self.voice_combo.currentData() or DEFAULT_VOICE_ID),
                language_code=resolve_language_code(lang=code, explicit=code),
                tts_speed=float(self.tts_speed_spin.value()),
                fish_model=self._fish_model,
            )

        def _on_preview_failed(self, message: str) -> None:
            QMessageBox.warning(self, _("Voice preview"), message)

        def _init_volume_tab(self) -> None:
            layout = QVBoxLayout(self._volume_tab)
            note = QLabel(
                _("Add WAV files or drop them here. Selected files are measured or adjusted one by one. Adjusting keeps the original files.")
            )
            note.setWordWrap(True)
            layout.addWidget(note)

            self.volume_files = WavDropListWidget()
            self.volume_files.files_dropped.connect(self._append_volume_paths)
            self.volume_files.delete_requested.connect(self._remove_volume_files)
            self.volume_files.setSelectionMode(
                QListWidget.SelectionMode.ExtendedSelection
            )
            self.volume_files.setMinimumHeight(180)
            layout.addWidget(self.volume_files, 1)

            file_buttons = QHBoxLayout()
            add_btn = QPushButton(_("Add audio"))
            add_btn.clicked.connect(self._add_volume_files)
            remove_btn = QPushButton(_("Remove selected"))
            remove_btn.clicked.connect(self._remove_volume_files)
            self.volume_clear_btn = QPushButton(_("Clear list"))
            self.volume_clear_btn.clicked.connect(self._clear_volume_files)
            file_buttons.addWidget(add_btn)
            file_buttons.addWidget(remove_btn)
            file_buttons.addWidget(self.volume_clear_btn)
            file_buttons.addStretch(1)
            layout.addLayout(file_buttons)

            target_row = QHBoxLayout()
            target_label = QLabel(_("Target loudness"))
            target_row.addWidget(target_label)
            self.lufs_spin = QDoubleSpinBox()
            self.lufs_spin.setRange(-36.0, -5.0)
            self.lufs_spin.setDecimals(1)
            self.lufs_spin.setSingleStep(0.5)
            self.lufs_spin.setValue(-14.0)
            self.lufs_spin.setSuffix(" LUFS")
            self.lufs_spin.valueChanged.connect(self._save_current_settings)
            target_row.addWidget(self.lufs_spin)
            target_row.addStretch(1)
            layout.addLayout(target_row)

            action_row = QHBoxLayout()
            self.volume_measure_btn = QPushButton(_("Measure selected"))
            self.volume_measure_btn.clicked.connect(
                lambda: self._start_volume_action("measure")
            )
            self.volume_normalize_btn = QPushButton(_("Adjust selected"))
            self.volume_normalize_btn.clicked.connect(
                lambda: self._start_volume_action("normalize")
            )
            action_row.addWidget(self.volume_measure_btn)
            action_row.addWidget(self.volume_normalize_btn)
            layout.addLayout(action_row)
            explain(_("Adds WAV files. You can also drop them onto the list."), add_btn)
            explain(
                _("Clears the list only; audio files are not deleted"),
                remove_btn,
                self.volume_clear_btn,
            )
            target_label.setCursor(Qt.CursorShape.WhatsThisCursor)
            explain(
                _(
                    "The closer to 0, the louder. -14 is a common value for video "
                    "sites."
                ),
                target_label,
                self.lufs_spin,
            )
            explain(
                _(
                    "Shows how loud the files are that you selected in the list. "
                    "Nothing is changed."
                ),
                self.volume_measure_btn,
            )
            explain(
                _(
                    "Saves a copy with the target loudness of the files that you "
                    "selected in the list. The originals stay as they are."
                ),
                self.volume_normalize_btn,
            )
            self.volume_files.itemSelectionChanged.connect(
                self._refresh_volume_action_buttons
            )
            self._refresh_volume_action_buttons()

        def _refresh_volume_action_buttons(self) -> None:
            has_selection = bool(self.volume_files.selectedItems())
            self.volume_measure_btn.setEnabled(has_selection)
            self.volume_normalize_btn.setEnabled(has_selection)
            self.volume_clear_btn.setEnabled(self.volume_files.count() > 0)

        def _add_volume_files(self) -> None:
            paths, _selected_filter = QFileDialog.getOpenFileNames(
                self,
                _("Select WAV files"),
                self._last_browse_dir,
                "WAV audio (*.wav)",
            )
            self._append_volume_paths(paths)

        def _append_volume_paths(self, paths: list[str]) -> None:
            added = False
            existing = {
                str(self.volume_files.item(i).data(Qt.ItemDataRole.UserRole))
                for i in range(self.volume_files.count())
            }
            for raw_path in paths:
                path = Path(raw_path).expanduser().resolve()
                if path.suffix.lower() != ".wav" or not path.is_file():
                    continue
                key = str(path)
                if key in existing:
                    continue
                item = QListWidgetItem(str(path))
                item.setData(Qt.ItemDataRole.UserRole, key)
                self.volume_files.addItem(item)
                item.setSelected(True)
                existing.add(key)
                self._last_browse_dir = str(path.parent)
                added = True
            if added:
                self.volume_files.setFocus()
                self._save_current_settings()

        def _remove_volume_files(self) -> None:
            selected_rows = sorted(
                (self.volume_files.row(item) for item in self.volume_files.selectedItems()),
                reverse=True,
            )
            for row in selected_rows:
                self.volume_files.takeItem(row)
            self._save_current_settings()

        def _clear_volume_files(self) -> None:
            self.volume_files.clear()
            self._refresh_volume_action_buttons()
            self._save_current_settings()

        def _start_volume_action(self, action: str) -> None:
            if self._job_running():
                return
            paths = [
                Path(str(item.data(Qt.ItemDataRole.UserRole)))
                for item in self.volume_files.selectedItems()
            ]
            if not paths:
                QMessageBox.information(
                    self, _("Volume"), _("Select the WAV files to process.")
                )
                return
            if action not in ("measure", "normalize"):
                return
            target_lufs = self.lufs_spin.value()
            self._begin_job(
                kind=f"volume_{action}",
                worker=VolumeWorker(
                    paths,
                    action,
                    target_lufs,
                    CancellationToken(),
                ),
            )

        def _apply_volume_results(self, report: object) -> None:
            if not isinstance(report, dict):
                return
            action = report.get("action")
            results = report.get("results")
            if not isinstance(results, list):
                return
            item_by_path = {
                str(self.volume_files.item(i).data(Qt.ItemDataRole.UserRole)): self.volume_files.item(i)
                for i in range(self.volume_files.count())
            }
            for result in results:
                if not isinstance(result, dict):
                    continue
                source = str(result.get("path", ""))
                item = item_by_path.get(source)
                if item is None:
                    continue
                if result.get("error"):
                    item.setText(f"{Path(source).name} — {_('Error')}: {result['error']}")
                    continue
                stats = result.get("stats")
                if not isinstance(stats, dict):
                    continue
                if action == "measure":
                    measured = stats.get("integrated_lufs")
                    peak = stats.get("true_peak_dbtp")
                    measured_text = _("not measured") if measured is None else f"{measured:.1f} LUFS"
                    peak_text = "—" if peak is None else f"TP {peak:.1f} dBTP"
                    item.setText(f"{Path(source).name} — {measured_text} / {peak_text}")
                else:
                    output = str(result.get("output_path", ""))
                    measured = stats.get("output_lufs")
                    measured_text = _("not measured") if measured is None else f"{measured:.1f} LUFS"
                    item.setText(
                        f"{Path(source).name} → {Path(output).name} — {measured_text}"
                        + (" ⚠" if loudness_notice(stats) else "")
                    )

        def _format_volume_summary(self, report: object) -> tuple[str, str, str]:
            if not isinstance(report, dict):
                done = _("Volume processing finished.")
                return _("Done"), done, done
            action = report.get("action")
            results = report.get("results", [])
            results = results if isinstance(results, list) else []
            errors = sum(
                1 for result in results if isinstance(result, dict) and result.get("error")
            )
            title = (
                _("Volume measured")
                if action == "measure"
                else _("Volume adjusted")
            )
            if report.get("status") == "cancelled":
                title = _("Cancelled")
            label = _("{title}: {ok}/{total} succeeded").format(
                title=title, ok=len(results) - errors, total=len(results)
            )
            details = [
                _("Files: {total}  OK: {ok}  Errors: {errors}").format(
                    total=len(results), ok=len(results) - errors, errors=errors
                )
            ]
            for result in results:
                if isinstance(result, dict) and result.get("error"):
                    details.append(f"\n{Path(str(result.get('path', ''))).name}: {result['error']}")
                elif isinstance(result, dict) and action == "normalize":
                    details.append(f"\n✓ {result.get('output_path', '')}")
                    notice = loudness_notice(result.get("stats") or {})
                    if notice:
                        name = Path(str(result.get("path", ""))).name
                        details.append(f"  ⚠ {name}: {notice}")
            return title, label, "\n".join(details)

        # ----- Translate tab -----
        def _init_translate_tab(self) -> None:
            layout = QVBoxLayout(self._translate_tab.body)
            form = QFormLayout()

            self.tr_srt_edit = QLineEdit()
            self.tr_srt_edit.editingFinished.connect(self._on_tr_srt_changed)
            self.tr_srt_edit.editingFinished.connect(self._save_current_settings)
            browse = QPushButton("…")
            browse.clicked.connect(self._browse_tr_srt)
            form.addRow(_("Source SRT"), field_row(self.tr_srt_edit, browse))

            self.tr_cue_label = QLabel(_("Cues: —"))
            form.addRow("", self.tr_cue_label)

            self.tr_source_combo = QComboBox()
            for opt in list_language_options():
                label = _("{name} ({code})").format(name=_(opt.label), code=opt.code)
                self.tr_source_combo.addItem(label, opt.code)
            self._select_language_code(self.tr_source_combo, "ja")
            detect_btn = QPushButton(_("Detect"))
            detect_btn.clicked.connect(self._detect_language_translate)
            form.addRow(
                _("Source language"), field_row(self.tr_source_combo, detect_btn)
            )

            self.tr_target_list = QListWidget()
            self.tr_target_list.setSelectionMode(QListWidget.SelectionMode.NoSelection)
            # All languages at a glance, in as many columns as fit.
            self.tr_target_list.setFlow(QListWidget.Flow.LeftToRight)
            self.tr_target_list.setWrapping(True)
            self.tr_target_list.setResizeMode(QListWidget.ResizeMode.Adjust)
            for opt in list_language_options():
                label = _("{name} ({code})").format(name=_(opt.label), code=opt.code)
                item = QListWidgetItem(label)
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(Qt.CheckState.Unchecked)
                item.setData(Qt.ItemDataRole.UserRole, opt.code)
                self.tr_target_list.addItem(item)
            cell = QSize(
                self.tr_target_list.sizeHintForColumn(0) + 8,
                self.tr_target_list.sizeHintForRow(0),
            )
            self.tr_target_list.setGridSize(cell)
            rows = (self.tr_target_list.count() + 1) // 2  # two columns always fit
            self.tr_target_list.setFixedHeight(rows * cell.height() + 6)
            # sensible defaults
            for code in ("en", "pt-BR"):
                self._set_target_checked(code, True)
            btn_all = QPushButton(_("Select all"))
            btn_none = QPushButton(_("Clear"))
            btn_all.clicked.connect(self._tr_select_all_targets)
            btn_none.clicked.connect(self._tr_clear_targets)
            form.addRow(_("Target languages"), self.tr_target_list)
            form.addRow("", field_row(btn_all, btn_none, stretch=-1))

            self.tr_out_edit = QLineEdit(str((Path.cwd() / DEFAULT_SRT_GEN_DIR).resolve()))
            browse_tr_out = QPushButton("…")
            browse_tr_out.clicked.connect(self._browse_tr_out_dir)
            form.addRow(_("Output folder"), field_row(self.tr_out_edit, browse_tr_out))

            self.tr_glossary_edit = QLineEdit()
            browse_g = QPushButton("…")
            browse_g.clicked.connect(self._browse_glossary)
            suggest_g = QPushButton(_("Suggest"))
            suggest_g.clicked.connect(self._suggest_glossary)
            form.addRow(
                _("Glossary (JSON)"),
                field_row(self.tr_glossary_edit, browse_g, suggest_g),
            )

            details = self.tr_details = DetailsSection()
            self.tr_length_combo = QComboBox()
            for mode, label in (
                ("off", _("Off")),
                ("hint", _("Hint (default)")),
                ("enforce", _("Enforce (2nd pass)")),
                ("report-only", _("Report only")),
            ):
                self.tr_length_combo.addItem(label, mode)
            self.tr_length_combo.setCurrentIndex(1)
            details.add(_("Length mode"), self.tr_length_combo)

            self.tr_limit_spin = QSpinBox()
            self.tr_limit_spin.setRange(0, 100000)
            self.tr_limit_spin.setSpecialValueText(_("all"))
            self.tr_limit_spin.setValue(0)
            details.add(
                _("Max cues (0 = all)"), self.tr_limit_spin, name=_("Max cues")
            )

            self.tr_batch_spin = QSpinBox()
            self.tr_batch_spin.setRange(1, 50)
            self.tr_batch_spin.setValue(20)
            details.add(_("Batch size"), self.tr_batch_spin)

            self.tr_parallel_spin = QSpinBox()
            self.tr_parallel_spin.setRange(1, 4)
            self.tr_parallel_spin.setValue(4)
            details.add(_("Parallel API requests"), self.tr_parallel_spin)

            self.tr_effort_combo = QComboBox()
            for effort, label in (
                ("low", _("Low (fast, default)")),
                ("medium", _("Medium")),
                ("high", _("High (slow, costs more)")),
            ):
                self.tr_effort_combo.addItem(label, effort)
            details.add(_("Thinking depth"), self.tr_effort_combo)

            self.tr_dry_run_cb = QCheckBox(_("Dry-run (estimate only, no API request)"))
            form.addRow("", self.tr_dry_run_cb)
            self.tr_fail_fast_cb = QCheckBox(_("Fail fast (stop on first target error)"))
            details.add("", self.tr_fail_fast_cb, name=_("Fail fast"))
            self.tr_no_cache_cb = QCheckBox(
                _("Ignore existing translate caches (still write fresh)")
            )
            details.add("", self.tr_no_cache_cb, name=_("Ignore caches"))

            self.tr_naming_combo = QComboBox()
            self.tr_naming_combo.addItem(_("{stem}_{lang}.srt"), "stem")
            self.tr_naming_combo.addItem("GRAN_TENKU_{lang}.srt", "gran_tenku")
            details.add(_("File naming"), self.tr_naming_combo)

            explain(_("Finds the language from the text (paid API)"), detect_btn)
            explain(
                _(
                    "Makes a glossary from words that appear often in the source SRT "
                    "(paid API). Check it before you translate."
                ),
                suggest_g,
            )
            explain_rows(
                form,
                (self.tr_srt_edit, _("The subtitles to translate")),
                (self.tr_source_combo, _("The language of the source SRT")),
                (
                    self.tr_target_list,
                    _("The languages to translate into. Tick as many as you need."),
                ),
                (
                    self.tr_out_edit,
                    _("The translations are saved here, in a folder for each language"),
                ),
                (
                    self.tr_glossary_edit,
                    _("A file that fixes how names and terms are translated (optional)"),
                ),
                (
                    self.tr_dry_run_cb,
                    _(
                        "Shows the number of cues, characters and requests first. "
                        "Nothing is translated or charged."
                    ),
                ),
            )
            explain_rows(
                details.form,
                (
                    self.tr_length_combo,
                    _(
                        "Off: ignores the length.\n"
                        "Hint: asks for lines that take as long to say as the source.\n"
                        "Enforce: also shortens lines that are too long, at extra cost.\n"
                        "Report only: just lists the lines that are too long."
                    ),
                ),
                (
                    self.tr_limit_spin,
                    _(
                        "Only this many cues from the start are made. Use about 3 for a "
                        "cheap trial; 0 means all."
                    ),
                ),
                (
                    self.tr_batch_spin,
                    _("How many cues are sent in one request. Normally leave it at 20."),
                ),
                (
                    self.tr_parallel_spin,
                    _(
                        "How many requests are sent at the same time. Lower it when "
                        "“HTTP 429” appears."
                    ),
                ),
                (
                    self.tr_effort_combo,
                    _(
                        "Deeper thinking is slower and costs more. Try it when the "
                        "translation is not good enough."
                    ),
                ),
                (
                    self.tr_fail_fast_cb,
                    _("Normally off: when one language fails, the others are still made."),
                ),
                (
                    self.tr_no_cache_cb,
                    _(
                        "Turn it on after changing the glossary, the length or the "
                        "thinking depth. Everything is translated and charged again."
                    ),
                ),
                (
                    self.tr_naming_combo,
                    _(
                        "The first choice keeps the name of the source SRT. The second "
                        "always uses the name GRAN_TENKU."
                    ),
                ),
            )
            align_labels(form, details.form)
            layout.addLayout(form)
            layout.addWidget(details)
            layout.addStretch(1)
            self._connect_details(self._translate_tab, details)

        def _set_target_checked(self, code: str, checked: bool) -> None:
            state = Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
            for i in range(self.tr_target_list.count()):
                item = self.tr_target_list.item(i)
                if item and item.data(Qt.ItemDataRole.UserRole) == code:
                    item.setCheckState(state)

        def _tr_select_all_targets(self) -> None:
            for i in range(self.tr_target_list.count()):
                item = self.tr_target_list.item(i)
                if item:
                    item.setCheckState(Qt.CheckState.Checked)

        def _tr_clear_targets(self) -> None:
            for i in range(self.tr_target_list.count()):
                item = self.tr_target_list.item(i)
                if item:
                    item.setCheckState(Qt.CheckState.Unchecked)

        def _selected_targets(self) -> list[str]:
            out: list[str] = []
            for i in range(self.tr_target_list.count()):
                item = self.tr_target_list.item(i)
                if item and item.checkState() == Qt.CheckState.Checked:
                    code = item.data(Qt.ItemDataRole.UserRole)
                    if code:
                        out.append(str(code))
            return out

        def _select_language_code(self, combo: QComboBox, code: str) -> None:
            idx = combo.findData(code)
            if idx < 0:
                try:
                    resolved = resolve_language_code(lang=code, explicit=None)
                except ValueError:
                    resolved = code
                idx = combo.findData(resolved)
            if idx >= 0:
                combo.setCurrentIndex(idx)

        def _current_code(self, combo: QComboBox) -> str:
            data = combo.currentData()
            return str(data) if data else "ja"

        # ----- settings -----
        def _load_and_apply_settings(self) -> None:
            s = _load_settings()
            if s.get("srt_path"):
                self.srt_edit.setText(s["srt_path"])
                self._refresh_cue_count(self.srt_edit, self.cue_count_label)
            code = s.get("language_code", "")
            if code:
                self._select_language_code(self.lang_combo, code)
            if s.get("fish_model") in FISH_MODELS:
                self._fish_model = s["fish_model"]
            voice = s.get("voice_id", "")
            if voice:
                idx = self.voice_combo.findData(voice)
                if idx >= 0:
                    self.voice_combo.setCurrentIndex(idx)
            if s.get("out_dir"):
                self.out_edit.setText(self._abs_dir_text(str(s["out_dir"]), str(DEFAULT_OUT_ROOT)))
            if s.get("base_wav"):
                self.base_wav_edit.setText(s["base_wav"])
            volume_target = s.get("volume_target_lufs", s.get("target_lufs"))
            if volume_target is not None:
                self.lufs_spin.setValue(float(volume_target))
            volume_files = s.get("volume_files", [])
            if isinstance(volume_files, list):
                for raw_path in volume_files:
                    path = Path(str(raw_path)).expanduser()
                    if path.is_file() and path.suffix.lower() == ".wav":
                        resolved = str(path.resolve())
                        item = QListWidgetItem(resolved)
                        item.setData(Qt.ItemDataRole.UserRole, resolved)
                        self.volume_files.addItem(item)
            if "limit" in s:
                self.limit_spin.setValue(int(s["limit"]))
            if "build_parallel_requests" in s:
                self.build_parallel_spin.setValue(int(s["build_parallel_requests"]))
            if "tts_speed" in s:
                self.tts_speed_spin.setValue(float(s["tts_speed"]))
            if "dry_run" in s:
                self.dry_run_cb.setChecked(bool(s["dry_run"]))
            if "ja_yomi" in s:
                self.ja_yomi_cb.setChecked(bool(s["ja_yomi"]))
            if "strip_emoticons" in s:
                self.strip_emoticons_cb.setChecked(bool(s["strip_emoticons"]))
            if "no_cache" in s:
                self.no_cache_cb.setChecked(bool(s["no_cache"]))

            # translate
            if s.get("tr_srt_path"):
                self.tr_srt_edit.setText(s["tr_srt_path"])
                self._refresh_cue_count(self.tr_srt_edit, self.tr_cue_label)
            elif s.get("srt_path"):
                self.tr_srt_edit.setText(s["srt_path"])
                self._refresh_cue_count(self.tr_srt_edit, self.tr_cue_label)
            src = s.get("tr_source_lang", "")
            if src:
                self._select_language_code(self.tr_source_combo, src)
            targets = s.get("tr_targets")
            if isinstance(targets, list):  # may be empty: nothing was checked
                self._tr_clear_targets()
                for t in targets:
                    self._set_target_checked(str(t), True)
            if s.get("tr_out_dir"):
                self.tr_out_edit.setText(
                    self._abs_dir_text(str(s["tr_out_dir"]), str(DEFAULT_SRT_GEN_DIR))
                )
            if s.get("tr_glossary"):
                self.tr_glossary_edit.setText(s["tr_glossary"])
            lm = s.get("tr_length_mode", "")
            if lm:
                idx = self.tr_length_combo.findData(lm)
                if idx >= 0:
                    self.tr_length_combo.setCurrentIndex(idx)
            if "tr_limit" in s:
                self.tr_limit_spin.setValue(int(s["tr_limit"]))
            if "tr_batch_size" in s:
                self.tr_batch_spin.setValue(int(s["tr_batch_size"]))
            if "tr_parallel_requests" in s:
                self.tr_parallel_spin.setValue(int(s["tr_parallel_requests"]))
            idx = self.tr_effort_combo.findData(
                s.get("tr_reasoning_effort", DEFAULT_REASONING_EFFORT)
            )
            if idx >= 0:
                self.tr_effort_combo.setCurrentIndex(idx)
            if "tr_dry_run" in s:
                self.tr_dry_run_cb.setChecked(bool(s["tr_dry_run"]))
            if "tr_fail_fast" in s:
                self.tr_fail_fast_cb.setChecked(bool(s["tr_fail_fast"]))
            if "tr_no_cache" in s:
                self.tr_no_cache_cb.setChecked(bool(s["tr_no_cache"]))
            self.build_details.set_open(bool(s.get("build_details_open")))
            self.tr_details.set_open(bool(s.get("tr_details_open")))
            naming = s.get("tr_naming", "")
            if naming:
                idx = self.tr_naming_combo.findData(naming)
                if idx >= 0:
                    self.tr_naming_combo.setCurrentIndex(idx)
            tab = s.get("active_tab")
            if tab == "translate":
                self.tabs.setCurrentWidget(self._translate_tab)
            elif tab == "volume":
                self.tabs.setCurrentWidget(self._volume_tab)
            lbd = s.get("last_browse_dir", "")
            if lbd:
                self._last_browse_dir = lbd
            if not self._last_browse_dir:
                self._last_browse_dir = str(Path.cwd())

        def _save_current_settings(self) -> None:
            if getattr(self, "_loading_settings", False):
                return
            s = {
                "srt_path": self.srt_edit.text().strip(),
                "language_code": self._current_code(self.lang_combo),
                "voice_id": self.voice_combo.currentData() or "",
                "fish_model": self._fish_model,
                "out_dir": self._abs_dir_text(self.out_edit.text(), str(DEFAULT_OUT_ROOT)),
                "base_wav": self.base_wav_edit.text().strip(),
                "volume_target_lufs": self.lufs_spin.value(),
                "volume_files": [
                    str(self.volume_files.item(i).data(Qt.ItemDataRole.UserRole))
                    for i in range(self.volume_files.count())
                ],
                "build_parallel_requests": self.build_parallel_spin.value(),
                "tts_speed": self.tts_speed_spin.value(),
                "limit": self.limit_spin.value(),
                "dry_run": self.dry_run_cb.isChecked(),
                "ja_yomi": self.ja_yomi_cb.isChecked(),
                "strip_emoticons": self.strip_emoticons_cb.isChecked(),
                "no_cache": self.no_cache_cb.isChecked(),
                "build_details_open": self.build_details.is_open(),
                "tr_details_open": self.tr_details.is_open(),
                "tr_srt_path": self.tr_srt_edit.text().strip(),
                "tr_source_lang": self._current_code(self.tr_source_combo),
                "tr_targets": self._selected_targets(),
                "tr_out_dir": self._abs_dir_text(self.tr_out_edit.text(), str(DEFAULT_SRT_GEN_DIR)),
                "tr_glossary": self.tr_glossary_edit.text().strip(),
                "tr_length_mode": self.tr_length_combo.currentData() or "hint",
                "tr_limit": self.tr_limit_spin.value(),
                "tr_reasoning_effort": self.tr_effort_combo.currentData(),
                "tr_batch_size": self.tr_batch_spin.value(),
                "tr_parallel_requests": self.tr_parallel_spin.value(),
                "tr_dry_run": self.tr_dry_run_cb.isChecked(),
                "tr_fail_fast": self.tr_fail_fast_cb.isChecked(),
                "tr_no_cache": self.tr_no_cache_cb.isChecked(),
                "tr_naming": self.tr_naming_combo.currentData() or "stem",
                "active_tab": (
                    "translate" if self.tabs.currentWidget() is self._translate_tab
                    else "volume" if self.tabs.currentWidget() is self._volume_tab
                    else "build"
                ),
                "last_browse_dir": self._last_browse_dir,
            }
            _save_settings(s)

        # ----- browse / detect -----
        def _apply_filename_lang_guess(self, path: str | Path, combo: QComboBox) -> bool:
            """If filename hints a language, select it on combo. Return True if applied."""
            guessed = guess_lang_from_filename(path)
            if not guessed:
                return False
            try:
                code = resolve_language_code(lang=str(guessed), explicit=None)
            except ValueError:
                code = str(guessed)
            self._select_language_code(combo, code)
            return True


    
        def _browse_srt(self) -> None:
            cur = self.srt_edit.text().strip()
            start = os.path.dirname(os.path.normpath(cur)) if cur else self._last_browse_dir
            path, _u = QFileDialog.getOpenFileName(
                self,
                _("Open SRT"),
                start,
                _("SRT files (*.srt);;All files (*.*)"),
            )
            if path:
                self.srt_edit.setText(path)
                self._last_browse_dir = os.path.dirname(os.path.normpath(path))
                self._apply_filename_lang_guess(path, self.lang_combo)
                self._refresh_cue_count(self.srt_edit, self.cue_count_label)

        def _use_sample(self, language: str) -> None:
            root = Path(self.out_edit.text().strip() or DEFAULT_OUT_ROOT)
            try:
                path = copy_sample(language, (root / SAMPLES_DIR_NAME).resolve())
            except OSError as exc:
                QMessageBox.warning(self, _("Sample"), str(exc))
                return
            self.srt_edit.setText(str(path))
            self._apply_filename_lang_guess(path, self.lang_combo)
            self._refresh_cue_count(self.srt_edit, self.cue_count_label)
            self._save_current_settings()

        def _edit_srt(self) -> None:
            title = _("SRT editor")
            path = Path(self.srt_edit.text().strip())
            if not path.is_file():
                QMessageBox.warning(
                    self, title, _("Select the SRT file to edit first.")
                )
                return
            try:
                source_text, encoding = read_srt_text(path)
                # Show the timings as written; the editor reports overlaps.
                cues = parse_srt(source_text, fix_overlap=False)
            except (SrtEncodingError, SrtParseError, OSError) as exc:
                QMessageBox.warning(
                    self, title, _("Cannot read SRT: {e}").format(e=exc)
                )
                return
            buttons = QMessageBox.StandardButton
            profiles_unsaved = False
            try:
                profiles = load_speech_profiles(path)
            except SpeechProfileMismatchError:
                answer = QMessageBox.question(
                    self,
                    title,
                    _(
                        "This SRT was changed after its speech settings were saved.\n\n"
                        "Yes: keep the settings, matched by cue number\n"
                        "No: discard the settings\n\n"
                        "If cues were added or removed, check the settings after opening."
                    ),
                    buttons.Yes | buttons.No | buttons.Cancel,
                    buttons.Yes,
                )
                if answer == buttons.Yes:
                    try:
                        profiles = load_speech_profiles(path, require_match=False)
                    except ValueError as exc:
                        QMessageBox.warning(self, title, str(exc))
                        return
                elif answer == buttons.No:
                    profiles = {}
                else:
                    return
                profiles_unsaved = True
            except ValueError as exc:
                answer = QMessageBox.question(
                    self,
                    title,
                    _(
                        "The speech settings cannot be read. Discard them and "
                        "start over?\n\n{e}"
                    ).format(e=exc),
                    buttons.Yes | buttons.No,
                    buttons.No,
                )
                if answer != buttons.Yes:
                    return
                profiles = {}
                profiles_unsaved = True
            dialog = SrtEditorDialog(
                path,
                cues,
                profiles,
                self,
                encoding=encoding,
                formatting_dropped=has_dropped_formatting(source_text),
                profiles_unsaved=profiles_unsaved,
                make_preview=self._cue_preview_job,
                estimate=self._estimate_cues,
            )
            dialog.exec()
            if dialog.saved_path:
                self.srt_edit.setText(str(dialog.saved_path))
                if dialog.saved_path.name != path.name:
                    self._apply_filename_lang_guess(
                        dialog.saved_path, self.lang_combo
                    )
                self._last_browse_dir = str(dialog.saved_path.parent)
                self._refresh_cue_count(self.srt_edit, self.cue_count_label)
                self._save_current_settings()
            dialog.deleteLater()

        def _copy_speech_styles(self) -> None:
            source = Path(self.srt_edit.text().strip())
            if not source.is_file():
                QMessageBox.warning(
                    self,
                    _("Speech settings"),
                    _("Select the SRT to copy the speech settings from."),
                )
                return
            try:
                profiles = load_speech_profiles(source)
            except ValueError as exc:
                QMessageBox.warning(self, _("Speech settings"), str(exc))
                return
            if not any(p.has_delivery for p in profiles.values()):
                QMessageBox.information(
                    self,
                    _("Speech settings"),
                    _("The source SRT has no saved style, speed or voice for its cues. Set and save them in the SRT editor first."),
                )
                return

            targets, _selected_filter = QFileDialog.getOpenFileNames(
                self,
                _("Select the translated SRTs to change (one or more)"),
                str(source.parent),
                _("SRT files (*.srt);;All files (*.*)"),
            )
            targets = [
                item
                for item in targets
                if Path(item).expanduser().resolve() != source.resolve()
            ]
            if not targets:
                return
            answer = QMessageBox.question(
                self,
                _("Copy speech settings"),
                _("Copy the style, speed and voice of cues with the same number and time to {count} translated SRTs. Their TTS-only text is kept.\n\nContinue?").format(count=len(targets)),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return

            copied: list[str] = []
            errors: list[str] = []
            for target in targets:
                try:
                    count = copy_speech_styles(source, target)
                    copied.append(
                        _("{name}: {count} cues").format(
                            name=Path(target).name, count=count
                        )
                    )
                except (OSError, ValueError) as exc:
                    errors.append(f"{Path(target).name}: {exc}")
            details = "\n".join(copied + errors)
            if errors:
                QMessageBox.warning(
                    self,
                    _("Result of copying speech settings"),
                    _("OK: {ok}  Failed: {failed}").format(
                        ok=len(copied), failed=len(errors)
                    )
                    + f"\n\n{details}",
                )
            else:
                QMessageBox.information(
                    self,
                    _("Result of copying speech settings"),
                    _("Changed {count} SRTs.").format(count=len(copied))
                    + f"\n\n{details}",
                )

        def _browse_tr_srt(self) -> None:
            cur = self.tr_srt_edit.text().strip()
            start = os.path.dirname(os.path.normpath(cur)) if cur else self._last_browse_dir
            path, _u = QFileDialog.getOpenFileName(
                self,
                _("Open SRT"),
                start,
                _("SRT files (*.srt);;All files (*.*)"),
            )
            if path:
                self.tr_srt_edit.setText(path)
                self._last_browse_dir = os.path.dirname(os.path.normpath(path))
                self._apply_filename_lang_guess(path, self.tr_source_combo)
                self._refresh_cue_count(self.tr_srt_edit, self.tr_cue_label)

        def _browse_base_wav(self) -> None:
            cur = self.base_wav_edit.text().strip()
            start = os.path.dirname(os.path.normpath(cur)) if cur else self._last_browse_dir
            path, _u = QFileDialog.getOpenFileName(
                self,
                _("Select base WAV"),
                start,
                _("WAV files (*.wav);;All files (*.*)"),
            )
            if path:
                self.base_wav_edit.setText(path)
                self._last_browse_dir = os.path.dirname(os.path.normpath(path))

        def _browse_glossary(self) -> None:
            cur = self.tr_glossary_edit.text().strip()
            start = os.path.dirname(os.path.normpath(cur)) if cur else self._last_browse_dir
            path, _u = QFileDialog.getOpenFileName(
                self,
                _("Select glossary JSON"),
                start,
                _("JSON files (*.json);;All files (*.*)"),
            )
            if path:
                self.tr_glossary_edit.setText(path)
                self._last_browse_dir = os.path.dirname(os.path.normpath(path))

        def _abs_dir_text(self, text: str, default_name: str) -> str:
            raw = (text or "").strip() or default_name
            return str(Path(raw).expanduser().resolve())

        def _browse_out_dir(self) -> None:
            start = self.out_edit.text().strip() or str(Path.cwd())
            path = QFileDialog.getExistingDirectory(
                self,
                _("Select output folder"),
                start,
            )
            if path:
                self.out_edit.setText(str(Path(path).resolve()))

        def _browse_tr_out_dir(self) -> None:
            start = self.tr_out_edit.text().strip() or str(Path.cwd())
            path = QFileDialog.getExistingDirectory(
                self,
                _("Select output folder"),
                start,
            )
            if path:
                self.tr_out_edit.setText(str(Path(path).resolve()))

        def _detect_language_build(self) -> None:
            self._detect_into(self.srt_edit, self.lang_combo)

        def _detect_language_translate(self) -> None:
            self._detect_into(self.tr_srt_edit, self.tr_source_combo)

        def _detect_into(self, path_edit: QLineEdit, combo: QComboBox) -> None:
            srt_path = Path(path_edit.text().strip())
            if not srt_path.is_file():
                QMessageBox.warning(self, _("Error"), _("SRT file not found."))
                return
            try:
                text, _enc = read_srt_text(srt_path)
            except SrtEncodingError as exc:
                QMessageBox.warning(self, _("Error"), str(exc))
                return
            except OSError as exc:
                QMessageBox.warning(
                    self,
                    _("Error"),
                    _("Cannot read SRT: {e}").format(e=exc),
                )
                return
            lines = [
                ln.strip()
                for ln in text.splitlines()
                if ln.strip()
                and not ln.strip().isdigit()
                and "-->" not in ln
            ]
            sample = "\n".join(lines[:10])
            if not sample:
                QMessageBox.warning(self, _("Error"), _("No text found in SRT."))
                return
            api_key = self._current_api_key()
            if not api_key:
                QMessageBox.warning(
                    self,
                    _("Error"),
                    _("API key required for language detection."),
                )
                return
            try:
                result_text = request_responses_text(
                    api_key=api_key,
                    model=DEFAULT_GROK_MODEL,
                    input=[
                        {
                            "role": "system",
                            "content": (
                                "Identify the language of the supplied text. "
                                "Return its BCP-47 language code."
                            ),
                        },
                        {
                            "role": "user",
                            "content": f"What language is this text?\n\n{sample}",
                        },
                    ],
                    schema_name="language_detection",
                    schema={
                        "type": "object",
                        "properties": {"language_code": {"type": "string"}},
                        "required": ["language_code"],
                        "additionalProperties": False,
                    },
                    strict=True,
                    temperature=0.0,
                    max_output_tokens=4000,  # includes the thinking tokens
                    timeout=30,
                    max_retries=0,  # runs on the UI thread
                )
                detected = json.loads(result_text)["language_code"].strip()
                code = closest_language_code(detected)
                if code is None:
                    raise ValueError(
                        _("the language {code} is not supported").format(code=detected)
                    )
                self._select_language_code(combo, code)
            except Exception as exc:  # noqa: BLE001
                QMessageBox.warning(
                    self,
                    _("Error"),
                    _("Detection failed: {e}").format(e=exc),
                )

        def _on_srt_path_changed(self) -> None:
            path = self.srt_edit.text().strip()
            # editingFinished also fires when the field only loses the focus.
            if path and self.srt_edit.isModified():
                self._apply_filename_lang_guess(path, self.lang_combo)
            self.srt_edit.setModified(False)
            self._refresh_cue_count(self.srt_edit, self.cue_count_label)

        def _on_tr_srt_changed(self) -> None:
            path = self.tr_srt_edit.text().strip()
            if path and self.tr_srt_edit.isModified():
                self._apply_filename_lang_guess(path, self.tr_source_combo)
            self.tr_srt_edit.setModified(False)
            self._refresh_cue_count(self.tr_srt_edit, self.tr_cue_label)

        def _refresh_cue_count(self, edit: QLineEdit, label: QLabel) -> None:
            path_text = edit.text().strip()
            if not path_text:
                label.setText(_("Cues: —"))
                return
            path = Path(path_text)
            if not path.is_file():
                label.setText(_("Cues: file not found"))
                return
            try:
                text, _enc = read_srt_text(path)
                # Overlaps stop only a build; translation keeps the times as they are.
                cues = parse_srt(text, fix_overlap=edit is not self.tr_srt_edit)
            except SrtEncodingError as exc:
                label.setText(
                    _("Cues: encoding error ({detail})").format(detail=str(exc))
                )
                return
            except SrtParseError as exc:
                label.setText(
                    _("Cues: parse error ({detail})").format(detail=str(exc))
                )
                return
            except OSError as exc:
                label.setText(
                    _("Cues: read error ({detail})").format(detail=exc)
                )
                return
            label.setText(_("Cues in SRT: {count}").format(count=len(cues)))

        # ----- job control -----
        def _job_running(self) -> bool:
            """True until the result of the job was handled."""
            return self._thread is not None

        def _suggest_glossary(self) -> None:
            if self._job_running():
                return
            srt = Path(self.tr_srt_edit.text().strip())
            if not srt.is_file():
                QMessageBox.critical(
                    self,
                    _("Error"),
                    _("SRT file not found:\n{path}").format(path=srt),
                )
                return
            try:
                source_lang = normalize_language_code(
                    self._current_code(self.tr_source_combo)
                )
            except ValueError as exc:
                QMessageBox.critical(self, _("Error"), str(exc))
                return
            targets = self._selected_targets()
            if not targets:
                QMessageBox.critical(
                    self,
                    _("Error"),
                    _("Select at least one target language."),
                )
                return
            api_key = self._current_api_key()
            if not api_key:
                QMessageBox.critical(
                    self,
                    _("Error"),
                    _(
                        "XAI_API_KEY is not set.\n"
                        "Set the environment variable or enter the key above."
                    ),
                )
                return
            out_text = self.tr_glossary_edit.text().strip()
            if not out_text:
                out_text = "glossary.json"
                self.tr_glossary_edit.setText(out_text)
            out_path = Path(out_text)
            limit = self.tr_limit_spin.value() or None
            merge_existing = out_path.is_file()
            if merge_existing:
                ret = QMessageBox.question(
                    self,
                    _("Merge glossary?"),
                    _(
                        "Glossary file already exists:\n{path}\n\n"
                        "Yes = merge (existing entries win)\n"
                        "No = overwrite with new suggestions"
                    ).format(path=out_path),
                    QMessageBox.StandardButton.Yes
                    | QMessageBox.StandardButton.No
                    | QMessageBox.StandardButton.Cancel,
                    QMessageBox.StandardButton.Yes,
                )
                if ret == QMessageBox.StandardButton.Cancel:
                    return
                if ret == QMessageBox.StandardButton.No:
                    merge_existing = False
            self.tabs.setCurrentWidget(self._translate_tab)
            self._begin_job(
                kind="glossary",
                worker=GlossaryWorker(
                    srt_path=srt,
                    source_lang=source_lang,
                    targets=targets,
                    out_path=out_path,
                    api_key=api_key,
                    merge_existing=merge_existing,
                    token=CancellationToken(),
                    limit=limit,
                ),
            )

        def _start(self) -> None:
            self._save_current_settings()
            if self._job_running():
                return
            if self.tabs.currentWidget() is self._translate_tab:
                self._start_translate()
            elif self.tabs.currentWidget() is self._volume_tab:
                return
            else:
                self._start_build()

        def _build_config(
            self, srt: Path, language_code: str = "", voice_id: str = ""
        ) -> BuildConfig:
            """Return the settings of the Build tab; raises ValueError."""
            language_code = language_code or self._current_code(self.lang_combo)
            language_code = resolve_language_code(
                lang=language_code, explicit=language_code
            )
            lang = internal_lang_from_code(language_code)
            base_wav = self.base_wav_edit.text().strip()
            return BuildConfig(
                srt_path=srt,
                lang=lang,
                language_code=language_code,
                out_dir=resolve_out_dir(
                    self._abs_dir_text(self.out_edit.text(), str(DEFAULT_OUT_ROOT)), lang
                ),
                voice_id=voice_id
                or str(self.voice_combo.currentData() or DEFAULT_VOICE_ID),
                fish_model=self._fish_model,
                limit=self.limit_spin.value() or None,
                dry_run=self.dry_run_cb.isChecked(),
                parallel_requests=int(self.build_parallel_spin.value()),
                tts_speed=float(self.tts_speed_spin.value()),
                ja_yomi=self.ja_yomi_cb.isChecked(),
                strip_emoticons=self.strip_emoticons_cb.isChecked(),
                no_cache=self.no_cache_cb.isChecked(),
                base_wav=Path(base_wav) if base_wav else None,
                readings_path=(
                    DEFAULT_READINGS_FILE if DEFAULT_READINGS_FILE.is_file() else None
                ),
                work_dir=DEFAULT_WORK_DIR,
            )

        def _estimate_cues(
            self, items: list[tuple[Cue, CueSpeechProfile]]
        ) -> list[SpeechEstimate]:
            try:
                config = self._build_config(Path(self.srt_edit.text().strip()))
                return estimate_speech(config, items)
            except (ValueError, OSError):
                return []  # wrong settings or readings; a build explains them

        def _cue_preview_job(self, cue: Cue, profile: CueSpeechProfile) -> PreviewJob:
            """Return the job that speaks one cue of the editor."""
            if self._job_running():
                raise ValueError(_("Wait until the running job has finished."))
            config = self._build_config(Path(self.srt_edit.text().strip()))
            api_key = self._current_api_key()
            fish_api_key = resolve_fish_api_key(session_key=self._fish_session_key)
            voice_id = profile.voice_id or config.voice_id
            if is_fish_voice(voice_id) and not fish_api_key:
                raise ValueError(
                    _("Enter the API key in “Fish Audio voices…” first.")
                )
            if not is_fish_voice(voice_id) and not api_key:
                raise ValueError(
                    _(
                        "XAI_API_KEY is not set.\n"
                        "Set the environment variable or enter the key above."
                    )
                )
            return lambda token: make_cue_preview(
                config,
                cue,
                profile,
                api_key=api_key or "",
                fish_api_key=fish_api_key or "",
                cancel_token=token,
            )

        def _missing_key(self, names: list[str]) -> str:
            """Return what to do when a needed API key is missing, else ""."""
            if "XAI_API_KEY" in names and not self._current_api_key():
                return _(
                    "XAI_API_KEY is not set.\n"
                    "Set the environment variable or enter the key above."
                )
            if "FISH_API_KEY" in names and not resolve_fish_api_key(
                session_key=self._fish_session_key
            ):
                return _("Enter the API key in “Fish Audio voices…” first.")
            return ""

        def _check_multi_build(self, items: list[BuildItem]) -> str:
            """Check every SRT before the first paid request."""
            names: list[str] = []
            for item in items:
                try:
                    config = self._build_config(
                        item.srt_path, item.language_code, item.voice_id
                    )
                    config.validate()
                    names += required_api_keys(
                        config.srt_path, config.voice_id, limit=config.limit
                    )
                except (ValueError, OSError) as exc:
                    return f"{item.srt_path.name}: {exc}"
            return "" if self.dry_run_cb.isChecked() else self._missing_key(names)

        def _start_multi_build(self, *_args: object) -> None:
            self.preview_btn.stop()
            voice_id = str(self.voice_combo.currentData() or DEFAULT_VOICE_ID)
            srt = Path(self.srt_edit.text().strip())
            items = self._multi_items
            if not items and srt.is_file():
                code = guess_language_code(srt) or self._current_code(self.lang_combo)
                items = [BuildItem(srt, code, voice_id)]
            # Translations are saved here.
            folder = Path(
                self._abs_dir_text(self.tr_out_edit.text(), str(DEFAULT_SRT_GEN_DIR))
            )
            dialog = MultiBuildDialog(
                items,
                voice_id,
                folder if folder.is_dir() else srt.parent,
                self._check_multi_build,
                self,
            )
            accepted = dialog.exec() == QDialog.DialogCode.Accepted
            items = self._multi_items = dialog.items()
            dialog.deleteLater()
            if not accepted:
                return
            try:
                configs = [
                    self._build_config(i.srt_path, i.language_code, i.voice_id)
                    for i in items
                ]
            except ValueError as exc:
                QMessageBox.critical(self, _("Error"), str(exc))
                return
            self._begin_job(
                kind="multi_build",
                worker=MultiBuildWorker(
                    configs,
                    self._current_api_key() or "",
                    resolve_fish_api_key(session_key=self._fish_session_key) or "",
                    CancellationToken(),
                ),
            )

        def _start_build(self) -> None:
            srt = Path(self.srt_edit.text().strip())
            if not srt.is_file():
                QMessageBox.critical(
                    self,
                    _("Error"),
                    _("SRT file not found:\n{path}").format(path=srt),
                )
                return
            try:
                cfg = self._build_config(srt)
            except ValueError as exc:
                QMessageBox.critical(self, _("Error"), str(exc))
                return
            api_key = self._current_api_key()
            fish_api_key = resolve_fish_api_key(session_key=self._fish_session_key)
            if not cfg.dry_run:
                try:
                    needed = required_api_keys(srt, cfg.voice_id, limit=cfg.limit)
                except (ValueError, OSError):
                    needed = []  # the build stops for the same reason and explains it
                message = self._missing_key(needed)
                if message:
                    QMessageBox.critical(self, _("Error"), message)
                    return
            self._begin_job(
                kind="build",
                worker=BuildWorker(cfg, api_key, CancellationToken(), fish_api_key),
            )

        def _start_translate(self) -> None:
            srt = Path(self.tr_srt_edit.text().strip())
            if not srt.is_file():
                QMessageBox.critical(
                    self,
                    _("Error"),
                    _("SRT file not found:\n{path}").format(path=srt),
                )
                return
            try:
                source_lang = normalize_language_code(
                    self._current_code(self.tr_source_combo)
                )
            except ValueError as exc:
                QMessageBox.critical(self, _("Error"), str(exc))
                return
            targets = self._selected_targets()
            if not targets:
                QMessageBox.critical(
                    self,
                    _("Error"),
                    _("Select at least one target language."),
                )
                return
            dry = self.tr_dry_run_cb.isChecked()
            api_key = self._current_api_key()
            if not dry and not api_key:
                QMessageBox.critical(
                    self,
                    _("Error"),
                    _(
                        "XAI_API_KEY is not set.\n"
                        "Set the environment variable or enter the key above."
                    ),
                )
                return
            gloss = self.tr_glossary_edit.text().strip()
            if gloss and not Path(gloss).is_file():
                QMessageBox.critical(
                    self,
                    _("Error"),
                    _("Glossary file not found:\n{path}").format(path=gloss),
                )
                return
            limit = self.tr_limit_spin.value() or None
            try:
                cfg = TranslateConfig(
                    srt_path=srt,
                    source_lang=source_lang,
                    targets=targets,
                    out_dir=Path(self._abs_dir_text(self.tr_out_edit.text(), str(DEFAULT_SRT_GEN_DIR))),
                    work_dir=DEFAULT_WORK_DIR,
                    batch_size=int(self.tr_batch_spin.value()),
                    parallel_requests=int(self.tr_parallel_spin.value()),
                    reasoning_effort=str(self.tr_effort_combo.currentData()),
                    glossary_path=Path(gloss) if gloss else None,
                    length_mode=str(self.tr_length_combo.currentData() or "hint"),
                    limit=limit,
                    dry_run=dry,
                    fail_fast=self.tr_fail_fast_cb.isChecked(),
                    naming=str(self.tr_naming_combo.currentData() or "stem"),
                    no_cache=self.tr_no_cache_cb.isChecked(),
                )
                cfg.validate()
                load_glossary(cfg.glossary_path)
            except ValueError as exc:
                QMessageBox.critical(self, _("Error"), str(exc))
                return
            self._begin_job(
                kind="translate",
                worker=TranslateWorker(cfg, api_key, CancellationToken()),
            )

        def _begin_job(self, *, kind: str, worker: JobWorker) -> None:
            self.preview_btn.stop()
            self._token = worker.token
            self._job_kind = kind
            # A new queue, so that late events of an earlier job are not shown.
            self._progress_q = worker.progress_q = queue.SimpleQueue()
            self._worker = worker
            self._thread = threading.Thread(target=worker.run, name=kind, daemon=True)
            self.start_btn.setEnabled(False)
            self.tabs.setEnabled(False)
            self.cancel_btn.setEnabled(True)
            self.cancel_btn.setText(_("Cancel"))
            self.cancel_btn.setVisible(True)
            self.label.setText(_("Running…"))
            self.bar.setValue(0)
            self._latest_progress = None
            self._progress_timer.start()
            _log_progress(f"begin_job kind={kind} thread_start")
            self._thread.start()

        def _cancel(self) -> None:
            self._token.cancel()
            self.cancel_btn.setEnabled(False)
            self.cancel_btn.setText(_("Cancelling…"))

        def _poll_job(self) -> None:
            """Called by the timer in the window's own thread."""
            thread = self._thread
            ended = thread is not None and not thread.is_alive()
            self._flush_progress()
            if ended:
                self._on_job_finished()

        def _flush_progress(self) -> None:
            drained = 0
            while True:
                try:
                    self._latest_progress = self._progress_q.get_nowait()
                    drained += 1
                except queue.Empty:
                    break
            ev = self._latest_progress
            if ev is None:
                return
            try:
                try:
                    pct = float(getattr(ev, "percent", 0.0) or 0.0)
                except (TypeError, ValueError):
                    pct = 0.0
                if pct != pct:  # NaN
                    pct = 0.0
                self.bar.setValue(max(0, min(1000, int(pct * 10))))
                text = format_gui_progress_label(ev)
                self.label.setText(text)
                _log_progress(
                    f"flush ok drained={drained} bar={self.bar.value()} label={text!r}"
                )
            except Exception as exc:  # noqa: BLE001
                # Keep latest so the next timer tick can retry; never kill the timer slot
                _log_crash(f"flush_progress: {exc!r}")
                _log_progress(f"flush FAIL {exc!r}")
                return
            self._latest_progress = None

        def _format_build_summary(self, report: object) -> tuple[str, str, str]:
            if not isinstance(report, dict):
                status = "?"
                body = _("Build finished.\nStatus: {status}").format(status=status)
                return _("Done"), _("Finished: {status}").format(status=status), body

            status = str(report.get("status", "?"))
            cues = report.get("processed_count", report.get("cue_count", "?"))
            total = report.get("cue_count", cues)
            lang = report.get("lang", "?")
            language_code = report.get("language_code", "?")
            voice_id = voice_name(str(report.get("voice_id", "?")))
            out_dir = report.get("out_dir") or ""
            track_path = report.get("track_path") or report.get("track") or ""
            report_path = ""
            if out_dir:
                report_path = str(Path(out_dir) / "report.json")
            elif track_path:
                report_path = str(Path(str(track_path)).with_name("report.json"))

            notices = [f"⚠ {text}" for text in report.get("notices") or []]
            reading_line = ""
            if report.get("reading_cues"):
                reading_line = _("Readings were used in {n} cues").format(
                    n=report["reading_cues"]
                )
            if status == "dry_run":
                chars = report.get("total_chars", 0)
                cost = report.get("estimated_cost_usd", 0.0)
                try:
                    cost_s = f"{float(cost):.4f}"
                except (TypeError, ValueError):
                    cost_s = str(cost)
                ja_yomi = report.get("ja_yomi", False)
                title = _("Dry-run result")
                label = _(
                    "Dry-run: {cues} cues, {chars} chars, ~${cost} USD"
                ).format(cues=cues, chars=chars, cost=cost_s)
                body = _(
                    "Dry-run complete (no TTS).\n"
                    "\n"
                    "Language: {lang} ({language_code})\n"
                    "Voice: {voice_id}\n"
                    "Cues: {cues}\n"
                    "Characters: {chars}\n"
                    "Estimated cost: ~${cost} USD\n"
                    "Japanese yomi: {ja_yomi}\n"
                    "\n"
                    "Report:\n{report_path}"
                ).format(
                    lang=lang,
                    language_code=language_code,
                    voice_id=voice_id,
                    cues=cues,
                    chars=chars,
                    cost=cost_s,
                    ja_yomi=_("on") if ja_yomi else _("off"),
                    report_path=report_path or _("(unknown)"),
                )
                return title, label, "\n\n".join(
                    [body, *([reading_line] if reading_line else []), *notices]
                )

            if status == "cancelled":
                title = _("Cancelled")
                label = _("Cancelled")
                headline = _("The build was cancelled.")
                if track_path:
                    headline += "\n" + _("The audio so far was saved separately.")
            else:
                title = _("Done")
                label = _("Finished: {status}").format(status=_status_text(status))
                headline = _("Build finished.\nStatus: {status}").format(
                    status=_status_text(status)
                )
            body_lines = [
                headline,
                "",
                _("Language: {lang} ({language_code})").format(
                    lang=lang, language_code=language_code
                ),
                _("Voice: {voice_id}").format(voice_id=voice_id),
                _("Cues: {processed}/{total}").format(processed=cues, total=total),
            ]
            if reading_line:
                body_lines.append(reading_line)
            if track_path:
                body_lines.append(_("Track:\n{path}").format(path=track_path))
            if report_path:
                body_lines.append(_("Report:\n{path}").format(path=report_path))
            dur = report.get("track_duration_ms")
            err = report.get("duration_error_ms")
            if dur is not None:
                body_lines.append(
                    _("Track duration: {ms:.0f} ms").format(ms=float(dur))
                )
            if err is not None:
                body_lines.append(
                    _("Duration error: {ms:.0f} ms").format(ms=float(err))
                )
            for notice in notices:
                body_lines += ["", notice]
            return title, label, "\n".join(body_lines)

        def _format_multi_build_summary(self, report: object) -> tuple[str, str, str]:
            if not isinstance(report, dict):
                body = _("Build finished.")
                return _("Done"), body, body
            status = str(report.get("status", "?"))
            builds = report.get("builds") or []
            dry_run = status == "dry_run"
            title = _("Dry-run result") if dry_run else _("Result of all languages")
            done = sum(
                e["status"] not in ("error", "cancelled", "skipped") for e in builds
            )
            if dry_run:
                cost = sum(
                    float(e["report"].get("estimated_cost_usd") or 0) for e in builds
                )
                label = _("Dry-run: {n} SRTs, ~${cost} USD in total").format(
                    n=len(builds), cost=f"{cost:.4f}"
                )
            else:
                label = _("Finished {done} of {total} SRTs: {status}").format(
                    done=done, total=len(builds), status=_status_text(status)
                )
            lines = [label]
            for entry in builds:
                name = f"{entry['lang']}  {Path(entry['srt_path']).name}"
                result = entry.get("report") or {}
                lines.append("")
                if entry["status"] == "error":
                    lines += [f"✗ {name}", f"  {entry['error']}"]
                    continue
                if entry["status"] in ("cancelled", "skipped"):
                    text = (
                        _("cancelled")
                        if entry["status"] == "cancelled"
                        else _("not started")
                    )
                    lines.append(f"– {name}: {text}")
                else:
                    lines.append(f"✓ {name}")
                if entry["status"] == "dry_run":
                    lines.append(
                        "  "
                        + _("{cues} cues, {chars} chars, ~${cost} USD").format(
                            cues=result.get("cue_count", "?"),
                            chars=result.get("total_chars", "?"),
                            cost=f"{float(result.get('estimated_cost_usd') or 0):.4f}",
                        )
                    )
                if result.get("track_path"):
                    lines.append(f"  {result['track_path']}")
                lines += [f"  ⚠ {text}" for text in result.get("notices") or []]
            return title, label, "\n".join(lines)

        def _format_translate_summary(self, report: object) -> tuple[str, str, str]:
            if not isinstance(report, dict):
                body = _("Translate finished.")
                return _("Done"), body, body
            status = str(report.get("status", "?"))
            summary = report.get("summary") or {}
            ok = summary.get("ok", 0)
            failed = summary.get("failed", 0)
            skipped = summary.get("skipped", 0)
            title = _("Translate result")
            label = _(
                "Translate: {status}  ok={ok} failed={failed} skipped={skipped}"
            ).format(
                status=_status_text(status), ok=ok, failed=failed, skipped=skipped
            )
            lines = [
                _("Translate finished.\nStatus: {status}").format(
                    status=_status_text(status)
                ),
                "",
                _("Source: {lang}").format(lang=report.get("source_lang", "?")),
                _("Cues: {count}").format(count=report.get("cue_count", "?")),
                _("OK: {ok}  Failed: {failed}  Skipped: {skipped}").format(
                    ok=ok, failed=failed, skipped=skipped
                ),
            ]
            if report.get("elapsed_seconds") is not None:
                lines.append(
                    _("Time: {seconds}s  API requests: {requests}").format(
                        seconds=report["elapsed_seconds"],
                        requests=summary.get("api_calls", 0),
                    )
                )
            lines.append("")
            targets = report.get("targets") or {}
            if isinstance(targets, dict):
                for tgt, info in targets.items():
                    if not isinstance(info, dict):
                        continue
                    if info.get("ok"):
                        path = info.get("path") or _("(dry-run)")
                        lines.append(f"✓ {tgt}: {path}")
                        ratio = info.get("speech_length_ratio")
                        if ratio is not None:
                            lines.append(
                                "  "
                                + _(
                                    "Spoken length: about {ratio}x the source (estimate)"
                                ).format(ratio=ratio)
                            )
                        for w in info.get("warnings") or []:
                            lines.append(f"  ! {w}")
                    else:
                        errs = info.get("errors") or []
                        err_s = "; ".join(str(e) for e in errs) if errs else "?"
                        lines.append(f"✗ {tgt}: {err_s}")
            report_path = str(report.get("report_path") or "")
            if not report_path and report.get("out_dir"):
                report_path = str(Path(str(report["out_dir"])) / "translate_report.json")
            lines.append("")
            lines.append(_("Report:\n{path}").format(path=report_path or _("(unknown)")))
            return title, label, "\n".join(lines)

        def _format_glossary_summary(self, report: object) -> tuple[str, str, str]:
            if not isinstance(report, dict):
                body = _("Glossary finished.")
                return _("Done"), body, body
            path = report.get("path") or "?"
            n = report.get("terms", 0)
            tone = report.get("tone") or ""
            title = _("Glossary result")
            label = _("Glossary: {n} terms → {path}").format(n=n, path=path)
            body = _(
                "Glossary written.\n"
                "\n"
                "Terms: {n}\n"
                "Tone: {tone}\n"
                "\n"
                "Path:\n{path}\n"
                "\n"
                "Review and edit before translate."
            ).format(n=n, tone=tone or _("(none)"), path=path)
            return title, label, body

        def _show_pending_dialog(self, kind: str, payload: object) -> None:
            # Keep the main window open; completion must never quit the app.
            if not self.isVisible():
                self.show()
            self.raise_()
            self.activateWindow()
            if kind == "ok":
                if self._last_result_kind == "glossary":
                    title, _label, body = self._format_glossary_summary(payload)
                elif self._last_result_kind == "translate":
                    title, _label, body = self._format_translate_summary(payload)
                elif self._last_result_kind == "multi_build":
                    title, _label, body = self._format_multi_build_summary(payload)
                elif self._last_result_kind.startswith("volume_"):
                    title, _label, body = self._format_volume_summary(payload)
                else:
                    title, _label, body = self._format_build_summary(payload)
                box = QMessageBox(self)
                status = payload.get("status") if isinstance(payload, dict) else None
                box.setIcon(
                    QMessageBox.Icon.Warning
                    if status in ("cancelled", "partial", "error")
                    else QMessageBox.Icon.Information
                )
                box.setWindowTitle(title)
                set_linked_text(box, body, payload)
                box.setStandardButtons(QMessageBox.StandardButton.Ok)
                box.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, False)
                box.setModal(False)
                box.finished.connect(lambda *_a, b=box: self._drop_result_box(b))
                self._result_boxes.append(box)
                box.show()
                box.raise_()
                box.activateWindow()
                return
            msg = str(payload)
            box = QMessageBox(self)
            box.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, False)
            box.setModal(False)
            if msg == "cancelled":
                box.setIcon(QMessageBox.Icon.Warning)
                box.setWindowTitle(_("Cancelled"))
                box.setText(_("Operation was cancelled."))
            else:
                box.setIcon(QMessageBox.Icon.Critical)
                box.setWindowTitle(_("Error"))
                box.setText(msg)
            box.setStandardButtons(QMessageBox.StandardButton.Ok)
            box.finished.connect(lambda *_a, b=box: self._drop_result_box(b))
            self._result_boxes.append(box)
            box.show()
            box.raise_()
            box.activateWindow()

        def _drop_result_box(self, box: QMessageBox) -> None:
            try:
                self._result_boxes.remove(box)
            except ValueError:
                pass

        def _on_job_finished(self) -> None:
            self._progress_timer.stop()
            pending = self._worker.outcome if self._worker is not None else None
            result_kind = self._job_kind or "build"
            self._last_result_kind = result_kind
            self._thread = None
            self._worker = None
            self._job_kind = None
            self.start_btn.setEnabled(True)
            self.tabs.setEnabled(True)
            self.cancel_btn.setEnabled(False)
            self.cancel_btn.setText(_("Cancel"))
            self._on_tab_changed(self.tabs.currentIndex())
            if pending is None:
                self.label.setText(_("Ready"))
                return
            kind, payload = pending
            if kind == "ok":
                if result_kind.startswith("volume_"):
                    self._apply_volume_results(payload)
                    _t, label, _b = self._format_volume_summary(payload)
                elif result_kind == "glossary":
                    _t, label, _b = self._format_glossary_summary(payload)
                    # keep path in glossary field
                    if isinstance(payload, dict) and payload.get("path"):
                        self.tr_glossary_edit.setText(str(payload["path"]))
                elif result_kind == "translate":
                    _t, label, _b = self._format_translate_summary(payload)
                elif result_kind == "multi_build":
                    _t, label, _b = self._format_multi_build_summary(payload)
                else:
                    _t, label, _b = self._format_build_summary(payload)
                if not (
                    isinstance(payload, dict) and payload.get("status") == "cancelled"
                ):
                    self.bar.setValue(1000)
                self.label.setText(label)
                QTimer.singleShot(
                    0, lambda k=kind, p=payload: self._show_pending_dialog(k, p)
                )
                return
            msg = str(payload)
            if msg == "cancelled":
                self.label.setText(_("Cancelled"))
            else:
                self.label.setText(msg)
            QTimer.singleShot(
                0, lambda k=kind, p=payload: self._show_pending_dialog(k, p)
            )

        def closeEvent(self, event) -> None:  # noqa: N802
            self._save_current_settings()
            self.preview_btn.stop()
            self._progress_timer.stop()
            if self._job_running():
                self._token.cancel()
                thread = self._thread
                if thread is not None:
                    thread.join(5)  # audio still on its way is cached afterwards
                self._thread = None
            # Keep app alive across job completion dialogs; quit only when
            # the main window itself is closed by the user.
            app = QApplication.instance()
            if app is not None:
                QTimer.singleShot(0, app.quit)
            super().closeEvent(event)

    app = QApplication(sys.argv)
    # Job result boxes must never end the process. Quit only from MainWindow.closeEvent.
    app.setQuitOnLastWindowClosed(False)
    win = MainWindow()
    win.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, False)
    win.show()
    return int(app.exec())


if __name__ == "__main__":
    raise SystemExit(main())
