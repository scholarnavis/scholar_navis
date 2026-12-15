"""全文获取的“同轮等待”通道（对话任务 ↔ UI，支持多路并发请求排队）。

为什么需要它
------------
模型在调用 ``request_fulltext`` 之后唯一想要的是“那篇论文的全文”。如果把它做成
“结束本轮 + 用户登录后新起一轮”，模型就丢掉了这一轮的工作记忆（计划、已检索到的
结论、已引用过的来源），续跑只能靠重述重建——信息量必然下降。

因此本模块提供**同轮会合**：任务线程在工具调用里挂起等待，UI 在 PDF 入库后
把结果交回来，模型带着“全文已就绪”的工具结果继续跑完这一轮。上下文、引用注册表、
思考过程全部沿用，不存在“新开一轮”的断层。

并发与队列口径
--------------
* 多路并发工具或 Deep 模式子 Agent 可能在同一轮同时命中多篇付费墙文献；每次请求
  分配独立 ``request_id`` 并在本通道互不覆盖地挂起等待，由 UI 端按 FIFO 顺序依次
  弹窗交接；
* 未传 ``request_id`` 时退回旧的单槽（``"__default__"``），保持自检与旧调用方完全兼容；
* 同一 ``request_id`` 结果槽一旦写入，等待方取走即释放，避免误领；
* 等待方以 0.25 秒粒度轮询，因此“用户点停止”或对话关闭能立即退出，不必等超时；
* 纯内存结构：进程退出即失效，不留任何持久化状态。
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

logger = logging.getLogger("Core.FulltextBridge")

#: 默认最长等待（秒）。用户下载 + 选择文件 + PDF 解析都在里面，给足余量但不无限等。
DEFAULT_TIMEOUT = 900.0
_POLL = 0.25
_DEFAULT_REQUEST_ID = "__default__"

_lock = threading.Lock()
#: conversation_id -> {request_id: handle}（Python dict 保持 FIFO 插入顺序）
_waiters: Dict[str, Dict[str, Dict[str, Any]]] = {}


def begin(
    conversation_id: str,
    request_id: Optional[str] = None,
    metadata: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    """为一个对话（及可选的 ``request_id``）登记等待点；返回句柄。

    传入不同 ``request_id`` 时同一对话允许多个请求同时在队列里等待；同一
    ``request_id``（或均省略走默认槽）重复登记会覆盖并唤醒旧的句柄。
    可选 ``metadata`` 记录论文 DOI/标题/URL/原因，供浏览器扩展通过 HTTP API
    轮询展示并一键提交认证态 PDF 或网页全文。
    """
    cid = str(conversation_id or "")
    if not cid:
        return None
    rid = str(request_id or _DEFAULT_REQUEST_ID)
    meta = dict(metadata) if isinstance(metadata, dict) else {}
    handle = {
        "event": threading.Event(),
        "result": None,
        "started": time.time(),
        "request_id": rid,
        "conversation_id": cid,
        "metadata": {
            "doi": str(meta.get("doi") or "").strip(),
            "title": str(meta.get("title") or "").strip(),
            "url": str(meta.get("url") or "").strip(),
            "reason": str(meta.get("reason") or "").strip(),
            "note": str(meta.get("note") or "").strip(),
        },
    }
    with _lock:
        slots = _waiters.setdefault(cid, {})
        previous = slots.get(rid)
        if previous is not None and not previous["event"].is_set():
            previous["event"].set()
        slots[rid] = handle
    return handle


def release(conversation_id: str, request_id: Optional[str] = None) -> None:
    """注销等待点（等待方退出时调用，幂等）。

    传入 ``request_id`` 时只释放对应条目；省略时唤醒并清理该对话的全部等待点。
    """
    cid = str(conversation_id or "")
    if not cid:
        return
    if request_id is None:
        cancel_conversation(cid, message="released")
        return
    rid = str(request_id)
    with _lock:
        slots = _waiters.get(cid)
        if not slots:
            return
        slots.pop(rid, None)
        if not slots:
            _waiters.pop(cid, None)


def cancel_conversation(conversation_id: str, message: str = "cancelled by the user") -> int:
    """取消并唤醒某个对话下仍在排队的全部全文请求；返回被唤醒的条数。"""
    cid = str(conversation_id or "")
    if not cid:
        return 0
    with _lock:
        slots = _waiters.pop(cid, None) or {}
    woken = 0
    for handle in slots.values():
        event = handle.get("event")
        if event is not None and not event.is_set():
            if handle.get("result") is None:
                handle["result"] = (False, "", str(message or "cancelled"))
            event.set()
            woken += 1
    return woken


def signal(conversation_id: str, ok: bool, path: str = "", message: str = "",
           request_id: Optional[str] = None) -> bool:
    """把结果交给等待方；没有对应等待点时返回 ``False``。"""
    cid = str(conversation_id or "")
    if not cid:
        return False
    with _lock:
        slots = _waiters.get(cid)
        if not slots:
            return False
        handle = None
        if request_id is not None and str(request_id).strip():
            cand = slots.get(str(request_id))
            if cand is not None and not cand["event"].is_set():
                handle = cand
        else:
            cand = slots.get(_DEFAULT_REQUEST_ID)
            if cand is not None and not cand["event"].is_set():
                handle = cand
            else:
                # 兜底：按 FIFO 顺序找最早一个未触发的句柄
                for item in slots.values():
                    if not item["event"].is_set():
                        handle = item
                        break
        if handle is None:
            return False
        handle["result"] = (bool(ok), str(path or ""), str(message or ""))
        handle["event"].set()
    return True


def wait(conversation_id: str, handle: Optional[Dict[str, Any]],
         timeout: float = DEFAULT_TIMEOUT,
         cancel_check: Optional[Callable[[], bool]] = None
         ) -> Tuple[bool, str, str]:
    """阻塞等待结果，返回 ``(ok, path, message)``。

    超时 / 用户取消 / 等待点被替换时返回 ``(False, "", 原因)``：调用方据此把
    “没等到”如实告诉模型，让它用现有证据作答，而不是继续空转。
    """
    if handle is None:
        return False, "", "no wait handle"
    cid = str(conversation_id or "")
    rid = str(handle.get("request_id") or _DEFAULT_REQUEST_ID)
    event: threading.Event = handle["event"]
    deadline = time.time() + max(1.0, float(timeout))
    while True:
        if event.wait(_POLL):
            break
        if cancel_check is not None:
            try:
                if cancel_check():
                    release(cid, request_id=rid)
                    return False, "", "cancelled by the user"
            except Exception:
                pass
        if time.time() > deadline:
            release(cid, request_id=rid)
            return False, "", f"timed out after {float(timeout):g}s"
        with _lock:
            slots = _waiters.get(cid) or {}
            if slots.get(rid) is not handle:
                return False, "", "wait superseded by another request"
    result = handle.get("result")
    release(cid, request_id=rid)
    if not isinstance(result, tuple) or len(result) != 3:
        return False, "", "no result"
    return result  # type: ignore[return-value]


def pending(conversation_id: str, request_id: Optional[str] = None) -> bool:
    """该对话（或指定 request_id）当前是否有人在等全文。"""
    cid = str(conversation_id or "")
    with _lock:
        slots = _waiters.get(cid)
        if not slots:
            return False
        if request_id is not None:
            return str(request_id) in slots
        return bool(slots)


def pending_count(conversation_id: str) -> int:
    """该对话当前排队的全文请求数量。"""
    cid = str(conversation_id or "")
    with _lock:
        return len(_waiters.get(cid) or {})


def _snapshot_handle(cid: str, handle: Dict[str, Any]) -> Dict[str, Any]:
    meta = handle.get("metadata") or {}
    return {
        "conversation_id": cid,
        "request_id": str(handle.get("request_id") or _DEFAULT_REQUEST_ID),
        "doi": str(meta.get("doi") or ""),
        "title": str(meta.get("title") or ""),
        "url": str(meta.get("url") or ""),
        "reason": str(meta.get("reason") or ""),
        "note": str(meta.get("note") or ""),
        "started": float(handle.get("started") or 0.0),
    }


def list_pending(conversation_id: Optional[str] = None) -> List[Dict[str, Any]]:
    """返回指定对话（或全部对话）当前仍在挂起等待的全文请求元数据列表（FIFO 顺序）。"""
    out: List[Dict[str, Any]] = []
    with _lock:
        if conversation_id is not None and str(conversation_id).strip():
            cid = str(conversation_id).strip()
            slots = _waiters.get(cid) or {}
            for handle in slots.values():
                if not handle["event"].is_set():
                    out.append(_snapshot_handle(cid, handle))
        else:
            for cid, slots in _waiters.items():
                for handle in slots.values():
                    if not handle["event"].is_set():
                        out.append(_snapshot_handle(cid, handle))
    return out


def get_pending(
    conversation_id: str,
    request_id: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """查询指定对话下某条（或 FIFO 最早一条）未完成的全文请求元数据。"""
    cid = str(conversation_id or "").strip()
    if not cid:
        return None
    with _lock:
        slots = _waiters.get(cid) or {}
        if request_id is not None and str(request_id).strip():
            cand = slots.get(str(request_id).strip())
            if cand is not None and not cand["event"].is_set():
                return _snapshot_handle(cid, cand)
            return None
        for handle in slots.values():
            if not handle["event"].is_set():
                return _snapshot_handle(cid, handle)
    return None


__all__ = [
    "begin",
    "cancel_conversation",
    "get_pending",
    "list_pending",
    "pending",
    "pending_count",
    "release",
    "signal",
    "wait",
    "DEFAULT_TIMEOUT",
]
