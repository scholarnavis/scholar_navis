# Scholar Navis Web Guide（Chrome / Edge 扩展程序）

面向生物信息学数据库（如 NCBI GEO/SRA、CottonGen、TAIR、Ensembl、UniProt 等）与各类科研门户网站的 **Manifest V3 Side Panel AI 引导与数据采集助手**。无需开启浏览器调试模式，开箱即用；接入 Scholar Navis 桌面端后，可形成 **网页定位 → 认证态数据与非 OA 全文采集 → 沙盒 Python 分析与可视化 → 结果预览与回传保存** 的完整研究闭环。

## 核心能力

1. **通用全站工具索引（动态扫描，无硬编码）**
   - 自动读取当前页面多级导航菜单（含折叠/悬停子菜单）及同域 `sitemap.xml` / BFS 浅层页面。
   - 按科研关键词与中英生信同义词实时排序，快速定位隐藏在多层菜单下的工具入口（如 BLAST+、JBrowse、Synteny、QTL Search 等），支持关键词检索与一键直达。
2. **表单与 `<select>` 选项解析及一键填值**
   - 自动读取主页面及同/跨来源可访问 `iframe`（`all_frames: true`）内的 `<form>`、`<select>`（含 `<optgroup>` 与全部选项）、输入框及按钮（自动跳过密码框）。
   - 用通俗科研语言解释基因组组装版本、特征类型等参数，支持**定位高亮**与**一键填入**推荐选项。
3. **页面资源嗅探与工作区数据采集（「数据」抽屉）**
   - 自动识别页面中的**可下载科研数据集链接**（FASTA/FASTQ/GFF/VCF/BED/CSV/TSV/JSON/GZ/PDF 等）、**HTML 数据表格**、**序列/文本代码块**，以及 **DOI / GEO / SRA / BioProject / Assembly / Ensembl / PMID** 等科研编号。
   - 支持**一键定位**资源在页面中的位置，或直接将下载链接（自动复用浏览器登录态 Cookie）、表格（转 CSV）、序列块、划选文本或**整页正文 Markdown（采集正文）**安全导入当前对话的 Scholar Navis 沙盒工作区（`scratch/<对话>/inputs/`），并提供实时关键字筛选。
4. **Python 沙盒分析、可视化绘图与结果产物回传**
   - 对已导入工作区的数据文件，可一键发起 **Python 分析**（调用桌面端隔离的 `run_workspace_python` 沙盒执行清洗、统计与下游处理）或 **Python 绘图**（使用 matplotlib / seaborn 渲染高分辨率 PNG/SVG 图表）。
   - 桌面端生成的交付产物（`outputs/<对话>/`）会自动同步回扩展「数据」抽屉，支持**在线预览**（文本、CSV、Markdown 及 PNG/SVG 图表）与**一键下载保存**到本地。
5. **非 OA 论文全文认证态一键回填（同轮续跑闭环）**
   - 当 Scholar Navis 桌面端在推理中途遇到付费墙或受限论文并挂起等待时，扩展侧边栏顶部会自动弹出**「非 OA 全文待补全」**横幅（即使正在流式生成中也会实时感知）。
   - 点击**打开论文页**直达机构已登录的期刊页面后，点击**一键提交当前页**：扩展会自动复用浏览器 Cookie 抓取页面 PDF 或清洗后的完整学术正文 Markdown 回传至桌面端（`/api/chat/tabs/{tab_id}/fulltext/submit`），直接唤醒挂起线程同轮续跑并同步关闭桌面端弹窗。
6. **Shadow DOM 视觉高亮与跨页 / 新标签页 / iframe 状态机**
   - 动态计算目标元素坐标并渲染防样式污染的 Shadow DOM 聚光灯高亮框与浮动引导气泡，支持 `rAF` 滚动/缩放/DOM 变动实时跟随。
   - 高亮前自动展开祖先悬停/折叠菜单（`parent_selectors`）；支持跨页跳转、新标签页（`openerTabId`）与 `iframe` 帧重匹配，多步引导不断线。
7. **与 Scholar Navis 桌面端双向实时同步、多语言与主题自适应**
   - 接入 Scholar Navis 桌面应用后，扩展侧边栏与软件聊天标签页实时同步、共用同一份 SQLite 对话历史与网页上下文（含已导入文件清单），软件重启或切换标签页仍可无缝续跑。
   - 支持按需独立开关「文献搜索工具」与「其他工具」（生信数据库、网页抓取、Python 沙盒与可视化），支持实时流式思考过程与正文字节流输出。
   - 内置简体中文 / English / 跟随浏览器热切换，Side Panel 与网页高亮浮层均支持浅色 / 深色 / 跟随系统主题。

## 安装方法（开发者本地加载）

1. 打开 `chrome://extensions/`（Edge 为 `edge://extensions/`）。
2. 打开右上角 **开发者模式（Developer mode）**。
3. 点击 **加载已解压的扩展程序（Load unpacked）**，选择本仓库的 `browser_extension/` 目录（包含 `manifest.json` 的这一层目录）。
4. 建议点击浏览器工具栏扩展图标，将 **Scholar Navis Web Guide** 固定到工具栏；点击扩展图标即可在右侧打开 **Side Panel**。

## 连接 AI 后端

首次打开需确认本地隐私与数据边界说明，随后在 Side Panel 右上角点击设置图标可切换三种后端：

- **方式 A：Scholar Navis（推荐，解锁工作区导入与 Python/R 工具）**
  1. 启动 Scholar Navis 桌面端（`uv run main.py`），应用会自动在后台启动内嵌同步桥接（默认 `http://127.0.0.1:48600`，可在软件全局设置中修改端口并检测可用性）；无界面服务器也可运行 `uv run main.py --api-server`。
  2. 扩展设置中保持连接方式为 **Scholar Navis**、服务地址 `http://127.0.0.1:48600`（若软件设置了 API Key 请一并填写），点击 **测试连接并拉取模型** 后点 **保存设置**。
  3. 状态徽标变为 **`软件已联动`**（或 **`无头 API`**）即成功。
- **方式 B：OpenAI 兼容 API**（填写 Base URL、API Key、Model，如 OpenAI / DeepSeek / 本地 vLLM / Ollama，支持 SSE 流式输出）。
- **方式 C：Google Gemini 原生 REST API**（填写 Gemini API Key 与模型名，如 `gemini-2.5-flash`，支持 SSE 流式输出与思考摘要）。

## 打包为商店提审 ZIP（Chrome Web Store / Edge Add-ons）

在仓库根目录运行：

```bash
uv run python build_support/pack_extension.py
```

脚本会校验 `manifest.json`（含权限、图标与描述长度）并自动排除 `tests/`、`README.md` 及隐藏文件，在 `dist/` 下生成可直接上传应用商店的纯净安装包 `scholar_navis_web_guide_v<version>.zip`。

## 运行自动化测试

```bash
node --test browser_extension/tests/*.test.mjs
```
