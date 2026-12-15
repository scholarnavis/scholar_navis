import logging
from typing import Dict, Optional

from PySide6.QtWidgets import QWidget, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout
from PySide6.QtCore import Signal, Qt
from src.core.config_manager import ConfigManager
from src.core.i18n import tr
from src.core.token_estimator import litellm_context_window, media_capabilities
from src.ui.components.combo import BaseComboBox

logger = logging.getLogger(__name__)

#: 能力行的展示顺序与文案（与 LiteLLM 窗口、设置页共用同一套口径）。
CAPABILITY_LABELS = (
    ("image_input", "Image input"),
    ("image_output", "Image output"),
    ("video_input", "Video input"),
    ("video_output", "Video output"),
    ("audio_input", "Audio input"),
    ("audio_output", "Audio output"),
)

#: 运行时支持回退/专用模型接手的能力键（识图、生图、生视频）。
_DELEGATED_MEDIA_KEYS = ("image_input", "image_output", "video_output")


def capability_summary_html(
    model_name: str,
    fallback_label: str = "",
    fallback_labels: Optional[Dict[str, str]] = None,
) -> str:
    """把模型的媒体能力渲染成两行：输入一行、输出一行。

    ``fallback_labels``（按能力键映射接手模型）或 ``fallback_label`` 非空时，
    先查对应接手模型的 LiteLLM 能力：确实支持的能力直接显示“由 X 负责”，
    接手模型也不支持的项只显示“不支持”（不再把主模型与回退模型都不支持的
    能力错误地写成“由 X 负责”）。设置页留空，只陈述当前模型自身能力。

    LiteLLM 表里查不到该模型时返回“未知”，不写成“不支持”：切换到一个新模型时
    用户必须能看出“这是没数据”而不是“这模型什么都不能做”。
    """
    caps = media_capabilities(model_name)
    if caps is None:
        return tr("Unknown (LiteLLM has no entry for this model)")

    muted = "#8a8a8a"
    try:
        from src.core.theme_manager import ThemeManager
        muted = ThemeManager().color("text_muted")
    except Exception:      # noqa: BLE001 - 主题不可用不影响文案
        pass

    fb_caps_cache: Dict[str, Optional[Dict[str, bool]]] = {}

    def _fb_for(key: str) -> str:
        if fallback_labels is not None:
            return str(fallback_labels.get(key) or "").strip()
        if fallback_label and key in _DELEGATED_MEDIA_KEYS:
            return str(fallback_label).strip()
        return ""

    def _caps_for(fb_model: str) -> Optional[Dict[str, bool]]:
        if fb_model not in fb_caps_cache:
            fb_caps_cache[fb_model] = media_capabilities(fb_model)
        return fb_caps_cache[fb_model]

    def render(suffix: str) -> str:
        cells = []
        for key, label in CAPABILITY_LABELS:
            if not key.endswith(suffix):
                continue
            name = tr(label)
            if caps.get(key):
                cells.append(f"{name} {tr('Supported')}")
                continue
            fb = _fb_for(key)
            if fb and fb != model_name:
                fb_caps = _caps_for(fb)
                if fb_caps is not None and fb_caps.get(key):
                    cells.append(f"{name} {tr('Handled by {model}').format(model=fb)}")
                    continue
                if fb_caps is None:
                    text = (f"{name} {tr('Not supported')} "
                            f"({tr('fallback: {model}').format(model=fb)})")
                    cells.append(f"<span style='color:{muted}'>{text}</span>")
                    continue
            text = f"{name} {tr('Not supported')}"
            cells.append(f"<span style='color:{muted}'>{text}</span>")
        title = tr("Input:") if suffix == "_input" else tr("Output:")
        return f"{title} " + " · ".join(cells)

    return render("_input") + "<br>" + render("_output")


def format_context_size(tokens: int) -> str:
    """上下文 token 数的自动进制：512 / 128K / 1M / 10M。"""
    try:
        n = int(tokens or 0)
    except (TypeError, ValueError):
        return ""
    if n <= 0:
        return ""
    if n >= 1_000_000_000:
        return f"{n / 1_000_000_000:.1f}B".replace(".0B", "B")
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M".replace(".0M", "M")
    if n >= 1_000:
        value = n / 1_000
        return (f"{value:.0f}K" if value >= 100
                else f"{value:.1f}K".replace(".0K", "K"))
    return str(n)


class ModelSelectorWidget(QWidget):
    sig_model_changed = Signal()

    def __init__(self, parent=None, label_text="Main Model:", config_key="active_llm_id", model_key="model_name"):
        super().__init__(parent)
        self.config_key = config_key
        self.model_key = model_key
        self.config_manager = ConfigManager()
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)

        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(4)

        row1 = QHBoxLayout()
        row1.setContentsMargins(0, 0, 0, 0)
        row1.setSpacing(8)

        lbl_main = QLabel(label_text)
        lbl_main.setFixedWidth(85)
        row1.addWidget(lbl_main)

        self.combo_provider = BaseComboBox(min_width=120, max_width=300)
        # 模型动辄上百个：弹层限高 + 弹层内搜索。控件本身不可编辑，避免选中
        # 文本、闪烁光标这类与"选一个模型"无关的交互。
        self.combo_model = BaseComboBox(min_width=180, max_width=2000,
                                        popup_search=True, max_popup_height=340)
        row1.addWidget(self.combo_provider, 1)
        row1.addWidget(self.combo_model, 3)
        main_layout.addLayout(row1)

        # 能力行：主模型对各媒体能力的支持情况；不支持时写明由哪个专用/多模态模型接手，
        # 让用户知道"发图/生图/生视频"实际会走哪条路，而不是只看到一个灰色按钮。
        self.lbl_capabilities = QLabel("")
        self.lbl_capabilities.setTextFormat(Qt.RichText)
        self.lbl_capabilities.setWordWrap(True)
        self.lbl_capabilities.setStyleSheet("font-size: 11px;")
        main_layout.addWidget(self.lbl_capabilities)

        self.combo_provider.currentIndexChanged.connect(self._on_provider_changed)
        self.combo_model.currentIndexChanged.connect(self._on_model_changed)
        self.combo_provider.currentTextChanged.connect(self.combo_provider.setToolTip)
        self.combo_model.currentIndexChanged.connect(
            lambda _: self._sync_combo_tooltip(self.combo_model))

        self.configs = []
        self.load_llm_configs()
        try:
            from src.core.signals import GlobalSignals
            GlobalSignals().model_metadata_changed.connect(self._on_model_metadata_changed)
        except Exception as e:
            logger.debug("Model metadata signal unavailable: %s", e)

    @staticmethod
    def _sync_combo_tooltip(combo):
        tip = combo.itemData(combo.currentIndex(), Qt.ToolTipRole)
        combo.setToolTip(str(tip or combo.currentText()))

    def _on_model_metadata_changed(self):
        """LiteLLM 元数据刷新后重算上下文大小；保持当前模型选择。"""
        try:
            self.load_llm_configs()
        except Exception as e:
            logger.debug("Reload model selector after metadata refresh failed: %s", e)

    def _resolve_setting_model(self, id_key: str, model_prefix: str) -> str:
        """解析设置项中某角色（多模态 / 生图 / 生视频）选中的模型名。"""
        try:
            pid = str(self.config_manager.user_settings.get(id_key) or "").strip()
            if not pid:
                return ""
            conf = next((c for c in self.config_manager.load_llm_configs()
                         if str(c.get("id") or "") == pid), None)
            if not conf:
                return ""
            return str(self.config_manager.user_settings.get(f"{model_prefix}_{pid}")
                       or conf.get("model_name") or "").strip()
        except Exception as e:      # noqa: BLE001 - 读配置失败只影响提示文案
            logger.debug("Fallback model lookup failed (%s): %s", id_key, e)
            return ""

    def _fallback_model_label(self) -> str:
        """设置页指定的多模态模型名；跟随主模型 / 未配置时返回空串。"""
        return self._resolve_setting_model("vision_llm_id", "vision_model_name")

    def _fallback_model_labels(self) -> Dict[str, str]:
        """按能力键返回设置页各自配置的接手模型名（识图回退 / 生图 / 生视频互不串扰）。"""
        return {
            "image_input": self._resolve_setting_model("vision_llm_id", "vision_model_name"),
            "image_output": self._resolve_setting_model("image_gen_llm_id", "image_gen_model_name"),
            "video_output": self._resolve_setting_model("video_gen_llm_id", "video_gen_model_name"),
        }

    def _refresh_capabilities(self):
        """按当前模型刷新能力行，并按接手模型的实际能力标出负责项。"""
        if not hasattr(self, "lbl_capabilities"):
            return
        model = str(self.combo_model.currentData() or "").strip()
        if not model:
            self.lbl_capabilities.setText("")
            return
        fallbacks = self._fallback_model_labels()
        html = capability_summary_html(model, fallback_labels=fallbacks)
        caps = media_capabilities(model)
        # 主模型已能读图时，未配可选的生图/生视频模型属正常情况，不再误报“未配置多模态回退”。
        needs_vision_fallback = (
            caps is not None
            and not caps.get("image_input")
            and not fallbacks.get("image_input")
        )
        if needs_vision_fallback:
            html += " · " + tr("No vision fallback configured.")
        self.lbl_capabilities.setText(html)

    def load_llm_configs(self):
        self.combo_provider.blockSignals(True)
        self.combo_provider.clear()

        if self.config_key in ["chat_trans_llm_id", "quick_trans_llm_id"]:
            self.combo_provider.addItem("None (Disable)", None)

        active_id = self.config_manager.user_settings.get(self.config_key)
        target_idx = 0

        self.configs = self.config_manager.load_llm_configs()

        for i, cfg in enumerate(self.configs):
            provider_name = cfg.get('name', 'Unknown')
            self.combo_provider.addItem(provider_name, cfg)
            idx = self.combo_provider.count() - 1
            self.combo_provider.setItemData(idx, provider_name, Qt.ToolTipRole)

            if cfg.get("id") == active_id:
                target_idx = idx

        if self.combo_provider.count() > 0:
            self.combo_provider.setCurrentIndex(target_idx)

        self.combo_provider.blockSignals(False)
        self._on_provider_changed()

    def _on_provider_changed(self):
        cfg = self.combo_provider.currentData()
        self.combo_model.blockSignals(True)

        self.combo_model.clear()

        if cfg:
            provider_id = cfg.get("id")
            self.config_manager.user_settings[self.config_key] = provider_id

            models = []
            for m in cfg.get("fetched_models", []):
                clean_m = str(m).strip()
                if clean_m and clean_m not in models:
                    models.append(clean_m)

            models_config = cfg.get("models_config", {})
            for m in models_config:
                clean_m = str(m).strip()
                if clean_m and clean_m not in models:
                    models.append(clean_m)

            default_model = str(cfg.get("model_name", "")).strip()
            if default_model and default_model not in models:
                models.insert(0, default_model)

            memorized_model = str(self.config_manager.user_settings.get(f"{self.model_key}_{provider_id}", "")).strip()
            if not memorized_model or memorized_model not in models:
                memorized_model = default_model if default_model else (models[0] if models else "")

            tm = None
            try:
                from src.core.theme_manager import ThemeManager
                tm = ThemeManager()
            except ImportError:
                pass

            idx_to_select = 0
            base_url = str(cfg.get("base_url") or "").strip()
            cfg_ctx = 0
            try:
                cfg_ctx = int(cfg.get("context_window") or 0)
            except (TypeError, ValueError):
                cfg_ctx = 0

            from src.core.model_capabilities import get as get_recorded_caps

            for i, m_name in enumerate(models):
                mode = models_config.get(m_name, {}).get("mode", "inherit")
                display_name = m_name
                icon = None

                if mode == "custom":
                    display_name = f"{m_name} [Custom]"
                    if tm: icon = tm.icon("settings", "warning")
                elif mode == "closed":
                    display_name = f"{m_name} [Closed]"
                    if tm: icon = tm.icon("cancel", "danger")
                else:
                    if tm: icon = tm.icon("api", "text_muted")

                # 上下文大小优先取用户设置/实测记录，再回落本地 LiteLLM 表；未知时不显示“?”占位。
                ctx = 0
                if cfg_ctx > 0 and m_name == default_model:
                    ctx = cfg_ctx
                if ctx <= 0:
                    try:
                        ctx = int(get_recorded_caps(base_url, m_name).get("context_window") or 0)
                    except (TypeError, ValueError):
                        ctx = 0
                if ctx <= 0:
                    ctx = litellm_context_window(m_name)
                ctx_label = format_context_size(ctx)
                if ctx_label:
                    display_name = f"{display_name} · {ctx_label}"
                tooltip = (f"{display_name}\nContext window: {ctx:,} tokens (LiteLLM)"
                           if ctx > 0 else
                           f"{display_name}\nContext window: unknown (LiteLLM has no entry)")

                if icon:
                    self.combo_model.addItem(icon, display_name, m_name)
                else:
                    self.combo_model.addItem(display_name, m_name)

                self.combo_model.setItemData(i, tooltip, Qt.ToolTipRole)

                if m_name == memorized_model:
                    idx_to_select = i

            if self.combo_model.count() > 0:
                self.combo_model.setCurrentIndex(idx_to_select)

            self.combo_model.setEnabled(True)
        else:
            self.config_manager.user_settings[self.config_key] = ""
            self.combo_model.addItem("Disabled", "")
            self.combo_model.setEnabled(False)

        self.config_manager.save_settings()
        self.combo_model.blockSignals(False)
        self._sync_combo_tooltip(self.combo_model)
        self._refresh_capabilities()
        self.sig_model_changed.emit()

    def _on_model_changed(self):
        cfg = self.combo_provider.currentData()
        if not cfg: return

        provider_id = cfg.get("id")

        clean_model = str(self.combo_model.currentData() or "").strip()
        if not clean_model:
            # 可输入下拉：用户打了半截文本但没从列表里选（回车/失焦都会走到这里），
            # 不能把这段自由文本当成模型名写进配置——那会让后续请求直接 404。
            matched = self.combo_model.findText(
                self.combo_model.currentText(), Qt.MatchContains | Qt.MatchFixedString)
            if matched < 0:
                return
            clean_model = str(self.combo_model.itemData(matched) or "").strip()
            if not clean_model:
                return
            self.combo_model.setCurrentIndex(matched)
            return              # setCurrentIndex 会再次触发本槽，交给那次处理

        display_name = clean_model

        if provider_id and clean_model:
            self.config_manager.user_settings[f"{self.model_key}_{provider_id}"] = clean_model
            self.config_manager.user_settings[self.model_key] = display_name
            self.config_manager.save_settings()
        self._refresh_capabilities()
        self.sig_model_changed.emit()

    def _save_to_file(self, current_cfg, key, value):
        file_configs = self.config_manager.load_llm_configs()
        for c in file_configs:
            if c["id"] == current_cfg["id"]:
                c[key] = value
                break
        self.config_manager.save_llm_configs(file_configs)


    def get_current_config(self):
        """直接吐出合并且清洗好的 config，无需外部再操作"""
        cfg = self.combo_provider.currentData()
        if cfg:
            cfg_copy = cfg.copy()
            clean_model = self.combo_model.currentData()

            if clean_model:
                # 最终兜底防线
                cfg_copy["model_name"] = str(clean_model).strip()

            return cfg_copy
        return None
