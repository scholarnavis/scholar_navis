"""对话工具（标签页容器）。

一个标签页 = 一个 :class:`~src.tools.chat_conversation.ChatConversation`。本文件只
负责"标签页这件事"，不碰对话内容：

* **标签栏 UI**：新建（SVG 加号）/ 切换 / 改名（双击、F2、右键）/ 关闭
  （标签上的 SVG 关闭按钮、鼠标中键、右键菜单），见
  :class:`~src.ui.components.chat_tabs.ChatTabBar`；
* **懒加载**：标签页的控件在它**第一次被激活**时才构建（建控件 + 回灌历史都不便宜），
  因此开很多标签页不会拖慢启动；未被打开过的标签页，其历史只在导出 / 切换时按需读盘；
* **持久化编排**：标签页清单（id / 名称 / 当前活动）落在
  :mod:`src.core.chat_session` 的 ``tabs.json``；每个标签页的会话由各自的
  ``ChatConversation`` 在轮次边界落盘。关闭标签页 = 丢弃该标签页的快照；关闭
  **最后一个**标签页则退化为"清空该标签页"（见 :meth:`ChatTool._reset_last_tab`）；
* **对外统一入口**：主窗口（"发送到对话"、开发者测试）只跟容器打交道，
  容器把调用转发给当前活动标签页，见下方 ``handle_external_send`` 等方法。

多标签页并发生成
----------------
每个标签页持有自己的 ``TaskManager`` 与气泡，因此多个标签页**可以同时生成回答**，
互不干扰。对外请求速率仍受进程级单例
:data:`src.core.network_worker.global_rate_limiter` 约束 —— 限速是全局的，
标签页（以及将来新增的功能）都共用同一份配额，不会因为"多了标签页"而翻倍。
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Any, Dict, List, Optional

from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import QStackedWidget, QVBoxLayout, QWidget

from src.core import chat_session, workspace_files
from src.core.chat_archive import (DEFAULT_TAB_NAME, TAB_NAME_MAX,
                                  clean_tab_name, validate_tab_name)
from src.core.i18n import tr
from src.tools.base_tool import BaseTool
from src.ui.components.chat_tabs import ChatTabBar
from src.ui.components.toast import ToastManager

logger = logging.getLogger(__name__)


class ChatTool(BaseTool):
    """对话标签页容器（"对话助手"面板的根对象）。"""

    #: 某标签页的历史读盘完成：``(tab_id, messages)``。读盘在工作线程完成，
    #: 信号跨线程排队回主线程后才回灌——主线程只负责建控件与排版。
    _history_ready = Signal(str, object)

    #: 启动后额外预读的标签页数量（不含当前激活页）。预读结果放进
    #: ``tab["messages"]``，切过去时不必再等读盘。上限存在的理由是内存：每个
    #: 标签页的历史正文在渲染前都要整段驻留，全量预读在大历史 + 多标签页时得不偿失。
    _PREFETCH_TAB_LIMIT = 3

    #: 同时进行的读盘线程上限。多个标签页读的是同一个 SQLite 文件，并发过高只会
    #: 互相抢磁盘，反而拖慢首个标签页的可视时间。
    _HISTORY_READ_CONCURRENCY = 2

    def __init__(self):
        super().__init__("Chat Assistant")
        self.widget: Optional[QWidget] = None
        self._tab_bar: Optional[ChatTabBar] = None
        self._stack: Optional[QStackedWidget] = None
        self._shared_model_selector = None
        #: [{"id": str, "name": str, "conv": ChatConversation|None, "messages": list|None}]
        self._tabs: List[Dict[str, Any]] = []
        self._active_id: Optional[str] = None
        self._restored = False
        #: 正在读盘的标签页 id：激活与预读会撞同一页，这里去重（只在主线程读写）。
        self._loading_tabs: set = set()
        #: 读盘并行度闸门：工作线程各自持有，退出时线程为 daemon，不阻塞关闭。
        self._history_read_slot = threading.Semaphore(self._HISTORY_READ_CONCURRENCY)
        self._history_ready.connect(self._on_history_ready)

        # 退出 / 崩溃前把标签页清单刷一遍（各标签页的会话由它们各自的钩子负责）
        chat_session.register_flush_hook(self.flush_tabs_manifest)

    # ------------------------------------------------------------------ #
    #  UI
    # ------------------------------------------------------------------ #
    def get_ui_widget(self) -> QWidget:
        if self.widget:
            return self.widget

        self.widget = QWidget()
        layout = QVBoxLayout(self.widget)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self._tab_bar = ChatTabBar(self.widget)
        self._tab_bar.sig_new_tab.connect(self._on_new_tab_requested)
        self._tab_bar.sig_activated.connect(self.activate_tab)
        self._tab_bar.sig_close_requested.connect(self.close_tab)
        self._tab_bar.sig_close_all_requested.connect(self._on_close_all_tabs_requested)
        self._tab_bar.sig_renamed.connect(self.rename_tab)
        self._tab_bar.sig_toggle_lock_requested.connect(self.toggle_tab_locked)
        self._tab_bar.sig_browser_requested.connect(self.open_tab_browser_page)
        layout.addWidget(self._tab_bar, 0)

        self._stack = QStackedWidget(self.widget)
        layout.addWidget(self._stack, 1)

        self._restore_tabs_once()
        return self.widget

    def set_shared_model_selector(self, selector):
        """绑定主窗口左下角共享模型选择器，供所有对话标签页读取当前主模型配置。"""
        self._shared_model_selector = selector
        for tab in self._tabs:
            conv = tab.get("conv")
            if conv is not None:
                conv.model_selector = selector
                conv._uses_shared_model_selector = selector is not None

    def _on_new_tab_requested(self):
        self.add_tab()

    # ------------------------------------------------------------------ #
    #  标签页清单
    # ------------------------------------------------------------------ #
    def _display_tab_name(self, raw) -> str:
        """标签页名的**唯一**显示口径。

        核心层（快照清单 / 归档 / 迁移）用 :data:`DEFAULT_TAB_NAME` 这个英文常量表示
        "用户没命名过"，而界面要按当前语言显示；用户自己起的名字（包括改名后写回
        清单的名字）则原样保留。翻译只在这里发生一次，避免"新标签页显示默认对话、
        迁移来的却显示 Default Conversation"这类同一物两种说法。
        """
        name = clean_tab_name(raw)
        if not name or name == DEFAULT_TAB_NAME:
            return tr(DEFAULT_TAB_NAME)
        return name

    def _unique_tab_name(self, desired, exclude_id: Optional[str] = None) -> str:
        """标签页名的**唯一化口径**：与现有名称重名时追加 `` (n)``（n 从 1 起）。

        新建、导入、改名、以及恢复清单都走这里，因此界面上永远不可能出现两个同名
        标签（导入两份同样叫"默认对话"的归档，得到的是"默认对话 (1)"、
        "默认对话 (2)"）。注意括号前有一个空格，与 ``TAB_NAME_MAX`` 的截断配合：
        先为后缀留出位置再截断，避免长名字被截回原名而重新撞名。

        :param exclude_id: 不参与重名判定的标签页（复位自身名称时必须传，否则
            它占着自己的旧名字，默认名会被判成重名而多出 `` (1)``）。
        """
        base = self._display_tab_name(desired)
        taken = {tab["name"].casefold() for tab in self._tabs if tab["id"] != exclude_id}
        if base.casefold() not in taken:
            return base

        number = 1
        while True:
            suffix = f" ({number})"
            candidate = clean_tab_name(base[: max(1, TAB_NAME_MAX - len(suffix))] + suffix)
            if candidate.casefold() not in taken:
                logger.info("Tab name %r is taken; using %r instead.", base, candidate)
                return candidate
            number += 1

    def _restore_tabs_once(self):
        """首次建界面时按磁盘清单恢复标签页（只恢复清单，不做任何回灌）。"""
        if self._restored:
            return
        self._restored = True

        active, entries = chat_session.load_manifest()
        for entry in entries:
            # 唯一化也要覆盖"恢复"：老版本或手工改过的清单里可能已经存在重名
            name = self._unique_tab_name(entry["name"])
            locked = bool(entry.get("locked"))
            web_ctx = chat_session.load_tab_payload(entry["id"], "web_guide_context")
            browser_url = self.extract_browser_url(web_ctx)
            self._tabs.append({"id": entry["id"], "name": name, "locked": locked,
                               "browser_url": browser_url,
                               "conv": None, "messages": None})
            self._tab_bar.add_tab_item(entry["id"], name, locked=locked, browser_url=browser_url)

        if not self._tabs:
            # 全新用户：至少有一个标签页，界面永远不处于"没有标签页"的状态
            self.add_tab()
            return
        self.activate_tab(active or self._tabs[0]["id"])
        # 其余标签页的历史并行预读：读盘与首批渲染解耦，切过去时直接可用。
        self._prefetch_other_tabs(self._active_id)

    def _save_manifest(self):
        """把标签页清单（id / 名称 / 活动项）落盘。体积与标签页数相关，可频繁调用。"""
        if not self._tabs:
            return
        chat_session.save_manifest(self._active_id, self._tabs)

    def flush_tabs_manifest(self):
        """退出 / 崩溃前的兜底：保证清单与界面一致（钩子表统一触发）。"""
        self._save_manifest()

    def _find(self, tab_id: Optional[str]) -> Optional[Dict[str, Any]]:
        for tab in self._tabs:
            if tab["id"] == tab_id:
                return tab
        return None

    def tab_count(self) -> int:
        return len(self._tabs)

    def tab_name(self, tab_id: str) -> Optional[str]:
        """标签页显示名；不存在时返回 ``None``（供导出归档写入对话名）。"""
        tab = self._find(str(tab_id or ""))
        return tab["name"] if tab else None

    def is_tab_locked(self, tab_id: str) -> bool:
        """返回指定标签页是否处于锁定状态。"""
        tab = self._find(str(tab_id or ""))
        return bool(tab.get("locked")) if tab else False

    def set_tab_locked(self, tab_id: str, locked: bool, *, silent: bool = False) -> bool:
        """设置标签页锁定状态并持久化；返回设置后的锁定状态。"""
        tab = self._find(str(tab_id or ""))
        if tab is None:
            return False
        new_state = bool(locked)
        if bool(tab.get("locked")) == new_state:
            if self._tab_bar is not None:
                self._tab_bar.set_locked(tab["id"], new_state)
            return new_state
        tab["locked"] = new_state
        if self._tab_bar is not None:
            self._tab_bar.set_locked(tab["id"], new_state)
        self._save_manifest()
        logger.info("Set chat tab %s locked=%s.", tab["id"], new_state)
        if not silent:
            ToastManager().show(
                tr("Tab locked. Unlock it before deleting.") if new_state else tr("Tab unlocked."),
                "info",
            )
        return new_state

    def toggle_tab_locked(self, tab_id: str) -> bool:
        """切换标签页锁定状态。"""
        return self.set_tab_locked(tab_id, not self.is_tab_locked(tab_id))

    @staticmethod
    def extract_browser_url(web_ctx: Any) -> str:
        """从浏览器扩展同步的 ``web_guide_context`` 提取可打开的 HTTP(S) 页面 URL。"""
        if not isinstance(web_ctx, dict) or not web_ctx:
            return ""
        binding = web_ctx.get("tabBinding") if isinstance(web_ctx.get("tabBinding"), dict) else {}
        candidates = (
            binding.get("boundTabUrl"),
            web_ctx.get("topUrl"),
            web_ctx.get("url"),
            web_ctx.get("siteOrigin"),
        )
        for raw in candidates:
            url = str(raw or "").strip()
            if url.lower().startswith(("http://", "https://")):
                return url
        return ""

    def set_tab_browser_url(self, tab_id: str, url: str) -> None:
        """更新标签页关联的浏览器网页 URL 并同步刷新标签栏图标。"""
        tab = self._find(str(tab_id or ""))
        clean = str(url or "").strip()
        if not clean.lower().startswith(("http://", "https://")):
            clean = ""
        if tab is not None:
            tab["browser_url"] = clean
        if self._tab_bar is not None:
            self._tab_bar.set_browser_url(str(tab_id or ""), clean)

    def open_tab_browser_page(self, tab_id: str) -> bool:
        """点击浏览器小图标：直接在系统浏览器中恢复/打开该对话关联的网页标签页。"""
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices

        tid = str(tab_id or "").strip()
        web_ctx = chat_session.load_tab_payload(tid, "web_guide_context") if tid else None
        url = self.extract_browser_url(web_ctx)
        if not url:
            tab = self._find(tid)
            url = str((tab or {}).get("browser_url") or "").strip()
        if not url:
            ToastManager().show(tr("No linked browser page URL found for this tab."), "warning")
            return False
        opened = bool(QDesktopServices.openUrl(QUrl(url)))
        if opened:
            ToastManager().show(tr("Opening linked browser page..."), "info")
        else:
            ToastManager().show(tr("Failed to open linked browser page."), "warning")
        return opened

    # ------------------------------------------------------------------ #
    #  标签页操作
    # ------------------------------------------------------------------ #
    def add_tab(self, name=None, messages=None, activate: bool = True,
                tab_id: Optional[str] = None, tags=None, locked: bool = False) -> str:
        """新建标签页并（默认）激活；返回标签页 id。

        :param messages: 非空时表示该标签页自带历史（导入 / 恢复场景），
            首次激活时直接回灌，不再读盘。
        :param name: 期望的名称；与现有标签重名时自动追加 `` (n)`` 编号
            （见 :meth:`_unique_tab_name`），因此新建 / 导入都拿不到重名标签。
        :param tags: 对话标签（导入的归档可能自带）。一个标签下可以放多个对话，
            一段对话也可以挂多个标签；存储由 :mod:`src.core.chat_session` 负责。
        :param locked: 是否为锁定状态（锁定后禁止关闭/删除，直至手动解锁）。
        """
        tab_id = tab_id or chat_session.new_tab_id()
        display = self._unique_tab_name(name)
        is_locked = bool(locked)
        tab = {
            "id": tab_id,
            "name": display,
            "locked": is_locked,
            "conv": None,
            # 注意：空列表与"无自带历史"语义不同（前者是导入的空对话），统一收敛为 None
            "messages": list(messages) if messages else None,
            "tags": list(tags or []),
        }
        self._tabs.append(tab)
        if self._tab_bar is not None:
            self._tab_bar.add_tab_item(tab_id, display, locked=is_locked)
        if tab["messages"]:
            # 自带历史的标签页（导入）立刻落盘：用户完全可能不激活它就直接退出，
            # 只留在内存里等于白丢一份刚导入的对话。
            chat_session.save_tab(tab_id, tab["messages"], tags=tab["tags"])
        if activate:
            self.activate_tab(tab_id)
        else:
            self._save_manifest()
        return tab_id

    def activate_tab(self, tab_id: str):
        """切换到指定标签页（懒加载：首次激活时构建控件并回灌历史）。"""
        tab = self._find(tab_id)
        if tab is None:
            logger.warning("Ignored activation of unknown tab id: %s", tab_id)
            return
        conv = self._ensure_conversation(tab)
        if conv is None:
            return
        self._stack.setCurrentWidget(conv.get_ui_widget())
        self._active_id = tab_id
        if self._tab_bar is not None:
            self._tab_bar.set_active(tab_id)
        self._save_manifest()

    def close_tab(self, tab_id: str) -> bool:
        """关闭标签页：终止其生成、释放控件、**丢弃**其磁盘快照。

        已锁定的标签页不允许关闭或清空（包括仅剩最后一个标签页的情况），必须先解锁。
        最后一个未锁定标签页不真正移除 —— 退化为 :meth:`_reset_last_tab`。
        """
        tab = self._find(tab_id)
        if tab is None:
            return False
        if tab.get("locked"):
            ToastManager().show(
                tr("This tab is locked. Unlock it first before closing."),
                "warning",
            )
            logger.info("Blocked closing locked chat tab %s.", tab_id)
            return False
        if len(self._tabs) <= 1:
            self._reset_last_tab(tab)
            return True

        index = self._tabs.index(tab)
        self._tabs.remove(tab)

        conv = tab.get("conv")
        if conv is not None:
            try:
                conv.shutdown()
            except Exception as e:      # 关闭标签页失败不应连累其它标签页
                logger.error("Failed to shut down chat tab %s: %s", tab_id, e)
            widget = conv.get_ui_widget()
            if widget is not None:
                self._stack.removeWidget(widget)
                widget.setParent(None)
                widget.deleteLater()

        chat_session.clear_tab(tab_id)
        if self._tab_bar is not None:
            self._tab_bar.remove_tab_item(tab_id)

        if self._active_id == tab_id:
            nxt = self._tabs[min(index, len(self._tabs) - 1)]
            self._active_id = None
            self.activate_tab(nxt["id"])
        self._save_manifest()
        logger.info("Closed chat tab %s (%d tab(s) remaining).", tab_id, len(self._tabs))
        return True

    def _on_close_all_tabs_requested(self):
        """右键菜单「删除所有标签页」入口：二次确认后批量清空全部未锁定标签页。"""
        self.close_all_tabs(confirm=True)

    def _dispose_tab_widget(self, tab: Dict[str, Any]) -> None:
        tid = tab["id"]
        if tab in self._tabs:
            self._tabs.remove(tab)
        conv = tab.get("conv")
        if conv is not None:
            try:
                conv.shutdown()
            except Exception as e:
                logger.error("Failed to shut down chat tab %s during close-all: %s", tid, e)
            widget = conv.get_ui_widget()
            if widget is not None and self._stack is not None:
                self._stack.removeWidget(widget)
                widget.setParent(None)
                widget.deleteLater()
        chat_session.clear_tab(tid)
        if self._tab_bar is not None:
            self._tab_bar.remove_tab_item(tid)

    def close_all_tabs(self, *, confirm: bool = False) -> int:
        """一键删除所有未锁定标签页；返回清理的标签页数。

        * 若全部标签页均已锁定：拒绝删除并提示；
        * 若存在部分已锁定标签页：仅删除未锁定标签页，所有已锁定标签页保持原样；
        * 若无已锁定标签页：与关闭最后一个标签页保持同一不变量，重置为 1 个全新空白默认标签页。
        """
        total = len(self._tabs)
        if total == 0:
            return 0

        locked_tabs = [t for t in self._tabs if t.get("locked")]
        unlocked_tabs = [t for t in self._tabs if not t.get("locked")]

        if not unlocked_tabs:
            ToastManager().show(
                tr("All tabs are locked. Unlock a tab before deleting."),
                "warning",
            )
            logger.info("Blocked close-all: all %d chat tab(s) are locked.", total)
            return 0

        if confirm:
            from PySide6.QtWidgets import QDialog
            from src.ui.components.dialogs.common import StandardDialog

            if locked_tabs:
                msg = tr(
                    "Delete {n} unlocked chat tab(s) and keep {m} locked tab(s)? "
                    "This action cannot be undone."
                ).format(n=len(unlocked_tabs), m=len(locked_tabs))
            else:
                msg = tr(
                    "Delete all {n} chat tab(s) and clear their conversation history? "
                    "A fresh empty tab will be created. This action cannot be undone."
                ).format(n=total)

            dlg = StandardDialog(
                parent=self.widget,
                title=tr("Delete All Tabs"),
                message=msg,
                show_cancel=True,
                width=440,
            )
            if dlg.exec() != QDialog.Accepted:
                return 0

        if locked_tabs:
            deleted = len(unlocked_tabs)
            active_removed = any(t["id"] == self._active_id for t in unlocked_tabs)
            for tab in list(unlocked_tabs):
                self._dispose_tab_widget(tab)
            if active_removed or self._find(self._active_id) is None:
                self._active_id = None
                self.activate_tab(self._tabs[0]["id"])
            else:
                self._save_manifest()
            ToastManager().show(
                tr("Deleted {n} unlocked tab(s); kept {m} locked tab(s).").format(
                    n=deleted, m=len(locked_tabs)
                ),
                "success",
            )
            logger.info("Deleted %d unlocked chat tab(s); kept %d locked tab(s).",
                        deleted, len(locked_tabs))
            return deleted

        # 全部未锁定：保留当前活动标签页（若无则取首个）作为最终复位槽，其余标签页彻底关闭并清理。
        keeper = self._find(self._active_id) or self._tabs[0]
        to_remove = [t for t in list(self._tabs) if t is not keeper]

        for tab in to_remove:
            self._dispose_tab_widget(tab)

        # 复位最后一个保留标签页，保证历史、引用、书签、标签、名称全部回到全新初始态。
        self._reset_last_tab(keeper)
        if total > 1:
            ToastManager().show(tr("Deleted all {n} tab(s).").format(n=total), "success")
        logger.info("Deleted all %d chat tab(s); reset to fresh default tab %s.", total, keeper["id"])
        return total

    def _reset_last_tab(self, tab: Dict[str, Any]):
        """关闭最后一个标签页时的等价动作：清空会话并把名称恢复为默认值。

        清理**只走** ``ChatConversation.clear_chat_history``（与输入区"清空"按钮
        同一条路径），不在这里另写一份：取消生成、清历史、删快照、清引用编号、
        清书签与搜索命中、解锁输入框都由它负责。
        """
        tab_id = tab["id"]
        logger.info("Closing the last chat tab %s: clearing it instead of removing it.",
                    tab_id)
        # 读盘尚未回来就作废：清空之后再把旧快照灌回来，用户会看到"清空了又回来了"。
        # 置空列表表示"已读且为空"，后续激活不会再读盘。
        tab["messages"] = []
        conv = tab.get("conv")
        if conv is not None:
            try:
                conv.clear_chat_history()
            except Exception as e:      # 清理失败也要把名称与标签复位，别停在半旧状态
                logger.error("Failed to clear chat history of tab %s: %s", tab_id, e)
        else:
            # 从未激活过的标签页没有控件，内容只在内存清单与磁盘快照里
            chat_session.clear_tab(tab_id)
            ToastManager().show(tr("Chat history cleared."), "success")

        # 释放工作目录归属标记：下次 AI 读写工作目录时会先清理旧目录内容。
        workspace_files.release_conversation_workspace(
            tab_name=tab["name"], conversation_id=tab_id
        )
        # 对话标签随会话一起清掉：数据库侧的标签关系已由 clear_tab 删除，容器内存里
        # 的这份若不跟着复位，"导出全部"会写出指向已不存在关系的旧标签。
        tab["tags"] = []
        # 复位时把自己排除在重名判定之外，否则它占着旧名字，默认名会被判成重名
        tab["name"] = self._unique_tab_name(DEFAULT_TAB_NAME, exclude_id=tab_id)
        if self._tab_bar is not None:
            self._tab_bar.set_name(tab_id, tab["name"])
        if self._active_id != tab_id:
            # 只剩下这一个标签页，它必须是活动页；激活时按清理后的内容重建视图
            self.activate_tab(tab_id)
        self._save_manifest()
        logger.info("Last chat tab %s reset to %r.", tab_id, tab["name"])

    def rename_tab(self, tab_id: str, name: str):
        """重命名标签页。

        * 输入为空：放弃改名并恢复当前名称；
        * 包含 Windows / Linux / macOS 路径非法字符（\\ / : * ? " < > |）或保留名：拒绝并提示；
        * 与其他已打开标签页同名（不区分大小写）：拒绝并提示，程序内不允许同时存在同名标签。
        """
        tab = self._find(tab_id)
        if tab is None:
            return
        raw = str(name or "")
        if not raw.strip():
            if self._tab_bar is not None:
                self._tab_bar.set_name(tab_id, tab["name"])
            return
        ok, normalized, err_code = validate_tab_name(raw)
        if not ok:
            if self._tab_bar is not None:
                self._tab_bar.set_name(tab_id, tab["name"])
            if err_code in ("invalid_chars", "reserved"):
                ToastManager().show(
                    tr('Tab name cannot contain path characters (\\ / : * ? " < > |) or reserved names.'),
                    "warning",
                )
            return
        display = self._display_tab_name(normalized)
        if display == tab["name"]:
            if self._tab_bar is not None:
                self._tab_bar.set_name(tab_id, tab["name"])
            return
        # 程序内不允许同时出现 2 个同名标签（跨平台不区分大小写判定）
        taken = {t["name"].casefold() for t in self._tabs if t["id"] != tab_id}
        if display.casefold() in taken:
            if self._tab_bar is not None:
                self._tab_bar.set_name(tab_id, tab["name"])
            ToastManager().show(tr("A tab with this name already exists."), "warning")
            return
        tab["name"] = display
        if self._tab_bar is not None:
            self._tab_bar.set_name(tab_id, display)
        self._save_manifest()
        logger.info("Renamed chat tab %s to %r.", tab_id, display)

    def _ensure_conversation(self, tab: Dict[str, Any]):
        """取得（必要时构建）标签页对应的会话对象。"""
        conv = tab.get("conv")
        if conv is not None:
            return conv
        if self._stack is None:
            return None

        from src.tools.chat_conversation import ChatConversation

        conv = ChatConversation(tab["id"], self)
        if self._shared_model_selector is not None:
            conv.model_selector = self._shared_model_selector
            conv._uses_shared_model_selector = True
        self._stack.addWidget(conv.get_ui_widget())
        tab["conv"] = conv

        messages = tab.pop("messages", None)
        if messages is None:
            # 读盘不在主线程做：SQLite 打开 + 逐行解压在大历史上是肉眼可见的卡顿，
            # 而且发生在遮罩有机会出现之前——用户看到的是"点开先僵一下，再开始转"。
            # 先盖遮罩再后台读，读完经信号回主线程分片回灌。
            self._request_history(tab, conv)
            return conv
        if messages:
            # 延后一拍：先让本标签页完成首帧，再回灌历史（纯渲染，不发任何请求）
            QTimer.singleShot(0, lambda c=conv, m=messages: c.load_messages(m))
        return conv

    # ------------------------------------------------------------------ #
    #  历史读盘：工作线程取数，主线程拼装
    # ------------------------------------------------------------------ #
    def _prefetch_other_tabs(self, active_id: Optional[str]) -> None:
        """启动后预读其余标签页的历史（不建控件）。

        切标签页时的等待几乎全在读盘；提前并发读回来放进 ``tab["messages"]``，
        激活时直接进入分片回灌。只读最近若干个（见
        :attr:`_PREFETCH_TAB_LIMIT`），其余标签页在首次激活时按需后台读。
        """
        pending = [t for t in self._tabs
                   if t["id"] != active_id
                   and t.get("conv") is None
                   and t.get("messages") is None]
        for tab in pending[:self._PREFETCH_TAB_LIMIT]:
            self._request_history(tab)

    def _request_history(self, tab: Dict[str, Any], conv=None) -> None:
        """为一个标签页发起历史读盘。

        :param conv: 已构建的会话对象；为 ``None`` 时是纯预读（无控件可盖遮罩）。
        """
        tab_id = tab["id"]
        if tab_id in self._loading_tabs:
            return
        self._loading_tabs.add(tab_id)
        if conv is not None:
            # 遮罩必须先于数据出现：等待的是读盘，不是渲染。
            try:
                conv.show_history_loading()
            except Exception as e:
                logger.warning("Failed to show history loading for tab %s: %s", tab_id, e)
        threading.Thread(target=self._read_history_worker, args=(tab_id,),
                         name=f"chat-history-{tab_id[:8]}", daemon=True).start()

    def discard_history_read(self, tab_id: str) -> None:
        """作废某标签页正在进行的读盘（清空历史时调用）。

        读盘发生在工作线程，结果回来时无从判断"用户是否已经清空过"；这里把该页
        标记为"已读且为空"，迟到的快照会因 ``messages is not None`` 被丢弃，避免
        "清空了又回来了"。
        """
        tab = self._find(tab_id)
        if tab is None:
            return
        self._loading_tabs.discard(tab_id)
        if tab.get("messages") is None:
            tab["messages"] = []

    def _read_history_worker(self, tab_id: str) -> None:
        """工作线程：只读盘，不碰任何控件。

        ``chat_session.load_tab`` 每次调用自带连接（用完即关），跨线程安全；
        并发由 :attr:`_history_read_slot` 限制。
        """
        with self._history_read_slot:
            started = time.perf_counter()
            try:
                messages = chat_session.load_tab(tab_id)
            except Exception:
                logger.exception("History read failed for tab %s.", tab_id)
                messages = []
            elapsed = (time.perf_counter() - started) * 1000.0
        logger.info("History read for tab %s: %d message(s) in %.1f ms.",
                    tab_id, len(messages), elapsed)
        self._history_ready.emit(tab_id, messages)

    def _on_history_ready(self, tab_id: str, messages) -> None:
        """读盘结果回到主线程：交给对应标签页分片回灌。"""
        self._loading_tabs.discard(tab_id)
        tab = self._find(tab_id)
        if tab is None:
            logger.info("History for tab %s discarded: the tab is gone.", tab_id)
            return
        if tab.get("messages") is not None:
            # 读盘期间该页被清空 / 已被别的路径填充：磁盘快照已不适用，丢弃本次结果。
            logger.info("History for tab %s superseded; discarded.", tab_id)
            return
        conv = tab.get("conv")
        if conv is None:
            tab["messages"] = list(messages or [])
            return
        if getattr(conv, "_closed", False):
            return
        conv.load_messages(list(messages or []))

    # ------------------------------------------------------------------ #
    #  导出 / 导入：供标签页内的 mixin 回调
    # ------------------------------------------------------------------ #
    def _tab_messages(self, tab: Dict[str, Any]) -> List[Dict[str, Any]]:
        """取某标签页的消息（**不**为它构建控件）。

        已打开过的标签页直接用内存里的历史；从未打开过的直接读磁盘快照 ——
        "导出全部"因此不需要先把每个标签页都渲染一遍。
        """
        conv = tab.get("conv")
        if conv is not None:
            sync_cards = getattr(conv, "_sync_all_bubble_cards", None)
            if callable(sync_cards):
                sync_cards()
            sync_imgs = getattr(conv, "_sync_all_bubble_remote_images", None)
            if callable(sync_imgs):
                sync_imgs()
            return list(getattr(conv, "history", []) or [])
        messages = tab.get("messages")
        if messages is not None:
            return list(messages)
        return chat_session.load_tab(tab["id"])

    def collect_tabs_payload(self) -> List[Dict[str, Any]]:
        """汇总所有标签页的消息、标签与网页引导上下文，供"导出全部标签页"写出无损归档。"""
        out = []
        for tab in self._tabs:
            item = {
                "id": tab["id"],
                "name": tab["name"],
                "locked": bool(tab.get("locked")),
                "tags": tab.get("tags") or chat_session.load_tab_tags(tab["id"]),
                "messages": self._tab_messages(tab),
            }
            web_ctx = chat_session.load_tab_payload(tab["id"], "web_guide_context")
            if isinstance(web_ctx, dict) and web_ctx:
                item["web_guide_context"] = web_ctx
            out.append(item)
        return out


    def import_tabs(self, tabs, *, include_workspace_files: bool = True) -> int:
        """把导入的多个标签页各建成一个新标签页，返回实际创建的数量。

        刻意**不覆盖**任何现有对话：多标签页归档往往来自另一台机器 / 另一次会话，
        覆盖当前内容是不可逆的破坏。名称沿用归档里的（缺失时回落"默认对话"，
        解析侧已归一），首个新建标签页自动激活。
        """
        from src.core.chat_archive import (
            remap_attachment_paths,
            restore_tab_workspace_files,
        )

        created = 0
        restored_ws_total = 0
        first: Optional[str] = None
        for raw in tabs or []:
            if not isinstance(raw, dict):
                continue
            messages = [m for m in (raw.get("messages") or []) if isinstance(m, dict)]
            if not messages:
                continue
            tab_id = self.add_tab(name=raw.get("name"), messages=messages,
                                  activate=False, tags=raw.get("tags"),
                                  locked=bool(raw.get("locked")))
            tab_entry = self._find(tab_id)
            effective_name = (tab_entry or {}).get("name") or raw.get("name") or ""
            if include_workspace_files and raw.get("workspace_files_entries"):
                cnt, ws_remap = restore_tab_workspace_files(
                    raw,
                    tab_name=str(effective_name),
                    conversation_id=tab_id,
                )
                restored_ws_total += cnt
                if ws_remap:
                    remap_attachment_paths(messages, ws_remap)
                    chat_session.save_tab(tab_id, messages, name=str(effective_name))
            else:
                raw.pop("workspace_files_entries", None)
            web_ctx = raw.get("web_guide_context")
            if isinstance(web_ctx, dict) and web_ctx:
                chat_session.save_tab_payload(tab_id, "web_guide_context", web_ctx)
                self.set_tab_browser_url(tab_id, self.extract_browser_url(web_ctx))
            if first is None:
                first = tab_id
            created += 1

        if first is not None:
            self.activate_tab(first)
        self._last_import_workspace_restored = restored_ws_total
        logger.info("Imported %d conversation(s) as new chat tab(s) (workspace_files=%d).",
                    created, restored_ws_total)
        return created

    # ------------------------------------------------------------------ #
    #  对外统一入口：一律转发给当前活动标签页
    # ------------------------------------------------------------------ #
    def _active_conversation(self):
        tab = self._find(self._active_id) if self._active_id else None
        if tab is None and self._tabs:
            tab = self._tabs[0]
        if tab is None:
            return None
        return self._ensure_conversation(tab)

    def handle_external_send(self, context_text, prompt_text=""):
        conv = self._active_conversation()
        if conv is not None:
            conv.handle_external_send(context_text, prompt_text)

    def handle_external_send_with_mcp(self, context_text, prompt_text, target_tag):
        conv = self._active_conversation()
        if conv is not None:
            conv.handle_external_send_with_mcp(context_text, prompt_text, target_tag)

    def process_send(self, text, display_text=None):
        conv = self._active_conversation()
        if conv is not None:
            conv.process_send(text, display_text)

    def process_attached_files(self, items):
        conv = self._active_conversation()
        if conv is not None:
            conv.process_attached_files(items)

    def show_dev_note(self, text):
        conv = self._active_conversation()
        return conv.show_dev_note(text) if conv is not None else None

    def inject_dev_demo(self, user_text, ai_text, references=None):
        conv = self._active_conversation()
        if conv is None:
            return None
        return conv.inject_dev_demo(user_text, ai_text, references=references)
