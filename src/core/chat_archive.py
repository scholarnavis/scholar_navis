"""聊天记录归档（``.schat`` / ``.json``）的读写口径 —— **唯一事实来源**。

为什么不再用 ZIP + JSON
-----------------------
旧归档是"ZIP 里塞一份 ``chat_history.json`` + ``assets/``"。要记的东西越来越多
（正文、标签、书签、小型附件、图片、参考文献，以及一个标签下的多个对话），这种
"整篇 JSON + 打包"的形态有两个硬伤：一是每次都要把整段对话序列化成一个大字符串，
二是字段全靠约定——遍历消息时漏抄一个键，参考文献、书签就静默消失，事后还查不出来。

现在归档就是**一个 SQLite 数据库文件**（扩展名仍为 ``.schat``）：

.. code-block:: text

    meta       # format / archive_version / generated
    tabs       # 对话（名称、顺序、标签关系）
    messages   # 消息体（含 zlib 压缩的超长正文）
    message_references / message_bookmarks   # 逐条成行的引用与书签
    assets     # 内嵌文件本体（BLOB，内容寻址）
    asset_links / placeholders               # 原路径 -> 资产；未内嵌文件的说明

体积策略集中在 :mod:`src.core.chat_assets`：图片与"小体积文件"按 SHA-256 去重后
内嵌；超过单文件上限、源文件缺失或总量超限的文件**不写本体**，只在 ``placeholders``
里保留源文件名与原因码，导入后由界面显示占位说明。

标签页语义
----------
归档内容是**若干个对话**（``tabs: [{"name": …, "messages": […], "tags": […]}, …]``）：
"导出当前对话"只含一个元素，"导出全部对话"带上所有标签页。读取侧统一走
:func:`extract_tabs`，历史版本（只有 ``messages`` 的旧归档）会被视作"一个未命名
对话"，因此 :data:`DEFAULT_TAB_NAME` 与 :func:`clean_tab_name` 只在这里定义一次，
快照与界面均从本模块取用。

兼容
----
* 读取按魔数判别：SQLite 头走本版分支，``PK`` 走 ZIP 分支，其余按纯 JSON 解析。
* ``archive_version`` 1–3 的旧归档走 ``attachments`` 目录解包；4 走 ZIP 内的
  ``assets`` + 内容寻址仓库；5（本版）是 SQLite 容器。
* 旧版导出的 ``.schat`` / ``.json`` 仍可正常导入，写入一律是新容器。
* :data:`ARCHIVE_VERSION` 记录**容器**版本，与消息 schema 的 ``version`` 解耦。
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import sqlite3
import tempfile
import urllib.parse
import zipfile
from typing import Any, Dict, Iterable, List, Optional, Tuple

from src.core import BASE_DIR
from src.core import chat_assets, chat_store, file_types, workspace_files, workspace_refs

logger = logging.getLogger("Core.ChatArchive")

#: 工作区文件在归档 SQLite 里的资产 scope 与 tab_payloads 类型名。
WORKSPACE_ASSET_SCOPE = "__workspace__"
WORKSPACE_MANIFEST_KIND = "workspace_files_manifest"
#: 单次归档内嵌工作区文件总字节数上限（防止超大测序数据撑爆归档）。
WORKSPACE_ARCHIVE_TOTAL_MAX_BYTES = 512 * 1024 * 1024

#: 消息 schema 与格式标识（与历史版本保持一致，导入侧据此判定"无损"）。
FORMAT = chat_store.FORMAT_CHAT_HISTORY
VERSION = 1
#: 容器结构版本：1 = 纯 JSON（旧），2 = ZIP + 附件，3 = ZIP + 多标签页，
#: 4 = ZIP + 内容寻址资产 + 占位符，5 = SQLite（当前）。
ARCHIVE_VERSION = 5

#: 归档内的固定入口名（仅旧 ZIP 容器使用）。
ENTRY_JSON = "chat_history.json"
#: 旧版附件目录前缀（v2/v3 读取兼容用）。
ATTACHMENT_DIR = "attachments"

#: 标签页默认名（用户未命名时）。快照（chat_session）与界面创建标签页共用此常量。
DEFAULT_TAB_NAME = "Default Conversation"
#: 标签页名长度上限：超出部分截断，既避免顶栏被撑爆，也防止恶意归档写入超长串。
TAB_NAME_MAX = 80
#: Windows / Linux / macOS 路径中均禁止或跨平台不安全的字符（含 \ / : * ? " < > | 与控制字符）。
TAB_NAME_FORBIDDEN_CHARS_RE = re.compile(r'[/\\:*?"<>|\x00-\x1f\x7f]')
_WINDOWS_RESERVED_TAB_NAMES = frozenset({
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
})

_ZIP_MAGIC = b"PK\x03\x04"

#: 落盘降级口径（历史快照与归档共用，定义在 :mod:`src.core.chat_store`）。
sanitize = chat_store.sanitize


def validate_tab_name(name) -> Tuple[bool, str, str]:
    """严格校验用户输入的标签页名称是否符合 Windows / Linux / macOS 跨平台路径规范。

    :return: ``(is_valid, normalized_name, error_code)``
             ``error_code`` 为 ``""`` | ``"empty"`` | ``"invalid_chars"`` | ``"reserved"``。
    """
    raw = str(name or "")
    if not raw.strip():
        return False, "", "empty"
    if TAB_NAME_FORBIDDEN_CHARS_RE.search(raw):
        return False, "", "invalid_chars"
    normalized = " ".join(raw.split())[:TAB_NAME_MAX].strip()
    if not normalized:
        return False, "", "empty"
    if normalized in (".", "..") or normalized.endswith("."):
        return False, "", "reserved"
    stem = normalized.split(".")[0].strip().upper()
    if stem in _WINDOWS_RESERVED_TAB_NAMES:
        return False, "", "reserved"
    return True, normalized, ""


def clean_tab_name(name) -> str:
    """把任意标签页名归一为可安全落盘 / 上存档且跨平台路径合法的短字符串。

    去掉控制字符与 Windows/Linux/macOS 路径非法字符（``\\ / : * ? " < > |``）、
    折叠为单行、去掉尾随点号、规避 Windows 保留设备名、限长 :data:`TAB_NAME_MAX`；
    空串表示"未命名"（调用方自行决定回退为 :data:`DEFAULT_TAB_NAME` 还是文件名）。
    """
    text = str(name or "")
    text = "".join(" " if ch < " " or ch == "\x7f" else ch for ch in text)
    text = TAB_NAME_FORBIDDEN_CHARS_RE.sub(" ", text)
    text = " ".join(text.split())[:TAB_NAME_MAX].strip(" .")
    if not text or text in (".", ".."):
        return ""
    stem = text.split(".")[0].strip().upper()
    if stem in _WINDOWS_RESERVED_TAB_NAMES:
        text = f"_{text}"[:TAB_NAME_MAX]
    return text


def normalize_tabs(tabs: Iterable[Dict]) -> List[Dict[str, Any]]:
    """把 ``[{"name": …, "messages": [...], "tags": [...]}, …]`` 归一为可落盘的列表。

    归档写出（本模块）与"导出全部"共用这一份实现：缺失的名字回退
    :data:`DEFAULT_TAB_NAME`，消息逐条 :func:`sanitize`，标签逐条归一。
    """
    normalized: List[Dict[str, Any]] = []
    for tab in tabs or []:
        if not isinstance(tab, dict):
            continue
        messages = tab.get("messages")
        msgs = [sanitize(m) for m in messages if isinstance(m, dict)] \
            if isinstance(messages, list) else []
        item: Dict[str, Any] = {
            "name": clean_tab_name(tab.get("name")) or DEFAULT_TAB_NAME,
            "messages": msgs,
            "tags": chat_store.normalize_tag_names(tab.get("tags") or []),
            "locked": bool(tab.get("locked")),
        }
        web_ctx = tab.get("web_guide_context")
        if isinstance(web_ctx, dict) and web_ctx:
            item["web_guide_context"] = sanitize(web_ctx)
        raw_id = str(tab.get("id") or tab.get("conversation_id") or "").strip()
        if raw_id:
            item["id"] = raw_id
        normalized.append(item)
    return normalized


def extract_tabs(payload) -> List[Dict[str, Any]]:
    """从归档 payload 取出 ``[{"name", "messages", "tags"}, …]``。

    * 新格式：``{"tabs": [{"name": …, "messages": […], "tags": […]}, …]}``；
    * 旧格式：``{"messages": [...]}`` / ``{"history": [...]}`` / 裸列表 / 单条
      消息 —— 一律视作**一个未命名标签页**（``name`` 为 ``None``，交由调用方决定）。

    只做**结构**抽取，不做消息字段规范化（那是导入任务的职责），
    这样"归档长什么样"与"消息怎么规范化"各自只有一处定义。
    """
    def _tab(raw: Dict[str, Any]) -> Dict[str, Any]:
        out: Dict[str, Any] = {
            "name": clean_tab_name(raw.get("name")) or None,
            "messages": [m for m in (raw.get("messages") or []) if isinstance(m, dict)],
            "tags": chat_store.normalize_tag_names(raw.get("tags") or []),
            "locked": bool(raw.get("locked")),
        }
        web_ctx = raw.get("web_guide_context")
        if isinstance(web_ctx, dict) and web_ctx:
            out["web_guide_context"] = web_ctx
        ws_entries = raw.get("workspace_files_entries")
        if isinstance(ws_entries, list) and ws_entries:
            out["workspace_files_entries"] = ws_entries
        return out

    if isinstance(payload, dict):
        tabs = payload.get("tabs")
        if isinstance(tabs, list):
            extracted = [_tab(t) for t in tabs if isinstance(t, dict)]
            if extracted:
                return extracted
        for key in ("messages", "history", "conversation"):
            value = payload.get(key)
            if isinstance(value, list):
                return [_tab({"messages": value})]
        if "role" in payload and "content" in payload:
            return [_tab({"messages": [payload]})]
    if isinstance(payload, list):
        return [_tab({"messages": payload})]
    return []


def _collect_attachments(messages: Iterable[Dict]) -> List[str]:
    """按出现顺序收集消息引用的本地文件路径（去重）。

    收集口径集中在 :func:`src.core.chat_assets.collect_paths`：用户附件、
    引用原文、AI 回答缓存的远程图片、组件成品文件。这里保留薄封装是为了让
    归档与快照永远用同一份收集逻辑。
    """
    return chat_assets.collect_paths(messages)


def _is_workspace_scoped_path(path: str) -> bool:
    """判断路径是否指向对话沙盒工作区（``scholar_workspace/outputs`` 或 ``scratch``）。"""
    if not path:
        return False
    norm = str(path).replace("\\", "/")
    if "/scholar_workspace/outputs/" in norm or "/scholar_workspace/scratch/" in norm:
        return True
    try:
        abs_p = os.path.abspath(str(path))
        out_root = os.path.abspath(workspace_files.outputs_root()) + os.sep
        scr_root = os.path.abspath(workspace_files.scratch_root()) + os.sep
        if abs_p.startswith(out_root) or abs_p.startswith(scr_root):
            return True
    except (TypeError, ValueError):
        pass
    return workspace_refs.is_artifact(path)


def collect_tabs_workspace_files(
    tabs: Iterable[Dict],
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """扫描待导出标签页的工作区文件（``outputs/`` 与 ``scratch/``），返回条目列表与分类汇总。

    返回 ``(entries, summary)``：
    * ``entries``：每条含 ``tab_index`` / ``tab_name`` / ``scope`` / ``relative_path`` /
      ``local_path`` / ``size_bytes`` / ``category``；
    * ``summary``：按真实文件路径去重后的 ``{total_count, total_bytes, counts}``，
      分类键为 ``image`` / ``table`` / ``pdf`` / ``other``。
    """
    raw_tabs = [t for t in (tabs or []) if isinstance(t, dict)]
    entries: List[Dict[str, Any]] = []
    unique_for_summary: Dict[str, Dict[str, Any]] = {}

    for idx, raw in enumerate(raw_tabs):
        tab_name = clean_tab_name(raw.get("name")) or DEFAULT_TAB_NAME
        conv_id = str(raw.get("id") or raw.get("conversation_id") or "").strip()
        try:
            listed = workspace_files.list_files(
                scope="all",
                tab_name=tab_name,
                conversation_id=conv_id,
            )
        except Exception as e:
            logger.debug("Workspace scan skipped for tab %r: %s", tab_name, e)
            continue

        files_by_scope = listed.get("files") or {}
        for sc in workspace_files.VALID_SCOPES:
            for item in files_by_scope.get(sc) or []:
                local_path = str(item.get("local_path") or "")
                rel_path = str(item.get("relative_path") or "")
                if not local_path or not rel_path or not os.path.isfile(local_path):
                    continue
                size_bytes = int(item.get("size_bytes") or 0)
                category = file_types.classify_workspace_file(rel_path)
                entry = {
                    "tab_index": idx,
                    "tab_name": tab_name,
                    "scope": sc,
                    "relative_path": rel_path,
                    "local_path": local_path,
                    "size_bytes": size_bytes,
                    "category": category,
                }
                entries.append(entry)
                real_key = os.path.realpath(local_path)
                if real_key not in unique_for_summary:
                    unique_for_summary[real_key] = entry

    summary = file_types.summarize_workspace_files(unique_for_summary.values())
    return entries, summary


def inspect_archive(path: str) -> Dict[str, Any]:
    """快速预检归档内容（不解包任何文件），返回对话数、消息数与工作区文件汇总。"""
    empty_summary = file_types.summarize_workspace_files([])
    with open(path, "rb") as f:
        head = f.read(len(chat_store.SQLITE_MAGIC))

    if head == chat_store.SQLITE_MAGIC:
        conn = chat_store.connect(path, readonly=True)
        try:
            fmt = chat_store.get_meta(conn, "format", "")
            if fmt and fmt not in (FORMAT, chat_store.FORMAT_CHAT_TABS):
                raise ValueError(f"Unsupported archive format: {fmt!r}")
            tab_count = int(conn.execute("SELECT COUNT(*) FROM tabs").fetchone()[0])
            msg_count = int(conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0])

            # 1) 优先读取写归档时记录的精确工作区汇总
            raw_ws_meta = chat_store.get_meta(conn, "workspace_summary", "")
            ws_summary = None
            if raw_ws_meta:
                try:
                    parsed = json.loads(raw_ws_meta)
                    if isinstance(parsed, dict) and "total_count" in parsed:
                        ws_summary = parsed
                except (ValueError, TypeError):
                    ws_summary = None

            # 2) 回退：扫描 tab_payloads 中的 workspace_files_manifest 或旧归档工作区资产
            if ws_summary is None:
                ws_items: Dict[str, Dict[str, Any]] = {}
                try:
                    for row in conn.execute("SELECT id FROM tabs ORDER BY position, rowid"):
                        tid = str(row["id"])
                        manifest = chat_store.read_tab_payload(conn, tid, WORKSPACE_MANIFEST_KIND)
                        if isinstance(manifest, list):
                            for it in manifest:
                                if not isinstance(it, dict):
                                    continue
                                key = str(it.get("sha256") or f"{tid}:{it.get('scope')}:{it.get('relative_path')}")
                                if key not in ws_items:
                                    ws_items[key] = {
                                        "relative_path": it.get("relative_path") or "",
                                        "size_bytes": int(it.get("size_bytes") or 0),
                                    }
                except sqlite3.DatabaseError:
                    pass

                if not ws_items:
                    # 兼容早期 SQLite 归档（未单独写 manifest，仅在 ARCHIVE_SCOPE 嵌入了工作区产物）
                    for row in conn.execute(
                        "SELECT l.original AS original, a.sha256 AS sha256, a.name AS name, a.size AS size "
                        "FROM asset_links l JOIN assets a ON a.sha256 = l.sha256 "
                        "WHERE l.scope = ?",
                        (chat_store.ARCHIVE_SCOPE,),
                    ):
                        orig = str(row["original"] or "")
                        if _is_workspace_scoped_path(orig):
                            key = str(row["sha256"] or orig)
                            if key not in ws_items:
                                ws_items[key] = {
                                    "name": str(row["name"] or os.path.basename(orig)),
                                    "size_bytes": int(row["size"] or 0),
                                }
                ws_summary = file_types.summarize_workspace_files(ws_items.values())

            return {
                "container": "sqlite",
                "tab_count": tab_count,
                "message_count": msg_count,
                "workspace_summary": ws_summary,
            }
        finally:
            conn.close()

    if head[:2] == b"PK":
        with zipfile.ZipFile(path, "r") as zf:
            try:
                raw_json = zf.read(ENTRY_JSON).decode("utf-8")
                payload = json.loads(raw_json)
            except Exception:
                payload = {}
        tabs = extract_tabs(payload)
        return {
            "container": "zip",
            "tab_count": len(tabs),
            "message_count": sum(len(t.get("messages") or []) for t in tabs),
            "workspace_summary": empty_summary,
        }

    with open(path, "r", encoding="utf-8") as f:
        payload = json.load(f)
    tabs = extract_tabs(payload)
    return {
        "container": "json",
        "tab_count": len(tabs),
        "message_count": sum(len(t.get("messages") or []) for t in tabs),
        "workspace_summary": empty_summary,
    }


def _write_workspace_blobs(
    conn,
    ws_entries: List[Dict[str, Any]],
    *,
    ignore_size_limits: bool = False,
) -> Tuple[Dict[int, List[Dict[str, Any]]], Dict[str, Any]]:
    """把各标签页工作区文件写入归档的 ``WORKSPACE_ASSET_SCOPE``，返回每页清单与实际写入统计。"""
    manifests_by_tab: Dict[int, List[Dict[str, Any]]] = {}
    asset_payloads: List[Dict[str, Any]] = []
    seen_real_summary: Dict[str, Dict[str, Any]] = {}
    total_embedded_bytes = 0
    written_shas: set = set()

    for entry in ws_entries:
        local_path = entry["local_path"]
        size_bytes = int(entry.get("size_bytes") or 0)
        if size_bytes <= 0 or (not ignore_size_limits and size_bytes > workspace_files.MAX_FILE_BYTES):
            continue
        real_key = os.path.realpath(local_path)
        if (
            not ignore_size_limits
            and real_key not in seen_real_summary
            and total_embedded_bytes + size_bytes > WORKSPACE_ARCHIVE_TOTAL_MAX_BYTES
        ):
            logger.warning("Workspace archive total limit reached; skipping %s", local_path)
            continue
        try:
            with open(local_path, "rb") as f:
                data = f.read() if ignore_size_limits else f.read(workspace_files.MAX_FILE_BYTES + 1)
            if not data or (not ignore_size_limits and len(data) > workspace_files.MAX_FILE_BYTES):
                continue
        except OSError as e:
            logger.warning("Read workspace file failed during archive export: %s (%s)", local_path, e)
            continue

        digest = hashlib.sha256(data).hexdigest()
        ext = chat_assets._safe_ext(entry["relative_path"])
        rel_entry = f"workspace/{digest}{ext}"
        link_key = f"{entry['tab_index']}:{entry['scope']}:{entry['relative_path']}"
        if digest not in written_shas:
            written_shas.add(digest)
            total_embedded_bytes += len(data)
        asset_payloads.append({
            "original": link_key,
            "sha256": digest,
            "name": os.path.basename(entry["relative_path"]),
            "size": len(data),
            "entry": rel_entry,
            "blob": data,
        })
        manifests_by_tab.setdefault(entry["tab_index"], []).append({
            "scope": entry["scope"],
            "relative_path": entry["relative_path"],
            "sha256": digest,
            "size_bytes": len(data),
            "original_path": local_path,
            "category": entry.get("category") or file_types.classify_workspace_file(entry["relative_path"]),
        })
        if real_key not in seen_real_summary:
            seen_real_summary[real_key] = {
                "relative_path": entry["relative_path"],
                "size_bytes": len(data),
                "category": entry.get("category"),
            }

    if asset_payloads:
        chat_store.put_assets(conn, WORKSPACE_ASSET_SCOPE, asset_payloads)

    actual_summary = file_types.summarize_workspace_files(seen_real_summary.values())
    return manifests_by_tab, actual_summary


# --------------------------------------------------------------------------- #
#  写
# --------------------------------------------------------------------------- #
def write_archive(
    path: str,
    tabs: Iterable[Dict],
    *,
    include_workspace_files: bool = True,
    ignore_size_limits: bool = False,
) -> Dict[str, Any]:
    """把若干对话写入归档（SQLite 容器），返回统计信息（供日志与结果提示）。

    :param tabs: ``[{"name": 对话名, "tags": [...], "messages": [...]}, …]``；
        只导出一个对话时传单元素列表即可（归档格式与"导出全部"完全相同）。
    :param include_workspace_files: 是否把各对话工作区（``outputs/`` 与 ``scratch/``）
        内的文件一并打包进归档；为 ``False`` 时仅导出纯对话与非工作区附件。

    文件按 SHA-256 去重内嵌；超过体积上限 / 源文件缺失 / 总量超限的文件写入
    ``placeholders``，绝不因此中断导出。整个归档先写到同目录临时文件再原子替换，
    中途失败不会留下半个 ``.schat``。
    """
    raw_tabs_list = [t for t in (tabs or []) if isinstance(t, dict)]
    norm_tabs = normalize_tabs(raw_tabs_list)
    all_msgs = [m for tab in norm_tabs for m in tab["messages"]]
    paths = chat_assets.collect_paths(all_msgs)

    ws_entries: List[Dict[str, Any]] = []
    excluded_ws_placeholders: Dict[str, Dict[str, Any]] = {}
    if include_workspace_files:
        ws_entries, _ws_preview = collect_tabs_workspace_files(raw_tabs_list)
    else:
        filtered_paths: List[str] = []
        for p in paths:
            if _is_workspace_scoped_path(p):
                excluded_ws_placeholders[p] = {
                    "status": chat_assets.STATUS_MISSING,
                    "name": os.path.basename(p) or p,
                }
            else:
                filtered_paths.append(p)
        paths = filtered_paths

    embedded, placeholders = chat_assets.plan_assets(
        paths,
        chat_assets.collect_name_hints(all_msgs),
        ignore_limits=ignore_size_limits,
    )
    placeholders.update(excluded_ws_placeholders)

    target_dir = os.path.dirname(os.path.abspath(path)) or "."
    os.makedirs(target_dir, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=target_dir, prefix=".archive_", suffix=".part")
    os.close(fd)

    ws_summary = file_types.summarize_workspace_files([])
    conn = None
    try:
        conn = chat_store.create_database(tmp_path, fmt=FORMAT,
                                          kind=chat_store.KIND_ARCHIVE)
        # 归档先写到同目录临时文件、成功后原子替换，因此这里可以关掉提交时的
        # fsync：中途失败整份临时文件会被删掉，不存在"半个归档被当成完整"的风险。
        try:
            conn.execute("PRAGMA synchronous = OFF")
        except sqlite3.DatabaseError:
            pass
        written_entries = _write_asset_blobs(conn, embedded, placeholders)
        manifests_by_tab: Dict[int, List[Dict[str, Any]]] = {}
        if include_workspace_files and ws_entries:
            manifests_by_tab, ws_summary = _write_workspace_blobs(
                conn, ws_entries, ignore_size_limits=ignore_size_limits
            )
        # 占位信息必须在写消息**之前**定稿：写文件阶段失败的文件也要带上
        chat_assets.annotate_messages(all_msgs, placeholders, detect_missing=False)

        for index, tab in enumerate(norm_tabs):
            tab_id = f"{index:032x}"
            chat_store.put_tab(conn, tab_id, tab["messages"], name=tab["name"],
                               tags=tab.get("tags") or [], locked=bool(tab.get("locked")))
            web_ctx = tab.get("web_guide_context")
            if isinstance(web_ctx, dict) and web_ctx:
                chat_store.put_tab_payload(conn, tab_id, "web_guide_context", web_ctx)
            ws_manifest = manifests_by_tab.get(index)
            if ws_manifest:
                chat_store.put_tab_payload(conn, tab_id, WORKSPACE_MANIFEST_KIND, ws_manifest)
        chat_store.put_placeholders(conn, chat_store.ARCHIVE_SCOPE, placeholders)
        chat_store.set_meta(conn, "version", VERSION)
        chat_store.set_meta(conn, "archive_version", ARCHIVE_VERSION)
        chat_store.set_meta(conn, "generated", _now_iso())
        chat_store.set_meta(conn, "include_workspace_files", "1" if include_workspace_files else "0")
        chat_store.set_meta(conn, "ignore_size_limits", "1" if ignore_size_limits else "0")
        chat_store.set_meta(conn, "workspace_summary", json.dumps(ws_summary, ensure_ascii=False))
    except Exception:
        if conn is not None:
            conn.close()
        try:
            os.remove(tmp_path)
        except OSError:
            pass
        raise
    else:
        conn.close()

    try:
        os.replace(tmp_path, path)
    except OSError:
        try:
            os.remove(tmp_path)
        except OSError:
            pass
        raise

    size = os.path.getsize(path) if os.path.exists(path) else 0
    logger.info("Archive written: %s (tabs=%d, messages=%d, assets=%d/%d, "
                "workspace_files=%d, placeholders=%d, bytes=%d)",
                path, len(norm_tabs), len(all_msgs), written_entries,
                len(embedded), ws_summary["total_count"], len(placeholders), size)
    return {
        "tabs": len(norm_tabs),
        "messages": len(all_msgs),
        "attachments": len(embedded),
        "asset_entries": written_entries,
        "workspace_files": ws_summary["total_count"],
        "workspace_bytes": ws_summary["total_bytes"],
        "workspace_summary": ws_summary,
        "placeholders": len(placeholders),
        "bytes": size,
    }


def _write_asset_blobs(conn, embedded: Dict[str, Dict[str, Any]],
                       placeholders: Dict[str, Dict[str, Any]]) -> int:
    """把资产本体写进归档库；单个文件读写失败降级为占位符。返回写入条目数。

    收集完再一次性写：旧实现每个资产调用一次 ``put_assets``，每次都是独立事务
    与一次 fsync，带 N 张图片的归档要付 N 次提交。
    """
    payloads = []
    for original, meta in list(embedded.items()):
        digest = str(meta.get("sha256") or "")
        source = str(meta.get("source") or original)
        if not digest:
            embedded.pop(original, None)
            placeholders[original] = {"status": chat_assets.STATUS_MISSING,
                                      "name": meta.get("name") or os.path.basename(original)}
            continue
        try:
            with open(source, "rb") as f:
                data = f.read(chat_assets.ASSET_EXTRACT_MAX_BYTES + 1)
            if len(data) > chat_assets.ASSET_EXTRACT_MAX_BYTES:
                raise ValueError("asset exceeds embed limit")
        except (OSError, ValueError) as e:
            logger.warning("Embed asset failed (kept as placeholder): %s (%s)", original, e)
            embedded.pop(original, None)
            placeholders[original] = {"status": chat_assets.STATUS_MISSING,
                                      "name": meta.get("name") or os.path.basename(original)}
            continue
        payloads.append({
            "original": original,
            "sha256": digest,
            "name": str(meta.get("name") or os.path.basename(original)),
            "size": int(meta.get("size") or len(data)),
            "entry": str(meta.get("entry") or ""),
            "blob": data,
        })

    if payloads:
        chat_store.put_assets(conn, chat_store.ARCHIVE_SCOPE, payloads)
    return len(payloads)


def _now_iso() -> str:
    import datetime
    return datetime.datetime.now().isoformat(timespec="seconds")


# --------------------------------------------------------------------------- #
#  读
# --------------------------------------------------------------------------- #
def read_archive(
    path: str,
    extract_root: Optional[str] = None,
    *,
    include_workspace_files: bool = True,
) -> Tuple[Any, Dict[str, Any]]:
    """读取归档，返回 ``(payload, meta)``。

    * ``payload`` —— 与旧版纯 JSON 同形的字典（``tabs`` / ``assets`` /
      ``placeholders``），调用方不必关心容器是 SQLite 还是 ZIP；
    * ``meta`` —— ``{"container": "sqlite"|"zip"|"json", "archive_version": int,
      "attachment_map": {原路径: 本机新路径},
      "asset_placeholders": {原路径: 占位信息}}``。

    ``include_workspace_files`` 控制是否还原归档内的工作区文件（``outputs/`` 与
    ``scratch/``）；为 ``False`` 时跳过工作区文件解包，仅还原纯对话与其他非工作区附件。
    """
    with open(path, "rb") as f:
        head = f.read(len(chat_store.SQLITE_MAGIC))

    if head == chat_store.SQLITE_MAGIC:
        return _read_sqlite(path, extract_root, include_workspace_files=include_workspace_files)

    if head[:2] == b"PK":
        if head[:4] != _ZIP_MAGIC:
            logger.debug("ZIP variant header %r; parsing as archive anyway", head[:4])
        return _read_zip(path, extract_root)

    with open(path, "r", encoding="utf-8") as f:
        payload = json.load(f)
    logger.info("Read legacy plain-JSON chat archive: %s", path)
    return payload, {"container": "json", "archive_version": 1,
                     "attachment_map": {}, "asset_placeholders": {}}


def _read_sqlite(
    path: str,
    extract_root: Optional[str],
    *,
    include_workspace_files: bool = True,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """读 SQLite 容器：消息从表还原，资产 BLOB 解到内容寻址仓库。"""
    conn = chat_store.connect(path, readonly=True)
    try:
        fmt = chat_store.get_meta(conn, "format", "")
        if fmt and fmt not in (FORMAT, chat_store.FORMAT_CHAT_TABS):
            raise ValueError(f"Unsupported archive format: {fmt!r}")
        try:
            archive_version = int(chat_store.get_meta(conn, "archive_version", "")
                                  or ARCHIVE_VERSION)
        except ValueError:
            archive_version = ARCHIVE_VERSION
        ignore_size_limits = chat_store.get_meta(conn, "ignore_size_limits", "0") == "1"
        placeholders = chat_store.read_placeholders(conn, chat_store.ARCHIVE_SCOPE)
        attachment_map, assets_payload = _extract_sqlite_assets(
            conn,
            placeholders,
            include_workspace_files=include_workspace_files,
            ignore_size_limits=ignore_size_limits,
        )

        # 读取工作区 BLOB（仅在用户选择导入工作区文件时）
        ws_blobs_by_sha: Dict[str, bytes] = {}
        if include_workspace_files:
            for row in chat_store.read_assets(conn, WORKSPACE_ASSET_SCOPE):
                digest = str(row.get("sha256") or "")
                blob = row.get("blob")
                if not digest or blob is None:
                    continue
                raw_bytes = bytes(blob)
                if not ignore_size_limits and len(raw_bytes) > workspace_files.MAX_FILE_BYTES:
                    continue
                if hashlib.sha256(raw_bytes).hexdigest() != digest:
                    logger.warning("Workspace blob sha256 mismatch; skipping %s", digest)
                    continue
                ws_blobs_by_sha[digest] = raw_bytes

        tabs: List[Dict[str, Any]] = []
        has_locked_col = chat_store._tabs_has_locked_column(conn)
        tab_sql = (
            "SELECT id, name, locked FROM tabs ORDER BY position, rowid"
            if has_locked_col
            else "SELECT id, name FROM tabs ORDER BY position, rowid"
        )
        for row in conn.execute(tab_sql):
            tab_id = str(row["id"])
            messages, _assets, _ph = chat_store.read_tab(conn, tab_id)
            tab_obj: Dict[str, Any] = {
                "name": str(row["name"] or ""),
                "messages": messages,
                "tags": chat_store.tab_tags(conn, tab_id),
                "locked": bool(row["locked"]) if has_locked_col else False,
            }
            web_ctx = chat_store.read_tab_payload(conn, tab_id, "web_guide_context")
            if isinstance(web_ctx, dict) and web_ctx:
                tab_obj["web_guide_context"] = web_ctx
            if include_workspace_files:
                manifest = chat_store.read_tab_payload(conn, tab_id, WORKSPACE_MANIFEST_KIND)
                if isinstance(manifest, list) and manifest:
                    entries_with_data: List[Dict[str, Any]] = []
                    for item in manifest:
                        if not isinstance(item, dict):
                            continue
                        digest = str(item.get("sha256") or "")
                        blob_bytes = ws_blobs_by_sha.get(digest)
                        if blob_bytes is None:
                            continue
                        entries_with_data.append({
                            "scope": str(item.get("scope") or workspace_files.SCOPE_OUTPUT),
                            "relative_path": str(item.get("relative_path") or ""),
                            "original_path": str(item.get("original_path") or ""),
                            "size_bytes": len(blob_bytes),
                            "blob": blob_bytes,
                            "ignore_size_limit": ignore_size_limits,
                        })
                    if entries_with_data:
                        tab_obj["workspace_files_entries"] = entries_with_data
            tabs.append(tab_obj)
        generated = chat_store.get_meta(conn, "generated", "")
        try:
            schema_version = int(chat_store.get_meta(conn, "version", "") or VERSION)
        except ValueError:
            schema_version = VERSION
    finally:
        conn.close()

    payload = {
        "format": FORMAT,
        "version": schema_version,
        "archive_version": archive_version,
        "generated": generated,
        "tabs": tabs,
        "assets": assets_payload,
        "placeholders": placeholders,
        "attachments": {original: str(meta.get("entry") or "")
                        for original, meta in assets_payload.items()},
    }
    logger.info("Read SQLite chat archive: %s (tabs=%d, assets=%d, placeholders=%d, include_ws=%s)",
                path, len(tabs), len(attachment_map), len(placeholders), include_workspace_files)
    return payload, {
        "container": "sqlite",
        "archive_version": archive_version,
        "attachment_map": attachment_map,
        "asset_placeholders": placeholders,
        "include_workspace_files": include_workspace_files,
    }


def restore_tab_workspace_files(
    tab_dict: Dict[str, Any],
    *,
    tab_name: str,
    conversation_id: str = "",
) -> Tuple[int, Dict[str, str]]:
    """把归档内某标签页携带的工作区文件安全落盘到目标对话的沙盒目录。

    返回 ``(restored_count, path_remap)``，并将临时 ``blob`` 从 ``tab_dict`` 移除以免驻留内存。
    """
    entries = tab_dict.pop("workspace_files_entries", None)
    if not isinstance(entries, list) or not entries:
        return 0, {}

    restored = 0
    path_remap: Dict[str, str] = {}
    for item in entries:
        if not isinstance(item, dict):
            continue
        blob = item.get("blob")
        rel = str(item.get("relative_path") or "").strip()
        scope = str(item.get("scope") or workspace_files.SCOPE_OUTPUT).strip().lower()
        orig = str(item.get("original_path") or "").strip()
        if not isinstance(blob, (bytes, bytearray)) or not blob or not rel:
            continue
        if scope not in workspace_files.VALID_SCOPES:
            continue
        try:
            saved = workspace_files.import_file(
                rel,
                bytes(blob),
                scope=scope,
                subdir="",
                mode="overwrite",
                tab_name=tab_name,
                conversation_id=conversation_id,
                ignore_size_limit=bool(item.get("ignore_size_limit")),
            )
            restored += 1
            if orig and saved.get("local_path"):
                path_remap[orig] = str(saved["local_path"])
        except Exception as e:
            logger.warning("Restore workspace file skipped (%s/%s): %s", scope, rel, e)
    return restored, path_remap


def _extract_sqlite_assets(
    conn,
    placeholders: Dict[str, Dict[str, Any]],
    *,
    include_workspace_files: bool = True,
    ignore_size_limits: bool = False,
) -> Tuple[Dict[str, str], Dict[str, Dict[str, Any]]]:
    """把归档内的资产 BLOB 解到内容寻址仓库，返回 ``(原路径->本机路径, 资产描述)``。"""
    mapping: Dict[str, str] = {}
    described: Dict[str, Dict[str, Any]] = {}
    for row in chat_store.read_assets(conn, chat_store.ARCHIVE_SCOPE):
        original = str(row.get("original") or "")
        digest = str(row.get("sha256") or "")
        if not original:
            continue
        if not include_workspace_files and _is_workspace_scoped_path(original):
            placeholders[original] = {
                "status": chat_assets.STATUS_MISSING,
                "name": str(row.get("name") or os.path.basename(original)),
            }
            continue
        entry = str(row.get("entry") or f"{chat_assets.ASSET_ENTRY_PREFIX}/{digest}")
        described[original] = {"entry": entry, "sha256": digest,
                               "name": str(row.get("name") or os.path.basename(original)),
                               "size": int(row.get("size") or 0)}
        blob = row.get("blob")
        dest = None
        if blob is not None:
            dest = chat_assets.store_blob(
                digest,
                os.path.splitext(entry)[1],
                bytes(blob),
                int(row.get("size") or 0),
                ignore_size_limit=ignore_size_limits,
            )
        if not dest:
            placeholders[original] = {
                "status": chat_assets.STATUS_MISSING,
                "name": str(row.get("name") or os.path.basename(original)),
            }
            continue
        mapping[original] = dest
        chat_assets.remember_store(original, dest)
    return mapping, described


def _extract_attachments(zf: zipfile.ZipFile, payload: Dict[str, Any],
                         archive_path: str, extract_root: Optional[str]) -> Dict[str, str]:
    """把旧版（v2/v3）归档内附件解到本机，返回 ``{原路径: 新路径}``。

    解包目录按归档文件的绝对路径做哈希，保证"同一归档重复导入"落到同一目录
    （幂等，不会越解越多），不同归档之间又不会互相覆盖。
    """
    attachment_map = payload.get("attachments") or {}
    if not isinstance(attachment_map, dict) or not attachment_map:
        return {}

    root = extract_root or os.path.join(BASE_DIR, "scholar_workspace", "attachments")
    digest = hashlib.md5(os.path.abspath(archive_path).encode("utf-8")).hexdigest()[:10]
    stem = os.path.splitext(os.path.basename(archive_path))[0] or "archive"
    target_dir = os.path.join(root, f"{stem}_{digest}")
    try:
        os.makedirs(target_dir, exist_ok=True)
    except OSError as e:
        logger.error("Create attachment dir failed: %s (%s)", target_dir, e)
        return {}

    names = set(zf.namelist())
    mapping: Dict[str, str] = {}
    for original, arcname in attachment_map.items():
        if not isinstance(arcname, str) or arcname not in names:
            logger.warning("Attachment entry missing in archive: %s", arcname)
            continue
        # 只取基名落盘：归档条目名不参与目录构造，避免 zip 路径穿越。
        dest = os.path.join(target_dir, os.path.basename(arcname))
        try:
            if not (os.path.isfile(dest) and os.path.getsize(dest)
                    == zf.getinfo(arcname).file_size):
                written = 0
                with zf.open(arcname) as src, open(dest, "wb") as out:
                    while True:
                        chunk = src.read(1 << 20)
                        if not chunk:
                            break
                        written += len(chunk)
                        if written > chat_assets.ASSET_EXTRACT_MAX_BYTES:
                            raise ValueError("attachment exceeds extraction limit")
                        out.write(chunk)
        except (OSError, KeyError, ValueError) as e:
            logger.warning("Extract attachment failed: %s (%s)", arcname, e)
            try:
                os.remove(dest)
            except OSError:
                pass
            continue
        mapping[str(original)] = dest

    logger.info("Extracted %d/%d archive attachments into %s",
                len(mapping), len(attachment_map), target_dir)
    return mapping


def _read_zip(path: str, extract_root: Optional[str]) -> Tuple[Any, Dict[str, Any]]:
    """读旧版 ZIP 容器（v2–v4）。"""
    with zipfile.ZipFile(path, "r") as zf:
        names = zf.namelist()
        entry = ENTRY_JSON if ENTRY_JSON in names else next(
            (n for n in names if n.lower().endswith(".json")), None)
        if entry is None:
            raise ValueError("Archive does not contain a chat_history.json entry.")
        with zf.open(entry) as f:
            payload = json.loads(f.read().decode("utf-8"))

        attachment_map: Dict[str, str] = {}
        placeholders: Dict[str, Dict[str, Any]] = {}
        if isinstance(payload, dict):
            raw_placeholders = payload.get("placeholders")
            if isinstance(raw_placeholders, dict):
                placeholders = {str(k): v for k, v in raw_placeholders.items()
                                if isinstance(v, dict)}
            assets = payload.get("assets")
            if isinstance(assets, dict) and assets:
                # v4：内容寻址资产，解到本地仓库并跨归档去重
                attachment_map = chat_assets.extract_assets_from_zip(
                    zf, assets, placeholders)
            else:
                # v2/v3：旧 attachments 目录，解到按归档哈希命名的目录
                attachment_map = _extract_attachments(zf, payload, path, extract_root)

    return payload, {
        "container": "zip",
        "archive_version": int((payload or {}).get("archive_version", ARCHIVE_VERSION)
                               if isinstance(payload, dict) else ARCHIVE_VERSION),
        "attachment_map": attachment_map,
        "asset_placeholders": placeholders,
    }


def remap_attachment_paths(messages: Iterable[Dict], attachment_map: Dict[str, str]) -> int:
    """把消息里的旧附件路径改写为解包后的新路径，返回改写处数。

    同时处理两处引用来源，缺一不可：

    * ``external_files`` 的 ``path`` / ``image_path``（缩略图与文件芯片）；
    * ``context_html`` 里的 ``cite://view?path=<url-encoded>`` 链接（正文里的
      附件跳转链接）——只改 ``external_files`` 会让这些链接指向旧机路径；
    * ``references[].path``（引用卡里"打开原文"指向的本机文件）；
    * ``remote_images[url]``（AI 回答里已缓存的远程图片，正文按 URL 索引它）；
    * 正文里高级 UI 组件标记内的成品文件路径（R 图卡等，见
      :func:`src.ui.components.card_registry.rewrite_card_paths`）——不改这些，
      导入后组件虽然重建，预览与下载却都指向旧机路径。
    """
    if not attachment_map:
        return 0
    changed = 0
    for msg in messages or []:
        if not isinstance(msg, dict):
            continue
        for item in msg.get("external_files") or []:
            if not isinstance(item, dict):
                continue
            for key in chat_assets.ATTACHMENT_PATH_KEYS:
                old = str(item.get(key) or "")
                new = attachment_map.get(old)
                if new:
                    item[key] = new
                    changed += 1
        for item in msg.get("references") or []:
            if not isinstance(item, dict):
                continue
            old = str(item.get(chat_assets.REFERENCE_PATH_KEY) or "")
            new = attachment_map.get(old)
            if new:
                item[chat_assets.REFERENCE_PATH_KEY] = new
                changed += 1
        remote = msg.get("remote_images")
        if isinstance(remote, dict):
            for url, old in list(remote.items()):
                new = attachment_map.get(str(old or ""))
                if new:
                    remote[url] = new
                    changed += 1
        content = msg.get("content")
        if isinstance(content, str) and content:
            content, hits = _rewrite_card_paths(content, attachment_map)
            changed += hits
            # 正文里裸写的路径（工作区产物、``file://`` 生图）：卡片改写只覆盖
            # 标记内部，纯文本里的路径必须单独替换，否则导入后仍指向源机器。
            content, hits = _rewrite_plain_paths(content, attachment_map)
            changed += hits
            if content != msg.get("content"):
                msg["content"] = content
        ctx = msg.get("context_html")
        if isinstance(ctx, str) and ctx:
            for old, new in attachment_map.items():
                for variant_old, variant_new in ((old, new),
                                                 (urllib.parse.quote(old), urllib.parse.quote(new))):
                    if variant_old and variant_old in ctx:
                        ctx = ctx.replace(variant_old, variant_new)
                        changed += 1
            msg["context_html"] = ctx
    if changed:
        logger.info("Remapped %d attachment reference(s) to extracted copies", changed)
    return changed


def _rewrite_card_paths(text: str, attachment_map: Dict[str, str]):
    """改写正文中组件标记内的文件路径（登记表不可用时原样返回）。"""
    try:
        from src.ui.components.card_registry import rewrite_card_paths
        return rewrite_card_paths(text, attachment_map)
    except Exception as e:  # pragma: no cover - 纯防御
        logger.debug("Card path rewrite skipped: %s", e)
        return text, 0


def _rewrite_plain_paths(text: str, mapping: Dict[str, str]) -> Tuple[str, int]:
    """改写正文里裸写的路径字面量，返回 ``(新文本, 改写处数)``。

    三种形态都要覆盖：原样、``file://`` URI（AI 生图）、URL 编码（``cite://``
    链接）。编码形态必须替换成编码后的新路径，否则链接会变成非法 URL。

    按原文从长到短处理：短路径可能是长路径的前缀，先替换短的会切坏长的。
    """
    hits = 0
    for old in sorted(mapping, key=len, reverse=True):
        new = str(mapping.get(old) or "")
        if not old or not new or old == new:
            continue
        pairs: List[Tuple[str, str]] = [(old, new)]
        try:
            import pathlib
            pairs.append((pathlib.Path(old).as_uri(), new))
        except (ValueError, OSError):
            pass
        quoted = urllib.parse.quote(old)
        if quoted != old:
            pairs.append((quoted, urllib.parse.quote(new)))
        for variant, replacement in pairs:
            if variant and variant in text:
                hits += text.count(variant)
                text = text.replace(variant, replacement)
    return text, hits
