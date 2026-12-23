"""工作区外本地文件安全写入逐次审批与同轮会合通道（单一事实源）。

安全设计原则
------------
1. **每次写入必须单独审批（零持久授权 / 零目录宽放行）**：
   与 :mod:`src.core.external_read_bridge` 不同，文件写入属于不可逆变更，绝不缓存
   会话级或目录级自动放行。每次 ``write_external_file`` 调用都会生成唯一
   ``request_id`` 并挂起等待用户显式确认。
2. **FIFO 队列化审批**：
   多个连续或并发写入请求在同一对话下按 FIFO 顺序排队，桌面端弹窗与浏览器扩展
   同步展示队列进度（``第 X / Y 项``），支持单条允许/拒绝以及“拒绝全部剩余”。
3. **三要素透明审查（是什么程序 / 要在哪里 / 写什么）**：
   每条审批请求都携带完整、不可篡改的元数据：
   - **是什么程序**：``caller_program``、``caller_component``、``tab_name``、``reason``；
   - **要在哪里**：规范化绝对路径 ``resolved_path``、操作类型 ``action_type``
     （``create`` / ``overwrite`` / ``append``）、原文件大小 ``existing_size_bytes``、
     是否符号链接 ``is_symlink``；
   - **写什么**：``content_bytes``、``line_count``、``content_sha256`` 与内容预览
     ``content_preview``。
4. **高危路径硬拦截**：
   直接拒绝 Scholar Navis 自身配置目录、操作系统核心目录与用户私钥目录，绝不弹窗。
"""

from __future__ import annotations

import hashlib
import logging
import os
import threading
import time
import uuid
from typing import Any, Callable, Dict, List, Optional, Tuple

from src.core import BASE_DIR, safe_io

logger = logging.getLogger("Core.ExternalWriteBridge")

DEFAULT_TIMEOUT = 300.0
_POLL = 0.25
_DEFAULT_REQUEST_ID = "__default__"

MAX_EXTERNAL_WRITE_BYTES = 16 * 1024 * 1024  # 16 MiB
PREVIEW_MAX_CHARS = 4000

VALID_WRITE_MODES = ("write", "append")

_lock = threading.Lock()
#: conversation_id -> {request_id: handle} (FIFO order preserved by dict)
_waiters: Dict[str, Dict[str, Dict[str, Any]]] = {}
#: request_id -> last decision summary (for desktop/browser sync feedback)
_recent_decisions: Dict[str, Dict[str, Any]] = {}


class ExternalWriteError(ValueError):
    """工作区外写入路径校验或写入执行失败。"""


def _blocked_write_roots() -> Tuple[str, ...]:
    """硬禁止外部写入工具触碰的高危目录清单。"""
    roots: List[str] = [
        os.path.realpath(os.path.join(BASE_DIR, "config")),
    ]
    home = os.path.expanduser("~")
    if home:
        for rel in (".ssh", ".gnupg", ".aws", ".kube"):
            roots.append(os.path.realpath(os.path.join(home, rel)))

    if os.name == "nt":
        for env_key in ("WINDIR", "SystemRoot", "ProgramFiles", "ProgramFiles(x86)"):
            val = os.environ.get(env_key)
            if val:
                roots.append(os.path.realpath(val))
    else:
        for sys_dir in ("/etc", "/usr", "/bin", "/sbin", "/boot", "/dev", "/proc", "/sys", "/System", "/nix/store"):
            if os.path.exists(sys_dir):
                roots.append(os.path.realpath(sys_dir))
    return tuple(dict.fromkeys(r for r in roots if r))


def normalize_external_write_path(raw_path: Any) -> Tuple[str, bool]:
    """规范化目标写入路径并执行高危目录硬拦截，返回 ``(resolved_path, is_symlink)``。"""
    text = str(raw_path or "").strip()
    if not text:
        raise ExternalWriteError("Target path must not be empty.")
    if "\x00" in text or any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
        raise ExternalWriteError("Target path contains invalid control characters.")

    if text.lower().startswith("file://"):
        from urllib.parse import unquote, urlparse

        parsed = urlparse(text)
        local = unquote(parsed.path or "")
        if len(local) >= 3 and local[0] == "/" and local[2] == ":" and local[1].isalpha():
            local = local[1:]
        text = local

    expanded = os.path.expanduser(text)
    if not os.path.isabs(expanded):
        raise ExternalWriteError(
            "External write requires an absolute local path (or '~/' home path)."
        )

    is_symlink = os.path.islink(expanded)
    parent_raw = os.path.dirname(expanded) or expanded
    base_name = os.path.basename(expanded)
    if not base_name or base_name in (".", ".."):
        raise ExternalWriteError("Target path must point to a file, not a directory.")

    # 对已存在的父目录做 realpath，防止通过符号链接父目录逃逸到禁区
    resolved_parent = os.path.realpath(parent_raw)
    if is_symlink:
        resolved = os.path.realpath(expanded)
    else:
        resolved = os.path.realpath(os.path.join(resolved_parent, base_name))

    if os.path.isdir(resolved):
        raise ExternalWriteError(f"Target path is an existing directory, not a file: {resolved}")

    norm_expanded = os.path.normpath(expanded)
    for blocked in _blocked_write_roots():
        if (
            resolved == blocked
            or safe_io.ensure_within(blocked, resolved)
            or norm_expanded == blocked
            or norm_expanded.startswith(blocked + os.sep)
        ):
            raise ExternalWriteError(
                f"Writing to protected system/credential location is permanently blocked: {resolved}"
            )
    return resolved, is_symlink


def inspect_write_request(
    raw_path: Any,
    content: Any,
    *,
    mode: str = "write",
    reason: str = "",
    caller_program: str = "Scholar Navis",
    caller_component: str = "AgentRuntime · write_external_file",
    tab_name: str = "",
) -> Dict[str, Any]:
    """校验写入参数并组装「是什么程序 / 要在哪里 / 写什么」三要素审计载荷。"""
    clean_mode = str(mode or "write").strip().lower()
    if clean_mode not in VALID_WRITE_MODES:
        raise ExternalWriteError(f"Invalid write mode '{clean_mode}'. Use 'write' or 'append'.")

    if content is None:
        raise ExternalWriteError("Parameter 'content' is required.")
    text_content = str(content)
    encoded = text_content.encode("utf-8")
    if len(encoded) > MAX_EXTERNAL_WRITE_BYTES:
        raise ExternalWriteError(
            f"Content size ({len(encoded)} bytes) exceeds write limit ({MAX_EXTERNAL_WRITE_BYTES} bytes)."
        )

    resolved, is_symlink = normalize_external_write_path(raw_path)
    exists = os.path.exists(resolved)
    existing_size = 0
    if exists:
        try:
            existing_size = os.path.getsize(resolved)
        except OSError:
            existing_size = 0

    if not exists:
        action_type = "create"
    elif clean_mode == "append":
        action_type = "append"
    else:
        action_type = "overwrite"

    preview_truncated = len(text_content) > PREVIEW_MAX_CHARS
    preview_text = (
        text_content[:PREVIEW_MAX_CHARS] + "\n...[preview truncated]"
        if preview_truncated
        else text_content
    )
    sha256_hex = hashlib.sha256(encoded).hexdigest()

    return {
        # 1. What program (是什么程序)
        "caller_program": str(caller_program or "Scholar Navis").strip(),
        "caller_component": str(caller_component or "write_external_file").strip(),
        "tab_name": str(tab_name or "").strip(),
        "reason": str(reason or "").strip(),
        # 2. Where (要在哪里)
        "raw_path": str(raw_path or "").strip(),
        "resolved_path": resolved,
        "parent_dir": os.path.dirname(resolved) or resolved,
        "name": os.path.basename(resolved) or resolved,
        "mode": clean_mode,
        "action_type": action_type,  # "create" | "overwrite" | "append"
        "exists": exists,
        "existing_size_bytes": existing_size,
        "is_symlink": is_symlink,
        # 3. What content (写什么)
        "content_bytes": len(encoded),
        "line_count": text_content.count("\n") + (1 if text_content else 0),
        "content_sha256": sha256_hex,
        "content_preview": preview_text,
        "preview_truncated": preview_truncated,
    }


def execute_approved_write(resolved_path: str, content: str, *, mode: str = "write") -> Dict[str, Any]:
    """在用户显式批准后执行落盘写入（新建/覆盖走原子写，追加走 UTF-8 追加）。"""
    # 落盘前再次校验路径安全底线，防止 TOCTOU 替换到禁区
    verified_path, _ = normalize_external_write_path(resolved_path)
    clean_mode = str(mode or "write").strip().lower()
    if clean_mode not in VALID_WRITE_MODES:
        raise ExternalWriteError(f"Invalid write mode '{clean_mode}'.")

    parent_dir = os.path.dirname(verified_path)
    if parent_dir:
        os.makedirs(parent_dir, exist_ok=True)

    encoded = str(content).encode("utf-8")
    if len(encoded) > MAX_EXTERNAL_WRITE_BYTES:
        raise ExternalWriteError("Content exceeds write limit.")

    if clean_mode == "append" and os.path.exists(verified_path):
        with open(verified_path, "a", encoding="utf-8", newline="") as fh:
            fh.write(str(content))
    else:
        safe_io.atomic_write_text(verified_path, str(content))

    final_size = os.path.getsize(verified_path)
    sha256_hex = hashlib.sha256(encoded).hexdigest()
    norm_uri = verified_path.replace("\\", "/")
    file_uri = f"file:///{norm_uri}" if not norm_uri.startswith("/") else f"file://{norm_uri}"
    return {
        "status": "success",
        "path": verified_path,
        "file_uri": file_uri,
        "mode": clean_mode,
        "written_bytes": len(encoded),
        "final_size_bytes": final_size,
        "sha256": sha256_hex,
    }


# --------------------------------------------------------------------------- #
#  In-Turn Rendezvous Channel (FIFO per conversation, zero grant caching)
# --------------------------------------------------------------------------- #
def begin(conversation_id: str, metadata: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """为本轮单次写入请求登记挂起槽（支持同一对话 FIFO 并发排队）。"""
    cid = str(conversation_id or "")
    meta = dict(metadata or {})
    req_id = str(meta.get("request_id") or "").strip() or f"ew-{uuid.uuid4().hex[:12]}"
    meta["request_id"] = req_id
    handle = {
        "event": threading.Event(),
        "conversation_id": cid,
        "request_id": req_id,
        "approved": False,
        "note": "",
        "decided_by": "",
        "created_at": time.time(),
        "metadata": meta,
    }
    with _lock:
        bucket = _waiters.setdefault(cid, {})
        bucket[req_id] = handle
    return handle


def wait(
    handle: Dict[str, Any],
    *,
    timeout: float = DEFAULT_TIMEOUT,
    is_cancelled: Optional[Callable[[], bool]] = None,
) -> Tuple[bool, str]:
    """挂起等待用户审批本次写入；返回 ``(approved, note)``。"""
    evt = handle["event"]
    deadline = time.monotonic() + max(0.0, float(timeout))
    while True:
        if evt.wait(timeout=_POLL):
            return bool(handle.get("approved")), str(handle.get("note") or "")
        if is_cancelled is not None and is_cancelled():
            return False, "cancelled"
        if time.monotonic() >= deadline:
            return False, "timeout"


def signal(
    conversation_id: str,
    *,
    approved: bool,
    request_id: Optional[str] = None,
    note: str = "",
    decided_by: str = "desktop",
) -> bool:
    """唤醒指定对话的某条（默认队首）待审批写入请求。"""
    cid = str(conversation_id or "")
    req_key = str(request_id or "").strip()
    with _lock:
        bucket = _waiters.get(cid)
        if not bucket:
            return False
        if req_key:
            handle = bucket.get(req_key)
        else:
            first_key = next(iter(bucket), None)
            handle = bucket.get(first_key) if first_key is not None else None
        if handle is None:
            return False
        actual_req_id = str(handle.get("request_id") or _DEFAULT_REQUEST_ID)
        bucket.pop(actual_req_id, None)
        if not bucket:
            _waiters.pop(cid, None)

        handle["approved"] = bool(approved)
        handle["note"] = str(note or "")
        handle["decided_by"] = str(decided_by or "desktop")
        _recent_decisions[actual_req_id] = {
            "request_id": actual_req_id,
            "conversation_id": cid,
            "approved": bool(approved),
            "note": handle["note"],
            "decided_by": handle["decided_by"],
            "decided_at": time.time(),
        }
        if len(_recent_decisions) > 200:
            oldest = sorted(_recent_decisions, key=lambda k: _recent_decisions[k].get("decided_at", 0))[:50]
            for k in oldest:
                _recent_decisions.pop(k, None)
        handle["event"].set()
        return True


def deny_all_pending(
    conversation_id: str,
    *,
    note: str = "denied remaining write requests",
    decided_by: str = "desktop",
) -> int:
    """一次性拒绝指定对话队列中所有剩余待审批写入请求。"""
    cid = str(conversation_id or "")
    with _lock:
        bucket = _waiters.pop(cid, None)
        if not bucket:
            return 0
        handles = list(bucket.values())
        for h in handles:
            actual_req_id = str(h.get("request_id") or "")
            h["approved"] = False
            h["note"] = str(note or "")
            h["decided_by"] = str(decided_by or "desktop")
            if actual_req_id:
                _recent_decisions[actual_req_id] = {
                    "request_id": actual_req_id,
                    "conversation_id": cid,
                    "approved": False,
                    "note": h["note"],
                    "decided_by": h["decided_by"],
                    "decided_at": time.time(),
                }
            h["event"].set()
        return len(handles)


def cancel_conversation(conversation_id: str, *, message: str = "cancelled") -> int:
    return deny_all_pending(conversation_id, note=message, decided_by="system")


def release(conversation_id: str, handle: Dict[str, Any]) -> None:
    cid = str(conversation_id or "")
    req_id = str((handle or {}).get("request_id") or _DEFAULT_REQUEST_ID)
    with _lock:
        bucket = _waiters.get(cid)
        if bucket and bucket.get(req_id) is handle:
            bucket.pop(req_id, None)
            if not bucket:
                _waiters.pop(cid, None)


def pending(conversation_id: str, request_id: Optional[str] = None) -> bool:
    cid = str(conversation_id or "")
    req_key = str(request_id or "").strip()
    with _lock:
        bucket = _waiters.get(cid)
        if not bucket:
            return False
        if req_key:
            return req_key in bucket
        return bool(bucket)


def get_decision(request_id: str) -> Optional[Dict[str, Any]]:
    key = str(request_id or "").strip()
    if not key:
        return None
    with _lock:
        dec = _recent_decisions.get(key)
        return dict(dec) if isinstance(dec, dict) else None


def list_pending(conversation_id: Optional[str] = None) -> List[Dict[str, Any]]:
    """列出挂起中的写入审批请求（按 FIFO 顺序，含完整三要素元数据）。"""
    cid_filter = None if conversation_id is None else str(conversation_id)
    out: List[Dict[str, Any]] = []
    with _lock:
        for cid, bucket in _waiters.items():
            if cid_filter is not None and cid != cid_filter:
                continue
            handles = list(bucket.values())
            total = len(handles)
            for idx, handle in enumerate(handles, start=1):
                meta = dict(handle.get("metadata") or {})
                out.append({
                    "conversation_id": cid,
                    "request_id": str(handle.get("request_id") or ""),
                    "queue_index": idx,
                    "queue_total": total,
                    "created_at": handle.get("created_at"),
                    **meta,
                })
    return out


__all__ = [
    "DEFAULT_TIMEOUT",
    "ExternalWriteError",
    "MAX_EXTERNAL_WRITE_BYTES",
    "PREVIEW_MAX_CHARS",
    "VALID_WRITE_MODES",
    "begin",
    "cancel_conversation",
    "deny_all_pending",
    "execute_approved_write",
    "get_decision",
    "inspect_write_request",
    "list_pending",
    "normalize_external_write_path",
    "pending",
    "release",
    "signal",
    "wait",
]
