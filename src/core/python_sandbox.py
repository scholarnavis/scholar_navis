"""Python Subprocess Sandbox (workspace analysis execution boundary)
==================================================================

与 :mod:`src.core.r_sandbox` 采用同一套进程隔离思想，供 Agent 在当前对话的
工作区沙盒中执行数据分析、格式清洗、统计汇总与序列预处理脚本：

1. **进程资源上限**：墙钟超时 + POSIX ``ulimit``（CPU 时间、Linux 地址空间、
   单文件大小、禁用 core dump），并用 ``sh -c 'ulimit ...; exec "$0" "$@"'``
   替代线程不安全的 ``preexec_fn``；
2. **私有 TMPDIR 与确定环境**：固定时区（UTC）、单线程 BLAS/OpenMP、无头
   Matplotlib（``MPLBACKEND=Agg``）与 UTF-8 I/O；
3. **工作区绑定**：``cwd`` 固定为 ``scratch/<tab>/``（浏览器导入数据在
   ``inputs/`` 下），输出目录通过 ``NAVIS_OUTPUT_DIR``（``outputs/<tab>/``）
   注入；执行完成后自动扫描新生成/更新的交付文件并返回 ``markdown_link``。
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
import tempfile
import uuid
from contextlib import contextmanager
from typing import Any, Dict, Iterator, List, Optional, Tuple

from src.core import safe_io, workspace_files
from src.core.platform_env import is_linux, is_windows, no_window_flags

logger = logging.getLogger("Core.PythonSandbox")

PYTHON_TIMEOUT_SECONDS = 120
PYTHON_MAX_CPU_SECONDS = 120
PYTHON_MAX_MEMORY_KB = 4 * 1024 * 1024
PYTHON_MAX_FILE_BLOCKS = 512 * 1024        # 256 MiB per file written by subprocess
PYTHON_MAX_CODE_BYTES = 512 * 1024         # 512 KiB max script length
PYTHON_MAX_OUTPUT_CHARS = 16_000
PYTHON_TIMEZONE = "UTC"
PYTHON_BLAS_THREADS = "1"

_THREAD_ENV_KEYS = ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS")
_SIGXCPU_RETURNCODE = -24
_MEMORY_ERROR_MARKERS = ("memoryerror", "std::bad_alloc", "cannot allocate memory")


def _ulimit_prefix() -> str:
    parts = [
        "ulimit -c 0 2>/dev/null || :",
        f"ulimit -t {PYTHON_MAX_CPU_SECONDS} 2>/dev/null || :",
        f"ulimit -f {PYTHON_MAX_FILE_BLOCKS} 2>/dev/null || :",
    ]
    if is_linux():
        parts.append(f"ulimit -v {PYTHON_MAX_MEMORY_KB} 2>/dev/null || :")
    return "; ".join(parts)


def python_argv(script_path: str) -> List[str]:
    """构建受限 Python 子进程命令行（兼容源码 .venv 与冻结发行包）。"""
    if getattr(sys, "frozen", False):
        base = [sys.executable, "--run-python-sandbox", script_path]
    else:
        base = [sys.executable, "-s", script_path]
    if is_windows():
        return base
    return ["/bin/sh", "-c", _ulimit_prefix() + '; exec "$0" "$@"', *base]


def _job_token(job_id: str) -> str:
    token = "".join(c for c in str(job_id or "") if c.isalnum() or c in "-_")
    return token[:40] or "py"


@contextmanager
def job_environment(
    job_id: str,
    *,
    scratch_dir: str,
    output_dir: str,
) -> Iterator[Tuple[Dict[str, str], str]]:
    """创建隔离的执行环境变量与私有临时目录，退出时自动清理。"""
    workdir = tempfile.mkdtemp(prefix=f"navis-py-{_job_token(job_id)}-")
    try:
        env = os.environ.copy()
        env["TMPDIR"] = workdir
        env["TEMP"] = workdir
        env["TMP"] = workdir
        env["TZ"] = PYTHON_TIMEZONE
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        env["PYTHONNOUSERSITE"] = "1"
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["MPLBACKEND"] = "Agg"
        env["NAVIS_SCRATCH_DIR"] = scratch_dir
        env["NAVIS_INPUT_DIR"] = os.path.join(scratch_dir, "inputs")
        env["NAVIS_OUTPUT_DIR"] = output_dir
        for key in _THREAD_ENV_KEYS:
            env[key] = PYTHON_BLAS_THREADS
        yield env, workdir
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def _truncate_output(text: str, limit: int = PYTHON_MAX_OUTPUT_CHARS) -> Tuple[str, bool]:
    s = str(text or "")
    if len(s) <= limit:
        return s, False
    head = s[: limit - 64]
    return f"{head}\n...[truncated {len(s) - len(head)} chars]", True


def describe_failure(returncode: int, output: str) -> str:
    if returncode == _SIGXCPU_RETURNCODE:
        return (
            f"Python exceeded the {PYTHON_MAX_CPU_SECONDS}s CPU limit and was terminated. "
            "Simplify the script or process data in smaller chunks."
        )
    if is_linux():
        low = (output or "").lower()
        if any(marker in low for marker in _MEMORY_ERROR_MARKERS):
            return (
                f"Python hit the {PYTHON_MAX_MEMORY_KB // (1024 * 1024)} GiB memory limit. "
                "Stream or filter rows in chunks instead of loading everything at once."
            )
    return ""


def _snapshot_tree(root: str) -> Dict[str, Tuple[int, int]]:
    snap: Dict[str, Tuple[int, int]] = {}
    if not os.path.isdir(root) or os.path.islink(root):
        return snap
    for current, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = sorted(d for d in dirs if not os.path.islink(os.path.join(current, d)))
        for fname in sorted(files):
            fpath = os.path.join(current, fname)
            if os.path.islink(fpath) or not safe_io.ensure_within(root, fpath):
                continue
            try:
                st = os.stat(fpath, follow_symlinks=False)
                rel = os.path.relpath(fpath, root).replace(os.sep, "/")
                snap[rel] = (int(st.st_mtime_ns), int(st.st_size))
            except OSError:
                continue
    return snap


def run_workspace_python(
    code: str,
    *,
    tab_name: Any = "",
    conversation_id: str = "",
    timeout_seconds: Optional[int] = None,
) -> Dict[str, Any]:
    """在当前对话工作区沙盒中运行 Python 脚本并返回输出与新产物清单。"""
    src_code = str(code or "")
    if not src_code.strip():
        raise workspace_files.SandboxViolationError("Python code must not be empty.")
    code_bytes = src_code.encode("utf-8")
    if len(code_bytes) > PYTHON_MAX_CODE_BYTES:
        raise workspace_files.SandboxViolationError(
            f"Python script ({len(code_bytes)} bytes) exceeds limit ({PYTHON_MAX_CODE_BYTES} bytes)."
        )

    scratch_root = workspace_files.scope_root(workspace_files.SCOPE_SCRATCH)
    output_root = workspace_files.scope_root(workspace_files.SCOPE_OUTPUT)
    scratch_dir = workspace_files.tab_dir(
        workspace_files.SCOPE_SCRATCH, tab_name, conversation_id=conversation_id
    )
    output_dir = workspace_files.tab_dir(
        workspace_files.SCOPE_OUTPUT, tab_name, conversation_id=conversation_id
    )
    os.makedirs(scratch_dir, exist_ok=True)
    os.makedirs(os.path.join(scratch_dir, "inputs"), exist_ok=True)
    os.makedirs(output_dir, exist_ok=True)

    workspace_files._assert_no_symlink_along(scratch_root, scratch_dir)
    workspace_files._assert_no_symlink_along(output_root, output_dir)

    before_outputs = _snapshot_tree(output_dir)
    timeout = PYTHON_TIMEOUT_SECONDS
    if timeout_seconds is not None:
        try:
            timeout = max(5, min(PYTHON_TIMEOUT_SECONDS, int(timeout_seconds)))
        except (TypeError, ValueError):
            timeout = PYTHON_TIMEOUT_SECONDS

    job_id = uuid.uuid4().hex[:12]
    with job_environment(job_id, scratch_dir=scratch_dir, output_dir=output_dir) as (env, workdir):
        script_path = os.path.join(workdir, "run_task.py")
        safe_io.atomic_write_text(script_path, src_code)
        argv = python_argv(script_path)
        try:
            proc = subprocess.run(
                argv,
                cwd=scratch_dir,
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                creationflags=no_window_flags(),
            )
            returncode = int(proc.returncode)
            stdout_raw = proc.stdout or ""
            stderr_raw = proc.stderr or ""
            timed_out = False
        except subprocess.TimeoutExpired as exc:
            returncode = -1
            stdout_raw = exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
            stderr_raw = exc.stderr.decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
            timed_out = True

    stdout, stdout_trunc = _truncate_output(stdout_raw)
    stderr, stderr_trunc = _truncate_output(stderr_raw)

    after_outputs = _snapshot_tree(output_dir)
    produced_outputs: List[Dict[str, Any]] = []
    for rel, stat_pair in sorted(after_outputs.items()):
        if before_outputs.get(rel) != stat_pair:
            fpath = os.path.join(output_dir, *rel.split("/"))
            if os.path.isfile(fpath) and not os.path.islink(fpath) and safe_io.ensure_within(output_dir, fpath):
                uri = workspace_files.file_uri_for(fpath)
                fname = os.path.basename(rel)
                produced_outputs.append({
                    "relative_path": rel,
                    "size_bytes": stat_pair[1],
                    "local_path": fpath,
                    "file_uri": uri,
                    "markdown_link": f"[{fname}]({uri})",
                })

    hint = describe_failure(returncode, f"{stdout_raw}\n{stderr_raw}")
    if timed_out:
        status = "timeout"
        hint = hint or f"Python script timed out after {timeout}s."
    elif returncode == 0:
        status = "success"
    else:
        status = "error"

    return {
        "status": status,
        "returncode": returncode,
        "tab_folder": workspace_files.sanitize_tab_dir_name(tab_name, conversation_id=conversation_id),
        "cwd": scratch_dir,
        "input_dir": os.path.join(scratch_dir, "inputs"),
        "output_dir": output_dir,
        "stdout": stdout,
        "stderr": stderr,
        "stdout_truncated": stdout_trunc,
        "stderr_truncated": stderr_trunc,
        "produced_outputs": produced_outputs,
        "hint": hint,
    }
