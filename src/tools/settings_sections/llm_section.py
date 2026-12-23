"""Settings UI mixin: LLM provider configuration.

拆分自 src/tools/settings_tool.py。负责 LLM Provider 区块的构建、
预设切换、数据同步与 Provider 的增删。
"""

import datetime
import html as _html
import threading
import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QCheckBox, QFrame, QFormLayout, QGroupBox, QHBoxLayout,
                               QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget)

from src.core.gemini_impl import (
    DEEPSEEK_OCR_MODE_OPTIONS,
    DEEPSEEK_REASONING_EFFORT_OPTIONS,
    DEEPSEEK_RESPONSE_FORMAT_OPTIONS,
    DEEPSEEK_THINKING_OPTIONS,
    IMAGE_ASPECT_RATIO_OPTIONS,
    IMAGE_SIZE_OPTIONS,
    INCLUDE_THOUGHTS_OPTIONS,
    MEDIA_RESOLUTION_OPTIONS,
    THINKING_LEVEL_OPTIONS,
    VIDEO_ASPECT_RATIO_OPTIONS,
    VIDEO_DURATION_OPTIONS,
    VIDEO_RESOLUTION_OPTIONS,
    is_deepseek_endpoint,
    is_native_gemini_endpoint,
    sanitize_generation_params,
)
from src.core.i18n import tr
from src.core.theme_manager import ThemeManager, strong_weight_css
from src.ui.components.HoverRevealLineEdit import HoverRevealLineEdit
from src.ui.components.combo import BaseComboBox
from src.ui.components.dialog import StandardDialog

from src.ui.components.toast import ToastManager


#: 图像生成 / 视频生成 / 纯文本识图回退三个独立的媒体模型槽位规格。
# 主流对话模型已原生支持图片输入，因此生图 / 生视频直接默认跟随主模型，
# 而 vision_llm_id 仅作纯文本主模型的识图回退（默认不使用回退）。
_MEDIA_ROLE_SPECS = (
    {
        "role": "image_gen",
        "id_key": "image_gen_llm_id",
        "model_prefix": "image_gen_model_name",
        "preset_attr": "combo_image_gen_preset",
        "model_attr": "combo_image_gen_model",
        "follow_label": "Follow main model provider",
        "follow_model_label": "Follow main model",
    },
    {
        "role": "video_gen",
        "id_key": "video_gen_llm_id",
        "model_prefix": "video_gen_model_name",
        "preset_attr": "combo_video_gen_preset",
        "model_attr": "combo_video_gen_model",
        "follow_label": "Follow main model provider",
        "follow_model_label": "Follow main model",
    },
    {
        "role": "vision",
        "id_key": "vision_llm_id",
        "model_prefix": "vision_model_name",
        "preset_attr": "combo_vision_preset",
        "model_attr": "combo_vision_model",
        "follow_label": "Follow main model provider",
        "follow_model_label": "Follow main model",
    },
)


def parse_optional_positive_int(text) -> int:
    """把"可留空的正整数"输入解析成 int（留空/非法/非正数都返回 0 = 自动）。

    上下文窗口、输出上限都走这一个解析：调用方据 0 判定"交给自动推断"，
    这样 UI 与配置里都不会出现 ``"0"``、``""`` 这类含混值。
    """
    try:
        value = int(float(str(text).strip()))
    except (TypeError, ValueError):
        return 0
    return value if value > 0 else 0


class LlmSectionMixin:
    """LLM Provider 配置区块。"""

    # ---------- Config IO ----------
    def _load_llm_config(self):
        return self.config.load_llm_configs()

    def _save_llm_config(self):
        self.config.save_llm_configs(self.llm_configs)

    # ---------- Helpers ----------
    def _is_current_llm_gemini(self, conf=None) -> bool:
        if isinstance(conf, dict):
            base_url = str(conf.get("base_url") or "")
            pid = str(conf.get("id") or "")
        else:
            base_url = self.input_llm_url.text().strip() if hasattr(self, "input_llm_url") else ""
            pid = self._get_active_llm_id() if hasattr(self, "combo_llm_preset") else ""
        return is_native_gemini_endpoint(base_url, pid)

    def _is_current_llm_deepseek(self, conf=None) -> bool:
        if isinstance(conf, dict):
            base_url = str(conf.get("base_url") or "")
            pid = str(conf.get("id") or "")
        else:
            base_url = self.input_llm_url.text().strip() if hasattr(self, "input_llm_url") else ""
            pid = self._get_active_llm_id() if hasattr(self, "combo_llm_preset") else ""
        if is_native_gemini_endpoint(base_url, pid):
            return False
        return is_deepseek_endpoint(base_url, pid)

    def _update_gemini_params_visibility(self, conf=None):
        panel = getattr(self, "gemini_params_widget", None)
        if panel is not None:
            panel.setVisible(self._is_current_llm_gemini(conf))
        ds_panel = getattr(self, "deepseek_params_widget", None)
        if ds_panel is not None:
            ds_panel.setVisible(self._is_current_llm_deepseek(conf))

    @staticmethod
    def _populate_option_combo(combo: BaseComboBox, options) -> None:
        for label, value in options:
            words = str(label).replace("(", " ").replace(")", " ").split()
            display = tr(label) if any(len(w) >= 2 and w.isalpha() for w in words) else str(label)
            combo.addItem(display, value)

    @staticmethod
    def _set_combo_data(combo: BaseComboBox, value) -> None:
        combo.blockSignals(True)
        target = "" if value is None else str(value)
        idx = combo.findData(target)
        combo.setCurrentIndex(idx if idx >= 0 else 0)
        combo.blockSignals(False)

    # ---------- Section build ----------
    def init_llm_section(self):

        group = QGroupBox(tr("LLM Generation API"))
        layout = QFormLayout(group)
        layout.setLabelAlignment(Qt.AlignRight)

        self.llm_configs = self._load_llm_config()
        self._editing_llm_idx = None

        header_layout = QHBoxLayout()
        self.combo_llm_preset = BaseComboBox()
        for conf in self.llm_configs:
            self.combo_llm_preset.addItem(conf.get("name", tr("Unnamed Provider")))

        self.btn_add_llm = QPushButton(tr(" Add"))
        self.btn_add_llm.clicked.connect(self._add_llm_provider)

        self.btn_del_llm = QPushButton(tr(" Delete"))
        self.btn_del_llm.clicked.connect(self._del_llm_provider)

        header_layout.addWidget(self.combo_llm_preset, stretch=1)
        header_layout.addWidget(self.btn_add_llm)
        header_layout.addWidget(self.btn_del_llm)

        self.input_llm_name = QLineEdit()
        self.input_llm_url = QLineEdit()
        self.input_llm_key = QLineEdit()
        self.input_llm_key = HoverRevealLineEdit()

        # 模型容量声明（可选，留空 = 自动）。OpenAI 兼容接口**不提供**上下文窗口与
        # 输出上限，程序只能靠 litellm 元数据/模型家族名推断，自建网关的模型名往往
        # 推断不出（落回兜底默认：远程 1M、本地 32K）。此处填一次即永久生效，
        # 优先级高于一切推断，见 src/core/model_capabilities.py。
        self.input_llm_context_window = QLineEdit()
        self.input_llm_context_window.setPlaceholderText(tr("Auto"))
        self.input_llm_context_window.setToolTip(tr(
            "Declare this model's input context window in tokens (e.g. 128000).\n"
            "Leave empty to infer automatically: litellm metadata → built-in family\n"
            "table → measured value reported by the provider when a request overflows."))
        self.input_llm_max_output = QLineEdit()
        self.input_llm_max_output.setPlaceholderText(tr("Auto"))
        self.input_llm_max_output.setToolTip(tr(
            "Declare the maximum number of output tokens (e.g. 8192).\n"
            "Leave empty to use the provider's default."))
        capacity_layout = QHBoxLayout()
        capacity_layout.setContentsMargins(0, 0, 0, 0)
        self.btn_refresh_models = QPushButton(tr("Update"))
        self.btn_refresh_models.setCursor(Qt.PointingHandCursor)
        self.btn_refresh_models.setToolTip(tr(
            "Download LiteLLM's official model_prices_and_context_window.json "
            "so new models (GPT-6, DeepSeek V4, Qwen3-Max, ...) resolve correctly."))
        self.btn_refresh_models.clicked.connect(self._refresh_litellm_models)
        capacity_layout.addWidget(QLabel(tr("Context:")))
        capacity_layout.addWidget(self.input_llm_context_window, stretch=1)
        capacity_layout.addWidget(QLabel(tr("Max Output:")))
        capacity_layout.addWidget(self.input_llm_max_output, stretch=1)

        model_layout = QHBoxLayout()
        # 模型列表动辄几百条：弹层内搜索 + 限高，避免铺满整屏。
        self.combo_llm_model = BaseComboBox(popup_search=True, max_popup_height=320)

        self.btn_add_model = QPushButton(tr(" Add"))
        self.btn_add_model.clicked.connect(self._add_llm_model)

        self.btn_del_model = QPushButton(tr(" Delete"))
        self.btn_del_model.clicked.connect(self._del_llm_model)

        self.btn_fetch_models = QPushButton(tr(" Fetch"))
        self.btn_fetch_models.clicked.connect(self._start_fetch_task)

        self.btn_test_api = QPushButton(tr(" Test"))
        self.btn_test_api.clicked.connect(self._start_test_task)

        model_layout.addWidget(self.combo_llm_model, stretch=1)
        model_layout.addWidget(self.btn_add_model)
        model_layout.addWidget(self.btn_del_model)
        model_layout.addWidget(self.btn_fetch_models)
        model_layout.addWidget(self.btn_test_api)

        layout.addRow(tr("Service Provider:"), header_layout)
        layout.addRow(tr("Provider Name:"), self.input_llm_name)
        layout.addRow(tr("API Base URL:"), self.input_llm_url)
        layout.addRow(tr("API Key:"), self.input_llm_key)
        layout.addRow(tr("Model Capacity:"), capacity_layout)

        # 模型元数据版本与更新入口：让用户一眼看出当前用的是哪一版表、何时更新的，
        # 而不是只有一个"下载了"的提示。版本信息来自 token_estimator 的 sidecar。
        meta_layout = QHBoxLayout()
        meta_layout.setContentsMargins(0, 0, 0, 0)
        self.lbl_model_meta = QLabel(tr("Not updated yet"))
        self.lbl_model_meta.setWordWrap(True)
        self.lbl_model_meta.setStyleSheet(
            f"color: {ThemeManager().color('text_muted')}; font-size: 11px;")
        meta_layout.addWidget(self.lbl_model_meta, stretch=1)
        meta_layout.addWidget(self.btn_refresh_models)
        layout.addRow(tr("Model Metadata:"), meta_layout)

        layout.addRow(QFrame(frameShape=QFrame.HLine, frameShadow=QFrame.Sunken))
        layout.addRow(tr("Main Model:"), model_layout)

        # 当前模型的能力矩阵（LiteLLM 元数据口径）：支持与不支持都写出来。
        self.lbl_model_caps = QLabel("")
        self.lbl_model_caps.setTextFormat(Qt.RichText)
        self.lbl_model_caps.setWordWrap(True)
        self.lbl_model_caps.setStyleSheet("font-size: 11px;")
        layout.addRow(tr("Capabilities:"), self.lbl_model_caps)

        # 图片输入能力：作用于**主模型**。现代主流模型大多已原生支持图片输入，
        # 默认 Auto 优先放行给主模型，只有明确标为 No 或实测拒收时才启用识图回退。
        self.combo_vision_mode = BaseComboBox()
        for label, value in ((tr("Auto (prefer main model)"), ""),
                             (tr("Supports images"), "yes"),
                             (tr("No image input"), "no")):
            self.combo_vision_mode.addItem(label, value)
        self.combo_vision_mode.setToolTip(tr(
            "Whether the MAIN model accepts image input.\n"
            "Modern mainstream models support images natively; Auto sends images directly "
            "unless declared 'No image input' or rejected by the provider.\n"
            "Pick 'Supports images' to force native image input on custom/new models."))
        layout.addRow(tr("Image Input:"), self.combo_vision_mode)

        # 通用生成参数（所有 provider 均可用；留空即跟随模型/provider 默认）。
        self.input_llm_temperature = QLineEdit()
        self.input_llm_temperature.setPlaceholderText(tr("Auto"))
        self.input_llm_temperature.setToolTip(tr(
            "Sampling temperature (0.0 - 2.0).\n"
            "Leave empty for the model/provider default."))
        self.input_llm_top_p = QLineEdit()
        self.input_llm_top_p.setPlaceholderText(tr("Auto"))
        self.input_llm_top_p.setToolTip(tr(
            "Nucleus sampling Top-P (0.0 - 1.0).\n"
            "Leave empty for the model/provider default."))
        gen_param_layout = QHBoxLayout()
        gen_param_layout.setContentsMargins(0, 0, 0, 0)
        gen_param_layout.addWidget(QLabel(tr("Temperature:")))
        gen_param_layout.addWidget(self.input_llm_temperature, stretch=1)
        gen_param_layout.addWidget(QLabel(tr("Top P:")))
        gen_param_layout.addWidget(self.input_llm_top_p, stretch=1)
        layout.addRow(tr("Generation Params:"), gen_param_layout)

        # 全局跨 Provider 媒体路由（紧跟生成参数下方）：
        # 左列选择服务商（或“跟随主模型服务商”），右列选择具体模型（或“跟随主模型”）。
        self._pending_media_models = {}
        media_tooltips = {
            "image_gen": tr(
                "Optional dedicated provider & model for AI image generation (e.g., gemini-nano-banana-3, "
                "imagen-4, dall-e-3). Choose 'Follow main model provider' / 'Follow main model' to inherit."),
            "video_gen": tr(
                "Optional dedicated provider & model for AI video generation (e.g., veo-3.0, "
                "gemini-omni-1.2-flash). Choose 'Follow main model provider' / 'Follow main model' to inherit."),
            "vision": tr(
                "Optional fallback provider & model used ONLY when the active main model cannot read "
                "images (e.g., a text-only model). Leave as 'Follow main model provider' / 'Follow main model' unless needed."),
        }
        row_labels = {
            "image_gen": tr("Image Generation:"),
            "video_gen": tr("Video Generation:"),
            "vision": tr("Vision Fallback:"),
        }
        for spec in _MEDIA_ROLE_SPECS:
            preset_combo = BaseComboBox()
            preset_combo.setToolTip(media_tooltips[spec["role"]])
            model_combo = BaseComboBox(popup_search=True, max_popup_height=320)
            model_combo.setToolTip(media_tooltips[spec["role"]])
            setattr(self, spec["preset_attr"], preset_combo)
            setattr(self, spec["model_attr"], model_combo)

            row_box = QHBoxLayout()
            row_box.setContentsMargins(0, 0, 0, 0)
            row_box.addWidget(preset_combo, stretch=1)
            row_box.addWidget(model_combo, stretch=1)
            layout.addRow(row_labels[spec["role"]], row_box)

        self.lbl_media_caps = QLabel("")
        self.lbl_media_caps.setTextFormat(Qt.RichText)
        self.lbl_media_caps.setWordWrap(True)
        self.lbl_media_caps.setStyleSheet("font-size: 11px;")
        self.lbl_media_caps.setVisible(False)
        layout.addRow("", self.lbl_media_caps)

        # Gemini 原生专属参数面板：仅当选中 Google Gemini 原生端点时显示。
        self.gemini_params_widget = QWidget()
        gemini_outer = QVBoxLayout(self.gemini_params_widget)
        gemini_outer.setContentsMargins(0, 6, 0, 0)
        gemini_outer.setSpacing(6)
        gemini_outer.addWidget(QFrame(frameShape=QFrame.HLine, frameShadow=QFrame.Sunken))

        self.lbl_gemini_params_title = QLabel(tr("Gemini Native Parameters"))
        self.lbl_gemini_params_title.setStyleSheet(
            f"color: {ThemeManager().color('accent')}; font-weight: {strong_weight_css()};")
        gemini_outer.addWidget(self.lbl_gemini_params_title)

        gemini_form = QFormLayout()
        gemini_form.setContentsMargins(0, 0, 0, 0)
        gemini_form.setLabelAlignment(Qt.AlignRight)

        self.combo_gemini_thinking_level = BaseComboBox()
        self._populate_option_combo(self.combo_gemini_thinking_level, THINKING_LEVEL_OPTIONS)
        self.combo_gemini_thinking_level.setToolTip(tr(
            "Reasoning depth for Gemini 3+ models (auto-mapped on Gemini 2.5)."))

        self.input_gemini_thinking_budget = QLineEdit()
        self.input_gemini_thinking_budget.setPlaceholderText(tr("Auto"))
        self.input_gemini_thinking_budget.setToolTip(tr(
            "Thinking token budget (>= 0; 0 disables thinking on Gemini 2.5).\n"
            "Leave empty for the model default."))

        self.combo_gemini_include_thoughts = BaseComboBox()
        self._populate_option_combo(self.combo_gemini_include_thoughts, INCLUDE_THOUGHTS_OPTIONS)
        self.combo_gemini_include_thoughts.setToolTip(tr(
            "Whether to include Gemini thought summaries in the thinking panel."))

        think_row = QHBoxLayout()
        think_row.setContentsMargins(0, 0, 0, 0)
        think_row.addWidget(QLabel(tr("Level:")))
        think_row.addWidget(self.combo_gemini_thinking_level, stretch=1)
        think_row.addWidget(QLabel(tr("Budget:")))
        think_row.addWidget(self.input_gemini_thinking_budget, stretch=1)
        think_row.addWidget(QLabel(tr("Thoughts:")))
        think_row.addWidget(self.combo_gemini_include_thoughts, stretch=1)
        gemini_form.addRow(tr("Thinking:"), think_row)

        self.input_gemini_top_k = QLineEdit()
        self.input_gemini_top_k.setPlaceholderText(tr("Auto"))
        self.input_gemini_top_k.setToolTip(tr(
            "Top-K candidate tokens sampled per step (positive integer).\n"
            "Leave empty for the model default."))

        self.combo_gemini_media_res = BaseComboBox()
        self._populate_option_combo(self.combo_gemini_media_res, MEDIA_RESOLUTION_OPTIONS)
        self.combo_gemini_media_res.setToolTip(tr(
            "Token resolution for image / video / PDF inputs sent to Gemini."))

        self.chk_gemini_google_search = QCheckBox(tr("Google Search Grounding"))
        self.chk_gemini_google_search.setToolTip(tr(
            "Enable native Google Search grounding in Gemini chat.\n"
            "Automatically bypassed if a model rejects mixing Search with local tools."))

        sample_row = QHBoxLayout()
        sample_row.setContentsMargins(0, 0, 0, 0)
        sample_row.addWidget(QLabel(tr("Top K:")))
        sample_row.addWidget(self.input_gemini_top_k, stretch=1)
        sample_row.addWidget(QLabel(tr("Media Res:")))
        sample_row.addWidget(self.combo_gemini_media_res, stretch=1)
        sample_row.addWidget(self.chk_gemini_google_search)
        gemini_form.addRow(tr("Sampling & Context:"), sample_row)

        self.combo_gemini_image_ratio = BaseComboBox()
        self._populate_option_combo(self.combo_gemini_image_ratio, IMAGE_ASPECT_RATIO_OPTIONS)
        self.combo_gemini_image_size = BaseComboBox()
        self._populate_option_combo(self.combo_gemini_image_size, IMAGE_SIZE_OPTIONS)

        img_row = QHBoxLayout()
        img_row.setContentsMargins(0, 0, 0, 0)
        img_row.addWidget(QLabel(tr("Aspect Ratio:")))
        img_row.addWidget(self.combo_gemini_image_ratio, stretch=1)
        img_row.addWidget(QLabel(tr("Image Size:")))
        img_row.addWidget(self.combo_gemini_image_size, stretch=1)
        gemini_form.addRow(tr("Image Defaults:"), img_row)

        self.combo_gemini_video_ratio = BaseComboBox()
        self._populate_option_combo(self.combo_gemini_video_ratio, VIDEO_ASPECT_RATIO_OPTIONS)
        self.combo_gemini_video_res = BaseComboBox()
        self._populate_option_combo(self.combo_gemini_video_res, VIDEO_RESOLUTION_OPTIONS)
        self.combo_gemini_video_dur = BaseComboBox()
        self._populate_option_combo(self.combo_gemini_video_dur, VIDEO_DURATION_OPTIONS)

        vid_row = QHBoxLayout()
        vid_row.setContentsMargins(0, 0, 0, 0)
        vid_row.addWidget(QLabel(tr("Aspect Ratio:")))
        vid_row.addWidget(self.combo_gemini_video_ratio, stretch=1)
        vid_row.addWidget(QLabel(tr("Resolution:")))
        vid_row.addWidget(self.combo_gemini_video_res, stretch=1)
        vid_row.addWidget(QLabel(tr("Duration:")))
        vid_row.addWidget(self.combo_gemini_video_dur, stretch=1)
        gemini_form.addRow(tr("Video Defaults:"), vid_row)

        gemini_outer.addLayout(gemini_form)
        self.gemini_params_widget.setVisible(False)
        layout.addRow(self.gemini_params_widget)

        # DeepSeek 原生专属参数面板：仅当选中 DeepSeek 官方端点时显示。
        self.deepseek_params_widget = QWidget()
        ds_outer = QVBoxLayout(self.deepseek_params_widget)
        ds_outer.setContentsMargins(0, 6, 0, 0)
        ds_outer.setSpacing(6)
        ds_outer.addWidget(QFrame(frameShape=QFrame.HLine, frameShadow=QFrame.Sunken))

        self.lbl_deepseek_params_title = QLabel(tr("DeepSeek Native Parameters"))
        self.lbl_deepseek_params_title.setStyleSheet(
            f"color: {ThemeManager().color('accent')}; font-weight: {strong_weight_css()};")
        ds_outer.addWidget(self.lbl_deepseek_params_title)

        ds_form = QFormLayout()
        ds_form.setContentsMargins(0, 0, 0, 0)
        ds_form.setLabelAlignment(Qt.AlignRight)

        self.combo_deepseek_thinking = BaseComboBox()
        self._populate_option_combo(self.combo_deepseek_thinking, DEEPSEEK_THINKING_OPTIONS)
        self.combo_deepseek_thinking.setToolTip(tr(
            "Toggle DeepSeek thinking mode (extra_body.thinking.type).\n"
            "Auto leaves control to the selected model (e.g. deepseek-reasoner vs deepseek-chat)."))

        self.combo_deepseek_reasoning_effort = BaseComboBox()
        self._populate_option_combo(
            self.combo_deepseek_reasoning_effort, DEEPSEEK_REASONING_EFFORT_OPTIONS
        )
        self.combo_deepseek_reasoning_effort.setToolTip(tr(
            "Reasoning effort level for DeepSeek thinking models (none / low / high / max).\n"
            "Use 'none' to disable thinking, 'high' for general research, 'max' for deepest reasoning."))

        self.combo_deepseek_include_thoughts = BaseComboBox()
        self._populate_option_combo(self.combo_deepseek_include_thoughts, INCLUDE_THOUGHTS_OPTIONS)
        self.combo_deepseek_include_thoughts.setToolTip(tr(
            "Whether to display DeepSeek reasoning_content in the thinking panel."))

        ds_think_row = QHBoxLayout()
        ds_think_row.setContentsMargins(0, 0, 0, 0)
        ds_think_row.addWidget(QLabel(tr("Mode:")))
        ds_think_row.addWidget(self.combo_deepseek_thinking, stretch=1)
        ds_think_row.addWidget(QLabel(tr("Effort:")))
        ds_think_row.addWidget(self.combo_deepseek_reasoning_effort, stretch=1)
        ds_think_row.addWidget(QLabel(tr("Thoughts:")))
        ds_think_row.addWidget(self.combo_deepseek_include_thoughts, stretch=1)
        ds_form.addRow(tr("Thinking:"), ds_think_row)

        self.input_deepseek_freq_penalty = QLineEdit()
        self.input_deepseek_freq_penalty.setPlaceholderText(tr("Auto"))
        self.input_deepseek_freq_penalty.setToolTip(tr(
            "Frequency penalty (-2.0 to 2.0). Positive values reduce repetition.\n"
            "Leave empty for the model default."))

        self.input_deepseek_pres_penalty = QLineEdit()
        self.input_deepseek_pres_penalty.setPlaceholderText(tr("Auto"))
        self.input_deepseek_pres_penalty.setToolTip(tr(
            "Presence penalty (-2.0 to 2.0). Positive values encourage introducing new topics.\n"
            "Leave empty for the model default."))

        self.combo_deepseek_response_format = BaseComboBox()
        self._populate_option_combo(self.combo_deepseek_response_format, DEEPSEEK_RESPONSE_FORMAT_OPTIONS)
        self.combo_deepseek_response_format.setToolTip(tr(
            "Output format for non-tool DeepSeek completions (Text or JSON Object)."))

        ds_pen_row = QHBoxLayout()
        ds_pen_row.setContentsMargins(0, 0, 0, 0)
        ds_pen_row.addWidget(QLabel(tr("Freq Penalty:")))
        ds_pen_row.addWidget(self.input_deepseek_freq_penalty, stretch=1)
        ds_pen_row.addWidget(QLabel(tr("Pres Penalty:")))
        ds_pen_row.addWidget(self.input_deepseek_pres_penalty, stretch=1)
        ds_pen_row.addWidget(QLabel(tr("Format:")))
        ds_pen_row.addWidget(self.combo_deepseek_response_format, stretch=1)
        ds_form.addRow(tr("Penalties & Output:"), ds_pen_row)

        self.chk_deepseek_web_search = QCheckBox(tr("DeepSeek Web Search & Fetch"))
        self.chk_deepseek_web_search.setToolTip(tr(
            "Prefer DeepSeek official Search & Fetch APIs (/v1/tools/search & /v1/tools/fetch)\n"
            "for web search and Markdown page fetching, with automatic local fallback."))

        self.combo_deepseek_ocr_mode = BaseComboBox()
        self._populate_option_combo(self.combo_deepseek_ocr_mode, DEEPSEEK_OCR_MODE_OPTIONS)
        self.combo_deepseek_ocr_mode.setToolTip(tr(
            "Use DeepSeek official OCR API (/v1/tools/ocr) for scanned PDFs or complex layouts.\n"
            "Text Recognition activates on scanned PDFs; Rich Layout parses tables & formulas page-by-page."))

        ds_tools_row = QHBoxLayout()
        ds_tools_row.setContentsMargins(0, 0, 0, 0)
        ds_tools_row.addWidget(self.chk_deepseek_web_search)
        ds_tools_row.addWidget(QLabel(tr("OCR:")))
        ds_tools_row.addWidget(self.combo_deepseek_ocr_mode, stretch=1)
        ds_form.addRow(tr("DeepSeek Tools:"), ds_tools_row)

        ds_outer.addLayout(ds_form)
        self.deepseek_params_widget.setVisible(False)
        layout.addRow(self.deepseek_params_widget)

        self.layout.addWidget(group)

        self.combo_llm_preset.currentIndexChanged.connect(self._on_llm_preset_changed)
        self.combo_llm_model.currentIndexChanged.connect(self._on_model_index_changed)
        self.input_llm_name.textChanged.connect(self._sync_llm_data_debounced)
        self.input_llm_url.textChanged.connect(self._sync_llm_data_debounced)
        self.input_llm_url.textChanged.connect(lambda _t: self._update_gemini_params_visibility())
        self.input_llm_key.textChanged.connect(self._sync_llm_data_debounced)
        self.input_llm_context_window.textChanged.connect(self._sync_llm_data_debounced)
        self.input_llm_context_window.textChanged.connect(lambda _t: self._refresh_model_capabilities())
        self.input_llm_max_output.textChanged.connect(self._sync_llm_data_debounced)
        self.input_llm_max_output.textChanged.connect(lambda _t: self._refresh_model_capabilities())

        self.input_llm_temperature.textChanged.connect(self._sync_llm_data_debounced)
        self.input_llm_top_p.textChanged.connect(self._sync_llm_data_debounced)
        self.combo_gemini_thinking_level.currentIndexChanged.connect(
            lambda _idx: self._sync_llm_data_debounced())
        self.input_gemini_thinking_budget.textChanged.connect(self._sync_llm_data_debounced)
        self.combo_gemini_include_thoughts.currentIndexChanged.connect(
            lambda _idx: self._sync_llm_data_debounced())
        self.input_gemini_top_k.textChanged.connect(self._sync_llm_data_debounced)
        self.combo_gemini_media_res.currentIndexChanged.connect(
            lambda _idx: self._sync_llm_data_debounced())
        self.chk_gemini_google_search.toggled.connect(
            lambda _checked: self._sync_llm_data_debounced())
        self.combo_gemini_image_ratio.currentIndexChanged.connect(
            lambda _idx: self._sync_llm_data_debounced())
        self.combo_gemini_image_size.currentIndexChanged.connect(
            lambda _idx: self._sync_llm_data_debounced())
        self.combo_gemini_video_ratio.currentIndexChanged.connect(
            lambda _idx: self._sync_llm_data_debounced())
        self.combo_gemini_video_res.currentIndexChanged.connect(
            lambda _idx: self._sync_llm_data_debounced())
        self.combo_gemini_video_dur.currentIndexChanged.connect(
            lambda _idx: self._sync_llm_data_debounced())
        self.combo_deepseek_thinking.currentIndexChanged.connect(
            lambda _idx: self._sync_llm_data_debounced())
        self.combo_deepseek_reasoning_effort.currentIndexChanged.connect(
            lambda _idx: self._sync_llm_data_debounced())
        self.combo_deepseek_include_thoughts.currentIndexChanged.connect(
            lambda _idx: self._sync_llm_data_debounced())
        self.input_deepseek_freq_penalty.textChanged.connect(self._sync_llm_data_debounced)
        self.input_deepseek_pres_penalty.textChanged.connect(self._sync_llm_data_debounced)
        self.combo_deepseek_response_format.currentIndexChanged.connect(
            lambda _idx: self._sync_llm_data_debounced())
        self.chk_deepseek_web_search.toggled.connect(
            lambda _checked: self._sync_llm_data_debounced())
        self.combo_deepseek_ocr_mode.currentIndexChanged.connect(
            lambda _idx: self._sync_llm_data_debounced())

        active_id = self.config.user_settings.get("active_llm_id", "openai")
        idx_to_select = next((i for i, c in enumerate(self.llm_configs) if c.get("id") == active_id), 0)
        self.combo_llm_preset.setCurrentIndex(idx_to_select)
        self._on_llm_preset_changed(idx_to_select)

        self.combo_vision_mode.currentIndexChanged.connect(
            lambda _idx: self._sync_llm_data_debounced())
        for spec in _MEDIA_ROLE_SPECS:
            preset_combo = getattr(self, spec["preset_attr"])
            model_combo = getattr(self, spec["model_attr"])
            preset_combo.currentIndexChanged.connect(
                lambda _idx, s=spec: self._on_media_preset_changed(s))
            model_combo.currentIndexChanged.connect(
                lambda _idx, s=spec: self._sync_media_model_choice(s))
        self._refresh_vision_ui()
        self._update_model_meta_label()

    # ---------- Preset switching ----------
    def _on_llm_preset_changed(self, index):
        if index < 0 or index >= len(self.llm_configs): return

        sync_timer = getattr(self, "_sync_timer", None)
        prev_idx = getattr(self, "_editing_llm_idx", None)
        if sync_timer is not None and sync_timer.isActive():
            sync_timer.stop()
            if (not getattr(self, "_is_loading", False)
                    and prev_idx is not None
                    and prev_idx != index
                    and 0 <= prev_idx < len(self.llm_configs)):
                self._sync_llm_data_execute(target_index=prev_idx)
        self._editing_llm_idx = index

        conf = self.llm_configs[index]

        self.input_llm_name.blockSignals(True)
        self.input_llm_url.blockSignals(True)
        self.input_llm_key.blockSignals(True)
        self.input_llm_context_window.blockSignals(True)
        self.input_llm_max_output.blockSignals(True)
        self.input_llm_temperature.blockSignals(True)
        self.input_llm_top_p.blockSignals(True)
        self.input_gemini_thinking_budget.blockSignals(True)
        self.input_gemini_top_k.blockSignals(True)
        self.chk_gemini_google_search.blockSignals(True)

        self.input_llm_name.setText(conf.get("name", ""))
        self.input_llm_url.setText(conf.get("base_url", ""))
        self.input_llm_key.setText(conf.get("api_key", ""))
        ctx_val = conf.get("context_window") or 0
        out_val = conf.get("max_output_tokens") or 0
        if (not ctx_val or not out_val) and conf.get("model_name"):
            from src.core.token_estimator import _static_context_window, litellm_max_output
            m_name = str(conf.get("model_name") or "").strip()
            if not ctx_val:
                ctx_val = _static_context_window(m_name)
            if not out_val:
                out_val = litellm_max_output(m_name)
        self.input_llm_context_window.setText(str(ctx_val) if ctx_val else "")
        self.input_llm_max_output.setText(str(out_val) if out_val else "")

        is_gemini = self._is_current_llm_gemini(conf)
        is_deepseek = self._is_current_llm_deepseek(conf)
        gen_params = sanitize_generation_params(
            conf.get("generation_params"),
            include_gemini=True,
            include_deepseek=True,
        )
        temp_val = gen_params.get("temperature")
        top_p_val = gen_params.get("top_p")
        self.input_llm_temperature.setText("" if temp_val is None else str(temp_val))
        self.input_llm_top_p.setText("" if top_p_val is None else str(top_p_val))

        budget_val = gen_params.get("thinking_budget")
        top_k_val = gen_params.get("top_k")
        self.input_gemini_thinking_budget.setText("" if budget_val is None else str(budget_val))
        self.input_gemini_top_k.setText("" if top_k_val is None else str(top_k_val))
        self.chk_gemini_google_search.setChecked(bool(gen_params.get("google_search_grounding", False)))

        freq_val = gen_params.get("frequency_penalty")
        pres_val = gen_params.get("presence_penalty")
        self.input_deepseek_freq_penalty.blockSignals(True)
        self.input_deepseek_pres_penalty.blockSignals(True)
        self.chk_deepseek_web_search.blockSignals(True)
        self.input_deepseek_freq_penalty.setText("" if freq_val is None else str(freq_val))
        self.input_deepseek_pres_penalty.setText("" if pres_val is None else str(pres_val))
        self.chk_deepseek_web_search.setChecked(bool(gen_params.get("deepseek_web_search", False)))

        self.input_llm_name.blockSignals(False)
        self.input_llm_url.blockSignals(False)
        self.input_llm_key.blockSignals(False)
        self.input_llm_context_window.blockSignals(False)
        self.input_llm_max_output.blockSignals(False)
        self.input_llm_temperature.blockSignals(False)
        self.input_llm_top_p.blockSignals(False)
        self.input_gemini_thinking_budget.blockSignals(False)
        self.input_gemini_top_k.blockSignals(False)
        self.chk_gemini_google_search.blockSignals(False)
        self.input_deepseek_freq_penalty.blockSignals(False)
        self.input_deepseek_pres_penalty.blockSignals(False)
        self.chk_deepseek_web_search.blockSignals(False)

        self._set_combo_data(self.combo_gemini_thinking_level, gen_params.get("thinking_level") or "medium")
        self._set_combo_data(self.combo_gemini_include_thoughts, gen_params.get("include_thoughts"))
        self._set_combo_data(self.combo_gemini_media_res, gen_params.get("media_resolution"))
        self._set_combo_data(self.combo_gemini_image_ratio, gen_params.get("image_aspect_ratio"))
        self._set_combo_data(self.combo_gemini_image_size, gen_params.get("image_size"))
        self._set_combo_data(self.combo_gemini_video_ratio, gen_params.get("video_aspect_ratio"))
        self._set_combo_data(self.combo_gemini_video_res, gen_params.get("video_resolution"))
        self._set_combo_data(self.combo_gemini_video_dur, gen_params.get("video_duration"))

        self._set_combo_data(self.combo_deepseek_thinking, gen_params.get("deepseek_thinking"))
        self._set_combo_data(
            self.combo_deepseek_reasoning_effort, gen_params.get("deepseek_reasoning_effort")
        )
        self._set_combo_data(self.combo_deepseek_include_thoughts, gen_params.get("deepseek_include_thoughts"))
        self._set_combo_data(self.combo_deepseek_response_format, gen_params.get("deepseek_response_format"))
        self._set_combo_data(self.combo_deepseek_ocr_mode, gen_params.get("deepseek_ocr_mode"))

        self.gemini_params_widget.setVisible(is_gemini)
        self.deepseek_params_widget.setVisible(is_deepseek)

        self.combo_vision_mode.blockSignals(True)
        mode_idx = self.combo_vision_mode.findData(str(conf.get("vision_mode") or ""))
        self.combo_vision_mode.setCurrentIndex(mode_idx if mode_idx >= 0 else 0)
        self.combo_vision_mode.blockSignals(False)

        default_ids = ["openai", "deepseek", "gemini", "nvidia", "qwen", "zhipu", "siliconflow", "mimo",
                       "lmstudio", "ollma", "minimax"]
        self.btn_del_llm.setEnabled(conf.get("id") not in default_ids)

        is_minimax = conf.get("id") == "minimax"
        tm = ThemeManager()

        if is_minimax:
            self.btn_fetch_models.setText(tr(" Refresh"))
            self.btn_fetch_models.setIcon(tm.icon("refresh", "bg_main"))
            self.btn_fetch_models.setToolTip(tr(
                "Model retrieval is currently unsupported by the MiniMax provider. "
                "Click to restore predefined models."))
        else:
            self.btn_fetch_models.setText(tr(" Fetch"))
            self.btn_fetch_models.setIcon(tm.icon("api", "bg_main"))
            self.btn_fetch_models.setToolTip("")

        hide_url_providers = ["gemini", "zhipu", "qwen", "minimax", "deepseek", "openai", "mimo"]
        is_native = conf.get("id") in hide_url_providers

        form_layout = self.input_llm_url.parentWidget().layout()
        if form_layout:
            label = form_layout.labelForField(self.input_llm_url)
            if label:
                label.setVisible(not is_native)
        self.input_llm_url.setVisible(not is_native)

        self._refresh_model_combo(conf)
        if hasattr(self, "combo_image_gen_preset"):
            self._refresh_media_presets()

    # ---------- Data sync ----------
    def _refresh_litellm_models(self):
        """手动拉取 LiteLLM 官方模型表，解决本地备份滞后。"""
        from src.core.token_estimator import refresh_litellm_model_map

        result = {}
        self.btn_refresh_models.setEnabled(False)
        self.btn_refresh_models.setText(tr("Refreshing..."))

        def worker():
            result["count"] = refresh_litellm_model_map(timeout=25)

        thread = threading.Thread(target=worker, daemon=True,
                                  name="litellm-model-refresh")
        thread.start()

        def poll():
            if thread.is_alive():
                QTimer.singleShot(200, poll)
                return
            self.btn_refresh_models.setEnabled(True)
            self.btn_refresh_models.setText(tr("Update"))
            count = int(result.get("count") or 0)
            if count > 0:
                ToastManager().show(
                    tr("LiteLLM model metadata refreshed: {n} entries").format(n=count),
                    "success")
            else:
                ToastManager().show(
                    tr("Could not refresh LiteLLM model metadata; using the local backup."),
                    "warning")
            self._update_model_meta_label()
            self._refresh_model_capabilities()
            self._refresh_media_caps_summary()
            if count > 0 and hasattr(self, "_autofill_model_limits_from_litellm"):
                cur_m = self._current_real_model_name()
                if cur_m and (not self.input_llm_context_window.text().strip()
                              or not self.input_llm_max_output.text().strip()):
                    self._autofill_model_limits_from_litellm(cur_m)

        QTimer.singleShot(200, poll)

    def _update_model_meta_label(self):
        """刷新模型表版本行；时间、条目数与摘要都读同一个 sidecar。"""
        from src.core.token_estimator import read_model_map_meta

        meta = read_model_map_meta()
        if not meta:
            self.lbl_model_meta.setText(tr("Not updated yet"))
            return

        raw = str(meta.get("fetched_at") or "")
        moment = None
        try:
            moment = datetime.datetime.fromisoformat(raw.replace("Z", "+00:00")).astimezone()
            when = moment.strftime("%Y-%m-%d %H:%M")
        except ValueError:
            when = tr("unknown")

        count = int(meta.get("entry_count") or 0)
        version = str(meta.get("digest") or "-")[:12]
        if moment is not None and (time.time() - moment.timestamp()) >= 7 * 86400:
            text = tr("Last updated {when} · {n} models · v{version} (stale)").format(
                when=when, n=count, version=version)
        else:
            text = tr("Updated {when} · {n} models · v{version}").format(
                when=when, n=count, version=version)
        self.lbl_model_meta.setText(text)

    def _detect_model_limits(self):
        """一次探测同时回填上下文窗口与最大输出，provider 优先、LiteLLM 兜底。"""
        url = self.input_llm_url.text().strip()
        # 查窗口要用**模型名**：provider 的 /models 与 LiteLLM 元数据都按模型名索引。
        # 原先取的是 Provider Name（配置备注名），两个来源必然都查不到，于是"备注名
        # ≠ 模型名"的条目永远弹"未暴露"，litellm 还会抱怨模型名未知。
        name = self._current_real_model_name()
        key = self.input_llm_key.text().strip()
        if not url or not name:
            ToastManager().show(
                tr("Provider URL and model name are required for detection."),
                "warning")
            return

        from src.core.model_capabilities import (probe_provider_limits,
                                                 record_context_window,
                                                 record_max_output_tokens)

        result = {}
        self.btn_detect_context.setEnabled(False)
        self.btn_detect_context.setText(tr("Detecting..."))

        def worker():
            limits = probe_provider_limits(url, name, key) or {}
            context = int(limits.get("context_window") or 0)
            output = int(limits.get("max_output_tokens") or 0)
            context_source = "provider-metadata" if context else ""
            output_source = "provider-metadata" if output else ""
            if not context:
                from src.core.token_estimator import _static_context_window
                context = _static_context_window(name)
                context_source = "litellm-metadata" if context else ""
            if not output:
                from src.core.token_estimator import litellm_max_output
                output = litellm_max_output(name)
                output_source = "litellm-metadata" if output else ""
            result.update(context=context, output=output,
                          context_source=context_source,
                          output_source=output_source)

        thread = threading.Thread(target=worker, daemon=True,
                                  name="model-limit-probe")
        thread.start()

        def poll():
            if thread.is_alive():
                QTimer.singleShot(150, poll)
                return
            self.btn_detect_context.setEnabled(True)
            self.btn_detect_context.setText(tr("Detect"))
            # 探测期间用户可能换了 provider 或模型：只在字段未变时回填。
            if (self.input_llm_url.text().strip() != url
                    or self._current_real_model_name() != name):
                return
            context = int(result.get("context") or 0)
            output = int(result.get("output") or 0)
            if context > 0:
                self.input_llm_context_window.setText(str(context))
                record_context_window(
                    url, name, context,
                    source=result.get("context_source") or "provider-metadata")
            if output > 0:
                self.input_llm_max_output.setText(str(output))
                record_max_output_tokens(
                    url, name, output,
                    source=result.get("output_source") or "provider-metadata")
            if context and output:
                ToastManager().show(
                    tr("Detected: context {ctx} tokens · max output {out} tokens").format(
                        ctx=context, out=output), "success")
            elif context:
                ToastManager().show(
                    tr("Detected context window: {n} tokens · max output unknown").format(
                        n=context), "success")
            elif output:
                ToastManager().show(
                    tr("Detected max output: {n} tokens · context window unknown").format(
                        n=output), "success")
            else:
                ToastManager().show(
                    tr("Neither the provider nor LiteLLM exposes limits for this "
                       "model. Fill them manually."), "warning")

        QTimer.singleShot(150, poll)

    def _sync_llm_data_debounced(self):
        self._sync_timer.start()

    def _sync_llm_data_execute(self, target_index=None):
        if self._is_updating_model_ui: return
        idx = self.combo_llm_preset.currentIndex() if target_index is None else int(target_index)
        if idx < 0 or idx >= len(self.llm_configs): return

        conf = self.llm_configs[idx]
        conf["name"] = self.input_llm_name.text().strip()
        conf["base_url"] = self.input_llm_url.text().strip()
        conf["api_key"] = self.input_llm_key.text().strip()

        curr_text = self.combo_llm_model.currentText().strip()
        curr_real = self._extract_real_model_name(curr_text)
        conf["model_name"] = curr_real

        if "models_config" not in conf:
            conf["models_config"] = {}

        # 自定义参数编辑器已移除：不再写 models_config / provider_params。
        # 既有配置保持原样（不删除、不覆盖），避免"删了界面顺带清掉用户数据"。
        mode = "inherit"
        existing_model_conf = (conf.get("models_config") or {}).get(curr_real)
        if isinstance(existing_model_conf, dict):
            mode = str(existing_model_conf.get("mode") or "inherit")

        # 容量声明：留空即删除该键（配置里不留 "" / 0 这类含混值，自动推断看键是否存在）
        context_window = parse_optional_positive_int(self.input_llm_context_window.text())
        max_output = parse_optional_positive_int(self.input_llm_max_output.text())
        for key, value in (("context_window", context_window), ("max_output_tokens", max_output)):
            if value:
                conf[key] = value
            else:
                conf.pop(key, None)

        # 图片输入声明：空 = Auto（删除键，运行时按实测/litellm 判定）。
        vision_mode = str(self.combo_vision_mode.currentData() or "").strip()
        if vision_mode:
            conf["vision_mode"] = vision_mode
        else:
            conf.pop("vision_mode", None)

        # 通用 + Gemini / DeepSeek 原生生成参数：非空键保留，全空则删除 generation_params。
        is_gemini = self._is_current_llm_gemini(conf)
        is_deepseek = self._is_current_llm_deepseek(conf)
        raw_gen = {
            "temperature": self.input_llm_temperature.text(),
            "top_p": self.input_llm_top_p.text(),
            "thinking_level": self.combo_gemini_thinking_level.currentData(),
            "thinking_budget": self.input_gemini_thinking_budget.text(),
            "include_thoughts": self.combo_gemini_include_thoughts.currentData(),
            "top_k": self.input_gemini_top_k.text(),
            "media_resolution": self.combo_gemini_media_res.currentData(),
            "google_search_grounding": self.chk_gemini_google_search.isChecked(),
            "image_aspect_ratio": self.combo_gemini_image_ratio.currentData(),
            "image_size": self.combo_gemini_image_size.currentData(),
            "video_aspect_ratio": self.combo_gemini_video_ratio.currentData(),
            "video_resolution": self.combo_gemini_video_res.currentData(),
            "video_duration": self.combo_gemini_video_dur.currentData(),
            "deepseek_thinking": self.combo_deepseek_thinking.currentData(),
            "deepseek_reasoning_effort": self.combo_deepseek_reasoning_effort.currentData(),
            "deepseek_include_thoughts": self.combo_deepseek_include_thoughts.currentData(),
            "frequency_penalty": self.input_deepseek_freq_penalty.text(),
            "presence_penalty": self.input_deepseek_pres_penalty.text(),
            "deepseek_response_format": self.combo_deepseek_response_format.currentData(),
            "deepseek_web_search": self.chk_deepseek_web_search.isChecked(),
            "deepseek_ocr_mode": self.combo_deepseek_ocr_mode.currentData(),
        }
        sanitized_gen = sanitize_generation_params(
            raw_gen,
            include_gemini=is_gemini,
            include_deepseek=is_deepseek,
        )
        if sanitized_gen:
            conf["generation_params"] = sanitized_gen
        else:
            conf.pop("generation_params", None)

        self.combo_llm_preset.blockSignals(True)
        self.combo_llm_preset.setItemText(idx, conf["name"])
        self.combo_llm_preset.blockSignals(False)
        self._update_current_model_marker(curr_real, mode)
        self._refresh_media_presets()

    # ---------- Multimodal / Image Gen / Video Gen ----------
    def _seed_pending_media_models(self):
        """从已保存设置初始化各角色按 provider（含 "" = 跟随主模型服务商）记忆的模型名。"""
        pending = {}
        settings = getattr(self.config, "user_settings", None) or {}
        for spec in _MEDIA_ROLE_SPECS:
            follow_val = str(settings.get(spec["model_prefix"]) or "").strip()
            if follow_val:
                pending[(spec["model_prefix"], "")] = follow_val
            prefix = f"{spec['model_prefix']}_"
            for key, val in settings.items():
                if isinstance(key, str) and key.startswith(prefix):
                    pid = key[len(prefix):]
                    clean = str(val or "").strip()
                    if pid and clean:
                        pending[(spec["model_prefix"], pid)] = clean
        self._pending_media_models = pending

    def _provider_conf_by_id(self, pid: str):
        pid = str(pid or "").strip()
        if not pid:
            return None
        return next((c for c in self.llm_configs if str(c.get("id") or "") == pid), None)

    def _populate_media_preset_combo(self, spec: dict, selected_pid: str):
        preset_combo = getattr(self, spec["preset_attr"])
        preset_combo.blockSignals(True)
        preset_combo.clear()
        preset_combo.addItem(tr(spec["follow_label"]), "")
        for conf in self.llm_configs:
            preset_combo.addItem(
                conf.get("name", tr("Unnamed Provider")), str(conf.get("id") or ""))
        idx = preset_combo.findData(str(selected_pid or "").strip())
        preset_combo.setCurrentIndex(idx if idx >= 0 else 0)
        preset_combo.blockSignals(False)

    def _refresh_media_models(self, spec: dict):
        """按所选服务商（为空时跟随主模型服务商）回填右侧模型下拉，首项恒为「跟随主模型」。"""
        preset_combo = getattr(self, spec["preset_attr"])
        model_combo = getattr(self, spec["model_attr"])
        pid = str(preset_combo.currentData() or "").strip()
        effective_pid = pid or self._get_active_llm_id()
        conf = self._provider_conf_by_id(effective_pid)

        self._is_updating_vision_ui = True
        model_combo.blockSignals(True)
        model_combo.clear()
        model_combo.setEnabled(True)
        model_combo.addItem(tr(spec["follow_model_label"]), "")

        models = []
        if conf is not None:
            models = [str(m).strip() for m in (conf.get("fetched_models") or []) if str(m).strip()]
            for m in (conf.get("models_config") or {}):
                clean_m = str(m).strip()
                if clean_m and clean_m not in models:
                    models.append(clean_m)
            current = str(conf.get("model_name") or "").strip()
            if current and current not in models:
                models.insert(0, current)

        pending = getattr(self, "_pending_media_models", None) or {}
        pending_key = (spec["model_prefix"], pid)
        if pending_key in pending:
            chosen = str(pending[pending_key] or "").strip()
        elif pid:
            chosen = str(self.config.user_settings.get(f"{spec['model_prefix']}_{pid}") or "").strip()
        else:
            chosen = str(self.config.user_settings.get(spec["model_prefix"]) or "").strip()

        if chosen and chosen not in models:
            models.insert(0, chosen)
        for m in models:
            model_combo.addItem(m, m)

        idx = model_combo.findData(chosen) if chosen else 0
        model_combo.setCurrentIndex(idx if idx >= 0 else 0)
        model_combo.blockSignals(False)
        self._is_updating_vision_ui = False

    def _refresh_media_caps_summary(self):
        """为图像生成 / 视频生成 / 识图回退三个槽位给出紧凑的能力校验提示（含跟随主模型状态）。"""
        label = getattr(self, "lbl_media_caps", None)
        if label is None:
            return
        try:
            from src.core.token_estimator import media_capabilities
        except Exception:
            label.setText("")
            label.setVisible(False)
            return

        tm = ThemeManager()
        muted = tm.color("text_muted")
        warn = tm.color("warning")
        lines = []
        active_pid = self._get_active_llm_id()
        main_model = self._current_real_model_name()
        if not main_model and active_pid:
            active_conf = self._provider_conf_by_id(active_pid)
            main_model = str((active_conf or {}).get("model_name") or "").strip()

        role_meta = {
            "image_gen": (
                tr("Image Gen"),
                "image_output",
                tr("supports image output"),
                tr("does not support image output"),
            ),
            "video_gen": (
                tr("Video Gen"),
                "video_output",
                tr("supports video output"),
                tr("does not support video output"),
            ),
            "vision": (
                tr("Vision Fallback"),
                "image_input",
                tr("supports image input"),
                tr("does not support image input"),
            ),
        }

        follow_tag = tr("Follow main model")
        unknown_text = tr("unknown capability")

        for spec in _MEDIA_ROLE_SPECS:
            preset_combo = getattr(self, spec["preset_attr"], None)
            model_combo = getattr(self, spec["model_attr"], None)
            if preset_combo is None or model_combo is None:
                continue
            role = spec["role"]
            meta = role_meta.get(role)
            if not meta:
                continue
            title_raw, cap_key, ok_text, bad_text = meta
            title = _html.escape(title_raw)

            pid = str(preset_combo.currentData() or "").strip()
            model = str(model_combo.currentData() or "").strip()
            following_main = False
            if not model:
                if pid and pid != active_pid:
                    conf = self._provider_conf_by_id(pid)
                    model = str((conf or {}).get("model_name") or "").strip()
                else:
                    following_main = True
                    model = main_model

            if not model:
                lines.append(
                    f"<span style='color:{muted}'>{title}: "
                    f"{_html.escape(follow_tag)}</span>"
                )
                continue

            safe_model = _html.escape(model)
            caps = media_capabilities(model)
            if caps is None:
                status_text = unknown_text
                color = muted
            elif caps.get(cap_key):
                status_text = ok_text
                color = muted
            else:
                status_text = bad_text
                color = warn

            detail = f"{follow_tag} · {status_text}" if following_main else status_text
            lines.append(
                f"<span style='color:{color}'>{title}: {safe_model} "
                f"({_html.escape(detail)})</span>"
            )

        if lines:
            label.setText("<br>".join(lines))
            label.setVisible(True)
        else:
            label.setText("")
            label.setVisible(False)

    def _refresh_vision_ui(self):
        """按 settings 回填多模态 / 生图 / 生视频 provider 与模型选择器（用于初始加载、还原、导入）。"""
        self._is_updating_vision_ui = True
        self._seed_pending_media_models()
        settings = getattr(self.config, "user_settings", None) or {}
        for spec in _MEDIA_ROLE_SPECS:
            vid = str(settings.get(spec["id_key"]) or "").strip()
            self._populate_media_preset_combo(spec, vid)
            self._refresh_media_models(spec)
        self._is_updating_vision_ui = False
        self._refresh_media_caps_summary()

    def _refresh_media_presets(self):
        """provider 增删改名后重建三个媒体选择器；保留当前 UI 选择（不写 user_settings）。"""
        self._is_updating_vision_ui = True
        for spec in _MEDIA_ROLE_SPECS:
            preset_combo = getattr(self, spec["preset_attr"], None)
            if preset_combo is None:
                continue
            chosen = str(preset_combo.currentData() or "").strip()
            self._populate_media_preset_combo(spec, chosen)
            self._refresh_media_models(spec)
        self._is_updating_vision_ui = False
        self._refresh_media_caps_summary()

    def _refresh_vision_presets(self):
        """兼容入口：重建全部媒体回退选择器。"""
        self._refresh_media_presets()

    def _on_media_preset_changed(self, spec: dict, _index=None):
        if getattr(self, "_is_updating_vision_ui", False):
            return
        self._refresh_media_models(spec)
        self._sync_media_model_choice(spec)
        self._refresh_media_caps_summary()

    def _sync_media_model_choice(self, spec: dict, _index=None):
        if getattr(self, "_is_updating_vision_ui", False):
            return
        preset_combo = getattr(self, spec["preset_attr"])
        model_combo = getattr(self, spec["model_attr"])
        pid = str(preset_combo.currentData() or "").strip()
        model = str(model_combo.currentData() or "").strip()
        if not hasattr(self, "_pending_media_models"):
            self._pending_media_models = {}
        self._pending_media_models[(spec["model_prefix"], pid)] = model
        self._refresh_media_caps_summary()

    def _collect_media_settings(self) -> dict:
        """收集设置页当前的媒体路由配置（仅在保存时写入 user_settings）。"""
        out = {}
        valid_pids = {str(c.get("id") or "").strip() for c in self.llm_configs}
        pending = getattr(self, "_pending_media_models", None) or {}
        for (prefix, pid), model in pending.items():
            if pid and pid in valid_pids:
                out[f"{prefix}_{pid}"] = str(model or "").strip()
        for spec in _MEDIA_ROLE_SPECS:
            preset_combo = getattr(self, spec["preset_attr"], None)
            model_combo = getattr(self, spec["model_attr"], None)
            if preset_combo is None or model_combo is None:
                continue
            pid = str(preset_combo.currentData() or "").strip()
            model = str(model_combo.currentData() or "").strip()
            out[spec["id_key"]] = pid
            if pid and pid in valid_pids:
                out[f"{spec['model_prefix']}_{pid}"] = model
                out[spec["model_prefix"]] = ""
            else:
                out[spec["model_prefix"]] = model
        return out

    # ---------- Provider CRUD ----------
    def _add_llm_provider(self):
        new_id = f"custom_{int(time.time())}"
        new_conf = {
            "id": new_id,
            "name": tr("New Provider"),
            "base_url": "https://",
            "model_name": "",
            "api_key": "",
            "models_config": {}
        }
        self.llm_configs.append(new_conf)
        self.combo_llm_preset.addItem(new_conf["name"])
        self.combo_llm_preset.setCurrentIndex(len(self.llm_configs) - 1)
        self._refresh_media_presets()

    def _del_llm_provider(self):
        idx = self.combo_llm_preset.currentIndex()
        if idx < 0: return
        conf = self.llm_configs[idx]
        default_ids = ["openai", "deepseek", "gemini", "nvidia", "qwen", "zhipu", "siliconflow", "mimo",
                       "lmstudio", "local"]
        if conf.get("id") in default_ids:
            StandardDialog(
                self.widget,
                tr("Warning"),
                tr("Built-in default providers cannot be deleted.")
            ).exec()
            return

        del self.llm_configs[idx]
        self.combo_llm_preset.removeItem(idx)
        self._refresh_media_presets()

    def _get_active_llm_id(self):
        idx = self.combo_llm_preset.currentIndex()
        if 0 <= idx < len(self.llm_configs):
            return self.llm_configs[idx].get("id", "")
        return ""

    # ---------- Markers ----------
    def _extract_real_model_name(self, display_text):
        for suffix in [" [Custom]", " [Closed]"]:
            if display_text.endswith(suffix):
                return display_text[:-len(suffix)]
        return display_text

    def _current_real_model_name(self):
        """当前选中的**真实模型名**（剥掉下拉框里的 ``[Custom]`` / ``[Closed]`` 标记）。

        探测上下文窗口、写回 ``model_name`` 都必须用它，因为 provider 的 ``/models``
        与 LiteLLM 元数据都按模型名索引；``Provider Name`` 只是这条配置的备注名。
        """
        return self._extract_real_model_name(self.combo_llm_model.currentText().strip())

    def _refresh_model_capabilities(self):
        """按当前模型刷新主模型下方的容量（最大上下文/输入、最大输出）与媒体能力行。"""
        label = getattr(self, "lbl_model_caps", None)
        if label is None:
            return
        from src.core.token_estimator import _static_context_window, litellm_max_output
        from src.ui.components.model_selector import capability_summary_html, format_context_size

        model = self._current_real_model_name()
        if not model:
            label.setText("")
            return

        ctx = parse_optional_positive_int(
            self.input_llm_context_window.text() if hasattr(self, "input_llm_context_window") else ""
        )
        if ctx <= 0:
            ctx = _static_context_window(model)

        max_out = parse_optional_positive_int(
            self.input_llm_max_output.text() if hasattr(self, "input_llm_max_output") else ""
        )
        if max_out <= 0:
            max_out = litellm_max_output(model)

        tm = ThemeManager()
        muted = tm.color("text_muted")
        text_main = tm.color("text_main")
        weight = strong_weight_css()

        def _fmt_limit(val: int) -> str:
            if val <= 0:
                return f"<span style='color:{muted};'>{_html.escape(tr('Unknown'))}</span>"
            short = format_context_size(val)
            return (
                f"<span style='color:{text_main}; font-weight:{weight};'>{_html.escape(short)}</span>"
                f" <span style='color:{muted};'>({val:,} tokens)</span>"
            )

        ctx_lbl = tr("Max Context (Input):")
        out_lbl = tr("Max Output:")
        ctx_sep = "" if ctx_lbl.endswith("：") else " "
        out_sep = "" if out_lbl.endswith("：") else " "
        limits_line = (
            f"<span style='color:{muted};'>{_html.escape(ctx_lbl)}</span>{ctx_sep}{_fmt_limit(ctx)}"
            f" <span style='color:{muted};'>·</span> "
            f"<span style='color:{muted};'>{_html.escape(out_lbl)}</span>{out_sep}{_fmt_limit(max_out)}"
        )
        caps_html = capability_summary_html(model)
        label.setText(f"{limits_line}<br>{caps_html}")
        if hasattr(self, "lbl_media_caps"):
            self._refresh_media_caps_summary()

    def _update_current_model_marker(self, real_name, mode):
        self.combo_llm_model.blockSignals(True)
        tm = ThemeManager()

        if mode == "custom":
            marker = " [Custom]"
            icon = tm.icon("settings", "warning")
        elif mode == "closed":
            marker = " [Closed]"
            icon = tm.icon("cancel", "danger")
        else:
            marker = ""
            icon = tm.icon("api", "text_muted")

        new_text = f"{real_name}{marker}"
        idx = self.combo_llm_model.currentIndex()

        if idx >= 0 and self._extract_real_model_name(self.combo_llm_model.itemText(idx)) == real_name:
            self.combo_llm_model.setItemText(idx, new_text)
            self.combo_llm_model.setItemIcon(idx, icon)  # 实时更新图标
        elif self.combo_llm_model.currentText() != new_text:
            self.combo_llm_model.setCurrentText(new_text)
            current_idx = self.combo_llm_model.findText(new_text)
            if current_idx >= 0:
                self.combo_llm_model.setItemIcon(current_idx, icon)

        self.combo_llm_model.blockSignals(False)
