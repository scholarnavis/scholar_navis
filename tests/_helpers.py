"""Shared helpers for headless unit and UI card tests."""

from __future__ import annotations

import os
from contextlib import contextmanager


def ensure_qapp():
    """Return a singleton QApplication configured for headless offscreen runs."""
    if not os.environ.get("QT_QPA_PLATFORM") and not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


@contextmanager
def use_language(lang_code: str):
    """Temporarily switch LanguageManager to *lang_code* and restore afterwards."""
    from src.core.i18n import LanguageManager

    lm = LanguageManager.instance()
    lm.initialize()
    prev = lm.setting
    lm.apply(lang_code)
    try:
        yield lm
    finally:
        lm.apply(prev)
