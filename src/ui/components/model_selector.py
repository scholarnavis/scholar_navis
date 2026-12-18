import logging
from typing import Dict, Optional

from PySide6.QtWidgets import QFrame, QWidget, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout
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

#: 侧边栏紧凑模式下的短模态名（避免重复“输入/输出/支持/不支持”导致换行繁杂）。
_COMPACT_MODALITY_LABELS = {
    "image_input": "Img",
    "image_output": "Img",
    "video_input": "Vid",
    "video_output": "Vid",
    "audio_input": "Aud",
    "audio_output": "Aud",
}


def _breakable_html(text: str) -> str:
    """在长模型名里的分隔符后插入零宽断点，防止窄侧边栏内撑宽或截断。"""
    import html as _html
    escaped = _html.escape(str(text or ""))
    for ch in ("/", "-", "_", ":"):
        escaped = escaped.replace(ch, f"{ch}&#8203;")
    return escaped


def capability_summary_html(
    model_name: str,
    fallback_label: str = "",
    fallback_labels: Optional[Dict[str, str]] = None,
    compact: bool = False,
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
    muted = "#8a8a8a"
    text_main = "#e5e7eb"
    success = "#22c55e"
    accent = "#3b82f6"
    try:
        from src.core.theme_manager import ThemeManager
        tm = ThemeManager()
        muted = tm.color("text_muted")
        text_main = tm.color("text_main")
        success = tm.color("success")
        accent = tm.color("accent")
    except Exception:      # noqa: BLE001 - 主题不可用不影响文案
        pass

    if caps is None:
        if compact:
            return f"<span style='color:{muted}'>{tr('Capabilities: Unknown')}</span>"
        return tr("Unknown (LiteLLM has no entry for this model)")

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

    if compact:
        import html as _html

        def render_compact(suffix: str) -> str:
            cells = []
            for key, _label in CAPABILITY_LABELS:
                if not key.endswith(suffix):
                    continue
                short = _html.escape(tr(_COMPACT_MODALITY_LABELS[key]))
                if caps.get(key):
                    cells.append(
                        f"<span style='color:{text_main};'>"
                        f"<span style='color:{success};'>✓</span>{short}</span>"
                    )
                    continue
                fb = _fb_for(key)
                if fb and fb != model_name:
                    fb_caps = _caps_for(fb)
                    if fb_caps is None or fb_caps.get(key):
                        cells.append(f"<span style='color:{accent};'>↗{short}</span>")
                        continue
                cells.append(f"<span style='color:{muted};'>×{short}</span>")
            title = tr("Input:") if suffix == "_input" else tr("Output:")
            sep = "" if title.endswith("：") else " "
            return (
                f"<span style='color:{muted};'>{_html.escape(title)}</span>{sep}"
                + f"<span style='color:{muted};'> · </span>".join(cells)
            )

        return (
            f"<div style='line-height:1.45;'>{render_compact('_input')}</div>"
            f"<div style='line-height:1.45; margin-top:2px;'>{render_compact('_output')}</div>"
        )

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

    def __init__(self, parent=None, label_text="Main Model:", config_key="active_llm_id",
                 model_key="model_name", compact: bool = False):
        super().__init__(parent)
        self.config_key = config_key
        self.model_key = model_key
        self._compact = bool(compact)
        self.config_manager = ConfigManager()
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)

        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(6 if self._compact else 4)

        self.lbl_provider_title = QLabel(label_text)
        # 内部保留隐藏的 combo_model 维持调用方兼容，仅通过服务商下拉切换，
        # 主模型与上下文容量由全局设置决定并直接展示。
        self.combo_model = BaseComboBox(min_width=120, max_width=2000,
                                        popup_search=True, max_popup_height=340)
        self.combo_model.setVisible(False)

        self.lbl_main_model = QLabel("")
        self.lbl_main_model.setTextFormat(Qt.RichText)
        self.lbl_main_model.setWordWrap(True)
        self.lbl_main_model.setMinimumWidth(0)
        self.lbl_main_model.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)

        self._compact_divider = None

        if self._compact:
            self.lbl_provider_title.setStyleSheet("font-size: 11px;")
            self.combo_provider = BaseComboBox(min_width=0, max_width=2000)
            self.combo_provider.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            self.lbl_main_model.setAlignment(Qt.AlignTop | Qt.AlignLeft)
            self.lbl_main_model.setStyleSheet("font-size: 11.5px; padding: 0px;")

            main_layout.addWidget(self.lbl_provider_title)
            main_layout.addWidget(self.combo_provider)
            main_layout.addWidget(self.lbl_main_model)

            self._compact_divider = QFrame()
            self._compact_divider.setFixedHeight(1)
            main_layout.addWidget(self._compact_divider)
        else:
            row1 = QHBoxLayout()
            row1.setContentsMargins(0, 0, 0, 0)
            row1.setSpacing(8)

            self.lbl_provider_title.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Preferred)
            self.combo_provider = BaseComboBox(min_width=140, max_width=280)
            self.lbl_main_model.setAlignment(Qt.AlignVCenter | Qt.AlignLeft)
            self.lbl_main_model.setStyleSheet("font-size: 12.5px; padding: 0 4px;")

            row1.addWidget(self.lbl_provider_title)
            row1.addWidget(self.combo_provider, 0)
            row1.addWidget(self.lbl_main_model, 1)
            main_layout.addLayout(row1)

        # 能力行：主模型对各媒体能力的支持情况；不支持时写明由哪个专用/多模态模型接手，
        # 让用户知道"发图/生图/生视频"实际会走哪条路，而不是只看到一个灰色按钮。
        self.lbl_capabilities = QLabel("")
        self.lbl_capabilities.setTextFormat(Qt.RichText)
        self.lbl_capabilities.setWordWrap(True)
        self.lbl_capabilities.setMinimumWidth(0)
        self.lbl_capabilities.setStyleSheet(
            "font-size: 10.5px;" if self._compact else "font-size: 11px;"
        )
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
        try:
            from src.core.theme_manager import ThemeManager
            ThemeManager().theme_changed.connect(self._refresh_capabilities)
        except Exception as e:
            logger.debug("Theme signal unavailable: %s", e)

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
        """解析设置项中某角色（多模态 / 生图 / 生视频）实际接手的模型名（完全跟随主模型时返回空串）。"""
        try:
            cfg = self.combo_provider.currentData() or {}
            model = str(self.combo_model.currentData() or "").strip()
            _, resolved = self.config_manager.resolve_media_target(
                id_key,
                model_prefix,
                main_config=cfg if isinstance(cfg, dict) else None,
                main_model=model,
                configs=self.configs or None,
            )
            return resolved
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
        """按当前主模型刷新主模型信息行与能力行，并按接手模型的实际能力标出负责项。"""
        import html as _html
        from src.core.model_capabilities import get as get_recorded_caps
        from src.core.token_estimator import litellm_max_output

        model = str(self.combo_model.currentData() or "").strip()
        cfg = self.combo_provider.currentData() or {}
        accent = "#3b82f6"
        muted = "#8a8a8a"
        text_main = "#e5e7eb"
        border = "#2d333b"
        try:
            from src.core.theme_manager import ThemeManager, strong_weight_css
            tm = ThemeManager()
            accent = tm.color("accent")
            muted = tm.color("text_muted")
            text_main = tm.color("text_main")
            border = tm.color("border")
            weight = strong_weight_css()
        except Exception:
            weight = "600"

        if self._compact:
            if hasattr(self, "lbl_provider_title"):
                self.lbl_provider_title.setStyleSheet(
                    f"color: {muted}; font-size: 11px; font-weight: {weight};"
                )
            if self._compact_divider is not None:
                self._compact_divider.setStyleSheet(f"background-color: {border}; border: none;")

        if hasattr(self, "lbl_main_model"):
            if not model:
                self.lbl_main_model.setText(
                    f"<span style='color:{muted};'>{_html.escape(tr('Main Model:'))} "
                    f"{_html.escape(tr('Not configured (set in Global Settings)'))}</span>"
                )
                self.lbl_main_model.setToolTip("")
            else:
                base_url = str(cfg.get("base_url") or "").strip()
                try:
                    ctx = int(cfg.get("context_window") or 0)
                except (TypeError, ValueError):
                    ctx = 0
                if ctx <= 0:
                    try:
                        ctx = int(get_recorded_caps(base_url, model).get("context_window") or 0)
                    except (TypeError, ValueError):
                        ctx = 0
                if ctx <= 0:
                    ctx = litellm_context_window(model)

                try:
                    max_out = int(cfg.get("max_output_tokens") or 0)
                except (TypeError, ValueError):
                    max_out = 0
                if max_out <= 0:
                    max_out = litellm_max_output(model)

                def _kv(label_txt: str, val_txt: str) -> str:
                    sep = "" if label_txt.endswith("：") else " "
                    return f"{label_txt}{sep}{val_txt}"

                meta_parts = []
                ctx_label = format_context_size(ctx)
                if ctx_label:
                    meta_parts.append(_kv(tr("Context:"), ctx_label))
                out_label = format_context_size(max_out)
                if out_label:
                    meta_parts.append(_kv(tr("Max Output:"), out_label))

                main_lbl = tr("Main Model:")
                main_sep = "" if main_lbl.endswith("：") else " "
                if self._compact:
                    meta_line = (
                        f"<div style='color:{muted}; font-size:10.5px; margin-top:2px;'>"
                        f"{_html.escape(' · '.join(meta_parts))}</div>"
                        if meta_parts else ""
                    )
                    self.lbl_main_model.setText(
                        f"<div style='line-height:1.35;'>"
                        f"<span style='color:{muted}; font-size:11px;'>{_html.escape(main_lbl)}</span><br>"
                        f"<span style='color:{text_main}; font-weight:{weight};'>{_breakable_html(model)}</span>"
                        f"</div>{meta_line}"
                    )
                else:
                    meta_html = (
                        f" <span style='color:{muted};'>· {_html.escape(' · '.join(meta_parts))}</span>"
                        if meta_parts else ""
                    )
                    self.lbl_main_model.setText(
                        f"<span style='color:{muted};'>{_html.escape(main_lbl)}</span>{main_sep}"
                        f"<span style='color:{text_main}; font-weight:{weight};'>{_html.escape(model)}</span>"
                        f"{meta_html}"
                    )
                tip_lines = [_kv(main_lbl, model)]
                if ctx > 0:
                    tip_lines.append(_kv(tr("Context:"), f"{ctx:,} tokens"))
                if max_out > 0:
                    tip_lines.append(_kv(tr("Max Output:"), f"{max_out:,} tokens"))
                self.lbl_main_model.setToolTip("\n".join(tip_lines))

        if not hasattr(self, "lbl_capabilities"):
            return
        if not model:
            self.lbl_capabilities.setText("")
            self.lbl_capabilities.setToolTip("")
            return
        fallbacks = self._fallback_model_labels()
        html = capability_summary_html(model, fallback_labels=fallbacks, compact=self._compact)
        caps = media_capabilities(model)
        needs_vision_fallback = (
            caps is not None
            and not caps.get("image_input")
            and not fallbacks.get("image_input")
        )
        if not self._compact and needs_vision_fallback:
            html += " · " + tr("No vision fallback configured.")
        self.lbl_capabilities.setText(html)

        # 紧凑模式下用完整详情作为悬停提示（不丢失接手模型名与回退状态）
        if self._compact:
            import re as _re
            full_html = capability_summary_html(model, fallback_labels=fallbacks, compact=False)
            plain_tip = _re.sub(r"<[^>]+>", "", full_html.replace("<br>", "\n")).strip()
            if needs_vision_fallback:
                plain_tip += "\n" + tr("No vision fallback configured.")
            self.lbl_capabilities.setToolTip(plain_tip)
        else:
            self.lbl_capabilities.setToolTip("")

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

            # 设置页选什么就是什么主模型：优先采用该服务商配置的主模型，
            # 仅在服务商尚未配置主模型时回退到历史记忆或首个已拉取模型。
            memorized_model = default_model
            if not memorized_model:
                fallback_mem = str(self.config_manager.user_settings.get(f"{self.model_key}_{provider_id}", "")).strip()
                memorized_model = fallback_mem if (fallback_mem and fallback_mem in models) else (models[0] if models else "")
            if provider_id and memorized_model:
                self.config_manager.user_settings[f"{self.model_key}_{provider_id}"] = memorized_model
                self.config_manager.user_settings[self.model_key] = memorized_model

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
