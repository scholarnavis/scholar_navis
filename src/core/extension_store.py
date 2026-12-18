"""Chrome Web Store / Microsoft Edge Add-ons 安装元数据与浏览器拉起唯一事实源。

安全与权限边界：
* 本模块**绝不**静默写入浏览器策略、注册表或外部扩展清单；
* 所有商店安装均通过拉起目标浏览器打开 Chrome Web Store / Microsoft Edge Add-ons
  官方详情页，由用户本人审阅权限声明后手动点击「添加至 Chrome / 获取」完成授权安装；
* 审核尚未发布或处于离线内网环境时，提供本地 ``browser_extension/`` 目录的
  手动开发者模式加载兜底。
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import webbrowser
from pathlib import Path
from typing import Dict, Mapping, Optional, Tuple
from urllib.parse import urlparse

from src.core.platform_env import (
    app_resource_root,
    app_root,
    is_macos,
    is_windows,
    no_window_flags,
    open_with_system,
)

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Official Store Registry (fill in 32-char IDs once published on each store)
# ---------------------------------------------------------------------------

#: Chrome Web Store 审核通过后填入 32 位扩展 ID
CHROME_WEB_STORE_ID: str = ""
#: Microsoft Edge Add-ons 审核通过后填入 32 位扩展 ID
EDGE_ADDONS_ID: str = ""

CHROME_STORE_SLUG: str = "scholar-navis-web-guide"
EDGE_STORE_SLUG: str = "scholar-navis-web-guide"

CHROME_STORE_URL_TEMPLATE: str = (
    "https://chromewebstore.google.com/detail/{slug}/{ext_id}"
)
EDGE_STORE_URL_TEMPLATE: str = (
    "https://microsoftedge.microsoft.com/addons/detail/{slug}/{ext_id}"
)

EXTENSION_RELEASES_URL: str = (
    "https://github.com/scholarnavis/scholar_navis/releases"
)
EXTENSION_PRIVACY_POLICY_URL: str = (
    "https://github.com/scholarnavis/scholar_navis/blob/main/browser_extension/PRIVACY.md"
)

#: 仅允许拉起官方扩展商店或项目 GitHub Releases 的 HTTPS 链接
_ALLOWED_STORE_HOSTS = {
    "chrome": frozenset({"chromewebstore.google.com", "chrome.google.com"}),
    "edge": frozenset({"microsoftedge.microsoft.com"}),
    "releases": frozenset({"github.com"}),
}

_ENV_OVERRIDES = {
    "chrome": "SCHOLAR_NAVIS_CHROME_STORE_URL",
    "edge": "SCHOLAR_NAVIS_EDGE_STORE_URL",
}

_SETTINGS_OVERRIDES = {
    "chrome": "chrome_extension_store_url",
    "edge": "edge_extension_store_url",
}


def normalize_browser_key(browser: str) -> str:
    key = str(browser or "").strip().lower()
    if key in ("chrome", "google-chrome", "chromium"):
        return "chrome"
    if key in ("edge", "msedge", "microsoft-edge"):
        return "edge"
    raise ValueError(f"Unsupported browser target: {browser!r}")


def is_allowed_store_url(browser: str, url: str) -> bool:
    """Validate that ``url`` is an HTTPS URL on the expected official store host."""
    raw = str(url or "").strip()
    if not raw:
        return False
    parsed = urlparse(raw)
    if parsed.scheme != "https" or not parsed.netloc:
        return False
    host = parsed.netloc.lower().split(":", 1)[0]
    if browser == "releases":
        return host in _ALLOWED_STORE_HOSTS["releases"]
    key = normalize_browser_key(browser)
    return host in _ALLOWED_STORE_HOSTS[key]


def get_store_url(
    browser: str,
    settings: Optional[Mapping[str, object]] = None,
) -> str:
    """Resolve the official Chrome Web Store or Edge Add-ons URL, or ``""`` if unpublished."""
    key = normalize_browser_key(browser)

    # 1) Explicit environment variable override (useful for pre-release testing)
    env_url = str(os.environ.get(_ENV_OVERRIDES[key], "") or "").strip()
    if env_url and is_allowed_store_url(key, env_url):
        return env_url

    # 2) Optional user_settings override
    if isinstance(settings, Mapping):
        cfg_url = str(settings.get(_SETTINGS_OVERRIDES[key], "") or "").strip()
        if cfg_url and is_allowed_store_url(key, cfg_url):
            return cfg_url

    # 3) Built-in store extension ID
    ext_id = CHROME_WEB_STORE_ID.strip() if key == "chrome" else EDGE_ADDONS_ID.strip()
    if not ext_id:
        return ""
    if key == "chrome":
        return CHROME_STORE_URL_TEMPLATE.format(slug=CHROME_STORE_SLUG, ext_id=ext_id)
    return EDGE_STORE_URL_TEMPLATE.format(slug=EDGE_STORE_SLUG, ext_id=ext_id)


def get_extensions_manage_url(browser: str) -> str:
    key = normalize_browser_key(browser)
    return "edge://extensions/" if key == "edge" else "chrome://extensions/"


def detect_browser_executable(browser: str) -> str:
    """Best-effort detection of the local Chrome or Edge binary/app bundle."""
    key = normalize_browser_key(browser)

    if is_windows():
        env_dirs = [
            os.environ.get("PROGRAMFILES", ""),
            os.environ.get("PROGRAMFILES(X86)", ""),
            os.environ.get("LOCALAPPDATA", ""),
        ]
        rel_candidates = (
            [r"Google\Chrome\Application\chrome.exe"]
            if key == "chrome"
            else [r"Microsoft\Edge\Application\msedge.exe"]
        )
        for base in env_dirs:
            if not base:
                continue
            for rel in rel_candidates:
                cand = Path(base) / rel
                if cand.is_file():
                    return str(cand)
        exe_names = ("chrome.exe",) if key == "chrome" else ("msedge.exe",)
        for exe in exe_names:
            found = shutil.which(exe)
            if found:
                return found
        return ""

    if is_macos():
        app_candidates = (
            [
                Path("/Applications/Google Chrome.app"),
                Path.home() / "Applications" / "Google Chrome.app",
            ]
            if key == "chrome"
            else [
                Path("/Applications/Microsoft Edge.app"),
                Path.home() / "Applications" / "Microsoft Edge.app",
            ]
        )
        for app in app_candidates:
            if app.is_dir():
                return str(app)
        return ""

    # Linux / BSD
    cmd_candidates = (
        ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser")
        if key == "chrome"
        else ("microsoft-edge", "microsoft-edge-stable", "microsoft-edge-beta")
    )
    for cmd in cmd_candidates:
        found = shutil.which(cmd)
        if found:
            return found
    return ""


def detect_installed_browsers() -> Dict[str, str]:
    """Return mapping ``{"chrome": path_or_empty, "edge": path_or_empty}``."""
    return {
        "chrome": detect_browser_executable("chrome"),
        "edge": detect_browser_executable("edge"),
    }


def open_store_page(
    browser: str,
    url: str,
    *,
    allow_releases: bool = False,
) -> Tuple[bool, str]:
    """Open an official extension store page in the matching browser (or default browser).

    Never installs extensions automatically: the user always sees the official
    store page and must manually click Install and approve permissions.
    """
    key = normalize_browser_key(browser)
    target = str(url or "").strip()
    valid = is_allowed_store_url(key, target) or (
        allow_releases and is_allowed_store_url("releases", target)
    )
    if not valid:
        return False, f"Refused to open non-official store URL: {target!r}"

    exe = detect_browser_executable(key)
    try:
        if exe:
            if is_macos() and exe.endswith(".app"):
                subprocess.Popen(
                    ["open", "-a", exe, target],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            else:
                kwargs = {
                    "stdout": subprocess.DEVNULL,
                    "stderr": subprocess.DEVNULL,
                }
                if is_windows():
                    kwargs["creationflags"] = no_window_flags()
                else:
                    kwargs["start_new_session"] = True
                subprocess.Popen([exe, target], **kwargs)
            return True, exe

        opened = webbrowser.open(target, new=2)
        return bool(opened), "default-browser" if opened else "Failed to launch browser."
    except Exception as exc:
        logger.warning("Failed to open %s store URL %s: %s", key, target, exc)
        try:
            opened = webbrowser.open(target, new=2)
            if opened:
                return True, "default-browser"
        except Exception:
            pass
        return False, str(exc)


def find_local_extension_dir() -> Optional[Path]:
    """Locate the bundled or repo-local ``browser_extension/`` directory if present."""
    candidates = [
        Path(app_resource_root()) / "browser_extension",
        Path(app_root()) / "browser_extension",
        Path(__file__).resolve().parent.parent.parent / "browser_extension",
    ]
    seen = set()
    for cand in candidates:
        try:
            resolved = cand.resolve()
        except Exception:
            resolved = cand
        if resolved in seen:
            continue
        seen.add(resolved)
        if (resolved / "manifest.json").is_file():
            return resolved
    return None


def read_local_extension_version() -> str:
    """Read ``version`` from local ``browser_extension/manifest.json`` if available."""
    ext_dir = find_local_extension_dir()
    if ext_dir is None:
        return ""
    try:
        data = json.loads((ext_dir / "manifest.json").read_text(encoding="utf-8"))
        return str(data.get("version") or "").strip()
    except Exception:
        return ""


def open_local_extension_folder() -> Tuple[bool, str]:
    """Open the local ``browser_extension/`` directory in the OS file manager."""
    ext_dir = find_local_extension_dir()
    if ext_dir is None:
        return False, "Local browser_extension folder was not found."
    ok = open_with_system(str(ext_dir))
    return bool(ok), str(ext_dir) if ok else f"Failed to open {ext_dir}"
