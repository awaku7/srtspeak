"""Every text shown to the user has a Japanese translation."""

from __future__ import annotations

import ast
import gettext
import os
import re
import subprocess
import sys
from pathlib import Path

import srtspeak

_ROOT = Path(srtspeak.__file__).parent
_FIELD_RE = re.compile(r"{\w*")


def _message_ids() -> set[str]:
    found: set[str] = set()
    for path in _ROOT.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id in ("_", "N_")
                and node.args
                and isinstance(node.args[0], ast.Constant)
            ):
                found.add(node.args[0].value)
    return found


def test_japanese_catalog_is_complete() -> None:
    with (_ROOT / "locales/ja/LC_MESSAGES/srtspeak.mo").open("rb") as f:
        catalog = gettext.GNUTranslations(f)._catalog  # type: ignore[attr-defined]
    ids = _message_ids()
    assert len(ids) > 200
    assert [i for i in sorted(ids) if not catalog.get(i)] == []
    wrong = [
        i
        for i in ids
        if sorted(_FIELD_RE.findall(i)) != sorted(_FIELD_RE.findall(catalog[i]))
    ]
    assert wrong == []


def test_gui_has_no_untranslatable_japanese_text() -> None:
    tree = ast.parse((_ROOT / "gui/app.py").read_text(encoding="utf-8"))
    assert [
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and re.search(r"[\u3040-\u30ff\u4e00-\u9fff]", node.value)
    ] == []


def test_help_follows_locale_on_the_real_command_line() -> None:
    env = {**os.environ, "SRTSPEAK_LOCALE": "en", "PYTHONIOENCODING": "utf-8"}
    env["PYTHONPATH"] = str(_ROOT.parent)
    result = subprocess.run(
        [sys.executable, "-m", "srtspeak.cli", "--locale", "ja", "translate", "--help"],
        capture_output=True,
        encoding="utf-8",
        env=env,
        check=True,
    )
    assert "考える深さ" in result.stdout
