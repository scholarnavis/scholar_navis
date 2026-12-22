"""Deep-research plan confirmation card.

深度研究计划确认卡：Agent 分解出并行子任务后不再立即执行，而是流出
``<deep_plan data="...">`` 标记渲染本卡片并结束本轮。用户可查看各子调查及
其理由、编辑子问题清单（编号行文本），随后：
- 点击 "Confirm & Execute" → ``sig_confirm`` 交回编辑后的计划文本，
  以 ``[DEEP_PLAN_CONFIRMED]`` 哨兵重进发送管线，任务端跳过分解直接并行执行；
- 点击 "Answer Directly" → ``sig_skip`` 交回原始问题，以
  ``[DEEP_PLAN_SKIPPED]`` 哨兵跳过拆解、本轮直接单 Agent 作答。
"""
import logging

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
)

from src.core.i18n import tr
from src.core.theme_manager import ThemeManager, strong_weight_css
from src.ui.components.toast import ToastManager

logger = logging.getLogger(__name__)


def _numbered_lines(sub_tasks) -> str:
    """将子任务列表渲染为可编辑的编号行文本（一行一个子问题）。"""
    lines = []
    idx = 0
    for st in (sub_tasks or []):
        q = str((st or {}).get("query", "") or "").strip()
        if not q:
            continue
        idx += 1
        lines.append(f"{idx}. {q}")
    return "\n".join(lines)


class DeepPlanCardWidget(QFrame):
    """深度研究计划卡：查看/编辑子问题 → 确认并行执行，或跳过直接作答。"""

    CARD_KIND = "deep_plan"

    #: 用户编辑后的编号计划文本（一行一个子问题，去空行）。
    sig_confirm = Signal(str)
    #: 跳过拆解：交回原始问题文本。
    sig_skip = Signal(str)
    #: 交互落定（确认 / 跳过）后发出，供上层把 ``ui_components`` 回写历史条目
    sig_state_changed = Signal()

    def __init__(self, data: dict, parent=None):
        super().__init__(parent)
        self.data = data or {}
        self.setObjectName("deepPlanCard")

        self._query = str(self.data.get("query", "") or "").strip()
        self._sub_tasks = list(self.data.get("sub_tasks") or [])
        self._resolved = False  # 确认/跳过均只允许一次，之后整卡锁定
        self._decision = ""     # "" | "confirm" | "skip"，用于历史快照与恢复

        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)
        self._build_ui()
        self._apply_theme()
        ThemeManager().theme_changed.connect(self._apply_theme)
        logger.debug(f"DeepPlanCard created: {len(self._sub_tasks)} sub-tasks")

    # ------------------------------------------------------------------ UI

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(8)
        layout.setAlignment(Qt.AlignTop)

        # 头部：徽标 + 标题 + 提示（顶对齐 + Maximum 垂直策略，杜绝多余空白拉伸）
        header = QHBoxLayout()
        header.setSpacing(10)
        self._badge = QLabel("DEEP")
        self._badge.setObjectName("deepPlanBadge")
        self._badge.setAlignment(Qt.AlignCenter)
        self._badge.setFixedSize(40, 36)
        header.addWidget(self._badge, 0, Qt.AlignTop)

        title_box = QVBoxLayout()
        title_box.setSpacing(2)
        title = QLabel(tr("Proposed Deep-Research Plan"))
        title.setObjectName("deepPlanTitle")
        title.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)
        title_box.addWidget(title)
        # 预估执行成本：确认后还需 N 路并行子 Agent + 1 次综合（分解已在
        # 出卡前完成）。让用户在确认闸门上有明确的 token/时间预期。
        n_subs = len([st for st in self._sub_tasks
                      if str((st or {}).get("query", "") or "").strip()])
        cost_hint = ""
        if n_subs:
            # 另起一行拼接：中英之间是否需要空格取决于语言，用换行就绕开了这件事。
            cost_hint = "\n" + tr(
                "Estimated on confirm: {agents} parallel agents + 1 synthesis "
                "({runs} model runs).").format(agents=n_subs, runs=n_subs + 1)
        hint = QLabel(
            tr("Review or edit the sub-investigations below, then confirm to run them "
               "in parallel; or answer directly without decomposition.") + cost_hint
        )
        hint.setObjectName("deepPlanHint")
        hint.setWordWrap(True)
        hint.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)
        title_box.addWidget(hint)
        header.addLayout(title_box, 1)
        layout.addLayout(header)

        # 原始问题：用限高只读滚动框承载，避免长多行问题经 QLabel(wordWrap)
        # 的 heightForWidth 错算把整张卡片撑成数千像素空白
        if self._query:
            q_text = tr("Query: {query}").format(query=self._query)
            src = QPlainTextEdit()
            src.setObjectName("deepPlanQuery")
            src.setReadOnly(True)
            src.setPlainText(q_text)
            src.setFrameShape(QFrame.NoFrame)
            q_lines = max(1, min(len(q_text.splitlines()) + len(q_text) // 110, 4))
            src.setFixedHeight(min(92, max(32, q_lines * 20 + 12)))
            src.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            layout.addWidget(src)

        # 只读概览（仅在存在分解理由时展示，避免与下方可编辑清单重复占满整屏）
        has_rationale = any(
            str((st or {}).get("rationale", "") or "").strip()
            for st in self._sub_tasks
        )
        overview = self._build_overview_text() if has_rationale else ""
        if overview:
            ov = QPlainTextEdit()
            ov.setObjectName("deepPlanOverview")
            ov.setReadOnly(True)
            ov.setPlainText(overview)
            ov_lines = max(2, min(len(overview.splitlines()) + len(overview) // 120, 7))
            ov.setFixedHeight(min(148, max(56, ov_lines * 19 + 16)))
            ov.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            layout.addWidget(ov)

        # 可编辑的编号子问题清单（Confirm 提交后以此为准）
        self._edit = QPlainTextEdit()
        self._edit.setObjectName("deepPlanEdit")
        plan_lines_text = _numbered_lines(self._sub_tasks)
        self._edit.setPlainText(plan_lines_text)
        edit_est = max(4, min(len(plan_lines_text.splitlines()) + len(plan_lines_text) // 110, 9))
        self._edit.setFixedHeight(min(210, max(96, edit_est * 20 + 16)))
        self._edit.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._edit.setPlaceholderText(
            tr("1. sub-investigation A\n2. sub-investigation B"))
        layout.addWidget(self._edit)

        # 操作区：恢复 | 跳过 | 确认执行
        actions = QHBoxLayout()
        actions.setSpacing(8)
        self._btn_restore = QPushButton(tr("Restore"))
        self._btn_restore.setObjectName("deepPlanRestore")
        self._btn_restore.setCursor(Qt.PointingHandCursor)
        self._btn_restore.clicked.connect(self._on_restore)
        actions.addWidget(self._btn_restore)
        actions.addStretch(1)
        self._btn_skip = QPushButton(tr("Answer Directly"))
        self._btn_skip.setObjectName("deepPlanSkip")
        self._btn_skip.setCursor(Qt.PointingHandCursor)
        self._btn_skip.clicked.connect(self._on_skip)
        actions.addWidget(self._btn_skip)
        self._btn_confirm = QPushButton(tr("Confirm & Execute"))
        self._btn_confirm.setObjectName("deepPlanConfirm")
        self._btn_confirm.setCursor(Qt.PointingHandCursor)
        self._btn_confirm.clicked.connect(self._on_confirm)
        actions.addWidget(self._btn_confirm)
        layout.addLayout(actions)

    def _build_overview_text(self) -> str:
        parts = []
        idx = 0
        for st in self._sub_tasks:
            q = str((st or {}).get("query", "") or "").strip()
            if not q:
                continue
            idx += 1
            line = f"{idx}. {q}"
            rationale = str((st or {}).get("rationale", "") or "").strip()
            if rationale:
                line += f"\n    {rationale}"
            parts.append(line)
        return "\n\n".join(parts)

    # ------------------------------------------------------------- Actions

    def _on_restore(self):
        """把可编辑清单还原为 Agent 最初提出的计划。"""
        self._edit.setPlainText(_numbered_lines(self._sub_tasks))
        logger.debug("DeepPlanCard plan text restored")

    def _on_confirm(self):
        if self._resolved:
            logger.debug("DeepPlanCard confirm ignored: card already resolved.")
            return
        text = "\n".join(
            ln.strip() for ln in self._edit.toPlainText().splitlines() if ln.strip()
        )
        if not text:
            ToastManager().show(tr("The plan is empty; restore or edit it first."), "warning")
            logger.debug("DeepPlanCard confirm rejected: empty plan")
            return
        self._resolved = True
        self._decision = "confirm"
        self._lock_after_decision(tr("Executing..."))
        logger.info(f"DeepPlanCard confirmed: {len(text.splitlines())} sub-task line(s); card locked.")
        # 先冻结再发信号：上层收到时读到的一定是"已落定"的状态
        self.sig_state_changed.emit()
        self.sig_confirm.emit(text)

    def _on_skip(self):
        if self._resolved:
            logger.debug("DeepPlanCard skip ignored: card already resolved.")
            return
        if not self._query:
            ToastManager().show(
                tr("Original query missing; please restate your question."), "warning")
            logger.debug("DeepPlanCard skip rejected: missing original query")
            return
        self._resolved = True
        self._decision = "skip"
        self._lock_after_decision(tr("Answering directly..."))
        logger.info("DeepPlanCard skipped by user; answering directly; card locked.")
        self.sig_state_changed.emit()
        self.sig_skip.emit(self._query)

    def _lock_after_decision(self, action_text: str):
        """决策后锁定整卡：按钮禁用，编辑框转为**只读**。

        编辑框用 ``setReadOnly(True)`` 而不是 ``setEnabled(False)``：后者会让清单文本
        连框选复制都做不到，而冻结后的计划文本正是用户最常需要复制的内容。
        """
        self._btn_confirm.setText(action_text)
        for btn in (self._btn_confirm, self._btn_skip, self._btn_restore):
            btn.setEnabled(False)
            btn.setCursor(Qt.ArrowCursor)
        self._edit.setEnabled(True)
        self._edit.setReadOnly(True)

    # ------------------------------------------------------------------
    # 组件约定：冻结 / 快照 / 恢复（见 card_registry）
    # ------------------------------------------------------------------
    def card_key(self) -> str:
        """去重键与快照匹配键：原始问题文本。"""
        return self._query or "plan"

    def card_state(self) -> dict:
        """导出用户交互结果：决策类型与编辑后的计划文本。"""
        return {
            "decision": self._decision,
            "action": self._btn_confirm.text() if self._resolved else "",
            "plan": self._edit.toPlainText().strip(),
        }

    def restore_state(self, state: dict):
        """回灌交互结果并冻结（历史重放路径）。"""
        state = state or {}
        plan = str(state.get("plan") or "")
        if plan:
            self._edit.setPlainText(plan)
        decision = str(state.get("decision") or "")
        if decision:
            self._resolved = True
            self._decision = decision
            self._lock_after_decision(str(state.get("action") or tr("Resolved")))
        self.freeze()

    def freeze(self):
        """冻结为只读：按钮禁用、计划文本只读但可框选。"""
        self._resolved = True
        self._lock_after_decision(self._btn_confirm.text() or tr("Resolved"))

    # -------------------------------------------------------------- Theme

    def _apply_theme(self):
        tm = ThemeManager()
        bg = tm.color("bg_input")
        border = tm.color("border")
        text_main = tm.color("text_main")
        text_sub = tm.color("text_muted")
        accent = tm.color("accent")
        academic_blue = tm.color("academic_blue")
        card_bg = tm.color("bg_card")
        btn_hover = tm.color("btn_hover")
        font_family = tm.font_family()
        self.setStyleSheet(f"""
            QFrame#deepPlanCard {{
                background: {card_bg};
                border: 1px solid {border};
                border-left: 3px solid {academic_blue};
                border-radius: 8px;
                font-family: '{font_family}';
            }}
            QLabel#deepPlanBadge {{
                background: {academic_blue};
                color: #FFFFFF;
                font-size: 10px;
                font-weight: {strong_weight_css()};
                border-radius: 4px;
                letter-spacing: 0.5px;
            }}
            QLabel#deepPlanTitle {{
                color: {text_main};
                font-size: 13px;
                font-weight: {strong_weight_css()};
            }}
            QLabel#deepPlanHint {{
                color: {text_sub};
                font-size: 11px;
            }}
            QPlainTextEdit#deepPlanQuery {{
                background: transparent;
                color: {text_sub};
                border: none;
                padding: 2px 0px;
                font-size: 11px;
                font-style: italic;
            }}
            QPlainTextEdit#deepPlanOverview {{
                color: {text_main};
                font-size: 12px;
                background: {bg};
                border: 1px dashed {border};
                border-radius: 6px;
                padding: 6px 8px;
            }}
            QPlainTextEdit#deepPlanEdit {{
                background: {bg};
                color: {text_main};
                border: 1px solid {border};
                border-radius: 6px;
                padding: 6px 8px;
                font-size: 12px;
            }}
            QPushButton#deepPlanRestore {{
                background: transparent;
                color: {text_sub};
                font-size: 12px;
                border: 1px solid {border};
                border-radius: 6px;
                padding: 7px 14px;
            }}
            QPushButton#deepPlanRestore:enabled:hover {{
                color: {text_main};
                border-color: {text_sub};
            }}
            QPushButton#deepPlanRestore:disabled {{
                color: {text_sub};
                border-color: {border};
            }}
            QPushButton#deepPlanSkip {{
                background: transparent;
                color: {academic_blue};
                font-size: 12px;
                font-weight: {strong_weight_css()};
                border: 1px solid {academic_blue};
                border-radius: 6px;
                padding: 7px 14px;
            }}
            QPushButton#deepPlanSkip:enabled:hover {{
                background: {bg};
            }}
            QPushButton#deepPlanSkip:disabled {{
                color: {text_sub};
                border-color: {border};
            }}
            QPushButton#deepPlanConfirm {{
                background: {academic_blue};
                color: #FFFFFF;
                font-size: 12px;
                font-weight: {strong_weight_css()};
                border: none;
                border-radius: 6px;
                padding: 7px 16px;
            }}
            QPushButton#deepPlanConfirm:enabled:hover {{
                background: {btn_hover};
            }}
            QPushButton#deepPlanConfirm:disabled {{
                background: {bg};
                color: {text_sub};
                border: 1px solid {border};
            }}
        """)

    def closeEvent(self, event):
        try:
            ThemeManager().theme_changed.disconnect(self._apply_theme)
        except (TypeError, RuntimeError):
            pass
        super().closeEvent(event)
