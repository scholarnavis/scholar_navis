"""WebDAV 备份源：协议客户端、远端清单与恢复暂存位置。

职责边界：

* 这里只做 WebDAV 协议本身（PROPFIND / MKCOL / PUT / GET）与远端文件命名，
  不含配置束的构造与加解密。那两件事分别由 :mod:`src.core.config_bundle` 与
  :class:`src.task.config_task.ExportConfigTask` 负责，因此"导出到本地"与
  "上传到 WebDAV"产出的 byte 完全一致，恢复时也走同一条导入链路。
* 密码只在内存里使用，由 :mod:`src.core.secrets_store` 托管在
  ``config/secrets.json``；本模块不落盘、不写日志、不回显。

TLS：默认校验证书。备份源允许显式勾选"接受自签名证书"（家用 NAS 常见），
该选择随凭据一起由用户确认，降级只影响本客户端的 ``verify`` 参数。
"""

from __future__ import annotations

import logging
import os
import re
import time
import xml.etree.ElementTree as ET
from typing import Any, Dict, List, Optional
from urllib.parse import quote, unquote

import requests

from src.core.network_worker import apply_proxy_to_session
from src.core.version import __version__

logger = logging.getLogger("Core.WebDAV")

#: 远端备份文件名前缀。列表只认这个前缀，避免把目录里其它文件当成备份。
BACKUP_PREFIX = "scholar_navis_backup_"

#: 新版备份文件扩展名（压缩配置容器 .scfg）
BACKUP_SUFFIX = ".scfg"
#: 远端清单识别的全部合法扩展名（兼容历史 .json 备份，确保旧备份仍可恢复）
SUPPORTED_BACKUP_SUFFIXES = (".scfg", ".json")

#: (连接, 读取) 超时。普通 PROPFIND / MKCOL 等元数据请求用这个值。
_TIMEOUT = (15.0, 120.0)
#: 大文件上传/下载超时：urllib3 在写请求体阶段沿用第一个超时值，
#: 配合 256 KB 分块流式上传避免单次 socket write 撞 10s 超时。
_TRANSFER_TIMEOUT = (60.0, 600.0)
_UPLOAD_CHUNK_BYTES = 256 * 1024

_DAV_NS = "{DAV:}"

_PROPFIND_FILE_BODY = (
    '<?xml version="1.0" encoding="utf-8"?>'
    '<d:propfind xmlns:d="DAV:"><d:prop>'
    "<d:displayname/><d:getcontentlength/><d:getlastmodified/><d:resourcetype/>"
    "</d:prop></d:propfind>"
)


class WebDAVError(RuntimeError):
    """WebDAV 操作的失败原因（消息直接面向用户，不含凭据）。"""


def normalize_server_url(url: str) -> str:
    """补全协议头并去掉尾部斜杠；空值直接拒绝。"""
    text = str(url or "").strip()
    if not text:
        raise WebDAVError("Backup source URL is empty.")
    if not text.lower().startswith(("http://", "https://")):
        text = "https://" + text
    return text.rstrip("/")


def _remote_segments(profile: Dict[str, Any]) -> List[str]:
    """远端目录按段拆分（忽略空段与多余斜杠）。"""
    raw = str((profile or {}).get("remote_dir") or "").split("/")
    return [seg.strip() for seg in raw if seg.strip()]


def _dir_url(profile: Dict[str, Any]) -> str:
    """远端目录 URL，带尾斜杠（部分服务端把集合当成必须以 / 结尾的资源）。"""
    url = normalize_server_url((profile or {}).get("url"))
    for seg in _remote_segments(profile):
        url += "/" + quote(seg, safe="")
    return url + "/"


def _file_url(profile: Dict[str, Any], name: str) -> str:
    return _dir_url(profile) + quote(str(name), safe="")


_VERSION_FILENAME_SAFE_RE = re.compile(r"[^A-Za-z0-9._-]+")
_BACKUP_VERSION_RE = re.compile(
    r"^" + re.escape(BACKUP_PREFIX) + r"\d{8}-\d{6}_v(?P<version>[A-Za-z0-9][A-Za-z0-9._-]*)$"
)


def _sanitize_version_for_filename(version: Optional[str]) -> str:
    """将版本号规范为可安全嵌入文件名的片段（去掉前导 v/V 与非法字符）。"""
    text = str(version or "").strip()
    if text.lower().startswith("v"):
        text = text[1:].strip()
    cleaned = _VERSION_FILENAME_SAFE_RE.sub("-", text).strip(".-_")
    return cleaned


def backup_file_name(now: Optional[float] = None, version: Optional[str] = None) -> str:
    """按时间戳与当前应用版本号生成备份文件名；同一秒内重复上传则后写覆盖前写。"""
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(now))
    ver = _sanitize_version_for_filename(__version__ if version is None else version)
    if ver:
        return f"{BACKUP_PREFIX}{stamp}_v{ver}{BACKUP_SUFFIX}"
    return f"{BACKUP_PREFIX}{stamp}{BACKUP_SUFFIX}"


def parse_backup_version(name: str) -> str:
    """从备份文件名解析应用版本号；历史未带版本号的备份返回空串。"""
    text = str(name or "").strip()
    if not is_backup_name(text):
        return ""
    stem = text
    low = text.lower()
    for suf in SUPPORTED_BACKUP_SUFFIXES:
        if low.endswith(suf):
            stem = text[: -len(suf)]
            break
    match = _BACKUP_VERSION_RE.match(stem)
    return match.group("version") if match else ""


def is_backup_name(name: str) -> bool:
    """是否为本程序产生的备份文件名（下载前的第一道校验，兼容 .scfg 与历史 .json）。"""
    text = str(name or "")
    low = text.lower()
    return (text.startswith(BACKUP_PREFIX)
            and any(low.endswith(suf) for suf in SUPPORTED_BACKUP_SUFFIXES)
            and "/" not in text and "\\" not in text)


#: 恢复暂存文件的权限。暂存的是完整配置束，未设口令的备份在盘上是明文，
#: 因此与 ``secrets.json`` 同口径只允许属主读写。
RESTORE_STAGING_MODE = 0o600


def restore_staging_path() -> str:
    """恢复时的本地暂存文件。

    固定文件名而非随机名：恢复失败重试（例如密码输错）要能复用同一个文件，
    也不会在缓存目录里堆出多份配置束。位于 ``cache/`` 下，可被附件缓存清扫
    逻辑按过期时间一并回收；写入方须按 :data:`RESTORE_STAGING_MODE` 落盘。
    """
    from src.core.attachment_parser import cache_root

    return os.path.join(cache_root(), "backup_restore", f"restore_last{BACKUP_SUFFIX}")


class _ProgressFileWrapper:
    """带长度声明与进度/取消钩子的只读文件包装器。

    提供 ``read()`` 与 ``__len__()`` 让 ``requests`` / ``urllib3`` 以标准定长
    ``Content-Length`` 流式分块发送（避免生成器触发 ``Transfer-Encoding: chunked``
    导致部分 WebDAV 服务端拒收，同时避免整块 ``sendall`` 撞单次写超时）。
    """

    def __init__(self, fh, total: int, progress_cb=None, is_cancelled=None):
        self._fh = fh
        self._total = int(total)
        self._sent = 0
        self._progress_cb = progress_cb
        self._is_cancelled = is_cancelled

    def __len__(self) -> int:
        return self._total

    def read(self, size: int = -1) -> bytes:
        if callable(self._is_cancelled) and self._is_cancelled():
            raise InterruptedError("Backup upload cancelled by user.")
        read_size = _UPLOAD_CHUNK_BYTES if (size is None or size < 0) else min(size, _UPLOAD_CHUNK_BYTES)
        chunk = self._fh.read(read_size)
        if chunk:
            self._sent += len(chunk)
            if callable(self._progress_cb):
                self._progress_cb(self._sent, self._total)
        return chunk


class WebDAVClient:
    """单个备份源的 WebDAV 客户端（上下文管理，退出时关闭会话）。"""

    def __init__(self, profile: Dict[str, Any]):
        self.profile = dict(profile or {})
        self._base = normalize_server_url(self.profile.get("url"))
        self._username = str(self.profile.get("username") or "")
        self._password = str(self.profile.get("password") or "")
        self._verify = bool(self.profile.get("verify_ssl", True))
        self._session: Optional[requests.Session] = None
        if not self._verify:
            logger.warning(
                "WebDAV source '%s' is configured to trust self-signed certificates",
                self.profile.get("name") or self._base)

    # ---------- 生命周期 ----------
    def __enter__(self) -> "WebDAVClient":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def close(self) -> None:
        session, self._session = self._session, None
        if session is not None:
            try:
                session.close()
            except Exception as e:      # noqa: BLE001 - 关闭失败不影响已得到的结果
                logger.debug("Closing WebDAV session failed: %s", e)

    # ---------- 请求 ----------
    def _open_session(self) -> requests.Session:
        if self._session is not None:
            return self._session
        # 用标准 requests 而非浏览器伪装会话：WebDAV 不靠 TLS 指纹，伪装头也只会
        # 让服务端日志难以排查。代理仍然走唯一实现 apply_proxy_to_session。
        session = requests.Session()
        apply_proxy_to_session(session, self._base)
        self._session = session
        return session

    def _request(self, method: str, url: str, timeout=None, **kwargs):
        session = self._open_session()
        auth = (self._username, self._password) if self._username else None
        try:
            return session.request(method, url, auth=auth, verify=self._verify,
                                   timeout=timeout if timeout is not None else _TIMEOUT,
                                   **kwargs)
        except requests.RequestException as e:
            raise WebDAVError(f"Network error while {method} {url}: {e}") from e

    @staticmethod
    def _check(response, action: str) -> None:
        status = int(response.status_code)
        if 200 <= status < 300:
            return
        if status in (401, 403):
            raise WebDAVError(
                f"{action} was rejected by the server ({status}): "
                "check the username and password, and that the account may write here.")
        if status == 404:
            raise WebDAVError(f"{action} failed: remote path not found (404).")
        if status == 405:
            raise WebDAVError(f"{action} failed: method not allowed (405) for this path.")
        if status == 507:
            raise WebDAVError(f"{action} failed: the server reports no free space (507).")
        detail = ""
        try:
            detail = (response.text or "").strip().replace("\n", " ")[:200]
        except Exception:               # noqa: BLE001 - 仅用于补充说明
            detail = ""
        raise WebDAVError(f"{action} failed with HTTP {status}" + (f": {detail}" if detail else "."))

    # ---------- 目录与清单 ----------
    def ensure_dir(self) -> None:
        """逐段创建远端目录；已存在时静默通过。"""
        url = self._base
        for seg in _remote_segments(self.profile):
            url += "/" + quote(seg, safe="")
            response = self._request("PROPFIND", url + "/", data=_PROPFIND_FILE_BODY.encode("utf-8"),
                                     headers={"Depth": "0",
                                              "Content-Type": "application/xml; charset=utf-8"})
            if response.status_code in (200, 207):
                continue
            if response.status_code != 404:
                self._check(response, f"Checking remote folder '{url}'")
            created = self._request("MKCOL", url + "/")
            # 405 = 该集合已存在（部分服务端对 MKCOL 的既有目录返回 405 而非 409）
            if created.status_code not in (200, 201, 204, 405):
                self._check(created, f"Creating remote folder '{url}'")
        logger.info("WebDAV folder ready: %s", _dir_url(self.profile))

    def list_backups(self) -> List[Dict[str, Any]]:
        """列出远端目录下的备份文件，按文件名倒序（时间戳前缀即时间顺序）。"""
        response = self._request(
            "PROPFIND", _dir_url(self.profile),
            data=_PROPFIND_FILE_BODY.encode("utf-8"),
            headers={"Depth": "1", "Content-Type": "application/xml; charset=utf-8"})
        self._check(response, "Listing remote backups")

        files: List[Dict[str, Any]] = []
        for entry in _parse_propfind(response.content):
            name = entry.get("name") or ""
            if entry.get("is_dir") or not is_backup_name(name):
                continue
            files.append({
                "name": name,
                "version": parse_backup_version(name),
                "size": int(entry.get("size") or 0),
                "modified": str(entry.get("modified") or ""),
            })
        files.sort(key=lambda item: item["name"], reverse=True)
        return files

    # ---------- 传输 ----------
    def upload_bytes(self, name: str, data: bytes) -> None:
        if not is_backup_name(name):
            raise WebDAVError(f"Refusing to upload a file outside the backup name pattern: {name}")
        import io

        content_type = (
            "application/json; charset=utf-8"
            if str(name).lower().endswith(".json")
            else "application/octet-stream"
        )
        wrapper = _ProgressFileWrapper(io.BytesIO(data), len(data))
        response = self._request(
            "PUT",
            _file_url(self.profile, name),
            timeout=_TRANSFER_TIMEOUT,
            data=wrapper,
            headers={"Content-Type": content_type},
        )
        self._check(response, f"Uploading '{name}'")

    def upload_file(
        self,
        name: str,
        file_path: str,
        *,
        progress_cb=None,
        is_cancelled=None,
    ) -> None:
        """以定长 Content-Length 流式分块上传本地备份文件，避免大文件写超时与内存峰值。"""
        if not is_backup_name(name):
            raise WebDAVError(f"Refusing to upload a file outside the backup name pattern: {name}")
        total = os.path.getsize(file_path)
        if total <= 0:
            raise WebDAVError("Generated configuration archive is empty (0 bytes).")
        content_type = (
            "application/json; charset=utf-8"
            if str(name).lower().endswith(".json")
            else "application/octet-stream"
        )
        with open(file_path, "rb") as fh:
            wrapper = _ProgressFileWrapper(
                fh, total, progress_cb=progress_cb, is_cancelled=is_cancelled
            )
            response = self._request(
                "PUT",
                _file_url(self.profile, name),
                timeout=_TRANSFER_TIMEOUT,
                data=wrapper,
                headers={"Content-Type": content_type},
            )
        self._check(response, f"Uploading '{name}'")

    def download_bytes(self, name: str) -> bytes:
        if not is_backup_name(name):
            raise WebDAVError(f"Refusing to download a file outside the backup name pattern: {name}")
        response = self._request("GET", _file_url(self.profile, name), timeout=_TRANSFER_TIMEOUT)
        self._check(response, f"Downloading '{name}'")
        return response.content

    def test_connection(self) -> Dict[str, Any]:
        """连通性自检：建目录 + 列清单，返回远端目录与备份数量。"""
        self.ensure_dir()
        files = self.list_backups()
        return {"remote_dir": _dir_url(self.profile), "count": len(files)}


def _parse_propfind(xml_bytes: bytes) -> List[Dict[str, Any]]:
    """解析 PROPFIND 的 207 响应。

    用标准库 :mod:`xml.etree.ElementTree`：它不解析外部实体，配置里也不该出现
    DTD，因此这里不存在 XXE 路径。解析失败按"清单为空"处理并记录，而不是让
    整个设置页报错。
    """
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError as e:
        logger.warning("Cannot parse the WebDAV PROPFIND response: %s", e)
        return []

    entries: List[Dict[str, Any]] = []
    for node in root.findall(f"{_DAV_NS}response"):
        href = (node.findtext(f"{_DAV_NS}href") or "").strip()
        if not href:
            continue
        prop = node.find(f"{_DAV_NS}propstat/{_DAV_NS}prop")
        if prop is None:
            continue
        is_dir = prop.find(f"{_DAV_NS}resourcetype/{_DAV_NS}collection") is not None
        size_text = (prop.findtext(f"{_DAV_NS}getcontentlength") or "").strip()
        entries.append({
            "name": unquote(href.rstrip("/").rsplit("/", 1)[-1]),
            "is_dir": is_dir,
            "size": int(size_text) if size_text.isdigit() else 0,
            "modified": (prop.findtext(f"{_DAV_NS}getlastmodified") or "").strip(),
        })
    return entries
