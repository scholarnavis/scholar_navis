# Scholar Navis

[English](README.md) | **简体中文**

**面向生命科学的本地化科研工作台、认证态浏览器副驾与标准 MCP Server**

Scholar Navis 是一款基于 PySide6 构建的本地化桌面科研应用，配套 **Chrome / Edge Manifest V3 浏览器扩展**、**OpenAI 兼容本地 HTTP 桥接服务**与**标准 MCP Server（`--mcp-server` stdio + `/mcp` HTTP）**，专为计算生物学、生物信息学与分子植物科学打造。

与泛用云端 AI 聊天网页不同，Scholar Navis 聚焦于通用云端对话难以打通的四条硬核科研闭环：

1. **面向复杂生信数据库的认证态浏览器副驾**：面向菜单繁杂、表单晦涩的专业生物数据库（如 NCBI GEO/SRA、CottonGen、TAIR、Ensembl Plants、UniProt 及各类 Drupal/Tripal 门户），提供全站动态索引、Shadow DOM 聚光灯高亮引导与表单参数一键填值；并**复用浏览器自身 Cookie 登录态**，将受权限保护的数据表格、FASTA/GFF/VCF/CSV 下载文件与网页正文直接采集至本地沙盒工作区。
2. **OA + 非 OA 机构全文同轮续跑与逐字证据门禁**：聚合 6 大文献库并由上下文预算感知的并行子 Agent 逐字筛选；当推理中途命中付费墙论文时通过同轮挂起机制暂停（不丢失工作记忆），支持桌面端弹窗或**浏览器扩展一键提交认证态 PDF / 期刊网页正文**立即唤醒续跑，所有引文均经逐字证据库严格核验。
3. **25 个原生生信/学术工具 + 开箱即用内置 Python 沙盒与内联出图**：零延迟原生调用 NCBI 与 13 个权威生物/化学数据库；内置隔离 Python 3 沙盒与 **`matplotlib`**（`Agg`/`SVG`）、**`numpy`**、**`pandas`**、**`scipy`**、**`Biopython`**，生成的高 DPI PNG / 矢量 SVG 图表自动内联呈现在桌面端聊天气泡中并同步回浏览器扩展抽屉。
4. **标准 MCP Server，向外赋能外部 Coding Agent**：通过标准 JSON-RPC 2.0 MCP 协议（`uv run main.py --mcp-server` 或 `POST /mcp`），将 25 个学术/生信工具、本地已关联的非 OA 论文 PDF 库、浏览器认证态采数工作区与逐字证据校验能力直接开放给 **Cursor**、**Antigravity**、**Windsurf** 等受许可的外部 AI Agent。

---

## 核心能力

### 1. 配套浏览器扩展（Chrome / Edge MV3）—— 网页引导、认证态采数与非 OA 全文一键回填
- **零硬编码全站引导**（[`browser_extension/README.md`](browser_extension/README.md)）：动态扫描多级导航菜单与同域 `sitemap.xml`/BFS 页面，穿透主页面与 `iframe` 解析 `<form>`、`<select>`/`<optgroup>`（适配 Drupal/Tripal 生信门户布局），用通俗科研语言解释基因组版本等参数，并通过防样式污染的 Shadow DOM 聚光灯高亮与一键填值引导操作。
- **认证态数据集与表格采集**：自动嗅探生信下载链接（`.fasta`、`.gff3`、`.vcf`、`.bed`、`.bigwig`、`.tsv`、`.csv`、`.pdf`）、HTML 数据表格（一键转 CSV）、序列代码块以及科研编号（DOI、GEO、SRA、BioProject、Assembly、Ensembl、PMID），复用浏览器 Cookie 直接导入本地沙盒 `scholar_workspace/scratch/<对话>/inputs/`（经 `http://127.0.0.1:48600`）。
- **非 OA 论文全文一键回填**：当桌面端 Agent 在回答中途因付费墙挂起等待论文全文时，扩展侧边栏顶部会实时弹出**「非 OA 全文待补全」**横幅（即使正在流式生成中也会感知）。在已登录校园网/机构 VPN 的浏览器中点开论文页后，点击**「一键提交当前页」**即可将认证态 PDF 或清洗后的完整期刊正文 Markdown 回传至 `fulltext_bridge`，直接唤醒同轮续跑并自动关闭桌面端弹窗。
- **双向实时同步**：与桌面端共享同一份 SQLite 对话历史，支持独立开关「文献搜索工具」与「其他工具（生信/Python）」，实时流式输出思考过程与正文，并自动回传展示工作区产出文件与图表。

### 2. 可核验文献流水线、非 OA 全文桥接与逐字证据门禁
- **6 源文献聚合与并行逐字筛选**：单次调用聚合 OpenAlex、Crossref、PubMed、Semantic Scholar、arXiv 与 Europe PMC 并按 DOI/标题去重（`src/core/academic/literature.py`），并发探测 Europe PMC XML / 预印本 / OA PDF（`src/core/oa.py`）；大批量结果经上下文预算感知并行子 Agent（`src/core/agent/literature_batcher.py`）审读、抽取 10–40 词逐字引文并用权威记录重锚定 DOI 与引用 token。
- **同轮非 OA 全文会合与本地 PDF 关联记忆**：通过文件指纹 + 前 3 页 DOI/标题校验持久化 DOI ↔ 本地 PDF 映射（`src/core/fulltext_store.py`），同一论文只需提供一次，后续自动本地读取。缺正文时经 `src/core/fulltext_bridge.py` 按 FIFO 队列挂起并接受桌面弹窗或浏览器扩展交付，保留完整推理上下文。
- **逐字证据库与未核实门禁**：`cite_references` 提交的支撑原文均须通过 `src/core/evidence.py` 的 NFKC + 去 PDF 断词连字符逐字子串校验；含年份、基因符号或定量单位却缺少来源的段落会触发补来源轮，仍无法核实则显式标注 `（未核实）`（`src/core/evidence_gate.py`），配合交互式 `ref://` 引用悬停卡（`src/core/references.py`）与可选 JSONL 证据链落盘（`src/core/provenance.py`）。

### 3. 25 个原生生物、化学与学术工具
- **NCBI E-utilities**（`src/core/academic/ncbi.py`）：FASTA 序列获取、物种分类谱系查询、SRA/GEO 组学数据集检索及通用 NCBI 数据库摘要查询。
- **13 个集成生物与化学数据库**（`src/core/academic/bio_databases.py`）：**UniProt**（含 ID Mapping）、**AlphaFold**、**RCSB PDB**、**PubChem**、**ChEBI**、**ChEMBL**、**KEGG**、**QuickGO**、**STRING**、**g:Profiler**、**MyGene**、**JASPAR**、**Ensembl** 与 **GBIF**。
- **聚焦科研的工具池**（`src/core/agent/tool_pool.py`、`src/core/feature_flags.py`）：默认通过 `MEDIA_GENERATION_TOOLS_ENABLED = False` 硬闸冻结通用 AI 生图/文生视频工具，避免干扰科研工具路由（需要时可一键恢复）。

### 4. 开箱即用内置 Python 3 沙盒、内联 `matplotlib` 绘图与双区隔离工作区
- **隔离 Python 分析与可视化**（`src/core/python_sandbox.py`）：在受 POSIX `ulimit` 资源上限、私有 `TMPDIR`、固定 UTC / 单线程 BLAS 与无头 `MPLBACKEND=Agg` 隔离的子进程中运行脚本。开箱内置 **`matplotlib`**、**`pillow`**、**`numpy`**、**`pandas`**、**`scipy`** 与 **`Biopython`**，并自动探测本机 conda/venv 生信包（`seaborn`、`scanpy`、`pydeseq2`、`pysam` 等）。
- **聊天气泡自动内联出图**：脚本输出到 `os.environ['NAVIS_OUTPUT_DIR']` 的高 DPI PNG 与矢量 SVG 图表会自动按同 stem 去重，在桌面端聊天气泡中实时内联预览（支持点击放大），同时保留矢量图下载链接并同步至浏览器扩展「数据」抽屉。
- **双区沙盒工作区**（`src/core/workspace_files.py`）：
  - `scholar_workspace/outputs/<对话>/` —— 持久交付目录（图表、清洗表格、可复现脚本、报告），随 `.schat` 归档迁移且永不被自动清理。
  - `scholar_workspace/scratch/<对话>/` —— 中间草稿与浏览器采集的原始文件（`inputs/`），由 `src/core/workspace_gc.py` 按 TTL 自动清理。
  - 所有读写与导入均严格拦截绝对路径、`..` 路径穿越与符号链接逃逸，并由 `src/core/safe_io.py` 原子落盘。

### 5. 标准 MCP Server（stdio & Streamable HTTP），服务外部 AI Agent
- **把 Scholar Navis 接入你常用的 Coding Agent**（`src/api/mcp_server.py`）：
  - **stdio 模式**（`uv run main.py --mcp-server`）：零 Qt 导入、毫秒启动、所有内部日志与打印严格重定向至 `stderr` 保障 JSON-RPC 2.0 帧纯净，且不与桌面 GUI 争抢单实例锁。
  - **Streamable HTTP 模式**（`http://127.0.0.1:48600/mcp` 的 `GET / POST`）：直接复用桌面端实时会话、Bearer API Key 鉴权与浏览器采数工作区。
- **暴露的 MCP 工具**：全部 25 个内置学术与生信工具 + 6 个 Scholar Navis 专属护城河工具：`navis_list_local_fulltext`、`navis_read_local_fulltext`、`navis_list_browser_tabs`、`navis_list_workspace_files`、`navis_read_workspace_file` 与 `navis_verify_verbatim_evidence`。

### 6. 深度研究模式、多模型支持与可迁移归档
- **深度研究与人机协同卡片**：将复杂对比或综述问题拆解为多路并行子任务分别执行再汇总（`src/core/agent/decomposer.py`、`src/core/agent/synthesizer.py`）；通过 `AskUserCard` 与 `DeepPlanCard` 在关键歧义或计划确认处暂停并冻结状态入库。
- **OpenAI 兼容与 Google Gemini 原生 SDK**：同时支持各类 OpenAI 兼容 API（含本地 Ollama / vLLM，`src/core/llm_impl.py`）与 Google Gemini 原生 `google-genai` SDK（含 `thought_signature` 往返，`src/core/gemini_impl.py`），并通过 `src/core/model_capabilities.py` 与 `src/core/token_estimator.py` 自动管理上下文窗口、能力探测与预算裁剪。
- **SQLite 会话、`.schat` 归档与 WebDAV 备份**：多标签页自动快照（`src/core/chat_store.py`），`.schat` 单文件归档打包关联工作区资产并在导入时自动重映射本机路径（`src/core/chat_archive.py`），支持加密配置束导出导入与 WebDAV 远端备份（`src/core/webdav_backup.py`）。

---

## 系统架构

```mermaid
flowchart TB
    subgraph Clients["客户端与外部 Agent"]
        GUI["PySide6 桌面端 GUI\n(src/ui, src/tools)"]
        EXT["Chrome / Edge MV3 扩展\n(网页引导 / 登录态采数 / 非 OA 全文回填)"]
        AGENTS["外部 Coding Agent\n(Cursor / Antigravity / Windsurf)"]
    end

    subgraph Bridges["本地桥接 API 与标准 MCP 层 (src/api/)"]
        API["FastAPI 本地服务 (127.0.0.1:48600)\nOpenAI / 标签同步 / 工作区导入 / 全文桥接"]
        MCP["标准 MCP Server\n(--mcp-server stdio & POST /mcp)"]
        GCB["GuiChatBridge\n(桌面端双向实时同步)"]
    end

    subgraph Runtime["共享 Agent 与证据核验运行时"]
        TASK["ChatGenerationTask\n(src/task/chat_tasks.py)"]
        AGENT["AgentRuntime 与深度研究模式\n(src/core/agent/)"]
        LLM["多模型层\n(OpenAI 兼容 + 原生 Gemini SDK)"]
        GATE["逐字证据库、门禁与引用注册表\n(evidence / evidence_gate / references)"]
        FTB["同轮全文会合通道\n& 本地 PDF 关联库"]
    end

    subgraph Tools["垂直科研工具池"]
        LIT["6 源文献聚合、并行逐字筛选\n& OA / 非 OA 全文"]
        BIO["25 个原生生信/化学工具\n(NCBI + 13 个数据库)"]
        PY["内置 Python 3 沙盒\n(matplotlib PNG/SVG, pandas, Biopython)"]
    end

    subgraph Storage["本地优先持久化存储"]
        DB["SQLite 会话库 & .schat 归档"]
        WS["scholar_workspace/\noutputs/<对话>/ & scratch/<对话>/inputs/"]
        CFG["明密分离配置 (0600)\n(+ WebDAV 备份)"]
    end

    GUI --> TASK
    EXT <-->|"HTTP / SSE + 认证态采数"| API
    EXT -->|"一键回填非 OA PDF / 正文"| FTB
    AGENTS <-->|"JSON-RPC 2.0 (stdio / HTTP)"| MCP
    API <--> GCB
    GCB <--> GUI
    API --> TASK
    API --> MCP
    TASK --> AGENT
    AGENT <--> LLM
    AGENT --> Tools
    AGENT --> GATE
    AGENT <--> FTB
    MCP --> BIO
    MCP --> FTB
    MCP --> WS
    MCP --> GATE
    PY -->|"内联图表与交付产物"| WS
    GUI <--> DB
    GUI <--> CFG
```

---

## 隐私与安全模型

- **本地优先存储与密钥分离**：对话记录、工作区数据与本地配置均保存在本机可写目录（`platform_env.app_root()`）。API Key、WebDAV 密码等敏感凭据由 `src/core/secrets_store.py` 从明文配置 JSON 中分离并按 `0600` 权限原子落盘（`src/core/safe_io.py`）。
- **严格沙盒执行边界**：工作区文件工具（`src/core/workspace_files.py`）拦截所有绝对路径、`..` 穿越与符号链接逃逸；Python 沙盒以子进程资源上限与私有 `TMPDIR` 隔离运行。
- **后端完全由用户掌控**：所有 LLM 请求直连您自行配置的模型服务商或本地模型（如 Ollama / vLLM）；浏览器扩展首次启动需经显式隐私确认，仅向您选定的后端传输数据。

---

## 评测基准

将独立基础大模型与接入 Scholar Navis 学术工具底座的系统进行定量对比，结果显示引用准确率、生物实体提取精度与端到端研究效率均获得显著提升：

### 1. 文献检索准确率
![](./docs/Figure_Literature_Retrieval_Evaluation.png)

独立基础大模型存在严重的引用幻觉（经核验的检索准确率低于 10%）。借助 Scholar Navis 的真实工具调用与严格来源核验，前沿模型的文献检索准确率提升至 90% 以上（$P \le 0.001$）。

### 2. 生物实体提取精度
![](./docs/Figure_Precision_in_Biological_Entity_Extraction_Evaluation.png)

将查询直接锚定至权威生物数据库原始记录，可将序列、功能注释与互作网络等实体的提取精度从 30%–60% 提升至 60%–90%。

### 3. 端到端研究效率
![](./docs/Figure_End-to-End_Efficiency_Evaluation.png)

在多源生物信息整理任务（人工平均约 870 秒）中，Scholar Navis 在保持事实严谨性的同时显著压缩了整体耗时。

---

## 仓库目录结构

| 路径 | 说明 |
| :--- | :--- |
| `main.py` | 应用主入口（桌面 GUI、`--api-server`、零 Qt `--mcp-server` stdio 服务，及冻结包 `--run-python-sandbox`） |
| `src/core/` | 无 UI 核心逻辑：LLM/Gemini 客户端、能力与预算估算、证据与引用、`fulltext_bridge`/`fulltext_store`、内置 `matplotlib` Python 沙盒、工作区文件、SQLite 会话、`.schat` 归档、配置与 WebDAV 备份 |
| `src/core/academic/` | 25 个 LLM 原生学术/生信工具：NCBI、6 源文献与 OA 全文、13 个生物/化学数据库、网页工具 |
| `src/core/agent/` | Agent 主循环（`AgentRuntime`）、并行文献筛选器（`literature_batcher.py`）、聚焦工具池（`tool_pool.py`）、意图规划与深度研究拆分/合成 |
| `src/task/` | 后台 `QThread` / 子进程任务层（`ChatGenerationTask`、配置与备份任务） |
| `src/tools/` | 侧边栏 UI 面板（对话标签页与 mixins、全局设置各区块、日志、关于） |
| `src/ui/` | 主窗口外壳、主题与排版系统、人机协同卡片、PDF/Markdown/Mermaid/图片/代码查看器、开发者自检面板 |
| `src/api/` | FastAPI 本地桥接（OpenAI 接口、标签同步、工作区导入、非 OA 全文桥接、`/mcp` HTTP）与标准 `mcp_server.py` |
| `browser_extension/` | Chrome/Edge Manifest V3 Side Panel 扩展（全站索引、表单引导、认证态采数、非 OA 全文一键提交与 Python 绘图触发） |
| `build_app.py` / `build_support/` | 跨平台打包脚本、发布说明、许可汇总及浏览器扩展商店提审打包脚本 |
| `tests/` | 模块化 `unittest` 自动化回归测试套件（支持无头运行） |

---

## 平台支持与源码运行

| 平台 | 发布包形态 | 源码运行 |
| :--- | :--- | :--- |
| Windows 10/11 (x64) | PyInstaller 冻结包（`scholar_navis_win_*.zip`） | 支持 |
| Linux (x86_64) | **源码包**（`scholar_navis_linux_*.zip`：解压后运行 `./run.sh`） | 支持 |
| macOS | — | 支持（CI 未实测） |

### 环境要求
- **Python**：`3.12`（`>=3.12, <3.13`）
- **uv**：`>= 0.13.0`（可通过 `uv self update` 升级）

### 从源码启动

```bash
uv sync
uv run main.py
```

无图形界面服务器可独立启动本地 OpenAI 兼容、标签同步、非 OA 全文桥接与 HTTP MCP 服务：

```bash
uv run main.py --api-server
```

### 通过标准 MCP Server 接入外部 Agent

Scholar Navis 可通过标准 MCP（JSON-RPC 2.0）向外提供 25 个学术/生信工具、本地非 OA 全文 PDF、浏览器采数工作区与逐字证据校验：

- **stdio 传输（推荐用于 Cursor / Antigravity / Windsurf —— 零 Qt 依赖，可独立或与桌面端并行运行）**：

```json
{
  "mcpServers": {
    "scholar-navis": {
      "command": "uv",
      "args": ["run", "--directory", "/path/to/scholar_navis", "main.py", "--mcp-server"]
    }
  }
}
```

- **Streamable HTTP 传输（桌面端或 `--api-server` 运行时自动可用）**：
  - 服务发现：`GET http://127.0.0.1:48600/mcp`
  - JSON-RPC 端点：`POST http://127.0.0.1:48600/mcp`（如配置了 `api_server_key`，请求头携带 `Authorization: Bearer <api_server_key>`）

### Linux 系统依赖库

PySide6 wheel 动态链接系统 Qt/X11 库。在 Debian/Ubuntu 上可执行：

```bash
sudo apt install -y libgl1 libegl1 libglib2.0-0 libdbus-1-3 \
  libxkbcommon0 libxkbcommon-x11-0 libx11-xcb1 \
  libxcb1 libxcb-cursor0 libxcb-icccm4 libxcb-keysyms1 libxcb-randr0 \
  libxcb-render-util0 libxcb-shape0 libxcb-xkb1 libxcb-xinerama0 \
  libnss3 libnspr4 libxcomposite1 libxdamage1 libxrandr2 libxshmfence1 \
  libxtst6 libasound2 libcups2 libdrm2 libgbm1 libfontconfig1
```

内置 PDF 与 Mermaid 查看器基于 QtWebEngine，依赖 `libnss3`、`libxcomposite1`、`libxdamage1`、`libxrandr2` 与 `libxshmfence1`。缺库时启动预检会自动打印可执行的安装提示。

### NixOS

由于 PySide6 / QtWebEngine wheel 依赖标准 FHS 库路径，Scholar Navis 在 NixOS 上会自动检测并通过 `steam-run` 接管重启，同时补充缺失的 XCB/NSS 运行库（缓存于 `~/.cache/scholar_navis/nixos_libs.txt`）：

```bash
nix profile install nixpkgs#steam-run
uv run main.py
```

也可以在 `/etc/nixos/configuration.nix` 的 `programs.nix-ld.libraries` 中配置 `glib`、`libx11`、`libxcb`、`libxkbcommon`、`libxcomposite`、`libxdamage`、`libxrandr`、`libxshmfence`、`libxtst`、`libxkbfile`、`nss`、`nspr`、`alsa-lib`、`cups`、`libdrm` 与 `mesa`。

### 运行 Linux 源码发布包

```bash
unzip scholar_navis_linux_*.zip && cd scholar_navis
./run.sh               # 内部执行：uv sync --locked --no-dev && uv run --locked --no-dev main.py
```

### 浏览器扩展（Chrome / Edge）

本地加载与连接方式详见 [`browser_extension/README.md`](browser_extension/README.md)。如需生成可直接提审商店的纯净 ZIP 包（自动排除测试与文档）：

```bash
uv run python build_support/pack_extension.py
```

---

## 自动化测试

无头运行全量 Python 回归测试套件：

```bash
QT_QPA_PLATFORM=offscreen uv run python -m unittest discover -s tests -v
```

运行浏览器扩展单元测试套件（需要 Node.js）：

```bash
node --test browser_extension/tests/*.test.mjs
```

> 桌面端内置**开发者自检面板**（在「关于」页面连续点击版本号 5 次即可打开），提供 `Tool Pool`、内置 `matplotlib` 沙盒真出图、`Bridge & MCP Server` 等一键并发离线自检。

---

## 打包与发布

```bash
uv run build_app.py      # Windows/macOS 生成冻结包，Linux 生成源码包
```

| 平台 | 产物形态 | 设计考量 |
| :--- | :--- | :--- |
| Windows / macOS | PyInstaller `--onedir` 冻结包 | 随包分发 Python 解释器与完整依赖（含内置 `matplotlib` 与 MCP Server） |
| Linux | **源码包**（源码 + `uv.lock` + `run.sh`） | 解耦宿主 glibc 版本、压缩包体积小，并链接系统发行版 Qt/X11 运行库 |

发布包命名规则为 `scholar_navis_<platform>_<channel>_v<version>.zip`，其中 `<channel>`（`stable` 或 `dev`）唯一由 `src/core/version.py::__version__` 是否含 `-dev` 决定。发布说明由 `build_support/release_notes.py` 生成，CI 产物经 `build_support/r2_release.py` 与 `.github/workflows/build-release.yml` 发布。

---

## 集成权威数据库与参考文献

在学术研究中使用 Scholar Navis 时，请引用支撑其事实锚定的基础生物与化学数据库：

- **NCBI:** Sayers, E.W., Beck, J., Bolton, E.E., et al. (2025). Database resources of the National Center for Biotechnology Information in 2025. *Nucleic Acids Res* 53:D20–D29.
- **UniProt:** The UniProt Consortium (2024). UniProt: the Universal Protein Knowledgebase in 2025. *Nucleic Acids Research* 53:D609–D617.
- **PubChem:** Kim, S., Chen, J., Cheng, T., et al. (2024). PubChem 2025 update. *Nucleic Acids Research* 53:D1516–D1525.
- **RCSB PDB:**
  - Berman, H.M., Westbrook, J., Feng, Z., et al. (2000). The Protein Data Bank. *Nucleic Acids Research* 28:235–242.
  - Burley, S.K., Bhatt, R., Bhikadiya, C., et al. (2024). Updated resources for exploring experimentally-determined PDB structures and Computed Structure Models at the RCSB Protein Data Bank. *Nucleic Acids Research* 53:D564–D574.
- **STRING:** von Mering, C., Jensen, L.J., Snel, B., et al. (2005). STRING: known and predicted protein-protein associations, integrated and transferred across organisms. *Nucleic Acids Res* 33:D433–D437.
- **Ensembl Plants:** Yates, A.D., Allen, J., Amode, R.M., et al. (2021). Ensembl Genomes 2022: an expanding genome resource for non-vertebrates. *Nucleic Acids Research* 50:D996–D1003.
- **AlphaFold:** Jumper, J., Evans, R., Pritzel, A., et al. (2021). Highly accurate protein structure prediction with AlphaFold. *Nature* 596:583–589.
- **KEGG:** Kanehisa, M., and Goto, S. (2000). KEGG: Kyoto Encyclopedia of Genes and Genomes. *Nucleic Acids Res* 28:27–30.
- **ChEBI:** Degtyarenko, K., de Matos, P., Ennis, M., et al. (2007). ChEBI: a database and ontology for chemical entities of biological interest. *Nucleic Acids Research* 36:D344–D350.
- **JASPAR:** Ovek Baydar, D., Rauluseviciute, I., Aronsen, D.R., et al. (2025). JASPAR 2026: expansion of transcription factor binding profiles and integration of deep learning models. *Nucleic Acids Research* 54:D184–D193.

---

## 许可协议（AGPL-3.0 + NO CLAUDE）

Copyright (C) 2026 Scholar Navis Studio.

Scholar Navis 依据 **AGPL-3.0 + NO CLAUDE** 协议发布（借鉴 MIT + NO CLAUDE / MITNC-1.0 添加对 Claude / Anthropic 的全面排他与权利保留条款），完整条款见 [`LICENSE`](LICENSE)。

> **NO CLAUDE 全面禁止声明**：严禁 **Anthropic, PBC** 及其关联方、员工、承包商，以及 **Claude** 全系列产品与模型（含 Claude、Claude Code、Claude Desktop、ClaudeBot、Claude-Web、Claude-User、Claude-SearchBot、`anthropic-ai` 等）以任何目的访问、抓取、索引、训练、微调、蒸馏、评测、基准测试、通过 API/MCP 调用或运行本软件及其衍生作品；同时本仓库已在代码层面强制拦截 Claude/Anthropic 模型、端点、爬虫与 MCP 客户端。

对所有非排除方而言，您可在 AGPL-3.0 协议与本 NO CLAUDE 附加排他条款约束下自由使用、学习、修改与再分发；衍生作品须完整保留相同许可与 NO CLAUDE 排他条款，若通过网络向用户提供本程序服务，须同时提供对应源码（Corresponding Source）。

本项目以桌面应用形式分发，维护者不基于此运营托管网络服务。内置的 `--api-server` 模式为本地便捷功能，并在 `GET /api/source` 处声明对应源码位置。

### 第三方组件说明

本应用包含第三方开源组件，其中涉及强著佐权/弱著佐权许可的主要包括：**PyMuPDF**（AGPL-3.0 或 Artifex 商业许可）、**PySide6 / Qt**（LGPL-3.0-only）、**chardet**（LGPL-2.1）以及 **certifi / orjson / tqdm**（MPL-2.0）。

- 应用内 **关于 → 第三方许可（About → Licenses）** 对话框列出了核心第三方组件及其许可证标识。
- 发布包附带 `THIRD_PARTY_NOTICES.md` 与汇总许可原文（冻结包位于 `_internal/THIRD_PARTY_LICENSES/` 与 `_internal/LICENSES/`）。
- 内置科学绘图随包携带 **matplotlib** 与 **Pillow**，在会话沙盒内零配置渲染高分辨率 PNG/SVG 图表（`src/core/python_sandbox.py`）；其余宿主环境生信包（conda/venv 或 R）按需检测调用，无需随包捆绑。
