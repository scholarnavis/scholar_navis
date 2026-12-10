"""配置束的**唯一构造口径**：本地导出与 WebDAV 上传共用同一份内容。

配置束 = **可移植的用户配置**。以下四类东西刻意不进来：

* ``config/fulltext_links.json``（DOI ↔ 本地 PDF 关联）：存的是本机绝对路径，
  换一台机器那些文件几乎必然不存在，导过去只会让每条"已有关联"都指向空；
  它本来就是独立文件，随应用目录迁移，不随配置束走。
* ``config/model_capabilities.json``：本机对 provider 实测出来的能力缓存，
  换机器/换 key 后结论可能不成立，重新探测即可。
* ``config/external_models.json`` 与模型目录：本地推理已下线，没有消费者。
* ``config/webdav_sources.json``：备份源是"把配置束送到哪里"的目的地本身。
  把服务器地址与账号塞进要上传到该服务器的文件里，既没有迁移价值，也会让
  备份文件自身携带一份凭据线索。

序列化与加解密不在这里：本地导出由 :class:`src.task.config_task.ExportConfigTask`
负责，WebDAV 上传直接复用同一个任务实现，因此两条路径产出的文件格式完全一致
（有口令时 ``{payload, salt, mode="encrypted"}``，无口令时 ``{data, mode="plain"}``）。

**LiteLLM 模型表随包迁移**：它是远程官方元数据，不含本机路径或密钥，跨机器同样
有效。带上它能让"新模型识别不出来"的机器直接升级到导出方的表；导入侧只接受比
本地更新的版本（``token_estimator.apply_model_map_snapshot``），旧包不会把当前表
退回去。
"""

from __future__ import annotations

import base64
import json
import logging
import os
import zlib

from src.core import secrets_store
from src.core.skill_store import read_skill_source

logger = logging.getLogger(__name__)

#: 单个技能源码解压后的字节上限。正常技能脚本远小于此值，上限只用来挡住压缩炸弹。
SKILL_CODE_MAX_BYTES = 8 * 1024 * 1024

#: 技能源码压缩级别。技能脚本体积小，level=9 换来的体积收益与导入耗时无关紧要，
#: 保留原级别以免已经导出的配置包与新包的体积特征不一致。
_SKILL_COMPRESS_LEVEL = 9


def read_rss_feeds() -> list:
    """当前 RSS 订阅清单（订阅是用户配置，应当随配置束迁移）。读不到就给空表。"""
    from src.core.rss_paths import RSS_FEEDS_FILE

    try:
        with open(RSS_FEEDS_FILE, "r", encoding="utf-8") as fh:
            feeds = json.load(fh)
    except (OSError, ValueError) as e:
        logger.debug("RSS feed list unavailable for export: %s", e)
        return []
    return feeds if isinstance(feeds, list) else []


def _export_skill_sources(mcp_servers: dict) -> dict:
    """把外部技能源码压缩成 base64；单个技能失败只跳过该技能。"""
    exported: dict = {}
    for name, cfg in (mcp_servers or {}).get("external_skills", {}).items():
        if name in ("built-in", "Academic Tool", "builtin"):
            continue
        skill_path = str((cfg or {}).get("command") or "")
        if not skill_path or not os.path.exists(skill_path):
            continue
        try:
            # .py 明文与历史 .enc 密文共用同一读取入口（src/core/skill_store.py）
            code = read_skill_source(skill_path).encode("utf-8")
            exported[name] = base64.b64encode(
                zlib.compress(code, level=_SKILL_COMPRESS_LEVEL)).decode("utf-8")
        except Exception as e:      # noqa: BLE001 - 单个技能读不到不应中断整包
            logger.warning("Failed to read and compress skill %s for export: %s", name, e)
    return exported


def build_bundle(config, llm_configs: list) -> dict:
    """构造配置束。``config`` 是 :class:`ConfigManager`，读取的是**已保存**的配置。

    界面上的未保存改动不在包内：导出/上传前由调用方走
    ``check_unsaved_changes`` 提示用户先保存，避免"上传了一份看不见的旧配置"。
    """
    from src.core.token_estimator import model_map_snapshot

    bundle = {
        "settings": config.user_settings,
        "mcp_servers": config.mcp_servers,
        "llm_configs": llm_configs,
        "skill_files_zlib_b64": _export_skill_sources(config.mcp_servers),
        "rss_feeds": read_rss_feeds(),
    }
    # 没有本地缓存（首次启动且尚未刷新）时不写这个键：空表既没有迁移价值，
    # 也会让导入侧多做一次无效校验。
    snapshot = model_map_snapshot()
    if snapshot:
        bundle["litellm_model_map"] = snapshot
    return bundle


def decompress_limited(data: bytes, max_bytes: int = SKILL_CODE_MAX_BYTES) -> bytes:
    """有上限的 zlib 解压。

    导入的配置束是不可信输入：几 KB 的 base64 可以膨胀到 GB 级，而
    ``zlib.decompress`` 没有长度参数，会直接把内存吃满。这里用
    ``decompressobj`` 限定输出，并检查是否还有未消耗的输入。
    """
    obj = zlib.decompressobj()
    out = obj.decompress(data, max_bytes + 1)
    if len(out) > max_bytes or obj.unconsumed_tail:
        raise ValueError(f"技能源码解压后超过 {max_bytes} 字节上限")
    tail = obj.flush()
    if len(out) + len(tail) > max_bytes:
        raise ValueError(f"技能源码解压后超过 {max_bytes} 字节上限")
    return out + tail


#: 刻意不进配置束的本地文件（理由见模块 docstring）。开发者自检把它们单列为
#: "by design"，避免被误判成漏字段。
EXCLUDED_FROM_BUNDLE = (
    "fulltext_links.json",
    "model_capabilities.json",
    "external_models.json",
    "webdav_sources.json",
)

#: 差异值在报告里的最大展示长度：配置里可能存整段提示词或长 URL。
_DIFF_VALUE_PREVIEW = 80


def _diff_paths(original, restored, path: str = "") -> list:
    """递归比较两份配置，返回差异路径描述（空表表示往返无损）。

    只报告"值变了 / 键丢了 / 多出非空键"。多出的**空**键不算差异：``split_*`` /
    ``merge_*`` 会为缺失的可选字段补 ``""``（口径要求键位齐全），把它当失败会让
    每次检查都刷一屏假警告。

    密钥字段只报"变了"不报值：报告会写进开发者日志，逐字打印等于把 key 抄一份。
    """
    diffs: list = []
    if isinstance(original, dict) and isinstance(restored, dict):
        for key in original:
            sub = f"{path}.{key}" if path else str(key)
            if key not in restored:
                diffs.append(f"{sub}: missing")
            elif secrets_store.is_secret_name(key) and original[key] != restored[key]:
                diffs.append(f"{sub}: value differs (redacted)")
            else:
                diffs.extend(_diff_paths(original[key], restored[key], sub))
        for key in restored:
            if key in original:
                continue
            sub = f"{path}.{key}" if path else str(key)
            if restored[key] not in (None, "", [], {}):
                diffs.append(f"{sub}: added with non-empty value")
        return diffs
    if isinstance(original, list) and isinstance(restored, list):
        if len(original) != len(restored):
            diffs.append(f"{path}: length {len(original)} -> {len(restored)}")
        for index, (left, right) in enumerate(zip(original, restored)):
            diffs.extend(_diff_paths(left, right, f"{path}[{index}]"))
        return diffs
    if original != restored:
        left = repr(original)[:_DIFF_VALUE_PREVIEW]
        right = repr(restored)[:_DIFF_VALUE_PREVIEW]
        diffs.append(f"{path}: {left} -> {right}")
    return diffs


def _json_wire(value):
    """按真实落盘口径过一遍 JSON。

    导出文件是 JSON，因此这里不能用 ``default=str`` 兜底：``Path`` / ``set`` 之类
    不可序列化的值一旦被静默转成字符串，导入回来类型就变了，正是要抓的缺陷。
    """
    return json.loads(json.dumps(value, ensure_ascii=False))


def audit_roundtrip(config, llm_configs: list) -> dict:
    """检查每个配置分区"导出 → JSON → 拆分/合并 → 读回"是否无损。

    只在内存里跑，不写任何文件，不修改传入的配置对象。检查对象与真实导入导出同源：
    ``build_bundle`` 的构造口径、``secrets_store`` 的拆分合并口径，因此这里通过
    就意味着本地导出/WebDAV 上传/导入三条路径的字段兼容性成立。

    :param config: :class:`ConfigManager` 实例（读已保存的配置）。
    :param llm_configs: 与 ``build_bundle`` 相同的 LLM 配置列表。
    :return: ``{"sections": [...], "bundle_keys": [...], "excluded": [...]}``，
        每个 section 形如 ``{"name", "fields", "diffs", "error"}``，``diffs`` 为空即无损。
    """
    from src.core import secrets_store

    sections: list = []

    def _check(name: str, original, rebuild) -> None:
        entry = {"name": name, "fields": 0, "diffs": [], "error": ""}
        try:
            public, secret = rebuild["split"](original)
            entry["fields"] = len(original) if hasattr(original, "__len__") else 0
            restored = rebuild["merge"](_json_wire(public), _json_wire(secret))
            # 比较前也过一遍 JSON：原对象里若有非 JSON 类型，差异由 _json_wire 抛错暴露，
            # 这里只比较"真实能落盘的东西"。
            entry["diffs"] = _diff_paths(_json_wire(original), restored)
        except Exception as e:      # noqa: BLE001 - 单个分区失败不应吞掉其余分区
            entry["error"] = f"{type(e).__name__}: {e}"
            logger.warning("Config round-trip audit failed for %s: %s", name, e)
        sections.append(entry)

    _check("settings", dict(config.user_settings), {
        "split": secrets_store.split_settings,
        "merge": secrets_store.merge_settings,
    })
    _check("llm_configs", list(llm_configs or []), {
        "split": secrets_store.split_llm,
        "merge": secrets_store.merge_llm,
    })
    _check("mcp_servers", dict(config.mcp_servers or {}), {
        "split": secrets_store.split_mcp,
        "merge": secrets_store.merge_mcp,
    })
    _check("webdav_sources", list(getattr(config, "webdav_sources", []) or []), {
        "split": secrets_store.split_webdav,
        "merge": secrets_store.merge_webdav,
    })

    try:
        bundle_keys = sorted(build_bundle(config, llm_configs or []).keys())
    except Exception as e:      # noqa: BLE001 - 打包失败本身就是报告内容
        logger.warning("Config bundle construction failed during audit: %s", e)
        bundle_keys = [f"<bundle error: {type(e).__name__}: {e}>"]

    return {
        "sections": sections,
        "bundle_keys": bundle_keys,
        "excluded": list(EXCLUDED_FROM_BUNDLE),
    }


#: 明文泄漏检测只比对不短于此长度的密钥值：短值（"1"、"on"）在 JSON 里撞上普通
#: 文本只是巧合，按字面匹配会变成假阳性。
_LEAK_MIN_VALUE_LEN = 6


def _iter_secret_strings(node):
    """递归列出密钥结构里的全部非空字符串值。"""
    if isinstance(node, dict):
        for value in node.values():
            yield from _iter_secret_strings(value)
    elif isinstance(node, list):
        for value in node:
            yield from _iter_secret_strings(value)
    elif isinstance(node, str) and node.strip():
        yield node


def _leak_paths(public, secret, path: str = "") -> list:
    """列出密钥结构里仍能在公开结构同一路径下找到的键。

    三种归位方式都要覆盖：``settings`` 是平铺键；``llm`` / ``webdav`` 是按条目
    ``id`` 归位的列表；``mcp`` 是 ``分组 → 条目 → env/headers`` 三层嵌套。
    """
    leaks: list = []
    if isinstance(secret, dict) and isinstance(public, dict):
        for key, sub in secret.items():
            sub_path = f"{path}.{key}" if path else str(key)
            if key in public:
                leaks.extend(_leak_paths(public[key], sub, sub_path))
    elif isinstance(secret, dict) and isinstance(public, list):
        by_id = {}
        for entry in public:
            if isinstance(entry, dict):
                by_id[str(entry.get("id") or entry.get("name") or "")] = entry
        for key, sub in secret.items():
            entry = by_id.get(str(key))
            if entry is not None:
                sub_path = f"{path}[{key}]" if path else f"[{key}]"
                leaks.extend(_leak_paths(entry, sub, sub_path))
    elif isinstance(secret, str) and path:
        leaks.append(f"{path}: secret field still present in the plaintext file")
    return leaks


def audit_disk_roundtrip(config, llm_configs: list) -> dict:
    """在临时目录里真实落盘再读回，验证配置文件读写本身。

    与 :func:`audit_roundtrip` 分工明确：那个只比对内存结构，证明导出包字段完整；
    这里把同一份内容交给 ``config.save_json`` 与 ``secrets_store.save`` 写进临时
    目录，再用 ``config.load_json`` 与 ``secrets_store.load`` 读回合并，因此额外
    覆盖原子写、JSON 解析、密钥分文件与文件权限。

    全程不碰用户的 ``config/``：``config`` 只作为"同一套读写实现"的提供者，
    文件路径全部落在 ``tempfile`` 目录内。
    """
    import tempfile

    sections: list = []
    written: list = []
    secrets_bundle: dict = {}

    #: (分区名, 原件, 拆分, 合并, 明文文件名, secrets.json 分区名)
    plan = (
        ("settings", dict(config.user_settings), secrets_store.split_settings,
         secrets_store.merge_settings, "settings.json", "settings"),
        ("llm_configs", list(llm_configs or []), secrets_store.split_llm,
         secrets_store.merge_llm, "llm_config.json", "llm"),
        ("mcp_servers", dict(config.mcp_servers or {}), secrets_store.split_mcp,
         secrets_store.merge_mcp, "mcp_servers.json", "mcp"),
        ("webdav_sources", list(getattr(config, "webdav_sources", []) or []),
         secrets_store.split_webdav, secrets_store.merge_webdav,
         "webdav_sources.json", "webdav"),
        # 明文单文件、没有密钥分区：仍走同一套写读，确认它没被漏在自检之外
        ("external_models", dict(config.load_external_models_data() or {}),
         lambda value: (value, {}), lambda value, _secret: value,
         "external_models.json", ""),
    )

    with tempfile.TemporaryDirectory(prefix="scholar_navis_cfg_audit_") as workdir:
        for name, original, split, merge, filename, secret_key in plan:
            entry = {"name": name, "fields": 0, "diffs": [], "leaks": [], "error": ""}
            try:
                public, secret = split(original)
                entry["fields"] = len(original) if hasattr(original, "__len__") else 0
                config.save_json(os.path.join(workdir, filename), public)
                if secret_key and secret:
                    secrets_bundle[secret_key] = secret
                written.append((entry, original, merge, os.path.join(workdir, filename),
                                secret, secret_key))
            except Exception as e:      # noqa: BLE001 - 单个分区失败不应吞掉其余分区
                entry["error"] = f"{type(e).__name__}: {e}"
                logger.warning("Config disk round-trip write failed for %s: %s", name, e)
            sections.append(entry)

        # 密钥先落、明文后读：真实保存也是这个顺序。少了这一步，读回的密钥字段
        # 全是空串，看起来像"配置本来就是空"，把失败伪装成通过。
        secrets_written = secrets_store.save(workdir, secrets_bundle)
        secret_mode = "skipped (not POSIX)"
        secret_mode_ok = True
        if os.name == "posix":
            try:
                mode = os.stat(secrets_store.secrets_path(workdir)).st_mode & 0o777
                secret_mode = f"{mode:04o}"
                secret_mode_ok = mode == secrets_store.SECRETS_FILE_MODE
            except OSError as e:
                secret_mode = f"missing ({e})"
                secret_mode_ok = False

        reopened = secrets_store.load(workdir)
        for entry, original, merge, path, secret, secret_key in written:
            if entry["error"]:
                continue
            try:
                public_back = config.load_json(path, raise_on_corrupt=True)
                merged = merge(public_back, reopened.get(secret_key) if secret_key else {})
                entry["diffs"] = _diff_paths(_json_wire(original), _json_wire(merged))
                entry["leaks"] = _leak_paths(public_back, secret)
                # 泄漏按磁盘上的真实文本判定：内存里的 public 已经不含密钥，
                # 只有落盘结果才能暴露转义或格式化带出来的残留。
                with open(path, "r", encoding="utf-8") as fh:
                    plaintext = fh.read()
                for value in _iter_secret_strings(secret):
                    if len(value) >= _LEAK_MIN_VALUE_LEN and value in plaintext:
                        entry["leaks"].append(
                            "a secret value appears verbatim in the plaintext file")
            except Exception as e:      # noqa: BLE001 - 单个分区失败不应吞掉其余分区
                entry["error"] = f"{type(e).__name__}: {e}"
                logger.warning("Config disk round-trip read-back failed for %s: %s",
                               entry["name"], e)

    return {
        "sections": sections,
        "secrets_written": secrets_written,
        "secret_mode": secret_mode,
        "secret_mode_ok": secret_mode_ok,
    }
