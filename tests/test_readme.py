"""The READMEs must cover the real command line."""

from __future__ import annotations

import argparse
import re
from pathlib import Path

import pytest

from srtspeak.cli import build_parser

_ROOT = Path(__file__).resolve().parents[1]
_OPTION_RE = re.compile(r"(?<![\w-])--[a-z][a-z0-9-]+")
# Mentioned to say that it does not exist, or an option of pip.
_NOT_OURS = {"--api-key", "--upgrade", "--force-reinstall"}


@pytest.mark.parametrize("name", ["README.md", "README.ja.md"])
def test_readme_lists_every_command_and_option(name: str) -> None:
    text = (_ROOT / name).read_text(encoding="utf-8")
    parser = build_parser()
    (commands,) = (
        a for a in parser._actions if isinstance(a, argparse._SubParsersAction)
    )
    options = {o for a in parser._actions for o in a.option_strings if o[:2] == "--"}
    for command, sub in commands.choices.items():
        assert f"`{command}`" in text
        options |= {o for a in sub._actions for o in a.option_strings if o[:2] == "--"}
    documented = set(_OPTION_RE.findall(text))
    assert options - documented == set()
    assert documented - options - _NOT_OURS == set()
