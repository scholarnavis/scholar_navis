# AGENTS.md

本文件是进入本仓库的第一入口。目标是让协作者在不通读全仓的前提下，知道每个模块做什么、依赖什么、能提供什么能力、涉及哪些文件。

使用方式：

1. 先读「模块地图」定位到目标模块，再读该模块的「文件清单」确定具体文件。
2. 只读需要的文件片段，不要因为不确定而整文件通读或整目录扫描。
3. 改动前先读「单一事实源」与「已知坑」两节，多数改错都源于绕过了这两处约定。
4. 修改与验证遵循「快速修改与分级校验约定」：大文件局部替换、并发读改、按影响面运行 `tests/` 对应分模块测试。

---

## 1. 项目概览

Scholar Navis 是一个面向计算生物学与分子植物科学的本地化学术研究工作台、认证态浏览器副驾与标准 MCP Server。当前版本聚焦四条核心垂直主线（外围已下线 R 绘图工具池，通用 AI 生图/文生视频由 `feature_flags.MEDIA_GENERATION_TOOLS_ENABLED = False` 硬闸默认冻结）：

1. **浏览器扩展（Chrome/Edge MV3）引导与认证态采数闭环**：动态索引复杂生信数据库菜单/表单/iframe（适配 Drupal/Tripal 等），Shadow DOM 高亮引导与一键填值；复用用户浏览器 Cookie 抓取受保护数据集/表格/序列与正文直达沙盒工作区（`scratch/<tab>/inputs/`）。
2. **OA + 非 OA 机构全文同轮续跑与逐字证据门禁**：6 源文献聚合 + 上下文预算感知并行子 Agent 逐字筛选（`literature_batcher.py`）；付费墙论文触发 `fulltext_bridge` 同轮挂起，支持桌面弹窗或浏览器扩展一键提交认证态 PDF / 期刊正文 Markdown 唤醒续跑并持久化关联（`fulltext_store`），全部引用经 `EvidenceStore` 逐字校验与 `evidence_gate` 门禁审计。
3. **25 个原生生信/学术工具 + 开箱即用内置 Python（`matplotlib`）沙盒**：零延迟调用 NCBI + 13 个生物/化学数据库；沙盒内置 `matplotlib`（Agg/SVG）、`pillow`、`numpy`、`pandas`、`scipy`、`Biopython`，输出到 `NAVIS_OUTPUT_DIR` 的 PNG/SVG 图表自动去重并内联呈现在聊天气泡与扩展抽屉中。
4. **标准 MCP Server（`--mcp-server` stdio + `/mcp` HTTP）**：将 25 个学术/生信工具、本地非 OA 全文 PDF 库、浏览器采数工作区与逐字证据校验暴露给 Cursor / Antigravity / Windsurf 等外部 Agent（代码层面通过 `claude_guard.py` 全面禁止 Claude/Anthropic 模型、端点与客户端）。

- Python 版本：3.12（`pyproject.toml` 限定 `>=3.12, <3.13`）
- 依赖管理：uv，`required-version = ">=0.13.0"`
- 入口：`main.py`（GUI、`--api-server` 与零 Qt `--mcp-server` 三种模式，另含冻结包 `--run-python-sandbox`）
- 打包：`build_app.py`（Linux 出源码包，Windows/macOS 出 PyInstaller 冻结包，已内置 `matplotlib` Agg/SVG 与 `src.api.mcp_server` 收集）
- 自动化测试：`tests/` 按 5 大业务域合并的 `unittest` 套件（117 项）+ `browser_extension/tests/` Node.js 套件（56 项），通过 `tests/run_tests.py` 一键多进程并行执行

---

## 2. 目录地图

```
main.py              应用入口，启动链与单实例锁
build_app.py         打包与发布
AGENTS.md            本文件
README.md / README_zh.md  对外中英文说明、核心能力与平台依赖
pyproject.toml       依赖、uv 配置、安全下限
src/core/            无 UI 的核心逻辑
src/core/academic/   LLM 可直接调用的学术与生物数据工具
src/core/agent/      Agent 运行时（plan → execute → observe）
src/task/            后台任务（QThread / 子进程）
src/tools/           UI 面板层，按侧边栏页组织
src/ui/              窗口外壳与组件
src/services/        少量跨层工具
src/api/             本地 HTTP API 与自测脚本
src/core/data/       随包内置的静态样例
Assets/              图标、SVG、前端 JS
build_support/       打包脚本、许可、发布
docs/                仅 4 张 README 配图，无文档
tests/               按模块拆分的 unittest 回归测试（可无头运行）
browser_extension/   Chrome/Edge MV3 科研网页操作引导扩展（Side Panel + DOM 高亮）
```

分层依赖方向：`src/ui` 与 `src/tools` 依赖 `src/task` 与 `src/core`；`src/task` 依赖 `src/core`；`src/core` 不反向依赖 UI。`src/api` 与 GUI 复用同一个 `ChatGenerationTask`，不另写一份管线；GUI 模式默认后台随启内嵌 HTTP 桥接（`api_server_auto_start`）并通过 `src/api/gui_chat_bridge.py` 与活动聊天标签页及浏览器扩展双向实时同步。

---

## 3. src/core 根目录

模块定位：全部业务逻辑的实现层，不含 Qt 界面代码，但大量使用 Qt 的 `QObject` 与信号。几乎所有模块都直接或间接依赖 `config_manager`。

### 3.1 平台基础与通用工具

| 文件 | 作用 | 关键入口 |
|---|---|---|
| `__init__.py` | 把 `platform_env.app_root()` 固化为 `BASE_DIR`，是可写数据根目录的唯一来源 | `BASE_DIR` |
| `platform_env.py` | 跨平台预检与原语唯一来源：Qt 缺库提示、WebEngine/NixOS 重启、可写根与只读资源根、无窗口标志 | `app_root`、`os_family`、`no_window_flags` |
| `version.py` | 版本号与发布通道判定 | `__version__`、`is_newer_version` |
| `output_paths.py` | 用户可见产物目录（R 图、生成图、生成视频），带可写性探测与 /tmp 兜底；视频单独成目录，避免与图片共用清理策略 | `plot_output_dir`、`generated_image_dir`、`generated_video_dir` |
| `file_types.py` | 扩展名到文件类别的唯一清单，供引用路由、附件校验、查看器共用 | `IMAGE_EXTS` |
| `image_utils.py` | 图片 MIME 推断、data URL 编码、单图体积上限 | `guess_mime`、`encode_data_url` |
| `lang_detect.py` | 输入语种粗判，用于回答语言与翻译策略 | `detect_primary_language` |
| `network_worker.py` | 网络底座：浏览器头、健壮 Session、全局限速、鉴权熔断、后台 worker、走网络端点的 embedding/rerank | `create_robust_session`、`GlobalRateLimiter` |
| `oa.py` | 开放获取全文探测与可下载 PDF 定位 | `OAFetcher` |
| `rss_paths.py` | RSS 订阅清单与文章缓存落盘路径 | `RSS_CACHE_FILE`、`RSS_FEEDS_FILE` |
| `email_check.py` | 邮箱校验，满足 NCBI 邮箱要求 | `verify_email_robust` |
| `safe_io.py` | 文件读写基础设施的唯一实现：原子写（临时文件 + fsync + 替换）、损坏文件隔离、不可信来源的安全落盘 | `atomic_write_json`、`quarantine_corrupt`、`ensure_within`、`safe_child_name` |
| `workspace_files.py` | 对话级沙盒文件读写唯一入口：结果文件 `outputs/<标签名>/` 与中间草稿 `scratch/<标签名>/` 隔离，严格禁止绝对路径、`..` 与符号链接逃逸，输出可直接点击的 `file://` 链接 | `write_file`、`read_file`、`list_files`、`resolve_sandbox_path`、`import_file` |
| `python_sandbox.py` | 对话级沙盒 Python 3 子进程执行器：资源上限与 `ulimit`、私有 `TMPDIR`、无头 `MPLBACKEND=Agg`；内置 `matplotlib`/`pillow`/`numpy`/`pandas`/`scipy`/`Biopython` 并探测本机生信包，在 `scratch/<标签名>/` 运行后扫描 `NAVIS_OUTPUT_DIR` 新产出标注 `is_image` 与 `markdown_link`，由 `AgentRuntime` 自动同 stem 去重内联渲染进聊天气泡（兼容冻结包 `--run-python-sandbox`） | `run_workspace_python`、`resolve_python_runtime`、`describe_runtime_for_prompt` |
| `bio_shell_sandbox.py` | 本机生信 CLI 工具探测与工作区 Shell/PowerShell 脚本执行器：扫描 50+ 生信工具（BLAST+/samtools/bcftools/plink/seqkit/mafft/iqtree 等）与 conda/mamba 路径；在 `scratch/<标签名>/` 中运行 `.sh`/`.ps1` 脚本（硬拦截毁灭性系统命令、超时杀进程树）或仅保存可复现脚本到 `outputs/<标签名>/` 交付用户 | `detect_installed_bio_tools`、`run_workspace_shell`、`check_script_safety` |
| `external_write_bridge.py` | 工作区外本地文件安全写入逐次审批通道（零持久授权缓存、FIFO 排队、桌面弹窗 + HTTP API 同步）：展示「发起程序 / 目标位置（新建或覆盖）/ 写入内容预览与 SHA-256」三要素并硬拦截系统与凭据目录 | `inspect_write_request`、`execute_approved_write`、`begin`、`wait`、`signal`、`deny_all_pending` |
| `workspace_gc.py` | `scholar_workspace` 过期内容的保留策略与清理：证据链 TTL、未引用资产（按 `asset_links` 判定）、迁移备份、旧快照、AI 中间目录 `scratch/` TTL、Chromium 缓存（不动 `outputs/`）。启动后台执行并节流，删除失败只降级为日志 | `collect`、`run_in_background`、`policy` |

### 3.2 配置、密钥与开关

依赖 `BASE_DIR`，被全仓依赖。

| 文件 | 作用 | 关键入口 |
|---|---|---|
| `config_manager.py` | 全局配置单例，托管 settings / mcp_servers / llm_config / external_models / webdav_sources 五份 JSON，负责内存含密钥、落盘拆明文的边界与环境变量注入 | `ConfigManager`、`apply_env_vars` |
| `secrets_store.py` | 「哪些字段算密钥」的唯一事实来源，拆分与合并两侧都只在这里；四个分区 settings / llm / mcp / webdav | `split_settings`、`merge_settings`、`split_webdav`、`merge_webdav` |
| `config_bundle.py` | 配置束的构造口径（本地导出与 WebDAV 上传共用），含技能压缩与有上限解压；模型表作为远程元数据随包迁移（导入侧只接受更新版本）；另提供两段自检：`audit_roundtrip` 比对内存结构（导出包字段完整），`audit_disk_roundtrip` 在临时目录真写真读（覆盖原子写、密钥分文件、明文无密钥残留与 0600 权限） | `build_bundle`、`decompress_limited`、`audit_roundtrip`、`audit_disk_roundtrip` |
| `webdav_backup.py` | WebDAV 协议客户端、远端备份命名与恢复暂存位置；密码只在内存使用 | `WebDAVClient`、`backup_file_name` |
| `encryption_service.py` | 加解密，生产用途只剩口令型配置导入导出，其余为带删除条件的兼容层 | `SystemEncryptionService` |
| `skill_store.py` | 外部技能源码读写口径，现行明文 `.py`，兼容只读 `.enc` | `read_skill_source` |
| `security_analyzer.py` | AST 静态给技能脚本打分。注意：当前无任何 import 引用，实际生效的是 `ui/components/dialogs/mcp_skill_dialogs.py` 内的同名类，改动前先确认是否死代码 | `SkillSecurityAnalyzer` |
| `feature_flags.py` | 界面功能开关与工具池硬闸唯一来源：关闭界面开关只隐藏入口不改管线；`MCP_SERVER_TOOLS_ENABLED` 与 `MEDIA_GENERATION_TOOLS_ENABLED`（默认关闭，冻结通用生图/文生视频工具以聚焦科研主线）前后端同时生效 | `TOOLS_FILTER_CHAT_ENABLED`、`MCP_SERVER_TOOLS_ENABLED`、`MEDIA_GENERATION_TOOLS_ENABLED` |

### 3.3 LLM、模型能力与本地推理

关键约束：`token_estimator` 顶层不得反向 import `model_capabilities`，否则循环导入。

| 文件 | 作用 | 关键入口 |
|---|---|---|
| `llm_impl.py` | LLM 调用主实现，兼容 OpenAI 协议的流式与非流式、think 块分流、参数按能力裁剪、上下文溢出检测、翻译缓存、AI 生图与文生视频（视频为异步：提交→轮询→下载→落盘）。改动同时影响聊天、Agent、翻译、生图、视频五条链路 | `OpenAICompatibleLLM`、`is_context_overflow_error` |
| `gemini_impl.py` | Google Gemini 原生 SDK（`google-genai`）独立集成：原生端点判定、流式/非流式对话与思考块、`thought_signature` 往返、Nano Banana/Imagen 生图、Gemini Omni Interactions API & Veo 生视频、原生模型拉取与限额探测；兼作通用、Gemini 与 DeepSeek 原生生成参数（`generation_params`）及对话自述提示词的单一事实源 | `GeminiNativeAdapter`、`is_native_gemini_endpoint`、`is_deepseek_endpoint`、`sanitize_generation_params`、`describe_generation_params_for_prompt` |
| `deepseek_tools.py` | DeepSeek 官方工具端点客户端（`POST /v1/tools/search`、`POST /v1/tools/fetch`、`POST /v1/tools/ocr`），供 `web_tools.py` 网页搜索/Markdown 抓取与 `pdf_text.py` 扫描版/富版面 PDF OCR 识别优先调用并支持平滑降级 | `deepseek_web_search`、`deepseek_web_fetch`、`deepseek_ocr_file`、`is_deepseek_web_search_enabled`、`get_deepseek_ocr_mode` |
| `llm_errors.py` | 错误归一化为 `{title, body, details}` 并产出内联错误标记 | `friendly_payload`、`error_marker` |
| `model_capabilities.py` | 上下文窗口、输出上限、不支持参数、视觉输入的唯一合成点，落盘 `config/model_capabilities.json`。调用方只查这里，不要自行推断；视觉能力只采信"用户声明 / 实测 / LiteLLM 的 True"，未知放行。`probe_provider_limits` 一次请求（Ollama `/api/show` 或 OpenAI 兼容 `/models`）同时取上下文与输出上限，字段有值才出现在返回 dict | `resolve_window`、`resolve_vision_support`、`probe_provider_limits`、`record_max_output_tokens`、`record_unsupported_param` |
| `token_estimator.py` | token 估算与上下文预算推导；LiteLLM 模型元数据（上下文窗口、视觉、生图/视频条目）的完整表拉取、逐键合并、完整性校验与 v2 缓存，启动时后台刷新，网络失败只用本地表；版本 sidecar（时间戳/条目数/内容摘要）供设置页显示与配置束迁移，导入只接受更新版本。查表口径统一走 `_model_name_candidates`（原名 → 去 provider 前缀末段 → 归一化名）与 `_family_match`（末段归一化相等 → 同前缀 → 去分隔符整名相等），归一化只用于匹配、不改写配置（小写、`_`/`.` 归一为 `-`、去掉 `-latest`/`-preview`/`-stable` 与日期尾巴），命中后返回表里原始键、同族取最短键；`media_capabilities` 把条目归一成 6 项媒体能力（图像/视频/音频 × 输入/输出），新表用 `supported_modalities`/`supported_output_modalities` 描述输出模态，**没有** `supports_video_output` 字段；表里查不到时返回 `None`（未知 ≠ 不支持：界面显示"未知"，路由按"可能支持"先走主模型） | `estimate_tokens`、`derive_context_budgets`、`ensure_litellm_model_map_fresh`、`model_map_snapshot`、`apply_model_map_snapshot`、`litellm_model_entry`、`litellm_max_output`、`media_capabilities`、`MEDIA_CAPABILITY_KEYS` |

### 3.4 知识库、PDF 与全文

| 文件 | 作用 | 关键入口 |
|---|---|---|
| `pdf_text.py` | PDF 正文抽取唯一实现，markdown 失败降级按页纯文本 | `extract_pdf`、`probe_pdf` |
| `fulltext_store.py` | DOI 与本地 PDF 关联表，指纹与内容双级校验，校验失败即解除关联 | `resolve`、`link`、`unlink` |
| `fulltext_bridge.py` | 「同轮等待」通道：Agent 请求全文后挂起并登记论文元数据，支持桌面端弹窗或浏览器扩展经 HTTP API（`/api/chat/tabs/{tab_id}/fulltext/submit`）回填 PDF 或认证页全文后同轮续跑，外部解决时桌面端弹窗自动关闭 | `begin`、`wait`、`signal`、`list_pending`、`get_pending` |
| `fulltext_samples.py` | 开发者模式取全文自检的样例来源 | `resolve_samples` |
| `attachment_parser.py` | 聊天附件解析的唯一实现：PDF / DOCX / 文本，含体积页数上限、编码探测、内容指纹缓存与过期清扫；同一文件按路径加锁去重，`prewarm` 在选完附件的空档提前解析 | `extract`、`prewarm`、`trim_total`、`cache_root` |

### 3.5 R 引擎与绘图

| 文件 | 作用 | 关键入口 |
|---|---|---|
| `r_engine.py` | Rscript 定位，用户指定优先，惰性检测并缓存，线程安全单例 | `REngine` |
| `r_env.py` | R 包私有库布局与 `R_LIBS_USER` 注入点，流式装包 | `child_env`、`install_packages` |
| `r_runtime.py` | 按需下载 conda-forge 私有 R 运行时，装完实跑验证 | `create_runtime`、`runtime_ready` |
| `r_sandbox.py` | 绘图子进程隔离：ulimit、私有 TMPDIR、`--vanilla`、失败原因翻译 | `plot_argv`、`describe_failure` |
| `plot_engine.py` | R 绘图流水线：数据落 CSV、生成 R 代码、单次调用、收集 SVG/PNG/PDF | `PlotEngine` |
| `plot_styles.py` | 出版级图表外观注册表，LLM 描述与 R 代码共用的唯一事实源 | `resolve_style`、`theme_block` |

### 3.6 证据、引用与提示词

这一组决定输出质量口径，同一规则不允许在两处各写一份。

| 文件 | 作用 | 关键入口 |
|---|---|---|
| `evidence.py` | 会话级逐字证据库，snippet 经归一化后做子串校验，保证引用原文一致 | `EvidenceStore`、`is_usable_source_text` |
| `evidence_gate.py` | 证据门禁，同一份 `unsupported_targets` 同时供给补来源轮与未核实标记 | `unsupported_targets`、`apply_evidence_gate` |
| `provenance.py` | 追加式证据链记录，可选 JSONL 落盘 | `ProvenanceCollector`、`get_collector` |
| `prompt_rules.py` | 跨处复用的提示词规则块唯一来源，其他提示词只能拼装这里的常量；含用户可编辑系统提示词的出厂版本与解析/归一 | `DEFAULT_SYSTEM_PROMPT`、`resolve_system_prompt`、`normalize_system_prompt`、`CITATION_TOKEN_RULE` |
| `references.py` | 参考文献注册表：编号分配、`ref://` token、页脚渲染、悬停卡数据 | `ReferenceRegistry`、`citation_token` |
| `think_tags.py` | 思维链标记唯一解析口径，支持整段 strip 与流式 splitter | `ThinkStreamSplitter`、`strip` |
| `tool_call_leak.py` | 文本形态工具调用的唯一处理口径，展示侧从严剥离、执行侧从宽提取 | `ToolCallStreamFilter` |
| `follow_ups.py` | 回复末尾追问建议块的稳健分离 | `split_follow_ups` |
| `web_guide_sync.py` | 浏览器引导上下文持久化格式化、引导计划与 Markdown 混合解析及渲染 | `format_web_context_for_prompt`、`parse_web_guide_plan`、`render_plan_markdown` |

### 3.7 会话、归档与书签

| 文件 | 作用 | 关键入口 |
|---|---|---|
| `chat_store.py` | 对话与归档共用的 SQLite schema 与读写口径，超长正文 zlib 压缩，资产内容寻址 | `connect`、`put_tab`、`read_tab` |
| `chat_session.py` | 多标签页自动快照，轮次边界整页覆盖、流式半成品节流落盘、flush 钩子 | `save_tab`、`save_inflight`、`flush_hooks` |
| `chat_archive.py` | `.schat` 单文件归档读写，兼容旧 ZIP/JSON；导入时把消息里的旧路径（结构化字段、正文裸路径、`file://`、组件标记）全部改写到本机副本 | `write_archive`、`read_archive`、`remap_attachment_paths` |
| `chat_assets.py` | 对话资产内嵌策略与体积上限，超限只留占位符与原因码；收集范围含正文里裸写的工作区产物 | `plan_assets`、`store_blob`、`collect_paths` |
| `workspace_refs.py` | "哪些文件算本次对话用到的 workspace 产物"的唯一判定：目录清单、`file://` 归一、正文路径提取。导出收集与导入改写共用，不要另写前缀比较 | `artifact_roots`、`is_artifact`、`artifacts_in_text` |
| `chat_typography.py` | 聊天气泡排版参数规格，配置键名唯一生成处，UI 与落盘共用 | `PARAM_BY_NAME`、`config_key`、`heading_metrics` |
| `bookmarks.py` | 书签数据模型与锚点重定位，纯函数算滚动条标注 | `make_bookmark`、`find_anchor`、`layout_marks` |

### 3.8 任务、信号、日志与注册中心

| 文件 | 作用 | 关键入口 |
|---|---|---|
| `core_task.py` | 后台任务框架：`BackgroundTask` 双模式、`TaskManager` 队列与取消、子进程日志 IPC。是任务层与多数 UI 工具的统一入口 | `BackgroundTask`、`TaskManager`、`TaskMode` |
| `signals.py` | 全局 Qt 信号总线单例，跨层通信唯一通道 | `GlobalSignals`、`global_signals` |
| `logger.py` | 日志装配：落盘、GUI 面板信号、Qt 消息处理器、faulthandler | `get_qt_log_handler` |
| `i18n.py` | 界面多语言，英文原串即键，切换需重启 | `tr`、`resolve_language` |
| `locales.py` | 译文静态表，刻意不用数据文件以适配冻结包 | `TRANSLATIONS` |
| `theme_manager.py` | 主题管理：QSS、图标、字体、Windows 标题栏深浅色 | `ThemeManager` |
| `mcp_manager.py` | MCP 客户端管理，stdio/SSE 会话、工具清单、同步调用、状态广播 | `MCPManager`、`call_tool_sync` |
| `skill_manager.py` | 技能注册中心，内置学术技能与外部导入技能，按类型注解生成 OpenAI schema。工具描述即模型每步都会收到的文本，只写调用契约（用途、参数、枚举、必填）；绘图样式与引用协议不在此复述，分别由系统提示词与 `prompt_rules` 单源提供 | `SkillManager`、`register_skill` |
| `academic_agent.py` | 兼容层，把 `src/core/academic/` 的函数全部 re-export，保持旧导入路径可用 | 见 `src/core/academic/__init__.py` |

---

## 4. src/core/academic

模块定位：LLM 可直接调用的工具函数池。工具名即函数名，schema 由类型注解自动生成。

依赖：`base.py` 在导入时即执行配置加载与网络环境设置，是全模块的引导层。

| 文件 | 作用 | 主要入口 |
|---|---|---|
| `base.py` | 共享基础设施：UDP 日志、凭据读取、`mcp_request` 统一请求与熔断、指数退避重试。不定义数据源抽象 | `get_setting_or_env`、`mcp_request`、`simple_retry` |
| `ncbi.py` | NCBI E-utilities 封装：序列、分类、组学数据、通用库检索 | `fetch_sequence_fasta`、`fetch_taxonomy_info`、`search_omics_datasets` |
| `literature.py` | 多库文献检索、引用图谱、OA 全文获取 | `search_academic_literature`、`traverse_citation_graph`、`fetch_paper_fulltext` |
| `bio_databases.py` | 13 个生物数据库查询：GBIF、KEGG、QuickGO、ChEMBL、UniProt、AlphaFold、PDB、PubChem/ChEBI、STRING、g:Profiler、MyGene、JASPAR、Ensembl | `query_uniprot_database`、`analyze_systems_network` 等 |
| `web_tools.py` | 通用网络能力：网页正文、搜索、维基 | `fetch_webpage_content`、`search_web` |
| `plotting.py` | 保留底层 R 绘图模块（当前未在 `SkillManager` / `ToolPool` 注册） | `plot_chart` |
| `__init__.py` | 统一 re-export 全部对外函数 | `__all__` |

新增文献数据源的约定：在 `source` 字面量与 `wanted` 组装处登记，新增 `_parse_X()` 返回同构记录 dict，在 `_query_db` 加分派并共用 `global_rate_limiter`，异常自行吞掉返回空列表。若要暴露成独立工具，还需在 `__init__.py` 的 `__all__`、`academic_agent.py` 转发清单、`skill_manager.core_tools` 三处登记。

---

## 5. src/core/agent

模块定位：单轮对话内的 Agent 执行器。不碰 UI，输出通过注入的回调。

| 文件 | 作用 | 关键入口 |
|---|---|---|
| `runtime.py` | Agent 主循环，驱动多轮工具调用、分派、引用收集、流式出图、文生视频、上下文溢出降级。分派顺序为内置工具、本地 Skill、MCP；媒体生成走 `_media_llm(capability)`：主模型在 LiteLLM 元数据里支持该能力就用主模型（保证产物接回主对话），否则用设置里的多模态 provider，未配置再回落主模型；调用出错时 `_generate_media` 换多模态模型重试一次 | `AgentRuntime.run` |
| `tool_pool.py` | 一次请求的工具池组装：学术工具（按合并后的核心分类筛选）→ 科研常驻工具（`ask_user` / `suggest_follow_ups` / `cite_references` / `request_fulltext` / 工作区文件与 `run_workspace_python` / `check_installed_packages`）；`generate_image` / `generate_video` 受 `MEDIA_GENERATION_TOOLS_ENABLED` 硬闸控制默认不进池。`ChatGenerationTask` 与开发者页 Tool Pool 自检共用，顺序即模型看到的顺序，调整它属于行为改动 | `build_tool_pool`、`ToolPool`、`ALWAYS_TOOL_KEYS`、`MEDIA_TOOL_KEYS` |
| `literature_batcher.py` | 上下文预算感知的并行文献子 Agent 筛选器：将大批量检索结果分批并行审读、抽取 10–40 词逐字引文与 `needs_fulltext` 标记，并用权威记录重锚定 DOI / `citation_token` | `review_literature_results`、`derive_batch_limits` |
| `planner.py` | 意图分析与语义聚焦提示，不裁剪工具 | `IntentPlanner.plan` |
| `decomposer.py` | 深度模式拆分子任务 | `TaskDecomposer.decompose` |
| `synthesizer.py` | 深度模式合成多路子任务结果并包装引用 | `Synthesizer.synthesize` |
| `skill_registry.py` | 为每个 Skill 生成自描述元数据 | `SkillRegistry.build` |

依赖注入：`main_llm`、`skill_manager`、`mcp_manager`、`planner`、`cite_collector`、`log_fn`、`plot_registry`、`reference_registry`、`evidence_store`，运行期再注入 `fulltext_waiter`。

与任务层的衔接：`src/task/chat_tasks.py` 的 `ChatGenerationTask` 组装工具清单并构造 `AgentRuntime`，深度模式为每个子任务新建一个 runtime 并行执行，再由 `Synthesizer` 合成。

---

## 6. src/tools

模块定位：侧边栏每个页面对应一个 UI 面板，面板再组合 mixin。注意这里有两套「工具」概念，不要混淆：`BaseTool` 是 UI 面板，LLM 可调用的工具在 `skill_manager` 注册。

| 文件 | 作用 |
|---|---|
| `base_tool.py` | 所有面板的抽象基类，只需实现 `get_ui_widget()` |
| `chat_tool.py` | 对话助手页容器，管理多标签页 |
| `chat_conversation.py` | 单个会话页，组合 7 个 chat mixin |
| `chat_input_widgets.py` | 输入区控件：附件 chip、拖放、自适应文本框 |
| `settings_tool.py` | 全局设置外壳，组合 8 个 section mixin |
| `log_tool.py` | 系统日志面板 |
| `about_tool.py` | 关于与版本信息（含第三方许可对话框） |
| `rss_tool.py` / `toolenv_tool.py` | 保留源码（已从主窗口侧边栏下线） |

`chat_mixins/`：`send_flow.py` 派发查询并启动后台任务，`response_flow.py` 流式渲染与收尾，`bubbles.py` 气泡与滚动，`search.py` 会话内搜索，`bookmarks.py` 书签，`attachments.py` 附件与导出，`session.py` 自动保存与恢复。

`settings_sections/`：`env_section.py` 环境与凭据，`prompt_section.py` 用户可编辑的系统提示词（含重置为出厂默认），`llm_section.py` 与 `llm_model_ops.py` 模型配置，`mcp_section.py` MCP 与技能管理，`fulltext_section.py` 已关联论文 PDF（DOI ↔ 本地文件），`backup_section.py` WebDAV 备份源与远端备份的上传/恢复，`save_flow.py` 保存流程，`transfer.py` 配置导入导出（含 RSS 订阅；不含 `fulltext_links.json` 这类本机路径数据，也不含 `webdav_sources.json`）。

新增面板：写一个继承 `BaseTool` 的类并实现 `get_ui_widget()`，然后在 `src/ui/main_window.py` 的 `tool_classes` 中加入三元组，并在 `icon_map` 补齐图标。

---

## 7. src/ui

模块定位：窗口外壳与可复用组件，不含业务逻辑。

| 文件 | 作用 |
|---|---|
| `main_window.py` | 窗口外壳：侧边栏与堆叠页、懒加载面板、主题套用、跨面板路由、启动检查、退出时持久化会话。自身不 import 任务层 |
| `components/` | 见下 |

`components/` 分组：

- 聊天与消息渲染：`chat_bubble.py`（单条消息渲染与交互，含卡片标记抽取与 `CodeBlockWidget` 代码块语言头/仅复制正文）、`text_formatter.py`（Markdown 到富文本的唯一渲染管线）、`chat_tabs.py`（对话标签栏，只发信号不认业务）、`card_registry.py`（卡片标记协议与快照恢复）、`pill_button.py`（追问建议）、`error_panel.py`（统一错误面板）
- 输入与选择：`combo.py`（`BaseComboBox`：`searchable=True` 让控件本身可编辑带光标；`popup_search=True` 只在弹层内放过滤框、控件保持不可编辑，两者互斥；`max_popup_height` 限制弹层高度；`flat=True` 给表格/工具栏内的下拉用，不画自边框底色。全仓下拉一律用它，不要再用原生 `QComboBox`。`showPopup` 统一为「贴控件下沿向下展开 + 从第一项开始 + 高度按**实际可见行数**（过滤后的行数）定，上限 `MAX_VISIBLE_ROWS`，超出走滚动条」，行数变化时（含弹层内搜索）同步重算高度：**`view` 与容器都要定高**（只压容器会把滚动条挤到容器外裁掉，表现是"项全在、不能滚"），高度按可见行**逐行累加**（优先 `visualRect` 的真实像素高，未布局才退回 `sizeHintForRow`，并留 2px 余量），要求可见项数不超上限时 `verticalScrollBar().maximum() == 0`，并给 view/viewport/弹层容器装 `eventFilter` 吞掉滚轮（只靠 `sb_max == 0` 不够，1px 余量也会让滚轮把内容顶出可视区），并在 `showPopup` 后的下一拍再校准一次（Qt 重排会覆盖首次设置）；滚动条只在装不下时出现，否则强制 `ScrollBarAlwaysOff`，不要画空转滚动条；同时把 Qt 自带的 `QComboBoxPrivateScroller`（弹层顶部/底部的上下三角箭头）压成零高并隐藏，它会挤占列表高度、点一下滚一屏——两项的列表不会被撑到十行高，Qt 的 `maxVisibleItems` 在自定义 view 下也压不住容器）、`kb_combo.py`、`model_selector.py`（`capability_summary_html` 渲染两行能力：输入一行、输出一行，`CAPABILITY_LABELS` 定顺序；对话界面传入回退模型名以标注"由谁负责"，设置页留空只陈述能力）、`param_editor.py`、`HoverRevealLineEdit.py`、`copy_button.py`、`search.py`
- 对话框：`dialog.py` 兼容层、`dialogs/` 子包（`base.py` 基类：`resizable=True` 时内容进 `QScrollArea`，窗口可拖动缩放，初始高度由 `height=` 预算封顶（0 = 按内容，仍受屏高 85% 限制），内容超出交给滚动条；`add_button` 按 `sizeHint` 给按钮最小宽度，`common.py` 通用框、`about_dialogs.py`、`backup_dialogs.py`、`feed_dialogs.py`、`kb_project_dialogs.py`、`mcp_skill_dialogs.py`、`r_env_dialogs.py`、`chat_typography_dialog.py`）。`dialogs/__init__.py` 用 PEP 562 惰性再导出，避免启动期拉起重依赖
- 文档查看：`pdf_viewer.py`、`text_viewer.py`、`document_search.py`、`mermaid_viewer.py`、`source_code_viewer.py`、`fulltext_request.py`、`image_viewer.py`、`file_dialogs.py`
- 可视化与卡片：`plot_plan_card.py`、`r_plot_card.py`、`deep_plan_card.py`、`ask_user_card.py`
- 通用：`toast.py`、`RotatingSpinner.py`、`bookmark_ui.py`、`developer_dialog.py`、`litellm_config_dialog.py`（开发者工装：按名称检索任意模型，分 Overview / Capabilities / Other metadata 三组摊开条目；媒体能力走 `media_capabilities` 推导，视频/音频输出由 `mode` 与 `*_modalities` 得出，只读）、`citation_popup.py`、`system_notify.py`（系统通知唯一入口，不抢焦点）

三个高风险大文件的边界：

- `developer_dialog.py` 是测试工装，不是产品 UI，由 About 页版本号连点 5 次进入。自检按钮按组登记（`_btn_groups`），列数在 `resizeEvent` 里按内容区实际宽度重算，上限由 `_button_grid(cols=)` 指定；对话框最小宽度只保证最宽单个按钮放得下，不要再用 `setFixedWidth` 锁宽。它直接 import 任务层做真实链路验证，任何 core 或 task 的接口改名都会在这里集中报错。`Tool Pool`（含 `MCP_SERVER_TOOLS_ENABLED` 与 `MEDIA_GENERATION_TOOLS_ENABLED` 硬闸及 R 绘图残留清理检查）、`_test_python_plotting`（内置 `matplotlib` 真出 PNG+SVG 与内联去重预览，归属 `Tools & Media`）与 `Bridge & MCP Server`（非 OA 全文 HTTP 桥接 + 标准 MCP HTTP/stdio 端到端校验）均纳入 `Run All` 并发套件；`AI: Tool Selection` 会真实调用主模型核对工具路由（8 次小请求，独立按钮），`LiteLLM Model Config` 打开只读的模型检索窗口（表版本/条目数行 + 名称搜索候选 + 单模型完整能力条目），不写日志。输出区的复制与保存都经 `_log_bundle_text` 附带版本、平台与模型摘要，面板本身只显示日志。面板输出的落点只有 `_log` 一处：既写面板，也以 DEBUG 等级镜像到 `DeveloperMode` 日志（日志文件与系统日志面板）；每次点按钮都经 `_run_action` 先清空上一次输出
- `chat_bubble.py` 只管一条消息怎么显示以及交互后发什么信号，不做存储、不发网络请求、不定义卡片协议，但建卡逻辑仍在其中。
- `text_formatter.py` 是无状态排版管线，改动会同时影响聊天气泡、文本查看器、Markdown 导出三条链路。

排版参数全部来自 `src/core/chat_typography.py`，面板显示值、气泡渲染值、落盘键名必须同源，任何一处硬编码都会漂移。

---

## 8. src/task

模块定位：后台任务层。基类不在 `common_task.py`，而在 `src/core/core_task.py`。

任务约定：

- 继承 `BackgroundTask`，只实现 `_execute()`，构造函数签名固定为 `(task_id, task_queue, kwargs)`
- 不要 import 或触碰 Qt，任务可能跑在 spawn 出来的子进程里
- 反馈只用 `update_progress`、`send_log`、`stream_token`；长循环里插 `if self.is_cancelled()`
- `TaskManager` 是单任务模型，`start_task` 会先取消上一个任务，因此每个面板各持一个实例
- 网络 IO 与轻交互用 `TaskMode.THREAD`，吃 CPU、载模型、可能崩溃的用 `TaskMode.PROCESS`
- 大 payload 用 `{"_is_temp_file": True, "path": ...}` 交给后台反序列化

| 文件 | 作用 |
|---|---|
| `common_task.py` | 版本检查与模型完整性校验 |
| `chat_tasks.py` | 对话主管线 `ChatGenerationTask`，覆盖附件装载（含图片输入分流：主模型能读图直发、读不了由多模态模型转述、两者都没有则显式失败）、翻译策略、知识库检索与重排、深度研究、流式输出、引用定稿、证据链落盘；另有导出导入会话、图片下载、硬件状态任务 |
| `config_task.py` | 配置导入导出；`ExportConfigTask` 同时是 WebDAV 上传的序列化实现 |
| `backup_tasks.py` | WebDAV 备份清单、上传、下载恢复；上传任务继承 `ExportConfigTask` 以复用同一序列化口径 |
| `dialog_task.py` | MCP 连接测试与对话框任务薄壳 |
| `r_env_task.py` | R 包与运行时安装 |
| `rss_tasks.py` | RSS 抓取、检索、导入导出 |
| `s2_task.py` | 不是任务类，是 Semantic Scholar 限流与熔断单例 |
| `settings_tasks.py` | 设置页所有测试与探测动作 |

---

## 9. src/services 与 src/api

- `src/services/file_service.py`：纯静态工具，打开文件、定位目录、读取 docx 与文本。注意其文本解析与 `chat_tasks.py` 内的附件解析是两份重复实现，属待清理点。
- `src/api/api_server.py`：FastAPI 应用，OpenAI 兼容外壳 + 浏览器扩展同步/工作区导入 + 非 OA 全文回填桥接（`/api/fulltext/pending`、`/api/chat/tabs/{tab_id}/fulltext/{pending,submit,cancel}`）+ 标准 MCP Streamable HTTP 端点（`GET/POST /mcp`）。鉴权在 `api_server_key` 为空时不校验。
- `src/api/mcp_server.py`：标准 MCP Server（JSON-RPC 2.0，支持 `main.py --mcp-server` 零 Qt stdio 传输与 `api_server.py` `/mcp` HTTP 传输），采用「原子工具直调 + 高级研究委派」双层架构：供 Cursor / Antigravity / Windsurf 等外部 Agent 直接调用 25 个原生生信/学术工具、本地非 OA 全文 PDF 库（`navis_*_local_fulltext`）、浏览器采数工作区（`navis_*_workspace_file*`）及逐字证据校验（`navis_verify_verbatim_evidence`），同时支持通过 `navis_run_research` 将深度多路子任务研究、并行文献批审、沙盒 Python/`matplotlib` 分析出图与全链路证据门禁委派给 Scholar Navis 内部管线（GUI 在线走 `GuiChatBridge`，无头走零 Qt `ChatGenerationTask` 且自动确认深度计划），并在协议层拒绝 Claude/Anthropic 客户端。
- `src/api/api_diagnostic_tool.py`：独立 CLI 自测脚本，含端点健康检查与 SSE 对话回放，可作手工验证入口。
- API 模式只能通过 `main.py --api-server` 启动，GUI 内无开关，且与 GUI 共享单实例锁。

---

## 10. 启动与打包

`main.py` 的关键顺序：配置 Qt 环境变量 → 平台预检与可能的接管重启 → 异常钩子 → `spawn` 启动方式 → 图形会话与提权检查 → 创建应用与单实例锁 → 日志与主题 → 启动 worker 分阶段预热 → 建主窗口 → 延迟触发首次运行检查与 MCP 引导。

两条必须遵守的线程约束：`GlobalSignals()` 必须在主线程创建；`HardwareInitTask` 必须由主线程发起。原因都是 `QTimer` 与 `QObject` 的线程亲和性。

`build_app.py`：Linux 走源码包白名单复制并附带 `run.sh`，Windows 与 macOS 走 PyInstaller `--onedir`。惰性导入的模块必须显式 `--collect-submodules`，否则静态分析发现不了。构建期有多处硬校验，缺资源直接失败而不是产出残缺包。

---

## 11. 单一事实源

改动下列内容必须同步所有引用点，不允许在各处各写一份：

| 事实 | 唯一来源 | 同步要求 |
|---|---|---|
| 可写数据根目录 | `platform_env.app_root()` | 影响配置、日志、模型缓存、输出、工作区 |
| 配置字段与密钥清单 | `config_manager` + `secrets_store` | 改字段名要同时改密钥键清单；新增密钥型配置必须同时在 `_EMPTY_BUNDLE` 加分区 |
| 配置束的构成与序列化 | `config_bundle.build_bundle` | 本地导出与 WebDAV 上传共用；新增可迁移配置只能加在这里 |
| 上下文窗口与参数支持 | `model_capabilities` | 业务侧一律只查，不自行推断。设置页 Detect 的取值优先级为 `probe_provider_limits`（provider 元数据）> LiteLLM 表 > 留空，两项（context / max output）各自独立判定，任一来源命中即可回填 |
| 扩展名分类 | `file_types.py` | 引用路由、附件校验、查看器三方共用 |
| 提示词规则块 | `prompt_rules.py` | 其他提示词只能拼装常量；模型可见的系统提示词一律纯文本，不用 `#`、`**` 等 Markdown 标记 |
| 模型每步可见的工具描述 | `skill_manager.core_tools`、`agent/runtime._ALWAYS_TOOLS` | 只写调用契约（用途、参数、枚举、必填）。绘图样式与可选值在系统提示词的 DATA VISUALIZATION 段，引用协议在 `CITATION_TOKEN_RULE`，不要在工具描述里复述 |
| 工具是否进入模型工具池 | `agent/tool_pool.build_tool_pool`（组装与闸门）、`feature_flags.MCP_SERVER_TOOLS_ENABLED`（外部 MCP）、`feature_flags.MEDIA_GENERATION_TOOLS_ENABLED`（通用生图/视频硬闸）、`use_external_tools`（本地 Skill） | 组装只在 `tool_pool` 一处做；硬闸关闭时，组装与分派两侧都要拦住，不能只靠界面隐藏。改动后跑开发者页 `Tool Pool` 自检 |
| 对外 MCP Server 协议与暴露清单 | `src/api/mcp_server.py` | stdio（`main.py --mcp-server`）与 HTTP（`api_server.py` `GET/POST /mcp`）共用 `handle_jsonrpc_payload`、`list_mcp_tools`、`call_mcp_tool`；学术工具清单直接读取 `SkillManager`，不重复定义 schema |
| 系统提示词默认值与解析 | `prompt_rules.DEFAULT_SYSTEM_PROMPT` / `resolve_system_prompt` | `settings["system_prompt"]` 空串即跟随默认；主对话与深度模式合成两处注入都必须走 `resolve_system_prompt`，不得各自写兜底文本 |
| 证据门禁规则 | `evidence_gate.unsupported_targets` | 补来源与未核实标记必须同一份 |
| 引用编号与 token | `references.py` | 渲染、悬停卡、导出共用 |
| 卡片标记协议 | `ui/components/card_registry.py` | 建卡逻辑在 `chat_bubble`，协议只在这里 |
| 排版参数与配置键 | `chat_typography.py` | 面板、渲染、落盘同源 |
| 图表外观 | `plot_styles.py` | LLM 描述与 R 代码共用 |
| 依赖版本下限 | `pyproject.toml` | 验证过的安全下限，不要随手降低 |
| 配置与索引的落盘方式 | `safe_io.py` | 不要在各模块里另写 mkstemp + replace |
| 附件解析与缓存 | `attachment_parser.py` | 上限、编码探测、缓存键与清理都在这里 |
| 工作区产物归属 | `workspace_refs.py` | 归档收集与导入改写共用同一套"存在且在根下"的判定 |
| 会话库表结构版本 | `chat_store.SCHEMA_VERSION` | 改表结构必须同步 `_MIGRATIONS`，升级前自动备份为 `<库>.bak_v<旧版本>` |
| 工作区保留期限与清理规则 | `workspace_gc.DEFAULT_POLICY` | 各类内容的 TTL / 引用判定只写一份；用户用 `settings.json` 的 `workspace_gc_<key>` 覆盖，不要在别处另写清理循环 |
| 上下文预算 | `token_estimator.derive_context_budgets` | 工具结果、KB/附件、历史三项比例只能在这里改；合计约占窗口 21%（1M）到 51%（32K）。`kb_token_budget` 现为 4%，只服务附件正文，知识库份额已转给历史 |

---

## 12. 扩展指南

新增后台任务：在 `src/task/` 对应文件写 `XxxTask(BackgroundTask)`，只实现 `_execute()`，参数走 `kwargs`，需要环境隔离的在首行重建环境变量，返回 dict 作为 payload，调用方自建 `TaskManager` 并连接三个信号。

新增学术工具：在 `src/core/academic/` 对应模块写函数并补类型注解，在 `__init__.py` 的 `__all__` 与 `academic_agent.py` 转发清单登记，再在 `skill_manager.core_tools` 加函数与 `[Tags: ...]` 描述，schema 自动生成。

新增 UI 面板：继承 `BaseTool` 实现 `get_ui_widget()`，在 `main_window.tool_classes` 与 `icon_map` 登记。

新增配置项：在 `config_manager` 的默认 settings 加字段（不追加默认值会让旧配置缺键），若属密钥同步 `secrets_store`，界面入口加到 `settings_sections` 的对应 mixin，并在 `_load_current_settings` 回填、`save_flow` 收集两侧同时接线；最后到开发者页点一次 `Config Round-Trip` 确认导出导入无损。settings 是整份导出的，新增字段无需改 `config_bundle`，真正会漏的是界面回填与保存。

---

## 快速修改与分级校验约定

- **局部精准编辑**：大文件（如 `runtime.py`、`chat_bubble.py`、`locales.py`、`attachments.py`、`developer_dialog.py`）的小范围改动优先通过带唯一性断言的局部替换完成，不在不确定行内容时整文件读取或全量覆写。
- **并发与少轮次**：互相独立的读文件或独立模块编辑尽量同轮并发，减少串行工具往返次数。
- **测试合并与并行入口（`tests/`）**：
  - `tests/run_tests.py`：零依赖多进程并行测试入口（AST 极速发现 + 按模块亲和度与重型用例分片），单命令同时并行执行全部 Python（117 项）与浏览器扩展 JS（56 项）测试，支持 `-k <关键词>`、`--py-only`、`--js-only`、`-j <进程数>`；
  - `tests/test_chat_ui.py`：输入框拖拽调高、HITL 卡片、标签页锁定、文档/图片查看器、标签页与工作区 UX 规则；
  - `tests/test_core_platform.py`：原子写/SQLite/归档往返、i18n 译表、No-Claude 代码层拦截、格式化/工具池与模型/媒体路由；
  - `tests/test_bridges_and_api.py`：非 OA 全文桥接、工作区外只读审批桥接、本地媒体代理 API、MCP Server、扩展商店与网页引导双向同步；
  - `tests/test_literature_and_fulltext.py`：文献并行检索与上下文感知子 Agent 批审、透明非 OA 全文工具与长文裁剪；
  - `tests/test_workspace_and_python.py`：沙盒路径安全隔离与 Python/`matplotlib` 沙盒执行出图流水线。
- **分级校验**：
  - 默认先跑 `.venv/bin/python -m py_compile <改动文件>` + `.venv/bin/python tests/run_tests.py -k <相关关键词> --py-only`；
  - 全量验证直接跑 `.venv/bin/python tests/run_tests.py`（并行全量，约 5–6s；亦兼容标准 `QT_QPA_PLATFORM=offscreen .venv/bin/python -m unittest discover -s tests`）。

---

## 13. 已知坑

1. `security_analyzer.py` 无任何 import 引用，实际生效的是 UI 侧同名类，改动前先确认是否死代码。
2. `common_task.py` 名不副实，不含基类；`s2_task.py` 不含任务类。都只是放在该目录下。
3. `file_service.py` 与 `chat_tasks.py` 的附件解析重复，修改解析逻辑时要两处一起看，或先合并。
4. `token_estimator` 与 `model_capabilities` 存在方向性依赖约束，不要反向 import；模型表刷新后由 `clear_static_vision_cache()` 显式清视觉缓存，不要依赖进程重启。
5. LiteLLM 模型表只采信"完整表"：条目数低于本地表 60% 视为 CDN 截断并丢弃；合并必须逐键进行，`dict.update` 整条替换会抹掉上游缺失而本地已有的 `supports_vision` / `max_input_tokens`。缓存名为 `litellm_model_cost_v2.json`，版本信息在同目录 `litellm_model_cost_v2.meta.json`，改结构时要同步 `build_app.py` 的种子路径。配置束里的模型表只接受更新版本（`apply_model_map_snapshot`），不要改成无条件覆盖。
6. `dialogs/__init__.py` 与 `dialog.py` 是惰性再导出，静态分析找不到依赖，打包时必须显式收集子模块。
7. `docs/` 只有图片，没有文本设计文档；不要为了找文档去扫描 `docs/`。
8. 主界面已下线 `ImportTool`，但代码保留；多处硬编码侧边栏索引，0 是聊天、2 是设置。
9. 侧边栏面板是懒加载的，`main_window` 不会 import 任务层，从窗口往下找任务链路会断在 `ChatTool`。
10. 会话库升级是自动的：`create_database` 检测到旧版本会先把文件备份为 `<库>.bak_v<版本>` 再补列。回滚即用该备份覆盖回原文件；不要让迁移脚本绕过 `_MIGRATIONS`。
11. 日志写盘是异步的（`QueueHandler` + 后台线程），崩溃路径或优雅退出前必须调用 `logger.flush_logs()`，否则最后一段日志会丢。
12. 工具结果进入上下文有两道闸：单条按 `tool_result_chars` 截断，同轮多条按剩余 `tool_token_budget` 二次分配并降级为占位。新增工具时不要假设"返回多少就进多少"，把结果压到模型真正需要的字段。
13. 附件正文注入量用 `attachment_parser.MAX_TOTAL_CHARS` 固定上限；解析阶段的上限（40 万字符）只服务检索，不等于注入量。
14. 开发者页的 `Config Round-Trip` 只验证"落盘 → 导出 → 导入 → 读回"的值无损，验证不了界面是否回填/保存。新增配置项后仍要手动确认设置页能显示与写回，否则检查全绿但界面丢值。
15. 系统提示词里的 `### CONTEXT:` 不是排版，而是 `llm_impl` 裁剪上下文段的解析锚点（`marker = "### CONTEXT:"`）。其余段标题已改成纯文本，唯独这个不能动，改了就裁不掉旧上下文。
16. 工具描述在 Agent 的每一步都会被重新发送，不是每轮一次。把长说明写进 `core_tools` 的代价要乘以步数；样式、引用协议这类跨工具共用的文本应放在系统提示词或 `prompt_rules`。
17. 输入类控件的配色由 `ThemeManager.get_custom_qss()` 统一给出（`QLineEdit` / `QPlainTextEdit` / `QComboBox` 同一条规则）。控件自己 `setStyleSheet()` 会盖住全局规则，切主题时停旧配色（浅色界面里留个深色编辑框）；要单独配色就写进全局 QSS，或像 `BaseComboBox` 那样在 `theme_changed` 里重算。
18. Gemini 的 `thought_signature` 按 part 位置校验：原生响应的 `functionCall` 与服务端 `toolCall`/`toolResponse`（如 Google Search）必须按原顺序整体回放，把服务端 part 挪到函数调用之前会得到 HTTP 400（`google:search ... missing a thought_signature`）。因此适配器把整轮 parts 存进消息的 `_gemini_model_parts`，`_messages_to_gemini_payload` 优先原样回放；只有无原生 parts 的历史才走重建分支。
