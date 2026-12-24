"""Python Subprocess Sandbox & Runtime Detector (workspace analysis execution boundary)
======================================================================================

与 :mod:`src.core.r_sandbox` / :mod:`src.core.r_engine` 采用同一套进程隔离与运行时探测思想，
供 Agent 在当前对话的工作区沙盒中执行数据分析、格式清洗、统计汇总与序列预处理脚本：

1. **运行时解析优先级**（:func:`resolve_python_runtime`）：
   - **用户自定义解释器**（设置项 ``python_path``，如 conda / venv / 系统 Python）—— 最高优先级；
   - **本机已安装的 Python 3**（在 PyInstaller 冻结包中自动探测 ``PATH`` 与常见安装路径，
     跳过 WindowsApps 占位桩），可直接复用用户本机的 ``pandas`` / ``scipy`` / ``numpy`` 等生信包；
   - **当前项目解释器 / 冻结包内置回退**（非冻结态用当前 ``sys.executable``，冻结态无本机 Python
     时自动回退至 ``sys.executable --run-python-sandbox``，零外部依赖即可运行标准库 + Biopython）。
2. **进程资源上限**：墙钟超时 + POSIX ``ulimit``（CPU 时间、Linux 地址空间、单文件大小、
   禁用 core dump），并用 ``sh -c 'ulimit ...; exec "$0" "$@"'`` 替代线程不安全的 ``preexec_fn``；
3. **私有 TMPDIR 与确定环境**：固定时区（UTC）、单线程 BLAS/OpenMP、无头 Matplotlib
   （``MPLBACKEND=Agg``）与 UTF-8 I/O；从冻结包拉起外部 Python 时清理 PyInstaller 环境变量，
   避免污染外部解释器的动态库搜索路径；
4. **工作区绑定**：``cwd`` 固定为 ``scratch/<tab>/``（浏览器导入数据在 ``inputs/`` 下），
   输出目录通过 ``NAVIS_OUTPUT_DIR``（``outputs/<tab>/``）注入；执行完成后自动扫描新生成/
   更新的交付文件并返回 ``markdown_link``。
"""

from __future__ import annotations

import glob
import importlib.metadata
import importlib.util
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import uuid
from contextlib import contextmanager
from typing import Any, Dict, Iterator, List, Optional, Sequence, Tuple

from src.core import safe_io, workspace_files
from src.core.platform_env import (
    PLATFORM_MACOS,
    PLATFORM_WINDOWS,
    is_linux,
    is_windows,
    no_window_flags,
    os_family,
)

logger = logging.getLogger("Core.PythonSandbox")

PYTHON_TIMEOUT_SECONDS = 120
PYTHON_MAX_CPU_SECONDS = 120
PYTHON_MAX_MEMORY_KB = 4 * 1024 * 1024
PYTHON_MAX_FILE_BLOCKS = 512 * 1024        # 256 MiB per file written by subprocess
PYTHON_MAX_CODE_BYTES = 512 * 1024         # 512 KiB max script length
PYTHON_MAX_OUTPUT_CHARS = 16_000
PYTHON_TIMEZONE = "UTC"
PYTHON_BLAS_THREADS = "1"
PYTHON_PROBE_TIMEOUT_SECONDS = 5

#: 探测常用数据分析/生信包（使用 importlib.util.find_spec，不真正 import，毫秒级完成）。
PROBED_DATA_PACKAGES: Tuple[str, ...] = (
    "numpy",
    "pandas",
    "scipy",
    "matplotlib",
    "seaborn",
    "plotly",
    "PIL",
    "Bio",
    "openpyxl",
    "networkx",
    "tabulate",
    "statsmodels",
    "sklearn",
    "bs4",
    "lxml",
    "fitz",
    "docx",
    "pysam",
    "scanpy",
    "anndata",
    "gseapy",
    "pydeseq2",
)

_THREAD_ENV_KEYS = ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS")
_SIGXCPU_RETURNCODE = -24
_MEMORY_ERROR_MARKERS = ("memoryerror", "std::bad_alloc", "cannot allocate memory")
_MISSING_MODULE_RE = re.compile(r"ModuleNotFoundError:\s*No module named ['\"]([^'\"]+)['\"]")

_RUNTIME_LOCK = threading.Lock()
_CACHED_RUNTIME: Optional[Dict[str, Any]] = None
_CACHED_KEY: Optional[Tuple[bool, str]] = None


def _clean_external_env(base_env: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """清理 PyInstaller 冻结进程注入的变量，防止干扰外部 Python 解释器。"""
    env = dict(os.environ if base_env is None else base_env)
    for key in ("PYTHONHOME", "PYTHONPATH", "_MEIPASS2", "PYTHONNOUSERSITE"):
        env.pop(key, None)
    # PyInstaller 在 Linux/macOS 启动时会把原始库路径保存在 *_ORIG 里
    for var in ("LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH"):
        orig = f"{var}_ORIG"
        if orig in env:
            if env[orig]:
                env[var] = env[orig]
            else:
                env.pop(var, None)
        elif getattr(sys, "frozen", False):
            env.pop(var, None)
    return env


def _is_windows_store_stub(path: str) -> bool:
    """识别 Windows Microsoft Store 的空壳 ``WindowsApps\\python*.exe`` 别名。"""
    norm = str(path or "").replace("/", "\\").lower()
    return "\\microsoft\\windowsapps\\" in norm


def _is_self_executable(path: str) -> bool:
    try:
        return os.path.realpath(path) == os.path.realpath(sys.executable)
    except OSError:
        return False


#: 界面和提示词优先高亮的数据分析/生信 Python 发行版名（小写归一匹配）。
HIGHLIGHT_PYTHON_DIST_NAMES: Tuple[str, ...] = (
    "numpy",
    "pandas",
    "scipy",
    "biopython",
    "openpyxl",
    "networkx",
    "tabulate",
    "statsmodels",
    "scikit-learn",
    "beautifulsoup4",
    "lxml",
    "pymupdf",
    "python-docx",
    "matplotlib",
    "seaborn",
    "pysam",
    "scanpy",
    "anndata",
    "gseapy",
    "pydeseq2",
)


def _probe_in_process_packages(
    packages: Sequence[str] = PROBED_DATA_PACKAGES,
) -> Tuple[List[str], List[Tuple[str, str]]]:
    found: List[str] = []
    for pkg in packages:
        try:
            if importlib.util.find_spec(pkg) is not None:
                found.append(pkg)
        except (ImportError, ValueError, AttributeError):
            continue

    installed_map: Dict[str, Tuple[str, str]] = {}
    try:
        for dist in importlib.metadata.distributions():
            name = str((dist.metadata.get("Name") if dist.metadata else None) or "").strip()
            if not name:
                continue
            key = name.lower()
            if key not in installed_map:
                installed_map[key] = (name, str(dist.version or "").strip())
    except Exception as exc:
        logger.debug("In-process importlib.metadata scan failed: %s", exc)

    # 冻结包里部分包可能未拷贝 dist-info metadata，补齐已探测到的核心模块条目
    alias_to_dist = {
        "Bio": "biopython",
        "bs4": "beautifulsoup4",
        "fitz": "PyMuPDF",
        "docx": "python-docx",
        "sklearn": "scikit-learn",
    }
    for mod in found:
        disp = alias_to_dist.get(mod, mod)
        if disp.lower() not in installed_map and mod.lower() not in installed_map:
            installed_map[disp.lower()] = (disp, "")

    installed_list = sorted(installed_map.values(), key=lambda pair: pair[0].lower())
    return found, installed_list


def _probe_python_executable(
    executable: str,
    *,
    packages: Sequence[str] = PROBED_DATA_PACKAGES,
    timeout: int = PYTHON_PROBE_TIMEOUT_SECONDS,
) -> Optional[Dict[str, Any]]:
    """探测外部 Python 3 解释器的版本号、常用生信包及全部已安装包列表（不导入重库）。"""
    exe = str(executable or "").strip()
    if not exe or not os.path.isfile(exe):
        return None
    if is_windows() and _is_windows_store_stub(exe):
        return None
    if getattr(sys, "frozen", False) and _is_self_executable(exe):
        return None

    probe_code = (
        "import importlib.metadata, importlib.util, json, sys\n"
        f"pkgs = {list(packages)!r}\n"
        "found = []\n"
        "for p in pkgs:\n"
        "    try:\n"
        "        if importlib.util.find_spec(p) is not None:\n"
        "            found.append(p)\n"
        "    except Exception:\n"
        "        pass\n"
        "dists = {}\n"
        "try:\n"
        "    for d in importlib.metadata.distributions():\n"
        "        nm = str((d.metadata.get('Name') if d.metadata else '') or '').strip()\n"
        "        if nm and nm.lower() not in dists:\n"
        "            dists[nm.lower()] = [nm, str(d.version or '').strip()]\n"
        "except Exception:\n"
        "    pass\n"
        "installed = sorted(dists.values(), key=lambda x: x[0].lower())\n"
        "print(json.dumps({\n"
        "    'version': '.'.join(str(x) for x in sys.version_info[:3]),\n"
        "    'major': sys.version_info[0],\n"
        "    'minor': sys.version_info[1],\n"
        "    'executable': sys.executable,\n"
        "    'packages': found,\n"
        "    'installed_packages': installed,\n"
        "}))\n"
    )
    try:
        proc = subprocess.run(
            [exe, "-c", probe_code],
            env=_clean_external_env(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=no_window_flags(),
        )
    except (OSError, subprocess.SubprocessError) as exc:
        logger.debug("Python probe failed for %s: %s", exe, exc)
        return None

    if proc.returncode != 0:
        return None
    raw = (proc.stdout or "").strip().splitlines()
    if not raw:
        return None
    try:
        info = json.loads(raw[-1])
    except ValueError:
        return None
    if int(info.get("major") or 0) < 3 or int(info.get("minor") or 0) < 8:
        return None
    installed_pairs: List[Tuple[str, str]] = []
    for item in (info.get("installed_packages") or []):
        if isinstance(item, (list, tuple)) and len(item) >= 2 and str(item[0]).strip():
            installed_pairs.append((str(item[0]).strip(), str(item[1] or "").strip()))
    return {
        "executable": os.path.abspath(str(info.get("executable") or exe)),
        "version": str(info.get("version") or ""),
        "packages": [str(p) for p in (info.get("packages") or [])],
        "installed_packages": installed_pairs,
    }


def _discover_system_python_candidates() -> List[str]:
    """按常见安装位置收集本机 Python 3 候选路径（去重保序）。"""
    candidates: List[str] = []
    seen = set()

    def _add(p: Optional[str]) -> None:
        if not p:
            return
        ap = os.path.abspath(os.path.expanduser(p))
        if not os.path.isfile(ap):
            return
        if is_windows() and _is_windows_store_stub(ap):
            return
        if getattr(sys, "frozen", False) and _is_self_executable(ap):
            return
        key = os.path.normcase(os.path.realpath(ap))
        if key not in seen:
            seen.add(key)
            candidates.append(ap)

    # 1. Active conda/venv env vars if set
    for env_var in ("CONDA_PREFIX", "VIRTUAL_ENV"):
        prefix = os.environ.get(env_var)
        if prefix:
            if is_windows():
                _add(os.path.join(prefix, "python.exe"))
                _add(os.path.join(prefix, "Scripts", "python.exe"))
            else:
                _add(os.path.join(prefix, "bin", "python3"))
                _add(os.path.join(prefix, "bin", "python"))

    # 2. PATH lookups
    for name in ("python3", "python"):
        _add(shutil.which(name))

    # 3. Platform-specific common install roots (only needed if PATH missed)
    family = os_family()
    home = os.path.expanduser("~")
    if family == PLATFORM_WINDOWS:
        local_app = os.environ.get("LOCALAPPDATA", "")
        patterns = [
            os.path.join(local_app, "Programs", "Python", "Python3*", "python.exe") if local_app else "",
            r"C:\Python3*\python.exe",
            os.path.join(home, "miniconda3", "python.exe"),
            os.path.join(home, "anaconda3", "python.exe"),
            os.path.join(home, "miniforge3", "python.exe"),
            os.path.join(home, "mambaforge", "python.exe"),
        ]
        for pat in patterns:
            if pat:
                for hit in sorted(glob.glob(pat), reverse=True):
                    _add(hit)
    elif family == PLATFORM_MACOS:
        for p in (
            "/opt/homebrew/bin/python3",
            "/usr/local/bin/python3",
            os.path.join(home, "miniforge3", "bin", "python3"),
            os.path.join(home, "miniconda3", "bin", "python3"),
            os.path.join(home, "anaconda3", "bin", "python3"),
            "/usr/bin/python3",
        ):
            _add(p)
    else:
        for p in (
            os.path.join(home, "miniforge3", "bin", "python3"),
            os.path.join(home, "miniconda3", "bin", "python3"),
            os.path.join(home, "anaconda3", "bin", "python3"),
            "/usr/local/bin/python3",
            "/usr/bin/python3",
        ):
            _add(p)

    return candidates


def _configured_python_path() -> str:
    try:
        from src.core.config_manager import ConfigManager

        return ConfigManager().get_python_path()
    except Exception:
        return ""


def clear_runtime_cache() -> None:
    """清除已缓存的 Python 运行时探测结果（修改 python_path 或点刷新后调用）。"""
    global _CACHED_RUNTIME, _CACHED_KEY
    with _RUNTIME_LOCK:
        _CACHED_RUNTIME = None
        _CACHED_KEY = None


def resolve_python_runtime(
    custom_path: Optional[str] = None,
    *,
    force_refresh: bool = False,
) -> Dict[str, Any]:
    """解析并返回当前生效的 Python 3 运行时元数据（线程安全、带缓存）。

    返回字段：
    - ``available``: bool（总为 True，最坏情况下也会回退至内置解释器）
    - ``mode``: ``"custom"`` | ``"system"`` | ``"venv"`` | ``"bundled"``
    - ``executable``: 实际可执行路径
    - ``version``: 如 ``"3.12.12"``
    - ``packages``: 在 :data:`PROBED_DATA_PACKAGES` 中已安装的包列表
    - ``missing_common``: 未安装的常用数据分析包列表
    - ``custom_path_error``: 当用户显式配置了 ``python_path`` 但探测失败时的可读原因
    """
    global _CACHED_RUNTIME, _CACHED_KEY

    frozen = bool(getattr(sys, "frozen", False))
    effective_custom = (
        str(custom_path).strip() if custom_path is not None else _configured_python_path()
    )
    cache_key = (frozen, effective_custom)

    with _RUNTIME_LOCK:
        if not force_refresh and _CACHED_RUNTIME is not None and _CACHED_KEY == cache_key:
            return dict(_CACHED_RUNTIME)

    custom_error = ""
    resolved: Optional[Dict[str, Any]] = None

    # 1. User-specified Python interpreter (highest priority)
    if effective_custom:
        probed = _probe_python_executable(effective_custom)
        if probed is not None:
            resolved = {"mode": "custom", **probed}
        else:
            custom_error = (
                f"Configured Python interpreter '{effective_custom}' is not a usable Python 3.8+ executable; "
                "falling back to automatic detection."
            )
            logger.warning(custom_error)

    # 2. Frozen build: probe host system Python 3 first so user-installed pandas/scipy work out of the box
    if resolved is None and frozen:
        for cand in _discover_system_python_candidates():
            probed = _probe_python_executable(cand)
            if probed is not None:
                resolved = {"mode": "system", **probed}
                break

    # 3. Non-frozen (source/.venv) build: use current Python interpreter
    if resolved is None and not frozen:
        pkgs, installed_pairs = _probe_in_process_packages()
        resolved = {
            "mode": "venv",
            "executable": os.path.abspath(sys.executable),
            "version": ".".join(str(x) for x in sys.version_info[:3]),
            "packages": pkgs,
            "installed_packages": installed_pairs,
        }

    # 4. Frozen build fallback: built-in `--run-python-sandbox` worker inside the app binary
    if resolved is None:
        pkgs, installed_pairs = _probe_in_process_packages()
        resolved = {
            "mode": "bundled",
            "executable": os.path.abspath(sys.executable),
            "version": ".".join(str(x) for x in sys.version_info[:3]),
            "packages": pkgs,
            "installed_packages": installed_pairs,
        }

    installed = list(resolved.get("packages") or [])
    installed_set = set(installed)
    missing = [p for p in PROBED_DATA_PACKAGES if p not in installed_set]
    installed_all = [
        (str(n), str(v))
        for n, v in (resolved.get("installed_packages") or [])
        if str(n).strip()
    ]

    result: Dict[str, Any] = {
        "available": True,
        "mode": resolved["mode"],
        "executable": resolved["executable"],
        "version": resolved["version"],
        "packages": installed,
        "installed_packages": installed_all,
        "missing_common": missing,
        "custom_path_error": custom_error,
    }

    with _RUNTIME_LOCK:
        _CACHED_RUNTIME = dict(result)
        _CACHED_KEY = cache_key

    return result


def describe_runtime_for_prompt(custom_path: Optional[str] = None) -> str:
    """生成给系统提示词使用的简短 Python 沙盒能力声明（优先使用已安装的包与标准库）。"""
    info = resolve_python_runtime(custom_path=custom_path)
    pkgs = info.get("packages") or []
    installed_all = info.get("installed_packages") or []
    ver_by_lower = {name.lower(): (name, ver) for name, ver in installed_all}
    highlighted: List[str] = []
    for dist_key in HIGHLIGHT_PYTHON_DIST_NAMES:
        hit = ver_by_lower.get(dist_key)
        if hit:
            nm, ver = hit
            highlighted.append(f"{nm} {ver}".strip())
    if not highlighted:
        highlighted = list(pkgs)

    pkg_text = ", ".join(highlighted) if highlighted else "standard library only"
    total_count = len(installed_all)
    total_note = f" ({total_count} total installed)" if total_count else ""
    mode = info.get("mode") or "venv"
    ver = info.get("version") or "3"
    has_mpl = ("matplotlib" in pkgs) or ("matplotlib" in ver_by_lower)
    plot_note = (
        "Built-in `matplotlib` (headless Agg/SVG backend) is ready: save figures as high-DPI PNG "
        "(and optional vector SVG) directly into os.environ['NAVIS_OUTPUT_DIR']; produced images are "
        "displayed inline automatically in the chat bubble and synced to the browser extension."
        if has_mpl
        else "Save any charts/figures (PNG/SVG) directly into os.environ['NAVIS_OUTPUT_DIR']."
    )
    return (
        f"Active Python sandbox: Python {ver} ({mode}); "
        f"key pre-installed packages{total_note}: {pkg_text}. "
        "Standard library (csv, json, math, statistics, gzip, zipfile, sqlite3, re, xml, etc.) is always available. "
        f"ALWAYS prefer already-installed packages and standard library over uninstalled packages. {plot_note}"
    )


def _ulimit_prefix() -> str:
    parts = [
        "ulimit -c 0 2>/dev/null || :",
        f"ulimit -t {PYTHON_MAX_CPU_SECONDS} 2>/dev/null || :",
        f"ulimit -f {PYTHON_MAX_FILE_BLOCKS} 2>/dev/null || :",
    ]
    if is_linux():
        parts.append(f"ulimit -v {PYTHON_MAX_MEMORY_KB} 2>/dev/null || :")
    return "; ".join(parts)


def python_argv(
    script_path: str,
    *,
    runtime: Optional[Dict[str, Any]] = None,
) -> List[str]:
    """构建受限 Python 子进程命令行（支持自定义/本机 Python、源码 .venv 与冻结包内置回退）。"""
    info = runtime if isinstance(runtime, dict) else resolve_python_runtime()
    mode = str(info.get("mode") or "")
    exe = str(info.get("executable") or sys.executable)

    if mode == "bundled":
        base = [exe, "--run-python-sandbox", script_path]
    else:
        base = [exe, script_path]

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
    runtime_mode: str = "venv",
) -> Iterator[Tuple[Dict[str, str], str]]:
    """创建隔离的执行环境变量与私有临时目录，退出时自动清理。"""
    workdir = tempfile.mkdtemp(prefix=f"navis-py-{_job_token(job_id)}-")
    try:
        env = _clean_external_env() if runtime_mode in ("custom", "system") else os.environ.copy()
        env["TMPDIR"] = workdir
        env["TEMP"] = workdir
        env["TMP"] = workdir
        env["TZ"] = PYTHON_TIMEZONE
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["MPLBACKEND"] = "Agg"
        if runtime_mode == "bundled":
            env["PYTHONNOUSERSITE"] = "1"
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


def describe_failure(
    returncode: int,
    output: str,
    *,
    runtime: Optional[Dict[str, Any]] = None,
) -> str:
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
    mod_match = _MISSING_MODULE_RE.search(output or "")
    if mod_match:
        missing_mod = mod_match.group(1)
        pkgs = (runtime or {}).get("packages") or []
        avail = ", ".join(pkgs) if pkgs else "Python standard library only"
        return (
            f"Module '{missing_mod}' is not installed in the active Python environment "
            f"(available packages: {avail}). Rewrite the script using Python standard library "
            "or available packages, or ask the user to select a Python/conda environment in "
            "Tool Environment > Python Environment."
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
    custom_python_path: Optional[str] = None,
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
    with workspace_files._IO_LOCK:
        scratch_dir = workspace_files.ensure_conversation_workspace_ready(
            workspace_files.SCOPE_SCRATCH,
            tab_name=tab_name,
            conversation_id=conversation_id,
            create=True,
        )
        output_dir = workspace_files.ensure_conversation_workspace_ready(
            workspace_files.SCOPE_OUTPUT,
            tab_name=tab_name,
            conversation_id=conversation_id,
            create=True,
        )
    os.makedirs(os.path.join(scratch_dir, "inputs"), exist_ok=True)

    workspace_files._assert_no_symlink_along(scratch_root, scratch_dir)
    workspace_files._assert_no_symlink_along(output_root, output_dir)

    runtime = resolve_python_runtime(custom_path=custom_python_path)
    before_outputs = _snapshot_tree(output_dir)
    timeout = PYTHON_TIMEOUT_SECONDS
    if timeout_seconds is not None:
        try:
            timeout = max(5, min(PYTHON_TIMEOUT_SECONDS, int(timeout_seconds)))
        except (TypeError, ValueError):
            timeout = PYTHON_TIMEOUT_SECONDS

    job_id = uuid.uuid4().hex[:12]
    with job_environment(
        job_id,
        scratch_dir=scratch_dir,
        output_dir=output_dir,
        runtime_mode=runtime["mode"],
    ) as (env, workdir):
        script_path = os.path.join(workdir, "run_task.py")
        safe_io.atomic_write_text(script_path, src_code)
        argv = python_argv(script_path, runtime=runtime)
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
    from src.core.image_utils import is_image_file

    for rel, stat_pair in sorted(after_outputs.items()):
        if os.path.basename(rel) == workspace_files._OWNER_MARKER:
            continue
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
                    "is_image": bool(is_image_file(fpath)),
                    "markdown_link": f"[{fname}]({uri})",
                })

    hint = describe_failure(returncode, f"{stdout_raw}\n{stderr_raw}", runtime=runtime)
    if timed_out:
        status = "timeout"
        hint = hint or f"Python script timed out after {timeout}s."
    elif returncode == 0:
        status = "success"
    else:
        status = "error"

    output_dir_uri = workspace_files.file_uri_for(output_dir)
    tab_folder = workspace_files.sanitize_tab_dir_name(tab_name, conversation_id=conversation_id)
    user_fallback: Optional[Dict[str, Any]] = None
    if status != "success":
        try:
            from src.core.bio_shell_sandbox import build_user_run_command

            saved = workspace_files.write_file(
                f"failed_python_{job_id[:6]}.py",
                src_code,
                scope=workspace_files.SCOPE_OUTPUT,
                tab_name=tab_name,
                conversation_id=conversation_id,
            )
            abs_py = str(saved.get("local_path") or saved.get("path") or "")
            user_fallback = {
                "relative_path": saved.get("relative_path") or "",
                "path": abs_py,
                "file_uri": saved.get("file_uri") or "",
                "markdown_link": saved.get("markdown_link") or "",
                "run_command": build_user_run_command(
                    abs_py, "python", cwd=scratch_dir, output_dir=output_dir
                ),
                "hint": (
                    "Python execution failed in the sandbox. If it cannot be fixed locally, "
                    "give the user the saved script link (`markdown_link`) and `run_command` "
                    "so they can run it in their own Python environment."
                ),
            }
        except Exception as exc:
            logger.debug("Failed to save fallback Python script: %s", exc)

    result_payload: Dict[str, Any] = {
        "status": status,
        "returncode": returncode,
        "runtime_mode": runtime["mode"],
        "python_version": runtime["version"],
        "tab_folder": tab_folder,
        "cwd": scratch_dir,
        "input_dir": os.path.join(scratch_dir, "inputs"),
        "output_dir": output_dir,
        "output_dir_uri": output_dir_uri,
        "output_dir_markdown_link": f"[outputs/{tab_folder}/]({output_dir_uri})",
        "stdout": stdout,
        "stderr": stderr,
        "stdout_truncated": stdout_trunc,
        "stderr_truncated": stderr_trunc,
        "produced_outputs": produced_outputs,
        "hint": hint,
    }
    if user_fallback is not None:
        result_payload["user_fallback"] = user_fallback
    return result_payload
