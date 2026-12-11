"""Headless Qt tests for HITL cards (AskUser / DeepPlan / PlotPlan) and export/import freeze."""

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


if __name__ == "__main__":
    unittest.main()
