"""工作区外本地文件只读授权与同轮会合通道（单一事实源）。

职责划分
--------
1. **同轮会合通道（桌面端弹窗 ↔ 浏览器扩展授权卡 ↔ Agent 后台线程）**：
   模型调用 ``read_external_file`` 或 ``list_external_directory`` 时，若目标路径尚未在
   当前对话获得只读授权，任务线程在此挂起等待；桌面端弹窗与浏览器扩展同步收到同一条
   待授权记录，任意一端点击「仅本次允许 / 本对话允许此文件 / 本对话允许此目录 / 拒绝」
   即刻唤醒挂起线程，另一端自动关闭弹窗并同步最新授权状态。
2. **同步只读授权表（Session Grants）**：
   记录用户在本会话已批准的只读文件或目录（``session_file`` / ``session_dir``），同时
   通过 ``grants_version`` 同步给桌面端与浏览器扩展，支持随时撤销（``revoke_grant``）。
3. **严格只读与安全底线**：
   - 仅提供只读内容读取（UTF-8 文本、PDF、DOCX）与只读目录列举，绝不提供写入/删除；
   - 硬拦截应用自身敏感密钥文件（``<BASE_DIR>/config/secrets.json``）；
   - ``realpath`` 归一化后比对目录前缀（``safe_io.ensure_within``），避免符号链接绕过目录授权。
"""

from __future__ import annotations

import logging
import os
import threading
import time
import uuid
from typing import Any, Callable, Dict, List, Optional, Tuple

from src.core import BASE_DIR, safe_io, workspace_files

logger = logging.getLogger("Core.ExternalReadBridge")

DEFAULT_TIMEOUT = 300.0
_POLL = 0.25
_DEFAULT_REQUEST_ID = "__default__"

SCOPE_ONCE = "once"
SCOPE_SESSION_FILE = "session_file"
SCOPE_SESSION_DIR = "session_dir"
SCOPE_DENIED = "denied"
VALID_APPROVAL_SCOPES = (SCOPE_ONCE, SCOPE_SESSION_FILE, SCOPE_SESSION_DIR)

MAX_EXTERNAL_READ_BYTES = 32 * 1024 * 1024  # 32 MiB
DEFAULT_READ_MAX_CHARS = 20_000
MAX_DIR_ENTRIES = 200

_lock = threading.Lock()
#: conversation_id -> {request_id: handle} (FIFO order preserved by dict)
_waiters: Dict[str, Dict[str, Dict[str, Any]]] = {}
#: conversation_id -> list[grant_dict]
_grants: Dict[str, List[Dict[str, Any]]] = {}
#: conversation_ids already hydrated from persisted tab_payloads in this process
_hydrated_grant_cids: set[str] = set()
#: request_id -> last decision summary (for desktop/browser sync feedback)
_recent_decisions: Dict[str, Dict[str, Any]] = {}
_grants_version: int = 0
_GRANTS_PAYLOAD_KEY = "external_read_grants"


class ExternalReadError(ValueError):
    """工作区外路径校验或只读访问失败。"""


def _bump_grants_version_locked() -> int:
    global _grants_version
    _grants_version += 1
    return _grants_version


def get_grants_version() -> int:
    with _lock:
        return _grants_version


def _blocked_secret_paths() -> Tuple[str, ...]:
    """硬禁止通过外部只读工具读取应用自身密钥文件。"""
    cfg_dir = os.path.realpath(os.path.join(BASE_DIR, "config"))
    return (
        os.path.realpath(os.path.join(cfg_dir, "secrets.json")),
    )


def normalize_external_path(raw_path: Any) -> str:
    """规范化用户或模型提供的本地路径（展开 ``~`` 与 ``realpath``），并校验基本安全性。"""
    text = str(raw_path or "").strip()
    if not text:
        raise ExternalReadError("Path must not be empty.")
    if "\x00" in text or any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
        raise ExternalReadError("Path contains invalid control characters.")

    # 兼容 file:// URI 写法
    if text.lower().startswith("file://"):
        from urllib.parse import unquote, urlparse

        parsed = urlparse(text)
        local = unquote(parsed.path or "")
        if len(local) >= 3 and local[0] == "/" and local[2] == ":" and local[1].isalpha():
            local = local[1:]
        text = local

    expanded = os.path.expanduser(text)
    if not os.path.isabs(expanded):
        raise ExternalReadError(
            "External read tools require an absolute local path (or '~/' home path)."
        )

    real = os.path.realpath(expanded)
    for blocked in _blocked_secret_paths():
        if real == blocked or safe_io.ensure_within(blocked, real):
            raise ExternalReadError(
                "Access to Scholar Navis internal secrets file is permanently blocked."
            )
    return real


def inspect_target(raw_path: Any, *, expect_dir: bool = False) -> Dict[str, Any]:
    """校验路径存在性与类型，返回用于授权弹窗展示的元数据。"""
    expanded_raw = os.path.expanduser(str(raw_path or "").strip())
    is_symlink = os.path.islink(expanded_raw) if expanded_raw else False
    real = normalize_external_path(raw_path)

    if not os.path.exists(real):
        raise ExternalReadError(f"Path does not exist: {real}")

    is_dir = os.path.isdir(real)
    if expect_dir and not is_dir:
        raise ExternalReadError(f"Target path is not a directory: {real}")
    if not expect_dir and is_dir:
        raise ExternalReadError(
            f"Target path is a directory, not a file: {real}. Use list_external_directory instead."
        )

    size_bytes = 0
    if not is_dir:
        try:
            size_bytes = os.path.getsize(real)
        except OSError:
            size_bytes = 0
        if size_bytes > MAX_EXTERNAL_READ_BYTES:
            raise ExternalReadError(
                f"File size ({size_bytes} bytes) exceeds read-only limit ({MAX_EXTERNAL_READ_BYTES} bytes)."
            )

    parent_dir = real if is_dir else (os.path.dirname(real) or real)
    return {
        "raw_path": str(raw_path or "").strip(),
        "resolved_path": real,
        "parent_dir": parent_dir,
        "name": os.path.basename(real) or real,
        "target_type": "directory" if is_dir else "file",
        "size_bytes": size_bytes,
        "is_symlink": is_symlink,
    }


# --------------------------------------------------------------------------- #
#  Synchronized Read-Only Grants Store
# --------------------------------------------------------------------------- #
def _path_covered_by_grant(scope: str, grant_path: str, candidate_path: str) -> bool:
    if not grant_path or not candidate_path:
        return False
    gpath = os.path.realpath(grant_path)
    target = os.path.realpath(candidate_path)
    if scope == SCOPE_SESSION_FILE:
        return target == gpath
    if scope == SCOPE_SESSION_DIR:
        return target == gpath or safe_io.ensure_within(gpath, target)
    return False


def _persist_grants_best_effort(cid: str, grants_snapshot: List[Dict[str, Any]]) -> None:
    """Persist per-conversation read-only grants in chat_store tab_payloads (best-effort)."""
    try:
        from src.core import chat_session

        if not chat_session.is_valid_tab_id(cid):
            return
        chat_session.save_tab_payload(cid, _GRANTS_PAYLOAD_KEY, grants_snapshot)
    except Exception as exc:
        logger.debug("External read grants persistence skipped for %s: %s", cid, exc)


def _ensure_grants_loaded_locked(cid: str) -> List[Dict[str, Any]]:
    """Lazy-load persisted session grants for ``cid`` once per process."""
    if cid in _hydrated_grant_cids:
        return _grants.get(cid) or []
    _hydrated_grant_cids.add(cid)
    if cid in _grants:
        return _grants[cid]
    try:
        from src.core import chat_session

        if not chat_session.is_valid_tab_id(cid):
            return []
        raw = chat_session.load_tab_payload(cid, _GRANTS_PAYLOAD_KEY)
        if not isinstance(raw, list) or not raw:
            return []
        loaded: List[Dict[str, Any]] = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            scope = str(item.get("scope") or "").strip().lower()
            raw_path = str(item.get("path") or "").strip()
            if scope not in (SCOPE_SESSION_FILE, SCOPE_SESSION_DIR) or not raw_path:
                continue
            real_path = os.path.realpath(raw_path)
            loaded.append({
                "grant_id": str(item.get("grant_id") or f"gr_{uuid.uuid4().hex[:10]}"),
                "conversation_id": cid,
                "scope": scope,
                "target_type": "directory" if scope == SCOPE_SESSION_DIR else "file",
                "path": real_path,
                "name": str(item.get("name") or os.path.basename(real_path) or real_path),
                "read_only": True,
                "decided_by": str(item.get("decided_by") or "desktop"),
                "granted_at": float(item.get("granted_at") or time.time()),
            })
        if loaded:
            _grants[cid] = loaded
            return loaded
    except Exception as exc:
        logger.debug("External read grants hydration skipped for %s: %s", cid, exc)
    return []


def _record_grant_locked(
    cid: str,
    *,
    scope: str,
    resolved_path: str,
    parent_dir: str,
    decided_by: str,
) -> Optional[Dict[str, Any]]:
    if scope not in (SCOPE_SESSION_FILE, SCOPE_SESSION_DIR):
        return None
    _ensure_grants_loaded_locked(cid)
    raw_target = parent_dir if scope == SCOPE_SESSION_DIR else resolved_path
    target_path = os.path.realpath(raw_target) if raw_target else ""
    if not target_path:
        return None
    target_type = "directory" if scope == SCOPE_SESSION_DIR else "file"
    grants = _grants.setdefault(cid, [])
    for existing in grants:
        if os.path.realpath(str(existing.get("path") or "")) == target_path and existing["scope"] == scope:
            existing["path"] = target_path
            existing["granted_at"] = time.time()
            existing["decided_by"] = decided_by
            _bump_grants_version_locked()
            return dict(existing)

    grant = {
        "grant_id": f"gr_{uuid.uuid4().hex[:10]}",
        "conversation_id": cid,
        "scope": scope,
        "target_type": target_type,
        "path": target_path,
        "name": os.path.basename(target_path) or target_path,
        "read_only": True,
        "decided_by": str(decided_by or "desktop"),
        "granted_at": time.time(),
    }
    grants.append(grant)
    _bump_grants_version_locked()
    return dict(grant)


def is_authorized(conversation_id: str, resolved_path: str) -> Optional[Dict[str, Any]]:
    """检查 ``resolved_path`` 是否已在本对话的只读授权表中被覆盖；命中返回对应 grant。"""
    cid = str(conversation_id or "").strip()
    if not cid or not resolved_path:
        return None
    target = os.path.realpath(resolved_path)
    with _lock:
        grants = list(_ensure_grants_loaded_locked(cid))
    for grant in grants:
        gpath = str(grant.get("path") or "")
        gscope = str(grant.get("scope") or "")
        if _path_covered_by_grant(gscope, gpath, target):
            return dict(grant)
    return None


def list_grants(conversation_id: Optional[str] = None) -> List[Dict[str, Any]]:
    """返回指定对话（或全部对话）当前生效的只读授权列表。"""
    with _lock:
        if conversation_id is not None and str(conversation_id).strip():
            cid = str(conversation_id).strip()
            return [dict(g) for g in _ensure_grants_loaded_locked(cid)]
        out: List[Dict[str, Any]] = []
        for items in _grants.values():
            out.extend(dict(g) for g in items)
        return out


def revoke_grant(conversation_id: str, grant_id: Optional[str] = None) -> int:
    """撤销某条（或该对话全部）只读授权；返回被撤销的条数。"""
    cid = str(conversation_id or "").strip()
    if not cid:
        return 0
    snapshot: Optional[List[Dict[str, Any]]] = None
    with _lock:
        _ensure_grants_loaded_locked(cid)
        items = _grants.get(cid)
        if not items:
            return 0
        if not grant_id:
            removed = len(items)
            _grants.pop(cid, None)
            snapshot = []
        else:
            before = len(items)
            kept = [g for g in items if g.get("grant_id") != str(grant_id)]
            removed = before - len(kept)
            if kept:
                _grants[cid] = kept
                snapshot = [dict(g) for g in kept]
            else:
                _grants.pop(cid, None)
                snapshot = []
        if removed > 0:
            _bump_grants_version_locked()
    if removed > 0 and snapshot is not None:
        _persist_grants_best_effort(cid, snapshot)
    return removed


def clear_all_state() -> None:
    """清空全部挂起与授权（主要用于测试隔离）。"""
    with _lock:
        for slots in _waiters.values():
            for handle in slots.values():
                ev = handle.get("event")
                if ev is not None and not ev.is_set():
                    handle["result"] = (False, SCOPE_DENIED, "cleared")
                    ev.set()
        _waiters.clear()
        _grants.clear()
        _hydrated_grant_cids.clear()
        _recent_decisions.clear()
        _bump_grants_version_locked()


def get_decision(request_id: str) -> Optional[Dict[str, Any]]:
    """查询某条请求最近一次授权结果（桌面端或浏览器端同步提示用）。"""
    rid = str(request_id or "").strip()
    if not rid:
        return None
    with _lock:
        dec = _recent_decisions.get(rid)
        return dict(dec) if dec else None


# --------------------------------------------------------------------------- #
#  In-Turn Wait / Signal Bridge
# --------------------------------------------------------------------------- #
def begin(
    conversation_id: str,
    request_id: Optional[str] = None,
    metadata: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    cid = str(conversation_id or "").strip()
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
            "path": str(meta.get("resolved_path") or meta.get("path") or "").strip(),
            "parent_dir": str(meta.get("parent_dir") or "").strip(),
            "name": str(meta.get("name") or "").strip(),
            "target_type": str(meta.get("target_type") or "file").strip(),
            "operation": str(meta.get("operation") or "read_file").strip(),
            "reason": str(meta.get("reason") or "").strip(),
            "size_bytes": int(meta.get("size_bytes") or 0),
            "is_symlink": bool(meta.get("is_symlink")),
            "tab_name": str(meta.get("tab_name") or "").strip(),
            "read_only": True,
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
    cid = str(conversation_id or "").strip()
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
    cid = str(conversation_id or "").strip()
    if not cid:
        return 0
    with _lock:
        slots = _waiters.pop(cid, None) or {}
    woken = 0
    for handle in slots.values():
        ev = handle.get("event")
        if ev is not None and not ev.is_set():
            if handle.get("result") is None:
                handle["result"] = (False, SCOPE_DENIED, str(message or "cancelled"))
            ev.set()
            woken += 1
    return woken


def signal(
    conversation_id: str,
    approved: bool,
    *,
    scope: str = SCOPE_ONCE,
    message: str = "",
    request_id: Optional[str] = None,
    decided_by: str = "desktop",
) -> bool:
    """提交授权决定并立即唤醒等待中的任务线程；批准会话级范围时同步登记到授权表。"""
    cid = str(conversation_id or "").strip()
    if not cid:
        return False

    norm_scope = str(scope or SCOPE_ONCE).strip().lower()
    if not approved:
        norm_scope = SCOPE_DENIED
    elif norm_scope not in VALID_APPROVAL_SCOPES:
        norm_scope = SCOPE_ONCE

    with _lock:
        slots = _waiters.get(cid)
        if not slots:
            return False
        handle = None
        if request_id is not None and str(request_id).strip():
            cand = slots.get(str(request_id).strip())
            if cand is not None and not cand["event"].is_set():
                handle = cand
        else:
            cand = slots.get(_DEFAULT_REQUEST_ID)
            if cand is not None and not cand["event"].is_set():
                handle = cand
            else:
                for item in slots.values():
                    if not item["event"].is_set():
                        handle = item
                        break
        if handle is None:
            return False

        meta = handle.get("metadata") or {}
        recorded_grant = None
        grants_snapshot: Optional[List[Dict[str, Any]]] = None
        if approved and norm_scope in (SCOPE_SESSION_FILE, SCOPE_SESSION_DIR):
            recorded_grant = _record_grant_locked(
                cid,
                scope=norm_scope,
                resolved_path=str(meta.get("path") or ""),
                parent_dir=str(meta.get("parent_dir") or meta.get("path") or ""),
                decided_by=decided_by,
            )
            if recorded_grant is not None:
                grants_snapshot = [dict(g) for g in (_grants.get(cid) or [])]

        rid = str(handle.get("request_id") or _DEFAULT_REQUEST_ID)
        _recent_decisions[rid] = {
            "request_id": rid,
            "conversation_id": cid,
            "approved": bool(approved),
            "scope": norm_scope,
            "decided_by": str(decided_by or "desktop"),
            "decided_at": time.time(),
        }

        note = str(message or "").strip() or (
            f"approved ({norm_scope}) via {decided_by}" if approved else f"denied via {decided_by}"
        )
        handle["result"] = (bool(approved), norm_scope, note)
        handle["event"].set()

        # When the user approves a directory (or file) for the session, immediately auto-approve
        # and wake any other concurrently queued waiters in the same conversation that are now
        # covered by the grant — preventing repetitive popups for parallel tool calls in that dir.
        if recorded_grant is not None:
            gscope = str(recorded_grant.get("scope") or "")
            gpath = str(recorded_grant.get("path") or "")
            for other_rid, other_handle in list(slots.items()):
                if other_handle is handle or other_handle["event"].is_set():
                    continue
                other_meta = other_handle.get("metadata") or {}
                other_path = str(other_meta.get("path") or "").strip()
                if other_path and _path_covered_by_grant(gscope, gpath, other_path):
                    _recent_decisions[other_rid] = {
                        "request_id": other_rid,
                        "conversation_id": cid,
                        "approved": True,
                        "scope": gscope,
                        "decided_by": str(decided_by or "desktop"),
                        "decided_at": time.time(),
                    }
                    other_handle["result"] = (
                        True,
                        gscope,
                        f"auto-approved by {gscope} grant ({decided_by})",
                    )
                    other_handle["event"].set()

        # Keep recent decision map bounded
        while len(_recent_decisions) > 200:
            oldest_key = next(iter(_recent_decisions))
            _recent_decisions.pop(oldest_key, None)

    if grants_snapshot is not None:
        _persist_grants_best_effort(cid, grants_snapshot)
    return True


def wait(
    conversation_id: str,
    handle: Optional[Dict[str, Any]],
    timeout: float = DEFAULT_TIMEOUT,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> Tuple[bool, str, str]:
    """阻塞等待用户授权决定，返回 ``(approved, scope, message)``。"""
    if handle is None:
        return False, SCOPE_DENIED, "no wait handle"
    cid = str(conversation_id or "").strip()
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
                    return False, SCOPE_DENIED, "cancelled by the user"
            except Exception:
                pass
        if time.time() > deadline:
            release(cid, request_id=rid)
            return False, SCOPE_DENIED, f"timed out after {float(timeout):g}s"
        with _lock:
            slots = _waiters.get(cid) or {}
            if slots.get(rid) is not handle:
                return False, SCOPE_DENIED, "wait superseded by another request"
    result = handle.get("result")
    release(cid, request_id=rid)
    if not isinstance(result, tuple) or len(result) != 3:
        return False, SCOPE_DENIED, "no result"
    return result  # type: ignore[return-value]


def pending(conversation_id: str, request_id: Optional[str] = None) -> bool:
    cid = str(conversation_id or "").strip()
    with _lock:
        slots = _waiters.get(cid)
        if not slots:
            return False
        if request_id is not None and str(request_id).strip():
            h = slots.get(str(request_id).strip())
            return bool(h is not None and not h["event"].is_set())
        return any(not h["event"].is_set() for h in slots.values())


def pending_count(conversation_id: str) -> int:
    cid = str(conversation_id or "").strip()
    with _lock:
        slots = _waiters.get(cid) or {}
        return sum(1 for h in slots.values() if not h["event"].is_set())


def _snapshot_handle(cid: str, handle: Dict[str, Any]) -> Dict[str, Any]:
    meta = handle.get("metadata") or {}
    return {
        "conversation_id": cid,
        "request_id": str(handle.get("request_id") or _DEFAULT_REQUEST_ID),
        "path": str(meta.get("path") or ""),
        "parent_dir": str(meta.get("parent_dir") or ""),
        "name": str(meta.get("name") or ""),
        "target_type": str(meta.get("target_type") or "file"),
        "operation": str(meta.get("operation") or "read_file"),
        "reason": str(meta.get("reason") or ""),
        "size_bytes": int(meta.get("size_bytes") or 0),
        "is_symlink": bool(meta.get("is_symlink")),
        "tab_name": str(meta.get("tab_name") or ""),
        "read_only": True,
        "started": float(handle.get("started") or 0.0),
    }


def list_pending(conversation_id: Optional[str] = None) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    with _lock:
        if conversation_id is not None and str(conversation_id).strip():
            cid = str(conversation_id).strip()
            for handle in (_waiters.get(cid) or {}).values():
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
    cid = str(conversation_id or "").strip()
    if not cid:
        return None
    with _lock:
        slots = _waiters.get(cid) or {}
        if request_id is not None and str(request_id).strip():
            h = slots.get(str(request_id).strip())
            if h is not None and not h["event"].is_set():
                return _snapshot_handle(cid, h)
            return None
        for h in slots.values():
            if not h["event"].is_set():
                return _snapshot_handle(cid, h)
    return None


# --------------------------------------------------------------------------- #
#  Read-Only File Content & Directory Listing Helpers
# --------------------------------------------------------------------------- #
def read_external_file_content(
    resolved_path: str,
    *,
    offset_chars: int = 0,
    max_chars: Optional[int] = None,
) -> Dict[str, Any]:
    """只读读取已授权的外部本地文件（支持 UTF-8 文本、PDF、DOCX，带分页截断）。"""
    real = normalize_external_path(resolved_path)
    if not os.path.isfile(real):
        raise ExternalReadError(f"File not found: {real}")
    size_bytes = os.path.getsize(real)
    if size_bytes > MAX_EXTERNAL_READ_BYTES:
        raise ExternalReadError(
            f"File '{os.path.basename(real)}' ({size_bytes} bytes) exceeds read limit ({MAX_EXTERNAL_READ_BYTES} bytes)."
        )

    ext = os.path.splitext(real)[1].lower()
    full_text = ""
    fmt = "text"

    if ext == ".pdf":
        from src.core.pdf_text import extract_pdf

        full_text = extract_pdf(real)
        fmt = "pdf"
    elif ext == ".docx":
        from src.core import attachment_parser

        parsed = attachment_parser.extract(real)
        full_text = str(parsed.get("text") or "")
        fmt = "docx"
    else:
        with open(real, "rb") as f:
            head = f.read(4096)
        if b"\x00" in head:
            raise ExternalReadError(
                f"Binary file '{os.path.basename(real)}' cannot be read as UTF-8 text."
            )
        with open(real, "r", encoding="utf-8", errors="replace") as f:
            full_text = f.read()
        fmt = ext.lstrip(".") or "text"

    total_chars = len(full_text)
    start = max(0, int(offset_chars or 0))
    limit = DEFAULT_READ_MAX_CHARS if max_chars is None else max(1, int(max_chars))
    chunk = full_text[start : start + limit]
    end = start + len(chunk)
    truncated = end < total_chars

    uri = workspace_files.file_uri_for(real)
    fname = os.path.basename(real) or real
    return {
        "status": "success",
        "read_only": True,
        "path": real,
        "filename": fname,
        "format": fmt,
        "size_bytes": size_bytes,
        "file_uri": uri,
        "markdown_link": f"[{fname}]({uri})",
        "total_chars": total_chars,
        "offset_chars": start,
        "returned_chars": len(chunk),
        "truncated": truncated,
        "next_offset": end if truncated else None,
        "content": chunk,
    }


def list_external_directory_entries(
    resolved_path: str,
    *,
    max_entries: int = 80,
) -> Dict[str, Any]:
    """只读列出已授权外部目录的一级文件与子目录。"""
    real = normalize_external_path(resolved_path)
    if not os.path.isdir(real):
        raise ExternalReadError(f"Directory not found: {real}")

    limit = max(1, min(MAX_DIR_ENTRIES, int(max_entries or 80)))
    entries: List[Dict[str, Any]] = []
    truncated = False
    try:
        names = sorted(os.listdir(real))
    except OSError as exc:
        raise ExternalReadError(f"Cannot list directory '{real}': {exc}") from exc

    for name in names:
        if len(entries) >= limit:
            truncated = True
            break
        full = os.path.join(real, name)
        try:
            is_dir = os.path.isdir(full)
            size = 0 if is_dir else os.path.getsize(full)
        except OSError:
            is_dir = False
            size = 0
        entries.append({
            "name": name,
            "path": full,
            "type": "directory" if is_dir else "file",
            "size_bytes": size,
        })

    uri = workspace_files.file_uri_for(real)
    return {
        "status": "success",
        "read_only": True,
        "path": real,
        "file_uri": uri,
        "total_listed": len(entries),
        "truncated": truncated,
        "entries": entries,
    }
