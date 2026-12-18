"""Tests for chat provider-only selector, Settings Main Model, and media routing."""

import unittest
from unittest.mock import patch

from src.core.config_manager import ConfigManager
from tests._helpers import ensure_qapp, use_language


def _make_fake_config(configs, settings):
    """Create a lightweight ConfigManager-like object reusing real resolution methods."""
    cm = object.__new__(ConfigManager)
    cm.user_settings = dict(settings)
    cm.load_llm_configs = lambda: [dict(c) for c in configs]
    cm.save_settings = lambda: None
    return cm


class TestConfigModelResolution(unittest.TestCase):
    def test_effective_model_name_prefers_provider_main_model(self):
        configs = [
            {"id": "gemini", "name": "Google Gemini", "model_name": "models/gemini-2.5-pro"},
            {"id": "deepseek", "name": "DeepSeek", "model_name": ""},
        ]
        cm = _make_fake_config(configs, {
            "chat_model_name_gemini": "legacy-old-model",
            "chat_model_name_deepseek": "deepseek-chat",
        })
        # Settings Main Model overrides stale memorized chat_model_name_<pid>
        self.assertEqual(cm.effective_model_name(configs[0], "gemini"), "models/gemini-2.5-pro")
        # Legacy memorized model still acts as fallback when provider model_name is empty
        self.assertEqual(cm.effective_model_name(configs[1], "deepseek"), "deepseek-chat")

    def test_resolve_media_target_all_four_combinations(self):
        configs = [
            {"id": "gemini", "name": "Google Gemini", "model_name": "models/gemini-2.5-pro"},
            {"id": "deepseek", "name": "DeepSeek", "model_name": "deepseek-chat"},
        ]

        # 1) Follow provider ("") + follow model ("") -> (None, "")
        cm = _make_fake_config(configs, {
            "chat_llm_id": "gemini",
            "image_gen_llm_id": "",
            "image_gen_model_name": "",
        })
        self.assertEqual(cm.resolve_media_target("image_gen_llm_id", "image_gen_model_name"), (None, ""))

        # 2) Follow provider ("") + explicit model -> (main_conf, model)
        cm = _make_fake_config(configs, {
            "chat_llm_id": "gemini",
            "image_gen_llm_id": "",
            "image_gen_model_name": "models/gemini-nano-banana-3",
        })
        conf, model = cm.resolve_media_target("image_gen_llm_id", "image_gen_model_name")
        self.assertEqual(conf["id"], "gemini")
        self.assertEqual(model, "models/gemini-nano-banana-3")

        # 2b) Follow provider ("") + explicit model equal to main model -> (None, "")
        cm = _make_fake_config(configs, {
            "chat_llm_id": "gemini",
            "image_gen_llm_id": "",
            "image_gen_model_name": "models/gemini-2.5-pro",
        })
        self.assertEqual(cm.resolve_media_target("image_gen_llm_id", "image_gen_model_name"), (None, ""))

        # 3) Explicit provider + explicit model
        cm = _make_fake_config(configs, {
            "chat_llm_id": "deepseek",
            "image_gen_llm_id": "gemini",
            "image_gen_model_name_gemini": "models/gemini-nano-banana-3",
        })
        conf, model = cm.resolve_media_target("image_gen_llm_id", "image_gen_model_name")
        self.assertEqual(conf["id"], "gemini")
        self.assertEqual(model, "models/gemini-nano-banana-3")

        # 4) Explicit other provider + follow model ("") -> uses that provider's main model
        cm = _make_fake_config(configs, {
            "chat_llm_id": "deepseek",
            "vision_llm_id": "gemini",
            "vision_model_name_gemini": "",
        })
        conf, model = cm.resolve_media_target("vision_llm_id", "vision_model_name")
        self.assertEqual(conf["id"], "gemini")
        self.assertEqual(model, "models/gemini-2.5-pro")

        # 4b) Explicit SAME provider + follow model ("") -> same as main -> (None, "")
        cm = _make_fake_config(configs, {
            "chat_llm_id": "gemini",
            "vision_llm_id": "gemini",
            "vision_model_name_gemini": "",
        })
        self.assertEqual(cm.resolve_media_target("vision_llm_id", "vision_model_name"), (None, ""))


class TestModelSelectorWidgetUI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ensure_qapp()

    def test_chat_selector_hides_model_combo_and_displays_main_model_info(self):
        from src.ui.components.model_selector import ModelSelectorWidget

        configs = [
            {
                "id": "gemini",
                "name": "Google Gemini",
                "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
                "model_name": "models/gemini-2.5-pro",
                "context_window": 1048576,
                "max_output_tokens": 65536,
                "fetched_models": ["models/gemini-2.5-pro", "models/gemini-2.5-flash"],
            },
            {
                "id": "deepseek",
                "name": "DeepSeek",
                "base_url": "https://api.deepseek.com/v1",
                "model_name": "deepseek-chat",
                "context_window": 65536,
                "max_output_tokens": 8192,
                "fetched_models": ["deepseek-chat", "deepseek-reasoner"],
            },
        ]
        cm = _make_fake_config(configs, {
            "chat_llm_id": "gemini",
            "chat_model_name_gemini": "stale-old-model",
            "image_gen_llm_id": "",
            "image_gen_model_name": "imagen-3.0-generate-002",
            "video_gen_llm_id": "",
            "video_gen_model_name": "",
            "vision_llm_id": "",
            "vision_model_name": "",
        })

        with use_language("zh_CN"), patch("src.ui.components.model_selector.ConfigManager", return_value=cm):
            widget = ModelSelectorWidget(
                label_text="服务提供商：",
                config_key="chat_llm_id",
                model_key="chat_model_name",
            )
            try:
                self.assertTrue(widget.combo_model.isHidden())
                self.assertFalse(widget.combo_provider.isHidden())
                self.assertEqual(widget.get_current_config()["model_name"], "models/gemini-2.5-pro")
                main_html = widget.lbl_main_model.text()
                self.assertIn("主模型：", main_html)
                self.assertIn("models/gemini-2.5-pro", main_html)
                self.assertIn("1M", main_html)
                self.assertIn("65.5K", main_html)
                self.assertEqual(
                    widget._resolve_setting_model("image_gen_llm_id", "image_gen_model_name"),
                    "imagen-3.0-generate-002",
                )

                # Switching provider immediately displays the new provider's Main Model
                widget.combo_provider.setCurrentIndex(1)
                self.assertEqual(widget.get_current_config()["model_name"], "deepseek-chat")
                self.assertIn("deepseek-chat", widget.lbl_main_model.text())
            finally:
                widget.deleteLater()

    def test_compact_sidebar_selector_and_chat_layout_no_top_bar(self):
        from src.tools.chat_conversation import ChatConversation
        from src.ui.components.model_selector import ModelSelectorWidget

        configs = [
            {
                "id": "gemini",
                "name": "Google Gemini",
                "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
                "model_name": "models/gemini-2.5-flash-native-audio-preview-09-2025",
                "context_window": 1048576,
                "max_output_tokens": 8192,
                "fetched_models": ["models/gemini-2.5-flash-native-audio-preview-09-2025"],
            }
        ]
        cm = _make_fake_config(configs, {
            "chat_llm_id": "gemini",
            "image_gen_llm_id": "",
            "image_gen_model_name": "models/gemini-nano-banana-3",
            "video_gen_llm_id": "",
            "video_gen_model_name": "",
            "vision_llm_id": "",
            "vision_model_name": "",
        })

        with use_language("zh_CN"), patch("src.ui.components.model_selector.ConfigManager", return_value=cm):
            sidebar_sel = ModelSelectorWidget(
                label_text="服务提供商：",
                config_key="chat_llm_id",
                model_key="chat_model_name",
                compact=True,
            )
            conv = ChatConversation("0123456789abcdef0123456789abcdef")
            conv.model_selector = sidebar_sel
            conv._uses_shared_model_selector = True
            ui = conv.get_ui_widget()
            try:
                self.assertTrue(sidebar_sel._compact)
                self.assertIsNotNone(sidebar_sel._compact_divider)
                self.assertIn("&#8203;", sidebar_sel.lbl_main_model.text())
                self.assertFalse(hasattr(conv, "top_bar_wrapper"))
                self.assertFalse(hasattr(conv, "btn_ribbon_state"))
                self.assertTrue(conv.search_bar.isHidden())
                self.assertEqual(conv.get_active_model_config()["id"], "gemini")

                bar = conv.input_container.bottom_bar
                widgets = [bar.itemAt(i).widget() for i in range(bar.count()) if bar.itemAt(i).widget() is not None]
                self.assertLess(widgets.index(conv.btn_bookmarks), widgets.index(conv.btn_toggle_search))
                self.assertLess(widgets.index(conv.btn_toggle_search), widgets.index(conv.input_container.btn_attach))
                self.assertEqual(conv.btn_bookmarks.text(), "书签")
                self.assertEqual(conv.btn_toggle_search.text(), "搜索")
            finally:
                conv.shutdown()
                ui.deleteLater()
                sidebar_sel.deleteLater()


class TestSettingsLlmMediaLayout(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ensure_qapp()

    def test_settings_main_model_label_and_media_rows_under_generation_params(self):
        from PySide6.QtWidgets import QFormLayout, QLabel, QVBoxLayout, QWidget
        from src.tools.settings_sections.llm_model_ops import LlmModelOpsMixin
        from src.tools.settings_sections.llm_section import LlmSectionMixin

        configs = [
            {
                "id": "gemini",
                "name": "Google Gemini",
                "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
                "model_name": "models/gemini-2.5-pro",
                "fetched_models": ["models/gemini-2.5-pro", "models/gemini-nano-banana-3"],
                "models_config": {},
            },
            {
                "id": "deepseek",
                "name": "DeepSeek",
                "base_url": "https://api.deepseek.com/v1",
                "model_name": "deepseek-chat",
                "fetched_models": ["deepseek-chat"],
                "models_config": {},
            },
        ]
        cm = _make_fake_config(configs, {
            "chat_llm_id": "gemini",
            "image_gen_llm_id": "",
            "image_gen_model_name": "models/gemini-nano-banana-3",
            "video_gen_llm_id": "",
            "video_gen_model_name": "",
            "vision_llm_id": "",
            "vision_model_name": "",
        })

        class _Harness(LlmSectionMixin, LlmModelOpsMixin):
            def __init__(self):
                self.config = cm
                self.llm_configs = [dict(c) for c in configs]
                self._editing_llm_idx = -1
                self._is_updating_model_ui = False
                self._is_updating_vision_ui = False
                self.widget = QWidget()
                self.layout = QVBoxLayout(self.widget)
                self._fetch_llm_models = lambda: None
                self._test_llm_api = lambda: None
                self._sync_llm_data_debounced = lambda: None

        with use_language("en"):
            h = _Harness()
            h.init_llm_section()
            group = h.layout.itemAt(0).widget()
            try:
                form = group.layout()
                self.assertIsInstance(form, QFormLayout)
                labels = []
                for row in range(form.rowCount()):
                    item = form.itemAt(row, QFormLayout.LabelRole)
                    if item and isinstance(item.widget(), QLabel):
                        labels.append(item.widget().text())

                self.assertIn("Main Model:", labels)
                self.assertNotIn("Model Name:", labels)
                gen_idx = labels.index("Generation Params:")
                self.assertEqual(
                    labels[gen_idx + 1:gen_idx + 4],
                    ["Image Generation:", "Video Generation:", "Vision Fallback:"],
                )

                h.combo_llm_preset.clear()
                for c in h.llm_configs:
                    h.combo_llm_preset.addItem(c["name"])
                h.combo_llm_preset.setCurrentIndex(0)
                h._on_llm_preset_changed(0)
                h._refresh_vision_ui()

                # Main Model capabilities label displays Max Context (Input) & Max Output right below Main Model
                h.input_llm_context_window.setText("1048576")
                h.input_llm_max_output.setText("8192")
                caps_html = h.lbl_model_caps.text()
                self.assertIn("Max Context (Input):", caps_html)
                self.assertIn("1M", caps_html)
                self.assertIn("1,048,576 tokens", caps_html)
                self.assertIn("Max Output:", caps_html)
                self.assertIn("8.2K", caps_html)
                self.assertIn("8,192 tokens", caps_html)

                # Left defaults to "Follow main model provider", right stays enabled with "Follow main model"
                self.assertEqual(h.combo_image_gen_preset.itemText(0), "Follow main model provider")
                self.assertEqual(h.combo_image_gen_preset.itemData(0), "")
                self.assertEqual(h.combo_image_gen_model.itemText(0), "Follow main model")
                self.assertEqual(h.combo_image_gen_model.itemData(0), "")
                self.assertTrue(h.combo_image_gen_model.isEnabled())
                self.assertEqual(h.combo_image_gen_model.currentData(), "models/gemini-nano-banana-3")

                self.assertTrue(h.combo_video_gen_model.isEnabled())
                self.assertEqual(h.combo_video_gen_preset.currentData(), "")
                self.assertEqual(h.combo_video_gen_model.currentData(), "")

                # Media capability summary annotates all 3 roles (explicit + follow main model)
                media_summary = h.lbl_media_caps.text()
                self.assertIn("Image Gen: models/gemini-nano-banana-3 (supports image output)", media_summary)
                self.assertIn("Video Gen: models/gemini-2.5-pro (Follow main model · ", media_summary)
                self.assertIn("Vision Fallback: models/gemini-2.5-pro (Follow main model · ", media_summary)

                collected = h._collect_media_settings()
                self.assertEqual(collected["image_gen_llm_id"], "")
                self.assertEqual(collected["image_gen_model_name"], "models/gemini-nano-banana-3")
                self.assertEqual(collected["video_gen_llm_id"], "")
                self.assertEqual(collected["video_gen_model_name"], "")

                # Switching right back to "Follow main model" must persist "" even after preset refresh
                h.combo_image_gen_model.setCurrentIndex(0)
                h._refresh_media_presets()
                self.assertEqual(h.combo_image_gen_model.currentData(), "")
                self.assertEqual(h._collect_media_settings()["image_gen_model_name"], "")
            finally:
                group.deleteLater()
                h.widget.deleteLater()


class TestRuntimeAndVisionMediaRouting(unittest.TestCase):
    def test_runtime_fallback_media_llm_supports_follow_provider_with_explicit_model(self):
        from src.core.agent.runtime import AgentRuntime

        configs = [
            {
                "id": "gemini",
                "name": "Google Gemini",
                "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
                "model_name": "models/gemini-2.5-pro",
                "api_key": "test-key",
            }
        ]
        cm = _make_fake_config(configs, {
            "chat_llm_id": "gemini",
            "image_gen_llm_id": "",
            "image_gen_model_name": "models/gemini-nano-banana-3",
        })

        rt = object.__new__(AgentRuntime)
        rt.main_llm = type("FakeMain", (), {
            "config_data": dict(configs[0]),
            "model_name": "models/gemini-2.5-pro",
        })()

        created = []

        class _FakeLLM:
            def __init__(self, cfg):
                self.config_data = cfg
                self.model_name = cfg["model_name"]
                created.append(cfg)

        with patch("src.core.config_manager.ConfigManager", return_value=cm), \
             patch("src.core.llm_impl.OpenAICompatibleLLM", side_effect=_FakeLLM):
            fb = rt._fallback_media_llm("image_output")

        self.assertIsNotNone(fb)
        self.assertEqual(fb.model_name, "models/gemini-nano-banana-3")
        self.assertEqual(created[0]["id"], "gemini")

    def test_chat_task_vision_target_supports_follow_provider_with_explicit_model(self):
        from src.task.chat_tasks import ChatGenerationTask

        configs = [
            {
                "id": "deepseek",
                "name": "DeepSeek",
                "base_url": "https://api.deepseek.com/v1",
                "model_name": "deepseek-chat",
            }
        ]
        cm = _make_fake_config(configs, {
            "chat_llm_id": "deepseek",
            "vision_llm_id": "",
            "vision_model_name": "deepseek-vl2",
        })

        task = object.__new__(ChatGenerationTask)
        task.config = cm
        task.main_config = dict(configs[0])
        task._main_model_facts = lambda: ("deepseek-chat", "https://api.deepseek.com/v1", "deepseek")

        conf, model = task._vision_target()
        self.assertIsNotNone(conf)
        self.assertEqual(conf["id"], "deepseek")
        self.assertEqual(model, "deepseek-vl2")

    def test_silent_remote_cancel_clears_generating_state_without_modal_dialog(self):
        ensure_qapp()
        from src.core import fulltext_bridge
        from src.tools.chat_conversation import ChatConversation

        tab_id = "fedcba9876543210fedcba9876543210"
        conv = ChatConversation(tab_id)
        ui = conv.get_ui_widget()
        try:
            # Simulate an active generation bubble with no running worker left + pending fulltext wait
            conv.current_ai_bubble = type("FakeBubble", (), {
                "is_loading": True,
                "is_interrupted": False,
                "index": 0,
                "set_loading": lambda self, v: setattr(self, "is_loading", v),
                "card_snapshots": lambda self: [],
            })()
            conv.current_ai_text = "partial answer"
            conv.input_container.btn_stop.setVisible(True)
            conv.input_container.btn_stop.setEnabled(False)  # simulate already-disabled button
            fulltext_bridge.begin(tab_id, metadata={"doi": "10.1000/test-cancel", "title": "Cancel Paper"})
            self.assertTrue(fulltext_bridge.pending(tab_id))

            with patch("src.tools.chat_mixins.response_flow.StandardDialog") as mock_dlg:
                conv.cancel_generation(force=True, silent=True)
                mock_dlg.assert_not_called()

            self.assertIsNone(conv.current_ai_bubble)
            self.assertFalse(fulltext_bridge.pending(tab_id))
            self.assertTrue(conv.input_container.btn_stop.isHidden())
            self.assertFalse(conv.input_container.btn_send.isHidden())
        finally:
            fulltext_bridge.cancel_conversation(tab_id, message="cleanup")
            conv.shutdown()
            ui.deleteLater()


if __name__ == "__main__":
    unittest.main()
