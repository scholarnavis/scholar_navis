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

#: 配置归档扩展名（ZIP 压缩容器 + 原生 AES-256-GCM 认证加密）
CONFIG_ARCHIVE_SUFFIX = ".scfg"
CONFIG_ARCHIVE_FORMAT = "scholar_navis_config"
CONFIG_ARCHIVE_VERSION = 2
_ZIP_MAGIC = b"PK\x03\x04"
_KDF_ITERATIONS = 600_000
_AESGCM_NONCE_LEN = 12
_CONFIG_JSON_MAX_BYTES = 64 * 1024 * 1024

#: 单个技能源码解压后的字节上限。正常技能脚本远小于此值，上限只用来挡住压缩炸弹。
SKILL_CODE_MAX_BYTES = 8 * 1024 * 1024

#: 单篇关联全文（PDF / Markdown）解压后的字节上限（128 MB），防压缩炸弹。
FULLTEXT_FILE_MAX_BYTES = 128 * 1024 * 1024

#: 技能源码压缩级别。技能脚本体积小，level=9 换来的体积收益与导入耗时无关紧要，
#: 保留原级别以免已经导出的配置包与新包的体积特征不一致。
_SKILL_COMPRESS_LEVEL = 9

#: 关联全文压缩级别：PDF 本身已是压缩流，level=1 极速且文本类全文仍有高压缩率。
_FULLTEXT_COMPRESS_LEVEL = 1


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


def estimate_fulltext_export() -> dict:
    """估算导出已关联论文全文的篇数与预计增加的配置包体积。"""
    from src.core import fulltext_store

    try:
        links = fulltext_store.all_links()
    except Exception as e:
        logger.warning("Failed to inspect full-text links for estimate: %s", e)
        links = {}

    seen_files: dict[str, int] = {}
    article_count = 0
    for _doi, entry in (links or {}).items():
        if not isinstance(entry, dict):
            continue
        path = str(entry.get("path") or "")
        if not path or not os.path.isfile(path):
            continue
        try:
            size = int(os.path.getsize(path))
        except OSError:
            continue
        article_count += 1
        real = os.path.realpath(path)
        if real not in seen_files:
            seen_files[real] = max(0, size)

    raw_bytes = 0
    est_bytes = 0
    for real_path, size in seen_files.items():
        raw_bytes += size
        if real_path.lower().endswith((".md", ".txt", ".markdown")):
            # .scfg 容器内文本/Markdown 原生 DEFLATE 压缩，通常缩减到原文的 ~35%
            est_bytes += int(size * 0.35)
        else:
            # .scfg 容器内 PDF 原生二进制存储（加密仅增加 28 字节 AES-GCM 头），几乎零膨胀
            est_bytes += size + 64

    return {
        "article_count": article_count,
        "file_count": len(seen_files),
        "raw_bytes": raw_bytes,
        "estimated_bundle_bytes": est_bytes,
    }


def export_fulltext_articles(progress_cb=None, is_cancelled=None) -> dict:
    """将已关联的论文全文（PDF / Markdown）按内容去重打包进配置束。"""
    import hashlib
    from src.core import fulltext_store

    try:
        links = fulltext_store.all_links()
    except Exception as e:
        logger.warning("Failed to read full-text links for export: %s", e)
        return {"version": 1, "links": [], "files_zlib_b64": {}}

    items = sorted((links or {}).items())
    total = len(items)
    exported_links = []
    files_b64: dict[str, str] = {}
    path_to_id: dict[str, str] = {}

    for idx, (doi, entry) in enumerate(items, start=1):
        if callable(is_cancelled) and is_cancelled():
            raise InterruptedError("Export safely terminated by user.")
        if not isinstance(entry, dict):
            continue
        path = str(entry.get("path") or "")
        if not path or not os.path.isfile(path):
            continue
        filename = os.path.basename(path)
        if callable(progress_cb):
            progress_cb(idx, total, filename)

        real = os.path.realpath(path)
        file_id = path_to_id.get(real)
        if not file_id:
            try:
                with open(path, "rb") as fh:
                    raw = fh.read()
                if len(raw) > FULLTEXT_FILE_MAX_BYTES:
                    logger.warning(
                        "Skipping oversized full-text file (%d bytes): %s",
                        len(raw), filename,
                    )
                    continue
                file_id = hashlib.sha256(raw).hexdigest()
                if file_id not in files_b64:
                    compressed = zlib.compress(raw, level=_FULLTEXT_COMPRESS_LEVEL)
                    files_b64[file_id] = base64.b64encode(compressed).decode("ascii")
                path_to_id[real] = file_id
            except Exception as e:
                logger.warning("Failed to pack linked full-text %s: %s", filename, e)
                continue

        exported_links.append({
            "doi": str(entry.get("doi") or doi),
            "title": str(entry.get("title") or ""),
            "filename": filename,
            "sha256": file_id,
            "linked_at": str(entry.get("linked_at") or ""),
            "file_id": file_id,
        })

    return {
        "version": 1,
        "links": exported_links,
        "files_zlib_b64": files_b64,
    }


def restore_fulltext_articles(payload: dict) -> dict:
    """将配置束中的关联文章解压落盘到 ``scholar_workspace/fulltext_library/`` 并登记关联表。"""
    import hashlib
    from src.core import BASE_DIR, fulltext_store, safe_io

    stats = {"restored": 0, "skipped_existing": 0, "failed": 0}
    if not isinstance(payload, dict):
        return stats
    links = payload.get("links")
    files_b64 = payload.get("files_zlib_b64")
    if not isinstance(links, list) or not isinstance(files_b64, dict):
        return stats

    lib_dir = os.path.join(BASE_DIR, "scholar_workspace", "fulltext_library")
    os.makedirs(lib_dir, exist_ok=True)
    written_by_id: dict[str, str] = {}
    existing_map = fulltext_store.all_links()

    for entry in links:
        if not isinstance(entry, dict):
            continue
        doi = str(entry.get("doi") or "").strip()
        file_id = str(entry.get("file_id") or entry.get("sha256") or "").strip().lower()
        if not doi or not file_id:
            stats["failed"] += 1
            continue

        # 只有当前关联已经位于程序目录 lib_dir 内且文件完整时才跳过；
        # 若原关联指向外部源目录（如 Downloads），仍落盘到程序目录并更新关联指向程序目录副本。
        norm_key = fulltext_store.normalize_doi(doi)
        if norm_key in existing_map:
            ex_entry = existing_map.get(norm_key) or {}
            ex_path = str(ex_entry.get("path") or "")
            ex_sha = str(ex_entry.get("sha256") or "").strip().lower()
            if (
                ex_path
                and os.path.isfile(ex_path)
                and safe_io.ensure_within(lib_dir, ex_path)
                and (not file_id or not ex_sha or ex_sha == file_id)
            ):
                stats["skipped_existing"] += 1
                continue

        target_path = written_by_id.get(file_id)
        if not target_path:
            b64_str = files_b64.get(file_id)
            if not isinstance(b64_str, str) or not b64_str:
                stats["failed"] += 1
                continue
            try:
                compressed = base64.b64decode(b64_str)
                raw = decompress_limited(compressed, max_bytes=FULLTEXT_FILE_MAX_BYTES)
                actual_sha = hashlib.sha256(raw).hexdigest()
                if file_id and actual_sha != file_id:
                    logger.warning("Full-text sha256 mismatch for %s; using actual hash.", doi)
                raw_name = str(entry.get("filename") or f"{actual_sha[:12]}.pdf")
                ext = os.path.splitext(raw_name)[1].lower()
                if ext not in fulltext_store.SUPPORTED_FULLTEXT_EXTS:
                    raw_name = f"{raw_name}.pdf"
                clean_name = safe_io.safe_child_name(raw_name, fallback=f"{actual_sha[:12]}.pdf")
                candidate = os.path.join(lib_dir, clean_name)
                if not safe_io.ensure_within(lib_dir, candidate):
                    candidate = os.path.join(lib_dir, f"{actual_sha[:16]}.pdf")

                # 同名文件已存在时：内容一致直接复用，内容不同则附加短哈希后缀
                if os.path.isfile(candidate):
                    try:
                        with open(candidate, "rb") as fh:
                            existing_sha = hashlib.sha256(fh.read()).hexdigest()
                    except OSError:
                        existing_sha = ""
                    if existing_sha != actual_sha:
                        stem, suffix = os.path.splitext(clean_name)
                        candidate = os.path.join(lib_dir, f"{stem}_{actual_sha[:8]}{suffix}")

                if not os.path.isfile(candidate):
                    safe_io.atomic_write_bytes(candidate, raw)
                target_path = os.path.abspath(candidate)
                written_by_id[file_id] = target_path
            except Exception as e:
                logger.warning("Failed to restore full-text file for %s: %s", doi, e)
                stats["failed"] += 1
                continue

        ok = fulltext_store.register_imported_link(
            doi,
            target_path,
            title=str(entry.get("title") or ""),
            sha256=file_id,
            linked_at=str(entry.get("linked_at") or ""),
            overwrite_existing=True,
        )
        if ok:
            stats["restored"] += 1
        else:
            stats["skipped_existing"] += 1

    return stats


# --------------------------------------------------------------------------- #
#  .scfg 压缩配置归档（ZIP 容器 + 原生 PBKDF2-SHA256 / AES-256-GCM 认证加密）
# --------------------------------------------------------------------------- #
def _derive_aes256_key(password: str, salt: bytes) -> bytes:
    """用 PBKDF2-HMAC-SHA256 (600,000 次) 派生 32 字节 AES-256 密钥。"""
    from cryptography.hazmat.backends import default_backend
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        iterations=_KDF_ITERATIONS,
        backend=default_backend(),
    )
    return kdf.derive(str(password).encode("utf-8"))


def _aesgcm_encrypt(key: bytes, plaintext: bytes, aad: bytes) -> bytes:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    nonce = os.urandom(_AESGCM_NONCE_LEN)
    return nonce + AESGCM(key).encrypt(nonce, plaintext, aad)


def _aesgcm_decrypt(key: bytes, blob: bytes, aad: bytes) -> bytes:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    if len(blob) <= _AESGCM_NONCE_LEN + 16:
        raise ValueError("Encrypted entry is truncated.")
    nonce = blob[:_AESGCM_NONCE_LEN]
    ciphertext = blob[_AESGCM_NONCE_LEN:]
    return AESGCM(key).decrypt(nonce, ciphertext, aad)


def _collect_fulltext_entries() -> list[dict]:
    """收集当前可打包的关联全文条目（返回按 DOI 排序的元数据列表，含本地路径）。"""
    from src.core import fulltext_store

    try:
        links = fulltext_store.all_links()
    except Exception as e:
        logger.warning("Failed to read full-text links for archive: %s", e)
        return []

    rows = []
    for doi, entry in sorted((links or {}).items()):
        if not isinstance(entry, dict):
            continue
        local_path = str(entry.get("path") or "")
        if not local_path or not os.path.isfile(local_path):
            continue
        rows.append({
            "doi": str(entry.get("doi") or doi),
            "title": str(entry.get("title") or ""),
            "local_path": local_path,
            "filename": os.path.basename(local_path),
            "linked_at": str(entry.get("linked_at") or ""),
        })
    return rows


def write_config_archive(
    path: str,
    bundle: dict,
    *,
    password: str | None = None,
    include_fulltext: bool = False,
    progress_cb=None,
    is_cancelled=None,
) -> dict:
    """将配置束与可选关联全文写入 ``.scfg`` 压缩归档（原子替换）。

    - 未设口令（``mode="plain"``）：ZIP DEFLATE 压缩 ``config.json``，关联 PDF
      原生二进制存储（``ZIP_STORED``，零膨胀），文本类全文 DEFLATE 压缩；
    - 设置口令（``mode="encrypted"``）：PBKDF2-SHA256(600k) + AES-256-GCM 逐条目
      原生二进制认证加密（零 Base64 膨胀、单文件流式内存占用）。
    """
    import hashlib
    import tempfile
    import zipfile

    from src.core.config_manager import CONFIG_VERSION

    bundle_copy = dict(bundle or {})
    # 新版 .scfg 不把全文塞进 base64 JSON，移除遗留键以防重复
    bundle_copy.pop("fulltext_articles", None)

    is_encrypted = bool(password)
    aes_key: bytes | None = None
    salt: bytes | None = None
    if is_encrypted:
        if callable(progress_cb):
            progress_cb(10, "Deriving AES-256-GCM encryption key...")
        salt = os.urandom(16)
        aes_key = _derive_aes256_key(str(password), salt)

    ft_rows = _collect_fulltext_entries() if include_fulltext else []
    target_dir = os.path.dirname(os.path.abspath(path)) or "."
    os.makedirs(target_dir, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=target_dir, prefix=".scfg_", suffix=".part")
    os.close(fd)

    ft_manifest: list[dict] = []
    written_ids: dict[str, tuple[str, bool]] = {}  # sha256 -> (entry_name, compressed_flag)

    try:
        with zipfile.ZipFile(tmp_path, mode="w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            # 1. 逐篇写入关联文章（原生二进制，内存峰值 = 单篇文件大小）
            total_ft = len(ft_rows)
            for idx, row in enumerate(ft_rows, start=1):
                if callable(is_cancelled) and is_cancelled():
                    raise InterruptedError("Export safely terminated by user.")
                local_path = row["local_path"]
                filename = row["filename"]
                if callable(progress_cb):
                    pct = 15 + int(55 * idx / max(1, total_ft))
                    progress_cb(pct, f"Packing papers ({idx}/{total_ft}): {filename}")
                try:
                    with open(local_path, "rb") as fh:
                        raw = fh.read()
                except OSError as e:
                    logger.warning("Failed to read full-text file %s: %s", filename, e)
                    continue
                if not raw or len(raw) > FULLTEXT_FILE_MAX_BYTES:
                    logger.warning("Skipping invalid/oversized full-text file (%d bytes): %s", len(raw), filename)
                    continue

                sha = hashlib.sha256(raw).hexdigest()
                ext = os.path.splitext(filename)[1].lower()
                is_text_ft = ext in (".md", ".txt", ".markdown")

                if sha not in written_ids:
                    if is_encrypted and aes_key is not None:
                        entry_name = f"fulltext/{sha}.enc"
                        payload_bytes = zlib.compress(raw, level=6) if is_text_ft else raw
                        enc_bytes = _aesgcm_encrypt(aes_key, payload_bytes, entry_name.encode("utf-8"))
                        zf.writestr(entry_name, enc_bytes, compress_type=zipfile.ZIP_STORED)
                        written_ids[sha] = (entry_name, is_text_ft)
                    else:
                        entry_name = f"fulltext/{sha}{ext or '.pdf'}"
                        comp_type = zipfile.ZIP_DEFLATED if is_text_ft else zipfile.ZIP_STORED
                        zf.writestr(entry_name, raw, compress_type=comp_type)
                        written_ids[sha] = (entry_name, False)

                entry_name, was_compressed = written_ids[sha]
                ft_manifest.append({
                    "doi": row["doi"],
                    "title": row["title"],
                    "filename": filename,
                    "sha256": sha,
                    "linked_at": row["linked_at"],
                    "entry": entry_name,
                    "zlib": was_compressed,
                })

            if ft_manifest:
                bundle_copy["fulltext_manifest"] = ft_manifest

            if callable(is_cancelled) and is_cancelled():
                raise InterruptedError("Export safely terminated by user.")

            # 2. 写入压缩（+可选加密）的配置主体
            if callable(progress_cb):
                progress_cb(80, "Compressing and finalizing configuration archive...")
            config_bytes = json.dumps(bundle_copy, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            if is_encrypted and aes_key is not None:
                comp_cfg = zlib.compress(config_bytes, level=6)
                enc_cfg = _aesgcm_encrypt(aes_key, comp_cfg, b"config.enc")
                zf.writestr("config.enc", enc_cfg, compress_type=zipfile.ZIP_STORED)
            else:
                zf.writestr("config.json", config_bytes, compress_type=zipfile.ZIP_DEFLATED)

            # 3. 写入明文 manifest（仅元数据与 salt，不含任何配置内容）
            manifest = {
                "format": CONFIG_ARCHIVE_FORMAT,
                "archive_version": CONFIG_ARCHIVE_VERSION,
                "config_version": CONFIG_VERSION,
                "mode": "encrypted" if is_encrypted else "plain",
                "fulltext_count": len(ft_manifest),
            }
            if is_encrypted and salt is not None:
                manifest["kdf"] = "pbkdf2_sha256_600k"
                manifest["cipher"] = "aes_256_gcm"
                manifest["salt"] = base64.b64encode(salt).decode("ascii")
            zf.writestr(
                "manifest.json",
                json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"),
                compress_type=zipfile.ZIP_DEFLATED,
            )

        os.replace(tmp_path, path)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    except Exception:
        try:
            os.remove(tmp_path)
        except OSError:
            pass
        raise

    if callable(progress_cb):
        progress_cb(100, "Export complete")
    return {
        "success": True,
        "path": path,
        "mode": "encrypted" if is_encrypted else "plain",
        "archive_version": CONFIG_ARCHIVE_VERSION,
        "fulltext_count": len(ft_manifest),
        "size_bytes": os.path.getsize(path) if os.path.isfile(path) else 0,
    }


def inspect_config_archive(path: str) -> dict:
    """快速预检配置备份文件（兼容新版 ``.scfg`` 与历史 ``.json``），不解大文件。"""
    import zipfile

    if not os.path.isfile(path) or os.path.getsize(path) <= 0:
        raise ValueError("The configuration archive is empty (0 bytes).")

    with open(path, "rb") as fh:
        head = fh.read(4)

    if head == _ZIP_MAGIC:
        with zipfile.ZipFile(path, mode="r") as zf:
            if "manifest.json" not in zf.namelist():
                raise ValueError("Invalid .scfg archive: missing manifest.json")
            manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        if manifest.get("format") != CONFIG_ARCHIVE_FORMAT:
            raise ValueError(f"Unsupported config archive format: {manifest.get('format')!r}")
        mode = str(manifest.get("mode") or "plain")
        return {
            "container": "scfg",
            "mode": mode,
            "encrypted": mode == "encrypted",
            "fulltext_count": int(manifest.get("fulltext_count") or 0),
        }

    with open(path, "r", encoding="utf-8") as fh:
        preview = json.load(fh)
    if not isinstance(preview, dict):
        raise ValueError("Invalid JSON configuration file.")
    is_enc = "payload" in preview and "salt" in preview
    return {
        "container": "json",
        "mode": "encrypted" if is_enc else "plain",
        "encrypted": is_enc,
        "fulltext_count": 0,
    }


def _restore_scfg_fulltext(
    zf,
    ft_manifest: list,
    *,
    aes_key: bytes | None,
    progress_cb=None,
    is_cancelled=None,
) -> dict:
    """从 ``.scfg`` ZIP 中逐篇流式解压/解密关联文章并登记到 ``fulltext_store``。"""
    import hashlib
    from src.core import BASE_DIR, fulltext_store, safe_io

    stats = {"restored": 0, "skipped_existing": 0, "failed": 0}
    if not isinstance(ft_manifest, list) or not ft_manifest:
        return stats

    lib_dir = os.path.join(BASE_DIR, "scholar_workspace", "fulltext_library")
    os.makedirs(lib_dir, exist_ok=True)
    written_by_sha: dict[str, str] = {}
    existing_map = fulltext_store.all_links()
    total = len(ft_manifest)

    for idx, entry in enumerate(ft_manifest, start=1):
        if callable(is_cancelled) and is_cancelled():
            raise InterruptedError("Import safely terminated by user.")
        if not isinstance(entry, dict):
            continue
        doi = str(entry.get("doi") or "").strip()
        sha = str(entry.get("sha256") or "").strip().lower()
        zip_entry = str(entry.get("entry") or "").strip()
        filename = str(entry.get("filename") or f"{sha[:12]}.pdf")
        if callable(progress_cb):
            pct = 55 + int(40 * idx / max(1, total))
            progress_cb(pct, f"Restoring papers ({idx}/{total}): {filename}")

        if not doi or not sha or not zip_entry:
            stats["failed"] += 1
            continue

        # 只有当前关联已经位于程序目录 lib_dir 内且文件完整时才跳过；
        # 若原关联指向外部源目录（如 Downloads），仍落盘到程序目录并更新关联指向程序目录副本。
        norm_key = fulltext_store.normalize_doi(doi)
        if norm_key in existing_map:
            ex_entry = existing_map.get(norm_key) or {}
            ex_path = str(ex_entry.get("path") or "")
            ex_sha = str(ex_entry.get("sha256") or "").strip().lower()
            if (
                ex_path
                and os.path.isfile(ex_path)
                and safe_io.ensure_within(lib_dir, ex_path)
                and (not sha or not ex_sha or ex_sha == sha)
            ):
                stats["skipped_existing"] += 1
                continue

        target_path = written_by_sha.get(sha)
        if not target_path:
            try:
                info = zf.getinfo(zip_entry)
                # 防 ZIP 炸弹
                if info.file_size > FULLTEXT_FILE_MAX_BYTES + 1024 * 1024:
                    raise ValueError(f"Entry exceeds max size: {zip_entry}")
                blob = zf.read(zip_entry)
                if aes_key is not None:
                    blob = _aesgcm_decrypt(aes_key, blob, zip_entry.encode("utf-8"))
                    if entry.get("zlib"):
                        blob = decompress_limited(blob, max_bytes=FULLTEXT_FILE_MAX_BYTES)
                if len(blob) > FULLTEXT_FILE_MAX_BYTES:
                    raise ValueError(f"Restored file exceeds max size: {filename}")

                actual_sha = hashlib.sha256(blob).hexdigest()
                ext = os.path.splitext(filename)[1].lower()
                if ext not in fulltext_store.SUPPORTED_FULLTEXT_EXTS:
                    filename = f"{filename}.pdf"
                clean_name = safe_io.safe_child_name(filename, fallback=f"{actual_sha[:12]}.pdf")
                candidate = os.path.join(lib_dir, clean_name)
                if not safe_io.ensure_within(lib_dir, candidate):
                    candidate = os.path.join(lib_dir, f"{actual_sha[:16]}.pdf")

                if os.path.isfile(candidate):
                    try:
                        with open(candidate, "rb") as fh:
                            ex_sha = hashlib.sha256(fh.read()).hexdigest()
                    except OSError:
                        ex_sha = ""
                    if ex_sha != actual_sha:
                        stem, suffix = os.path.splitext(clean_name)
                        candidate = os.path.join(lib_dir, f"{stem}_{actual_sha[:8]}{suffix}")

                if not os.path.isfile(candidate):
                    safe_io.atomic_write_bytes(candidate, blob)
                target_path = os.path.abspath(candidate)
                written_by_sha[sha] = target_path
            except Exception as e:
                logger.warning("Failed to restore .scfg full-text %s (%s): %s", doi, filename, e)
                stats["failed"] += 1
                continue

        ok = fulltext_store.register_imported_link(
            doi,
            target_path,
            title=str(entry.get("title") or ""),
            sha256=sha,
            linked_at=str(entry.get("linked_at") or ""),
            overwrite_existing=True,
        )
        if ok:
            stats["restored"] += 1
        else:
            stats["skipped_existing"] += 1

    return stats


def read_config_archive(
    path: str,
    *,
    password: str | None = None,
    progress_cb=None,
    is_cancelled=None,
) -> dict:
    """读取配置备份（自动识别新版 ``.scfg`` 与历史 ``.json``），并还原关联文章。"""
    import zipfile

    if callable(progress_cb):
        progress_cb(15, "Reading configuration archive...")

    try:
        with open(path, "rb") as fh:
            head = fh.read(4)
    except OSError as e:
        return {"success": False, "msg": f"Failed to read file: {e}"}

    if head == _ZIP_MAGIC:
        try:
            with zipfile.ZipFile(path, mode="r") as zf:
                if "manifest.json" not in zf.namelist():
                    return {"success": False, "msg": "Invalid configuration archive: missing manifest."}
                manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
                if manifest.get("format") != CONFIG_ARCHIVE_FORMAT:
                    return {"success": False, "msg": "Unsupported configuration archive format."}

                mode = str(manifest.get("mode") or "plain")
                aes_key: bytes | None = None
                if mode == "encrypted":
                    if not password:
                        return {"success": False, "msg": "This file is encrypted. Password required."}
                    if callable(progress_cb):
                        progress_cb(35, "Decrypting secure configuration...")
                    try:
                        salt = base64.b64decode(manifest["salt"])
                        aes_key = _derive_aes256_key(str(password), salt)
                        enc_cfg = zf.read("config.enc")
                        comp_cfg = _aesgcm_decrypt(aes_key, enc_cfg, b"config.enc")
                        raw_cfg = decompress_limited(comp_cfg, max_bytes=_CONFIG_JSON_MAX_BYTES)
                        data_dict = json.loads(raw_cfg.decode("utf-8"))
                    except Exception as e:
                        logger.error("Failed to decrypt .scfg archive: %s", e)
                        return {"success": False, "msg": "Decryption failed. Wrong password or corrupted file."}
                else:
                    if callable(progress_cb):
                        progress_cb(35, "Extracting configuration...")
                    info = zf.getinfo("config.json")
                    if info.file_size > _CONFIG_JSON_MAX_BYTES:
                        return {"success": False, "msg": "Configuration payload exceeds safety limit."}
                    data_dict = json.loads(zf.read("config.json").decode("utf-8"))

                if not isinstance(data_dict, dict):
                    return {"success": False, "msg": "Invalid configuration structure."}

                ft_stats = None
                ft_manifest = data_dict.pop("fulltext_manifest", None)
                if isinstance(ft_manifest, list) and ft_manifest:
                    ft_stats = _restore_scfg_fulltext(
                        zf,
                        ft_manifest,
                        aes_key=aes_key,
                        progress_cb=progress_cb,
                        is_cancelled=is_cancelled,
                    )

                if callable(progress_cb):
                    progress_cb(100, "Verification complete")
                return {
                    "success": True,
                    "data": data_dict,
                    "mode": mode,
                    "container": "scfg",
                    "fulltext_restore_stats": ft_stats,
                }
        except InterruptedError:
            raise
        except Exception as e:
            logger.error("Failed to read .scfg archive: %s", e)
            return {"success": False, "msg": f"Failed to read archive: {e}"}

    # 兼容历史 JSON 格式（明文 / 旧版 Fernet 加密 JSON，均支持内嵌 fulltext_articles 后台还原）
    from src.core.encryption_service import SystemEncryptionService

    try:
        with open(path, "r", encoding="utf-8") as fh:
            bundle = json.load(fh)
    except Exception as e:
        return {"success": False, "msg": f"Failed to read file: {e}"}

    service = SystemEncryptionService()
    is_encrypted = isinstance(bundle, dict) and "payload" in bundle and "salt" in bundle
    mode = "plain"
    if is_encrypted:
        if not password:
            return {"success": False, "msg": "This file is encrypted. Password required."}
        if callable(progress_cb):
            progress_cb(45, "Decrypting legacy JSON payload...")
        try:
            encrypted_data = base64.b64decode(bundle["payload"])
            salt = base64.b64decode(bundle["salt"])
            decrypted_str = service.import_data(encrypted_data, password, salt)
            data_dict = json.loads(decrypted_str)
            mode = "encrypted"
        except Exception as e:
            logger.error("Legacy JSON decryption failed: %s", e)
            return {"success": False, "msg": "Decryption failed. Wrong password or corrupted file."}
    else:
        if callable(progress_cb):
            progress_cb(45, "Validating legacy JSON structure...")
        if isinstance(bundle, dict) and "data" in bundle and isinstance(bundle["data"], dict):
            data_dict = bundle["data"]
        elif isinstance(bundle, dict) and "settings" in bundle:
            data_dict = bundle
        else:
            return {"success": False, "msg": "Invalid configuration file structure."}

    if not isinstance(data_dict, dict):
        return {"success": False, "msg": "Invalid configuration file structure."}

    ft_stats = None
    legacy_ft = data_dict.pop("fulltext_articles", None)
    if isinstance(legacy_ft, dict) and legacy_ft.get("links"):
        if callable(progress_cb):
            progress_cb(70, "Restoring linked full-text papers...")
        ft_stats = restore_fulltext_articles(legacy_ft)

    if callable(progress_cb):
        progress_cb(100, "Verification complete")
    return {
        "success": True,
        "data": data_dict,
        "mode": mode,
        "container": "json",
        "fulltext_restore_stats": ft_stats,
    }


def build_bundle(config, llm_configs: list, *, include_fulltext: bool = False) -> dict:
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
    if include_fulltext:
        ft = export_fulltext_articles()
        if ft.get("links"):
            bundle["fulltext_articles"] = ft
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
