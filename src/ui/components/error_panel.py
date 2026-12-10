"""统一错误面板组件：所有 LLM / 任务错误共用同一美术样式。

面板包含三部分：

- 标题行（danger 色摘要）；
- 友好说明（面向用户的可操作建议）；
- 可折叠的 "Technical Details" 栏：展示程序运行中真实的错误信息
  （程序自身的异常 / LLM 原始返回），只读、等宽字体、可选中复制。

主题跟随 ThemeManager。由 ``chat_bubble`` 在两种场景创建：

1. MSG_ERROR 气泡（任务端友好终止，如"图片不被当前模型支持"）；
2. AI 气泡流式输出中的 ``<error_panel>`` 标记（运行时捕获的
   LLM 流式错误），解码协议见 ``src/core/llm_errors.py``。
"""
import logging

from PySide6.QtCore import Qt
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import (QLabel, QPlainTextEdit, QPushButton,
                               QSizePolicy, QVBoxLayout, QWidget)

from src.core.i18n import tr, tr_if_present
from src.core.theme_manager import ThemeManager, strong_weight_css

logger = logging.getLogger(__name__)


def _rgba(hex_color: str, alpha: float) -> str:
    hex_color = hex_color.lstrip('#')
    if len(hex_color) == 3:
        hex_color = ''.join([c * 2 for c in hex_color])
    r = int(hex_color[0:2], 16)
    g = int(hex_color[2:4], 16)
    b = int(hex_color[4:6], 16)
    return f"rgba({r}, {g}, {b}, {alpha})"


def _render_i18n_text(key: str, args: dict | None, fallback: str) -> str:
    """用译表渲染结构化文本模板；失败或缺占位符时回退英文基准串。"""
    if not key:
        return fallback
    resolved = {}
    for k, v in (args or {}).items():
        if isinstance(v, dict) and "key" in v:
            resolved[k] = _render_i18n_text(v["key"], v.get("args"), v.get("fallback", ""))
        elif isinstance(v, list):
            resolved[k] = "\n".join(
                _render_i18n_text(item["key"], item.get("args"), item.get("fallback", ""))
                if isinstance(item, dict) and "key" in item else str(item)
                for item in v
            )
        else:
            resolved[k] = str(v)
    tpl = tr(key)
    try:
        rendered = tpl.format(**resolved) if resolved else tpl
    except Exception:
        return fallback or tpl
    return rendered.strip()


class ErrorPanelWidget(QWidget):
    """错误面板：标题 / 建议 / 可折叠技术详情，全应用统一错误样式。"""

    CARD_KIND = "error_panel"

    #: 技术详情展开区的最大高度（像素），超出后内部滚动
    MAX_DETAILS_HEIGHT = 200

    def __init__(self, payload: dict, parent=None):
        super().__init__(parent)
        self.setObjectName("ErrorPanel")
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        self._expanded = False
        #: 去重键 / 快照匹配键（与标记抽取侧同口径：标题 + 详情前 128 字符）
        self._key = ""

        self._root = QVBoxLayout(self)
        self._root.setContentsMargins(10, 8, 10, 8)
        self._root.setSpacing(6)

        self.lbl_title = QLabel(self)
        self.lbl_title.setWordWrap(True)
        self._root.addWidget(self.lbl_title)

        self.lbl_body = QLabel(self)
        self.lbl_body.setWordWrap(True)
        self.lbl_body.setTextFormat(Qt.PlainText)
        self._root.addWidget(self.lbl_body)

        self.btn_details = QPushButton(self)
        self.btn_details.setCursor(Qt.PointingHandCursor)
        self.btn_details.setFlat(True)
        self.btn_details.clicked.connect(self.toggle_details)
        self._root.addWidget(self.btn_details)

        self.txt_details = QPlainTextEdit(self)
        self.txt_details.setReadOnly(True)
        self.txt_details.setMaximumHeight(self.MAX_DETAILS_HEIGHT)
        self.txt_details.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)
        self.txt_details.setFont(QFontDatabase.systemFont(QFontDatabase.FixedFont))
        self._root.addWidget(self.txt_details)

        ThemeManager().theme_changed.connect(self._apply_theme)
        self.update_payload(payload if isinstance(payload, dict)
                            else {"title": "Generation Error", "body": str(payload)})
        self._apply_theme()

    # ------------------------------------------------------------------ #
    #  内容装载
    # ------------------------------------------------------------------ #
    def update_payload(self, payload: dict):
        """幂等装载 payload（重复渲染同一错误不会闪烁或重复插入）。"""
        if not isinstance(payload, dict):
            payload = {"title": "Generation Error", "body": str(payload)}

        raw_title = str(payload.get("title", "Generation Error") or "Generation Error")
        raw_body = str(payload.get("body", "") or "")
        i18n_spec = payload.get("i18n") if isinstance(payload.get("i18n"), dict) else {}

        title_key = i18n_spec.get("title_key")
        if title_key:
            display_title = _render_i18n_text(title_key, i18n_spec.get("title_args"), raw_title)
        else:
            display_title = tr_if_present(raw_title)

        body_key = i18n_spec.get("body_key")
        if body_key:
            display_body = _render_i18n_text(body_key, i18n_spec.get("body_args"), raw_body)
        else:
            display_body = tr_if_present(raw_body)

        self.lbl_title.setText(f"⚠ {display_title}")
        self.lbl_body.setText(display_body)
        self.lbl_body.setVisible(bool(display_body))

        details = str(payload.get('details', '') or '').strip()
        self.txt_details.setPlainText(details)
        self.btn_details.setVisible(bool(details))
        self._key = f"{raw_title}|{details[:128]}"
        self.set_expanded(False)

    # ------------------------------------------------------------------ #
    #  组件约定：冻结 / 快照 / 恢复（见 card_registry）
    # ------------------------------------------------------------------ #
    def card_key(self) -> str:
        """去重键与快照匹配键，与标记抽取侧同口径。"""
        return self._key

    def card_state(self) -> dict:
        """导出用户交互结果：技术详情的展开状态。"""
        return {"expanded": self._expanded}

    def restore_state(self, state: dict):
        """回灌展开状态（历史重放路径）。"""
        self.set_expanded(bool((state or {}).get("expanded")))

    def freeze(self):
        """冻结为只读：本卡没有输入控件，只把文字设为可框选（详情仍可复制）。"""
        for label in (self.lbl_title, self.lbl_body):
            label.setTextInteractionFlags(Qt.TextSelectableByMouse)

    # ------------------------------------------------------------------ #
    #  折叠栏
    # ------------------------------------------------------------------ #
    def set_expanded(self, expanded: bool):
        self._expanded = bool(expanded)
        has_details = bool(self.txt_details.toPlainText().strip())
        self.txt_details.setVisible(self._expanded and has_details)
        self.btn_details.setText(
            tr("▾ Hide Technical Details") if self._expanded else tr("▸ Show Technical Details"))

    def toggle_details(self):
        self.set_expanded(not self._expanded)

    # ------------------------------------------------------------------ #
    #  主题适配
    # ------------------------------------------------------------------ #
    def _apply_theme(self):
        tm = ThemeManager()
        danger = tm.color('danger')
        is_dark = tm.current_theme == 'dark'
        bg = _rgba(danger, 0.10 if is_dark else 0.05)
        font_family = tm.font_family()
        mono_family = self.txt_details.font().family()

        # 外框样式与全局错误语义一致：danger 左侧竖条 + 浅 danger 底
        self.setStyleSheet(f"""
            QWidget#ErrorPanel {{
                background-color: {bg};
                border: 1px solid {tm.color('border')};
                border-left: 4px solid {danger};
                border-radius: 6px;
            }}
        """)
        self.lbl_title.setStyleSheet(
            f"color: {danger}; font-weight: {strong_weight_css()}; font-size: 14px; "
            f"background: transparent; border: none; font-family: {font_family};")
        self.lbl_body.setStyleSheet(
            f"color: {tm.color('text_main')}; font-size: 13px; "
            f"background: transparent; border: none; font-family: {font_family};")
        self.btn_details.setStyleSheet(f"""
            QPushButton {{
                background: transparent; border: none; text-align: left;
                color: {tm.color('text_muted')}; font-size: 11px; font-weight: {strong_weight_css()};
                font-family: {font_family}; padding: 2px 0px;
            }}
            QPushButton:hover {{ color: {tm.color('accent')}; }}
        """)
        self.txt_details.setStyleSheet(f"""
            QPlainTextEdit {{
                background-color: {tm.color('bg_main')}; color: {tm.color('text_main')};
                border: 1px dashed {tm.color('border')}; border-radius: 4px;
                font-family: "{mono_family}"; font-size: 11px; padding: 6px;
            }}
        """)
