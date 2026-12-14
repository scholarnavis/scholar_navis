"""对话级工作区文件读写与严格沙盒（**唯一事实源**）。

目录划分（全部位于 ``<BASE_DIR>/scholar_workspace`` 下）：

* ``outputs/<对话标签名>/`` —— 给用户交付的结果文件（报告、整理后的数据表、脚本等）。
  持久化保留，不被 :mod:`src.core.workspace_gc` 自动清理；被对话引用时纳入
  :mod:`src.core.workspace_refs` 归档与路径重映射范围。
* ``scratch/<对话标签名>/`` —— AI 自己的中间工作文件（笔记、原始片段缓冲、多步分析
  草稿、从浏览器导入的 ``inputs/`` 原始数据等），用于减少上下文 token 占用、提升长任务效率。
  与结果目录隔离，由 :mod:`src.core.workspace_gc` 按 TTL 统一清理。

沙盒约束（防提示词注入 / 路径穿越 / 符号链接逃逸）：

* 工具层只接收**相对路径**与枚举型 ``scope``（``output`` | ``scratch``）；
* 拒绝空路径、空字节、绝对路径、Windows 盘符 / UNC 前缀、``..``、控制字符与非法文件名；
* 从沙盒根目录到目标路径逐级检查，**禁止**穿过或覆盖任何符号链接；
* 规范化（``realpath``）后二次校验 ``ensure_within(tab_root, target)``；
* 限制单次写入体积、文件总大小、嵌套深度与单会话文件数，并走原子写。
"""

from __future__ import annotations

import hashlib
import logging
import mimetypes
import os
import pathlib
import re
import threading
from typing import Any, Dict, List, Optional, Tuple

from src.core import BASE_DIR, safe_io

logger = logging.getLogger("Core.WorkspaceFiles")

WORKSPACE_DIRNAME = "scholar_workspace"
OUTPUTS_DIRNAME = "outputs"
SCRATCH_DIRNAME = "scratch"

SCOPE_OUTPUT = "output"
SCOPE_SCRATCH = "scratch"
VALID_SCOPES = (SCOPE_OUTPUT, SCOPE_SCRATCH)

DEFAULT_TAB_DIRNAME = "default"
MAX_TAB_DIR_CHARS = 80
MAX_FILENAME_CHARS = 180
MAX_PATH_DEPTH = 8
MAX_WRITE_BYTES = 10 * 1024 * 1024       # 单次文本写入上限 10 MiB
MAX_FILE_BYTES = 32 * 1024 * 1024        # 单文件（含追加 / 导入）上限 32 MiB
MAX_FILES_PER_DIR = 200                  # 单会话单区最多保留文件数
DEFAULT_READ_MAX_CHARS = 20_000

_FORBIDDEN_NAME_CHARS_RE = re.compile(r'[/\\:*?"<>|\x00-\x1f\x7f]')
_WINDOWS_RESERVED_NAMES = frozenset({
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
})

_TEXT_SNIFF_EXT_MAP = {
    ".fasta": "fasta",
    ".fa": "fasta",
    ".fna": "fasta",
    ".faa": "fasta",
    ".ffn": "fasta",
    ".fastq": "fastq",
    ".fq": "fastq",
    ".gff": "gff",
    ".gff3": "gff",
    ".gtf": "gtf",
    ".vcf": "vcf",
    ".bed": "bed",
    ".csv": "csv",
    ".tsv": "tsv",
    ".txt": "text",
    ".md": "markdown",
    ".json": "json",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".xml": "xml",
    ".html": "html",
    ".htm": "html",
    ".newick": "newick",
    ".nwk": "newick",
}

# 并发子 Agent / 多工具并行写同一会话沙盒时的互斥锁
_IO_LOCK = threading.Lock()


class SandboxViolationError(ValueError):
    """沙盒路径或配额校验失败。"""


def outputs_root() -> str:
    """结果文件根目录（``<BASE_DIR>/scholar_workspace/outputs``）。"""
    return os.path.join(BASE_DIR, WORKSPACE_DIRNAME, OUTPUTS_DIRNAME)


def scratch_root() -> str:
    """中间文件根目录（``<BASE_DIR>/scholar_workspace/scratch``）。"""
    return os.path.join(BASE_DIR, WORKSPACE_DIRNAME, SCRATCH_DIRNAME)


def scope_root(scope: str) -> str:
    """返回指定 ``scope`` 的沙盒根目录。"""
    norm = str(scope or SCOPE_OUTPUT).strip().lower()
    if norm == SCOPE_OUTPUT:
        return outputs_root()
    if norm == SCOPE_SCRATCH:
        return scratch_root()
    raise SandboxViolationError(
        f"Invalid workspace scope '{scope}'; expected one of {VALID_SCOPES}."
    )


def _sanitize_component(raw: str, *, max_len: int, label: str) -> str:
    text = str(raw or "").strip()
    if not text:
        raise SandboxViolationError(f"Empty {label} is not allowed.")
    if "\x00" in text or any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
        raise SandboxViolationError(f"Control characters are not allowed in {label}.")
    if _FORBIDDEN_NAME_CHARS_RE.search(text):
        raise SandboxViolationError(f"Illegal path character in {label}: {text!r}")
    text = text.rstrip(" .")
    if text in ("", ".", ".."):
        raise SandboxViolationError(f"Invalid {label}: {raw!r}")
    stem = text.split(".")[0].upper()
    if stem in _WINDOWS_RESERVED_NAMES:
        raise SandboxViolationError(f"Reserved filename in {label}: {text!r}")
    if len(text) > max_len:
        raise SandboxViolationError(f"{label} exceeds {max_len} characters.")
    return text


def sanitize_tab_dir_name(tab_name: Any, conversation_id: str = "") -> str:
    """把对话标签名归一为安全的单层目录名（保留中文与可读字符）。"""
    raw = str(tab_name or "")
    # 折叠控制字符与空白
    collapsed = "".join(
        (" " if ch < " " or ch == "\x7f" else ch) for ch in raw
    ).strip()
    # 把系统非法文件名字符替换为下划线，保留中英文可读性
    cleaned = _FORBIDDEN_NAME_CHARS_RE.sub("_", collapsed)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    if len(cleaned) > MAX_TAB_DIR_CHARS:
        cleaned = cleaned[:MAX_TAB_DIR_CHARS].rstrip(" .")

    if not cleaned or cleaned in (".", ".."):
        cid = re.sub(r"[^A-Za-z0-9_-]", "", str(conversation_id or ""))[:24]
        cleaned = cid or DEFAULT_TAB_DIRNAME

    stem = cleaned.split(".")[0].upper()
    if stem in _WINDOWS_RESERVED_NAMES:
        cleaned = f"_{cleaned}"
    return cleaned


def tab_dir(scope: str, tab_name: Any = "", conversation_id: str = "") -> str:
    """返回当前对话在 ``scope`` 下的专属目录路径。"""
    base = scope_root(scope)
    folder = sanitize_tab_dir_name(tab_name, conversation_id=conversation_id)
    candidate = os.path.join(base, folder)
    if not safe_io.ensure_within(base, candidate) or os.path.realpath(candidate) == os.path.realpath(base):
        raise SandboxViolationError("Resolved conversation directory escapes sandbox root.")
    return candidate


def _assert_no_symlink_along(root: str, target: str) -> None:
    """确认从 ``root`` 到 ``target`` 沿途（含两端）没有任何现存路径是符号链接。"""
    root_abs = os.path.abspath(root)
    target_abs = os.path.abspath(target)
    if os.path.islink(root_abs):
        raise SandboxViolationError("Sandbox root cannot be a symlink.")
    rel = os.path.relpath(target_abs, root_abs)
    if rel == ".." or rel.startswith(".." + os.sep):
        raise SandboxViolationError("Path traversal outside sandbox is forbidden.")
    cur = root_abs
    if rel != ".":
        for part in rel.split(os.sep):
            cur = os.path.join(cur, part)
            if os.path.islink(cur):
                raise SandboxViolationError(f"Symlink detected inside sandbox path: {part!r}")


def resolve_sandbox_path(
    scope: str,
    relative_path: Any,
    *,
    tab_name: Any = "",
    conversation_id: str = "",
) -> Tuple[str, str, str]:
    """严格解析并校验沙盒相对路径。

    :return: ``(tab_root_abs, target_abs, normalized_rel_posix)``
    :raises SandboxViolationError: 任何越界、穿越、符号链接或非法字符均抛错。
    """
    norm_scope = str(scope or SCOPE_OUTPUT).strip().lower()
    s_root = scope_root(norm_scope)
    t_root = tab_dir(norm_scope, tab_name, conversation_id=conversation_id)

    raw = str(relative_path or "").strip()
    if not raw:
        raise SandboxViolationError("relative_path must not be empty.")
    if "\x00" in raw or any(ord(ch) < 32 or ord(ch) == 127 for ch in raw):
        raise SandboxViolationError("relative_path contains invalid control characters.")
    if raw.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:", raw):
        raise SandboxViolationError(
            "Absolute paths and drive letters are forbidden; provide a relative path inside the conversation sandbox."
        )

    parts = [p for p in raw.replace("\\", "/").split("/") if p != ""]
    if not parts:
        raise SandboxViolationError("relative_path must point to a file inside the sandbox.")
    if len(parts) > MAX_PATH_DEPTH:
        raise SandboxViolationError(f"Path depth exceeds maximum of {MAX_PATH_DEPTH} segments.")

    clean_parts = [
        _sanitize_component(p, max_len=MAX_FILENAME_CHARS, label="path segment")
        for p in parts
    ]
    rel_posix = "/".join(clean_parts)
    target = os.path.abspath(os.path.join(t_root, *clean_parts))

    # 1) 从 scope_root -> tab_root -> target 逐级禁止符号链接
    _assert_no_symlink_along(s_root, t_root)
    _assert_no_symlink_along(t_root, target)

    # 2) realpath 边界核对（防御任何操作系统别名/链接逃逸）
    if not safe_io.ensure_within(s_root, t_root):
        raise SandboxViolationError("Conversation root escaped scope sandbox.")
    if not safe_io.ensure_within(t_root, target):
        raise SandboxViolationError("Target path escaped conversation sandbox.")
    if os.path.realpath(target) == os.path.realpath(t_root):
        raise SandboxViolationError("Target path cannot be the sandbox root directory itself.")
    if os.path.isdir(target):
        raise SandboxViolationError(f"Target path '{rel_posix}' is an existing directory.")

    return os.path.abspath(t_root), target, rel_posix


def file_uri_for(local_path: str) -> str:
    """生成正确 percent-encode 的 ``file://`` URI（兼容中文与空格目录名）。"""
    return pathlib.Path(os.path.abspath(local_path)).as_uri()


def _count_files(root: str) -> int:
    if not os.path.isdir(root):
        return 0
    total = 0
    for _cur, _dirs, files in os.walk(root, followlinks=False):
        total += len(files)
    return total


def sniff_data_preview(raw_bytes: bytes, filename: str = "") -> Dict[str, Any]:
    """探测导入数据的格式标签、是否为文本以及轻量头部预览（不加载外部依赖）。"""
    lower = str(filename or "").strip().lower()
    if raw_bytes.startswith(b"%PDF-"):
        return {"format": "pdf", "is_text": False, "line_count": None, "preview": ""}
    if raw_bytes.startswith(b"\x1f\x8b"):
        return {"format": "gzip", "is_text": False, "line_count": None, "preview": ""}
    if raw_bytes.startswith(b"PK\x03\x04"):
        return {"format": "zip", "is_text": False, "line_count": None, "preview": ""}

    # 二进制检测：前 4 KiB 含 NUL 字节视为二进制
    head = raw_bytes[:4096]
    if b"\x00" in head:
        fmt = "bam" if lower.endswith(".bam") else "binary"
        return {"format": fmt, "is_text": False, "line_count": None, "preview": ""}

    # 尝试按扩展名推断格式
    fmt = "text"
    for ext, tag in _TEXT_SNIFF_EXT_MAP.items():
        if lower.endswith(ext):
            fmt = tag
            break

    decoded_head = head.decode("utf-8", errors="replace")
    stripped_head = decoded_head.lstrip()
    if fmt == "text":
        if stripped_head.startswith(">"):
            fmt = "fasta"
        elif stripped_head.startswith("{") or stripped_head.startswith("["):
            fmt = "json"
        elif "##gff-version" in stripped_head[:128].lower():
            fmt = "gff"
        elif "##fileformat=vcf" in stripped_head[:128].lower():
            fmt = "vcf"

    line_count = raw_bytes.count(b"\n") + (1 if raw_bytes and not raw_bytes.endswith(b"\n") else 0)
    preview_lines = [ln.rstrip("\r") for ln in decoded_head.splitlines()[:6]]
    preview = "\n".join(preview_lines).strip()
    if len(preview) > 400:
        preview = preview[:399] + "…"

    return {
        "format": fmt,
        "is_text": True,
        "line_count": line_count,
        "preview": preview,
    }


def _sanitize_import_relative_path(raw_name: Any, subdir: str = "inputs") -> str:
    """把来自浏览器的文件名/相对路径整理成安全的多段相对路径。"""
    text = str(raw_name or "").strip().replace("\\", "/")
    raw_parts = [p.strip() for p in text.split("/") if p.strip() not in ("", ".")]
    safe_parts: List[str] = []
    for part in raw_parts:
        if part == "..":
            raise SandboxViolationError("Path traversal ('..') is forbidden in import path.")
        # 把不适合做文件名的字符收敛为下划线，保证网页标题/URL文件名可安全落盘
        cleaned = _FORBIDDEN_NAME_CHARS_RE.sub("_", part).strip(" .")
        cleaned = re.sub(r"\s+", " ", cleaned)
        if not cleaned or cleaned in (".", ".."):
            continue
        stem = cleaned.split(".")[0].upper()
        if stem in _WINDOWS_RESERVED_NAMES:
            cleaned = f"_{cleaned}"
        if len(cleaned) > MAX_FILENAME_CHARS:
            root, ext = os.path.splitext(cleaned)
            keep = max(16, MAX_FILENAME_CHARS - len(ext[:24]))
            cleaned = root[:keep] + ext[:24]
        safe_parts.append(cleaned)

    if not safe_parts:
        safe_parts = ["imported_data.txt"]

    clean_sub = str(subdir or "").strip().strip("/\\")
    if clean_sub and safe_parts[0] != clean_sub:
        safe_parts = [clean_sub, *safe_parts]
    if len(safe_parts) > MAX_PATH_DEPTH:
        safe_parts = safe_parts[: MAX_PATH_DEPTH - 1] + [safe_parts[-1]]
    return "/".join(safe_parts)


def import_file(
    relative_path: str,
    content: bytes,
    *,
    scope: str = SCOPE_SCRATCH,
    subdir: str = "inputs",
    source_url: str = "",
    content_type: str = "",
    tab_name: Any = "",
    conversation_id: str = "",
) -> Dict[str, Any]:
    """将浏览器抓取/下载的原始数据原子写入对话沙盒（默认 ``scratch/<tab>/inputs/``）。"""
    norm_scope = str(scope or SCOPE_SCRATCH).strip().lower()
    if not isinstance(content, (bytes, bytearray)):
        raise SandboxViolationError("Imported content must be bytes.")
    data = bytes(content)
    if len(data) == 0:
        raise SandboxViolationError("Imported content must not be empty.")
    if len(data) > MAX_FILE_BYTES:
        raise SandboxViolationError(
            f"Imported file size ({len(data)} bytes) exceeds limit ({MAX_FILE_BYTES} bytes)."
        )

    sanitized_rel = _sanitize_import_relative_path(relative_path, subdir=subdir)
    sha256_hex = hashlib.sha256(data).hexdigest()
    sniff = sniff_data_preview(data, sanitized_rel)

    with _IO_LOCK:
        t_root, target, rel_posix = resolve_sandbox_path(
            norm_scope, sanitized_rel, tab_name=tab_name, conversation_id=conversation_id
        )
        creating_new = not os.path.exists(target)
        if creating_new and _count_files(t_root) >= MAX_FILES_PER_DIR:
            raise SandboxViolationError(
                f"File limit ({MAX_FILES_PER_DIR}) reached in {norm_scope} sandbox."
            )
        os.makedirs(os.path.dirname(target), exist_ok=True)
        _assert_no_symlink_along(t_root, target)
        if not safe_io.ensure_within(t_root, target):
            raise SandboxViolationError("Target escaped sandbox after directory creation.")
        safe_io.atomic_write_bytes(target, data)

    uri = file_uri_for(target)
    display_name = os.path.basename(rel_posix)
    logger.info(
        "Workspace file imported (%s/%s): %s (%d bytes, fmt=%s)",
        norm_scope,
        os.path.basename(t_root),
        rel_posix,
        len(data),
        sniff["format"],
    )
    out: Dict[str, Any] = {
        "status": "success",
        "scope": norm_scope,
        "tab_folder": os.path.basename(t_root),
        "relative_path": rel_posix,
        "filename": display_name,
        "local_path": target,
        "file_uri": uri,
        "size_bytes": len(data),
        "sha256": sha256_hex,
        "source_url": str(source_url or "")[:1000],
        "content_type": str(content_type or "")[:120],
        "format": sniff["format"],
        "is_text": sniff["is_text"],
        "line_count": sniff["line_count"],
        "preview": sniff["preview"],
    }
    if norm_scope == SCOPE_OUTPUT:
        out["markdown_link"] = f"[{display_name}]({uri})"
    return out


def write_file(
    relative_path: str,
    content: str,
    *,
    scope: str = SCOPE_OUTPUT,
    mode: str = "overwrite",
    tab_name: Any = "",
    conversation_id: str = "",
) -> Dict[str, Any]:
    """在当前对话的沙盒目录内安全写入 UTF-8 文本文件。"""
    norm_scope = str(scope or SCOPE_OUTPUT).strip().lower()
    norm_mode = str(mode or "overwrite").strip().lower()
    if norm_mode not in ("overwrite", "append"):
        raise SandboxViolationError(
            f"Invalid write mode '{mode}'; expected 'overwrite' or 'append'."
        )
    if not isinstance(content, str):
        content = str(content or "")

    payload_bytes = content.encode("utf-8")
    if len(payload_bytes) > MAX_WRITE_BYTES:
        raise SandboxViolationError(
            f"Write size ({len(payload_bytes)} bytes) exceeds single-write limit ({MAX_WRITE_BYTES} bytes)."
        )

    with _IO_LOCK:
        t_root, target, rel_posix = resolve_sandbox_path(
            norm_scope, relative_path, tab_name=tab_name, conversation_id=conversation_id
        )

        # 新建文件前检查单会话文件数量配额
        creating_new = not os.path.exists(target)
        if creating_new and _count_files(t_root) >= MAX_FILES_PER_DIR:
            raise SandboxViolationError(
                f"File limit ({MAX_FILES_PER_DIR}) reached in {norm_scope} sandbox."
            )

        final_text = content
        if norm_mode == "append" and os.path.exists(target):
            with open(target, "r", encoding="utf-8", errors="replace") as f:
                existing = f.read()
            final_text = existing + content

        final_bytes = len(final_text.encode("utf-8"))
        if final_bytes > MAX_FILE_BYTES:
            raise SandboxViolationError(
                f"Resulting file size ({final_bytes} bytes) exceeds limit ({MAX_FILE_BYTES} bytes)."
            )

        os.makedirs(os.path.dirname(target), exist_ok=True)
        # 创建目录后再次校验无符号链接逃逸
        _assert_no_symlink_along(t_root, target)
        if not safe_io.ensure_within(t_root, target):
            raise SandboxViolationError("Target escaped sandbox after directory creation.")

        safe_io.atomic_write_text(target, final_text)

    uri = file_uri_for(target)
    display_name = os.path.basename(rel_posix)
    logger.info(
        "Workspace file written (%s/%s): %s (%d bytes)",
        norm_scope,
        os.path.basename(t_root),
        rel_posix,
        len(payload_bytes),
    )
    out: Dict[str, Any] = {
        "status": "success",
        "scope": norm_scope,
        "mode": norm_mode,
        "tab_folder": os.path.basename(t_root),
        "relative_path": rel_posix,
        "local_path": target,
        "file_uri": uri,
        "bytes_written": len(payload_bytes),
        "total_bytes": final_bytes,
    }
    if norm_scope == SCOPE_OUTPUT:
        out["markdown_link"] = f"[{display_name}]({uri})"
    return out


def read_file(
    relative_path: str,
    *,
    scope: str = SCOPE_SCRATCH,
    offset_chars: int = 0,
    max_chars: Optional[int] = None,
    tab_name: Any = "",
    conversation_id: str = "",
) -> Dict[str, Any]:
    """从当前对话沙盒目录安全读取 UTF-8 文本文件（支持分段偏移）。"""
    norm_scope = str(scope or SCOPE_SCRATCH).strip().lower()
    t_root, target, rel_posix = resolve_sandbox_path(
        norm_scope, relative_path, tab_name=tab_name, conversation_id=conversation_id
    )
    if not os.path.isfile(target):
        return {
            "status": "not_found",
            "scope": norm_scope,
            "relative_path": rel_posix,
            "message": f"File '{rel_posix}' does not exist in {norm_scope} sandbox.",
        }

    size_bytes = os.path.getsize(target)
    if size_bytes > MAX_FILE_BYTES:
        raise SandboxViolationError(
            f"File '{rel_posix}' ({size_bytes} bytes) exceeds readable limit ({MAX_FILE_BYTES} bytes)."
        )

    with open(target, "r", encoding="utf-8", errors="replace") as f:
        full_text = f.read()

    total_chars = len(full_text)
    start = max(0, int(offset_chars or 0))
    limit = DEFAULT_READ_MAX_CHARS if max_chars is None else max(1, int(max_chars))
    chunk = full_text[start:start + limit]
    end = start + len(chunk)
    truncated = end < total_chars

    return {
        "status": "success",
        "scope": norm_scope,
        "tab_folder": os.path.basename(t_root),
        "relative_path": rel_posix,
        "local_path": target,
        "file_uri": file_uri_for(target),
        "total_chars": total_chars,
        "offset_chars": start,
        "returned_chars": len(chunk),
        "truncated": truncated,
        "next_offset": end if truncated else None,
        "content": chunk,
    }


def _guess_mime_type(target_path: str, fmt: str, is_text: bool) -> str:
    ext = os.path.splitext(target_path)[1].lower()
    explicit = {
        ".md": "text/markdown; charset=utf-8",
        ".markdown": "text/markdown; charset=utf-8",
        ".csv": "text/csv; charset=utf-8",
        ".tsv": "text/tab-separated-values; charset=utf-8",
        ".json": "application/json; charset=utf-8",
        ".jsonl": "application/x-ndjson; charset=utf-8",
        ".svg": "image/svg+xml",
        ".fasta": "text/plain; charset=utf-8",
        ".fa": "text/plain; charset=utf-8",
        ".fna": "text/plain; charset=utf-8",
        ".faa": "text/plain; charset=utf-8",
        ".fastq": "text/plain; charset=utf-8",
        ".gff": "text/plain; charset=utf-8",
        ".gff3": "text/plain; charset=utf-8",
        ".gtf": "text/plain; charset=utf-8",
        ".vcf": "text/plain; charset=utf-8",
        ".bed": "text/plain; charset=utf-8",
    }
    if ext in explicit:
        return explicit[ext]
    guessed, _ = mimetypes.guess_type(target_path)
    if guessed:
        if is_text and guessed.startswith("text/") and "charset=" not in guessed:
            return f"{guessed}; charset=utf-8"
        return guessed
    if fmt == "json":
        return "application/json; charset=utf-8"
    return "text/plain; charset=utf-8" if is_text else "application/octet-stream"


def read_file_bytes(
    relative_path: str,
    *,
    scope: str = SCOPE_OUTPUT,
    max_bytes: int = 24 * 1024 * 1024,
    tab_name: Any = "",
    conversation_id: str = "",
) -> Dict[str, Any]:
    """从当前对话沙盒安全读取原始字节（供扩展预览 / 下载回传，含大小与符号链接校验）。"""
    norm_scope = str(scope or SCOPE_OUTPUT).strip().lower()
    t_root, target, rel_posix = resolve_sandbox_path(
        norm_scope, relative_path, tab_name=tab_name, conversation_id=conversation_id
    )
    if not os.path.isfile(target):
        return {
            "status": "not_found",
            "scope": norm_scope,
            "relative_path": rel_posix,
            "message": f"File '{rel_posix}' does not exist in {norm_scope} sandbox.",
        }

    size_bytes = os.path.getsize(target)
    limit = max(1, int(max_bytes or MAX_FILE_BYTES))
    if size_bytes > limit:
        raise SandboxViolationError(
            f"File '{rel_posix}' ({size_bytes} bytes) exceeds transfer limit ({limit} bytes)."
        )

    with open(target, "rb") as f:
        raw_bytes = f.read()

    sniff = sniff_data_preview(raw_bytes, rel_posix)
    content_type = _guess_mime_type(target, sniff["format"], sniff["is_text"])
    return {
        "status": "success",
        "scope": norm_scope,
        "tab_folder": os.path.basename(t_root),
        "relative_path": rel_posix,
        "filename": os.path.basename(rel_posix),
        "local_path": target,
        "file_uri": file_uri_for(target),
        "size_bytes": len(raw_bytes),
        "content_type": content_type,
        "format": sniff["format"],
        "is_text": sniff["is_text"],
        "line_count": sniff["line_count"],
        "bytes": raw_bytes,
    }


def list_files(
    *,
    scope: str = "all",
    tab_name: Any = "",
    conversation_id: str = "",
) -> Dict[str, Any]:
    """列出当前对话沙盒内的文件列表。"""
    req = str(scope or "all").strip().lower()
    if req == "all":
        scopes = VALID_SCOPES
    elif req in VALID_SCOPES:
        scopes = (req,)
    else:
        raise SandboxViolationError(
            f"Invalid scope '{scope}'; expected 'all', 'output', or 'scratch'."
        )

    listing: Dict[str, List[Dict[str, Any]]] = {}
    for sc in scopes:
        t_root = tab_dir(sc, tab_name, conversation_id=conversation_id)
        entries: List[Dict[str, Any]] = []
        if os.path.isdir(t_root) and not os.path.islink(t_root):
            for current, dirs, files in os.walk(t_root, followlinks=False):
                # 跳过任何符号链接子目录
                dirs[:] = sorted(
                    d for d in dirs if not os.path.islink(os.path.join(current, d))
                )
                for fname in sorted(files):
                    fpath = os.path.join(current, fname)
                    if os.path.islink(fpath):
                        continue
                    if not safe_io.ensure_within(t_root, fpath):
                        continue
                    rel = os.path.relpath(fpath, t_root).replace(os.sep, "/")
                    try:
                        size = os.path.getsize(fpath)
                    except OSError:
                        size = 0
                    item: Dict[str, Any] = {
                        "relative_path": rel,
                        "size_bytes": size,
                        "local_path": fpath,
                        "file_uri": file_uri_for(fpath),
                    }
                    if sc == SCOPE_OUTPUT:
                        item["markdown_link"] = f"[{fname}]({item['file_uri']})"
                    entries.append(item)
        listing[sc] = entries

    return {
        "status": "success",
        "tab_folder": sanitize_tab_dir_name(tab_name, conversation_id=conversation_id),
        "files": listing,
    }
