"""模型能力表：远程模型"上下文窗口 / 输出上限 / 不被接受的请求参数"的单一事实来源。

为什么必须有这张表
------------------
这几项能力 **OpenAI 兼容接口不提供**：``{base_url}/models`` 通常只回 ``id``
（个别网关会额外带 ``context_length``，但不可依赖）；是否支持某个请求参数更是
没有查询入口，只有"发过去被 400 拒绝"才知道。所以能力信息只能来自三处，
且必须按"谁更权威"排序——本模块是唯一的合成点：

1. **用户声明** —— ``llm_config.json`` 里 provider 的 ``context_window`` /
   ``max_output_tokens``（设置页可填）。最权威：用户知道自己接的是哪个模型。
2. **运行时实测** —— 本表落盘内容。provider 报错时才会吐露真值，例如
   ``"This model's maximum context length is 131072 tokens"`` 或
   ``"max_tokens is too large"``。这类信息**只用于收紧或纠正**，不会凭空放大。
3. **静态推断** —— LiteLLM 的 ``model_cost`` / ``get_model_info`` 优先，内置
   家族表只在 LiteLLM 不认识时兜底（见 :mod:`src.core.token_estimator`）。
   ``get_model_info`` 能处理 provider 前缀、别名和日期后缀；仍识别不出
   自建网关的自定义模型名时，落到兜底默认：远程端点 1M、本地端点 32K。

调用方（预算推导、请求参数下发、设置页展示）**一律只查本模块**，不要再各自
判断，否则同一件事会出现多处口径。

视觉能力（``supports_vision``）
------------------------------
同一套优先级，但兜底方向相反。接口没有"该模型能否读图"的查询入口，LiteLLM 的
``supports_vision`` 对未收录的新模型会**假阴性**：实测 ``gemini-2.0-flash`` 返回
``False``，而它当然能读图；``gemini/gemini-2.0-flash`` 更是直接抛
``This model isn't mapped yet``。因此静态推断**只采信 True**，False 一律当作
"未知"；未知时调用方应放行、让 provider 裁决，成功或 400 之后再回写本表。
两侧误判的代价并不对称：把"未知"当成"不支持"会直接掐掉一个本可用的能力，而当成
"支持"最坏只是一次可以友好提示的 400。

落盘格式
--------
``config/model_capabilities.json``，键为 ``"<规范化 base_url>|<model>"``::

    {
      "https://api.example.com/v1|my-model": {
        "context_window": 131072,
        "max_output_tokens": 65536,
        "unsupported_params": ["top_p"],
        "source": "provider-error",
        "updated_at": "2026-10-15T12:00:00"
      }
    }

文件可手工编辑（等同于"用户声明"）。损坏时退回空表并告警，绝不因为一个坏文件
让对话起不来；写入用"临时文件 + 原子替换"并加进程内锁（GUI 与 API server 同进程，
多线程写同一文件必须串行）。
"""

import json
import logging
import os
import threading
from datetime import datetime
from functools import lru_cache
from typing import Any, Dict, Iterable, Optional, Set, Tuple
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

#: 能力表落盘位置（与其它 config/*.json 同级）。
CAPABILITY_FILE = os.path.join(os.getcwd(), "config", "model_capabilities.json")

#: 已知可被 provider 拒绝的请求参数（用于从 400 报错里定位"哪个参数不支持"）。
#: 只用于"报错后识别"，不做任何主动猜测——列表外的参数一律不处理。
KNOWN_REQUEST_PARAMS = (
    "temperature", "top_p", "top_k", "presence_penalty", "frequency_penalty",
    "logprobs", "top_logprobs", "seed", "stop", "n", "response_format",
    "tool_choice", "tools", "parallel_tool_calls", "reasoning_effort",
    "thinking", "enable_thinking", "max_tokens", "max_completion_tokens",
    "modalities", "logit_bias", "user",
)

_lock = threading.RLock()
#: 落盘内容缓存：``(mtime, data)``。命中 mtime 直接复用，避免每次预算推导都读盘。
_cache: Tuple[float, Dict[str, Dict[str, Any]]] = (0.0, {})


# ---------------------------------------------------------------------- #
#  键与读写
# ---------------------------------------------------------------------- #
def normalize_base_url(base_url: str) -> str:
    """归一化 base_url：去空白、去尾斜杠、小写，保证同一网关只有一个键。"""
    return str(base_url or "").strip().rstrip("/").lower()


def capability_key(base_url: str, model_name: str) -> str:
    """能力表键：``"<规范化 base_url>|<model>"``（唯一处定义）。"""
    return f"{normalize_base_url(base_url)}|{str(model_name or '').strip().lower()}"


#: 回环地址：一定是本机推理服务。
_LOOPBACK_HOSTS = ("localhost", "127.0.0.1", "::1", "0.0.0.0", "[::1]", "host.docker.internal")


def is_local_endpoint(base_url: str) -> bool:
    """base_url 是否指向本机/内网自建的推理服务（唯一判定处）。

    判定为"本地"的两种情况：回环地址（localhost、127.0.0.1、::1、0.0.0.0、
    host.docker.internal），或主机名不含点号（``ollama``、``lmstudio`` 这类容器/
    内网服务名）。用途只有一个：兜底窗口取保守值——本地窗口取决于部署与量化，
    既探测不到也通常不大（见 ``token_estimator._LOCAL_CONTEXT_WINDOW``）。
    """
    url = str(base_url or "").strip()
    if not url:
        return False
    host = (urlparse(url).hostname or "").lower()
    if not host:
        # 缺 scheme 的写法（"127.0.0.1:1234/v1"）在这里补一次解析
        host = url.split("/")[0].split(":")[0].lower()
    return host in _LOOPBACK_HOSTS or ("." not in host and bool(host))


def _load() -> Dict[str, Dict[str, Any]]:
    """读取能力表（带 mtime 缓存）；文件缺失/损坏时返回空表。"""
    global _cache
    path = CAPABILITY_FILE
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        return {}
    with _lock:
        cached_mtime, cached = _cache
        if mtime == cached_mtime:
            return cached
        try:
            with open(path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
        except (json.JSONDecodeError, OSError) as e:
            logger.warning(f"Model capability file unreadable, ignoring it: {e}")
            _cache = (mtime, {})
            return {}
        if not isinstance(data, dict):
            logger.warning("Model capability file has unexpected structure, ignoring it.")
            data = {}
        _cache = (mtime, {k: v for k, v in data.items() if isinstance(v, dict)})
        return _cache[1]


def _write(data: Dict[str, Dict[str, Any]]) -> None:
    """原子写盘（临时文件 + replace），失败只告警——能力表丢了不影响对话。"""
    global _cache
    path = CAPABILITY_FILE
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2, sort_keys=True)
        os.replace(tmp, path)
        _cache = (os.path.getmtime(path), data)
    except OSError as e:
        logger.warning(f"Failed to persist model capabilities: {e}")


def _update(base_url: str, model_name: str, fields: Dict[str, Any],
            source: str, only_lower: Iterable[str] = ()) -> bool:
    """写入/合并一条能力记录。

    ``only_lower`` 里的键只会被"更小/更严"的值覆盖——实测得到的上限（provider
    报错给出的真值）只允许收紧，绝不允许把之前记录的更小上限顶回去。
    返回是否发生了实际变化。
    """
    if not model_name:
        return False
    with _lock:
        data = dict(_load())
        key = capability_key(base_url, model_name)
        entry = dict(data.get(key) or {})
        changed = False
        for name, value in fields.items():
            if value in (None, "", []):
                continue
            if name in only_lower:
                old = entry.get(name)
                if isinstance(old, int) and old <= int(value):
                    continue
            if entry.get(name) != value:
                entry[name] = value
                changed = True
        if not changed:
            return False
        entry["source"] = source
        entry["updated_at"] = datetime.now().isoformat(timespec="seconds")
        data[key] = entry
        _write(data)
        return True


def get(base_url: str, model_name: str) -> Dict[str, Any]:
    """取某 (网关, 模型) 的能力记录（不存在返回空 dict，调用方判空即可）。"""
    return dict(_load().get(capability_key(base_url, model_name)) or {})


def snapshot() -> Dict[str, Dict[str, Any]]:
    """全量快照（供日志/设置页展示）。"""
    return dict(_load())


def clear(base_url: str = "", model_name: str = "") -> bool:
    """清除一条能力记录；都不传则清空整表。返回是否有改动。"""
    with _lock:
        data = dict(_load())
        if not base_url and not model_name:
            if not data:
                return False
            _write({})
            return True
        key = capability_key(base_url, model_name)
        if key not in data:
            return False
        data.pop(key)
        _write(data)
        return True


# ---------------------------------------------------------------------- #
#  记录实测结果
# ---------------------------------------------------------------------- #
def record_unsupported_param(base_url: str, model_name: str, param: str) -> bool:
    """记录"该模型不接受某请求参数"（provider 用 400 明确拒绝之后）。"""
    param = str(param or "").strip()
    if not param:
        return False
    with _lock:
        current = list(get(base_url, model_name).get("unsupported_params") or [])
        if param in current:
            return False
        current.append(param)
    changed = _update(base_url, model_name, {"unsupported_params": current},
                      source="provider-error")
    if changed:
        logger.info(f"Model '{model_name}': parameter '{param}' is not accepted; "
                    f"it will be omitted from subsequent requests.")
    return changed


def record_max_output_tokens(base_url: str, model_name: str, value: int,
                             source: str = "provider-error") -> bool:
    """记录输出上限。

    默认来源是 provider 报错（最权威）；``source="provider-metadata"`` 表示来自
    ``/models`` 元数据。两者都只下调不上调：已经实测过更小的值时，元数据里的
    名义上限不能覆盖实测证据。
    """
    try:
        value = int(value)
    except (TypeError, ValueError):
        return False
    if value <= 0:
        return False
    return _update(base_url, model_name, {"max_output_tokens": value},
                   source=source, only_lower=("max_output_tokens",))


def record_context_window(base_url: str, model_name: str, value: int,
                          source: str = "provider-error") -> bool:
    """记录实测/探测到的上下文窗口。

    默认来源是 provider 报错（最权威）；``source="provider-metadata"`` 表示
    来自 ``/models`` 或 Ollama ``/api/show`` 的元数据，仍让位于用户显式声明。
    """
    try:
        value = int(value)
    except (TypeError, ValueError):
        return False
    if value <= 0:
        return False
    changed = _update(base_url, model_name, {"context_window": value},
                      source=source)
    if changed:
        logger.info(f"Model '{model_name}': context window recorded from {source} "
                    f"= {value} tokens.")
    return changed


def _extract_context_length(item: dict) -> int:
    """从 provider 模型条目里提取上下文窗口；不同网关字段名不一致。"""
    if not isinstance(item, dict):
        return 0
    # Ollama /api/show 的 model_info 用 ``llama.context_length`` 这类带前缀的键。
    for key, value in item.items():
        if not str(key).endswith(".context_length"):
            continue
        try:
            parsed = int(value)
        except (TypeError, ValueError):
            parsed = 0
        if parsed > 0:
            return parsed
    keys = ("context_length", "context_window", "max_context_length",
            "max_model_len", "max_input_tokens", "input_token_limit",
            "context_size")
    for key in keys:
        try:
            value = int(item.get(key) or 0)
        except (TypeError, ValueError):
            value = 0
        if value > 0:
            return value
    for nested_key in ("top_provider", "meta", "model_info", "limits"):
        nested = item.get(nested_key)
        value = _extract_context_length(nested) if isinstance(nested, dict) else 0
        if value:
            return value
    return 0


def _extract_output_limit(item: dict) -> int:
    """从 provider 模型条目里提取最大输出 token；拿不到返回 0。"""
    if not isinstance(item, dict):
        return 0
    keys = ("max_completion_tokens", "max_output_tokens", "max_output",
            "output_token_limit", "max_response_tokens", "max_tokens_to_sample",
            "output", "max_tokens")
    for key in keys:
        try:
            value = int(item.get(key) or 0)
        except (TypeError, ValueError):
            value = 0
        if value > 0:
            return value
    for nested_key in ("top_provider", "meta", "model_info", "limits", "defaults"):
        nested = item.get(nested_key)
        value = _extract_output_limit(nested) if isinstance(nested, dict) else 0
        if value:
            return value
    return 0


def _fetch_provider_entry(base_url: str, model_name: str,
                          api_key: str = "", timeout: int = 6) -> dict:
    """取指定模型在 provider 侧的原生元数据条目；失败返回空 dict。

    支持 OpenAI 兼容 ``{base}/models``（OpenRouter/vLLM/部分网关会带
    ``context_length`` / ``top_provider.max_completion_tokens``）、Google Gemini
    原生 SDK 元数据与 Ollama ``/api/show``（``*.context_length``）。OpenAI 官方
    ``/v1/models`` 不返回窗口，此时返回空 dict，由静态表兜底。
    """
    if not base_url or not model_name:
        return {}
    base = str(base_url).rstrip("/")
    try:
        from src.core.gemini_impl import is_native_gemini_endpoint, probe_limits
        if is_native_gemini_endpoint(base):
            if not api_key:
                return {}
            limits = probe_limits(api_key=api_key, model_name=model_name,
                                  base_url=base, timeout=float(timeout))
            if not limits:
                return {}
            out = {}
            if limits.get("context_window"):
                out["input_token_limit"] = limits["context_window"]
            if limits.get("max_output_tokens"):
                out["output_token_limit"] = limits["max_output_tokens"]
            return out
    except Exception as e:
        logger.debug("Gemini metadata probe failed for %s: %s", model_name, e)
        return {}

    try:
        from src.core.network_worker import create_robust_session
        session = create_robust_session()
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}

        # Ollama 原生端点（base 常以 /v1 结尾，但 /api/show 在根路径）。
        if "11434" in base or "ollama" in base.lower():
            root = base[:-3] if base.endswith("/v1") else base
            try:
                res = session.post(f"{root}/api/show",
                                   json={"name": model_name}, timeout=timeout)
                if res.status_code == 200:
                    payload = res.json()
                    if isinstance(payload, dict):
                        return payload
            except Exception as e:
                logger.debug("Ollama metadata probe failed: %s", e)

        models_url = base + "/models" if base.endswith("/v1") else base + "/v1/models"
        res = session.get(models_url, headers=headers, timeout=timeout)
        if res.status_code != 200:
            return {}
        payload = res.json()
        data = payload.get("data") if isinstance(payload, dict) else payload
        if not isinstance(data, list):
            return {}
        norm = str(model_name).lower()
        for item in data:
            if not isinstance(item, dict):
                continue
            item_id = str(item.get("id") or item.get("name") or "")
            if item_id.lower() == norm or item_id.lower().endswith(norm):
                return item
        if len(data) == 1 and isinstance(data[0], dict):
            return data[0]
        return {}
    except Exception as e:
        logger.debug("Provider metadata probe failed for %s: %s", model_name, e)
        return {}


def probe_provider_context(base_url: str, model_name: str,
                           api_key: str = "", timeout: int = 6) -> int:
    """尝试从 provider 元数据获取上下文窗口；拿不到返回 0。"""
    return _extract_context_length(
        _fetch_provider_entry(base_url, model_name, api_key, timeout))


def probe_provider_limits(base_url: str, model_name: str,
                          api_key: str = "", timeout: int = 6) -> dict:
    """一次探测同时取上下文窗口与最大输出，返回缺失项省略的 dict。

    键只在拿到值时出现：``{"context_window": int, "max_output_tokens": int}``。
    """
    item = _fetch_provider_entry(base_url, model_name, api_key, timeout)
    if not item:
        return {}
    limits = {}
    context = _extract_context_length(item)
    if context:
        limits["context_window"] = context
    output = _extract_output_limit(item)
    if output:
        limits["max_output_tokens"] = output
    return limits


def unsupported_params(base_url: str, model_name: str) -> Set[str]:
    """该模型已被证实不接受的请求参数集合。"""
    return {str(p) for p in (get(base_url, model_name).get("unsupported_params") or [])}


def cached_max_output_tokens(base_url: str, model_name: str) -> Optional[int]:
    """该模型已实测的输出上限（未实测过返回 None）。"""
    value = get(base_url, model_name).get("max_output_tokens")
    try:
        return int(value) if value else None
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------------- #
#  窗口合成（唯一入口）
# ---------------------------------------------------------------------- #
def resolve_window(model_name: str, base_url: str = "",
                   explicit: Optional[Any] = None) -> Tuple[int, str]:
    """合成上下文窗口，返回 ``(tokens, 来源标签)``。

    优先级（高 → 低）：

    1. ``explicit`` —— 用户在该 provider 配置里声明的 ``context_window``；
    2. 实测记录 —— 本表里 provider 报错给出的真值；
    3. 静态推断 —— litellm ``model_cost`` 与内置家族表取较大值；
    4. 兜底默认 —— 远程端点 1M（2026 年主流旗舰档），本地推理端点 32K。

    ``explicit`` 与实测值都只作用于**记名模型**；静态推断不区分 base_url，
    因此仍可能对自建网关估错——这正是 1/2 两级存在的理由。
    """
    # 延迟导入：静态推断在 token_estimator，而它又通过本模块取实测值，
    # 模块级互相 import 会成环；函数内导入既避免环，也不影响调用频次（有缓存）。
    from src.core.token_estimator import (_DEFAULT_CONTEXT_WINDOW, _LOCAL_CONTEXT_WINDOW,
                                          _static_context_window)

    declared = _positive_int(explicit)
    if declared:
        return declared, "user-declared"

    learned = _positive_int(get(base_url, model_name).get("context_window")
                            if model_name else None)
    if learned:
        return learned, "learned"

    static = _static_context_window(model_name)
    if static:
        return static, "static"
    if is_local_endpoint(base_url):
        return _LOCAL_CONTEXT_WINDOW, "default-local"
    return _DEFAULT_CONTEXT_WINDOW, "default"


def _positive_int(value: Any) -> int:
    """宽松取正整数（``"128000"`` / ``128000`` 都认；否则 0）。"""
    if value in (None, ""):
        return 0
    try:
        number = int(float(str(value).strip()))
    except (TypeError, ValueError):
        return 0
    return number if number > 0 else 0


# ---------------------------------------------------------------------- #
#  视觉能力（图片输入）
# ---------------------------------------------------------------------- #
def _coerce_bool(value: Any) -> Optional[bool]:
    """把 ``yes/no/auto/True/False`` 收敛成三态；``auto`` 与空值返回 None。"""
    if isinstance(value, bool):
        return value
    text = str(value if value is not None else "").strip().lower()
    if text in ("yes", "true", "1", "on", "supported"):
        return True
    if text in ("no", "false", "0", "off", "unsupported"):
        return False
    return None


def record_vision_support(base_url: str, model_name: str, supported: bool,
                          source: str = "provider-result") -> bool:
    """记录"该模型能否接受图片输入"。

    ``source`` 是事实的来路：``provider-result``（发图成功/被 400 拒绝）、
    ``user-declared``（用户在设置页显式指定）。两者都写进同一张表，读取时用户
    声明优先——hand-edit 本文件等同于用户声明。
    """
    if not model_name:
        return False
    marked = bool(supported)
    changed = _update(base_url, model_name, {"supports_vision": marked}, source=source)
    if changed:
        logger.info("Model '%s': image input recorded as %s (%s).",
                    model_name, "supported" if marked else "unsupported", source)
    return changed


def cached_vision_support(base_url: str, model_name: str) -> Optional[bool]:
    """已记录/已声明的视觉能力；没有记录返回 None（未知，不是"不支持"）。"""
    value = get(base_url, model_name).get("supports_vision")
    return value if isinstance(value, bool) else None


def clear_vision_support(base_url: str, model_name: str) -> bool:
    """撤销某模型的视觉能力记录（回到"未知"）。

    只删 ``supports_vision`` 一个字段，同一条记录里的窗口/参数限制保持不动；
    删空后整条记录移除，能力表不留下无意义的空壳。
    """
    if not model_name:
        return False
    with _lock:
        data = dict(_load())
        key = capability_key(base_url, model_name)
        entry = data.get(key)
        if not isinstance(entry, dict) or "supports_vision" not in entry:
            return False
        entry = dict(entry)
        entry.pop("supports_vision", None)
        if {k: v for k, v in entry.items() if k not in ("source", "updated_at")}:
            entry["updated_at"] = datetime.now().isoformat(timespec="seconds")
            data[key] = entry
        else:
            data.pop(key, None)
        _write(data)
        return True


@lru_cache(maxsize=1024)
def _static_vision_support(model_name: str) -> Optional[bool]:
    """LiteLLM 静态推断；**只采信 True**，False 与异常一律当作未知。

    假阴性有实测依据（见模块文档）：``gemini-2.0-flash`` 明明能读图却返回
    ``False``，带 provider 前缀时还会直接抛异常。宁可放行一次让 provider 裁决，
    也不要把可用能力判死。
    """
    name = str(model_name or "").strip()
    if not name:
        return None
    try:
        import litellm
    except ImportError:
        return None
    try:
        if litellm.supports_vision(model=name):
            return True
    except Exception as e:      # noqa: BLE001 - 未映射模型会抛，视作未知
        logger.debug("supports_vision(%s) unavailable: %s", name, e)
    try:
        info = litellm.get_model_info(name)
    except Exception:           # noqa: BLE001 - 同上
        return None
    if isinstance(info, dict):
        if info.get("supports_vision") is True:
            return True
        # 新表用模态列表描述输入能力，部分条目没有 supports_vision 键；
        # 与 token_estimator.media_capabilities 保持同一口径，避免
        # 界面显示"支持图像输入"而运行时却绕道多模态模型。
        modalities = info.get("supported_modalities")
        if isinstance(modalities, (list, tuple, set)):
            if any(str(item).strip().lower() == "image" for item in modalities):
                return True
    return None


def resolve_vision_support(model_name: str, base_url: str = "",
                           explicit: Any = None) -> Tuple[Optional[bool], str]:
    """合成"该模型能否接受图片输入"，返回 ``(supported, 来源标签)``。

    ``supported`` 为 ``None`` 表示**未知**，调用方应放行并让 provider 裁决，
    成功后用 :func:`record_vision_support` 回写；不要把它当作"不支持"。

    优先级（高 → 低）：

    1. ``explicit`` —— 用户在设置页或 provider 配置里的声明（``yes`` / ``no``）；
    2. 实测记录 —— 本表里发图成功或被 400 拒绝后回写的结论；
    3. 静态推断 —— LiteLLM（只采信 True）；
    4. 未知 —— 交给 provider。
    """
    declared = _coerce_bool(explicit)
    if declared is not None:
        return declared, "user-declared"

    learned = cached_vision_support(base_url, model_name)
    if learned is not None:
        return learned, "learned"

    static = _static_vision_support(model_name)
    if static is not None:
        return static, "static"

    return None, "unknown"


def clear_static_vision_cache() -> None:
    """模型元数据刷新后调用：丢弃 LiteLLM 静态视觉推断的进程内缓存。

    不清这一层，远程表里新增的 ``supports_vision: true`` 在本进程重启前都不会
    被看到；调用点是 ``token_estimator.refresh_litellm_model_map``。
    """
    _static_vision_support.cache_clear()
    logger.debug("Static vision support cache cleared.")
