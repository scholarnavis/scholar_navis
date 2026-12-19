"""跨平台运行环境预检与启动期修正，并集中托管平台相关的**唯一判断入口**。

**必须在任何 PySide6 导入之前调用**（见 ``main.py`` 顶部）。Linux 上有三类
高频启动故障，本模块集中处理，避免平台判断散落在入口文件里：

1. 缺少 Qt 运行期系统库（``libX11`` / ``libxkbcommon`` / ``libnss3`` …）时
   ``import PySide6`` 抛出的原始 ImportError 完全看不出"该装哪个包"；
2. QtWebEngine 在容器、无用户命名空间或 ``/dev/shm`` 过小的环境中启动即崩
   （Chromium 沙箱 / 共享内存限制），需要注入 Chromium 启动参数；
3. 无图形会话（SSH、纯终端）时直接创建 QApplication 会让 Qt 以原生错误码
   中断，用户看不到任何可操作提示；
4. Linux 上不指定 ``gtk3`` / ``xdgdesktopportal`` 平台主题时，``QFileDialog``
   会退回 Qt 自绘窗口，导入/导出看不到系统文件选择器（见
   :func:`enable_native_file_dialogs`）。

除上述预检之外，本模块还是**跨平台原语的单一来源**（同一件事只在一处定义）：

* :func:`os_family` —— 全应用唯一的平台标识。不要再内联比较 ``sys.platform``
  / ``platform.system()`` / ``os.name``：三种写法混用时会互相矛盾；
* :func:`no_window_flags` —— 子进程的"不弹控制台窗口"标志；
* :func:`app_root` / :func:`app_resource_root` —— 可写数据目录与只读资源目录
  （含 macOS ``.app`` 包内 ``Contents/Resources`` 的映射）；
* :func:`open_with_system` / :func:`reveal_in_file_manager` —— 交给系统打开器
  （不经 shell）；
* :func:`path_total_bytes` —— 跨平台读取文件系统容量。

所有函数都是幂等的，且只依赖标准库，保证调用点尽可能靠前。
"""

from __future__ import annotations

import ctypes
import ctypes.util
import functools
import importlib.util
import logging
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import tempfile

logger = logging.getLogger("Core.PlatformEnv")


# --------------------------------------------------------------------------- #
#  平台标识
# --------------------------------------------------------------------------- #
PLATFORM_WINDOWS = "windows"
PLATFORM_MACOS = "macos"
PLATFORM_LINUX = "linux"
PLATFORM_OTHER = "other"


@functools.lru_cache(maxsize=1)
def os_family() -> str:
    """归一化的平台标识：``windows`` / ``macos`` / ``linux`` / ``other``。

    平台在进程生命周期内不会变化，结果缓存于首次调用，因此可在启动早期调用。
    需要按平台分叉的代码一律走本函数（或 :func:`is_windows` / :func:`is_macos`
    / :func:`is_linux`）。

    例外：向更新服务上报的 ``os`` 查询参数**不要**用本函数——那是与云端
    ``/dl`` 接口约定的字符串（``windows`` / ``darwin`` / ``linux``，见
    ``src/task/common_task.py``），改动会直接打断版本检查。
    """
    if sys.platform.startswith("win"):
        return PLATFORM_WINDOWS
    if sys.platform == "darwin":
        return PLATFORM_MACOS
    if sys.platform.startswith("linux"):
        return PLATFORM_LINUX
    return PLATFORM_OTHER


def is_windows() -> bool:
    """是否为 Windows。"""
    return os_family() == PLATFORM_WINDOWS


def is_macos() -> bool:
    """是否为 macOS。"""
    return os_family() == PLATFORM_MACOS


def is_linux() -> bool:
    """是否为 Linux（NixOS 等发行版亦在此列）。"""
    return os_family() == PLATFORM_LINUX


def no_window_flags() -> int:
    """创建子进程时使用的 ``creationflags``：Windows 上不弹控制台窗口。

    GUI 子系统程序每调用一次 ``subprocess``（R/Rscript、nvidia-smi、
    powershell、taskkill …）都会闪出一个控制台窗口，故 Windows 统一追加
    ``CREATE_NO_WINDOW``。非 Windows 平台返回 0——``subprocess`` 在 POSIX 上
    只接受 0，传入非 0 会直接抛 ``ValueError``。
    """
    if not is_windows():
        return 0
    return int(getattr(subprocess, "CREATE_NO_WINDOW", 0))


def is_elevated() -> bool:
    """当前进程是否以管理员（Windows）/ root（POSIX）身份运行。

    应用禁止提权启动（否则 Chromium 沙箱、自更新都会失去意义）。macOS 与
    Linux 共用 ``os.geteuid``，Windows 走 ``shell32.IsUserAnAdmin``。探测失败
    一律按"未提权"处理，绝不因探测本身阻断启动。
    """
    try:
        if is_windows():
            return ctypes.windll.shell32.IsUserAnAdmin() != 0
        geteuid = getattr(os, "geteuid", None)
        return bool(geteuid is not None and geteuid() == 0)
    except (ImportError, OSError, AttributeError) as e:
        logger.debug(f"Elevation check unavailable: {e}")
        return False


# --------------------------------------------------------------------------- #
#  目录布局（打包 / 源码）
# --------------------------------------------------------------------------- #
def _is_frozen() -> bool:
    """当前是否运行在打包产物中。

    Nuitka 向各模块 globals 注入 ``__compiled__``，PyInstaller 设置
    ``sys.frozen``；源码运行时两者皆无。
    """
    return bool(getattr(sys, "frozen", False) or "__compiled__" in globals())


def _source_root() -> str:
    """源码运行时的项目根目录（本文件位于 ``<root>/src/core/``）。"""
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def app_root() -> str:
    """应用根目录：冻结产物为可执行文件所在目录，源码运行为项目根目录。

    ``config/``、``logs/``、``models/``、``output/`` 等**可写数据**均以此为基准
    （见 ``src/core/__init__.py`` 的 ``BASE_DIR``），因此打包形态必须保持
    "数据与可执行文件同级"的免安装布局。

    macOS 注意：``.app`` 包内该目录为 ``Contents/MacOS``，属于代码签名覆盖范围，
    已签名/公证的产物不可写。发布 mac 版前需把数据根目录改为
    ``~/Library/Application Support/ScholarNavis``；改动只需修改本函数，
    调用方不必逐个平台判断。
    """
    if _is_frozen():
        return os.path.dirname(os.path.abspath(sys.executable))
    return _source_root()


def app_resource_root() -> str:
    """只读资源根目录（图标、Mermaid 脚本、内置模板等）。

    与 :func:`app_root` 的差别只出现在"资源与可写数据不在同一目录"的打包形态：

    * PyInstaller ``--onedir``：资源位于 ``sys._MEIPASS``（即产物目录），与数据
      目录一致；
    * Nuitka + macOS ``.app``：可执行文件在 ``Contents/MacOS``，而数据文件随
      ``--include-data-dir`` 落在 ``Contents/Resources``，缺少这层映射会导致
      整套图标与脚本静默消失（Linux / Windows 的 Nuitka 产物无此差异）；
    * 源码运行：与 :func:`app_root` 相同。
    """
    if getattr(sys, "frozen", False):
        return getattr(sys, "_MEIPASS", app_root())
    if "__compiled__" in globals():
        root = app_root()
        if is_macos() and root.replace(os.sep, "/").endswith(".app/Contents/MacOS"):
            return os.path.abspath(os.path.join(root, os.pardir, "Resources"))
        return root
    return _source_root()


# --------------------------------------------------------------------------- #
#  通用原语（容量 / 交予系统打开）
# --------------------------------------------------------------------------- #
def path_total_bytes(path: str) -> int | None:
    """``path`` 所在文件系统的总容量（字节）；无法读取时返回 None。

    用 ``shutil.disk_usage`` 而不是 ``os.statvfs``：后者仅存在于 POSIX，
    Windows 上访问 ``os.statvfs`` 抛的是 ``AttributeError``（而非 ``OSError``），
    常规的 ``except OSError`` 兜不住——这正是启动预检曾在 Windows 上整体崩溃的
    原因。``shutil.disk_usage`` 在三大平台都有实现。
    """
    try:
        return int(shutil.disk_usage(path).total)
    except (OSError, ValueError) as e:
        logger.debug(f"Filesystem usage unavailable for {path}: {e}")
        return None


_LINUX_ENV_STRIP_KEYS = (
    "QT_PLUGIN_PATH",
    "QT_QPA_PLATFORM_PLUGIN_PATH",
    "QT_QPA_PLATFORM",
    "QT_QPA_FONTDIR",
    "QML2_IMPORT_PATH",
    "QML_IMPORT_PATH",
    "PYTHONHOME",
    "PYTHONPATH",
    "GIO_MODULE_DIR",
    "GTK_PATH",
    "GTK_IM_MODULE_FILE",
)


def _desktop_open_env() -> dict | None:
    """为 Linux 外部桌面打开器构造干净的环境变量，避免 PySide6/PyInstaller 注入库导致文件管理器崩溃。"""
    if not is_linux():
        return None
    env = os.environ.copy()
    # PyInstaller / AppImage 常备份原始 LD_LIBRARY_PATH；有则恢复，无则移除避免劫持系统 Qt/GTK 库
    orig_ld = env.pop("LD_LIBRARY_PATH_ORIG", None)
    if orig_ld is not None:
        env["LD_LIBRARY_PATH"] = orig_ld
    else:
        env.pop("LD_LIBRARY_PATH", None)
    for key in _LINUX_ENV_STRIP_KEYS:
        env.pop(key, None)
    return env


def _launch_first(candidates: list, target: str) -> bool:
    """按顺序尝试拉起外部程序，任一成功即返回 True。

    Linux 下清理 Qt/PyInstaller 注入的环境变量，并在拉起后短等 150ms 检查是否立刻非零退出
    （例如 xdg-open 缺关联或库冲突），避免误报成功而跳过后续可用候选。
    """
    child_env = _desktop_open_env()
    for exe, args in candidates:
        try:
            popen_kwargs = {
                "stdout": subprocess.DEVNULL,
                "stderr": subprocess.PIPE if is_linux() else subprocess.DEVNULL,
            }
            if child_env is not None:
                popen_kwargs["env"] = child_env
                popen_kwargs["start_new_session"] = True
            proc = subprocess.Popen([exe, *args], **popen_kwargs)
            if is_linux():
                try:
                    rc = proc.wait(timeout=0.15)
                except subprocess.TimeoutExpired:
                    rc = None
                if rc is not None and rc != 0:
                    err = ""
                    try:
                        err = (proc.stderr.read() or b"").decode("utf-8", errors="replace").strip()
                    except Exception:
                        pass
                    logger.warning(
                        "Launcher %s exited with code %s for %s: %s",
                        exe, rc, target, err[:200],
                    )
                    continue
                if proc.stderr is not None:
                    try:
                        proc.stderr.close()
                    except Exception:
                        pass
            logger.debug(f"Launched {exe} for: {target}")
            return True
        except OSError as e:
            logger.warning(f"Failed to launch {exe}: {e}")
    return False


def _qt_open_local_fallback(target: str) -> bool:
    """Linux 外部 CLI 打开器全部失败时，尝试走 Qt QDesktopServices 兜底。"""
    try:
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices

        url = QUrl.fromLocalFile(target) if os.path.exists(target) else QUrl(target)
        return bool(QDesktopServices.openUrl(url))
    except Exception:
        return False


def open_with_system(target: str) -> bool:
    """用系统默认程序打开文件路径或 URL，返回是否成功拉起。

    全程不经 shell：Windows 走 ``os.startfile``（ShellExecute，含空格的路径与
    ``#page=3`` 这类 URL 片段都能原样交给注册的处理器），macOS 走 ``open``，
    Linux 依次尝试 ``xdg-open`` / ``gio open`` / ``kde-open``。
    """
    if not target:
        return False
    if is_windows():
        try:
            os.startfile(target)  # type: ignore[attr-defined]  # Windows 独有
            logger.debug(f"Opened with the Windows shell handler: {target}")
            return True
        except OSError as e:
            logger.warning(f"os.startfile failed for {target}: {e}")
            return False
    if is_macos():
        return _launch_first([("open", [target])], target)
    candidates = [
        (found, args)
        for exe, args in (
            ("xdg-open", [target]),
            ("gio", ["open", target]),
            ("kioclient5", ["exec", target]),
            ("kioclient", ["exec", target]),
            ("kde-open5", [target]),
            ("kde-open", [target]),
        )
        if (found := shutil.which(exe))
    ]
    if not candidates:
        logger.warning("No CLI opener (xdg-open/gio/kde-open) available")
    return _launch_first(candidates, target) or _qt_open_local_fallback(target)


def prepare_external_open_path(
    file_path: str,
    display_name: str = "",
    default_ext: str = "",
) -> str:
    """解析交给 :func:`open_with_system` 的本地文件路径。

    优先直接打开原文件，避免注入 ``scholar_navis_sys_`` 临时前缀、破坏
    Markdown 相对链接，或重复拷贝大文件；仅当原文件缺少目标扩展名、
    或显式传入的带扩展名 ``display_name`` 与原文件名不一致时，才在
    ``<temp>/scholar_navis_open/`` 下生成保留干净文件名的临时副本。
    """
    abs_path = os.path.abspath(file_path)
    orig_name = os.path.basename(abs_path)
    orig_ext = os.path.splitext(orig_name)[1].lower()

    norm_default_ext = (default_ext or "").strip().lower()
    if norm_default_ext and not norm_default_ext.startswith("."):
        norm_default_ext = f".{norm_default_ext}"

    clean_display = (
        str(display_name or "")
        .strip()
        .replace("\\", "/")
        .split("/")[-1]
        .replace("\x00", "")
        .strip()
    )
    if clean_display in ("", ".", ".."):
        clean_display = ""
    disp_ext = os.path.splitext(clean_display)[1].lower() if clean_display else ""

    has_required_ext = bool(orig_ext) and (not norm_default_ext or orig_ext == norm_default_ext)
    matches_display = (
        not clean_display
        or clean_display == orig_name
        or (not disp_ext and has_required_ext)
    )
    if has_required_ext and matches_display:
        return abs_path

    target_name = clean_display or orig_name or "document"
    if is_windows():
        target_name = re.sub(r'[<>:"/|?*]', "_", target_name)
    target_ext = os.path.splitext(target_name)[1].lower()
    if norm_default_ext and target_ext != norm_default_ext:
        if not target_ext:
            target_name = f"{target_name}{norm_default_ext}"
    elif not target_ext and orig_ext:
        target_name = f"{target_name}{orig_ext}"

    open_dir = os.path.join(tempfile.gettempdir(), "scholar_navis_open")
    os.makedirs(open_dir, exist_ok=True)
    temp_file_path = os.path.join(open_dir, target_name)
    shutil.copy2(abs_path, temp_file_path)
    return temp_file_path


def _linux_dbus_show_item(file_path: str) -> bool:
    """通过 FreeDesktop FileManager1 D-Bus 接口在 Linux 文件管理器中高亮选中文件。"""
    try:
        import pathlib

        uri = pathlib.Path(os.path.abspath(file_path)).as_uri()
    except Exception:
        return False
    child_env = _desktop_open_env()
    dbus_cmds = []
    if gdbus := shutil.which("gdbus"):
        dbus_cmds.append([
            gdbus, "call", "--session",
            "--dest", "org.freedesktop.FileManager1",
            "--object-path", "/org/freedesktop/FileManager1",
            "--method", "org.freedesktop.FileManager1.ShowItems",
            f"['{uri}']", "",
        ])
    if dbus_send := shutil.which("dbus-send"):
        dbus_cmds.append([
            dbus_send, "--session", "--dest=org.freedesktop.FileManager1",
            "--type=method_call", "--print-reply",
            "/org/freedesktop/FileManager1",
            "org.freedesktop.FileManager1.ShowItems",
            f"array:string:{uri}", "string:",
        ])
    for cmd in dbus_cmds:
        try:
            res = subprocess.run(
                cmd,
                env=child_env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=2.0,
            )
            if res.returncode == 0:
                return True
        except Exception:
            continue
    return False


def reveal_in_file_manager(path: str) -> bool:
    """在系统文件管理器中定位文件或直接打开目录（Explorer / Finder / Linux 文件管理器）。"""
    if not path:
        return False
    path = os.path.abspath(path)
    if os.path.isdir(path):
        return open_with_system(path)
    if is_windows():
        return _launch_first([("explorer", ["/select,", path])], path)
    if is_macos():
        return _launch_first([("open", ["-R", path])], path)
    # Linux：先尝试 FreeDesktop D-Bus 高亮文件，再回退打开所在目录（并清理 Qt/PyInstaller 环境变量）
    if os.path.isfile(path) and _linux_dbus_show_item(path):
        return True
    folder = os.path.dirname(path) or path
    if not os.path.isdir(folder):
        return False
    candidates = [
        (found, args)
        for exe, args in (
            ("xdg-open", [folder]),
            ("gio", ["open", folder]),
            ("kioclient5", ["exec", folder]),
            ("kioclient", ["exec", folder]),
            ("kde-open5", [folder]),
            ("kde-open", [folder]),
            ("nautilus", [folder]),
            ("dolphin", [folder]),
            ("thunar", [folder]),
            ("nemo", [folder]),
            ("pcmanfm", [folder]),
            ("caja", [folder]),
        )
        if (found := shutil.which(exe))
    ]
    return _launch_first(candidates, folder) or _qt_open_local_fallback(folder)

#: Linux 上 Qt / QtWebEngine 需要的系统库 → 各发行版包名。
#: 键为 soname（ImportError 中出现的名字），值为包名映射。
_LINUX_LIB_PACKAGES = {
    "libX11.so.6": {"apt": "libx11-6", "dnf": "libX11", "pacman": "libx11", "apk": "libx11"},
    "libX11-xcb.so.1": {"apt": "libx11-xcb1", "dnf": "libX11-xcb", "pacman": "libx11", "apk": "libx11"},
    "libxcb.so.1": {"apt": "libxcb1", "dnf": "libxcb", "pacman": "libxcb", "apk": "libxcb"},
    "libxkbcommon.so.0": {"apt": "libxkbcommon0", "dnf": "libxkbcommon", "pacman": "libxkbcommon", "apk": "libxkbcommon"},
    "libxkbcommon-x11.so.0": {"apt": "libxkbcommon-x11-0", "dnf": "libxkbcommon-x11", "pacman": "libxkbcommon-x11", "apk": "libxkbcommon"},
    "libEGL.so.1": {"apt": "libegl1", "dnf": "mesa-libEGL", "pacman": "libglvnd", "apk": "mesa-egl"},
    "libGL.so.1": {"apt": "libgl1", "dnf": "mesa-libGL", "pacman": "libglvnd", "apk": "mesa-gl"},
    "libfontconfig.so.1": {"apt": "libfontconfig1", "dnf": "fontconfig", "pacman": "fontconfig", "apk": "fontconfig"},
    "libglib-2.0.so.0": {"apt": "libglib2.0-0", "dnf": "glib2", "pacman": "glib2", "apk": "glib"},
    "libz.so.1": {"apt": "zlib1g", "dnf": "zlib", "pacman": "zlib", "apk": "zlib"},
    "libxcb-cursor.so.0": {"apt": "libxcb-cursor0", "dnf": "xcb-util-cursor", "pacman": "xcb-util-cursor", "apk": "xcb-util-cursor"},
    "libxcb-icccm.so.4": {"apt": "libxcb-icccm4", "dnf": "xcb-util-wm", "pacman": "xcb-util-wm", "apk": "xcb-util-wm"},
    "libxcb-keysyms.so.1": {"apt": "libxcb-keysyms1", "dnf": "xcb-util-keysyms", "pacman": "xcb-util-keysyms", "apk": "xcb-util-keysyms"},
    "libxcb-randr.so.0": {"apt": "libxcb-randr0", "dnf": "libxcb", "pacman": "libxcb", "apk": "libxcb"},
    "libxcb-render-util.so.0": {"apt": "libxcb-render-util0", "dnf": "xcb-util-renderutil", "pacman": "xcb-util-renderutil", "apk": "xcb-util-renderutil"},
    "libxcb-shape.so.0": {"apt": "libxcb-shape0", "dnf": "libxcb", "pacman": "libxcb", "apk": "libxcb"},
    "libxcb-xkb.so.1": {"apt": "libxcb-xkb1", "dnf": "libxcb", "pacman": "libxcb", "apk": "libxcb"},
    "libxcb-xinerama.so.0": {"apt": "libxcb-xinerama0", "dnf": "libxcb", "pacman": "libxcb", "apk": "libxcb"},
    "libdbus-1.so.3": {"apt": "libdbus-1-3", "dnf": "dbus-libs", "pacman": "dbus", "apk": "dbus-libs"},
    "libnss3.so": {"apt": "libnss3", "dnf": "nss", "pacman": "nss", "apk": "nss"},
    "libnspr4.so": {"apt": "libnspr4", "dnf": "nspr", "pacman": "nspr", "apk": "nspr"},
    # X11 库的 soname 是大写 X，与错误文本里出现的名字一致（键必须逐字相同，
    # 否则提取到的库名映射不到包名，提示会退化成"整份依赖清单"）。
    "libXcomposite.so.1": {"apt": "libxcomposite1", "dnf": "libXcomposite", "pacman": "libxcomposite", "apk": "libxcomposite"},
    "libXdamage.so.1": {"apt": "libxdamage1", "dnf": "libXdamage", "pacman": "libxdamage", "apk": "libxdamage"},
    "libXrandr.so.2": {"apt": "libxrandr2", "dnf": "libXrandr", "pacman": "libxrandr", "apk": "libxrandr"},
    "libxshmfence.so.1": {"apt": "libxshmfence1", "dnf": "libxshmfence", "pacman": "libxshmfence", "apk": "libxshmfence"},
    "libXtst.so.6": {"apt": "libxtst6", "dnf": "libXtst", "pacman": "libxtst", "apk": "libxtst"},
    "libasound.so.2": {"apt": "libasound2", "dnf": "alsa-lib", "pacman": "alsa-lib", "apk": "alsa-lib"},
    "libcups.so.2": {"apt": "libcups2", "dnf": "cups-libs", "pacman": "libcups", "apk": "cups-libs"},
    "libdrm.so.2": {"apt": "libdrm2", "dnf": "libdrm", "pacman": "libdrm", "apk": "libdrm"},
    "libgbm.so.1": {"apt": "libgbm1", "dnf": "mesa-libgbm", "pacman": "mesa", "apk": "mesa-gbm"},
}

#: 从错误文本中直接提取"看起来像库文件名"的片段。
#: 不使用 "cannot open shared object file: X" 这类措辞匹配——X 在 Linux 上恒为
#: "No such file or directory"，按措辞提取只会得到 "No"。
_LIB_NAME_RE = re.compile(r"([A-Za-z0-9._+-]+\.(?:so(?:\.\d+)*|dylib|dll))")

_SHM_MIN_BYTES = 64 * 1024 * 1024
_TRUTHY = {"1", "true", "yes", "on"}

# --------------------------------------------------------------------------- #
#  NixOS：steam-run 自动重启
# --------------------------------------------------------------------------- #
#: 判定"已由本模块重新拉起"的标记，防止无限重启。
_FHS_LAUNCHED_ENV = "SCHOLAR_NAVIS_FHS_LAUNCHED"

#: NixOS 上 PySide6 / QtWebEngine 仍缺少的库（按 soname）。
#: 清单由 `ldd` 逐个校验 libQt6Gui / libQt6Widgets / libQt6WebEngineCore /
#: libQt6WebEngineWidgets / plugins/platforms/libqxcb.so / libexec/QtWebEngineProcess
#: 得出；`steam-run` 提供的 FHS 环境已覆盖 glib、X11、fontconfig、alsa 等大部分
#: 依赖，剩下的这些必须以额外路径补齐，否则 PySide6 导入仍会失败。
_NIX_FHS_EXTRA_SONAMES = (
    # NSS / NSPR（QtWebEngine 使用）
    "libnss3.so", "libnssutil3.so", "libsmime3.so",
    "libnspr4.so", "libplc4.so", "libplds4.so",
    # X11 / xcb 扩展
    "libXcomposite.so.1", "libXtst.so.6", "libxkbfile.so.1",
    "libxcb-cursor.so.0", "libxcb-icccm.so.4", "libxcb-image.so.0",
    "libxcb-render-util.so.0", "libxcb-util.so.1",
    # QtWebEngine 的图形栈（见 _WEBENGINE_PROBE_SONAMES 的说明）。
    "libgbm.so.1", "libdrm.so.2",
)

_NIX_LIB_CACHE_ENV = "SCHOLAR_NAVIS_NIX_LIB_CACHE"

#: 缓存格式版本。v2 加入架构过滤（v1 可能含 32 位目录，症状是
#: "libsmime3.so: wrong ELF class: ELFCLASS32"）；v3 加入 GBM/DRM 两项
#: （v2 的目录集合不含 mesa，复用它 libgbm 依旧找不到）。
_NIX_LIB_CACHE_VERSION = "3"

#: QtWebEngine（内置 PDF / Mermaid 查看器）**独有**的系统库 soname。
#:
#: 与上面的 :data:`_NIX_FHS_EXTRA_SONAMES` 不同：那份是"接管后仍要补的"，这份是
#: "用来判断需不需要接管"的探针清单，因此只列基础 Qt 不需要、QtWebEngine 才需要的库。
#: 基础 Qt 能启动 ≠ 它们可用——这正是 NixOS 上"应用正常打开、一点图就报
#: libasound.so.2 缺失"的原因。
_WEBENGINE_PROBE_SONAMES = (
    "libnss3.so", "libnspr4.so", "libasound.so.2", "libcups.so.2",
    # X11 系列的 soname 是大写 X（文件系统区分大小写）：写成小写会"永远探不到"，
    # 表现为明明装了库却判定缺失。
    "libXcomposite.so.1", "libXdamage.so.1", "libXrandr.so.2",
    "libxshmfence.so.1",
    # GBM / DRM：Chromium 的图形初始化（GBM 分配器、DRM 设备探测）必需。
    # 漏掉这两项的后果是"应用能启动、一点 Mermaid/PDF 就报 libgbm.so.1 无法打开"——
    # 探针没问、接管时也就不会补，症状看起来像 QtWebEngine 装坏了。
    "libgbm.so.1", "libdrm.so.2",
)


def missing_webengine_libs() -> list:
    """当前进程**加载不到**的 QtWebEngine 系统库（全部可用时为空列表）。

    逐个小价（微秒级）地问 ``dlopen``：与 QtWebEngine 自己加载这些库走的是同一条
    查找路径（含 ``LD_LIBRARY_PATH``），因此结论与实际能否导入一致，无需真的去导入
    QtWebEngine（那要付出上百毫秒）。

    非 Linux 平台直接返回空列表：Windows / macOS 的对应运行库由 wheel 自带。
    """
    if not is_linux():
        return []
    import ctypes

    missing = []
    for soname in _WEBENGINE_PROBE_SONAMES:
        try:
            ctypes.CDLL(soname)
        except OSError:
            missing.append(soname)
    return missing


def _is_compatible_elf(path: str) -> bool:
    """目标文件是否与本进程架构匹配。

    Nix store 里同一个包常同时存在 32 位与 64 位副本（如 i686-linux 变体），
    仅按文件名匹配会挑到 32 位目录，进而导致 "wrong ELF class: ELFCLASS32"。
    这里直接读 ELF 头校验类（32/64 位）与字节序，与本进程一致才接受。
    """
    try:
        with open(path, "rb") as f:
            header = f.read(6)
    except OSError:
        return False
    if header[:4] != b"\x7fELF":
        return False
    expected_class = 2 if sys.maxsize > 2 ** 32 else 1
    expected_data = 1 if sys.byteorder == "little" else 2
    return header[4] == expected_class and header[5] == expected_data


def _dir_has_compatible_lib(lib_dir: str) -> bool:
    """目录中是否至少提供了一个*架构匹配*的目标库。"""
    return any(
        _is_compatible_elf(os.path.join(lib_dir, soname))
        for soname in _NIX_FHS_EXTRA_SONAMES
    )


def _nix_lib_cache_path() -> str:
    custom = os.environ.get(_NIX_LIB_CACHE_ENV, "").strip()
    if custom:
        return os.path.expanduser(custom)
    cache_home = os.environ.get("XDG_CACHE_HOME", "").strip() or os.path.expanduser("~/.cache")
    return os.path.join(cache_home, "scholar_navis", "nixos_libs.txt")


def _scan_nix_store_lib_dirs() -> list:
    """在 ``/nix/store`` 中按 soname 定位库目录（不写死 store hash）。

    store 路径的 hash 会随重建/GC 变化，因此按"存在目标文件"匹配，而不是硬编码
    ``/nix/store/<hash>-nss-3.112.5/lib``。

    同一 soname 在 store 里常有多个副本（不同闭包各带一份）。这里用贪心集合覆盖
    挑选目录：优先选能一次覆盖最多未命中 soname 的目录。这样同一套库
    （如 nss 的 libnss3/libsmime3/libnssutil3）会来自同一个构建，避免把不同版本的
    副本混进 ``LD_LIBRARY_PATH``（同名库先命中者生效，混版本可能符号不匹配）。
    """
    import glob

    # soname -> 提供它的候选目录（保持稳定顺序，便于结果可复现）
    providers: dict = {}
    for soname in _NIX_FHS_EXTRA_SONAMES:
        candidates = sorted({
            os.path.dirname(path)
            for path in glob.glob(f"/nix/store/*/lib/{soname}")
            if _is_compatible_elf(path)          # 排除 32 位副本
        })
        if candidates:
            providers[soname] = candidates

    selected: list = []
    remaining = set(providers)
    while remaining:
        coverage: dict = {}
        for soname in remaining:
            for lib_dir in providers[soname]:
                coverage[lib_dir] = coverage.get(lib_dir, 0) + 1
        if not coverage:
            break
        # 覆盖最多者优先；并列时取字典序较小的路径，保证结果稳定
        best = max(coverage, key=lambda d: (coverage[d], -len(d)))
        selected.append(best)
        remaining = {s for s in remaining if best not in providers[s]}
    return selected


def _read_lib_cache(cache_path: str) -> list:
    """读取缓存；版本不符、目录消失或架构不再匹配时返回空（触发重扫）。"""
    try:
        with open(cache_path, "r", encoding="utf-8") as f:
            lines = [line.strip() for line in f if line.strip()]
    except OSError:
        return []

    if not lines or lines[0] != f"#v{_NIX_LIB_CACHE_VERSION}":
        return []

    dirs = lines[1:]
    if dirs and all(os.path.isdir(d) and _dir_has_compatible_lib(d) for d in dirs):
        return dirs
    return []


def _write_lib_cache(cache_path: str, dirs: list) -> None:
    try:
        os.makedirs(os.path.dirname(cache_path), exist_ok=True)
        tmp_path = f"{cache_path}.tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            f.write(f"#v{_NIX_LIB_CACHE_VERSION}\n")
            f.write("\n".join(dirs) + "\n")
        os.replace(tmp_path, cache_path)
    except OSError as e:
        logger.debug(f"Cannot persist Nix library cache: {e}")


def _nix_store_lib_dirs() -> list:
    """带缓存的库目录定位结果（缓存失效时重新扫描）。"""
    cache_path = _nix_lib_cache_path()
    cached = _read_lib_cache(cache_path)
    if cached:
        return cached

    dirs = _scan_nix_store_lib_dirs()
    if dirs:
        _write_lib_cache(cache_path, dirs)
    return dirs


def is_nixos() -> bool:
    """是否为 NixOS（以 ``/nix/store`` 是否存在为判据，而非发行版字段）。"""
    return is_linux() and os.path.isdir("/nix/store")


# --------------------------------------------------------------------------- #
#  输入法前端: 由"我们加载的是哪份 Qt"决定，不看发行版默认值
# --------------------------------------------------------------------------- #
#: Qt 用来选输入法前端的变量。
_IME_MODULE_ENV = "QT_IM_MODULE"

#: 想强制别的值时用（例如老 XIM 场景），非空就完全按它来。
_IME_OVERRIDE_ENV = "SCHOLAR_NAVIS_QT_IM_MODULE"

#: Wayland 会话语义值: 走合成器的 text-input 通道，不依赖任何 Qt 输入法插件。
_IME_WAYLAND = "wayland"


def configure_ime_frontend(env: dict | None = None) -> list:
    """Linux + Wayland 会话下把 Qt 输入法前端切到 text-input。幂等。

    为什么不沿用发行版常用的 ``QT_IM_MODULE=fcitx``: 本程序加载的是 **wheel 自带**
    那份 Qt，而系统里的 fcitx Qt 插件是发行版用它自己那份 Qt 编译的。两者版本对不上
    时 Qt 会拒绝加载插件，而且**被拒之后不会退回 text-input** —— 结果是一个输入法
    都没有: Ctrl+Space / Shift 毫无反应，字母直接落进输入框。

    改走 ``wayland`` 后按键交给合成器（KWin / Mutter 等）转给输入法进程，与 Qt 版本
    无关，也不需要装任何插件。

    :param env: 要修改的环境字典，默认改 ``os.environ``
    :return: 实际生效的调整项，形如 ``["QT_IM_MODULE=wayland"]``，供日志使用
    """
    target = os.environ if env is None else env
    if not is_linux() or not target.get("WAYLAND_DISPLAY"):
        return []  # X11 / XWayland 没有 text-input，保留调用方设置
    wanted = (target.get(_IME_OVERRIDE_ENV) or "").strip() or _IME_WAYLAND
    if target.get(_IME_MODULE_ENV) == wanted:
        return []
    target[_IME_MODULE_ENV] = wanted
    return [f"{_IME_MODULE_ENV}={wanted}"]


def _ime_exec_prefix(env: dict) -> list:
    """把 :func:`configure_ime_frontend` 的决定转成 ``env K=V`` 参数前缀。

    用在 ``os.execve`` 的 argv 里 —— 目的不是"改环境"（那已经由上面的调用完成），
    而是让这些赋值排在 FHS profile **之后**执行: steam-run 与 Steam 共用同一份
    ``/etc/profile``，里面有 ``QT_IM_MODULE=fcitx`` 之类无条件赋值。
    """
    prefix = []
    for change in configure_ime_frontend(env):
        key, _, value = change.partition("=")
        prefix += [key, value]
    return ["env", *prefix] if prefix else []


def maybe_relaunch_in_fhs(exc: BaseException) -> bool:
    """NixOS 上 PySide6 找不到系统库时，用 ``steam-run`` 重新拉起本进程。

    PyPI 的 PySide6 wheel 是动态链接到"标准路径"的预编译二进制，NixOS 没有
    /lib、/usr/lib，因此在 NixOS 上直接 ``uv run main.py`` 必然在导入阶段失败。
    系统里通常已有 ``steam-run``（提供 FHS 环境与 glib/X11/fontconfig 等库），
    这里再叠加少量 QtWebEngine 需要的库目录后重新执行自身，使用户无需理解
    Nix 细节即可启动。

    仅在**动态库缺失**导致的 ImportError 下触发，并通过环境变量标记防止循环；
    无法接管时返回 False，由调用方输出安装指引。

    :return: True 表示进程已被替换（正常情况下不会返回 True）。
    """
    if not is_shared_library_error(exc):
        return False
    return _relaunch_under_fhs(
        "[NixOS] PySide6 could not find the system Qt/X11 libraries.\n"
        "[NixOS] Relaunching inside the FHS environment provided by 'steam-run'...")


def maybe_relaunch_for_webengine() -> bool:
    """NixOS 上"基础 Qt 可用、但内置查看器的系统库不在"时接管运行环境。

    与 :func:`maybe_relaunch_in_fhs` 是同一套接管动作（同一份库目录与防重入标记），
    只是触发条件不同：那里是"基础 Qt 导入就失败"，这里是"应用能启动，但
    QtWebEngine 要用的库（libnss3 / libasound …）加载不到"。后者若不在此处接管，
    症状会推迟到用户第一次点开 Mermaid / PDF 时才出现——那一刻进程已经在运行，
    再想换环境就得重启应用，只能退化为"提示不可用"。

    :return: True 表示进程已被替换（正常情况下不会返回 True）。
    """
    missing = missing_webengine_libs()
    if not missing:
        return False
    return _relaunch_under_fhs(
        "[NixOS] QtWebEngine (built-in PDF / Mermaid viewers) is missing system "
        f"libraries: {', '.join(missing)}.\n"
        "[NixOS] Relaunching inside the FHS environment provided by 'steam-run'...")


def _relaunch_under_fhs(notice: str) -> bool:
    """在 ``steam-run`` 提供的 FHS 环境中重新执行本进程。

    成功后进程被 ``os.execve`` 替换，**不会返回**；无法接管时返回 False（由调用方
    决定是提示还是继续运行）。

    :param notice: 打印到 stderr 的原因说明（用户无需理解 Nix 细节）。
    """
    if os.environ.get(_FHS_LAUNCHED_ENV) == "1":
        return False  # 已经由本模块拉起过，避免无限重启
    if not is_nixos():
        return False

    steam_run = shutil.which("steam-run")
    if not steam_run:
        return False

    lib_dirs = _nix_store_lib_dirs()
    if not lib_dirs:
        return False

    print(notice, file=sys.stderr, flush=True)

    env = dict(os.environ)
    env[_FHS_LAUNCHED_ENV] = "1"
    existing = env.get("LD_LIBRARY_PATH", "").strip()
    # steam-run 会保留外部传入的 LD_LIBRARY_PATH，因此在其外层追加即可
    env["LD_LIBRARY_PATH"] = ":".join(lib_dirs + ([existing] if existing else []))

    # 输入法前端要排在 FHS profile 之后: 那份 profile 里常有无条件的
    # QT_IM_MODULE=fcitx（发行版或用户装 Steam 时写入），会把上面的决定顶回去。
    # 只改 env 字典没用，必须用 `env K=V` 前缀把它排到 profile 后面。
    ime_prefix = _ime_exec_prefix(env)

    try:
        os.execve(steam_run, [steam_run, *ime_prefix, sys.executable, *sys.argv], env)
    except OSError as e:
        logger.warning(f"Failed to relaunch under steam-run: {e}")
        return False
    return True  # 仅为类型完整性；execve 成功后不会执行到这里


# --------------------------------------------------------------------------- #
#  发行版识别
# --------------------------------------------------------------------------- #
def _os_release() -> dict:
    info = {}
    try:
        with open("/etc/os-release", "r", encoding="utf-8") as f:
            for line in f:
                if "=" not in line:
                    continue
                key, _, value = line.strip().partition("=")
                info[key.strip()] = value.strip().strip('"')
    except OSError:
        pass
    return info


def distro_family() -> str:
    """返回包管理器家族标识：apt / dnf / pacman / apk / nix / unknown。

    只有 Linux 有"发行版 / 包管理器家族"这一概念：Windows / macOS 直接返回
    ``unknown``，不去读仅 Linux 存在的 ``/etc/os-release``，也不去探测包管理器
    二进制（``ctypes.util.find_library`` 在 Windows 上会扫库目录，无谓耗时）。
    """
    if not is_linux():
        return "unknown"

    if os.path.isdir("/nix/store"):
        return "nix"

    info = _os_release()
    tokens = f"{info.get('ID', '')} {info.get('ID_LIKE', '')}".lower()
    if any(t in tokens for t in ("debian", "ubuntu", "linuxmint", "pop", "kali")):
        return "apt"
    if any(t in tokens for t in ("fedora", "rhel", "centos", "rocky", "almalinux", "suse", "opensuse")):
        return "dnf"
    if any(t in tokens for t in ("arch", "manjaro", "endeavouros", "cachyos")):
        return "pacman"
    if any(t in tokens for t in ("alpine", "postmarketos")):
        return "apk"

    for binary, family in (("apt-get", "apt"), ("dnf", "dnf"), ("pacman", "pacman"), ("apk", "apk")):
        if ctypes.util.find_library(binary) or os.path.exists(f"/usr/bin/{binary}"):
            return family
    return "unknown"


def _install_command(packages: list) -> str:
    pkgs = " ".join(sorted({p for p in packages if p}))
    if not pkgs:
        return "install the Qt/X11 runtime packages provided by your distribution"
    family = distro_family()
    if family == "apt":
        return f"sudo apt install -y {pkgs}"
    if family == "dnf":
        return f"sudo dnf install -y {pkgs}"
    if family == "pacman":
        return f"sudo pacman -S --needed {pkgs}"
    if family == "apk":
        return f"sudo apk add {pkgs}"
    return f"install these packages with your package manager: {pkgs}"


# --------------------------------------------------------------------------- #
#  Qt 导入失败提示
# --------------------------------------------------------------------------- #
def _extract_missing_libs(error_text: str) -> list:
    """提取错误文本中出现的库文件名（去重、保持出现顺序）。"""
    found = []
    for match in _LIB_NAME_RE.findall(error_text):
        name = match.strip()
        if name and name not in found:
            found.append(name)
    return found


def format_qt_import_error(exc: BaseException) -> str:
    """把 Qt 导入失败整理成可直接照做的操作指引。"""
    error_text = str(exc)
    os_name = os_family()
    lines = [
        "=" * 72,
        "Scholar Navis cannot start: the Qt GUI runtime could not be loaded.",
        f"Original error: {type(exc).__name__}: {error_text}",
        "=" * 72,
    ]

    if os_name != PLATFORM_LINUX:
        lines += [
            "",
            "Windows: install/repair the Microsoft Visual C++ Redistributable (x64) and",
            "make sure no anti-virus is quarantining DLLs inside the application folder.",
            "macOS: reinstall the application bundle; do not move individual files out of it.",
        ]
        return "\n".join(lines)

    missing = _extract_missing_libs(error_text)
    if missing:
        lines.append("")
        lines.append("Missing system libraries:")
        for lib in missing:
            lines.append(f"  - {lib}")

    family = distro_family()
    packages = []
    for lib in missing:
        mapping = _LINUX_LIB_PACKAGES.get(lib)
        if mapping and mapping.get(family):
            packages.append(mapping[family])
    if not packages:
        # 无法定位具体库时，给出覆盖 Qt + QtWebEngine 的完整依赖清单
        packages = [m.get(family, "") for m in _LINUX_LIB_PACKAGES.values()]
        packages = [p for p in packages if p]

    lines.append("")
    if family == "nix":
        lines += [
            "NixOS detected. PySide6 / QtWebEngine wheels are linked against libraries",
            "at standard paths (/lib, /usr/lib), which NixOS does not provide.",
            "",
            "Option 1 (recommended, no root): install steam-run and start the app again.",
            "Scholar Navis then detects the missing libraries and relaunches itself inside",
            "the FHS environment that steam-run provides:",
            "    nix profile install nixpkgs#steam-run",
            "    uv run main.py",
            "",
            "Option 2 (system-wide, needs root): let every program load these libraries by",
            "adding them to programs.nix-ld.libraries in /etc/nixos/configuration.nix",
            "(glib, libx11, libxcb, libxkbcommon, libxcomposite, libxdamage, libxrandr,",
            "libxshmfence, libxtst, libxkbfile, nss, nspr, alsa-lib, cups, libdrm, mesa),",
            "then run:  sudo nixos-rebuild switch",
        ]
    else:
        lines += [
            "Install the missing libraries and start the application again:",
            f"  {_install_command([p for p in packages if p])}",
        ]

    lines += [
        "",
        "Notes:",
        "  - QtWebEngine (PDF/Mermaid viewers) additionally needs libnss3, libxcomposite,",
        "    libxdamage, libxrandr and libxshmfence.",
        "  - Headless servers without any desktop session cannot run the GUI; use API mode:",
        "      python main.py --api-server",
    ]
    return "\n".join(lines)


#: 动态库加载失败在三个平台上的措辞
_SHARED_LIB_ERROR_PATTERNS = (
    re.compile(r"DLL load failed", re.IGNORECASE),
    re.compile(r"cannot open shared object file", re.IGNORECASE),
    re.compile(r"image not found", re.IGNORECASE),
    re.compile(r"symbol not found", re.IGNORECASE),
)


def is_shared_library_error(exc: BaseException) -> bool:
    """判断异常是否为"缺少动态库"这一类（各平台措辞不同，统一识别）。"""
    text = str(exc)
    return any(pattern.search(text) for pattern in _SHARED_LIB_ERROR_PATTERNS)


def shared_library_hint(exc: BaseException) -> str:
    """崩溃对话框中展示的简短可操作提示（按平台给结论）。"""
    os_name = os_family()
    if os_name == PLATFORM_LINUX:
        missing = _extract_missing_libs(str(exc))
        packages = []
        family = distro_family()
        for lib in missing:
            mapping = _LINUX_LIB_PACKAGES.get(lib)
            if mapping and mapping.get(family):
                packages.append(mapping[family])
        detail = f"Missing: {', '.join(missing)}" if missing else "A required Linux library is missing."
        if family == "nix":
            action = ("NixOS: run the app inside an FHS environment "
                      "(nix-shell -p steam-run, then steam-run python main.py) "
                      "or provide the libs via nix-ld / nixGL.")
        else:
            action = f"Install them, e.g.: {_install_command(packages)}" if packages else \
                "Install the Qt/X11 runtime libraries for your distribution."
        return (
            "A required system library could not be loaded.\n"
            f"{detail}\n{action}\n"
            "See the console output for the full dependency list."
        )
    if os_name == PLATFORM_MACOS:
        return ("A required macOS framework/library could not be loaded.\n"
                "Reinstall the application bundle without moving files out of it.")
    return ("A required Windows library (DLL) could not be loaded.\n"
            "Install or repair the Microsoft Visual C++ Redistributable (x64) and check "
            "that anti-virus software is not quarantining files inside the app folder.")


def no_display_message() -> str:
    """无图形会话时的启动指引。"""
    return "\n".join([
        "=" * 72,
        "Scholar Navis needs a graphical session, but none was detected.",
        f"DISPLAY={os.environ.get('DISPLAY', '')!r} "
        f"WAYLAND_DISPLAY={os.environ.get('WAYLAND_DISPLAY', '')!r} "
        f"XDG_SESSION_TYPE={os.environ.get('XDG_SESSION_TYPE', '')!r}",
        "=" * 72,
        "",
        "Options:",
        "  1) Start it from a desktop session (or over X11 forwarding: ssh -X).",
        "  2) Use the headless API server instead:",
        "       python main.py --api-server",
        "  3) Force a specific Qt platform plugin, e.g.:",
        "       QT_QPA_PLATFORM=wayland python main.py",
        "       QT_QPA_PLATFORM=xcb python main.py",
    ])


def gui_display_available() -> bool:
    """当前会话是否存在可用的图形显示（Linux 上 SSH/纯终端场景返回 False）。

    Windows / macOS 的图形会话由系统自身保证，无需（也无从）探测，直接返回 True。
    """
    if not is_linux():
        return True
    if os.environ.get("QT_QPA_PLATFORM", "").strip().lower() in ("offscreen", "minimal", "vnc"):
        return True
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


# --------------------------------------------------------------------------- #
#  QtWebEngine / Chromium 启动参数
# --------------------------------------------------------------------------- #
def _truthy_env(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in _TRUTHY


def in_container() -> bool:
    """是否运行在容器中（Chromium 沙箱与 /dev/shm 都受此影响）。"""
    if os.path.exists("/.dockerenv") or os.path.exists("/run/.containerenv"):
        return True
    try:
        with open("/proc/1/cgroup", "r", encoding="utf-8", errors="replace") as f:
            cgroup = f.read()
    except OSError:
        return False
    return any(tok in cgroup for tok in
               ("docker", "kubepods", "containerd", "podman", "lxc", "buildkit"))


def user_namespaces_disabled() -> bool:
    """内核是否禁用了非特权用户命名空间（Chromium 沙箱会因此起不来）。"""
    try:
        with open("/proc/sys/user/max_user_namespaces", "r") as f:
            if int(f.read().strip()) == 0:
                return True
    except (OSError, ValueError):
        pass
    try:  # Debian/Ubuntu 专用开关
        with open("/proc/sys/kernel/unprivileged_userns_clone", "r") as f:
            if int(f.read().strip()) == 0:
                return True
    except (OSError, ValueError):
        pass
    return False


def shm_too_small() -> bool:
    """``/dev/shm`` 是否小于 Chromium 需要的下限（容器默认 64MB）。

    仅 Linux 存在 ``/dev/shm`` 这一共享内存挂载点，Chromium 在 Windows /
    macOS 上并不使用它，因此非 Linux 必须**短路**返回 False：旧实现无条件执行
    ``os.statvfs``，而 Windows 根本没有这个属性，抛出的 ``AttributeError``
    不是 ``OSError`` 的子类，兜不住，直接把整个启动预检打断。
    """
    if not is_linux():
        return False
    total = path_total_bytes("/dev/shm")
    return total is not None and total < _SHM_MIN_BYTES


def _merge_chromium_flags(extra: list) -> list:
    """把额外参数合并进 ``QTWEBENGINE_CHROMIUM_FLAGS``，返回本次新增的参数。"""
    current = os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", "").strip()
    existing = current.split()
    added = [flag for flag in extra if flag not in existing]
    if added:
        os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = " ".join(existing + added)
    return added


#: xdg-desktop-portal 平台主题：Qt 6.3+ 通过它调用桌面门户的原生文件对话框
_PORTAL_THEME = "xdgdesktopportal"


def _portal_theme_plugin() -> str:
    """返回 xdgdesktopportal 平台主题插件路径，缺失时返回空串。

    不导入 PySide6（本模块必须在任何 PySide6 导入之前运行），因此按下列顺序
    做纯文件系统探测：

    1. ``<PySide6>/Qt/plugins/platformthemes``——官方 wheel 与 pip 安装的布局，
       优先命中；
    2. ``$QT_PLUGIN_PATH`` 各条目下的 ``platformthemes``——发行版打包、Nix /
       Guix 包装脚本常导出该变量，且它确实位于 Qt 的插件搜索路径内。仅作兜底：
       该变量未必与 PySide6 自带的 Qt 同版本，因此冻结运行时不采用。

    刻意不猜 ``/usr/lib/*/qt6/plugins`` 之类的系统路径：那些路径只有在 Qt 由
    发行版提供时才位于 Qt 的搜索路径内，误报会让 ``QT_QPA_PLATFORMTHEME`` 指向
    找不到的主题，反而把原本可用的主题回退掉。
    """
    filename = f"libq{_PORTAL_THEME}.so"
    candidates = []
    try:
        spec = importlib.util.find_spec("PySide6")      # 只探测路径，不导入 PySide6
        origin = getattr(spec, "origin", None) if spec else None
    except (ImportError, ValueError):
        origin = None
    if origin:
        candidates.append(os.path.join(os.path.dirname(origin), "Qt", "plugins",
                                       "platformthemes", filename))
    # 冻结（PyInstaller）运行时不再看 QT_PLUGIN_PATH：此时它来自宿主机的 shell
    # 配置，常指向另一份 Qt（例如 Nix 的 qtbase），版本与包内 PySide6 未必一致，
    # 强制加载会引入跨版本的平台主题插件。冻结包内的插件走上面的包内布局。
    if not getattr(sys, "frozen", False):
        for root in (os.environ.get("QT_PLUGIN_PATH", "") or "").split(os.pathsep):
            root = root.strip()
            if root:
                candidates.append(os.path.join(root, "platformthemes", filename))
    for path in candidates:
        if os.path.exists(path):
            return path
    return ""


def _session_bus_available() -> bool:
    """判断当前会话是否可达 D-Bus 会话总线。

    Qt 的 ``QDBusConnection::sessionBus()`` 在 ``DBUS_SESSION_BUS_ADDRESS``
    缺失时会回落到 ``$XDG_RUNTIME_DIR/bus``（systemd 用户会话的默认套接字）。
    这里做同样的兜底探测：只看环境变量会在"脚本拉起 i3/sway/精简 WM"这类
    未导出该变量的会话上误判为无总线，从而白白放弃原生文件对话框。
    """
    if os.environ.get("DBUS_SESSION_BUS_ADDRESS", "").strip():
        return True
    candidates = []
    runtime_dir = os.environ.get("XDG_RUNTIME_DIR", "").strip()
    if runtime_dir:
        candidates.append(os.path.join(runtime_dir, "bus"))
    if hasattr(os, "getuid"):
        candidates.append(f"/run/user/{os.getuid()}/bus")
    for path in candidates:
        try:
            if stat.S_ISSOCK(os.stat(path).st_mode):
                return True
        except OSError:
            continue
    return False


def enable_native_file_dialogs() -> list:
    """让 ``QFileDialog`` 弹系统原生文件选择器（Linux）。

    Qt 在 Linux 上默认提供**自绘**的 QFileDialog：只有加载了 ``gtk3`` 或
    ``xdgdesktopportal`` 平台主题，才会经由桌面门户调用 KDE/GNOME 各自的原生实现。
    KDE 会话下 Qt 自动推断出的是 ``kde`` 主题，而它并不提供文件对话框实现，于是
    导入/导出用的全是 Qt 自绘窗口——观感上就像自己写的一个文件选择器。

    ``xdgdesktopportal`` 只接管门户类对话框（文件选择、打印…），不会像
    ``kde`` / ``gtk3`` 平台主题那样接管控件样式与字体，与 qdarktheme 不冲突。
    用户已显式指定主题、缺少插件或缺少会话总线时均保持原状（Qt 会自行回退）。
    """
    applied = []
    if not is_linux():
        return applied
    current = os.environ.get("QT_QPA_PLATFORMTHEME", "").strip()
    if current:
        logger.debug(f"QT_QPA_PLATFORMTHEME already set to {current!r}, keeping it")
        return applied                                  # 已显式指定，尊重原设置
    if not _session_bus_available():
        logger.debug("No session bus, skip xdg-desktop-portal platform theme")
        return applied                                  # 无会话总线，门户不可达
    if not _portal_theme_plugin():
        logger.debug("xdgdesktopportal plugin missing, keep Qt file dialogs")
        return applied                                  # 无门户插件，保持 Qt 自绘
    os.environ["QT_QPA_PLATFORMTHEME"] = _PORTAL_THEME
    applied.append(f"QT_QPA_PLATFORMTHEME={_PORTAL_THEME} (native file dialogs)")
    return applied


def configure_qt_environment() -> list:
    """按运行环境修正 Qt 相关环境变量，返回本次实际生效的调整项（供日志）。

    幂等，可在导入 PySide6 之前安全重复调用。
    """
    applied = []
    if not is_linux():
        return applied

    # 与沙箱分支无关，任何 Linux 会话都应启用系统原生文件对话框
    new_theme = enable_native_file_dialogs()
    if new_theme:
        applied += new_theme
        logger.info(f"Enabled native file dialogs via platform theme: {new_theme}")

    # wheel 自带 Qt 与系统输入法插件版本不匹配时，只有 text-input 一条路
    ime = configure_ime_frontend()
    if ime:
        applied += ime
        logger.info(f"IME frontend for bundled Qt: {ime}")

    if _truthy_env("SCHOLAR_NAVIS_FORCE_SANDBOX"):
        # 显式要求保留沙箱：仅处理共享内存
        if shm_too_small():
            added = _merge_chromium_flags(["--disable-dev-shm-usage"])
            applied += added
        return applied

    chromium_flags = []
    if in_container() or user_namespaces_disabled():
        # Chromium 的 SUID/命名空间沙箱在容器或禁用 userns 的内核上不可用，
        # 不加 --no-sandbox 会导致 QtWebEngine 进程直接崩溃（PDF/Mermaid 白屏）。
        chromium_flags.append("--no-sandbox")
    if shm_too_small():
        chromium_flags.append("--disable-dev-shm-usage")

    if chromium_flags:
        added = _merge_chromium_flags(chromium_flags)
        if added:
            applied += added
            logger.info(f"Applied Chromium flags for this environment: {added}")

    return applied


def summarize_environment() -> dict:
    """采集与启动相关的环境事实，便于问题排查（写入日志）。

    按平台选取**有意义**的字段：X11/Wayland、容器、``/dev/shm`` 等都是 Linux
    独有事实，在 Windows / macOS 上采集出来只会是误导性的常量值。
    """
    family = os_family()
    facts = {
        "platform": platform.platform(),
        "os_family": family,
        "arch": platform.machine() or "unknown",
        "python": sys.version.split()[0],
        "frozen": _is_frozen(),
        "data_root": app_root(),
        "chromium_flags": os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", ""),
    }
    if family == PLATFORM_LINUX:
        facts.update({
            "distro_family": distro_family(),
            "session": os.environ.get("XDG_SESSION_TYPE", "unknown"),
            "display": bool(os.environ.get("DISPLAY")),
            "wayland": bool(os.environ.get("WAYLAND_DISPLAY")),
            "container": in_container(),
            "userns_disabled": user_namespaces_disabled(),
            "shm_ok": not shm_too_small(),
            "platform_theme": os.environ.get("QT_QPA_PLATFORMTHEME", "") or "default",
            # 输入法前端: wayland 表示走 text-input，fcitx/dbus 表示走 im module。
            # 排查"打不了中文"时这一项就是第一条判据。
            "ime": os.environ.get(_IME_MODULE_ENV, "") or "default",
        })
    else:
        # 图形会话由系统保证（Windows / macOS 不需要 DISPLAY 探测）
        facts["display"] = True
    return facts


def log_environment() -> None:
    """把环境事实写进日志（在日志系统就绪后调用）。

    本函数只能**成功或沉默**：它位于启动链上，任何探测异常都不应阻止应用启动。
    旧实现里 ``shm_too_small()`` 在 Windows 上抛 ``AttributeError``，直接把
    启动流程打断——诊断信息永远不该有这种"杀死主程序"的权力。
    """
    try:
        facts = summarize_environment()
    except Exception as e:  # noqa: BLE001 - 诊断信息不得中断启动
        logger.warning(f"Runtime environment summary unavailable: {e}")
        return
    logger.info("Runtime environment: " + " | ".join(f"{k}={v}" for k, v in facts.items()))
