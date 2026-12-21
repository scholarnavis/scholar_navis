"""Headless Qt tests for draggable chat input height in desktop app and extension wiring."""

import pathlib
import unittest
from unittest.mock import patch

from tests._helpers import ensure_qapp

ensure_qapp()

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QMouseEvent

from src.core.config_manager import ConfigManager
from src.tools.chat_input_widgets import ChatInputContainer


class TestChatInputResize(unittest.TestCase):
    def setUp(self):
        self.cfg = ConfigManager()
        self._orig_height = self.cfg.user_settings.get("chat_input_height", 0)
        self.cfg.user_settings["chat_input_height"] = 0

    def tearDown(self):
        self.cfg.user_settings["chat_input_height"] = self._orig_height

    def test_drag_handle_resizes_clamps_persists_and_double_click_resets(self):
        with patch.object(self.cfg, "save_settings") as mock_save:
            container = ChatInputContainer()
            default_h = container.text_edit.default_height
            self.assertEqual(container.text_edit.height(), default_h)
            self.assertEqual(container.resize_handle.cursor().shape(), Qt.SizeVerCursor)

            # Simulate dragging handle UP by 80px (global y decreases -> height increases)
            press = QMouseEvent(
                QMouseEvent.MouseButtonPress,
                QPointF(20, 5),
                QPointF(100, 300),
                Qt.LeftButton,
                Qt.LeftButton,
                Qt.NoModifier,
            )
            container.resize_handle.mousePressEvent(press)
            move_up = QMouseEvent(
                QMouseEvent.MouseMove,
                QPointF(20, -75),
                QPointF(100, 220),
                Qt.NoButton,
                Qt.LeftButton,
                Qt.NoModifier,
            )
            container.resize_handle.mouseMoveEvent(move_up)
            release = QMouseEvent(
                QMouseEvent.MouseButtonRelease,
                QPointF(20, -75),
                QPointF(100, 220),
                Qt.LeftButton,
                Qt.NoButton,
                Qt.NoModifier,
            )
            container.resize_handle.mouseReleaseEvent(release)

            expected_h = min(default_h + 80, container.text_edit.max_height())
            self.assertEqual(container.text_edit.current_target_height(), expected_h)
            self.assertEqual(self.cfg.user_settings["chat_input_height"], expected_h)
            self.assertGreaterEqual(mock_save.call_count, 1)

            # Clamping at min and max bounds
            self.assertEqual(
                container.text_edit.set_input_height(5),
                container.text_edit.min_height,
            )
            self.assertEqual(
                container.text_edit.set_input_height(9999),
                container.text_edit.max_height(),
            )

            # Double-click resets back to default height and clears saved override
            dbl = QMouseEvent(
                QMouseEvent.MouseButtonDblClick,
                QPointF(20, 5),
                QPointF(100, 300),
                Qt.LeftButton,
                Qt.LeftButton,
                Qt.NoModifier,
            )
            container.resize_handle.mouseDoubleClickEvent(dbl)
            self.assertEqual(container.text_edit.current_target_height(), default_h)
            self.assertEqual(self.cfg.user_settings["chat_input_height"], 0)

    def test_restores_saved_height_on_init(self):
        self.cfg.user_settings["chat_input_height"] = 180
        container = ChatInputContainer()
        self.assertEqual(container.text_edit.height(), 180)

    def test_extension_sidepanel_has_resize_handle_wiring(self):
        root = pathlib.Path(__file__).resolve().parent.parent / "browser_extension" / "sidepanel"
        html = (root / "sidepanel.html").read_text(encoding="utf-8")
        css = (root / "sidepanel.css").read_text(encoding="utf-8")
        js = (root / "sidepanel.js").read_text(encoding="utf-8")

        self.assertIn('id="composerResizeHandle"', html)
        self.assertIn('data-i18n-title="composer_resize_title"', html)
        self.assertIn(".composer-resize-handle", css)
        self.assertIn("cursor: ns-resize;", css)
        self.assertIn("setupComposerResizeHandle", js)
        self.assertIn("COMPOSER_HEIGHT_KEY", js)


if __name__ == "__main__":
    unittest.main()
