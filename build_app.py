"""发布产物构建入口（CI 与本地共用）。

产物形态按平台分派
------------------
* **Linux**：**源码包**（不再使用 PyInstaller）。PyPI 上的 PySide6 等依赖都是
  manylinux wheel，冻结成可执行产物时必须把 Qt/X11 系统库分析并
  复制进去，代价是构建被绑死在特定发行版镜像上、产物与宿主 glibc 强绑定（详见
  ``.github/workflows/build-release.yml`` 的历史注释），而且用户装不了自己发行版的
  Qt。源码包把这层依赖解析交还给用户机器的 Python 工具链：产物与 glibc 解耦，
  更新包体积从 GB 级降到 MB 级。
* **其它平台（Windows，以及 CI 未覆盖的 macOS）**：PyInstaller ``--onedir`` 冻结包。
  Windows 用户机器上不一定有可用的 Python，因此继续把解释器与依赖一起带上。

两种形态对外完全一致的部分（改名/改结构前先读 ``build_support/r2_release.py`` 的
命名契约）
--------------------------------------------------------------------------
* 产物名 ``{app_name}_{平台}_{通道}_v{版本}.zip``：R2 对象名、Worker 的前缀列举、
  应用内的更新检查全都依赖它，因此**两种形态共用同一个命名**，Worker 无需改动；
* 压缩包顶层目录名 ``<app_name_safe>/``（解压出来是一个目录，不是一个散开的树）；
* 随包分发的许可文本由 ``build_support/notices.py`` 统一提供（见 :func:`stage_notices`
  的 ``mode``：冻结产物收集 wheel 许可正文，源码包只出声明）。
"""
import glob
import json
import logging
import os
import platform
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

from build_support.notices import stage_notices
from build_support.r2_release import ReleaseUploadError, publish_artifact
from src.core.version import __app_name__, __github__, __version__, release_channel

os.environ["TRANSFORMERS_VERBOSITY"] = "error"
os.environ["HF_HUB_DISABLE_PROGRESS_BARS"] = "1"
os.environ["HF_HUB_DISABLE_SYMLINKS_WARNING"] = "1"
os.environ["TOKENIZERS_PARALLELISM"] = "false"

logger = logging.getLogger("BuildApp")

#: 应用入口：冻结脚本与源码包白名单共用同一处定义。
ENTRY_POINT = "main.py"

#: 源码包的内容白名单：运行应用所需的最小集合（顶层名字与仓库一致）。
#: 许可文本（``LICENSE`` / ``LICENSES/``）**不**在这里重复列出——它们由
#: ``stage_notices`` 提供，避免同一份文件有两处来源而漂移。
SOURCE_BUNDLE_PATHS = (
    ENTRY_POINT,
    "src",
    "Assets",       # 图标 / JS / 纹理，运行期按包根解析
    "browser_extension",  # Chrome / Edge MV3 扩展源码（支持离线本地加载）
    "plugins",      # 内置插件样例
    "docs",         # README 里的相对图片引用（不在包里会变成死链）
    "pyproject.toml",
    "uv.lock",      # 唯一锁定的依赖清单：run.sh 用 uv sync --locked 消费
    "requirements.txt",
    "README.md",
    "README_zh.md",
)

#: 复制源码树时跳过的目录名（构建/缓存产物，不属于源码）。
_SOURCE_SKIP_DIRS = {"__pycache__", ".git", ".idea", ".vscode", ".ruff_cache", ".pytest_cache"}

#: 复制源码树时跳过的文件后缀。
_SOURCE_SKIP_SUFFIXES = (".pyc", ".pyo", ".pyz")

#: 启动器模板（仓库内唯一一份）与它在包内的名字。
SOURCE_LAUNCHER = os.path.join("build_support", "source_launcher.sh")
SOURCE_LAUNCHER_NAME = "run.sh"


def platform_tag() -> str:
    """产物命名用的平台标记（win / mac / linux）。"""
    return {"Windows": "win", "Darwin": "mac", "Linux": "linux"}.get(
        platform.system(), "unknown")


def sync_pyproject_version():
    toml_path = "pyproject.toml"
    if not os.path.exists(toml_path):
        return
    with open(toml_path, "r", encoding="utf-8") as f:
        content = f.read()
    new_content = re.sub(
        r'^version\s*=\s*".*?"',
        f'version = "{__version__}"',
        content, count=1, flags=re.MULTILINE
    )
    if content != new_content:
        with open(toml_path, "w", encoding="utf-8") as f:
            f.write(new_content)
        print(f"[*] Synced pyproject.toml version to {__version__}")


# --------------------------------------------------------------------------- #
# 源码包（Linux）
# --------------------------------------------------------------------------- #
def _copy_source_tree(target_folder: str) -> tuple:
    """把 :data:`SOURCE_BUNDLE_PATHS` 白名单复制进 ``target_folder``。

    白名单而不是"整个仓库"：仓库里还有 ``.venv`` / ``models`` / ``logs`` 等运行期
    目录，全量复制会把数 GB 的本地状态打进产物。返回 ``(复制文件数, 缺失的顶层条目)``。
    """
    copied = 0
    missing = []
    for name in SOURCE_BUNDLE_PATHS:
        src = Path(name)
        if not src.exists():
            missing.append(name)
            continue
        if src.is_file():
            shutil.copy2(src, Path(target_folder) / src.name)
            copied += 1
            continue

        # 目录：逐文件复制，就地剪掉缓存目录（os.walk 的 dirs 原地修改即剪枝）
        for current, dirs, files in os.walk(src):
            dirs[:] = [d for d in dirs if d not in _SOURCE_SKIP_DIRS]
            dest_dir = Path(target_folder) / current
            dest_dir.mkdir(parents=True, exist_ok=True)
            for filename in files:
                if filename.endswith(_SOURCE_SKIP_SUFFIXES):
                    continue
                shutil.copy2(os.path.join(current, filename), dest_dir / filename)
                copied += 1
    return copied, missing


def _copy_add_data(src: str, dest: str, target_folder: str) -> None:
    """按 ``stage_notices`` 返回的 ``(源, 目标)`` 落实一个条目。

    目标 ``"."`` 表示包根（与 PyInstaller ``--add-data`` 的语义一致）。
    """
    target_dir = Path(target_folder) if dest in (".", "") else Path(target_folder) / dest
    if os.path.isdir(src):
        if target_dir.exists():
            shutil.rmtree(target_dir)
        target_dir.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(src, target_dir)
    else:
        target_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, target_dir / os.path.basename(src))


def _lock_root_dist_name(package_dir: str) -> str:
    """读包内 ``pyproject.toml`` 的 ``[project].name`` 并按 PEP 503 归一。

    归一是因为 lockfile 记录的是规范化后的发行名（``Scholar_Navis`` -> ``scholar-navis``），
    用它才能可靠定位 ``uv.lock`` 里的根条目。
    """
    try:
        import tomllib
        with open(os.path.join(package_dir, "pyproject.toml"), "rb") as f:
            data = tomllib.load(f)
        name = str((data.get("project") or {}).get("name") or "").strip()
    except (OSError, ValueError, ImportError) as e:  # 缺失 / TOML 非法 / py<3.11
        logger.debug("Read project name failed: %s", e)
        return ""
    return re.sub(r"[-_.]+", "-", name).lower()


def _uv_normalized_version(uv: str, package_dir: str) -> str:
    """用 ``uv version --short`` 取根项目的 **PEP 440 规范版本**（离线、不解析依赖）。

    ``pyproject.toml`` 里写的是 ``2.0.7-dev-1``，lockfile 记的是规范化的 ``2.0.7.dev1``；
    两者不能混用，所以规范形态必须由 uv 给出，而不是自己拼。
    """
    try:
        res = subprocess.run([uv, "version", "--short"], cwd=package_dir,
                             capture_output=True, text=True, check=False)
    except OSError as e:
        logger.debug("uv version probe failed: %s", e)
        return ""
    if res.returncode != 0:
        return ""
    lines = [ln.strip() for ln in (res.stdout or "").splitlines() if ln.strip()]
    return lines[-1] if lines else ""


def _patch_lock_root_version(package_dir: str, dist: str, version: str) -> bool:
    """纯文本把 ``uv.lock`` 里根项目（``source = { virtual = "." }``）的版本号改成 ``version``。

    只改这一行，**不动任何依赖解析结果**，因此不需要包元数据、不需要联网。这正是
    "冷缓存 CI 里 ``uv lock --offline`` 因缺少依赖元数据而失败"的解法：实测
    只要版本号发生变化，uv 就会重跑解析去重建分平台的 fork 标记，冷缓存 + 离线必然失败。

    定位不到（lock 格式变化 / 名字不符）时返回 False，由调用方走 uv 兜底。
    """
    lock_path = os.path.join(package_dir, "uv.lock")
    if not (dist and version and os.path.exists(lock_path)):
        return False
    try:
        with open(lock_path, "r", encoding="utf-8") as f:
            text = f.read()
    except OSError as e:
        logger.debug("Read uv.lock failed: %s", e)
        return False

    pattern = re.compile(
        r'(?m)^(name = "' + re.escape(dist) + r'"\n)version = "[^"]*"\n'
        r'(source = \{ virtual = "\." \})')
    new_text, count = pattern.subn(
        lambda m: f'{m.group(1)}version = "{version}"\n{m.group(2)}', text, count=1)
    if count != 1:
        return False
    if new_text == text:
        return True  # 已经是目标版本
    try:
        with open(lock_path, "w", encoding="utf-8") as f:
            f.write(new_text)
    except OSError as e:
        logger.debug("Write uv.lock failed: %s", e)
        return False
    return True


def _lock_check_offline(uv: str, package_dir: str) -> tuple:
    """``uv lock --check --offline``：验证包内 pyproject/lock 自洽（不解析依赖）。

    返回 ``(ok, output)``；``output`` 供失败时原样打印。
    """
    res = subprocess.run([uv, "lock", "--check", "--offline"], cwd=package_dir,
                         capture_output=True, text=True, check=False)
    return res.returncode == 0, (res.stdout or "") + (res.stderr or "")


def _refresh_lockfile(package_dir: str) -> None:
    """把包内 ``uv.lock`` 里根项目的版本号刷成刚写进 ``pyproject.toml`` 的版本。

    uv 会把**根项目自己的版本号**写进 lockfile，所以 ``sync_pyproject_version`` 一改
    ``pyproject.toml`` 的 ``version``，lockfile 立刻被判为过期。而源码包是同时带着
    ``pyproject.toml`` 与 ``uv.lock`` 发给用户的，用户执行 ``run.sh`` 里的
    ``uv sync --locked`` 就会硬失败（"``uv.lock`` needs to be updated, but ``--locked``
    was provided"）——这正是这个函数存在的唯一原因。

    刷新策略（两级，都不联网）：

    1. **纯文本改版本号**（首选）：把根条目的 ``version`` 直接换成 ``uv version --short``
       给出的规范版本，再用 ``uv lock --check --offline`` 校验。全程不触发依赖解析，
       冷缓存 / 无网环境也能通过（CI 的 Linux 任务用 ``--no-project`` 起 uv，项目依赖
       元数据根本不在缓存里，靠解析刷新必然失败）。
    2. **兜底交给 uv**：``uv lock --offline``。仍失败说明仓库里的 lockfile 本来就与依赖
       声明不一致——这种"用户拿到手也装不上"的产物必须在构建期断掉，而不是联网重新解析
       出一套与 CI 验证环境不同的依赖。
    """
    if not (os.path.exists(os.path.join(package_dir, "pyproject.toml"))
            and os.path.exists(os.path.join(package_dir, "uv.lock"))):
        return

    uv = shutil.which("uv")
    if not uv:
        print("\n[-] uv not found on PATH: the bundled uv.lock cannot be refreshed, and "
              "`uv sync --locked` would refuse to run for users. Install uv and rebuild.")
        sys.exit(1)

    print("[*] Refreshing uv.lock in the bundle (root project version only)...")

    # ---- 1) 元数据无关的文本级版本同步 ----
    normalized = _uv_normalized_version(uv, package_dir)
    dist = _lock_root_dist_name(package_dir)
    if normalized and _patch_lock_root_version(package_dir, dist, normalized):
        ok, _ = _lock_check_offline(uv, package_dir)
        if ok:
            logger.debug("uv.lock root version pinned to %s (textual bump, no resolution).",
                         normalized)
            return
        logger.debug("Textual lock bump applied but `--check` failed; falling back to uv.")
    else:
        logger.debug("Textual lock bump unavailable; falling back to `uv lock --offline`.")

    # ---- 2) 兜底：交给 uv 自己刷新 ----
    refreshed = subprocess.run([uv, "lock", "--offline"], cwd=package_dir,
                               capture_output=True, text=True, check=False)
    if refreshed.returncode != 0:
        print(f"\n[-] `uv lock --offline` failed inside the bundle. Run `uv lock` in the "
              f"repository and commit the result, then rebuild.\n"
              f"{refreshed.stdout}{refreshed.stderr}")
        sys.exit(1)
    logger.debug("uv lock: %s", (refreshed.stdout + refreshed.stderr).strip().replace("\n", " | "))

    # 后置条件：必须真的能通过 --locked 校验，否则用户第一次运行就会失败。
    ok, output = _lock_check_offline(uv, package_dir)
    if not ok:
        print(f"\n[-] The bundled pyproject.toml / uv.lock pair is not self-consistent:\n"
              f"{output}")
        sys.exit(1)


def build_source_bundle(target_folder: str, build_dir: str) -> None:
    """Linux 产物：源码包 = 源码树 + 启动器 + 许可声明。

    包内布局（解压后即 ``<app_name_safe>/``）::

        run.sh                  # 环境引导与启动（模板见 build_support/source_launcher.sh）
        main.py  src/  Assets/  plugins/  docs/
        pyproject.toml  uv.lock  requirements.txt  README.md
        LICENSE  LICENSES/  THIRD_PARTY_NOTICES.md
    """
    if os.path.exists(target_folder):
        shutil.rmtree(target_folder)
    os.makedirs(target_folder, exist_ok=True)

    copied, missing = _copy_source_tree(target_folder)
    if missing:
        # 缺文件时产物"看起来成功、跑起来报 ModuleNotFoundError"，宁可在这里断掉。
        print(f"\n[-] Source bundle would be incomplete, missing from the repository: "
              f"{', '.join(missing)}")
        sys.exit(1)
    logger.debug("Copied %d source file(s) into %s", copied, target_folder)

    notices = stage_notices(os.path.join(build_dir, "notices"),
                            app_name=__app_name__, version=__version__,
                            source_url=__github__, mode="source")
    for src, dest in notices["add_data"]:
        _copy_add_data(src, dest, target_folder)

    if not os.path.exists(SOURCE_LAUNCHER):
        print(f"\n[-] Launcher template not found: {SOURCE_LAUNCHER}")
        sys.exit(1)
    launcher = os.path.join(target_folder, SOURCE_LAUNCHER_NAME)
    shutil.copy2(SOURCE_LAUNCHER, launcher)
    # 显式设置可执行位：zip 会把它写进 external_attr，用 unzip 解压后可直接 ./run.sh。
    os.chmod(launcher, 0o755)

    # 必须在源码树复制完之后（此时包内才有 pyproject.toml / uv.lock 这一对文件）。
    _refresh_lockfile(target_folder)

    print(f"[*] Source bundle staged: {copied} source file(s) + {SOURCE_LAUNCHER_NAME} "
          f"+ {len(notices['add_data'])} license notice entr(ies).")


# --------------------------------------------------------------------------- #
# 冻结包（Windows / macOS）
# --------------------------------------------------------------------------- #
# R2 发布逻辑抽在 build_support/r2_release.py（独立模块，便于注入客户端做测试）。
# 这里只留调用点，见 build_app() 的 R2 段。
def build_frozen_bundle(app_name_safe: str, sys_os: str, build_dir: str) -> None:
    """Windows 产物：PyInstaller ``--onedir``。失败时非零退出，不进入打包/发布。"""
    is_windows = sys_os == "Windows"

    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm",
        "--onedir",
        f"--name={app_name_safe}",
    ]

    if sys_os in ("Windows", "Darwin"):
        # Linux 下不加 --windowed：该选项在 Linux 上只是丢弃 stdout/stderr，
        # 而桌面启动器本就无终端，日志改由 logs/ 目录承载（见 setup_logger）。
        # 保留 stdout 便于从终端启动时直接观察启动期异常。
        cmd.append("--windowed")

    # 本地推理栈（onnxruntime / onnx / tokenizers / chromadb）已从依赖里移除，
    # 这里继续 collect-all 只会在打包时报"找不到包"。
    packages_to_collect = ["anyio"]

    data_to_collect = ["docx", "litellm", "matplotlib"]

    # 冻结产物里 LiteLLM 的 model map 是纯数据文件；漏收集会让打包后的
    # ``litellm.model_cost`` 为空，所有模型都显示 Unknown。构建时先验证。
    try:
        from PyInstaller.utils.hooks import collect_data_files
        litellm_data = collect_data_files("litellm")
        if not any("model_prices_and_context_window" in src
                   for src, _dest in litellm_data):
            raise RuntimeError(
                "LiteLLM model_prices_and_context_window.json is missing; "
                "refusing to build an app without model metadata.")
    except ImportError:
        pass

    # 惰性导入的包在字节码里没有 import 指令，静态分析无法发现，必须显式收集：
    # 对话框包用 PEP 562 ``__getattr__`` + ``import_module(f".{name}")`` 转发子模块
    # （见 src/ui/components/dialogs/__init__.py），工具面板由主窗口按字符串模块路径
    # ``importlib.import_module`` 加载（见 src/ui/main_window.py）。二者在冻结产物里
    # 都会因模块缺失抛 ModuleNotFoundError。
    submodules_to_collect = [
        "src.ui.components.dialogs",
        "src.tools",
        "src.core.academic",
        "google.genai",
        # LiteLLM 的 Rust 原生扩展（_native）会在运行时从 Rust 侧动态导入
        # litellm.rust_bridge.host.model_cost 等 host 子模块，静态字节码分析无法发现。
        "litellm.rust_bridge",
    ]

    hidden_imports = [
        "huggingface_hub",
        "ssl",
        "_ssl",
        "tiktoken_ext.openai_public",
        "tiktoken_ext",
        # 冻结包内置 Python 沙盒（--run-python-sandbox）兜底常用标准库、科学计算与生信库：
        # 本机无 Python 时也能开箱即用跑表格/统计/网络/序列分析。
        "runpy",
        "statistics",
        "csv",
        "gzip",
        "bz2",
        "lzma",
        "decimal",
        "fractions",
        "difflib",
        "sqlite3",
        "xml.etree.ElementTree",
        "Bio.Seq",
        "Bio.SeqIO",
        "Bio.SeqUtils",
        "Bio.Align",
        # 内置 Python 绘图（matplotlib Agg/SVG 后端 + Pillow）与标准 MCP Server 入口
        "matplotlib.pyplot",
        "matplotlib.backends.backend_agg",
        "matplotlib.backends.backend_svg",
        "PIL.Image",
        "src.api.mcp_server",
    ]

    if is_windows:
        # Windows 需要显式附带 OpenSSL DLL（uv 环境的 Python 不一定带上）。
        # Linux/macOS 的 CPython 由系统或自带的 .so 提供 ssl，无需额外收集。
        ssl_search_paths = [
            sys.prefix,  # venv 根目录
            os.path.join(sys.prefix, "DLLs"),  # venv DLLs
            os.path.join(sys.prefix, "Scripts"),  # venv Scripts
            sys.base_prefix,  # uv 底层基础 Python 根目录
            os.path.join(sys.base_prefix, "DLLs"),  # uv 底层基础 Python DLLs
            os.path.join(sys.base_prefix, "Scripts"),  # uv 底层基础 Python Scripts
        ]

        ssl_dlls_found = False
        for path in set(ssl_search_paths):  # 用 set 去重
            if not os.path.exists(path):
                continue
            dlls = glob.glob(os.path.join(path, "libcrypto*.dll")) + \
                   glob.glob(os.path.join(path, "libssl*.dll"))
            for dll in dlls:
                cmd.append(f"--add-binary={dll};.")
                ssl_dlls_found = True

        if not ssl_dlls_found:
            print("\n[!] Warning: OpenSSL dynamic-link libraries (libcrypto/libssl) were not detected within the uv Python environment. Please verify the environment configuration should runtime errors occur.\n")
        else:
            print("\n[*] The OpenSSL DLLs have been successfully identified and integrated.")

    for pkg in packages_to_collect:
        cmd.extend(["--collect-all", pkg])
    for pkg in data_to_collect:
        cmd.extend(["--collect-data", pkg])
    for pkg in submodules_to_collect:
        cmd.extend(["--collect-submodules", pkg])
    for hi in hidden_imports:
        cmd.extend(["--hidden-import", hi])

    # 这些包运行时会读取自身 distribution metadata。
    cmd.extend(["--copy-metadata", "tqdm"])
    cmd.extend(["--copy-metadata", "regex"])
    cmd.extend(["--copy-metadata", "tiktoken"])
    # LiteLLM 运行时会读取自身包元数据/本地 model map；冻结产物必须带上。
    cmd.extend(["--copy-metadata", "litellm"])
    cmd.extend(["--copy-metadata", "google-genai"])

    # --add-data 的分隔符是平台相关的：Windows 为 ';'，POSIX 为 ':'。
    cmd.append(f"--add-data=Assets{os.pathsep}Assets")
    # 随包带上纯净的 browser_extension/ 目录（剔除 tests/ 与商店文档），供离线/内网环境本地加载
    try:
        from build_support.pack_extension import EXT_DIR as _EXT_DIR, collect_extension_files
        if _EXT_DIR.is_dir():
            staged_ext = os.path.join(build_dir, "browser_extension")
            if os.path.exists(staged_ext):
                shutil.rmtree(staged_ext)
            for _src in collect_extension_files(_EXT_DIR):
                _rel = _src.relative_to(_EXT_DIR)
                _dst = os.path.join(staged_ext, str(_rel))
                os.makedirs(os.path.dirname(_dst), exist_ok=True)
                shutil.copy2(_src, _dst)
            cmd.append(f"--add-data={staged_ext}{os.pathsep}browser_extension")
            print(f"[*] Bundled browser_extension for offline install -> {staged_ext}")
    except Exception as e:
        print(f"[!] browser_extension bundling skipped: {e}")
    # 开发者模式"获取全文"自检的内置付费墙样例（src/core/data，纯数据目录、不含代码）。
    # 冻结产物不经过源码树，必须显式带上，否则分发后没有 RSS 订阅就测不了取全文。
    fulltext_data_dir = os.path.join("src", "core", "data")
    if os.path.isdir(fulltext_data_dir):
        cmd.append(f"--add-data={fulltext_data_dir}{os.pathsep}{fulltext_data_dir}")
    else:
        print(f"[!] {fulltext_data_dir} is missing; the full-text dev test will have no "
              f"bundled sample.")

    # 打包时抓一次 LiteLLM 官方 model map 作为随包种子：即使首次启动完全离线，
    # GPT-6 / DeepSeek V4 等新模型也有上下文数据。抓取失败则复用上次种子。
    seed_path = os.path.join("build_support", "litellm_model_cost_v2.json")
    legacy_seed = os.path.join("build_support", "litellm_model_cost.json")
    if not os.path.isfile(seed_path) and os.path.isfile(legacy_seed):
        # v1 种子只含带上下文窗口的条目；先迁一份兜底，下面的抓取成功会整表覆盖。
        shutil.copyfile(legacy_seed, seed_path)
    try:
        from src.core.token_estimator import fetch_litellm_model_map
        seed_data = fetch_litellm_model_map(timeout=12)
        if seed_data:
            with open(seed_path, "w", encoding="utf-8") as f:
                json.dump(seed_data, f)
            print(f"[*] Bundled LiteLLM model map seed: {len(seed_data)} entries")
        else:
            print("[!] LiteLLM model map fetch failed; reusing the previous seed if present.")
    except Exception as e:
        print(f"[!] LiteLLM model map seed fetch skipped: {e}")
    if os.path.isfile(seed_path):
        cmd.append(f"--add-data={seed_path}{os.pathsep}scholar_workspace")

    # 许可合规：AGPL-3 §4/§6 与 LGPL-3 §4 要求随二进制向接收者提供许可文本与声明，
    # 而 PyInstaller 默认不带任何许可文件（此前发布的产物里连 LICENSE 都没有）。
    notices = stage_notices(os.path.join(build_dir, "notices"),
                            app_name=__app_name__, version=__version__,
                            source_url=__github__)
    for src, dest in notices["add_data"]:
        cmd.append(f"--add-data={src}{os.pathsep}{dest}")
    print(f"[*] Bundled third-party notices: {notices['license_files']} license file(s) "
          f"collected; {len(notices['missing_text'])} distribution(s) ship no text.")

    excludes = [
        "tkinter", "matplotlib", "seaborn", "jupyter", "notebook",
        "IPython", "plotly", "pygame",
        "torchvision", "nvidia", "triton", "torchaudio",
        "PyQt6", "PyQt5"
    ]
    for ex in excludes:
        cmd.append(f"--exclude-module={ex}")

    if is_windows and os.path.exists("Assets/icon.ico"):
        cmd.append("--icon=Assets/icon.ico")
    elif sys_os == "Darwin" and os.path.exists("Assets/icon.icns"):
        cmd.append("--icon=Assets/icon.icns")
    # Linux 的 .desktop 图标不由 PyInstaller 嵌入，运行时使用 Assets/icon.png。

    cmd.append(ENTRY_POINT)

    print("[*] Executing PyInstaller (packaging PySide6 & runtime deps)...")
    # check=False：失败由下面的 returncode 判定，以便区分"打包失败"与"异常退出"。
    result = subprocess.run(cmd, check=False)

    if result.returncode != 0:
        # 必须非零退出。旧写法只 `return`，脚本仍以 0 结束，CI 会继续往下走，
        # 于是真正的失败被后一句 "cp: cannot stat '/app/*.zip'" 掩盖；
        # 这里直接终止，让日志第一条错误就是根因。
        print("\n[-] PyInstaller build failed. Aborting before packaging/publishing.")
        sys.exit(1)


def verify_frozen_bundle(target_folder: str, app_name_safe: str,
                         sys_os: str, build_dir: str) -> None:
    """在打包压缩与上传 R2 之前，直接拉起冻结可执行文件做冒烟体检。

    借助 ``main.py --run-python-sandbox`` 在真实的 PyInstaller 冻结环境里
    导入关键链路（含 LiteLLM Rust 桥接、model_cost、Gemini SDK、核心 Agent 等），
    把静态分析漏掉的隐式导入 / 元数据缺失拦在发布之前，避免坏包流入 R2 或 Release。
    """
    exe_name = f"{app_name_safe}.exe" if sys_os == "Windows" else app_name_safe
    exe_path = os.path.join(target_folder, exe_name)
    if not os.path.isfile(exe_path):
        print(f"[!] Frozen executable not found at {exe_path}; skipping smoke test.")
        return

    smoke_dir = os.path.abspath(build_dir)
    os.makedirs(smoke_dir, exist_ok=True)
    smoke_script = os.path.join(smoke_dir, "frozen_smoke_test.py")
    smoke_report = os.path.join(smoke_dir, "frozen_smoke_report.txt")
    if os.path.exists(smoke_report):
        os.remove(smoke_report)

    script_body = f"""\
import os
import sys
import traceback

report_path = {smoke_report!r}
try:
    os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")

    import ssl
    import docx
    import google.genai
    import litellm
    import litellm.rust_bridge._native
    import litellm.rust_bridge.host.model_cost

    if not getattr(litellm, "model_cost", None):
        raise RuntimeError("litellm.model_cost is empty in frozen bundle")
    info = litellm.get_model_info("gpt-4o")
    if not info:
        raise RuntimeError("litellm.get_model_info('gpt-4o') returned empty")

    import src.core.llm_impl
    import src.core.gemini_impl
    import src.core.token_estimator
    import src.core.model_capabilities
    import src.core.agent.runtime
    import src.task.chat_tasks

    with open(report_path, "w", encoding="utf-8") as f:
        f.write(f"OK: model_cost={{len(litellm.model_cost)}}\\n")
except Exception:
    tb = traceback.format_exc()
    with open(report_path, "w", encoding="utf-8") as f:
        f.write("FAIL:\\n" + tb)
    print(tb, file=sys.stderr)
    sys.exit(1)
"""
    with open(smoke_script, "w", encoding="utf-8") as f:
        f.write(script_body)

    print("[*] Running frozen bundle smoke test...")
    res = subprocess.run(
        [exe_path, "--run-python-sandbox", smoke_script],
        capture_output=True, text=True, timeout=120, check=False,
    )
    report_text = ""
    if os.path.isfile(smoke_report):
        with open(smoke_report, "r", encoding="utf-8") as f:
            report_text = f.read().strip()

    if res.returncode != 0 or not report_text.startswith("OK:"):
        print("\n[-] Frozen bundle smoke test FAILED! Aborting before packaging/publishing.")
        if report_text:
            print(report_text)
        if res.stdout:
            print("stdout:", res.stdout)
        if res.stderr:
            print("stderr:", res.stderr)
        sys.exit(1)

    print(f"[+] Frozen bundle smoke test passed ({report_text}).")

    # 第二项冒烟体检：验证冻结可执行文件在 --mcp-server 模式下可通过真实 OS stdio 管道
    # 返回合法 UTF-8 JSON-RPC 2.0 响应（覆盖 Windows --windowed 管道恢复与工具注册）。
    print("[*] Running frozen MCP stdio smoke test...")
    mcp_payload = (
        '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-03-26"}}\n'
        '{"jsonrpc":"2.0","id":2,"method":"tools/list"}\n'
    )
    mcp_res = subprocess.run(
        [exe_path, "--mcp-server"],
        input=mcp_payload,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        check=False,
    )
    mcp_frames = []
    for raw_line in (mcp_res.stdout or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        try:
            mcp_frames.append(json.loads(line))
        except Exception:
            print("\n[-] Frozen MCP stdio smoke test emitted non-JSON stdout line:", line)
            sys.exit(1)

    mcp_tools = []
    if len(mcp_frames) >= 2 and isinstance(mcp_frames[1].get("result"), dict):
        mcp_tools = mcp_frames[1]["result"].get("tools") or []
    if mcp_res.returncode != 0 or len(mcp_frames) < 2 or len(mcp_tools) < 25:
        print("\n[-] Frozen MCP stdio smoke test FAILED! Aborting before packaging/publishing.")
        print("returncode:", mcp_res.returncode, "frames:", len(mcp_frames), "tools:", len(mcp_tools))
        if mcp_res.stdout:
            print("stdout:", mcp_res.stdout[:1000])
        if mcp_res.stderr:
            print("stderr:", mcp_res.stderr[:1000])
        sys.exit(1)

    print(f"[+] Frozen MCP stdio smoke test passed ({len(mcp_tools)} tools exposed).")


# --------------------------------------------------------------------------- #
# 打包与发布（两种形态共用）
# --------------------------------------------------------------------------- #
def _archive_folder(target_folder: str, dist_dir: str, archive_path: str) -> None:
    """把 ``target_folder`` 压成 ``archive_path``（顶层目录名保留为文件夹名）。"""
    file_count = 0
    with zipfile.ZipFile(archive_path, 'w', compression=zipfile.ZIP_DEFLATED,
                         compresslevel=9) as zipf:
        for root, dirs, files in os.walk(target_folder):
            for file in files:
                file_path = os.path.join(root, file)
                arcname = os.path.relpath(file_path, dist_dir)
                zipf.write(file_path, arcname)
                file_count += 1
    if not file_count:
        # 空产物会让"构建成功"变成假象（Worker 照样能列举到对象）。
        print(f"\n[-] No file found under {target_folder}; refusing to publish an empty "
              f"archive.")
        sys.exit(1)
    print(f"[+] Packed {file_count} file(s) to {archive_path}")


def build_app():
    sync_pyproject_version()

    sys_os = platform.system()
    tag = platform_tag()

    dist_dir = "dist"
    build_dir = "build"
    app_name_safe = __app_name__.replace(" ", "_").lower()

    if os.path.exists(dist_dir):
        shutil.rmtree(dist_dir)
    os.makedirs(build_dir, exist_ok=True)

    target_folder = os.path.join(dist_dir, app_name_safe)

    print(f"\n[1/3] Building {__app_name__} v{__version__} for {sys_os}...")
    if sys_os == "Linux":
        build_source_bundle(target_folder, build_dir)
    else:
        build_frozen_bundle(app_name_safe, sys_os, build_dir)
        verify_frozen_bundle(target_folder, app_name_safe, sys_os, build_dir)

    if not os.path.isdir(target_folder):
        print(f"\n[-] Expected build output directory is missing: {target_folder}")
        sys.exit(1)

    # 产物名里必须带发布通道（stable / dev）：Worker 以 `{平台}_{通道}_v` 为前缀
    # 列举 R2 对象，两条通道因此互不可见——上传 dev 产物时清理历史版本不会误删
    # 稳定版产物（这也是旧命名 `..._{平台}_v...` 无法承载双通道的根因）。
    channel = release_channel(__version__)
    archive_path = f"{app_name_safe}_{tag}_{channel}_v{__version__}.zip"

    print(f"\n[2/3] Creating archive: {archive_path}...")
    _archive_folder(target_folder, dist_dir, archive_path)

    print("\n[3/3] Cloudflare R2 Operations...")
    try:
        # legacy_prefixes：单通道时代的对象名（`..._{平台}_v{版本}.zip`）不会
        # 被新前缀清理到，留一次迁移清理把它带走；该前缀与"新命名"不可能碰撞
        # （新名字符串里 `_{平台}_` 之后紧接通道名，不是 `v`）。
        object_name = publish_artifact(
            archive_path,
            legacy_prefixes=(f"{app_name_safe}_{tag}_v",),
        )
    except ReleaseUploadError as exc:
        # 必须让流水线变红：静默失败会制造"发版绿色但产物没上传"的假象。
        print(f"\n[-] R2 publish failed: {exc}")
        sys.exit(1)

    if object_name:
        print(f"\n[+] Release published: {object_name}")
    else:
        print(f"[*] R2 upload skipped (no credentials configured). "
              f"Artifact kept at: {archive_path}")


if __name__ == "__main__":
    # 构建脚本自身的进度用 print（CI 日志的可读性），文件级细节走 logger。
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                        datefmt="%H:%M:%S")
    build_app()