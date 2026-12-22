import copy
import json
import os
import sys
import time
import shutil
import logging
import threading
import tempfile
from cryptography.fernet import InvalidToken

from src.core import BASE_DIR, safe_io, secrets_store
from src.core.encryption_service import SystemEncryptionService

# 当前配置导出版本号，用于未来兼容性检查
CONFIG_VERSION = "1.0"


class ConfigCorruptError(RuntimeError):
    """配置文件存在但无法解析；原文件已被移走保留，内存侧应退回默认值。

    与"文件不存在"必须区分：不存在是正常首启，可以安全地写入默认值；
    损坏则意味着用户已有数据，绝不能就地覆盖。
    """


class ConfigManager:
    _instance = None
    _lock = threading.RLock()
    # 由 load_settings/load_mcp_servers/load_webdav_sources 填充，此处仅作类型声明
    user_settings: dict
    mcp_servers: dict
    webdav_sources: list

    def __new__(cls):
        with cls._lock:
            if cls._instance is None:
                cls._instance = super(ConfigManager, cls).__new__(cls)
                cls._instance._initialized = False
        return cls._instance

    def __init__(self):
        # 首次构造可能被多个线程同时触发（GUI 线程与 API server 线程），
        # 迁移与加载必须整体串行，否则会跑两遍并互相覆盖落盘结果。
        with self._lock:
            if self._initialized:
                return
            self._initialize()

    def _initialize(self):
        self.logger = logging.getLogger("ConfigManager")


        self.BASE_DIR = BASE_DIR
        self.CONFIG_DIR = os.path.join(BASE_DIR, "config")
        self.SETTINGS_PATH = os.path.join(self.CONFIG_DIR, "settings.json")
        self.MCP_SERVERS_PATH = os.path.join(self.CONFIG_DIR, "mcp_servers.json")
        self.LLM_CONFIG_PATH = os.path.join(self.CONFIG_DIR, "llm_config.json")
        self.EXTERNAL_MODELS_PATH = os.path.join(self.CONFIG_DIR, "external_models.json")
        self.WEBDAV_SOURCES_PATH = os.path.join(self.CONFIG_DIR, "webdav_sources.json")

        # 确保配置目录存在
        os.makedirs(self.CONFIG_DIR, exist_ok=True)

        # 2. LEGACY-CIPHERTEXT：解密套件只为"读历史密文"与"口令型导出"存在。
        #    配置本体一律明文，因此 keyring 不可用不再阻断启动。
        self.encryption_service = SystemEncryptionService(service_name="ScholarNavis")
        try:
            self.encryption_service._get_master_key()
        except Exception as e:
            self.logger.warning(
                f"Master key unavailable; legacy ciphertexts stay unreadable: {e}")

        # 3. LEGACY-CIPHERTEXT：一次性迁移，旧机器绑定密文 → 明文配置 + secrets.json
        self._migrate_legacy_encrypted_config()

        # 4. 加载核心配置
        self.load_settings()
        self.load_mcp_servers()
        self.load_webdav_sources()
        # 5. LEGACY-CIPHERTEXT：外部技能源码 .enc 密文 → .py 明文
        self._migrate_legacy_skill_files()

        self._initialized = True

    # ------------------------------------------------------------------ #
    #  密钥文件 secrets.json（分级存储的读写入口）
    # ------------------------------------------------------------------ #
    def _secrets(self) -> dict:
        """当前 ``secrets.json`` 内容（进程内缓存，写入后同步更新）。"""
        cache = getattr(self, "_secrets_cache", None)
        if cache is None:
            cache = secrets_store.load(self.CONFIG_DIR)
            self._secrets_cache = cache
        return cache

    def _replace_secret_section(self, section: str, values: dict):
        """用本次的完整密钥视图替换 ``secrets.json`` 中的对应分区。

        四个调用方（settings / llm / mcp / webdav）传入的都是全量快照，因此必须替换而非
        增量合并：旧实现跳过空值做增量合并，导致被清空的 ``api_key`` 永远删不掉，
        泄露的 token 无法吊销，界面显示为空但请求仍带着旧密钥。

        写失败向上抛：静默吞掉会表现为"保存成功，重启后密钥消失"。
        """
        with self._lock:
            bundle = copy.deepcopy(self._secrets())
            bundle[section] = copy.deepcopy(values or {})
            if not secrets_store.save(self.CONFIG_DIR, bundle):
                raise OSError(
                    f"无法写入密钥文件 {secrets_store.secrets_path(self.CONFIG_DIR)}")
            self._secrets_cache = bundle

    # ------------------------------------------------------------------ #
    #  LEGACY-CIPHERTEXT 兼容层：读旧密文配置并迁移为明文
    #  （_read_legacy_encrypted_json / _backup_file / _migrate_legacy_encrypted_config /
    #   _migrate_legacy_skill_files 四者只服务于历史数据，最早 v2.2 删除；
    #   见 src/core/encryption_service.py 模块顶部的删除计划）
    # ------------------------------------------------------------------ #
    def _read_legacy_encrypted_json(self, path: str):
        """旧机器绑定密文 → dict；已是明文 JSON 或解不开时返回 ``None``。"""
        if not os.path.exists(path):
            return None
        try:
            with open(path, "r", encoding="utf-8") as f:
                json.load(f)
            return None                     # 合法 JSON：本来就是明文，无需迁移
        except (OSError, ValueError):
            pass
        try:
            with open(path, "rb") as f:
                blob = f.read()
            plain, used_legacy = self.encryption_service.decrypt_with_mode(blob)
            return json.loads(plain)
        except Exception as e:
            self.logger.warning(f"Legacy ciphertext '{path}' cannot be decrypted: {e}")
            return None

    def _backup_file(self, path: str, backup_dir: str) -> bool:
        """迁移前把原文件备份一份；备份失败返回 False（调用方据此放弃迁移该文件）。"""
        try:
            os.makedirs(backup_dir, exist_ok=True)
            shutil.copy2(path, os.path.join(backup_dir, os.path.basename(path)))
            return True
        except OSError as e:
            self.logger.error(f"Backup of '{path}' failed, keeping it as is: {e}")
            return False

    def _migrate_legacy_encrypted_config(self):
        """一次性迁移：旧 Fernet 密文配置 → 明文配置 + ``secrets.json``。

        判定依据是"文件不是合法 JSON"：明文一定可解析，Fernet 密文不是 UTF-8 JSON。
        迁移前把原文件整体备份到 ``config/backup_<ts>/``；备份失败或解密失败的文件
        保持原样（旧版代码仍能读），绝不半途改写。
        """
        targets = (
            (self.SETTINGS_PATH, "settings"),
            (self.LLM_CONFIG_PATH, "llm"),
            (self.MCP_SERVERS_PATH, "mcp"),
        )
        legacy = {path: self._read_legacy_encrypted_json(path) for path, _ in targets}
        if not any(data is not None for data in legacy.values()):
            return

        backup_dir = os.path.join(self.CONFIG_DIR, f"backup_{time.strftime('%Y%m%d_%H%M%S')}")
        bundle = secrets_store.load(self.CONFIG_DIR)
        prepared = []
        for path, kind in targets:
            data = legacy[path]
            if data is None or not self._backup_file(path, backup_dir):
                continue
            if kind == "settings":
                public, secret = secrets_store.split_settings(data)
                bundle["settings"] = secret
            elif kind == "llm":
                public, secret = secrets_store.split_llm(data)
                bundle["llm"] = secret
            else:
                public, secret = secrets_store.split_mcp(data)
                bundle["mcp"] = secret
            prepared.append((path, public))

        if not prepared:
            return

        # 先落密钥、再落明文配置。反过来则存在一个崩溃窗口：明文里密钥已被剔除、
        # secrets.json 却还没写，用户的 API key 会在备份之外凭空消失。
        if not secrets_store.save(self.CONFIG_DIR, bundle):
            self.logger.error(
                "Cannot write secrets.json; legacy config migration aborted, "
                "originals left untouched")
            return
        self._secrets_cache = bundle

        migrated = []
        for path, public in prepared:
            try:
                self.save_json(path, public)
            except Exception as e:
                self.logger.error(f"Failed to write plaintext '{path}': {e}")
                continue
            migrated.append(os.path.basename(path))

        if migrated:
            self.logger.info(
                f"Migrated legacy encrypted config to plaintext: {', '.join(migrated)}; "
                f"originals backed up to '{backup_dir}'")

    # LEGACY-CIPHERTEXT：技能源码密文迁移，随兼容层一起删除（见 _read_legacy_encrypted_json 上方）
    def _migrate_legacy_skill_files(self):
        """外部技能源码 ``.enc`` 密文 → 同目录 ``.py`` 明文（旧文件保留不动）。

        技能代码常内嵌用户自己的 token，故按 0o600 落盘。迁移失败即保持原状：
        ``skill_manager`` 仍能读旧密文，不影响使用。
        """
        skills = (self.mcp_servers or {}).get("external_skills") or {}
        changed = False
        for name, cfg in skills.items():
            if not isinstance(cfg, dict):
                continue
            old_path = str(cfg.get("command") or "")
            if not old_path.endswith(".enc") or not os.path.exists(old_path):
                continue
            new_path = os.path.splitext(old_path)[0] + ".py"
            try:
                with open(old_path, "rb") as f:
                    code = self.encryption_service.decrypt(f.read())
                fd, tmp_path = tempfile.mkstemp(
                    dir=os.path.dirname(new_path) or ".", prefix=".skill_", text=False)
                os.close(fd)
                with open(tmp_path, "w", encoding="utf-8") as f:
                    f.write(code)
                os.chmod(tmp_path, 0o600)
                os.replace(tmp_path, new_path)
            except Exception as e:
                self.logger.warning(f"Skill '{name}' stays encrypted ('{old_path}'): {e}")
                continue
            cfg["command"] = new_path
            changed = True
            self.logger.info(f"Skill '{name}' source migrated to plaintext: {new_path}")
        if changed:
            self.save_mcp_servers()

    def save_json(self, path, data):
        """原子性写入明文 JSON 配置。

        配置本体一律明文：托管密钥的 ``config/.secret_fallback.key`` 就在同目录、同为
        0o600，能读密文者必能读密钥，加密只带来"换机即不可读"的代价。敏感字段的隔离
        由 :mod:`src.core.secrets_store` 负责（单独落 ``secrets.json``）。

        实现统一在 :mod:`src.core.safe_io`（临时文件 → fsync → 原子替换，
        并对 Windows 上文件被占用做退避重试），避免各模块各自实现一套。
        """
        with self._lock:
            try:
                safe_io.atomic_write_json(path, data)
            except (OSError, TypeError, ValueError) as e:
                self.logger.error(f"Failed to save config at {path}: {e}")
                raise

    def load_json(self, path, raise_on_corrupt: bool = False):
        """读取明文 JSON 配置；若是历史机器绑定密文，解密一次并就地改写为明文。

        三种结果必须区分开：文件不存在返回 ``None``；正常解析返回内容；内容损坏
        则先把原文件隔离保留，再按 ``raise_on_corrupt`` 决定抛
        :class:`ConfigCorruptError` 还是返回 ``None``。

        为什么不能一律返回 ``None``：调用方把 ``None`` 当成"首次启动"并立刻写入
        默认配置，于是手改多一个逗号就会让整份用户设置被默认值覆盖。

        解密回退只服务于**读旧数据**（旧版把 ``settings.json`` 等整体加密过），
        改造后不再有任何写入侧产生密文，因此这里只读不写密文。
        """
        if not os.path.exists(path):
            return None
        with self._lock:
            try:
                with open(path, 'r', encoding='utf-8') as f:
                    return json.load(f)
            except (OSError, ValueError) as e:
                # LEGACY-CIPHERTEXT：只读旧密文并就地改写为明文，见本类 _read_legacy_encrypted_json 上方的删除计划
                self.logger.warning(
                    f"'{path}' is not plain JSON, trying legacy decryption: {e}")
                try:
                    with open(path, 'rb') as f:
                        plain_data = json.loads(self.encryption_service.decrypt(f.read()))
                    self.save_json(path, plain_data)
                    self.logger.info(f"Migrated legacy encrypted config to plaintext: {path}")
                    return plain_data
                except (OSError, ValueError, InvalidToken, RuntimeError) as legacy_err:
                    backup = safe_io.quarantine_corrupt(path)
                    self.logger.error(
                        f"Cannot read '{path}' as plain JSON or legacy ciphertext: {legacy_err}"
                        + (f"; original preserved at '{backup}'" if backup else ""))
                    if raise_on_corrupt:
                        raise ConfigCorruptError(path) from legacy_err
                    return None


    def load_settings(self):
        default_settings = {
            # system = 跟随操作系统 / 环境变量的代理设置（默认）；off = 强制直连；
            # custom = 使用下方 proxy_url。判定只在 network_worker.proxy_mode() 一处。
            "proxy_mode": "system",
            "proxy_url": "",
            "journal_use_proxy": False,
            # 机构数据库代理开关：与界面同向（False = 直连）。
            # TAIR 等资源按机构出口 IP 授权，默认直连；主机列表留空表示使用
            # src/core/network_worker.DEFAULT_DIRECT_HOSTS。
            "institutional_use_proxy": False,
            "institutional_hosts": [],
            "hf_mirror": "",
            "hf_token": "",
            "theme": "auto",
            # 界面语言："auto" 跟随系统（既非简体中文也非英语时回退英文）；
            # 亦可显式设为 "en" / "zh_CN"。取值与解析规则见 src/core/i18n.py。
            "language": "auto",
            "log_level": "INFO",
            "is_first_run": True,
            "ncbi_email": "",
            "ncbi_api_key": "",
            "openalex_api_key": "",
            "s2_api_key": "",
            "s2_rate_limit": "1.0",
            "quick_trans_markdown": True,
            "trans_source_lang": "Auto Detect",
            "trans_target_lang": "English",
            "quick_trans_model_name": "",
            "quick_trans_llm_id": "",
            "chat_llm_id": "",
            "chat_model_name": "",
            "chat_trans_llm_id": "",
            "chat_trans_model_name": "",
            # 多模态（图片输入）回退模型：主流文本/对话模型已普遍支持图片输入，
            # 这里仅在主模型为纯文本时用于辅助识图。
            # 路由口径（识图回退 / 图像生成 / 视频生成共用）：
            # - *_llm_id == ""（跟随主模型服务商）：若 *_model_name 非空，则沿用当前主服务商并切到该模型；
            #   若 *_model_name 也为空，则完全跟随主模型。
            # - *_llm_id == pid（指定服务商）：具体模型名存在 *_model_name_<pid>（为空时回退该服务商的主模型）。
            "vision_llm_id": "",
            "vision_model_name": "",
            "image_gen_llm_id": "",
            "image_gen_model_name": "",
            "video_gen_llm_id": "",
            "video_gen_model_name": "",
            "chat_use_academic_agent": True,
            "chat_use_external_tools": False,
            "agent_deep_mode": False,
            "chat_ribbon_state": "Pinned",
            "chat_input_height": 0,
            # 用户可编辑的系统提示词。空串 = 使用 src.core.prompt_rules 里的出厂版本
            # （解析口径只在 resolve_system_prompt 一处，不要在调用方各写一份兜底）。
            "system_prompt": "",
            # Rerank 精排参数：top_k 为精排后进入上下文的文档数；min_score 为分数阈值（0 关闭）
            "api_server_host": "127.0.0.1",
            "api_server_port": 48600,
            "api_server_key": "",
            "api_server_auto_start": True,
            # R runtime path used by the visualization engine (empty = auto-detect)
            "r_path": "",
            # Python 3 interpreter path for the workspace analysis sandbox (empty = auto-detect / bundled fallback)
            "python_path": "",
            # Internal tools disabled by default in the academic agent
            # (edit this list to re-enable any of them).
            "deselected_academic_skills": [
                "search_web",
                "fetch_webpage_content",
                "fetch_wikipedia_summary",
                "search_gbif_occurrences",
                "search_chembl_target",
                "fetch_taxonomy_info",
            ],
        }

        # 明文读取；密钥单独存在 secrets.json，此处合回内存结构（读取方无需改动）
        try:
            current_settings = self.load_json(self.SETTINGS_PATH, raise_on_corrupt=True)
        except ConfigCorruptError:
            # 原件已隔离保留。本次以默认值运行但绝不回写：用户主动保存时才重建文件，
            # 这样即便默认值不对，也只是"这次没生效"，而不是把旧配置彻底抹掉。
            self.logger.error(
                "settings.json could not be parsed; original preserved, running with "
                "defaults without overwriting")
            self.user_settings = default_settings.copy()
            self.apply_env_vars()
            return

        if current_settings is not None:
            current_settings = secrets_store.merge_settings(
                current_settings, self._secrets().get("settings"))

        is_modified = False
        if current_settings is None:
            current_settings = default_settings.copy()
            is_modified = True
        else:
            for key, default_val in default_settings.items():
                if key not in current_settings:
                    current_settings[key] = default_val
                    is_modified = True

                # 数据清洗
            keys_to_purge = [
                "quick_trans_is_pinned",
            ]
            for k in keys_to_purge:
                if k in current_settings:
                    del current_settings[k]
                    is_modified = True

        self.user_settings = current_settings
        # 一次性迁移：旧版本的默认代理是"关闭（直连）"，现在默认"跟随系统代理"。
        # 只有从未迁移过、且仍是旧默认值的配置才升级；升级后写入标记，用户此后
        # 在设置页选的任何模式（含再次关闭）都不会再被改写。
        if not current_settings.get("proxy_mode_migrated"):
            if str(current_settings.get("proxy_mode") or "").strip().lower() in ("", "off"):
                current_settings["proxy_mode"] = "system"
                self.logger.info("Proxy mode migrated from 'off' to 'system' (new default).")
            current_settings["proxy_mode_migrated"] = True
            is_modified = True
        # 本地推理与知识库下线后，这些键不再有任何读取方：旧配置里残留的副本在加载时
        # 清掉，避免 user_settings 里长期躺着一批"改了也没用"的项。
        # 注意不要把 institutional_direct 放进这个列表：它的值要用于下面的取反迁移，
        # 在这里删掉就等于把用户的选择丢了。
        for dead_key in ("inference_device", "current_model_id", "rerank_model_id",
                         "rerank_top_k", "rerank_min_score", "rerank_auto_load"):
            if dead_key in current_settings:
                current_settings.pop(dead_key, None)
                is_modified = True
        # 机构数据库开关改成与界面同向（institutional_direct → institutional_use_proxy）。
        # 旧键的语义是"直连"，新键是"使用代理"，因此取反迁移；旧键随即删除，避免两个
        # 含义相反的键同时存在、后读到的那个说了算。
        if "institutional_direct" in current_settings:
            legacy_direct = bool(current_settings.pop("institutional_direct"))
            current_settings.setdefault("institutional_use_proxy", not legacy_direct)
            is_modified = True
            self.logger.info("Migrated 'institutional_direct' -> 'institutional_use_proxy' "
                             "(value %s).", current_settings.get("institutional_use_proxy"))
        if is_modified:
            self.save_settings()
        self.apply_env_vars()

    def save_settings(self):
        public, secret = secrets_store.split_settings(self.user_settings)
        self.save_json(self.SETTINGS_PATH, public)
        self._replace_secret_section("settings", secret)
        self.apply_env_vars()

    def effective_model_name(self, provider_cfg=None, provider_id: str = "",
                             model_key: str = "chat_model_name") -> str:
        """当前实际生效的主模型名（单一事实来源）。

        全局设置里某服务商选定的 ``model_name`` 即为该服务商的主模型（“选什么就是什么
        主模型”），对话页仅切换服务商，不再另行覆盖模型名。仅当 ``provider_cfg`` 中
        尚未配置 ``model_name`` 时，才回退到旧版本留下的
        ``settings[f"{model_key}_{provider_id}"]``。

        刻意**不**回退到 ``settings[model_key]``：那里属于"当前选中的那个 provider"，
        拿它去推断另一个 provider 的模型能力只会得到错误的窗口。
        """
        provider_cfg = provider_cfg or {}
        pid = str(provider_id or provider_cfg.get("id") or "").strip()
        candidates = [provider_cfg.get("model_name", "")]
        if pid:
            candidates.append(self.user_settings.get(f"{model_key}_{pid}", ""))
        for candidate in candidates:
            name = str(candidate or "").strip()
            if name:
                return name
        return ""

    def resolve_media_target(self, id_key: str, model_prefix: str, *,
                             main_config=None, main_model: str = "",
                             configs=None):
        """解析某媒体槽位（生图 / 生视频 / 识图回退）实际生效的 ``(provider_conf, model_name)``。

        作为设置页、对话页模型栏与运行时共用的单一事实源，支持全部四种组合：
        - 左「跟随主模型服务商」(``id_key=""``) + 右「跟随主模型」(``model=""``) → ``(None, "")``；
        - 左「跟随主模型服务商」(``id_key=""``) + 右选定独立模型 → ``(main_conf, model)``；
        - 左选定服务商 (``pid``) + 右选定独立模型 → ``(conf, model)``；
        - 左选定服务商 (``pid``) + 右「跟随主模型」(``""``) → 使用该服务商的主模型
          ``conf["model_name"]``（为空时再回退 ``main_model``）。

        若解析结果与当前主模型完全一致（同服务商且同模型名），返回 ``(None, "")``，
        表示完全跟随主模型、无需额外回退或切换模型。
        """
        settings = self.user_settings or {}
        all_configs = list(configs) if configs is not None else self.load_llm_configs()

        main_conf = main_config if isinstance(main_config, dict) and main_config else None
        if main_conf is None:
            active_pid = str(
                settings.get("chat_llm_id") or settings.get("active_llm_id") or ""
            ).strip()
            if active_pid:
                main_conf = next(
                    (c for c in all_configs if str(c.get("id") or "") == active_pid),
                    None,
                )
        main_pid = str((main_conf or {}).get("id") or "").strip()
        effective_main = str(
            main_model or (self.effective_model_name(main_conf) if main_conf else "")
        ).strip()

        pid = str(settings.get(id_key) or "").strip()
        if not pid:
            chosen = str(settings.get(model_prefix) or "").strip()
            if not chosen or main_conf is None:
                return None, ""
            if chosen == effective_main:
                return None, ""
            return main_conf, chosen

        conf = next((c for c in all_configs if str(c.get("id") or "") == pid), None)
        if conf is None:
            return None, ""

        chosen = str(settings.get(f"{model_prefix}_{pid}") or "").strip()
        if not chosen:
            chosen = str(conf.get("model_name") or effective_main or "").strip()
        if not chosen:
            return None, ""
        if pid == main_pid and chosen == effective_main:
            return None, ""
        return conf, chosen

    def load_llm_configs(self) -> list:
        default_config = [
            {"id": "openai", "name": "OpenAI", "base_url": "https://api.openai.com/v1", "model_name": "",
             "api_key": ""},
            {"id": "deepseek", "name": "DeepSeek", "base_url": "https://api.deepseek.com/v1", "model_name": "",
             "api_key": ""},
            {"id": "minimax", "name": "MiniMax", "base_url": "https://api.minimaxi.com/anthropic",
             "model_name": "MiniMax-M2.5", "api_key": "",
             "fetched_models": ["MiniMax-M2", "M2-her", "MiniMax-M2.1", "MiniMax-M2.1-lightning", "MiniMax-M2.5",
                                "MiniMax-M2.5-lightning", "MiniMax-M2.7"]},
            {"id": "gemini", "name": "Google Gemini",
             "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/", "model_name": "", "api_key": ""},
            {"id": "nvidia", "name": "Nvidia Build", "base_url": "https://integrate.api.nvidia.com/v1",
             "model_name": "", "api_key": ""},
            {"id": "qwen", "name": "Alibaba Qwen", "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
             "model_name": "", "api_key": ""},
            {"id": "mimo", "name": "Xiaomi MiMo", "base_url": "https://api.xiaomimimo.com/v1",
             "model_name": "mimo-v2-pro", "api_key": "",
             "fetched_models": ["mimo-v1", "mimo-v2", "mimo-v2-pro"]},
            {"id": "zhipu", "name": "Zhipu GLM", "base_url": "https://open.bigmodel.cn/api/paas/v4", "model_name": "",
             "api_key": ""},
            {"id": "siliconflow", "name": "SiliconFlow", "base_url": "https://api.siliconflow.cn/v1", "model_name": "",
             "api_key": ""},
            {"id": "lmstudio", "name": "LM Studio", "base_url": "http://localhost:1234/v1", "model_name": "",
             "api_key": "lm-studio"},
            {"id": "ollma", "name": "Ollma", "base_url": "http://localhost:11434/v1", "model_name": "",
             "api_key": "ollama"}
        ]

        # 明文读取；各 provider 的 api_key 从 secrets.json 按 id 合回
        try:
            data = self.load_json(self.LLM_CONFIG_PATH, raise_on_corrupt=True)
        except ConfigCorruptError:
            # 原件已隔离保留；不补默认表、不回写，避免把用户的 provider 列表抹掉
            self.logger.error(
                "llm_config.json could not be parsed; original preserved, using "
                "in-memory defaults only")
            return copy.deepcopy(default_config)

        if data is not None:
            data = secrets_store.merge_llm(data, self._secrets().get("llm"))

        if data is None:
            loaded_configs = []
        elif isinstance(data, list):
            loaded_configs = data
        else:
            self.logger.warning("llm_config.json format unexpected, resetting to empty list.")
            loaded_configs = []

        # 处理旧版本配置兼容性迁移 & 强制清除被 NO CLAUDE 策略禁止的 Anthropic/Claude 配置
        from src.core.claude_guard import (
            filter_claude_models,
            is_claude_model,
            is_claude_provider,
        )
        needs_resave = False
        try:
            cleaned_configs = []
            for cfg in loaded_configs:
                if not isinstance(cfg, dict):
                    continue
                if is_claude_provider(
                    provider_id=cfg.get("id", ""),
                    provider_name=cfg.get("name", ""),
                    base_url=cfg.get("base_url", ""),
                ):
                    needs_resave = True
                    continue
                cfg.pop("thinking_model_name", None)
                if is_claude_model(cfg.get("model_name", "")):
                    cfg["model_name"] = ""
                    needs_resave = True
                if isinstance(cfg.get("fetched_models"), list):
                    filtered_models = filter_claude_models(cfg["fetched_models"])
                    if len(filtered_models) != len(cfg["fetched_models"]):
                        cfg["fetched_models"] = filtered_models
                        needs_resave = True
                if "model_params_mode" in cfg and "models_config" not in cfg:
                    m_name = cfg.get("model_name", "default")
                    cfg["models_config"] = {
                        m_name: {
                            "mode": cfg.get("model_params_mode", "inherit"),
                            "params": cfg.get("model_params", [])
                        }
                    }
                cleaned_configs.append(cfg)
            loaded_configs = cleaned_configs
        except Exception as e:
            self.logger.error(f"Error migrating LLM configurations: {e}")

        # 检查并补全缺失的默认配置
        existing_ids = {c.get("id") for c in loaded_configs}
        missing_ids = []

        for i, dc in enumerate(default_config):
            if dc["id"] not in existing_ids:
                loaded_configs.insert(i, dc)
                missing_ids.append(dc["id"])
                needs_resave = True
            else:
                for cfg in loaded_configs:
                    if cfg.get("id") == dc["id"] and "fetched_models" in dc:
                        current_fetched = cfg.get("fetched_models", [])
                        added_any = False
                        for m in dc["fetched_models"]:
                            if m not in current_fetched:
                                current_fetched.append(m)
                                added_any = True
                        if added_any:
                            cfg["fetched_models"] = current_fetched
                            needs_resave = True
                        break

        if needs_resave:
            if missing_ids:
                self.logger.warning(
                    f"Required default LLM identifiers or models were missing: {missing_ids}. "
                    f"The system has automatically supplemented and persisted these records."
                )
            self.save_llm_configs(loaded_configs)

        return loaded_configs if loaded_configs else default_config

    def save_llm_configs(self, configs: list):
        public, secret = secrets_store.split_llm(configs)
        self.save_json(self.LLM_CONFIG_PATH, public)
        self._replace_secret_section("llm", secret)

    # ------------------------------------------------------------------ #
    #  WebDAV 备份源（明文配置 + secrets.json 托管密码）
    # ------------------------------------------------------------------ #
    def load_webdav_sources(self) -> list:
        """读取 WebDAV 备份源列表；密码从 ``secrets.json`` 按 id 合回。"""
        try:
            data = self.load_json(self.WEBDAV_SOURCES_PATH, raise_on_corrupt=True)
        except ConfigCorruptError:
            # 原件已隔离保留；不写默认值，避免把用户配置过的备份源清空
            self.logger.error(
                "webdav_sources.json could not be parsed; original preserved, "
                "starting with an empty source list")
            self.webdav_sources = []
            return self.webdav_sources

        if data is None:
            sources = []
        elif isinstance(data, list):
            sources = secrets_store.merge_webdav(data, self._secrets().get("webdav"))
        else:
            self.logger.warning(
                "webdav_sources.json format unexpected, resetting to empty list.")
            sources = []

        self.webdav_sources = sources
        return self.webdav_sources

    def save_webdav_sources(self, sources: list):
        """落盘备份源；密码只进 ``secrets.json``，明文文件里不留。"""
        public, secret = secrets_store.split_webdav(sources)
        self.save_json(self.WEBDAV_SOURCES_PATH, public)
        self._replace_secret_section("webdav", secret)

    def upsert_webdav_source(self, profile: dict) -> list:
        """新增或按 id 覆盖一个备份源，返回最新列表（已落盘）。"""
        entry = dict(profile or {})
        source_id = str(entry.get("id") or "").strip()
        if not source_id:
            source_id = f"webdav_{int(time.time() * 1000):x}"
            entry["id"] = source_id

        sources = [dict(item) for item in (getattr(self, "webdav_sources", None) or [])]
        for index, existing in enumerate(sources):
            if str(existing.get("id") or "") == source_id:
                sources[index] = entry
                break
        else:
            sources.append(entry)

        self.webdav_sources = sources
        self.save_webdav_sources(sources)
        return sources

    def remove_webdav_source(self, source_id: str) -> list:
        """删除一个备份源（连同其在 ``secrets.json`` 里的密码），返回最新列表。"""
        target = str(source_id or "")
        sources = [dict(item) for item in (getattr(self, "webdav_sources", None) or [])
                   if str(item.get("id") or "") != target]
        self.webdav_sources = sources
        self.save_webdav_sources(sources)
        return sources


    def apply_env_vars(self):

        models_dir = os.path.join(self.BASE_DIR, "models")
        os.makedirs(models_dir, exist_ok=True)
        os.environ["HF_HOME"] = models_dir
        os.environ["SENTENCE_TRANSFORMERS_HOME"] = models_dir

        mirror = self.user_settings.get("hf_mirror", "").strip()
        token = self.user_settings.get("hf_token", "").strip()

        if mirror:
            os.environ["HF_ENDPOINT"] = mirror
        if token:
            os.environ["HF_TOKEN"] = token
        else:
            os.environ.pop("HF_TOKEN", None)

        # 代理环境变量只由 network_worker 按 system / off / custom 三态统一写入。
        # 这里刻意不自己判断：配置加载发生在 network_worker 导入链上，延迟导入成功
        # 才写；失败说明它还没就绪，启动链稍后的 setup_global_network_env 会补上。
        try:
            from src.core.network_worker import apply_proxy_env, proxy_env_overrides
        except ImportError as e:
            self.logger.debug(f"Proxy env deferred to setup_global_network_env: {e}")
        else:
            # 必须把 user_settings 传进去：此刻正处在 ConfigManager 初始化链上，
            # 让对侧再构造一个 ConfigManager 会无限重入 __init__。
            apply_proxy_env(os.environ, proxy_env_overrides(self.user_settings))

        os.environ["NCBI_API_EMAIL"] = self.user_settings.get("ncbi_email", "")
        os.environ["NCBI_API_KEY"] = self.user_settings.get("ncbi_api_key", "")
        os.environ["OPENALEX_API_KEY"] = self.user_settings.get("openalex_api_key", "")
        os.environ["S2_API_KEY"] = self.user_settings.get("s2_api_key", "")


    def toggle_mcp_tag(self, tag: str, is_checked: bool):
        tags = self.mcp_servers.get("deselected_mcp_tags", [])
        if is_checked and tag in tags:
            tags.remove(tag)
        elif not is_checked and tag not in tags:
            tags.append(tag)
        else:
            return

        self.mcp_servers["deselected_mcp_tags"] = tags
        self.save_mcp_servers()


    def get_deselected_academic_skills(self) -> set:
        """Return the set of currently disabled internal academic tool names."""
        raw = self.user_settings.get("deselected_academic_skills", [])
        if not isinstance(raw, list):
            return set()
        return {str(s) for s in raw}


    def toggle_academic_skill(self, skill_name: str, enabled: bool):
        """Enable/disable an internal academic tool. enabled=True removes it from the disabled list."""
        deselected = self.user_settings.get("deselected_academic_skills", [])
        if not isinstance(deselected, list):
            deselected = []

        if enabled and skill_name in deselected:
            deselected.remove(skill_name)
        elif not enabled and skill_name not in deselected:
            deselected.append(skill_name)
        else:
            return

        self.user_settings["deselected_academic_skills"] = deselected
        self.save_settings()


    def get_r_path(self) -> str:
        """Return the user-configured R runtime path (empty when unset)."""
        raw = self.user_settings.get("r_path", "")
        return str(raw).strip() if raw else ""


    def set_r_path(self, path: str):
        """Persist the user-specified R runtime path."""
        self.user_settings["r_path"] = (path or "").strip()
        self.save_settings()

    def get_python_path(self) -> str:
        """Return the user-configured Python 3 interpreter path (empty when unset)."""
        raw = self.user_settings.get("python_path", "")
        return str(raw).strip() if raw else ""

    def set_python_path(self, path: str):
        """Persist the user-specified Python 3 interpreter path."""
        self.user_settings["python_path"] = (path or "").strip()
        self.save_settings()


    def save_external_models(self, data):
        self.save_json(self.EXTERNAL_MODELS_PATH, data)

    def load_external_models_data(self):
        data = self.load_json(self.EXTERNAL_MODELS_PATH)
        return data if data else {"embedding": [], "reranker": []}


    def load_mcp_servers(self):
        py_path = sys.executable
        # 生信工具的分类标签取自唯一事实源；该分类默认不勾选，避免把它们的 schema
        # 每轮都塞进工具清单。惰性导入是为了不让配置模块在启动期依赖 bioenv。
        try:
            from src.core.bioenv.catalog import TOOL_FILTER_TAG
        except ImportError:
            TOOL_FILTER_TAG = "Bioinformatics"
        default_off_tag = f"[ACADEMIC] {TOOL_FILTER_TAG}"

        default_mcp_servers = {
            "mcpServers": {},
            "external_skills": {},
            "deselected_mcp_tags": [default_off_tag],
            "deselected_external_tools": [],
            "tag_defaults_version": 1,
        }

        # 明文读取；env / headers 里名字像密钥的字段从 secrets.json 合回
        try:
            current_servers = self.load_json(self.MCP_SERVERS_PATH, raise_on_corrupt=True)
        except ConfigCorruptError:
            # 原件已隔离保留；不补默认结构、不回写，等待用户主动保存时重建
            self.logger.error(
                "mcp_servers.json could not be parsed; original preserved, using "
                "in-memory defaults only")
            self.mcp_servers = copy.deepcopy(default_mcp_servers)
            return

        if current_servers is not None:
            current_servers = secrets_store.merge_mcp(
                current_servers, self._secrets().get("mcp"))

        is_modified = False
        if not current_servers or "mcpServers" not in current_servers:
            current_servers = default_mcp_servers.copy()
            is_modified = True
        else:
            legacy_academic_keys = ["academic_agent", "builtin_academic", "scholar_navis_internal"]
            mcp_configs = current_servers.get("mcpServers", {})

            for legacy_key in legacy_academic_keys:
                if legacy_key in mcp_configs:
                    self.logger.info(f"Detected legacy MCP academic tool: {legacy_key}. Removing for SKILL migration.")
                    del mcp_configs[legacy_key]
                    is_modified = True

            for key in ["external_skills", "deselected_mcp_tags", "deselected_external_tools"]:
                if key not in current_servers:
                    current_servers[key] = {} if key == "external_skills" else []
                    is_modified = True

            # 一次性迁移：老配置里没有这个分类，"不在取消勾选名单中"等于默认开启。
            # 版本号保证只做一次——用户之后手动勾选会把它移出名单，不会被重置回来。
            try:
                tag_version = int(current_servers.get("tag_defaults_version") or 0)
            except (TypeError, ValueError):
                tag_version = 0
            if tag_version < 1:
                deselected = current_servers.get("deselected_mcp_tags")
                if not isinstance(deselected, list):
                    deselected = []
                if default_off_tag not in deselected:
                    deselected.append(default_off_tag)
                current_servers["deselected_mcp_tags"] = deselected
                current_servers["tag_defaults_version"] = 1
                is_modified = True

        self.mcp_servers = current_servers
        if is_modified:
            self.save_mcp_servers()

    def save_mcp_servers(self):
        public, secret = secrets_store.split_mcp(self.mcp_servers)
        self.save_json(self.MCP_SERVERS_PATH, public)
        self._replace_secret_section("mcp", secret)