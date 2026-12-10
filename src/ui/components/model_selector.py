import logging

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


def capability_summary_html(model_name: str, fallback_label: str = "") -> str:
    """把模型的媒体能力渲染成两行：输入一行、输出一行。

    ``fallback_label`` 非空时，不支持的能力后面追加"由 X 负责"——对话界面用它
    说明媒体请求实际会落到哪个多模态模型；设置页留空，只陈述能力本身。

    LiteLLM 表里查不到该模型时返回"未知"，不写成"不支持"：切换到一个新模型时
    用户必须能看出"这是没数据"而不是"这模型什么都不能做"。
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

    def render(suffix: str) -> str:
        cells = []
        for key, label in CAPABILITY_LABELS:
            if not key.endswith(suffix):
                continue
            name = tr(label)
            if caps.get(key):
                cells.append(f"{name} {tr('Supported')}")
                continue
            text = f"{name} {tr('Not supported')}"
            if fallback_label:
                text += tr(" (handled by {model})").format(model=fallback_label)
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

        # 能力行：主模型对各媒体能力的支持情况；不支持时写明由哪个多模态模型接手，
        # 让用户知道"发图/生视频"实际会走哪条路，而不是只看到一个灰色按钮。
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

    def _fallback_model_label(self) -> str:
        """设置页指定的多模态模型名；跟随主模型 / 未配置时返回空串。"""
        try:
            pid = str(self.config_manager.user_settings.get("vision_llm_id") or "").strip()
            if not pid:
                return ""
            conf = next((c for c in self.config_manager.load_llm_configs()
                         if str(c.get("id") or "") == pid), None)
            if not conf:
                return ""
            return str(self.config_manager.user_settings.get(f"vision_model_name_{pid}")
                       or conf.get("model_name") or "").strip()
        except Exception as e:      # noqa: BLE001 - 读配置失败只影响提示文案
            logger.debug("Fallback model lookup failed: %s", e)
            return ""

    def _refresh_capabilities(self):
        """按当前模型刷新能力行，并标出不支持项的接手模型。"""
        if not hasattr(self, "lbl_capabilities"):
            return
        model = str(self.combo_model.currentData() or "").strip()
        if not model:
            self.lbl_capabilities.setText("")
            return
        fallback = self._fallback_model_label()
        html = capability_summary_html(model, fallback)
        caps = media_capabilities(model)
        missing = caps is not None and any(
            not caps.get(key) for key, _ in CAPABILITY_LABELS)
        if missing and not fallback:
            html += " · " + tr("No multimodal fallback configured.")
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

                # 上下文大小只用 LiteLLM 的 model map；未知就显示“?”，不猜。
                ctx = litellm_context_window(m_name)
                ctx_label = format_context_size(ctx)
                display_name = f"{display_name} · {ctx_label or '?'}"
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