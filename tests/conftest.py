"""Tests check English messages, whatever the language of the computer is."""

from __future__ import annotations

import os
from collections.abc import Iterator

import pytest

# Before srtspeak is imported: it reads the locale at import time.
os.environ["SRTSPEAK_LOCALE"] = "en"

from srtspeak.i18n import set_locale  # noqa: E402


@pytest.fixture(autouse=True)
def _english_messages() -> Iterator[None]:
    """Start every test in English, also after one that changed the locale."""
    set_locale("en")
    yield
    set_locale("en")
