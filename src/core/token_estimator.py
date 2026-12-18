"""Token estimation utilities for context budgeting and usage display.

优先使用 tiktoken（若已安装）做精确估算；未安装、编码器尚未就绪或不可用时，
按字符类别加权启发式估算：
- CJK（中日韩）字符约 1 token/字（cl100k 对常见汉字 0.6~1.2）；
- 其他字符约 0.25 token/字符（英文约 4 chars/token）。

估算仅用于上下文预算控制与 UI 用量展示，不作为计费依据；提供商返回的
真实 usage 永远优先于本模块的估算值。

启动性能（重要）
----------------
``tiktoken.get_encoding("cl100k_base")`` 需要一份约 1.7 MB 的 BPE 词表，由
tiktoken 按需从 ``openaipublic.blob.core.windows.net`` 下载，其内部实现是不带
超时的 ``requests.get``。早期实现把这次加载放在模块导入期，而本模块又位于主窗口
导入链上（main_window → chat_tool → chat_tasks → 本模块），于是**每次启动都要
联网下载**：tiktoken 默认缓存目录取 ``tempfile.gettempdir()``，在打包/沙箱环境
（NixOS steam-run 的 ``--tmpfs /tmp``、容器、被清理的 Windows 临时目录）中每次都
是空的。网络一旦抖动，启动就会被这一段拖到分钟级，而日志上看不出任何线索。

现在改为两点：
1. 缓存目录固定到应用目录 ``<BASE_DIR>/.cache/tiktoken``（可用
   ``SCHOLAR_NAVIS_TIKTOKEN_CACHE`` 覆盖），词表只需下载一次；
2. 编码器在**后台线程**预热（模块导入时自动触发一次，见 :func:`warm_up_async`），
   估算函数在就绪前直接走启发式，导入期与首次调用都不会等待网络。

置 ``SCHOLAR_NAVIS_DISABLE_TIKTOKEN=1`` 可完全关闭 tiktoken（只用启发式）。

LiteLLM 模型元数据（上下文窗口 / 视觉 / 生图 / 视频）
---------------------------------------------------
litellm 随包的表会滞后，本模块负责拉取官方**完整**表并逐键并入
``litellm.model_cost``：启动时后台刷新（缓存 7 天），失败或拿到的表明显不完整
时保持本地表不变。生图、视频、embedding 模型没有 ``max_input_tokens``，但
``mode`` / ``supports_vision`` 是多模态能力的来源，因此不再按窗口过滤条目。
缓存文件为 ``scholar_workspace/litellm_model_cost_v2.json``，打包种子同名，
见 ``build_app.py``。
"""
import datetime
import hashlib
import json
import logging
import os
import re
import threading
import time
from functools import lru_cache
from typing import Any, Dict, Optional, Tuple

# LiteLLM 导入期会尝试拉远程 cost map（无超时/网络差时卡 10s+）。模型窗口
# 数据必须离线可用，默认强制走随包携带的本地 backup；最新表由后台刷新合并。
os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")

from src.core import BASE_DIR

logger = logging.getLogger(__name__)

#: tiktoken 自身的缓存目录环境变量（其 ``load.read_file_cached`` 每次调用都读）。
_CACHE_DIR_ENV = "TIKTOKEN_CACHE_DIR"
#: 覆盖缓存目录（打包/容器场景可指向其它可写位置）。
_CACHE_DIR_OVERRIDE_ENV = "SCHOLAR_NAVIS_TIKTOKEN_CACHE"
#: 置 1/true/yes/on 时禁用 tiktoken，仅使用字符启发式估算。
_DISABLE_ENV = "SCHOLAR_NAVIS_DISABLE_TIKTOKEN"
#: 编码器名：cl100k_base 是主流模型（含非 OpenAI 模型）最接近的通用词表。
_ENCODING_NAME = "cl100k_base"
_TRUTHY = {"1", "true", "yes", "on"}

#: 编码器句柄与状态（仅在 _load_encoder 中写入，读方无锁依赖布尔可见性）。
_encoder = None
_encoder_ready = False
_encoder_unavailable = False
_warmup_lock = threading.Lock()
_warmup_started = False


def tiktoken_cache_dir() -> str:
    """tiktoken 词表缓存目录（不存在时创建）。

    必须是**持久**目录，原因见模块文档「启动性能」一节。
    """
    override = os.environ.get(_CACHE_DIR_OVERRIDE_ENV, "").strip()
    cache_dir = (os.path.expanduser(override) if override
                 else os.path.join(BASE_DIR, ".cache", "tiktoken"))
    try:
        os.makedirs(cache_dir, exist_ok=True)
    except OSError as e:
        logger.warning(f"Cannot create tiktoken cache dir '{cache_dir}': {e}")
    return cache_dir


def tiktoken_disabled() -> bool:
    """是否通过环境变量完全禁用 tiktoken。"""
    return os.environ.get(_DISABLE_ENV, "").strip().lower() in _TRUTHY


def _load_encoder() -> None:
    """（后台线程）加载编码器；任何失败只记录日志，估算自动退回启发式。"""
    global _encoder, _encoder_ready, _encoder_unavailable
    try:
        # 必须在 get_encoding 之前设置：它决定词表落盘位置，指向持久目录才能
        # 避免每次启动重新下载。用户显式设置过则不覆盖。
        os.environ.setdefault(_CACHE_DIR_ENV, tiktoken_cache_dir())
        import tiktoken

        encoder = tiktoken.get_encoding(_ENCODING_NAME)
    except ImportError:
        _encoder_unavailable = True
        logger.info("tiktoken not installed; token estimation uses heuristic fallback.")
        return
    except Exception as e:  # 下载失败/离线/缓存损坏等
        _encoder_unavailable = True
        logger.warning(f"tiktoken '{_ENCODING_NAME}' unavailable, fallback to heuristic: {e}")
        return

    _encoder = encoder
    _encoder_ready = True
    logger.info(
        f"tiktoken '{_ENCODING_NAME}' ready (cache: {os.environ.get(_CACHE_DIR_ENV, '')}).")


def warm_up_async() -> bool:
    """后台预热编码器（幂等、非阻塞），返回本次是否真正发起了线程。

    启动路径调用它即可让词表下载与模型加载并行进行；未就绪期间的估算由
    :func:`estimate_tokens` 走启发式兜底，因此**任何调用方都不会等待网络**。
    """
    global _warmup_started
    if tiktoken_disabled() or _encoder_ready or _encoder_unavailable:
        return False
    with _warmup_lock:
        if _warmup_started:
            return False
        _warmup_started = True
    threading.Thread(target=_load_encoder, name="tiktoken-warmup", daemon=True).start()
    return True


def _get_encoder():
    """返回已就绪的编码器；未就绪（正在预热/不可用）时返回 None。"""
    return _encoder if _encoder_ready else None


# 模块导入即后台预热：本模块处于主窗口导入链上，导入期不得有任何网络等待。
warm_up_async()

#: 主要 CJK Unicode 区段（含日文假名、韩文谚文与 CJK 标点）。
_CJK_RANGES = (
    (0x4E00, 0x9FFF),    # CJK 统一表意文字
    (0x3400, 0x4DBF),    # 扩展 A
    (0x3040, 0x30FF),    # 日文假名
    (0xAC00, 0xD7AF),    # 韩文谚文
    (0x3000, 0x303F),    # CJK 符号与标点
)


def _is_cjk(ch: str) -> bool:
    cp = ord(ch)
    return any(lo <= cp <= hi for lo, hi in _CJK_RANGES)


def estimate_tokens(text) -> int:
    """估算文本的 token 数。

    tiktoken 就绪时误差约 ±5%（cl100k_base 对非 OpenAI 模型仍是近似）；
    否则按 CJK/拉丁字符加权估算。空文本返回 0。
    """
    if not text:
        return 0
    text = str(text)
    encoder = _get_encoder()
    if encoder is not None:
        try:
            # disallowed_special：正文含 "<|...|>" 等特殊标记时不抛错
            return len(encoder.encode(text, disallowed_special=()))
        except Exception:
            pass
    cjk = sum(1 for ch in text if _is_cjk(ch))
    other = len(text) - cjk
    return cjk + max(1, other // 4)


def estimate_message_tokens(messages) -> int:
    """估算 OpenAI 格式消息列表的总 token（含每条约 4 token 的协议开销）。

    支持 content 为字符串或 OpenAI 多模态 list（text 段按文本估算，
    image_url 段按常见视觉编码约 1100 token 计）；assistant 消息中的
    reasoning_content 与 tool_calls 一并计入。
    """
    if not messages:
        return 0
    total = 0
    for m in messages:
        if not isinstance(m, dict):
            continue
        total += 4  # role / 结构开销
        content = m.get("content")
        if isinstance(content, str):
            total += estimate_tokens(content)
        elif isinstance(content, list):
            for part in content:
                if isinstance(part, dict):
                    if part.get("type") == "text":
                        total += estimate_tokens(part.get("text", ""))
                    elif part.get("type") == "image_url":
                        total += 1100
        reasoning = m.get("reasoning_content")
        if isinstance(reasoning, str) and reasoning:
            total += estimate_tokens(reasoning)
        tool_calls = m.get("tool_calls")
        if tool_calls:
            import json as _json
            try:
                total += estimate_tokens(_json.dumps(tool_calls, ensure_ascii=False))
            except (TypeError, ValueError):
                total += estimate_tokens(str(tool_calls))
    return total


# ---------------------------------------------------------------------- #
#  模型上下文窗口解析与治理预算推导
# ---------------------------------------------------------------------- #

# 不再维护手写模型窗口表：所有模型信息以 LiteLLM 的 model map 为准，
# 未收录时由调用方显示 Unknown，只有内部预算保留一个安全默认值。

#: 无法识别模型时，**远程**端点使用的默认窗口（token）。
#:
#: 远程未知模型按 1M 兜底：2026 年主流已普遍 ≥128K，1M 已是多家旗舰的默认。
#: "未知 = 小窗口"会让自建网关/新模型被白白闲置。猜高的代价由运行时兜底：真超限时
#: AgentRuntime 会压缩最旧历史重试一次，并把 provider 在报错里给出的真值写入能力表
#: （见 src/core/model_capabilities.py），因此最坏情况只是多一次往返，之后永久正确。
_DEFAULT_CONTEXT_WINDOW = 1_048_576

#: 本地推理端点（LM Studio / Ollama / llama.cpp 等）的默认窗口（token）。
#:
#: 与本机服务通信时，窗口取决于本地部署与量化设置——既探测不到，也几乎不会是大窗口，
#: 常见量级就是 8K~32K。此处保持保守，避免每次和本地模型对话都先撞一次上下文超限。
_LOCAL_CONTEXT_WINDOW = 32_768


def resolve_context_window(model_name, base_url=None, explicit=None) -> int:
    """解析模型的输入上下文窗口（token）。

    完整优先级与理由见 :mod:`src.core.model_capabilities`（唯一合成点）：
    用户声明 → 运行时实测 → 静态推断（本模块） → 默认值。
    """
    from src.core.model_capabilities import resolve_window

    return resolve_window(model_name, base_url=base_url, explicit=explicit)[0]


def _litellm_context_window(candidates, resolve_aliases: bool = True) -> int:
    """优先用 LiteLLM 的模型元数据解析输入窗口。

    ``get_model_info`` 会处理 provider 前缀/别名，比自己翻 ``model_cost`` 准；
    只取 ``max_input_tokens``，绝不把 ``max_tokens``（输出上限）当输入窗口。
    """
    try:
        import litellm
    except Exception:
        return 0
    # 先查直接表：已知模型不触发 get_model_info 的 provider 解析/告警。
    for cand in candidates:
        info = litellm.model_cost.get(cand)
        if not isinstance(info, dict):
            continue
        try:
            value = int(info.get("max_input_tokens") or 0)
        except (TypeError, ValueError):
            value = 0
        if value > 0:
            return value
    if not resolve_aliases:
        return 0
    # 再让 get_model_info 处理 provider 前缀、别名和带日期的模型名。
    for cand in candidates:
        try:
            info = litellm.get_model_info(cand)
        except Exception:
            info = None
        if isinstance(info, dict) or hasattr(info, "get"):
            try:
                value = int(info.get("max_input_tokens") or 0)
            except (TypeError, ValueError):
                value = 0
            if value > 0:
                return value
    return 0


_LITELLM_MODEL_MAP_URLS = (
    # 官方源：非中国大陆通常最快。
    "https://raw.githubusercontent.com/BerriAI/litellm/main/"
    "model_prices_and_context_window.json",
    # jsDelivr 的 GitHub CDN：大陆网络通常比 raw.githubusercontent 更容易连通。
    "https://gcore.jsdelivr.net/gh/BerriAI/litellm@main/"
    "model_prices_and_context_window.json",
    "https://testingcf.jsdelivr.net/gh/BerriAI/litellm@main/"
    "model_prices_and_context_window.json",
    "https://cdn.jsdelivr.net/gh/BerriAI/litellm@main/"
    "model_prices_and_context_window.json",
)
#: 缓存文件名带版本号：v1 只保留了带 ``max_input_tokens`` 的条目，生图、视频与
#: 视觉能力条目被过滤掉了。换名让旧缓存自然失效，首次启动会重新拉一份完整表。
_LITELLM_MODEL_MAP_CACHE = os.path.join(
    BASE_DIR, "scholar_workspace", "litellm_model_cost_v2.json")
#: 表的版本信息单独落一个 sidecar：表本身要保持 LiteLLM 原格式（纯 ``名称 → 条目``），
#: 混进元数据键会让 ``model_cost`` 多出无法识别"模型"，也会破坏打包种子。
_LITELLM_MODEL_MAP_META = os.path.join(
    BASE_DIR, "scholar_workspace", "litellm_model_cost_v2.meta.json")
_MODEL_MAP_LOADED = False
_MODEL_MAP_LOCK = threading.Lock()

#: 远程表条目数下限。CDN 截断或代理返回半包时仍是合法 JSON，只能靠规模判断；
#: 低于这个数量视为"没拿全"，宁可继续用本地表，也不要用残表覆盖。
_MODEL_MAP_MIN_ENTRIES = 500


def _invalidate_litellm_indexes() -> None:
    """新模型名要能被 ``get_model_info`` 找到：清掉 LiteLLM 的小写索引缓存。"""
    try:
        import litellm
        invalidate = getattr(litellm.utils, "_invalidate_model_cost_lowercase_map", None)
        if callable(invalidate):
            invalidate()
    except Exception as e:      # noqa: BLE001 - 私有接口变动不应影响主流程
        logger.debug("LiteLLM model cost index invalidation skipped: %s", e)


def _merge_litellm_model_cost(entries: Dict[str, Any]) -> int:
    """把远程条目**逐键**并入 ``litellm.model_cost``，返回变更的字段数。

    不用 ``dict.update`` 整条替换：上游表偶尔缺字段（``supports_vision``、
    ``max_input_tokens``、``mode``），整条替换会把本地更完整的值抹掉，下一轮
    预算推导与视觉判定就退化了。只覆盖远程明确给出的键。
    """
    try:
        import litellm
    except ImportError as e:
        logger.debug("LiteLLM unavailable, skip model map merge: %s", e)
        return 0

    changed = 0
    for name, entry in entries.items():
        if not isinstance(entry, dict):
            continue
        current = litellm.model_cost.get(name)
        if not isinstance(current, dict):
            litellm.model_cost[name] = dict(entry)
            changed += 1
            continue
        for key, value in entry.items():
            if current.get(key) != value:
                current[key] = value
                changed += 1
    if changed:
        _invalidate_litellm_indexes()
    return changed


def _looks_complete(entries: Dict[str, Any]) -> bool:
    """远程表是否完整到可以覆盖本地。

    除绝对下限外再与本地表规模对比：本地表通常 7000+ 条，残表只有几百条，
    比例判断能挡住"CDN 返回截断内容"这种最难察觉的失败。
    """
    if len(entries) < _MODEL_MAP_MIN_ENTRIES:
        return False
    try:
        import litellm
        baseline = len(litellm.model_cost)
    except Exception:           # noqa: BLE001 - 拿不到本地规模就只信绝对下限
        baseline = 0
    if baseline and len(entries) < int(baseline * 0.6):
        return False
    return True


#: 模型表元数据的 schema 版本。结构变化时递增，导入方据此判断兼容性。
_MODEL_MAP_META_SCHEMA = 2


def _now_iso() -> str:
    """带时区偏移的 ISO 时间戳：跨机器比较新旧时不依赖本地时区。"""
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def _file_mtime_iso(path: str) -> str:
    """文件修改时间转本地 ISO；读不到时间就返回空串，由调用方回落到当前时间。"""
    try:
        stamp = datetime.datetime.fromtimestamp(os.path.getmtime(path)).astimezone()
    except OSError:
        return ""
    return stamp.isoformat(timespec="seconds")


def _parse_iso_epoch(value: Any) -> float:
    """ISO 时间戳转 epoch；缺失或格式不认识返回 0（视为最旧）。"""
    if not isinstance(value, str) or not value.strip():
        return 0.0
    text = value.strip().replace("Z", "+00:00")
    try:
        return datetime.datetime.fromisoformat(text).timestamp()
    except ValueError:
        return 0.0


def _model_map_digest(models: Dict[str, Any]) -> str:
    """表内容的稳定摘要（前 16 位），作为没有官方版本号时的等价版本。"""
    payload = json.dumps(models, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()[:16]


def _build_model_map_meta(models: Dict[str, Any], fetched_at: str = "") -> Dict[str, Any]:
    return {
        "schema": _MODEL_MAP_META_SCHEMA,
        "fetched_at": fetched_at or _now_iso(),
        "entry_count": len(models),
        "digest": _model_map_digest(models),
    }


def _write_model_map_cache(models: Dict[str, Any]) -> bool:
    """原子写模型表缓存；失败只记日志，调用方继续用内存里的表。"""
    try:
        os.makedirs(os.path.dirname(_LITELLM_MODEL_MAP_CACHE), exist_ok=True)
        tmp = _LITELLM_MODEL_MAP_CACHE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(models, f)
        os.replace(tmp, _LITELLM_MODEL_MAP_CACHE)
        return True
    except OSError as e:
        logger.warning("Cache LiteLLM model map failed: %s", e)
        return False


def _write_model_map_meta(meta: Dict[str, Any]) -> None:
    try:
        os.makedirs(os.path.dirname(_LITELLM_MODEL_MAP_META), exist_ok=True)
        tmp = _LITELLM_MODEL_MAP_META + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False, indent=2)
        os.replace(tmp, _LITELLM_MODEL_MAP_META)
    except OSError as e:
        logger.warning("Cache LiteLLM model map metadata failed: %s", e)


def read_model_map_meta() -> Dict[str, Any]:
    """当前模型表的版本信息（时间戳、条目数、内容摘要）。

    读取顺序：sidecar → 由缓存文件合成并补写 sidecar。两者都没有返回空 dict，
    界面据此显示"尚未缓存"。合成时算一次摘要，之后都命中 sidecar。
    """
    try:
        with open(_LITELLM_MODEL_MAP_META, "r", encoding="utf-8") as f:
            meta = json.load(f)
        if isinstance(meta, dict) and meta.get("fetched_at"):
            return meta
    except (OSError, ValueError):
        pass
    try:
        with open(_LITELLM_MODEL_MAP_CACHE, "r", encoding="utf-8") as f:
            models = json.load(f)
    except (OSError, ValueError):
        return {}
    if not isinstance(models, dict) or len(models) < _MODEL_MAP_MIN_ENTRIES:
        return {}
    meta = _build_model_map_meta(models, _file_mtime_iso(_LITELLM_MODEL_MAP_CACHE))
    _write_model_map_meta(meta)
    return meta


def _clear_vision_static_cache() -> None:
    """模型表更新后丢弃视觉能力的进程内静态缓存。"""
    try:
        from src.core.model_capabilities import clear_static_vision_cache
        clear_static_vision_cache()
    except Exception as e:      # noqa: BLE001 - 能力模块不可用不影响刷新
        logger.debug("Vision static cache reset skipped: %s", e)


def _seed_model_map_path() -> str:
    """打包与源码共用的随包 LiteLLM 元数据种子路径。

    优先查找冻结产物 ``scholar_workspace/``（打包时可抓最新表覆盖），再回落
    仓库内随代码分发的 ``src/core/data/``（源码包与 PyInstaller 兜底）。
    """
    try:
        from src.core.platform_env import app_resource_root
        res_root = app_resource_root()
        search_roots = (
            os.path.join(res_root, "scholar_workspace"),
            os.path.join(res_root, "src", "core", "data"),
        )
        # v2 是完整表（含生图/视频/视觉）；旧名的 v1 只含带窗口的条目，仅作兼容兜底。
        for root in search_roots:
            for name in ("litellm_model_cost_v2.json", "litellm_model_cost.json"):
                path = os.path.join(root, name)
                if os.path.abspath(path) == os.path.abspath(_LITELLM_MODEL_MAP_CACHE):
                    continue
                if os.path.isfile(path):
                    return path
        return ""
    except Exception:
        return ""


def _load_cached_litellm_model_map() -> bool:
    """加载上次刷新的 LiteLLM 元数据缓存（7 天内有效），只做一次。

    返回是否真的加载到有效数据；缓存过期/损坏返回 False，交给启动刷新。
    """
    global _MODEL_MAP_LOADED
    if _MODEL_MAP_LOADED:
        return True
    with _MODEL_MAP_LOCK:
        if _MODEL_MAP_LOADED:
            return True
        _MODEL_MAP_LOADED = True
        seed = _seed_model_map_path()
        # 先用户缓存（7 天），再打包种子（保底，不限制年龄；过期后由刷新覆盖）。
        for path, max_age in ((_LITELLM_MODEL_MAP_CACHE, 7 * 86400),
                              (seed, None)):
            if not path:
                continue
            try:
                if max_age is not None and time.time() - os.path.getmtime(path) > max_age:
                    continue
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if not isinstance(data, dict) or len(data) < _MODEL_MAP_MIN_ENTRIES:
                    continue
                changed = _merge_litellm_model_cost(data)
                if path == _LITELLM_MODEL_MAP_CACHE:
                    # 旧包可能只有表没有 sidecar：补齐版本信息，供界面与配置束导出使用。
                    if not os.path.isfile(_LITELLM_MODEL_MAP_META):
                        _write_model_map_meta(_build_model_map_meta(data, _file_mtime_iso(path)))
                else:
                    # 种子表第一次被使用时落成本地缓存：只读资源根不能写，而导出配置束
                    # 需要一份可写的表；下次启动也能直接命中缓存。
                    _write_model_map_cache(data)
                    _write_model_map_meta(_build_model_map_meta(data, _file_mtime_iso(path)))
                logger.info("Loaded LiteLLM model map from %s: %d entries, %d changes",
                            "bundled seed" if path == seed else "cache", len(data), changed)
                return True
            except (OSError, ValueError):
                continue
    return False


def ensure_litellm_model_map_fresh(max_age_days: int = 7) -> int:
    """启动时调用：7 天缓存内直接加载；过期/缺失则拉官方表并更新。

    返回值：本次实际刷新的条目数；缓存新鲜或刷新失败返回 0。
    """
    try:
        age = time.time() - os.path.getmtime(_LITELLM_MODEL_MAP_CACHE)
        if age < max_age_days * 86400 and _load_cached_litellm_model_map():
            logger.info("LiteLLM model map cache is fresh (%.1f days); skip refresh.",
                        age / 86400)
            return 0
        logger.info("LiteLLM model map cache is stale/invalid (%.1f days); refreshing...",
                    age / 86400)
    except OSError:
        logger.info("LiteLLM model map cache missing; refreshing...")
    return refresh_litellm_model_map()


def fetch_litellm_model_map(timeout: int = 20) -> Dict[str, Any]:
    """从官方源/大陆可用 CDN 拉取 model map；返回**完整**表。

    不再只保留带 ``max_input_tokens`` 的条目：生图、视频、embedding 模型没有
    上下文窗口，但它们的 ``mode`` / ``supports_vision`` 正是多模态能力的来源，
    过滤掉等于把生图与视觉能力的更新关在门外。只剔除值不是 dict 的元数据键。

    ``timeout`` 是**整次回退链的总预算**，不是每个 URL 给一份：官方源
    超时会消耗预算，后面的 jsDelivr 只能用剩余时间，避免 4 个源串行拖到
    一分钟。单个源再限制为最多 8 秒，防止一个半开连接吃光全部预算。
    任一源返回的表若条目数明显偏小（CDN 截断、代理半包），视为没拿全并继续
    尝试下一个源；全部失败返回空 dict，调用方保持本地表不变。
    """
    try:
        from src.core.network_worker import create_robust_session
        session = create_robust_session()
    except Exception as e:
        logger.warning("LiteLLM model map session failed: %s", e)
        return {}

    total_deadline = time.time() + max(5, int(timeout))
    per_source = max(4, min(8, int(timeout) // 2))
    for url in _LITELLM_MODEL_MAP_URLS:
        remaining = total_deadline - time.time()
        if remaining <= 0:
            break
        try:
            res = session.get(url, timeout=min(per_source, remaining))
            if res.status_code != 200:
                continue
            data = res.json()
            if not isinstance(data, dict) or not data:
                continue
            entries = {k: v for k, v in data.items() if isinstance(v, dict)}
            if not _looks_complete(entries):
                logger.warning(
                    "LiteLLM model map from %s rejected (truncated or incomplete: %d entries).",
                    url.split("/")[2], len(entries))
                continue
            logger.info("Fetched LiteLLM model map from %s: %d entries",
                        url.split("/")[2], len(entries))
            return entries
        except Exception as e:
            logger.debug("LiteLLM model map source failed (%s): %s",
                         url.split("/")[2], e)
    return {}


def refresh_litellm_model_map(timeout: int = 20) -> int:
    """拉取 LiteLLM 官方 model_prices_and_context_window.json 并合并。

    本地 LiteLLM 备份可能滞后（例如不包含新的多模态或生图模型）；这个函数用
    应用自己的网络栈（因此走用户在设置里选的代理）拉最新表，成功后逐键合并、
    写缓存，并清空上下文窗口与视觉能力的进程内缓存。

    网络失败、超时、表不完整时只记日志并返回 0，本地表保持不变；调用方
    （启动页、设置页按钮、打包脚本）不需要处理失败分支。``timeout`` 是整次
    回退链的总预算。返回合并的条目数（失败 0）。
    """
    entries = fetch_litellm_model_map(timeout=timeout)
    if not entries:
        logger.warning("Refresh LiteLLM model map failed: no complete source reachable.")
        return 0
    try:
        with _MODEL_MAP_LOCK:
            changed = _merge_litellm_model_cost(entries)
            if _write_model_map_cache(entries):
                _write_model_map_meta(_build_model_map_meta(entries))
            _static_context_window.cache_clear()
            _clear_vision_static_cache()
        logger.info("Refreshed LiteLLM model map: %d entries, %d fields changed.",
                    len(entries), changed)
        return len(entries)
    except Exception as e:
        logger.warning("Refresh LiteLLM model map failed: %s", e)
        return 0


def model_map_snapshot() -> Dict[str, Any]:
    """配置束里的模型表载荷：``{"meta": ..., "models": ...}``，无缓存返回空 dict。

    读取的是**磁盘上的缓存表**而不是进程内 ``litellm.model_cost``：后者已经与
    随包内置表合并过，导出后会变成"本机 litellm 版本的快照"，而不是一份官方表。
    """
    try:
        with open(_LITELLM_MODEL_MAP_CACHE, "r", encoding="utf-8") as f:
            models = json.load(f)
    except (OSError, ValueError) as e:
        logger.debug("Model map snapshot unavailable: %s", e)
        return {}
    if not isinstance(models, dict) or len(models) < _MODEL_MAP_MIN_ENTRIES:
        return {}
    meta = read_model_map_meta()
    if not meta.get("entry_count"):
        meta["entry_count"] = len(models)
    if not meta.get("digest"):
        meta["digest"] = _model_map_digest(models)
    return {"meta": meta, "models": models}


def apply_model_map_snapshot(snapshot: Any) -> tuple:
    """应用配置束里的模型表，返回 ``(status, detail)``。

    ``status`` 取 ``applied`` / ``skipped`` / ``invalid``。只接受**比本地更新**的
    版本：配置包可能来自旧机器或旧备份，用旧表覆盖当前表会让已经识别出的新模型
    退回未知。新旧按 ``(fetched_at, entry_count)`` 比较；时间戳缺失一律拒绝，因为
    无法判断新旧时本地表更可信。
    """
    if not isinstance(snapshot, dict):
        return "invalid", "payload is not an object"
    models = snapshot.get("models")
    meta = snapshot.get("meta")
    if not isinstance(models, dict) or not isinstance(meta, dict):
        return "invalid", "missing models or meta"
    if len(models) < _MODEL_MAP_MIN_ENTRIES:
        return "invalid", f"only {len(models)} entries"
    incoming_at = _parse_iso_epoch(meta.get("fetched_at"))
    if incoming_at <= 0:
        return "invalid", "no usable timestamp"
    incoming_count = int(meta.get("entry_count") or len(models))

    with _MODEL_MAP_LOCK:
        local = read_model_map_meta()
        local_at = _parse_iso_epoch(local.get("fetched_at"))
        local_count = int(local.get("entry_count") or 0)
        if local_at and (incoming_at, incoming_count) <= (local_at, local_count):
            return "skipped", "local table is not older"

        changed = _merge_litellm_model_cost(models)
        _write_model_map_cache(models)
        applied = dict(meta)
        applied["schema"] = _MODEL_MAP_META_SCHEMA
        applied["entry_count"] = len(models)
        applied.setdefault("digest", _model_map_digest(models))
        _write_model_map_meta(applied)
        _static_context_window.cache_clear()
        _clear_vision_static_cache()

    logger.info("Imported LiteLLM model map: %d entries, %d fields changed.",
                len(models), changed)
    return "applied", f"{len(models)} entries, {changed} fields"


#: 表示"同一模型的不同发布变体"的后缀；查表时去掉它们再看同族。
_VARIANT_SUFFIXES = ("-latest", "-preview", "-stable")

#: 日期尾巴：-0731、-20260501、-2026-05-01。查表时去掉。
_DATE_TAIL_RE = re.compile(r"(?:-\d{8}|-\d{4}-\d{2}-\d{2}|-\d{4})$")


def _normalize_model_key(name: str) -> str:
    """把模型名归一到可比较的形式：小写、分隔符统一、去掉发布后缀与日期尾巴。

    只用于**查表**，不用于写回配置：``deepseek-flash``、``DeepSeek/DeepSeek.Flash``、
    ``deepseek-flash-latest`` 在元数据里指同一族，用户填的名字与表里的键经常只差
    这几处，不做归一化就会当成"未知模型"。
    """
    text = (name or "").strip().lower()
    if not text:
        return ""
    text = text.replace("_", "-").replace(".", "-").replace(" ", "-")
    while True:
        trimmed = text
        for suffix in _VARIANT_SUFFIXES:
            if trimmed.endswith(suffix) and len(trimmed) > len(suffix):
                trimmed = trimmed[: -len(suffix)]
        trimmed = _DATE_TAIL_RE.sub("", trimmed)
        if not trimmed or trimmed == text:
            break
        text = trimmed
    return text


def _model_name_candidates(model_name: str) -> list:
    """模型名的查表候选，按"精确 → 去 provider 前缀 → 归一化"排序。

    末两项是兜底：LiteLLM 里同一个模型常同时存在 ``deepseek/deepseek-flash`` 与
    ``deepseek-flash-latest``，用户配置里写的往往是裸名。归一化只在匹配时用，
    命中后返回的仍是表里的原始键。
    """
    name = (model_name or "").strip().lower()
    if not name:
        return []
    candidates = [name]

    def push(value: str) -> None:
        if value and value not in candidates:
            candidates.append(value)

    if "/" in name:
        push(name.rsplit("/", 1)[-1])
    push(_normalize_model_key(name))
    if "/" in name:
        provider, tail = name.rsplit("/", 1)
        push(f"{provider}/{_normalize_model_key(tail)}")
    return candidates


def _family_match(candidates, key: str) -> bool:
    """表键是否与候选同族。

    判据从严到宽：末段归一化后完全相等 → 同前缀（xxx / xxx-xxx）→ 去掉分隔符后
    完全相等（``gpt-4o`` 与 ``gpt4o``）。最后一条只认"整名一致"，不做包含匹配，
    避免把 ``gpt-4`` 误配到 ``gpt-4-something-else`` 之外的无关模型。
    """
    last = _normalize_model_key(str(key).rsplit("/", 1)[-1])
    if not last:
        return False
    squashed_last = last.replace("-", "")
    for candidate in candidates:
        target = _normalize_model_key(candidate).rsplit("/", 1)[-1]
        if not target:
            continue
        if last == target or last.startswith(target + "-"):
            return True
        if squashed_last == target.replace("-", ""):
            return True
    return False


@lru_cache(maxsize=1024)
def _static_context_window(model_name, resolve_aliases: bool = True) -> int:
    """只用 LiteLLM 解析输入窗口；不维护手写模型表。

    先查直接 model_cost，再按 provider 变体后缀匹配，最后让 get_model_info
    处理别名。仍未知返回 **0**（UI 显示 Unknown）；内部预算的安全默认值由
    :func:`src.core.model_capabilities.resolve_window` 单独处理。
    """
    candidates = _model_name_candidates(model_name)
    if not candidates:
        return 0
    _load_cached_litellm_model_map()

    litellm_value = _litellm_context_window(candidates, resolve_aliases=False)
    if litellm_value > 0:
        return litellm_value

    # 官方 LiteLLM 表里新模型常以 provider 变体存在（azure/gpt-6-sol、
    # dashscope/qwen3-max）。按最后一段做前缀匹配，取同族最大输入窗口。
    try:
        import litellm
        best = 0
        for key, info in litellm.model_cost.items():
            if not isinstance(info, dict):
                continue
            if not _family_match(candidates, key):
                continue
            try:
                value = int(info.get("max_input_tokens") or 0)
            except (TypeError, ValueError):
                value = 0
            best = max(best, value)
        if best > 0:
            return best
    except Exception:
        pass

    if not resolve_aliases:
        return 0
    # 最后让 get_model_info 处理 provider 前缀、别名和日期后缀；仍未知返回 0。
    return _litellm_context_window(candidates, resolve_aliases=True)


def litellm_context_window(model_name: str, resolve_aliases: bool = False) -> int:
    """只查 LiteLLM 的输入窗口；未知返回 0（不猜、不兜底）。

    供 UI 展示与“严格按 LiteLLM”场景使用。UI 默认 ``resolve_aliases=False``：
    直接表/ provider 变体已经覆盖绝大多数模型，避免对每个未知自定义模型触发
    LiteLLM 的 provider 解析告警。内部预算仍走 :func:`resolve_window`
    （保留用户声明/provider 实测/安全默认）。
    """
    return _static_context_window(model_name, resolve_aliases)


def litellm_model_entry(model_name: str) -> Tuple[str, Dict[str, Any]]:
    """模型在 LiteLLM 合并表里的原始条目，返回 ``(命中键, 条目)``。

    查表顺序与上下文窗口一致：原名 → 去 provider 前缀 → 同族变体。找不到返回
    ``("", {})``。调用方（设置页探测、开发者配置视图）据此展示原始能力字段。
    """
    candidates = _model_name_candidates(model_name)
    if not candidates:
        return "", {}
    _load_cached_litellm_model_map()
    try:
        import litellm
    except ImportError:
        return "", {}

    for candidate in candidates:
        entry = litellm.model_cost.get(candidate)
        if isinstance(entry, dict) and entry:
            return str(candidate), entry

    best_key = ""
    best_entry: Dict[str, Any] = {}
    for key, entry in litellm.model_cost.items():
        if not isinstance(entry, dict) or not entry:
            continue
        if not _family_match(candidates, key):
            continue
        if not best_key or len(str(key)) < len(best_key):
            best_key, best_entry = str(key), entry
    return best_key, best_entry


def litellm_max_output(model_name: str) -> int:
    """模型在 LiteLLM 表里的最大输出 token；未知返回 0（不猜）。"""
    _key, entry = litellm_model_entry(model_name)
    if not entry:
        return 0
    for field in ("max_output_tokens", "max_tokens"):
        try:
            value = int(entry.get(field) or 0)
        except (TypeError, ValueError):
            value = 0
        if value > 0:
            return value
    return 0


#: 媒体能力键（也是界面展示顺序）：输入/输出的图像、视频、音频。
MEDIA_CAPABILITY_KEYS = ("image_input", "image_output", "video_input",
                         "video_output", "audio_input", "audio_output")


def _bare_media_model_name(model_name: str) -> str:
    """提取去掉 provider / ``models/`` 前缀后的小写标准化模型名，供媒体族规则判定。"""
    raw = str(model_name or "").strip()
    if not raw:
        return ""
    bare = raw.rsplit("/", 1)[-1].strip().lower().replace("_", "-")
    return bare


def _heuristic_media_capabilities(model_name: str) -> Optional[Dict[str, bool]]:
    """对 LiteLLM 表中尚未收录的已知专用生图/生视频模型族给出确定能力。

    仅匹配明确专用媒体模型族（如 Gemini Nano Banana / Gemini Image / Imagen /
    GPT-Image / DALL-E / Veo / Sora）；未知或普通自定义模型仍返回 ``None``，
    严格保持"查不到 ≠ 不支持"的原有语义。
    """
    bare = _bare_media_model_name(model_name)
    if not bare:
        return None

    # 1) 多模态对话式生图（文生图 + 识图编辑）：Nano Banana、Gemini Image、GPT-Image
    if (
        "nano-banana" in bare
        or (bare.startswith("gemini-") and ("-image" in bare or "image-generation" in bare))
        or bare.startswith(("gpt-image", "chatgpt-image"))
    ):
        return {
            "image_input": True,
            "image_output": True,
            "video_input": False,
            "video_output": False,
            "audio_input": False,
            "audio_output": False,
        }

    # 2) 专用文生图模型：Imagen / DALL-E / Flux / Ideogram / Recraft / SDXL
    if bare.startswith((
        "imagen-", "dall-e-", "flux-", "ideogram-", "recraft-",
        "stable-diffusion", "sdxl",
    )) or bare in ("imagen", "dall-e", "flux", "sdxl"):
        return {
            "image_input": False,
            "image_output": True,
            "video_input": False,
            "video_output": False,
            "audio_input": False,
            "audio_output": False,
        }

    # 3) 专用文生/图生视频模型：Veo / Sora
    if bare.startswith(("veo-", "sora-")) or bare in ("veo", "sora"):
        return {
            "image_input": True,
            "image_output": False,
            "video_input": False,
            "video_output": True,
            "audio_input": False,
            "audio_output": False,
        }

    return None


def media_capabilities(model_name: str) -> Optional[Dict[str, bool]]:
    """从 LiteLLM 条目（及已知专用媒体模型族）推导 6 项媒体能力，供界面展示与媒体路由共用。

    LiteLLM 表里新旧两套字段都要认：

    * 新版 ``supported_modalities`` / ``supported_output_modalities``——视频与
      音频输出主要靠这两个列表描述，**没有** ``supports_video_output`` 字段；
    * 旧版布尔 ``supports_vision`` / ``supports_video_input`` / ``supports_audio_*``；
    * 主用途 ``mode``（``image_generation`` / ``image_edit`` / ``video_generation`` /
      ``audio_speech`` / ``audio_transcription``）。

    若 LiteLLM 尚未收录已知专用生图/生视频模型（例如 ``models/gemini-nano-banana-3``、
    ``models/imagen-4.0-generate-001``），回退到 :func:`_heuristic_media_capabilities`。
    表里与已知媒体族均查不到该模型时返回 ``None``：**"查不到"不等于"不支持"**。
    界面要分开显示（未知 ≠ 不支持），路由侧按"未声明就可能支持"处理——先用主模型，
    真调用失败再由 ``AgentRuntime._generate_media`` 换模型重试。
    """
    _key, entry = litellm_model_entry(model_name)
    if not entry:
        return _heuristic_media_capabilities(model_name)

    def modalities(field: str) -> set:
        raw = entry.get(field)
        if isinstance(raw, (list, tuple, set)):
            return {str(item).strip().lower() for item in raw if str(item).strip()}
        return set()

    inputs = modalities("supported_modalities")
    outputs = modalities("supported_output_modalities")
    mode = str(entry.get("mode") or "").strip().lower()

    def flag(field: str) -> bool:
        return entry.get(field) is True

    caps = {
        "image_input": flag("supports_vision") or "image" in inputs,
        "image_output": (mode in ("image_generation", "image_edit")
                         or "image" in outputs),
        "video_input": flag("supports_video_input") or "video" in inputs,
        "video_output": mode == "video_generation" or "video" in outputs,
        # TTS 条目的 supported_modalities 里也带 "audio"（参考音色等），但主用途是
        # 文本 → 音频，把它显示成"能识别音频"会误导；只有显式声明或转录模型才算。
        "audio_input": (flag("supports_audio_input")
                        or mode == "audio_transcription"
                        or ("audio" in inputs and mode != "audio_speech")),
        "audio_output": (flag("supports_audio_output")
                         or mode == "audio_speech" or "audio" in outputs),
    }

    # Nano Banana 系列即使命中第三方代理条目（如 aiml/google/nano-banana-pro），
    # 仍应保底识别为支持图像输入与图像生成。
    bare = _bare_media_model_name(model_name)
    if "nano-banana" in bare:
        caps["image_input"] = True
        caps["image_output"] = True

    return caps


def derive_context_budgets(context_window: int) -> dict:
    """按模型上下文窗口推导上下文治理预算（比例主导，上下限随窗口缩放）。

    这些值是**每轮都要重发的 prompt 体积**，直接决定 token 成本与首字延迟。
    旧比例把窗口当成"必须填满的容器"（工具 26% + KB 10% + 历史 50% = 86%），
    1M 窗口下拉满接近 90 万 token/轮：既昂贵，又必然撞上 provider 的硬限后
    被动降级。这里改成"按需给足、不追求填满"，三项合计控制在窗口的 20% 左右，
    余下的容量留给固定系统提示、输出长度与 provider 侧的计费差异。

    ===================  ==========  ==========  ==============
    预算项               占窗口比例  窗口硬上限  1M 窗口实测值
    ===================  ==========  ==========  ==============
    tool_result_chars      4%         24,000 字符   24,000 字符
    tool_token_budget     12%         48,000 token  48,000 token
    kb_token_budget        4%         16,000 token  16,000 token
    kb_chunk_chars       0.8%         50,000 字符    8,000 字符
    history_token_budget  32%        144,000 token 144,000 token
    ===================  ==========  ==========  ==============

    各项都是**上界**而非预定量，实际占用取决于内容多少；小窗口仍有安全下限，
    避免把单条工具结果切得读不出结论。三项合计在 32K 窗口约占 51%、128K 与
    200K 约 48%、1M 约 21%——余量留给固定系统提示与输出长度。

    ``kb_token_budget`` 已从 8% 降到 4%：Library Manager 从主界面下线后，本地
    知识库检索实际不再产出上下文，原先属于它的份额转给历史。该预算现在只服务
    ``### CONTEXT:`` 段里的附件正文；若将来恢复知识库入口，把这两个比例改回来
    即可（这里是唯一处定义）。
    """
    window = max(int(context_window or 0), 1_000)
    return {
        "tool_result_chars": _clamp(round(window * 0.04), 8_000, 24_000),
        "tool_token_budget": _clamp(round(window * 0.12), 4_000, 48_000),
        "kb_token_budget": _clamp(round(window * 0.04), 2_000, 16_000),
        "kb_chunk_chars": _clamp(round(window * 0.008), 2_000, round(window * 0.05)),
        "history_token_budget": _clamp(round(window * 0.32), 6_000, 144_000),
    }


def _clamp(value: int, low: int, high: int) -> int:
    """把 ``value`` 夹到 ``[low, max(low, high)]``（下限优先，避免比例上限倒挂）。"""
    return max(low, min(value, max(low, high)))
