"""Consolidated chat UI tests: input resize, HITL cards, tab locking, viewers, and tab/workspace UX rules."""


# ============================================================================
# Merged from test_chat_input_resize.py
# ============================================================================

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


# ============================================================================
# Merged from test_hitl_cards.py
# ============================================================================

import json
import os
import tempfile
import unittest

from tests._helpers import ensure_qapp, use_language

ensure_qapp()

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QRadioButton

from src.core import chat_archive
from src.core.agent.runtime import AgentRuntime
from src.core.i18n import tr
from src.ui.components.ask_user_card import AskUserCardWidget
from src.ui.components.chat_bubble import ChatBubbleWidget
from src.ui.components.deep_plan_card import DeepPlanCardWidget
from src.ui.components.plot_plan_card import PlotPlanCardWidget
from src.ui.components.text_formatter import TextFormatter


class TestHitlCards(unittest.TestCase):
    def test_ask_user_card_submit_locks_button_cursor_and_i18n(self):
        with use_language("zh_CN"):
            card = AskUserCardWidget({
                "question": "Species?",
                "options": ["Arabidopsis", "Rice"],
                "multi_select": False,
            })
            submits = []
            card.sig_submit.connect(submits.append)

            self.assertFalse(card._btn_submit.isEnabled())
            self.assertEqual(card._btn_submit.cursor().shape(), Qt.ArrowCursor)
            self.assertIn(":disabled", card.styleSheet())
            self.assertIn(":enabled:hover", card.styleSheet())

            radios = card.findChildren(QRadioButton)
            self.assertEqual(len(radios), 3)
            radios[1].setChecked(True)
            self.assertTrue(card._btn_submit.isEnabled())
            self.assertEqual(card._btn_submit.cursor().shape(), Qt.PointingHandCursor)

            card._btn_submit.click()
            self.assertEqual(submits, ["Rice"])
            self.assertFalse(card._btn_submit.isEnabled())
            self.assertEqual(card._btn_submit.cursor().shape(), Qt.ArrowCursor)
            self.assertEqual(card._btn_submit.text().strip(), "已提交")
            self.assertEqual(card._answer_label.text(), "你的回答：Rice")
            self.assertTrue(card._edit.isReadOnly())
            for opt in card._option_widgets:
                self.assertFalse(opt.isEnabled())
                self.assertEqual(opt.cursor().shape(), Qt.ArrowCursor)

            # Re-clicking / calling _on_submit again is a strict no-op.
            card._btn_submit.click()
            card._on_submit()
            self.assertEqual(len(submits), 1)
            card.close()

    def test_ask_user_export_import_roundtrip_always_freezes_submit(self):
        with use_language("zh_CN"):
            emitted = []
            rt = AgentRuntime.__new__(AgentRuntime)
            rt.log_fn = lambda *a, **k: None
            ret = json.loads(AgentRuntime._handle_ask_user(
                rt, {"question": "Crop?", "options": ["Wheat", "Maize"]}, emitted.append
            ))
            self.assertEqual(ret["status"], "success")
            paused = tr("Paused for your input — answer the question card above and the task will continue.")
            raw = "".join(emitted) + f"\n\n---\n<i>{paused}</i>\n"

            formatted = TextFormatter.format_response(raw, 0, set(), set(), {})
            live_bubble = ChatBubbleWidget("", is_user=False, index=0)
            live_bubble.set_content(formatted)
            live_card = live_bubble.findChildren(AskUserCardWidget)[0]
            live_card._option_widgets[0].setChecked(True)
            live_card._btn_submit.click()
            self.assertFalse(live_card._btn_submit.isEnabled())
            snaps = live_bubble.card_snapshots()

            with tempfile.TemporaryDirectory() as tmp:
                arc = os.path.join(tmp, "hitl.schat")
                chat_archive.write_archive(arc, [
                    {"name": "Submitted", "messages": [{"role": "assistant", "content": raw, "ui_components": snaps}]},
                    {"name": "Unsubmitted", "messages": [{"role": "assistant", "content": raw}]},
                ])
                payload, _ = chat_archive.read_archive(arc)

                for tab in payload["tabs"]:
                    msg = tab["messages"][0]
                    rebuilt = ChatBubbleWidget("", is_user=False, index=0)
                    re_submits = []
                    rebuilt.sig_ask_user_submit.connect(re_submits.append)
                    rebuilt.set_content(TextFormatter.format_response(msg["content"], 0, set(), set(), {}))
                    rebuilt.restore_card_states(msg.get("ui_components"))

                    card = rebuilt.findChildren(AskUserCardWidget)[0]
                    self.assertFalse(card._btn_submit.isEnabled())
                    self.assertEqual(card._btn_submit.cursor().shape(), Qt.ArrowCursor)
                    self.assertEqual(card._btn_submit.text().strip(), "已提交")
                    card._btn_submit.click()
                    card._on_submit()
                    self.assertEqual(re_submits, [])
                    if tab["name"] == "Submitted":
                        self.assertIsNotNone(card._answer_label)
                        self.assertEqual(card._answer_label.text(), "你的回答：Wheat")

    def test_deep_plan_and_plot_plan_freeze_styles_and_cursors(self):
        dp = DeepPlanCardWidget({"query": "Q", "sub_tasks": [{"query": "S1"}]})
        dp.freeze()
        for btn in (dp._btn_confirm, dp._btn_skip, dp._btn_restore):
            self.assertFalse(btn.isEnabled())
            self.assertEqual(btn.cursor().shape(), Qt.ArrowCursor)
        self.assertIn(":disabled", dp.styleSheet())
        self.assertIn(":enabled:hover", dp.styleSheet())
        dp.close()

        pp = PlotPlanCardWidget({"plan_text": "Plot X", "request": "Req"})
        pp.freeze()
        for btn in (pp._btn_confirm, pp._btn_translate):
            self.assertFalse(btn.isEnabled())
            self.assertEqual(btn.cursor().shape(), Qt.ArrowCursor)
        self.assertIn(":enabled:hover", pp.styleSheet())
        pp.close()

    def test_deep_plan_card_compact_layout_and_single_box_research_process(self):
        import base64
        import json
        from PySide6.QtWidgets import QApplication, QScrollArea, QVBoxLayout, QWidget
        from src.ui.components.chat_bubble import ChatBubbleWidget
        from src.ui.components.text_formatter import TextFormatter

        long_q = "请总结以下拟南芥基因功能：\n" + "\n".join(f"{i}. AT{i}G19090" for i in range(1, 11))
        subs = [
            {
                "query": f"Summarize peer-reviewed literature for AT{i}G19090 and homologs in cotton " * 3,
                "rationale": "Group related genes into one parallel investigation.",
            }
            for i in range(1, 6)
        ]
        payload = base64.b64encode(
            json.dumps({"query": long_q, "sub_tasks": subs}, ensure_ascii=False).encode()
        ).decode()
        text = f'<deep_plan data="{payload}"></deep_plan>Plan ready.'

        sa = QScrollArea()
        sa.setWidgetResizable(True)
        sa.resize(1200, 800)
        container = QWidget()
        lay = QVBoxLayout(container)
        lay.setAlignment(Qt.AlignTop)
        sa.setWidget(container)

        bubble = ChatBubbleWidget(text, is_user=False, index=1)
        lay.addWidget(bubble)
        sa.show()
        QApplication.processEvents()
        bubble.force_resync_height()
        QApplication.processEvents()

        card = bubble.findChild(DeepPlanCardWidget)
        self.assertIsNotNone(card)
        # Card stays compact (< 680px) and header title/hint never bloat vertically
        self.assertLess(card.height(), 680)
        title_lbl = card.findChild(QWidget, "deepPlanTitle")
        hint_lbl = card.findChild(QWidget, "deepPlanHint")
        self.assertLessEqual(title_lbl.height(), 40)
        self.assertLessEqual(hint_lbl.height(), 64)
        sa.close()

        # Research Process panel uses a single <div> (no nested <div> split in QTextBrowser)
        # and does not repeat the "Research Process:" subheader when there is no <think> block.
        proc_html = TextFormatter.format_chat_text(
            "<mcp_process>⚙️ Query intent analyzed...</mcp_process>",
            index=0,
            expanded_indices={0},
            user_toggled_thinks=set(),
        )
        self.assertEqual(proc_html.count("<div"), 1)
        self.assertNotIn("🔎 Research Process:", proc_html)

    def test_fulltext_request_dialog_mini_copy_buttons_and_log_pull_mode(self):
        from PySide6.QtGui import QGuiApplication
        from src.core.logger import QtLogHandler
        from src.ui.components.fulltext_request import FullTextRequestDialog

        # 1. Both title and DOI provided -> two mini copy buttons that copy exact values
        dlg = FullTextRequestDialog(
            data={
                "title": "Golgi-localized membrane protein AtTMN1/EMP12",
                "doi": "10.1111/tpj.12345",
                "url": "https://doi.org/10.1111/tpj.12345",
            }
        )
        self.assertIsNotNone(dlg.btn_copy_title)
        self.assertIsNotNone(dlg.btn_copy_doi)
        self.assertTrue(dlg.btn_copy_title.copy_now())
        self.assertEqual(
            QGuiApplication.clipboard().text(),
            "Golgi-localized membrane protein AtTMN1/EMP12",
        )
        self.assertTrue(dlg.btn_copy_doi.copy_now())
        self.assertEqual(QGuiApplication.clipboard().text(), "10.1111/tpj.12345")
        dlg.close()

        # 2. Only title provided (no DOI / URL) -> title copy button only
        dlg_no_doi = FullTextRequestDialog(data={"title": "AtTMN1 paper"})
        self.assertIsNotNone(dlg_no_doi.btn_copy_title)
        self.assertIsNone(dlg_no_doi.btn_copy_doi)
        dlg_no_doi.close()

        # 3. QtLogHandler pull mode buffers records without emitting per-record signals
        import logging
        handler = QtLogHandler()
        emitted = []
        handler.new_log_signal.connect(lambda *a: emitted.append(a))
        handler.enable_pull_mode()
        rec = logging.LogRecord("subagent", logging.INFO, __file__, 1, "hello %s", ("world",), None)
        handler.emit(rec)
        self.assertEqual(emitted, [])
        drained = handler.drain_pending(10)
        self.assertEqual(len(drained), 1)
        self.assertIn("hello world", drained[0][1])


# ============================================================================
# Merged from test_tab_lock.py
# ============================================================================

import os
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from src.core import chat_archive, chat_session, chat_store
from src.ui.components.chat_tabs import ChatTabBar
from tests._helpers import ensure_qapp


class TestTabLockStorageAndArchive(unittest.TestCase):
    def test_schema_v3_migrates_to_v4_with_locked_column(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "legacy_v3.sqlite3")
            conn = sqlite3.connect(db_path)
            conn.executescript(
                """
                CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE tabs (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL DEFAULT '',
                    position INTEGER NOT NULL DEFAULT 0,
                    created_at REAL NOT NULL DEFAULT 0,
                    updated_at REAL NOT NULL DEFAULT 0
                );
                INSERT INTO meta(key, value) VALUES('schema_version', '3');
                INSERT INTO meta(key, value) VALUES('format', 'scholar_navis_session');
                INSERT INTO meta(key, value) VALUES('kind', 'session');
                INSERT INTO tabs(id, name, position) VALUES('0123456789abcdef0123456789abcdef', 'Legacy Tab', 0);
                """
            )
            conn.commit()
            conn.close()

            conn = chat_store.connect(db_path)
            try:
                chat_store.init_schema(conn, fmt="scholar_navis_session", kind="session")
                self.assertEqual(chat_store._schema_version(conn), chat_store.SCHEMA_VERSION)
                self.assertTrue(chat_store._tabs_has_locked_column(conn))
                active, tabs = chat_store.read_manifest(conn)
                self.assertEqual(active, "0123456789abcdef0123456789abcdef")
                self.assertEqual(len(tabs), 1)
                self.assertFalse(tabs[0]["locked"])
            finally:
                conn.close()

    def test_manifest_persists_locked_and_unlocked_states(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "session.sqlite3")
            conn = chat_store.connect(db_path)
            try:
                chat_store.init_schema(conn, fmt="scholar_navis_session", kind="session")
                t1 = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
                t2 = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
                ok = chat_store.put_manifest(
                    conn,
                    t1,
                    [
                        {"id": t1, "name": "Locked One", "locked": True},
                        {"id": t2, "name": "Unlocked Two", "locked": False},
                    ],
                )
                self.assertTrue(ok)
                active, tabs = chat_store.read_manifest(conn)
                self.assertEqual(active, t1)
                self.assertEqual(
                    [(t["id"], t["name"], t["locked"]) for t in tabs],
                    [(t1, "Locked One", True), (t2, "Unlocked Two", False)],
                )
            finally:
                conn.close()

    def test_schat_archive_preserves_locked_state_and_reads_legacy_v3(self):
        with tempfile.TemporaryDirectory() as tmp:
            arc = os.path.join(tmp, "locked_mix.schat")
            tabs = [
                {
                    "name": "Pinned Research",
                    "locked": True,
                    "messages": [{"role": "user", "content": "Keep this tab"}],
                },
                {
                    "name": "Scratch Tab",
                    "locked": False,
                    "messages": [{"role": "user", "content": "Temporary notes"}],
                },
            ]
            chat_archive.write_archive(arc, tabs)
            payload, meta = chat_archive.read_archive(arc)
            self.assertEqual(meta["container"], "sqlite")
            extracted = chat_archive.extract_tabs(payload)
            self.assertEqual(
                [(t["name"], t["locked"]) for t in extracted],
                [("Pinned Research", True), ("Scratch Tab", False)],
            )

            # Legacy v3 archive without tabs.locked column must read cleanly as locked=False
            legacy_arc = os.path.join(tmp, "legacy_v3.schat")
            chat_archive.write_archive(
                legacy_arc,
                [{"name": "Old Archive", "messages": [{"role": "user", "content": "Hello"}]}],
            )
            conn = sqlite3.connect(legacy_arc)
            conn.execute("ALTER TABLE tabs DROP COLUMN locked")
            conn.execute("UPDATE meta SET value = '3' WHERE key = 'schema_version'")
            conn.commit()
            conn.close()

            legacy_payload, _ = chat_archive.read_archive(legacy_arc)
            legacy_tabs = chat_archive.extract_tabs(legacy_payload)
            self.assertEqual(len(legacy_tabs), 1)
            self.assertEqual(legacy_tabs[0]["name"], "Old Archive")
            self.assertFalse(legacy_tabs[0]["locked"])


class TestTabLockUIAndContainer(unittest.TestCase):
    def setUp(self):
        ensure_qapp()

    def test_tab_item_lock_visual_and_inline_rename_preservation(self):
        bar = ChatTabBar()
        bar.add_tab_item("t1", "Alpha", locked=False)
        item = bar._items["t1"]

        self.assertFalse(item.is_locked())
        self.assertTrue(item._lock_icon.isHidden())
        self.assertFalse(item._btn_close.isHidden())

        bar.set_locked("t1", True)
        self.assertTrue(item.is_locked())
        self.assertFalse(item._lock_icon.isHidden())
        self.assertTrue(item._btn_close.isHidden())

        # Inline rename must not re-show close button on a locked tab
        item.start_rename()
        self.assertTrue(item._lock_icon.isHidden())
        self.assertTrue(item._btn_close.isHidden())
        item._cancel_rename()
        self.assertFalse(item._lock_icon.isHidden())
        self.assertTrue(item._btn_close.isHidden())

        bar.set_locked("t1", False)
        self.assertFalse(item.is_locked())
        self.assertTrue(item._lock_icon.isHidden())
        self.assertFalse(item._btn_close.isHidden())
        bar.deleteLater()

    def test_tab_context_menu_uses_context_menu_event_not_mouse_press(self):
        from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
        from PySide6.QtGui import QContextMenuEvent, QMouseEvent

        bar = ChatTabBar()
        bar.add_tab_item("t1", "Alpha", locked=False)
        item = bar._items["t1"]
        # Disconnect real modal QMenu so the test runs non-blocking
        item.sig_context_menu.disconnect(bar._show_context_menu)

        seen = []
        item.sig_context_menu.connect(lambda tid, pos: seen.append((tid, pos)))

        # Right-button press must NOT open the context menu synchronously
        # (doing so leaks the pending QContextMenuEvent to the chat bubble below).
        press = QMouseEvent(
            QEvent.Type.MouseButtonPress,
            QPointF(8, 8),
            QPointF(108, 108),
            Qt.RightButton,
            Qt.RightButton,
            Qt.NoModifier,
        )
        item.mousePressEvent(press)
        self.assertEqual(seen, [])

        # Standard contextMenuEvent must accept the event and emit sig_context_menu
        ctx = QContextMenuEvent(
            QContextMenuEvent.Reason.Mouse,
            QPoint(8, 8),
            QPoint(108, 108),
        )
        ctx.ignore()
        item.contextMenuEvent(ctx)
        self.assertTrue(ctx.isAccepted())
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0][0], "t1")
        self.assertEqual(seen[0][1], QPoint(108, 108))
        bar.deleteLater()

    def test_chat_tool_lock_blocks_close_and_persists_across_restart_and_archive(self):
        from src.tools.chat_tool import ChatTool

        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(chat_session, "BASE_DIR", tmp), \
                 patch("src.tools.chat_tool.ToastManager"):
                tool = ChatTool()
                widget = tool.get_ui_widget()
                self.assertEqual(tool.tab_count(), 1)
                first_id = tool._tabs[0]["id"]
                tool.rename_tab(first_id, "Important Study")

                # Lock the single tab: closing it must be blocked (not even reset!)
                self.assertTrue(tool.set_tab_locked(first_id, True, silent=True))
                self.assertTrue(tool.is_tab_locked(first_id))
                self.assertFalse(tool.close_tab(first_id))
                self.assertEqual(tool.tab_count(), 1)
                self.assertEqual(tool.tab_name(first_id), "Important Study")
                self.assertEqual(tool.close_all_tabs(confirm=False), 0)
                self.assertEqual(tool.tab_count(), 1)

                # Add two unlocked tabs with history
                second_id = tool.add_tab(
                    name="Temp A",
                    messages=[{"role": "user", "content": "hello A"}],
                    activate=True,
                    locked=False,
                )
                third_id = tool.add_tab(
                    name="Temp B",
                    messages=[{"role": "user", "content": "hello B"}],
                    activate=False,
                    locked=False,
                )
                self.assertEqual(tool.tab_count(), 3)

                # Populate history on active/instantiated conversations so all 3 tabs export messages
                tool._find(first_id)["conv"].history = [{"role": "user", "content": "locked note"}]
                tool._find(second_id)["conv"].history = [{"role": "user", "content": "hello A"}]
                chat_session.save_tab(first_id, [{"role": "user", "content": "locked note"}])
                chat_session.save_tab(second_id, [{"role": "user", "content": "hello A"}])

                # Export all tabs and verify lock states in payload + archive
                export_path = os.path.join(tmp, "all_tabs.schat")
                payload_out = tool.collect_tabs_payload()
                by_name = {t["name"]: t["locked"] for t in payload_out}
                self.assertEqual(by_name, {"Important Study": True, "Temp A": False, "Temp B": False})
                chat_archive.write_archive(export_path, payload_out)

                # close_all_tabs must delete only unlocked tabs and keep the locked one
                deleted = tool.close_all_tabs(confirm=False)
                self.assertEqual(deleted, 2)
                self.assertEqual(tool.tab_count(), 1)
                self.assertEqual(tool._tabs[0]["id"], first_id)
                self.assertTrue(tool.is_tab_locked(first_id))

                # Restart persistence: a new ChatTool must restore locked=True
                tool2 = ChatTool()
                widget2 = tool2.get_ui_widget()
                self.assertEqual(tool2.tab_count(), 1)
                self.assertEqual(tool2._tabs[0]["id"], first_id)
                self.assertTrue(tool2.is_tab_locked(first_id))
                self.assertTrue(tool2._tab_bar.is_locked(first_id))

                # Import archive into tool2: must preserve locked/unlocked states on newly created tabs
                restored_payload, _ = chat_archive.read_archive(export_path)
                imported_tabs = chat_archive.extract_tabs(restored_payload)
                created = tool2.import_tabs(imported_tabs, include_workspace_files=False)
                self.assertEqual(created, 3)
                self.assertEqual(tool2.tab_count(), 4)
                states_by_name = {t["name"]: bool(t.get("locked")) for t in tool2._tabs}
                self.assertTrue(states_by_name["Important Study"])
                self.assertTrue(states_by_name["Important Study (1)"])
                self.assertFalse(states_by_name["Temp A"])
                self.assertFalse(states_by_name["Temp B"])

                # Unlocking allows closing the previously locked tab
                self.assertFalse(tool2.close_tab(first_id))
                tool2.set_tab_locked(first_id, False, silent=True)
                self.assertFalse(tool2.is_tab_locked(first_id))
                self.assertTrue(tool2.close_tab(first_id))
                self.assertEqual(tool2.tab_count(), 3)

                widget.deleteLater()
                widget2.deleteLater()

    def test_single_tab_import_restores_locked_and_unlocked_state(self):
        from src.tools.chat_mixins.attachments import ChatAttachmentsMixin

        class _FakeContainer:
            def __init__(self):
                self.locked_map = {}
                self.names = {}

            def rename_tab(self, tab_id, name):
                self.names[tab_id] = name

            def tab_name(self, tab_id):
                return self.names.get(tab_id, "Default Conversation")

            def set_tab_locked(self, tab_id, locked, *, silent=False):
                self.locked_map[tab_id] = bool(locked)
                return self.locked_map[tab_id]

            def is_tab_locked(self, tab_id):
                return bool(self.locked_map.get(tab_id, False))

        class _FakeProgress:
            def update_progress(self, *_args, **_kwargs):
                pass

            def show_finish_state(self, *_args, **_kwargs):
                pass

            def close_safe(self):
                pass

        class _FakeConv(ChatAttachmentsMixin):
            def __init__(self):
                self.tabs_container = _FakeContainer()
                self.widget = None
                self.applied = []
                import logging
                self.logger = logging.getLogger("TestSingleTabImport")

            def _tab_id(self):
                return "dddddddddddddddddddddddddddddddd"

            def _apply_imported_history(self, messages, on_done=None):
                self.applied.append(messages)
                if callable(on_done):
                    on_done(True)

        conv = _FakeConv()
        pd = _FakeProgress()

        # Import single locked tab -> locks current tab
        conv._on_import_history_result(
            {
                "success": True,
                "tabs": [{
                    "name": "Locked Paper Review",
                    "locked": True,
                    "messages": [{"role": "user", "content": "Review paper"}],
                }],
            },
            "locked.schat",
            pd,
            pre_confirmed=True,
            include_workspace_files=False,
        )
        self.assertTrue(conv.tabs_container.is_tab_locked(conv._tab_id()))
        self.assertEqual(conv.tabs_container.tab_name(conv._tab_id()), "Locked Paper Review")

        # Import single unlocked tab -> unlocks current tab
        conv._on_import_history_result(
            {
                "success": True,
                "tabs": [{
                    "name": "Open Notes",
                    "locked": False,
                    "messages": [{"role": "user", "content": "Fresh notes"}],
                }],
            },
            "unlocked.schat",
            pd,
            pre_confirmed=True,
            include_workspace_files=False,
        )
        self.assertFalse(conv.tabs_container.is_tab_locked(conv._tab_id()))
        self.assertEqual(conv.tabs_container.tab_name(conv._tab_id()), "Open Notes")


# ============================================================================
# Merged from test_viewers.py
# ============================================================================

import ast
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtWidgets import QLabel, QToolBar

from tests._helpers import ensure_qapp, use_language

ensure_qapp()

from src.core.platform_env import prepare_external_open_path
from src.ui.components.text_viewer import InternalTextViewer


class TestViewers(unittest.TestCase):
    def test_text_viewer_single_toolbar_no_translate_hint_and_i18n(self):
        with use_language("zh_CN"):
            viewer = InternalTextViewer()
            try:
                toolbars = viewer.findChildren(QToolBar)
                # 1 main toolbar + 1 hidden search toolbar
                self.assertEqual(len(toolbars), 2)
                main_tb = toolbars[0]
                self.assertFalse(viewer.toolBarBreak(viewer.search_toolbar))
                self.assertEqual(viewer.windowTitle(), "文本文档查看器")

                # No translation hint label remains
                labels = [lbl.text() for lbl in viewer.findChildren(QLabel)]
                for text in labels:
                    self.assertNotIn("Translate", text)
                    self.assertNotIn("翻译", text)

                self.assertEqual(viewer.act_zoom_in.toolTip(), "放大")
                self.assertEqual(viewer.act_zoom_out.toolTip(), "缩小")
                self.assertEqual(viewer.act_search.toolTip(), "搜索 (Ctrl+F)")
                self.assertEqual(viewer.act_open_sys.toolTip(), "在系统默认程序中打开")
                self.assertEqual(viewer.act_export.toolTip(), "导出文件")
                self.assertEqual(
                    viewer.search_input.placeholderText(),
                    "在文档中搜索（按回车查找下一个）…",
                )
                self.assertEqual(viewer.btn_do_search.text().strip(), "搜索")
                self.assertEqual(viewer.btn_find_prev.text().strip(), "上一个")
                self.assertEqual(viewer.btn_find_next.text().strip(), "下一个")
                self.assertEqual(viewer.btn_close_search.text().strip(), "关闭")
                # Main toolbar contains all 5 actions in one row
                action_texts = [a.text() for a in main_tb.actions() if not a.isSeparator()]
                self.assertEqual(
                    action_texts,
                    ["放大", "缩小", "搜索 (Ctrl+F)", "在系统默认程序中打开", "导出文件"],
                )
            finally:
                viewer.close()

    def test_text_viewer_open_system_app_preserves_markdown_filename_and_content(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            md_name = "陆地棉野生种质资源优势与前沿育种应用.md"
            md_path = os.path.join(tmpdir, md_name)
            md_body = "# 陆地棉野生种质资源优势与前沿育种应用\n\n正文内容测试。\n"
            with open(md_path, "w", encoding="utf-8") as f:
                f.write(md_body)

            viewer = InternalTextViewer()
            try:
                viewer.load_document(md_path, display_name=md_name)
                viewer.hide()
                with patch("src.ui.components.text_viewer.open_with_system", return_value=True) as mock_open:
                    viewer.open_system_app()
                    mock_open.assert_called_once()
                    called_target = mock_open.call_args.args[0]
                    self.assertEqual(called_target, os.path.abspath(md_path))
                    self.assertEqual(os.path.basename(called_target), md_name)
                    self.assertNotIn("scholar_navis_sys_", called_target)
                    self.assertFalse(called_target.startswith("file://"))
            finally:
                viewer.close()

    def test_prepare_external_open_path_extensionless_blob_uses_clean_filename(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            blob_path = os.path.join(tmpdir, "9f8e7d6c")
            content = "# 标题\n\n内容\n"
            with open(blob_path, "w", encoding="utf-8") as f:
                f.write(content)

            target = prepare_external_open_path(
                blob_path,
                display_name="陆地棉野生种质资源优势与前沿育种应用.md",
            )
            try:
                self.assertEqual(
                    os.path.basename(target),
                    "陆地棉野生种质资源优势与前沿育种应用.md",
                )
                self.assertNotIn("scholar_navis_sys_", target)
                with open(target, "r", encoding="utf-8") as f:
                    self.assertEqual(f.read(), content)
            finally:
                if os.path.exists(target):
                    os.remove(target)

    def test_prepare_external_open_path_keeps_direct_pdf_when_title_has_no_ext(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            pdf_path = os.path.join(tmpdir, "paper_2024.pdf")
            with open(pdf_path, "wb") as f:
                f.write(b"%PDF-1.4\n")

            target = prepare_external_open_path(
                pdf_path,
                display_name="Attention Is All You Need",
                default_ext=".pdf",
            )
            self.assertEqual(target, os.path.abspath(pdf_path))

    def test_pdf_viewer_source_cleaned_and_valid(self):
        pdf_viewer_path = Path("src/ui/components/pdf_viewer.py")
        source = pdf_viewer_path.read_text(encoding="utf-8")
        ast.parse(source, filename=str(pdf_viewer_path))
        self.assertNotIn("scholar_navis_sys_", source)
        self.assertNotIn("Translate", source)
        self.assertNotIn("sig_invoke_translator", source)
        self.assertIn("prepare_external_open_path", source)
        self.assertIn("open_with_system", source)
        self.assertIn('tr("Open in System")', source)

    def test_csv_tsv_renders_as_virtualized_table_with_sort_filter_copy_and_large_file_speed(self):
        import time
        from PySide6.QtCore import Qt

        self.assertEqual(InternalTextViewer._resolve_render_mode("csv", "data.csv"), "table")
        self.assertEqual(InternalTextViewer._resolve_render_mode("tsv", "data.tsv"), "table")

        with tempfile.TemporaryDirectory() as tmpdir:
            csv_path = os.path.join(tmpdir, "genes.csv")
            with open(csv_path, "w", encoding="utf-8") as f:
                f.write('Row_ID,GeneID,Aliases,Score\n')
                f.write('10,Os01g01,"FH1,ATFH1,AFH1",2.5\n')
                f.write('2,Os02g02,WAK10,10.0\n')
                f.write('1,Os03g03,DMC1,0.05\n')

            viewer = InternalTextViewer()
            try:
                viewer.load_document(csv_path, display_name="genes.csv")
                viewer.hide()
                self.assertTrue(viewer._showing_table)
                self.assertIs(viewer.stack.currentWidget(), viewer._table_page)
                self.assertEqual(viewer.table_model.rowCount(), 3)
                self.assertEqual(viewer.table_model.columnCount(), 4)
                # Quoted comma stays inside a single cell
                self.assertEqual(
                    viewer.table_model.data(viewer.table_model.index(0, 2)),
                    "FH1,ATFH1,AFH1",
                )

                # Numeric-aware sorting: 1 < 2 < 10 (not lexicographical "1" < "10" < "2")
                viewer.table_model.sort(0, Qt.AscendingOrder)
                ordered_ids = [
                    viewer.table_model.data(viewer.table_model.index(r, 0)) for r in range(3)
                ]
                self.assertEqual(ordered_ids, ["1", "2", "10"])

                # Search filters rows and selects matching cell
                viewer.search_input.setText("WAK10")
                viewer._do_search(forward=True)
                self.assertEqual(viewer.table_model.rowCount(), 1)
                self.assertEqual(viewer.table_model.data(viewer.table_model.index(0, 1)), "Os02g02")

                viewer._clear_search()
                self.assertEqual(viewer.table_model.rowCount(), 3)

                # Toggle to lazy-loaded Raw Text and back to Table View
                viewer._toggle_table_raw_view()
                self.assertFalse(viewer._showing_table)
                self.assertIs(viewer.stack.currentWidget(), viewer.text_browser)
                self.assertIn("FH1,ATFH1,AFH1", viewer.text_browser.toPlainText())
                viewer._toggle_table_raw_view()
                self.assertTrue(viewer._showing_table)

                # Large-file benchmark: 50,000 rows load + numeric sort + filter < 4s
                big_tsv = os.path.join(tmpdir, "big_50k.tsv")
                with open(big_tsv, "w", encoding="utf-8") as f:
                    f.write("ID\tGene\tLogFC\tPVal\n")
                    for i in range(50_000):
                        f.write(f"{50000 - i}\tGene_{i}\t{(i % 100) / 10.0}\t1e-{(i % 9) + 1}\n")
                t0 = time.perf_counter()
                viewer.load_document(big_tsv, display_name="big_50k.tsv")
                viewer.hide()
                viewer.table_model.sort(0, Qt.AscendingOrder)
                hits = viewer.table_model.set_filter("Gene_4999")
                elapsed = time.perf_counter() - t0
                self.assertEqual(viewer.table_model.total_row_count, 50_000)
                self.assertGreater(hits, 0)
                self.assertLess(elapsed, 4.0)
            finally:
                viewer.close()

    def test_diff_viewer_mode_narrow_margins_and_responsive_image_scaling(self):
        from PySide6.QtGui import QImage, QColor
        from src.core.file_types import DIFF_EXTS, TEXT_VIEWER_EXTS
        from src.ui.components.chat_bubble import CodeBlockWidget
        from src.ui.components.diff_renderer import diff_stats, render_diff_html

        self.assertIn("diff", TEXT_VIEWER_EXTS)
        self.assertIn("patch", TEXT_VIEWER_EXTS)
        self.assertIn("diff", DIFF_EXTS)
        self.assertEqual(InternalTextViewer._resolve_render_mode("diff", "changes.diff"), "diff")
        self.assertEqual(InternalTextViewer._resolve_render_mode("patch", "fix.patch"), "diff")

        sample_diff = (
            "--- a/protocol.md\n"
            "+++ b/protocol.md\n"
            "@@ -1,3 +1,4 @@\n"
            " # Protocol\n"
            "-Sample size: 24 plants.\n"
            "+Sample size: 98 plants (split into P0a and P0b).\n"
            "+Added micro-dot marking.\n"
        )
        added, removed, hunks = diff_stats(sample_diff)
        self.assertEqual((added, removed, hunks), (2, 1, 1))
        diff_html = render_diff_html(sample_diff, show_line_numbers=True, wrap_lines=True)
        self.assertIn("protocol.md", diff_html)
        self.assertIn("<table", diff_html)

        # CodeBlockWidget: diff badge + wrap + raw copy + sync_layout(force=True) compatibility
        cb = CodeBlockWidget()
        try:
            cb.set_content(f'<pre><code class="language-diff">{sample_diff}</code></pre>')
            self.assertEqual(cb.lbl_lang.text(), "diff")
            self.assertIn("+2", cb.lbl_diff_stats.text())
            self.assertIn("-1", cb.lbl_diff_stats.text())
            self.assertEqual(cb._raw_code_text.strip(), sample_diff.strip())
            cb.sync_layout(force=True)
        finally:
            cb.deleteLater()

        with tempfile.TemporaryDirectory() as tmpdir:
            # 1) .diff file opens in Diff View and toggles cleanly to Raw Text
            diff_path = os.path.join(tmpdir, "plan.diff")
            with open(diff_path, "w", encoding="utf-8") as f:
                f.write(sample_diff)

            # 2) Markdown file with oversized 2400x1200 image + Word narrow margins
            big_img_path = os.path.join(tmpdir, "wide_figure.png")
            img = QImage(2400, 1200, QImage.Format_RGB32)
            img.fill(QColor("#336699"))
            self.assertTrue(img.save(big_img_path, "PNG"))

            md_path = os.path.join(tmpdir, "report.md")
            with open(md_path, "w", encoding="utf-8") as f:
                f.write("# 实验方案\n\n![广角成像示意图](wide_figure.png)\n")

            viewer = InternalTextViewer()
            viewer.resize(860, 700)
            try:
                viewer.load_document(diff_path, display_name="plan.diff")
                viewer.hide()
                self.assertTrue(viewer._is_diff_file)
                self.assertTrue(viewer._showing_diff_rendered)
                self.assertIn("plan.diff", viewer.text_browser.toPlainText())
                viewer._toggle_table_raw_view()
                self.assertFalse(viewer._showing_diff_rendered)
                viewer._toggle_table_raw_view()
                self.assertTrue(viewer._showing_diff_rendered)

                viewer.load_document(md_path, display_name="report.md")
                viewer.hide()
                root_fmt = viewer.text_browser.document().rootFrame().frameFormat()
                self.assertGreaterEqual(root_fmt.leftMargin(), 18.0)
                self.assertGreaterEqual(root_fmt.rightMargin(), 18.0)
                self.assertGreaterEqual(root_fmt.topMargin(), 20.0)

                # Oversized 2400px image must be scaled down to fit inside page margins
                max_w = viewer.text_browser.max_image_width()
                found_widths = []
                blk = viewer.text_browser.document().begin()
                while blk.isValid():
                    it = blk.begin()
                    while not it.atEnd():
                        frag = it.fragment()
                        if frag.isValid() and frag.charFormat().isImageFormat():
                            found_widths.append(frag.charFormat().toImageFormat().width())
                        it += 1
                    blk = blk.next()
                self.assertEqual(len(found_widths), 1)
                self.assertLessEqual(found_widths[0], max_w + 1.0)
                self.assertGreater(found_widths[0], 100.0)
            finally:
                viewer.close()

    def test_developer_render_preview_includes_diff_code_block_and_diff_fixture(self):
        from src.ui.components.developer_dialog import DeveloperDialog

        logs = []
        dispatched = []
        dlg = DeveloperDialog.__new__(DeveloperDialog)
        dlg._log = lambda msg, level="INFO": logs.append((level, msg))
        dlg.main_window = type(
            "MW",
            (),
            {
                "route_dev_conversation": lambda _self, note, user, ai, refs: dispatched.append(
                    (note, user, ai, refs)
                )
            },
        )()
        dlg._test_render_preview()

        fails = [(lvl, msg) for lvl, msg in logs if lvl == "FAIL"]
        self.assertEqual(fails, [], f"Render Preview FAILs: {fails}")
        self.assertEqual(len(dispatched), 1)
        ai_text = dispatched[0][2]
        self.assertIn("```diff", ai_text)
        self.assertIn("render_preview_demo.diff", ai_text)

        # show_dev_note must render as a clean rich-HTML note, NOT a MSG_ERROR "Generation Terminated" card
        from PySide6.QtWidgets import QTextBrowser
        from src.tools.chat_conversation import ChatConversation
        from src.ui.components.chat_bubble import ChatBubbleWidget

        conv = ChatConversation("22334455667788992233445566778899")
        ui = conv.get_ui_widget()
        try:
            bubble = conv.show_dev_note("Developer test: <b>Render Preview</b> — fake chat.")
            self.assertEqual(bubble.msg_type, ChatBubbleWidget.MSG_AI)
            self.assertIsNone(getattr(bubble, "_error_panel", None))
            plain = "\n".join(tb.toPlainText() for tb in bubble.findChildren(QTextBrowser))
            self.assertIn("Render Preview", plain)
            self.assertNotIn("<b>", plain)
        finally:
            conv.shutdown()
            ui.deleteLater()


# ============================================================================
# Merged from test_workspace_ux_and_tab_rules.py
# ============================================================================

import os
import tempfile
import unittest
from unittest import mock

from tests._helpers import ensure_qapp

ensure_qapp()

from PySide6.QtCore import QPoint

from src.core import chat_archive, chat_session, platform_env, workspace_files
from src.tools.chat_tool import ChatTool
from src.ui.components.chat_bubble import ChatBubbleWidget as ChatBubble


class TestLinuxRevealAndBubbleFileLocation(unittest.TestCase):
    def test_linux_desktop_open_env_strips_qt_and_ld_vars(self):
        fake_env = {
            "PATH": "/usr/bin:/bin",
            "LD_LIBRARY_PATH": "/opt/pyside6/lib",
            "QT_PLUGIN_PATH": "/opt/pyside6/plugins",
            "QT_QPA_PLATFORM": "offscreen",
            "PYTHONHOME": "/opt/py",
            "HOME": "/home/test",
        }
        with (
            mock.patch.object(platform_env, "is_linux", return_value=True),
            mock.patch.dict(os.environ, fake_env, clear=True),
        ):
            clean = platform_env._desktop_open_env()
            self.assertNotIn("LD_LIBRARY_PATH", clean)
            self.assertNotIn("QT_PLUGIN_PATH", clean)
            self.assertNotIn("QT_QPA_PLATFORM", clean)
            self.assertNotIn("PYTHONHOME", clean)
            self.assertEqual(clean["HOME"], "/home/test")

        # When LD_LIBRARY_PATH_ORIG is set, restore it
        fake_env["LD_LIBRARY_PATH_ORIG"] = "/usr/local/lib"
        with (
            mock.patch.object(platform_env, "is_linux", return_value=True),
            mock.patch.dict(os.environ, fake_env, clear=True),
        ):
            clean = platform_env._desktop_open_env()
            self.assertEqual(clean.get("LD_LIBRARY_PATH"), "/usr/local/lib")
            self.assertNotIn("LD_LIBRARY_PATH_ORIG", clean)

    def test_launch_first_skips_immediately_failing_launcher(self):
        class _BadProc:
            stderr = mock.MagicMock(read=lambda: b"xdg-open: failed")

            def wait(self, timeout=None):
                return 4

        class _GoodProc:
            stderr = mock.MagicMock()

            def wait(self, timeout=None):
                raise platform_env.subprocess.TimeoutExpired(cmd="gio", timeout=timeout)

        launched = []

        def fake_popen(cmd, **kwargs):
            launched.append(cmd[0])
            return _BadProc() if cmd[0] == "/usr/bin/xdg-open" else _GoodProc()

        with (
            mock.patch.object(platform_env, "is_linux", return_value=True),
            mock.patch.object(platform_env.subprocess, "Popen", side_effect=fake_popen),
        ):
            ok = platform_env._launch_first(
                [("/usr/bin/xdg-open", ["/tmp"]), ("/usr/bin/gio", ["open", "/tmp"])],
                "/tmp",
            )
            self.assertTrue(ok)
            self.assertEqual(launched, ["/usr/bin/xdg-open", "/usr/bin/gio"])

    def test_bubble_resolve_local_file_at_and_open_location(self):
        class _FakeBrowser:
            def __init__(self, href):
                self._href = href

            def anchorAt(self, _pos):
                return self._href

        uri = "file:///home/shiyora/outputs/%E7%B2%BE%E8%AF%BB%E6%8A%A5%E5%91%8A.md?reveal=1#sec1"
        resolved = ChatBubble._resolve_local_file_at(_FakeBrowser(uri), QPoint(5, 5))
        self.assertEqual(resolved, os.path.abspath("/home/shiyora/outputs/精读报告.md"))

        self.assertEqual(
            ChatBubble._resolve_local_file_at(_FakeBrowser("https://example.com/a.pdf"), QPoint(5, 5)),
            "",
        )
        self.assertEqual(
            ChatBubble._resolve_local_file_at(_FakeBrowser("ref://1"), QPoint(5, 5)),
            "",
        )

        with tempfile.TemporaryDirectory() as tmp:
            fpath = os.path.join(tmp, "report.md")
            with open(fpath, "w", encoding="utf-8") as f:
                f.write("# ok")
            with mock.patch.object(platform_env, "reveal_in_file_manager", return_value=True) as mock_rev:
                ChatBubble._open_file_location(fpath)
                mock_rev.assert_called_once_with(os.path.abspath(fpath))


class TestNewConversationWorkspaceCleanup(unittest.TestCase):
    def test_stale_workspace_cleaned_for_new_conversation_but_kept_for_same_conversation(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(workspace_files, "BASE_DIR", tmp):
                # 1. Old conversation writes files into outputs/Analysis and scratch/Analysis
                workspace_files.write_file(
                    "old_report.md",
                    "old content",
                    scope=workspace_files.SCOPE_OUTPUT,
                    tab_name="Analysis",
                    conversation_id="conv_old",
                )
                workspace_files.write_file(
                    "old_note.txt",
                    "old scratch",
                    scope=workspace_files.SCOPE_SCRATCH,
                    tab_name="Analysis",
                    conversation_id="conv_old",
                )

                # Owner marker must stay invisible in list_files
                listed_old = workspace_files.list_files(
                    scope="all", tab_name="Analysis", conversation_id="conv_old"
                )
                out_rels = [f["relative_path"] for f in listed_old["files"]["output"]]
                self.assertEqual(out_rels, ["old_report.md"])

                # 2. Brand new conversation with same tab name triggers first write -> cleans old files first!
                workspace_files.write_file(
                    "new_report.md",
                    "fresh content",
                    scope=workspace_files.SCOPE_OUTPUT,
                    tab_name="Analysis",
                    conversation_id="conv_new",
                )
                listed_new = workspace_files.list_files(
                    scope="output", tab_name="Analysis", conversation_id="conv_new"
                )
                self.assertEqual(
                    [f["relative_path"] for f in listed_new["files"]["output"]],
                    ["new_report.md"],
                )

                # 3. Same conversation writes a second file -> does NOT wipe new_report.md!
                workspace_files.write_file(
                    "second.md",
                    "more content",
                    scope=workspace_files.SCOPE_OUTPUT,
                    tab_name="Analysis",
                    conversation_id="conv_new",
                )
                listed_same = workspace_files.list_files(
                    scope="output", tab_name="Analysis", conversation_id="conv_new"
                )
                self.assertEqual(
                    sorted(f["relative_path"] for f in listed_same["files"]["output"]),
                    ["new_report.md", "second.md"],
                )

                # 4. Reading scratch in new conversation also cleans leftover old_note.txt!
                read_old = workspace_files.read_file(
                    "old_note.txt",
                    scope=workspace_files.SCOPE_SCRATCH,
                    tab_name="Analysis",
                    conversation_id="conv_new",
                )
                self.assertEqual(read_old["status"], "not_found")

                # 5. Releasing ownership (e.g. reset last tab) causes next R/W to clean again
                workspace_files.release_conversation_workspace(
                    tab_name="Analysis", conversation_id="conv_new"
                )
                listed_after_reset = workspace_files.list_files(
                    scope="output", tab_name="Analysis", conversation_id="conv_new"
                )
                self.assertEqual(listed_after_reset["files"]["output"], [])


class TestCrossPlatformTabNameRules(unittest.TestCase):
    def test_validate_and_clean_tab_name_rejects_illegal_path_chars_and_reserved(self):
        bad_names = [
            "a/b",
            "a\\b",
            "report:2026",
            "foo*bar",
            "what?",
            'quote"name',
            "a<b",
            "a>b",
            "a|b",
            ".",
            "..",
            "trailing.",
            "CON",
            "nul",
            "COM1.txt",
            "LPT9",
            "   ",
        ]
        for bad in bad_names:
            ok, _norm, err = chat_archive.validate_tab_name(bad)
            self.assertFalse(ok, f"Expected {bad!r} to be rejected")
            self.assertTrue(err)

        ok, norm, err = chat_archive.validate_tab_name("气候变化精读 2026-01")
        self.assertTrue(ok)
        self.assertEqual(norm, "气候变化精读 2026-01")
        self.assertEqual(err, "")

        # clean_tab_name strips forbidden characters for programmatic imports
        self.assertEqual(chat_archive.clean_tab_name("a/b\\c:d*e?"), "a b c d e")
        self.assertEqual(chat_archive.clean_tab_name("CON"), "_CON")

    def test_chat_tool_rejects_duplicate_and_illegal_tab_renames(self):
        with (
            mock.patch.object(chat_session, "load_manifest", return_value=(None, [])),
            mock.patch.object(chat_session, "save_manifest"),
            mock.patch.object(chat_session, "clear_tab"),
            mock.patch.object(chat_session, "save_tab"),
            mock.patch.object(chat_session, "register_flush_hook"),
        ):
            tool = ChatTool()
            widget = tool.get_ui_widget()
            self.addCleanup(widget.deleteLater)

            t1 = tool.add_tab("CottonGen", activate=False)
            t2 = tool.add_tab("TAIR", activate=False)
            # Case-insensitive duplicate on add_tab auto-deduplicates
            t3 = tool.add_tab("cottongen", activate=False)
            self.assertNotEqual(tool.tab_name(t3).casefold(), "cottongen")

            # Renaming t2 to an illegal path name must be rejected
            tool.rename_tab(t2, "bad/name\\here")
            self.assertEqual(tool.tab_name(t2), "TAIR")

            tool.rename_tab(t2, "CON")
            self.assertEqual(tool.tab_name(t2), "TAIR")

            # Renaming t2 to duplicate name (case-insensitive) must be rejected
            tool.rename_tab(t2, "cottongen")
            self.assertEqual(tool.tab_name(t2), "TAIR")

            # Valid unique rename succeeds
            tool.rename_tab(t2, "Rice Genomics")
            self.assertEqual(tool.tab_name(t2), "Rice Genomics")

    def test_browser_extension_tab_icon_and_open_page(self):
        from PySide6.QtGui import QDesktopServices
        from src.core import chat_session
        from src.tools.chat_tool import ChatTool

        web_ctx = {
            "topUrl": "https://data.soybase.org/Glycine/max/genomes/",
            "siteOrigin": "https://data.soybase.org",
            "tabBinding": {"boundTabUrl": "https://data.soybase.org/Glycine/max/genomes/"},
        }
        payloads = {"ext-tab-1": web_ctx}

        with (
            mock.patch.object(
                chat_session,
                "load_manifest",
                return_value=("ext-tab-1", [
                    {"id": "ext-tab-1", "name": "SoyBase GWAS", "locked": False},
                    {"id": "local-tab-2", "name": "Local Chat", "locked": False},
                ]),
            ),
            mock.patch.object(chat_session, "load_tab_payload", side_effect=lambda tid, k: payloads.get(tid)),
            mock.patch.object(chat_session, "load_tab", return_value=[]),
            mock.patch.object(chat_session, "save_manifest"),
            mock.patch.object(chat_session, "save_tab"),
            mock.patch.object(chat_session, "register_flush_hook"),
            mock.patch.object(QDesktopServices, "openUrl", return_value=True) as mock_open,
        ):
            tool = ChatTool()
            widget = tool.get_ui_widget()
            self.addCleanup(widget.deleteLater)

            ext_item = tool._tab_bar._items["ext-tab-1"]
            local_item = tool._tab_bar._items["local-tab-2"]

            # Browser-originated tab shows browser SVG button; local tab hides it
            self.assertFalse(ext_item._btn_browser.isHidden())
            self.assertTrue(local_item._btn_browser.isHidden())
            self.assertIn("data.soybase.org", ext_item._btn_browser.toolTip())

            # Inline rename temporarily hides browser icon and restores on cancel
            ext_item.start_rename()
            self.assertTrue(ext_item._btn_browser.isHidden())
            ext_item._cancel_rename()
            self.assertFalse(ext_item._btn_browser.isHidden())

            # Clicking browser SVG button opens the linked browser URL
            ext_item._btn_browser.click()
            mock_open.assert_called_once()
            opened_qurl = mock_open.call_args[0][0]
            self.assertEqual(opened_qurl.toString(), "https://data.soybase.org/Glycine/max/genomes/")


if __name__ == "__main__":
    unittest.main()
