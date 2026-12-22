"""开发者工装：查看任意模型在当前 LiteLLM 表里的完整能力条目。

模型表有 7000+ 条，直接展示 JSON 没有可读性。这里只做一件事：按名称搜索一个
模型，把表里关于它的全部字段摊开——类型、上下文、输出上限、价格、能力开关。
"""

import datetime
from typing import Any, Dict, List, Tuple

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (QCompleter, QGridLayout, QLabel, QLineEdit,
                               QWidget)

from src.core.i18n import tr
from src.ui.components.dialogs.base import BaseDialog


def _as_int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _format_number(value: int) -> str:
    return f"{value:,}" if value > 0 else ""


def _format_price(per_token: Any) -> str:
    """把"每 token 成本"换成"每百万 token 成本"，0 与非法值不展示。"""
    try:
        value = float(per_token)
    except (TypeError, ValueError):
        return ""
    if value <= 0:
        return ""
    per_million = value * 1_000_000
    text = f"${per_million:,.4f}".rstrip("0").rstrip(".")
    return f"{text} / 1M tokens"


def _format_time(raw: str) -> str:
    try:
        moment = datetime.datetime.fromisoformat(
            raw.strip().replace("Z", "+00:00"))
        return moment.astimezone().strftime("%Y-%m-%d %H:%M")
    except (ValueError, TypeError):
        return raw


def _prettify(key: str) -> str:
    """未登记的字段名转可读文本：supports_x_y -> Supports x y。"""
    text = key.replace("_", " ").strip()
    return text[:1].upper() + text[1:]


class LiteLLMConfigDialog(BaseDialog):
    """按模型名检索并展示 LiteLLM 原始条目，只读。"""

    def __init__(self, parent=None, main_model: str = ""):
        super().__init__(parent, tr("LiteLLM Model Configuration"), width=760,
                         resizable=True)
        self._models: Dict[str, Any] = {}
        self._summary_rows: List[Tuple[str, str]] = []
        self._last_section = ""

        self._build_header()
        self._build_search()
        self._build_info()
        self._build_footer()
        self._reload()

        target = (main_model or "").strip()
        if target:
            self._search.setText(target)
            self._show_model(target)
        else:
            self._lbl_hint.setText(
                tr("Search a model above to inspect its metadata."))

    # ---------- 构建 ----------
    def _build_header(self):
        self._lbl_table = QLabel("-")
        self._lbl_table.setWordWrap(True)
        self._lbl_table.setStyleSheet(
            f"color: {self.tm.color('text_muted')}; font-size: 11px;")
        self.content_layout.addWidget(self._lbl_table)

    def _build_search(self):
        self._search = QLineEdit()
        self._search.setPlaceholderText(
            tr("Search models, e.g. gpt-4o / gemini / deepseek"))
        self._search.setClearButtonEnabled(True)
        self._search.setStyleSheet(f"""
            QLineEdit {{
                background-color: {self.tm.color('bg_input')};
                color: {self.tm.color('text_main')};
                border: 1px solid {self.tm.color('border')};
                border-radius: 4px;
                padding: 6px 10px;
            }}
        """)
        self._search.returnPressed.connect(self._on_submit)
        self.content_layout.addWidget(self._search)

        self._lbl_hint = QLabel("")
        self._lbl_hint.setWordWrap(True)
        self._lbl_hint.setStyleSheet(
            f"color: {self.tm.color('text_muted')}; font-size: 11px;")
        self.content_layout.addWidget(self._lbl_hint)

    def _build_info(self):
        self._info_widget = QWidget()
        self._info_grid = QGridLayout(self._info_widget)
        self._info_grid.setContentsMargins(0, 0, 0, 0)
        self._info_grid.setHorizontalSpacing(16)
        self._info_grid.setVerticalSpacing(6)
        self._info_grid.setColumnStretch(1, 1)
        self.content_layout.addWidget(self._info_widget)

    def _build_footer(self):
        self.add_button(tr("Copy"), self._copy_summary)
        self.add_button(tr("Close"), self.accept, is_primary=True)

    # ---------- 数据 ----------
    def _reload(self):
        from src.core.token_estimator import (model_map_snapshot,
                                              read_model_map_meta)

        snapshot = model_map_snapshot()
        models = snapshot.get("models") or {}
        meta = snapshot.get("meta") or read_model_map_meta()
        if not models:
            import litellm
            models = {name: entry for name, entry in litellm.model_cost.items()
                      if isinstance(entry, dict) and entry.get("mode")}
        from src.core.claude_guard import is_claude_model
        models = {name: entry for name, entry in models.items() if not is_claude_model(name)}
        self._models = models

        count = _as_int(meta.get("entry_count")) or len(models)
        when = str(meta.get("fetched_at") or "")
        version = str(meta.get("digest") or "")[:12]
        if when:
            self._lbl_table.setText(
                tr("{n} models · updated {when} · v{version}").format(
                    n=count, when=_format_time(when), version=version or "-"))
        else:
            self._lbl_table.setText(tr("Using the table bundled with litellm"))

        names = sorted(models)
        completer = QCompleter(names, self)
        completer.setCaseSensitivity(Qt.CaseInsensitive)
        completer.setFilterMode(Qt.MatchContains)
        completer.setCompletionMode(QCompleter.PopupCompletion)
        completer.setMaxVisibleItems(12)
        completer.activated.connect(self._show_model)
        self._search.setCompleter(completer)
        popup = completer.popup()
        popup.setStyleSheet(f"""
            QListView {{
                background-color: {self.tm.color('bg_main')};
                color: {self.tm.color('text_main')};
                border: 1px solid {self.tm.color('border')};
            }}
            QListView::item:selected {{
                background-color: {self.tm.color('btn_hover')};
            }}
        """)

    def _clear_info(self):
        while self._info_grid.count():
            item = self._info_grid.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self._summary_rows = []
        self._last_section = ""

    def _show_model(self, name: str):
        from src.core.claude_guard import CLAUDE_PROHIBITED_MESSAGE, is_claude_model
        from src.core.token_estimator import litellm_model_entry

        searched = (name or "").strip()
        if not searched:
            return
        if is_claude_model(searched):
            self._clear_info()
            self._lbl_hint.setText(tr(CLAUDE_PROHIBITED_MESSAGE))
            return
        key, entry = litellm_model_entry(searched)
        if not entry:
            self._clear_info()
            self._lbl_hint.setText(
                tr("No metadata for '{name}' in the current table.").format(
                    name=searched))
            return
        if self._search.text() != searched:
            self._search.setText(searched)
        self._lbl_hint.setText("")
        self._render_entry(key, entry)

    def _on_submit(self):
        text = self._search.text().strip()
        if not text:
            return
        from src.core.token_estimator import litellm_model_entry
        _key, entry = litellm_model_entry(text)
        if entry:
            self._show_model(text)
            return
        needle = text.lower()
        matches = [name for name in self._models if needle in name.lower()]
        if matches:
            self._show_model(matches[0])
            return
        self._clear_info()
        self._lbl_hint.setText(
            tr("No metadata for '{name}' in the current table.").format(
                name=text))

    def _render_entry(self, key: str, entry: Dict[str, Any]):
        self._clear_info()
        rows: List[Tuple[str, str]] = []

        def add(label: str, value: str, section: str = ""):
            rows.append((label, value))
            self._append_row(label, value, section)

        add(tr("Table key"), key, tr("Overview"))
        add(tr("Model type"), self._mode_label(str(entry.get("mode") or "")))
        # 输入/输出模态列表：新版表里视频、音频的输出能力只在这里描述
        # （没有 supports_video_output 字段），必须原样摊开。
        for field, label in (("supported_modalities", tr("Input modalities")),
                             ("supported_output_modalities", tr("Output modalities"))):
            raw = entry.get(field)
            if isinstance(raw, (list, tuple)) and raw:
                add(label, ", ".join(str(item) for item in raw))
        provider = entry.get("litellm_provider")
        if provider:
            add(tr("Provider"), str(provider))
        context = _as_int(entry.get("max_input_tokens"))
        if context:
            add(tr("Context window"), _format_number(context))
        output = (_as_int(entry.get("max_output_tokens"))
                  or _as_int(entry.get("max_tokens")))
        if output:
            add(tr("Max output"), _format_number(output))
        for field, label in (
                ("input_cost_per_token", tr("Input price")),
                ("output_cost_per_token", tr("Output price")),
                ("cache_read_input_token_cost", tr("Cached input price"))):
            price = _format_price(entry.get(field))
            if price:
                add(label, price)
        for field, label in (("knowledge_cutoff", tr("Knowledge cutoff")),
                             ("deprecation_date", tr("Deprecation date"))):
            value = entry.get(field)
            if value:
                add(label, str(value))

        # 媒体能力统一按 media_capabilities 推导：视频/音频输出在表里没有布尔字段，
        # 只靠 mode 与 *_modalities 列表，直接列 supports_* 会漏掉「能否生成视频」。
        from src.core.token_estimator import media_capabilities
        media = media_capabilities(key) or {}
        for capability, label in (
                ("image_input", tr("Image input")),
                ("image_output", tr("Image output")),
                ("video_input", tr("Video input")),
                ("video_output", tr("Video output")),
                ("audio_input", tr("Audio input")),
                ("audio_output", tr("Audio output"))):
            add(label, tr("Yes") if media.get(capability) else tr("No"),
                tr("Capabilities"))

        # 其余功能开关（工具调用、reasoning、web search …）原样列出；媒体相关的
        # supports_* 已被上一段覆盖，不再重复。
        media_fields = {"supports_vision", "supports_video_input",
                        "supports_audio_input", "supports_audio_output"}
        flags = sorted((name, value) for name, value in entry.items()
                       if name.startswith("supports_") and isinstance(value, bool)
                       and name not in media_fields)
        for name, value in flags:
            add(self._capability_label(name), tr("Yes") if value else tr("No"),
                tr("Capabilities"))

        leftovers = []
        for name, value in entry.items():
            if name == "mode" or name.startswith("supports_"):
                continue
            if name in ("max_input_tokens", "max_output_tokens", "max_tokens",
                        "input_cost_per_token", "output_cost_per_token",
                        "cache_read_input_token_cost", "litellm_provider",
                        "knowledge_cutoff", "deprecation_date",
                        "supported_modalities", "supported_output_modalities"):
                continue
            if isinstance(value, list):
                leftovers.append((name, ", ".join(str(v) for v in value)))
            elif isinstance(value, (str, int, float, bool)):
                leftovers.append((name, str(value)))
        for name, value in sorted(leftovers):
            add(_prettify(name), value, tr("Other metadata"))

        self._summary_rows = rows

    def _append_row(self, label: str, value: str, section: str):
        row = self._info_grid.rowCount()
        if section and self._last_section != section:
            header = QLabel(section)
            header.setStyleSheet(
                f"font-weight: bold; color: {self.tm.color('text_main')};")
            self._info_grid.addWidget(header, row, 0, 1, 2)
            self._last_section = section
            row += 1
        name_label = QLabel(label)
        name_label.setStyleSheet(
            f"color: {self.tm.color('text_muted')}; font-size: 12px;")
        name_label.setAlignment(Qt.AlignRight | Qt.AlignTop)
        value_label = QLabel(value)
        value_label.setWordWrap(True)
        value_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self._info_grid.addWidget(name_label, row, 0)
        self._info_grid.addWidget(value_label, row, 1)

    @staticmethod
    def _mode_label(mode: str) -> str:
        labels = {
            "chat": tr("Chat"),
            "completion": tr("Completion"),
            "image_generation": tr("Image generation"),
            "video_generation": tr("Video generation"),
            "embedding": tr("Embedding"),
            "rerank": tr("Rerank"),
            "audio_speech": tr("Speech synthesis"),
            "audio_transcription": tr("Audio transcription"),
            "responses": tr("Responses"),
            "moderation": tr("Moderation"),
            "search": tr("Search"),
            "ocr": tr("OCR"),
        }
        return labels.get(mode, mode or tr("Unknown"))

    @staticmethod
    def _capability_label(field: str) -> str:
        labels = {
            "supports_function_calling": tr("Function calling"),
            "supports_vision": tr("Vision input"),
            "supports_audio_input": tr("Audio input"),
            "supports_audio_output": tr("Audio output"),
            "supports_pdf_input": tr("PDF input"),
            "supports_response_schema": tr("JSON schema response"),
            "supports_prompt_caching": tr("Prompt caching"),
            "supports_reasoning": tr("Reasoning"),
            "supports_system_messages": tr("System messages"),
            "supports_tool_choice": tr("Tool choice"),
            "supports_parallel_function_calling": tr("Parallel tool calls"),
            "supports_embedding_image_input": tr("Image embedding input"),
            "supports_web_search": tr("Web search"),
        }
        return labels.get(field, _prettify(field))

    # ---------- 动作 ----------
    def _copy_summary(self):
        lines = [tr("LiteLLM Model Configuration"), self._lbl_table.text(), ""]
        for label, value in self._summary_rows:
            lines.append(f"{label}: {value}")
        QGuiApplication.clipboard().setText("\n".join(lines))
        self._lbl_hint.setText(tr("Copied to clipboard."))
