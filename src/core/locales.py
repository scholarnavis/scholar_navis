"""界面译表（**集中存放，唯一来源**）。

键 = 源码中的英文原串（源语言即键，见 :mod:`src.core.i18n` 的设计说明）；
值 = 目标语言文本。新增界面文案时，只需在调用点写英文原串，
再把对应译文补到本文件；缺条目会自动回退英文并记一条 warning（见 i18n.py）。

约定
----
* ``TRANSLATIONS`` 的顶层键是**语言代码**（与 :data:`src.core.i18n.SUPPORTED_LANGUAGES`
  对齐），源语言 ``en`` 不在此登记。
* 条目按界面区域分组并保持与源码一致的顺序，便于对照维护。
* 含 ``{占位符}`` 的条目（长 HTML 帮助块、动态文案）必须**原样保留占位符名**，
  占位符在调用点以 ``str.format`` 注入，故译文中不得出现多余的裸花括号。
* **不翻译**的内容（日志、LLM 提示词、协议标记、工具内部标识符）不应出现在这里。
"""

TRANSLATIONS: dict[str, dict[str, str]] = {
    "zh_CN": {
        # ================= 主窗口：标题与侧边栏导航 =================
        "Scholar Navis - Research Assistant": "Scholar Navis - 科研助手",
        "Library Manager": "知识库管理",
        "Chat Assistant": "对话助手",
        "Literature Tracker": "文献追踪",
        "Global Settings": "全局设置",
        "System Logs": "系统日志",
        "About": "关于",

        # ================= 启动页（Splash） =================
        "AI-Powered Research Assistant": "AI 驱动的科研助手",
        "Initializing engine...": "正在初始化引擎…",
        "Loading model registry framework...": "正在加载模型注册框架…",
        "Loading user settings...": "正在加载用户设置…",
        "Loading system configuration & network profiles...": "正在加载系统配置与网络配置…",
        "Mounting theme cache and UI assets...": "正在挂载主题缓存与界面资源…",
        "Loading MCP Subsystem metadata...": "正在加载 MCP 子系统元数据…",
        "Pre-loading UI components & ML libraries...": "正在预加载界面组件与机器学习库…",
        "Ready. Building workspace...": "就绪，正在构建工作区…",
        "Ready. Initializing workspace...": "就绪，正在初始化工作区…",

        # ================= 通用按钮 / 操作 =================
        " Add": " 添加",
        " Delete": " 删除",
        " Download": " 下载",
        " Fetch": " 获取",
        " Refresh": " 刷新",
        " Test": " 测试",
        " Adjust...": " 调整…",
        " Save Settings": " 保存设置",
        " Revert Changes": " 撤销更改",
        " Export Config": " 导出配置",
        " Import Config": " 导入配置",
        "Browse...": "浏览…",
        " Add MCP Server": " 添加 MCP 服务",
        " Import Native Skill": " 导入原生技能",
        "Import Native Skill": "导入原生技能",
        " Refresh Status": " 刷新状态",
        " Add Provider Parameter": " 添加 Provider 参数",
        " Copy from Provider": " 从 Provider 复制",
        " Add Model Parameter": " 添加模型参数",
        "Checking...": "检查中…",
        "Success": "成功",
        "Error": "错误",
        "Warning": "警告",
        "Unknown": "未知",
        "Unknown error": "未知错误",

        # ================= 设置页：系统偏好 =================
        "System Preferences": "系统偏好设置",
        "Theme:": "主题：",
        "Log Level:": "日志级别：",
        "Interface Language:": "界面语言：",
        "Follow System": "跟随系统",
        "Chat text:": "聊天气泡：",
        "Adjust font size, letter spacing, line spacing and paragraph spacing for LLM and user chat bubbles (with live preview).":
            "调整 LLM 与用户聊天气泡的字号、字符间距、行距与段间距（带实时预览）。",

        # ================= 设置页：系统提示词 =================
        "System Prompt": "系统提示词",
        "Leave empty to use the built-in default prompt.": "留空则使用内置默认提示词。",
        "Prepended to every conversation turn. Keep the four principles — reply language, no fabrication, full-text preference, ask before assuming — unless you deliberately want different behaviour. Plain text only: Markdown markers such as # and ** are not interpreted.":
            "作为每一轮对话的开头注入。除非你有意改变行为，否则请保留这四条原则：回答语言、禁止杜撰、优先全文、存疑先问。仅支持纯文本，井号与星号等 Markdown 标记不会被解析。",
        "Reset to Default": "重置为默认",
        "Replace the editor content with the built-in default prompt.":
            "用内置默认提示词替换编辑框内容。",

        # ================= 设置页：R 环境 =================
        "R Environment (Visualization)": "R 环境（可视化）",
        "Detecting R environment...": "正在检测 R 环境…",
        "Rscript path, e.g. C:\\Program Files\\R\\R-4.3.1\\bin\\Rscript.exe":
            "Rscript 路径，例如 C:\\Program Files\\R\\R-4.3.1\\bin\\Rscript.exe",
        "Rscript path, e.g. /usr/bin/Rscript (leave empty to auto-detect from PATH)":
            "Rscript 路径，例如 /usr/bin/Rscript（留空则从 PATH 自动探测）",
        "Select Rscript executable": "选择 Rscript 可执行文件",
        "R detected": "已检测到 R",
        "R not detected": "未检测到 R",
        "Status:": "状态：",
        "Rscript:": "Rscript：",
        "Version:": "版本：",
        "Visualization requires R.<br>Download and install it from <a href='{url}'>{url}</a>, then specify the Rscript path above or add it to PATH.":
            "可视化功能需要 R。<br>请从 <a href='{url}'>{url}</a> 下载并安装，然后在上方指定 Rscript 路径，或将其加入 PATH。",
        "R packages:": "R 包：",
        "all core packages available": "核心包齐全",
        "all required packages available": "所需包齐全",
        "R packages missing:": "缺少 R 包：",
        "packages": "个包",
        "Private library:": "私有库：",
        "Private runtime:": "私有运行时：",
        "Install missing packages": "安装缺失的包",
        "Download private R runtime": "下载私有 R 运行时",
        "Install the missing packages into the private library": "把缺失的包装进私有库",
        "Download a self-contained R runtime": "下载独立的 R 运行时",
        "No usable R runtime was found": "没有可用的 R 运行时",

        # ================= 工具环境页：Python 环境 =================
        "Python Environment (Data Analysis)": "Python 环境（数据分析沙盒）",
        "Detecting Python environment...": "正在检测 Python 环境…",
        "Python path, e.g. C:\\Users\\you\\miniconda3\\python.exe (leave empty to auto-detect)":
            "Python 路径，例如 C:\\Users\\you\\miniconda3\\python.exe（留空则自动探测或回退至内置环境）",
        "Python path, e.g. /usr/bin/python3 or ~/miniconda3/bin/python (leave empty to auto-detect)":
            "Python 路径，例如 /usr/bin/python3 或 ~/miniconda3/bin/python（留空则自动探测）",
        "Select Python 3 executable": "选择 Python 3 可执行文件",
        "Custom Python": "自定义 Python 解释器",
        "System Python (auto-detected)": "本机系统 Python（自动探测）",
        "Application Python (.venv)": "应用当前 Python 环境（.venv）",
        "Bundled Fallback (stdlib + Biopython)": "冻结包内置回退环境（标准库 + Biopython）",
        "Executable:": "解释器：",
        "Detected packages:": "已检测到的数据分析包：",
        "Standard library only": "仅标准库",
        "Configured Python path is unavailable; fell back automatically.":
            "已配置的 Python 路径不可用，已自动回退到可用解释器。",
        "No system Python 3 was detected. Select a local Python / conda environment above to use numpy, pandas, or scipy.":
            "未检测到本机 Python 3，当前使用内置回退环境。如需使用 numpy、pandas、scipy 等库，可在上方选择本机 Python 或 conda 解释器。",

        # ================= 统一包列表组件（R / Python 共用） =================
        "Installed packages:": "已安装包：",
        "Installed R packages:": "已安装 R 包：",
        "Installed Python packages:": "已安装 Python 包：",
        "No packages detected": "未检测到已安装包",
        "No R packages detected": "未检测到已安装 R 包",
        "Filter by package name or version...": "按包名或版本号筛选…",
        "Package": "包名",
        "View all ({n})": "查看全部 ({n})",
        "Hide list": "收起列表",
        "{n} installed": "共 {n} 个",
        "{n} packages": "共 {n} 个包",

        # ================= 设置页：获取全文 =================
        "Full-Text Retrieval": "获取全文",
        "A paper you hand over once is remembered by DOI and reused "
        "automatically, so the app never asks for the same file twice. When the "
        "answer needs a body that is not available yet, a system notification "
        "asks you to pick the PDF yourself — nothing is scanned behind your back.":
            "交过一次的论文会按 DOI 记住并自动复用，同一篇不会再要第二次。当回答需要"
            "正文而本地还没有时，应用会发一条系统通知，由你自己选择 PDF——不会在后台"
            "扫描任何目录。",
        "Linked PDFs ({n})": "已关联 {n} 篇 PDF",
        "No linked PDF yet. The first paper you hand over shows up here.":
            "还没有已关联的 PDF。你交过的第一篇论文会出现在这里。",
        "Open File": "打开文件",
        "Select a link to open first.": "请先选中一条关联。",

        # ================= 设置页：网络代理 =================
        "Network Proxy": "网络代理",
        "Disable Proxy (Direct)": "禁用代理（直连）",
        "Enable Proxy (Custom)": "启用代理（自定义）",
        "Proxy Mode:": "代理模式：",
        "Proxy URL:": "代理地址：",
        "HF Mirror:": "HF 镜像：",
        "e.g. http://127.0.0.1:7890": "例如：http://127.0.0.1:7890",
        "Leave empty for default (huggingface.co)": "留空使用默认（huggingface.co）",

        # ================= 设置页：AI 模型配置 =================
        "AI Models Configuration": "AI 模型配置",
        "Model Storage:": "模型存储：",
        "Verifying...": "校验中…",
        "Embedding:": "嵌入模型：",
        "Reranker:": "重排模型：",
        "Compute Device:": "计算设备：",
        "Detecting devices...": "正在检测设备…",
        "Device Not Available": "设备不可用",
        "This device is listed for information only and cannot be used.":
            "该设备仅作说明展示，无法使用。",
        "Device Connection Test": "设备连接测试",
        "Testing inference device '{device}'...": "正在测试推理设备 '{device}'…",
        "Test Passed": "测试通过",
        "Test Failed": "测试失败",
        "Model configuration not found for {model}": "未找到模型配置：{model}",
        "Confirm Delete": "确认删除",
        "Are you sure you want to delete the local cache for '{repo}'?\nThis will free up disk space by removing the ONNX files.":
            "确定要删除 '{repo}' 的本地缓存吗？\n这将通过移除 ONNX 文件来释放磁盘空间。",
        "Successfully deleted {repo}": "已成功删除 {repo}",
        "Failed to delete model: {err}": "删除模型失败：{err}",
        "Model cache not found locally.": "本地未找到模型缓存。",
        "Model Required": "需要模型",
        "The model '{model}' is required for this operation but is not installed.\n\nIt has been auto-selected in the list. Please click the blue 'Save Settings & Verify Models' button below to download it.":
            "此操作需要模型 '{model}'，但本地尚未安装。\n\n已在下拉列表中自动选中。请点击下方蓝色的“保存设置并校验模型”按钮进行下载。",
        "Ready (Network API) | {info}": "就绪（网络 API）| {info}",
        "Ready (ONNX verified) | {info}": "就绪（ONNX 已校验）| {info}",
        "ONNX Not Found | {info}": "未找到 ONNX | {info}",
        "Target: {v}": "目标：{v}",
        "Repo: {v}": "仓库：{v}",
        "Downloading": "下载中",
        "Initializing...": "初始化…",
        "Complete": "完成",
        "All downloads finished.": "全部下载已完成。",
        "Download Halted": "下载已中止",
        "Task ended: {msg}": "任务结束：{msg}",

        # 显存策略说明（HTML 模板；{muted}/{success}/{danger} 由调用点注入色值）
        "<div style='font-size: 11px; color: {muted}; line-height: 1.5; margin-left: 20px;'>"
        "<b>Turn ON (Low VRAM):</b> Frees up memory immediately after document retrieval.<br>"
        "&nbsp;&nbsp;&nbsp;&nbsp;<span style='color:{success};'>Pros: Maximizes LLM context length, prevents Out-of-Memory (OOM) crashes.</span><br>"
        "&nbsp;&nbsp;&nbsp;&nbsp;<span style='color:{danger};'>Cons: Adds 1~3s loading delay to every new query.</span><br>"
        "<b>Turn OFF (Speed Mode):</b> Keeps RAG models persistently in memory.<br>"
        "&nbsp;&nbsp;&nbsp;&nbsp;<span style='color:{success};'>Pros: Lightning-fast multi-turn conversation.</span><br>"
        "&nbsp;&nbsp;&nbsp;&nbsp;<span style='color:{danger};'>Cons: Embedding + Reranker will constantly occupy VRAM/RAM.</span>"
        "</div>":
            "<div style='font-size: 11px; color: {muted}; line-height: 1.5; margin-left: 20px;'>"
            "<b>开启（低显存）：</b>文档检索完成后立即释放内存。<br>"
            "&nbsp;&nbsp;&nbsp;&nbsp;<span style='color:{success};'>优点：最大化 LLM 上下文长度，避免内存溢出（OOM）崩溃。</span><br>"
            "&nbsp;&nbsp;&nbsp;&nbsp;<span style='color:{danger};'>缺点：每次新提问会增加 1~3 秒的加载延迟。</span><br>"
            "<b>关闭（速度优先）：</b>将 RAG 模型常驻内存。<br>"
            "&nbsp;&nbsp;&nbsp;&nbsp;<span style='color:{success};'>优点：多轮对话响应极快。</span><br>"
            "&nbsp;&nbsp;&nbsp;&nbsp;<span style='color:{danger};'>缺点：嵌入与重排模型会持续占用显存/内存。</span>"
            "</div>",

        # ================= 设置页：LLM 生成 API =================
        "LLM Generation API": "LLM 生成 API",
        "Unnamed Provider": "未命名 Provider",
        "Loading settings...": "正在加载设置…",
        "Service Provider:": "服务提供商：",
        "Provider Name:": "Provider 名称：",
        "API Base URL:": "API 基础地址：",
        "API Key:": "API 密钥：",
        "Provider Params:": "Provider 参数：",
        "Model Capacity:": "模型容量：",
        "Auto": "自动",
        "Declare this model's input context window in tokens (e.g. 128000).\nLeave empty to infer automatically: litellm metadata → built-in family\ntable → measured value reported by the provider when a request overflows.":
            "声明该模型的输入上下文窗口（token，如 128000）。\n留空则自动推断：litellm 元数据 → 内置模型族表 → 请求溢出时服务商回报的实测值。",
        "Declare the maximum number of output tokens (e.g. 8192).\nLeave empty to use the provider's default.":
            "声明最大输出 token 数（如 8192）。\n留空则使用服务商默认值。",
        "Download LiteLLM's official model_prices_and_context_window.json so new models (GPT-6, DeepSeek V4, Qwen3-Max, ...) resolve correctly.":
            "下载 LiteLLM 官方的 model_prices_and_context_window.json，让新模型（GPT-6、DeepSeek V4、Qwen3-Max 等）能被正确识别。",
        "Model Name:": "模型名称：",
        "Params Strategy:": "参数策略：",
        "Inherit (Provider)": "继承（Provider）",
        "Custom (Model Only)": "自定义（仅此模型）",
        "Closed (No Params)": "关闭（不加参数）",
        "Copies global provider parameters to the current model.":
            "把 Provider 的全局参数复制到当前模型。",
        "Built-in default providers cannot be deleted.": "内置默认 Provider 不可删除。",
        "New Provider": "新 Provider",
        "Model retrieval is currently unsupported by the MiniMax provider. Click to restore predefined models.":
            "MiniMax 暂不支持自动获取模型列表。点击可恢复预置模型。",
        "MiniMax model list refreshed (defaults restored).": "MiniMax 模型列表已刷新（已恢复预置模型）。",
        "Provider has no parameters to copy.": "Provider 没有可复制的参数。",
        "Parameters copied and merged successfully.": "参数已成功复制并合并。",
        "Duplicate Parameter": "参数重复",
        "Parameter '{name}' already exists in this model.\n\n【Current Model Parameter】\n  • Type: {cur_type}\n  • Value: {cur_value}\n\n【Provider Parameter to Copy】\n  • Type: {new_type}\n  • Value: {new_value}\n\nDo you want to overwrite the model's parameter with the provider's?":
            "参数 '{name}' 在当前模型中已存在。\n\n【当前模型参数】\n  • 类型：{cur_type}\n  • 取值：{cur_value}\n\n【待复制的 Provider 参数】\n  • 类型：{new_type}\n  • 取值：{new_value}\n\n是否用 Provider 的参数覆盖该模型的参数？",
        "Delete Model": "删除模型",
        "Are you sure you want to remove '{model}' from the list?": "确定要从列表中移除 '{model}' 吗？",
        "Please enter API Base URL first.": "请先填写 API 基础地址。",
        "Network Request": "网络请求",
        "Contacting API...": "正在连接 API…",
        "Please ensure Base URL and Model Name are provided.": "请确保已填写基础地址与模型名称。",
        "API Connection Test": "API 连接测试",
        "Sending test prompt to '{model}'...": "正在向 '{model}' 发送测试提示…",
        "Fetch Failed": "获取失败",
        "Authentication Failed": "认证失败",
        "Access Denied": "无权访问",
        "Provider Unavailable": "服务商不可用",
        "Endpoint: {url}": "端点：{url}",
        "Provider response: {text}": "服务端响应：{text}",
        "The provider rejected the API key. Check that the key was copied in full, belongs to this provider, and has not been revoked or expired.":
            "服务商拒绝了该 API Key。请确认 Key 复制完整、属于当前服务商，且未被撤销或过期。",
        "The key is valid but not permitted to use this endpoint or model. Confirm the model is enabled for your account and that your region is supported.":
            "Key 有效，但无权使用该端点或模型。请确认账号已开通对应模型，且所在地区受支持。",
        "The provider's gateway could not reach the upstream service, or the proxy in front of it returned an error. Retry shortly; if a proxy is configured, verify that it can reach this endpoint.":
            "服务商网关无法连接上游服务，或其前置代理返回了错误。请稍后重试；若配置了代理，请确认代理能访问该端点。",

        # ================= 设置页：AI Agent 与外部工具（MCP） =================
        "AI Agent & External Tools": "AI Agent 与外部工具",
        "<b>Manage Local & Remote Tools:</b>": "<b>管理本地与远程工具：</b>",
        "Enabled": "启用",
        "Name": "名称",
        "Description": "描述",
        "Type": "类型",
        "Target": "目标",
        "Status": "状态",
        "Action": "操作",
        "💡 <i>Changes to MCP servers require clicking the blue 'Save Settings & Verify' button below to take effect.</i>":
            "💡 <i>对 MCP 服务的更改需要点击下方蓝色的“保存设置并校验”按钮后才会生效。</i>",
        "Ready (Native)": "就绪（原生）",
        "Not Loaded": "未加载",
        "Connected": "已连接",
        "Disabled": "已禁用",
        "Script not found or failed to load. Check logs.": "脚本未找到或加载失败，请查看日志。",
        "Core service must remain enabled.": "核心服务必须保持启用。",
        "Built-in Academic Tools cannot be disabled here.": "内置学术工具无法在此禁用。",
        "Core system service (Read-only)": "核心系统服务（只读）",
        "Core service '{name}' cannot be edited here.": "核心服务 '{name}' 无法在此编辑。",
        "Refreshing external tool states...": "正在刷新外部工具状态…",
        "Are you sure you want to delete tool '{name}'?\nThis will disconnect it immediately.":
            "确定要删除工具 '{name}' 吗？\n该工具会立即断开连接。",
        "Security Warning": "安全警告",
        "The name '{name}' is reserved for core system usage.": "名称 '{name}' 为系统核心用途保留。",
        "⚠️ HIGH RISK OPERATION": "⚠️ 高风险操作",
        "User Imported Native Script": "用户导入的原生脚本",
        "Skill '{name}' staged. Click 'Save Settings' to commit.":
            "技能 '{name}' 已暂存。点击“保存设置”以提交。",
        "Import Successful": "导入成功",
        "Import Failed": "导入失败",
        "Failed to load new script: {err}": "加载新脚本失败：{err}",

        # 外部 MCP 安全声明（HTML 模板；{danger}/{bold} 由调用点注入）
        "<b>⚠️ Security Disclaimer for External MCP Servers</b><br><br>"
        "You are about to connect a third-party MCP server to Scholar Navis.<br>"
        "External servers are highly privileged and can execute code, read local files, or access the network on your behalf. "
        "<span style='color:{danger}; font-weight:{bold};'>Only connect to servers from trusted developers.</span><br><br>"
        "<i>The Scholar Navis developers are not responsible for any data loss, security breaches, or system damage caused by third-party MCP servers.</i><br><br>"
        "Do you understand the risks and wish to proceed?":
            "<b>⚠️ 外部 MCP 服务安全声明</b><br><br>"
            "你即将把第三方 MCP 服务连接到 Scholar Navis。<br>"
            "外部服务拥有很高权限，可以代表你执行代码、读取本地文件或访问网络。"
            "<span style='color:{danger}; font-weight:{bold};'>请仅连接来自可信开发者的服务。</span><br><br>"
            "<i>对于第三方 MCP 服务造成的任何数据丢失、安全泄露或系统损坏，Scholar Navis 开发者概不负责。</i><br><br>"
            "你是否已了解相关风险并希望继续？",

        # Native Skill 导入的高危提示（HTML 模板；{danger}/{bold} 由调用点注入）
        "<b>🚨 CRITICAL SECURITY WARNING: NATIVE SKILL IMPORT</b><br><br>"
        "You are attempting to import a Native Python Skill (`.py` script) directly into the main process of Scholar Navis.<br><br>"
        "<span style='color:{danger}; font-weight:{bold};'>1. ARBITRARY CODE EXECUTION:</span> These scripts run with the EXACT SAME privileges as the main application. Malicious scripts can steal your data, delete files, or compromise your system.<br>"
        "<span style='color:{danger}; font-weight:{bold};'>2. STRICT SANDBOXING:</span> The script MUST ONLY import Python Standard Library modules (e.g., `os`, `json`, `urllib`). Importing third-party pip packages (like `requests`, `pandas`) that are not packaged with Navis will instantly crash the agent with a `ModuleNotFoundError`.<br><br>"
        "<i>Only import scripts from absolutely trusted sources. Do you accept all risks and wish to proceed?</i>":
            "<b>🚨 严重安全警告：导入原生技能</b><br><br>"
            "你正试图把一个原生 Python 技能（`.py` 脚本）直接导入 Scholar Navis 的主进程。<br><br>"
            "<span style='color:{danger}; font-weight:{bold};'>1. 任意代码执行：</span>这些脚本以与主程序**完全相同**的权限运行。恶意脚本可以窃取你的数据、删除文件或破坏系统。<br>"
            "<span style='color:{danger}; font-weight:{bold};'>2. 严格沙箱限制：</span>脚本只能导入 Python 标准库模块（例如 `os`、`json`、`urllib`）。导入未随 Navis 打包的第三方 pip 包（如 `requests`、`pandas`）会让 Agent 立即以 `ModuleNotFoundError` 崩溃。<br><br>"
            "<i>请仅从绝对可信的来源导入脚本。你是否接受全部风险并希望继续？</i>",

        # ================= 设置页：配置导入 / 导出 =================
        "Save Config": "保存配置",
        "Security Export": "安全导出",
        "Performing compression, encryption & serialization...": "正在压缩、加密并序列化…",
        "Export Successful": "导出成功",
        "Configuration bundle has been securely saved to:\n{path}": "配置包已安全保存至：\n{path}",
        "Write Error": "写入错误",
        "Failed to write file to disk: {err}": "写入文件到磁盘失败：{err}",
        "Export Failed": "导出失败",
        "An analytical error occurred during encryption.": "加密过程中出现解析错误。",
        "Import Config Bundle": "导入配置包",
        "Import Error": "导入错误",
        "Invalid JSON file: {err}": "无效的 JSON 文件：{err}",
        "Importing": "导入中",
        "Reading and decrypting...": "正在读取并解密…",
        "Decryption Failed": "解密失败",
        "Incorrect password or corrupted file.\nWould you like to try entering the password again?":
            "密码错误或文件已损坏。\n要重新输入密码吗？",
        "Failed to restore skill {name}: {err}": "恢复技能 {name} 失败：{err}",
        "Imported device '{device}' is unavailable. Defaulting to {fallback}.":
            "导入的设备 '{device}' 不可用，已回退到 {fallback}。",
        "Configuration bundle ({mode}) has been loaded into the interface.\n\nPlease click 'Save Settings' at the bottom to apply these changes permanently.":
            "配置包（{mode}）已载入界面。\n\n请点击底部的“保存设置”以使这些更改永久生效。",
        "Configuration imported to UI ({mode}). Please save to apply.":
            "配置已载入界面（{mode}）。请保存以生效。",
        "Failed to apply settings to UI:\n{err}": "将设置应用到界面失败：\n{err}",

        # ================= 设置页：WebDAV 备份 =================
        "WebDAV Backup": "WebDAV 备份",
        "Upload the current configuration bundle to a WebDAV folder, and restore any backup from there. Restoring follows the same import flow as a local file, so an encrypted backup still asks for its password.":
            "把当前配置包上传到 WebDAV 目录，也可以从那里恢复任意一份备份。"
            "恢复走与本地文件导入相同的流程，因此加密备份仍会要求输入口令。",
        "Backup source:": "备份源：",
        "Add": "新增",
        "Test Connection": "测试连接",
        "Remote backups:": "远端备份：",
        "Refresh List": "刷新列表",
        "Upload Current Config": "上传当前配置",
        "Restore Selected": "恢复选中项",
        "No backup source yet. Click 'Add' to configure a WebDAV server.":
            "还没有备份源。点击“新增”配置一个 WebDAV 服务器。",
        "Folder on server: {url}": "服务器目录：{url}",
        "Save Failed": "保存失败",
        "Could not save the backup source: {err}": "无法保存备份源：{err}",
        "Backup source saved.": "备份源已保存。",
        "Delete Backup Source": "删除备份源",
        "Delete the backup source '{name}'? Files already on the server are not touched.":
            "删除备份源“{name}”？服务器上已有的文件不会被动到。",
        "Delete Failed": "删除失败",
        "Could not delete the backup source: {err}": "无法删除备份源：{err}",
        "Connecting to the WebDAV server...": "正在连接 WebDAV 服务器…",
        "Backup list unavailable.": "无法获取备份列表。",
        "WebDAV Error": "WebDAV 错误",
        "Connection OK. {count} backup(s) on the server.": "连接正常，服务器上有 {count} 份备份。",
        "{count} backup(s) on the server.": "服务器上有 {count} 份备份。",
        "Compressing and uploading the configuration bundle...": "正在压缩并上传配置包…",
        "Select a backup in the list first.": "请先在列表中选中一份备份。",
        "Restore Backup": "恢复备份",
        "Downloading {name}...": "正在下载 {name}…",
        "Operation Failed": "操作失败",
        "Backup Uploaded": "备份已上传",
        "Uploaded {name} to the WebDAV server.": "已把 {name} 上传到 WebDAV 服务器。",
        "Add WebDAV Source": "新增 WebDAV 备份源",
        "Edit WebDAV Source": "编辑 WebDAV 备份源",
        "Display name, e.g. Home NAS": "显示名称，例如 家用 NAS",
        "Folder on the server, created when missing": "服务器上的目录，不存在时自动创建",
        "App password is recommended": "建议使用应用专用密码",
        "Allow self-signed certificates": "接受自签名证书",
        "Name:": "名称：",
        "Server URL:": "服务器地址：",
        "Remote folder:": "远端目录：",
        "Username:": "用户名：",
        "Password:": "密码：",
        "The password is stored in config/secrets.json, never in the backup source file or in logs. An app password is safer than the account password.":
            "密码保存在 config/secrets.json，不会写入备份源文件，也不会进入日志。"
            "使用应用专用密码比直接用账号密码更安全。",
        "Invalid Input": "输入无效",
        "Please enter a name for this source.": "请为该备份源填写一个名称。",

        # ================= 设置页：保存流程 =================
        "Applying Settings": "正在应用设置",
        "Validating settings and email address...": "正在校验设置与邮箱地址…",
        "Validation Error": "校验错误",
        "Saving configurations...": "正在保存配置…",
        "Initializing background tasks...": "正在初始化后台任务…",
        "Process Halted": "进程已中止",
        "Save process ended: {msg}": "保存流程结束：{msg}",
        "Settings saved successfully.": "设置已成功保存。",
        "Note: Some selected models are missing locally. Please click 'Download' next to the models to fetch and convert them.":
            "注意：部分已选模型在本地缺失。请点击模型旁的“下载”以获取并转换它们。",
        "Note: Interface language has been changed. Please restart the application to apply it.":
            "注意：界面语言已更改。请重启应用以生效。",
        "Settings Saved": "设置已保存",

        # ================= 设置页：本地 API 服务器 =================
        "Local API Server (OpenAI Compatible)": "本地 API 服务器（OpenAI 兼容）",
        "Auto-start local API & browser sync bridge on launch": "启动时自动运行本地 API 与浏览器同步桥接",
        "Host Address:": "主机地址：",
        "Server Port:": "服务端口：",
        "Access Key:": "访问密钥：",
        "e.g., 127.0.0.1 or 0.0.0.0": "例如：127.0.0.1 或 0.0.0.0",
        "Default: 48600": "默认：48600",
        "Check Port": "检测端口",
        "Port {port} is currently active (Scholar Navis bridge).": "端口 {port} 当前正由 Scholar Navis 桥接服务使用（可用）。",
        "Port {port} is available.": "端口 {port} 可用。",
        "Port {port} is already in use by another process.": "端口 {port} 已被其他进程占用，请更换端口。",
        "Please enter a valid port number (1-65535).": "请输入有效的端口号（1–65535）。",
        "Set a custom API Key to secure your local endpoint (Optional)":
            "设置自定义 API 密钥以保护本地端点（可选）",
        "<i>API Server runs in the background. It shares all active models, RAG, and MCP settings with the GUI. Restart the application to apply port/host changes.</i>":
            "<i>API 服务器在后台运行，与 GUI 共享所有已启用模型、RAG 与 MCP 设置。修改端口/主机后需重启应用才会生效。</i>",

        # ================= 设置页：应用接口（API 密钥） =================
        "Application Interface (API Keys)": "应用接口（API 密钥）",
        "Required for NCBI Tools: e.g. user@university.edu": "NCBI 工具必填：例如 user@university.edu",
        "NCBI API Key (Optional but recommended)": "NCBI API 密钥（可选但推荐）",
        "OpenAlex Premium API Key (Optional)": "OpenAlex 高级 API 密钥（可选）",
        "Semantic Scholar Key (Prevents 429 Errors)": "Semantic Scholar 密钥（可避免 429 错误）",
        "S2 Rate Limit (requests/sec, default: 1.0)": "S2 速率限制（请求/秒，默认 1.0）",
        "GitHub Personal Access Token (Prevents rate limiting)":
            "GitHub 个人访问令牌（可避免速率限制）",
        "NCBI Email:": "NCBI 邮箱：",
        "NCBI API Key:": "NCBI API 密钥：",
        "OpenAlex Key:": "OpenAlex 密钥：",
        "S2 API Key:": "S2 API 密钥：",
        "S2 Rate Limit (req/s):": "S2 速率限制（请求/秒）：",
        "GitHub Token:": "GitHub 令牌：",

        # API 密钥说明（HTML 模板；色值/字重由调用点注入）
        "<div style='line-height: 1.5;'>"
        "<span style='color:{warning}; font-weight:{bold};'>⚠️ NCBI RATE LIMITS:</span> "
        "You MUST provide a valid email address to use NCBI tools. An API Key is "
        "<span style='color:{success}; font-weight:{bold};'>optional but highly recommended</span>. "
        "Without a key, tools will still function but under strict rate limits, which may slow down massive literature retrieval.<br><br>"
        "<span style='color:{accent}; font-weight:{bold};'>INFO & API Keys:</span><br>"
        "• <b>NCBI PubMed:</b> Email is mandatory. Adding an API key increases rate limits from 3 to 10 requests/sec. "
        "<a href='https://account.ncbi.nlm.nih.gov/settings/' style='color:{accent}; text-decoration:none;'>[Apply for NCBI Key]</a><br>"
        "• <b>OpenAlex:</b> Works without a key, but <span style='color:{warning};'>the daily quota is low and 429 Too Many Requests is common</span>. A <b>free</b> API key (sign in with an email, no payment) raises the daily quota 10&times;; paid plans raise it further. "
        "<a href='https://openalex.org/settings/api-key' style='color:{accent}; text-decoration:none;'>[Get OpenAlex API Key]</a><br>"
        "• <b>Semantic Scholar:</b> An API Key severely prevents '429 Too Many Requests' errors during massive literature retrieval. "
        "<a href='https://www.semanticscholar.org/product/api' style='color:{accent}; text-decoration:none;'>[Apply for S2 Key]</a>"
        "</div>":
            "<div style='line-height: 1.5;'>"
            "<span style='color:{warning}; font-weight:{bold};'>⚠️ NCBI 速率限制：</span>"
            "使用 NCBI 工具<b>必须</b>提供有效的邮箱地址。API 密钥"
            "<span style='color:{success}; font-weight:{bold};'>可选但强烈推荐</span>。"
            "不填密钥时工具仍可用，但会受到严格限流，可能拖慢大批量文献检索。<br><br>"
            "<span style='color:{accent}; font-weight:{bold};'>说明与 API 密钥：</span><br>"
            "• <b>NCBI PubMed：</b>邮箱为必填。添加 API 密钥可把限流从 3 次/秒提升到 10 次/秒。"
            "<a href='https://account.ncbi.nlm.nih.gov/settings/' style='color:{accent}; text-decoration:none;'>[申请 NCBI 密钥]</a><br>"
            "• <b>OpenAlex：</b>无密钥也可用，但<span style='color:{warning};'>每日配额较低，经常出现 429 Too Many Requests</span>。<b>免费</b> API 密钥（用邮箱登录、无需付费）可把每日配额提升 10 倍；付费方案更高。"
            "<a href='https://openalex.org/settings/api-key' style='color:{accent}; text-decoration:none;'>[获取 OpenAlex API 密钥]</a><br>"
            "• <b>Semantic Scholar：</b>API 密钥可大幅减少大批量文献检索时的 '429 Too Many Requests' 错误。"
            "<a href='https://www.semanticscholar.org/product/api' style='color:{accent}; text-decoration:none;'>[申请 S2 密钥]</a>"
            "</div>",

        # ================= 关于页 =================
        "Current Release: v{version}": "当前版本：v{version}",
        " Website": " 官网",
        " GitHub": " GitHub",
        " Licenses": " 许可证",
        " Data Providers": " 数据提供方",
        "Licensed under AGPL-3.0 + NO CLAUDE | © {year} {company}":
            "基于 AGPL-3.0 + NO CLAUDE 授权 | © {year} {company}",
        "Third-party components are listed under Licenses, including the optional R runtime and its plotting packages.":
            "第三方组件列于“许可证”中，包括可选的 R 运行时及其绘图包。",
        "Click {n} more time(s) to open developer mode": "再点击 {n} 次可打开开发者模式",
        " (dev channel)": "（dev 通道）",
        "New version {version}{note} available!": "发现新版本 {version}{note}！",
        "Release notes": "更新日志",
        "Download": "下载",

        # 「关于」页免责声明（HTML，无占位符）
        "<b>IMPORTANT DISCLAIMER</b><br><br>"
        "Scholar Navis uses Large Language Models (LLMs). While augmented with RAG and MCP, "
        "AI-generated content may still contain <b>inaccuracies or hallucinations</b>. Users are <b>strictly required</b> "
        "to verify information via provided citations/links. Developers are not liable for any research errors or "
        "academic misconduct arising from the use of this tool.":
            "<b>重要免责声明</b><br><br>"
            "Scholar Navis 使用大语言模型（LLM）。尽管叠加了 RAG 与 MCP，"
            "AI 生成的内容仍可能<b>存在不准确或幻觉</b>。用户<b>必须</b>通过所提供的引用/链接自行核实信息。"
            "对于因使用本工具而产生的任何研究错误或学术不端，开发者概不负责。",

        # ================= 系统日志页 =================
        "<h2>System Run Logs</h2>": "<h2>系统运行日志</h2>",
        " Search": " 搜索",
        " Clear": " 清空",
        "Search logs (Ctrl+F)...": "搜索日志（Ctrl+F）…",
        "Previous (Shift+Enter)": "上一个（Shift+Enter）",
        "Next (Enter)": "下一个（Enter）",
        "Close Search": "关闭搜索",

        # ================= 知识库管理页 =================
        "Project / Library Management": "项目 / 知识库管理",
        " New": " 新建",
        " Import .snp": " 导入 .snp",
        " Edit": " 编辑",
        " Add Files": " 添加文件",
        " Export Project": " 导出项目",
        " Save & Apply All Changes": " 保存并应用所有更改",
        "Changes Staging": "更改暂存",
        "Ready.": "就绪。",
        "Select a library...": "请选择一个知识库…",
        "Filename": "文件名",
        "Size": "大小",
        "Modified": "修改时间",

        # 知识库状态（tr(status.upper()) 动态取键，三个状态都要登记）
        "READY": "就绪",
        "CORRUPTED": "已损坏",
        "BUILDING": "构建中",
        "[{status}] {text}": "[{status}] {text}",
        "Not Downloaded": "未下载",
        "Unknown/External": "未知/外部",
        "{name}   [Model: {model} | Docs: {docs}]": "{name}   ［模型：{model}｜文档数：{docs}］",
        "{count} files ({size} MB)": "{count} 个文件（{size} MB）",
        "Project:": "项目：",
        "Domain:": "领域：",
        "Model:": "模型：",
        "Storage:": "存储：",

        # 文件表格状态（机器可读 key 见 import_tool._STATUS_LABELS）
        "Indexed": "已索引",
        "Renaming...": "重命名中…",
        "Pending Save": "待保存",
        "Unsupported (.docx required)": "不支持（需要 .docx）",

        # 右键菜单 / 重命名
        "Open Source File": "打开源文件",
        "Rename (Stage)": "重命名（暂存）",
        "Delete {n} items (Stage)": "删除 {n} 项（暂存）",
        "Rename File": "重命名文件",
        "New name (Extension '{ext}' will be auto-added):": "新名称（将自动补全扩展名 '{ext}'）：",
        "Cancel": "取消",
        "Confirm": "确认",

        # 暂存状态条
        "Staged: {added} add, {deleted} del, {renamed} rename": "暂存：新增 {added}，删除 {deleted}，重命名 {renamed}",
        " | Info Edited": " | 信息已修改",
        " | FULL REBUILD": " | 需全量重建",
        "KB IS {status}. Locked. Please click 'Edit' -> 'Save' to rebuild, or 'Del'.":
            "知识库状态为 {status}，已锁定。请点击“编辑”->“保存”以重建，或“删除”。",

        # 提交 / 任务结果
        "Action Required": "需要操作",
        "The selected AI model weights are missing or incomplete. Please go to 'Global Settings' to download the model first.":
            "所选 AI 模型权重缺失或不完整。请先前往“全局设置”下载模型。",
        "Synchronizing": "正在同步",
        "Synchronizing database and file index...": "正在同步数据库与文件索引…",
        "Info Updated": "信息已更新",
        "Project metadata saved successfully.": "项目元数据已成功保存。",
        "Task Terminated": "任务已中止",
        "The process was interrupted. The library may be corrupted and require a full rebuild.":
            "进程被中断。知识库可能已损坏，需要完整重建。",
        "The library has been fully synchronized and indexed.": "知识库已完成同步与索引。",
        "Operation ended: {msg}": "操作已结束：{msg}",
        "Operation failed: {msg}": "操作失败：{msg}",
        "Model Incomplete": "模型不完整",
        "The required AI model files are missing or corrupted. Would you like to go to Settings to download them now?":
            "所需的 AI 模型文件缺失或已损坏。要现在前往设置下载吗？",
        "DANGER": "危险",
        "Confirm deletion of '{name}'?": "确定要删除 '{name}' 吗？",

        # 添加文件 / 查重
        "Select Documents": "选择文档",
        "Documents (*.pdf *.md *.txt *.doc *.docx)": "文档 (*.pdf *.md *.txt *.doc *.docx)",
        "Legacy .doc format detected. It will be skipped. Please convert to .docx":
            "检测到旧版 .doc 格式，将被跳过。请转换为 .docx",
        "Large Batch": "大批量导入",
        "You are importing {n} files. This might take a while. Continue?":
            "你正在导入 {n} 个文件，可能需要一些时间。是否继续？",
        "Checking Duplicates": "正在查重",
        "Scanning file signatures...": "正在扫描文件指纹…",
        "Checking {name}...": "正在检查 {name}…",
        "Cancelled": "已取消",
        "File scanning was cancelled by user.": "文件扫描已被用户取消。",
        "Skipped {n} duplicate files.": "已跳过 {n} 个重复文件。",

        # 导出 / 导入项目
        "Export Project": "导出项目",
        "Scholar Navis Project (*.snp);;Zip Archive (*.zip)":
            "Scholar Navis 项目 (*.snp);;Zip 压缩包 (*.zip)",
        "Exporting Project": "正在导出项目",
        "Preparing to pack...": "正在准备打包…",
        "Export Success": "导出成功",
        "Project has been successfully exported.": "项目已成功导出。",
        "Export Halted": "导出已中止",
        "Import Project": "导入项目",
        "Project Bundle (*.snp *.zip)": "项目包 (*.snp *.zip)",
        "Importing Project": "正在导入项目",
        "Reading archive...": "正在读取压缩包…",
        "Import Success": "导入成功",
        "Project has been successfully imported.": "项目已成功导入。",
        "Import Halted": "导入已中止",

        # 模型下载 / 打开源文件
        "Downloader": "下载器",
        "Connecting...": "正在连接…",
        "Model downloaded successfully.": "模型下载成功。",
        "Download task was cancelled.": "下载任务已被取消。",
        "Status: {text}": "状态：{text}",
        "Failed to open file: {err}": "打开文件失败：{err}",

        # ================= 文献追踪页 =================
        "Manage Subscriptions": "管理订阅",
        " Options": " 选项",
        "Add Custom Source": "添加自定义源",
        "Edit Source": "编辑源",
        "Unsubscribe Selected": "退订所选",
        "Import Feeds": "导入订阅源",
        "Export Feeds": "导出订阅源",
        "Last Fetched: {time}": "上次抓取：{time}",
        "Never": "从未",
        "Sync Selected": "同步所选",
        "Search feeds...": "搜索订阅源…",
        "Select All": "全选",
        "Invert": "反选",
        "Analyze Selected": "分析所选",
        "Please check at least one article to analyze.": "请至少勾选一篇要分析的文献。",
        "Export to PDF": "导出为 PDF",
        "Searching...": "搜索中…",
        "Searching for '{query}'...": "正在搜索 '{query}'…",
        "Search failed: {msg}": "搜索失败：{msg}",
        "No articles found matching '{query}'": "未找到与 '{query}' 匹配的文献。",
        "Found {n} relevant articles.": "找到 {n} 篇相关文献。",

        # 文章卡片
        "Open Access (OA)": "开放获取（OA）",
        "Unknown Date": "未知日期",
        " Quick Translate": " 快速翻译",
        " Send to Chat": " 发送到对话",
        " Download OA Article": " 下载 OA 文献",
        " Publisher Link": " 出版商链接",

        # 订阅源管理
        "Custom source added successfully.": "自定义源添加成功。",
        "Please select a feed from the list on the left to edit.": "请在左侧列表中选择要编辑的订阅源。",
        "Export RSS Feeds": "导出 RSS 订阅源",
        "Import RSS Feeds": "导入 RSS 订阅源",
        "JSON Files (*.json)": "JSON 文件 (*.json)",
        "Feeds exported successfully.": "订阅源导出成功。",
        "Export failed: {err}": "导出失败：{err}",
        "Imported {n} new feeds successfully.": "成功导入 {n} 个新订阅源。",
        "Import failed: {err}": "导入失败：{err}",
        "Fetch Checked / Clicked": "抓取已勾选 / 所点项",
        "Unsubscribe Checked / Clicked": "退订已勾选 / 所点项",
        "Please check the box next to the feeds you want to sync.": "请勾选要同步的订阅源前的复选框。",
        "Confirm Bulk Unsubscribe": "确认批量退订",
        "Are you sure you want to remove {n} feeds from your tracker?": "确定要从追踪列表中移除 {n} 个订阅源吗？",
        "Unsubscribed {n} feeds successfully.": "成功退订 {n} 个订阅源。",
        "Subscriptions updated. Current active feeds: {n}.": "订阅已更新。当前有效订阅源：{n} 个。",
        "Built-in Default Source (Cannot edit)": "内置默认源（不可编辑）",
        "Edit Custom Source": "编辑自定义源",
        "Category: {category}\nSource: {name}\nURL: {url}": "分类：{category}\n来源：{name}\nURL：{url}",

        # 抓取
        "Fetching Literature": "正在抓取文献",
        "Syncing {n} feeds...": "正在同步 {n} 个订阅源…",
        "Cancelling... Waiting for tasks to safely terminate.": "正在取消…等待任务安全终止。",
        "Task Cancelled": "任务已取消",
        "Background fetch task successfully terminated.": "后台抓取任务已成功终止。",
        "Literature synced successfully.": "文献同步成功。",
        "Fetch Halted": "抓取已中止",
        "No data available. Select feed and click 'Sync' to pull data.": "暂无数据。请选择订阅源并点击“同步”以拉取数据。",

        # 导出 PDF
        "Please select at least one article to export.": "请至少选择一篇要导出的文献。",
        "PDF Files (*.pdf)": "PDF 文件 (*.pdf)",
        "Exporting to PDF": "正在导出为 PDF",
        "Preparing document layout...": "正在准备文档排版…",
        "Cancelling export... cleaning up temp files...": "正在取消导出…正在清理临时文件…",
        "Generated: {time}": "生成时间：{time}",
        "Open Access": "开放获取",
        "Calculating pages...": "正在计算页数…",
        "Export Cancelled": "导出已取消",
        "PDF export cancelled. Temporary file cleaned.": "PDF 导出已取消，临时文件已清理。",
        "Export cancelled, but partial file is locked by system.": "导出已取消，但部分文件被系统锁定。",
        "Rendering page {current} of {total}...": "正在渲染第 {current} / {total} 页…",
        "Successfully exported {n} pages to PDF.": "成功导出 {n} 页到 PDF。",

        # ================= 对话助手：输入区 =================
        " Main Model:": " 主模型：",
        " KB:": " 知识库：",
        " Pinned": " 固定",
        " Hover": " 悬停",
        " Collapsed": " 折叠",
        "Academic Agent": "学术 Agent",
        "Enable built-in native academic skills (Zero Latency)": "启用内置原生学术技能（零延迟）",
        "External Tools": "外部工具",
        "Enable external MCP servers and custom Python scripts": "启用外部 MCP 服务与自定义 Python 脚本",
        "Deep Mode": "深度研究",
        "Deep research mode.\nOff (default): single-agent answer, faster.\nOn: decompose the query into parallel sub-investigations, then synthesize a section-by-section answer (broader coverage, higher cost)":
            "深度研究模式。\n关闭（默认）：单 Agent 作答，更快。\n开启：把问题分解为并行子调查，再分节汇总（覆盖更广，成本更高）",
        "Tools Filter": "工具过滤",
        " (Tip: tick only what you need — fewer wrong tool calls)":
            "（提示：按需勾选，越精简越不易选错）",
        "Tools Filter: Fetching...": "工具过滤：获取中…",
        "Tools Filter: None": "工具过滤：无",
        "🏷️ Tools Filter: None": "🏷️ 工具过滤：无",
        "⏳ No active skills or MCP servers...": "⏳ 没有启用的技能或 MCP 服务…",
        "Tools Filter: Error": "工具过滤：错误",
        "Tools Filter: All": "工具过滤：全部",
        "Tools Filter: {n} selected": "工具过滤：已选 {n} 个",
        "Export": "导出",
        "Import": "导入",
        "Clear": "清空",
        "Attach": "附件",
        "Folder": "目录",
        "Open the workspace folder for this conversation":
            "用默认文件管理器打开当前对话的工作目录",
        "Failed to open workspace folder: {name}": "无法打开工作目录：{name}",
        "Send": "发送",
        "Stop": "停止",
        "Stopping...": "正在停止…",
        "Load a previously exported conversation archive (.schat / .json)":
            "载入此前导出的对话归档（.schat / .json）",
        "Export the current or all conversations to a .schat archive":
            "把当前对话或全部对话导出为 .schat 归档",
        "Clear all attached contexts": "清除所有已附加的上下文",
        "Please wait for file upload to complete...": "请等待文件上传完成…",
        "Answer the pending question card in the chat first.": "请先回答对话中的待答问题卡。",
        "Context Attached": "已附加上下文",
        "📎 Context Attached": "📎 已附加上下文",
        "📎 Attached: {name}": "📎 已附加：{name}",
        "Ask a question... (Enter to send, Shift+Enter for new line)":
            "输入问题…（Enter 发送，Shift+Enter 换行）",
        "Drag to resize input height (double-click to reset)":
            "拖动调整输入框高度（双击恢复默认）",
        "Knowledge base updated. Clear history to resume chat.": "知识库已更新。请清空历史以继续对话。",
        "The linked knowledge base or model has changed. Continuing may cause context inconsistency. Please click 'Clear' to reset history.":
            "关联的知识库或模型已变更，继续对话可能导致上下文不一致。请点击“清空”重置历史。",

        # ================= 对话助手：拖拽与附件芯片 =================
        "Drop files here to attach": "拖放文件到此处以附加",
        "Unsupported file format.": "不支持的文件格式。",
        "Remove this image": "移除此图片",
        "Remove this attachment": "移除此附件",
        "{name}\n{path}\nClick to open": "{name}\n{path}\n点击打开",

        # ================= 对话助手：附件管理 =================
        "No image found in clipboard.": "剪贴板中未找到图片。",
        "Failed to save clipboard image.": "保存剪贴板图片失败。",
        "Select from Knowledge Base": "从知识库选择",
        "Upload Local File": "上传本地文件",
        "Paste Image from Clipboard": "从剪贴板粘贴图片",
        "Legacy .doc format detected. It may not be fully parsed. Please convert to .docx":
            "检测到旧版 .doc 格式，可能无法完整解析。请转换为 .docx",
        "Some files were skipped: {names}": "部分文件已被跳过：{names}",
        "Attached {n} file(s).": "已附加 {n} 个文件。",
        "{first}, {second} and {rest} more": "{first}、{second} 等 {rest} 个",
        "{n} image(s)": "{n} 张图片",
        "Image not found: {name}": "图片未找到：{name}",
        "Image '{name}' exceeds {limit} MB limit.": "图片 '{name}' 超过 {limit} MB 上限。",
        "Cannot read image '{name}': {err}": "无法读取图片 '{name}'：{err}",
        "Failed to rasterize SVG '{name}'. The file cannot be sent to models.":
            "SVG '{name}' 栅格化失败，该文件无法发送给模型。",
        "Image file not found: {name}": "图片文件未找到：{name}",
        "File not found: {name}": "文件未找到：{name}",

        # ================= 对话助手：导出 / 导入对话 =================
        "There are currently no chat records to export.": "当前没有可导出的聊天记录。",
        "Export Current Conversation": "导出当前对话",
        "Export All Conversations": "导出全部对话",
        "Scholar Navis Conversation (*.schat)": "Scholar Navis 对话归档 (*.schat)",
        "Scholar Navis Conversation (*.schat *.json)":
            "Scholar Navis 对话归档 (*.schat *.json)",
        "Exporting Conversation": "正在导出对话",
        "Packing conversation and embedded files...": "正在打包对话与内嵌文件…",
        "Export Complete": "导出完成",
        "Saved to {name}": "已保存至 {name}",
        "{n} file(s) embedded into the archive.": "已内嵌 {n} 个文件。",
        "{n} file(s) kept as name placeholders (too large or unavailable).":
            "有 {n} 个文件以文件名占位（体积过大或源文件不可用）。",
        "Conversation exported.": "对话导出成功。",
        "Import Conversations": "导入对话",
        "Importing Conversations": "正在导入对话",
        "Reading conversation archive and extracting files...":
            "正在读取对话归档并解包文件…",
        "Rendering {n} message(s)...": "正在渲染 {n} 条消息…",
        "Some messages could not be rendered.": "部分消息未能渲染。",
        "No chat messages were found in the file.": "文件中未找到任何聊天消息。",
        "Lossless (full fidelity).": "无损（完整保真）。",
        "Found {n} message(s).\n{note}\n\nThis will replace the current conversation. Continue?":
            "找到 {n} 条消息。\n{note}\n\n这将替换当前对话。是否继续？",
        "Import Complete": "导入完成",
        "Imported {n} message(s) from:\n{name}": "从以下位置导入 {n} 条消息：\n{name}",
        "Failed to render chat history:\n{err}": "渲染聊天记录失败：\n{err}",
        "Imported {n} message(s).": "已导入 {n} 条消息。",
        "{n} file(s) were not embedded (too large or unavailable); their file names are kept.":
            "有 {n} 个文件未内嵌（体积过大或源文件不可用），仅保留文件名。",
        "{n} file(s) were not embedded; their names are kept.":
            "有 {n} 个文件未内嵌，仅保留文件名。",

        # ================= 对话助手：资产占位 =================
        "Too large to embed (limit {limit} MB). Only the file name is kept.":
            "文件过大，未内嵌（上限 {limit} MB），仅保留文件名。",
        "The conversation reached its embedding limit ({limit} MB). Only the file name is kept.":
            "对话内嵌总量已达上限（{limit} MB），仅保留文件名。",
        "The embedded copy is missing from local storage. Only the file name is kept.":
            "本地内嵌副本缺失，仅保留文件名。",
        "This conversation was saved by an older version that did not embed files. Only the file name is kept.":
            "该对话由旧版本保存，未内嵌文件，仅保留文件名。",
        "The source file is no longer available. Only the file name is kept.":
            "源文件已不可用，仅保留文件名。",
        "Not embedded (over {limit} MB)": "未内嵌（超过 {limit} MB）",
        "Not embedded (storage limit)": "未内嵌（总量超限）",
        "Embedded copy missing": "内嵌副本缺失",
        "Not embedded by an older version": "旧版本未内嵌",
        "Source file unavailable": "源文件不可用",
        "Some attached files were not embedded": "部分附件未内嵌",
        "The source image is not available.": "源图片不可用。",
        "Download failed: {err}": "下载失败：{err}",

        # ================= 对话助手：标签页 =================
        "Default Conversation": "默认对话",
        "New Tab": "新建标签页",
        "Close Tab": "关闭标签页",
        "Open linked browser page": "恢复/打开关联的浏览器标签页",
        "Open Linked Browser Page": "打开关联的浏览器标签页",
        "No linked browser page URL found for this tab.": "该标签页未找到关联的浏览器页面链接。",
        "Opening linked browser page...": "正在浏览器中打开关联标签页...",
        "Failed to open linked browser page.": "打开关联浏览器标签页失败。",
        "Rename Tab": "重命名标签页",
        "Lock Tab": "锁定标签页",
        "Unlock Tab": "解锁标签页",
        "Locked": "已锁定",
        "Tab locked. Unlock it before deleting.": "标签页已锁定，删除前请先解锁。",
        "Tab unlocked.": "标签页已解锁。",
        "This tab is locked. Unlock it first before closing.": "该标签页已锁定，请先解锁后再关闭。",
        "All tabs are locked. Unlock a tab before deleting.": "所有标签页均已锁定，请先解锁后再删除。",
        "Delete All Tabs": "删除所有标签页",
        "Delete all {n} chat tab(s) and clear their conversation history? A fresh empty tab will be created. This action cannot be undone.":
            "确定要删除全部 {n} 个对话标签页并清空其聊天记录吗？删除后将重置为一个全新的空白标签页，此操作无法撤销。",
        "Delete {n} unlocked chat tab(s) and keep {m} locked tab(s)? This action cannot be undone.":
            "确定要删除 {n} 个未锁定的对话标签页并保留 {m} 个已锁定标签页吗？此操作无法撤销。",
        "Deleted all {n} tab(s).": "已删除全部 {n} 个标签页。",
        "Deleted {n} unlocked tab(s); kept {m} locked tab(s).": "已删除 {n} 个未锁定标签页，保留了 {m} 个已锁定标签页。",
        "Found {tabs} conversation(s) with {n} message(s).\n{note}\n\nThey will be opened as new conversations. Continue?":
            "找到 {tabs} 个对话、共 {n} 条消息。\n{note}\n\n将把它们作为新的对话打开。是否继续？",
        "Opening {tabs} conversation(s)...": "正在打开 {tabs} 个对话…",
        "Imported {tabs} conversation(s), {n} message(s) from:\n{name}":
            "已从以下位置导入 {tabs} 个对话、共 {n} 条消息：\n{name}",
        "No chat tab is available to receive the imported conversations.":
            "当前没有可接收导入对话的标签页。",

        # ================= 对话助手：书签 =================
        " Bookmarks": " 书签",
        "Show all bookmarks in this conversation": "查看本对话的全部书签",
        "Add Bookmark": "添加书签",
        "Remove Bookmark": "移除书签",
        "Select some text first.": "请先选中一段文字。",
        "New Bookmark": "新建书签",
        "Title (required)": "标题（必填）",
        "A short name for this bookmark": "为这段文字起一个简短的名字",
        "Description (optional)": "介绍（可选）",
        "Why is this passage worth keeping?": "这段文字为什么值得留存？",
        "Selected text": "选中文字",
        "Color": "颜色",
        "Custom...": "自定义…",
        "Save": "保存",
        "Pick a bookmark color": "选择书签颜色",
        "Bookmarks": "书签集",
        "{n} bookmark(s) in this conversation": "本对话共有 {n} 条书签",
        "No bookmarks yet. Select text in a message, right-click, and choose \"Add Bookmark\".":
            "还没有书签。在消息中选中文字后右键，选择“添加书签”。",
        "Jump": "跳转",
        "Delete": "删除",
        "Close": "关闭",
        "Bookmark added.": "书签已添加。",
        "Bookmark removed.": "书签已移除。",
        "This message cannot be bookmarked.": "这条消息无法添加书签。",
        "A bookmark needs a title.": "书签需要一个标题。",
        "PDF detected. Adding it to this conversation's evidence...":
            "已检测到 PDF，正在加入本对话的证据库…",
        "Full text added to this conversation's evidence.":
            "全文已加入本对话的证据库。",
        "Failed to add the downloaded PDF to the evidence store.":
            "下载的 PDF 未能加入证据库。",
        "Use System Proxy": "使用系统代理",
        "Use the global proxy": "使用全局代理",
        "Off by default: some journals and institutional services auto-login by recognizing your institution's IP, and a proxy replaces that address.":
            "默认关闭：部分期刊/机构服务通过识别机构 IP 自动登录，而代理会换掉这个地址。",
        "Off by default: TAIR and similar resources grant subscription features by recognizing your institution's IP address, and a proxy replaces that address.":
            "默认关闭：TAIR 等资源通过识别机构 IP 授予订阅级功能，而代理会换掉这个地址。",
        "unknown error": "未知错误",
        "System proxy follows the operating system's proxy settings (on Windows the system proxy, elsewhere the HTTP(S)_PROXY environment variables).":
            "系统代理指操作系统层面的代理设置（Windows 读系统代理，其他平台读 "
            "HTTP(S)_PROXY 环境变量）。",
        "Use global proxy for journal browser": "期刊浏览器使用全局代理",
        "Off by default. Some journals and institutional services auto-login by recognizing your institution's IP; using a proxy can break that.":
            "默认关闭。部分期刊/机构服务会通过机构 IP 自动登录，使用代理可能反而失效。",
        "Journal Browser:": "期刊浏览器：",
        "Direct (no proxy) for institutional databases": "机构数据库直连（不走代理）",
        "On by default. TAIR and similar resources grant subscription features by recognizing your institution's IP address; going through a proxy replaces that address and the extra access is lost.":
            "默认开启。TAIR 等资源通过识别机构 IP 授予订阅级功能；走代理会换成代理出口"
            "地址，这部分权限随之消失。",
        "Extra host suffix(es), comma separated, e.g. arabidopsis.org":
            "额外主机后缀（逗号分隔），例如 arabidopsis.org",
        "Leave empty to use the built-in list. Suffixes match the host and its subdomains.":
            "留空则使用内置列表。后缀同时匹配该主机与其子域。",
        "Institutional DBs:": "机构数据库：",
        "Direct Hosts:": "直连主机：",
        "Conversation Evidence": "本对话证据",
        " Evidence": " 证据",
        "Show literature evidence attached to this conversation": "查看本对话已入库的文献证据",
        "Title": "标题", "Year": "年份", "Journal": "期刊",
        "Journal article": "期刊论文", "Review": "综述",
        "Book": "书籍", "Book chapter": "书籍章节", "Monograph": "专著",
        "Conference paper": "会议论文", "Preprint": "预印本",
        "Dataset": "数据集", "Thesis": "学位论文", "Report": "报告",
        "Patent": "专利", "Web page": "网页",
        "Source": "来源",
        "Full text": "全文", "Abstract": "摘要",
        "Refresh": "刷新", "Get full text": "获取全文",
        "Get next missing": "获取下一篇缺失全文",
        "No abstract-only papers with DOI/URL remain.":
            "没有仍只有摘要且有 DOI/URL 的论文了。",
        "Delete private": "删除私有证据",
        "This conversation has {n} evidence item(s), {p} private.":
            "本对话共有 {n} 条证据，其中 {p} 条私有。",
        "This conversation has {n} evidence item(s), {p} private, {f} full text, {a} abstract-only. Select an abstract-only row and click Get full text; log in once and cookies are reused.":
            "本对话共有 {n} 条证据，其中 {p} 条私有、{f} 条全文、{a} 条仅摘要。选中仅摘要条目后点击“获取全文”，登录一次后 Cookie 会复用。",
        "Loading evidence...": "正在读取证据…",
        "Private evidence deleted.": "私有证据已删除。",
        "Delete failed.": "删除失败。",
        # ---- AI 主动请求登录获取付费墙全文 ----
        "Waiting for sign-in: {t}. The conversation resumes after the PDF is saved.":
            "等待登录：{t}。PDF 入库后对话会自动继续。",
        "Sign in to fetch the full text": "登录以获取全文",
        "{t} — the conversation resumes automatically once the PDF is added.":
            "{t} —— 全文加入证据后，对话会自动继续。",
        "Full text saved": "全文已入库",
        "Resuming the conversation: {t}": "正在继续对话：{t}",
        "Full text saved. Resuming the conversation...": "全文已入库，正在继续对话…",
        "Full text obtained: {t}": "已获取全文：{t}",
        "Sign-in cancelled. You can keep typing.": "已取消登录，可以继续输入。",
        "This answer relies on an abstract only. Sign in to fetch the full text of {t}.":
            "本次回答依据的是摘要。登录后可获取《{t}》全文。",
        "Full text needed": "需要论文全文",
        "Skip Remaining": "跳过剩余",
        "Queue: {current} / {total} ({remaining} more waiting)": "队列进度：第 {current} / {total} 篇（还有 {remaining} 篇等待）",
        "Queue: {current} / {total} (last in queue)": "队列进度：第 {current} / {total} 篇（最后 1 篇）",
        # ---- 全文下载进度 ----
        "Downloading…": "正在下载…",
        "elapsed": "已用",
        "remaining": "剩余",
        "Download complete": "下载完成",
        "Download failed.": "下载失败。",
        "Importing…": "正在导入…",
        "Reading metadata…": "正在读取元数据…",
        "Import failed": "导入失败",
        "Imported into the conversation evidence.": "已导入本对话证据库。",
        "Download complete. Importing into evidence…": "下载完成，正在导入证据库…",
        "{t} — only the abstract was used; sign in to fetch the full text.":
            "{t} —— 本轮只用到摘要，登录后可获取全文。",
        "Context:": "上下文：", "Max Output:": "最大输出：",
        "Max Context (Input):": "最大上下文（输入）：",
        "Detect": "探测", "Detecting...": "探测中…",
        "Provider URL and model name are required for detection.":
            "探测上下文窗口与最大输出需要 Provider URL 和模型名。",
        "Main Model:": "主模型：",
        "Not configured (set in Global Settings)": "未配置（请在全局设置中选择主模型）",
        "Multimodal Model:": "多模态模型：",
        "Vision Fallback:": "识图回退：",
        "Vision Fallback": "识图回退",
        "Image Generation:": "图像生成：",
        "Video Generation:": "视频生成：",
        "Image Input:": "图片输入：",
        "Follow main model provider": "跟随主模型服务商",
        "Follow main model": "跟随主模型",
        "(follows main model)": "（跟随主模型）",
        "None (use main model)": "无（使用主模型）",
        "(only for text-only main)": "（仅纯文本主模型需要）",
        "Follow multimodal model": "跟随多模态模型",
        "(follows multimodal model)": "（跟随多模态模型）",
        "Optional dedicated provider & model for AI image generation (e.g., gemini-nano-banana-3, "
        "imagen-4, dall-e-3). Choose 'Follow main model provider' / 'Follow main model' to inherit.":
            "可选的 AI 生图专用服务商与模型（如 gemini-nano-banana-3、imagen-4、dall-e-3）。"
            "选「跟随主模型服务商」/「跟随主模型」时沿用当前主模型配置。",
        "Optional dedicated provider & model for AI video generation (e.g., veo-3.0, "
        "gemini-omni-1.2-flash). Choose 'Follow main model provider' / 'Follow main model' to inherit.":
            "可选的 AI 生视频专用服务商与模型（如 veo-3.0、gemini-omni-1.2-flash）。"
            "选「跟随主模型服务商」/「跟随主模型」时沿用当前主模型配置。",
        "Optional fallback provider & model used ONLY when the active main model cannot read "
        "images (e.g., a text-only model). Leave as 'Follow main model provider' / 'Follow main model' unless needed.":
            "可选的识图回退服务商与模型，仅在当前主模型不支持图片输入（如纯文本模型）时启用。"
            "主流模型均支持原生看图，通常保持「跟随主模型服务商」/「跟随主模型」即可。",
        "Optional dedicated model for AI image generation (e.g., gemini-nano-banana-3, "
        "imagen-4, dall-e-3). 'Follow main model' uses the active main model.":
            "可选的 AI 生图专用模型（如 gemini-nano-banana-3、imagen-4、dall-e-3）。选「跟随主模型」时直接使用当前主模型。",
        "Optional dedicated model for AI video generation (e.g., veo-3.0, "
        "gemini-omni-1.2-flash). 'Follow main model' uses the active main model.":
            "可选的 AI 生视频专用模型（如 veo-3.0、gemini-omni-1.2-flash）。选「跟随主模型」时直接使用当前主模型。",
        "Optional fallback model used ONLY when the active main model cannot read "
        "images (e.g., a text-only model). Most modern main models read images "
        "natively, so leave this as 'None' unless needed.":
            "可选回退模型，仅当当前主模型不支持图片输入（如纯文本模型）时用于辅助识图。主流模型均已支持直接看图，通常保持「无」即可。",
        "Multimodal": "多模态",
        "Image Gen": "图像生成",
        "Video Gen": "视频生成",
        "unknown capability": "能力未知",
        "supports {caps}": "支持 {caps}",
        "no media capability listed": "未标注媒体能力",
        "supports image input": "支持图像输入",
        "does not support image input": "不支持图像输入",
        "supports image output": "支持图像输出",
        "does not support image output": "不支持图像输出",
        "supports video output": "支持视频输出",
        "does not support video output": "不支持视频输出",
        "Auto (detect)": "自动（探测）",
        "Auto (prefer main model)": "自动（优先主模型）",
        "Supports images": "支持图片",
        "No image input": "不支持图片输入",
        "Optional multimodal model. Used to read attached images when the main "
        "model cannot, and as the default model for AI image / video generation. "
        "'Follow main model' falls back to the main model for all three.":
            "可选的多模态模型。主模型无法读图时用它读取附件图片，同时作为 AI "
            "生成图片/视频的默认模型。选“跟随主模型”时三者都回落到主模型。",
        "Whether the MAIN model accepts image input.\n"
        "Modern mainstream models support images natively; Auto sends images directly "
        "unless declared 'No image input' or rejected by the provider.\n"
        "Pick 'Supports images' to force native image input on custom/new models.":
            "主模型是否支持图片输入。\n"
            "现代主流模型均已原生支持看图；「自动」会直接把图片发给主模型，除非声明为「不支持图片输入」或被服务商明确拒收。\n"
            "若自定义/新模型本身可看图，可选「支持图片」强制直发。",
        "Refresh models": "刷新模型表", "Refreshing...": "刷新中…",
        "LiteLLM model metadata refreshed: {n} entries":
            "LiteLLM 模型表已刷新：{n} 条。",
        "Could not refresh LiteLLM model metadata; using the local backup.":
            "无法刷新 LiteLLM 模型表，继续使用本地备份。",
        "Updating LiteLLM model metadata...": "正在更新 LiteLLM 模型元数据…",
        "Model metadata is still updating in the background...":
            "模型元数据仍在后台更新…",
        "Model metadata updated.": "模型元数据已更新。",
        "Update": "更新",
        "Model Metadata:": "模型元数据：",
        "Not updated yet": "尚未更新",
        "Updated {when} · {n} models · v{version}":
            "更新于 {when} · {n} 个模型 · v{version}",
        "Last updated {when} · {n} models · v{version} (stale)":
            "上次更新 {when} · {n} 个模型 · v{version}（已过期）",
        "unknown": "未知",
        "\n\nLiteLLM model table was updated from the bundle.":
            "\n\n已从配置包更新 LiteLLM 模型表。",
        "\n\nLiteLLM model table in the bundle is older; kept the current one.":
            "\n\n配置包里的 LiteLLM 模型表更旧，已保留当前表。",
        "\n\nLiteLLM model table in the bundle was ignored.":
            "\n\n配置包里的 LiteLLM 模型表无效，已忽略。",
        "Model metadata is up to date.": "模型元数据已是最新。",
        "Literature login session cleared.": "文献登录会话已清除。",
        "Could not clear the literature login session.": "未能清除文献登录会话。",

        # ================= 对话助手：链接路由与内置查看器 =================
        "Cannot open the viewer: the QtWebEngine runtime could not be loaded.":
            "无法打开查看器：QtWebEngine 运行库未能加载。",
        "Failed to open the link.": "打开链接失败。",

        # ================= 对话助手：对话流程 =================
        "No Knowledge Base (Direct Chat)": "无知识库（直接对话）",
        "The knowledge base was modified. Chat is currently locked.": "知识库已被修改，对话当前已锁定。",
        "Chat history cleared.": "聊天记录已清空。",
        "Restoring the last conversation...": "正在恢复上一次对话…",
        "Restored the last conversation ({n} messages).": "已恢复上一次对话（{n} 条消息）。",
        "Please answer the pending question card above first (or press Stop to dismiss it).":
            "请先回答上方待答的问题卡（或按“停止”关闭它）。",
        "The conversation is still loading. Please wait a moment.":
            "对话仍在加载中，请稍候。",
        "Cannot edit: The current library has been modified. Please clear chat.":
            "无法编辑：当前知识库已被修改。请清空对话。",
        "Cannot send: the current library has been modified. Please clear chat.":
            "无法发送：当前知识库已被修改。请清空对话。",
        "You can only edit your most recent message.": "只能编辑你最近的一条消息。",
        "Regenerate": "重新发起",
        "Cannot regenerate: the current library has been modified. Please clear chat.":
            "无法重新发起：当前知识库已被修改。请清空对话。",
        "Please wait for the current answer to finish first.": "请先等待当前回答结束。",
        "Nothing to regenerate: the conversation has no question to re-send.":
            "没有可重新发起的内容：当前对话中找不到可重发的提问。",
        "Empty plotting requirement.": "绘图需求为空。",
        "Empty answer.": "答案为空。",
        "The plan is empty.": "计划为空。",
        "Waiting dismissed. You can chat normally now.": "等待已解除，现在可以正常对话。",
        "The AI generation has been stopped by the user.": "AI 生成已被用户停止。",
        "Generation failed due to an error.": "生成因错误而失败。",

        # ================= 深度研究计划卡（deep_plan） =================
        # 卡片与等待文案都是界面说明，跟随界面语言；计划正文（子调查）本身是
        # 任务分解的产物，不在此翻译。
        "Proposed Deep-Research Plan": "深度研究计划（待确认）",
        "Review or edit the sub-investigations below, then confirm to run them in parallel; or answer directly without decomposition.":
            "可在下方查看或修改子调查，确认后并行执行；也可以跳过拆解、直接作答。",
        "Estimated on confirm: {agents} parallel agents + 1 synthesis ({runs} model runs).":
            "确认后预估：{agents} 路并行子调查 + 1 次综合（共 {runs} 次模型调用）。",
        "Query: {query}": "原始问题：{query}",
        "Restore": "还原",
        "Answer Directly": "直接作答",
        "Confirm & Execute": "确认并执行",
        "Executing...": "执行中…",
        "Answering directly...": "直接作答中…",
        "Resolved": "已处理",
        "1. sub-investigation A\n2. sub-investigation B": "1. 子调查 A\n2. 子调查 B",
        "The plan is empty; restore or edit it first.": "计划为空，请先还原或编辑。",
        "Original query missing; please restate your question.": "原始问题丢失，请重新描述你的问题。",
        "I have drafted a deep-research plan with several parallel sub-investigations (see the plan card above). Review or edit the sub-questions, then click 'Confirm & Execute' to start; or click 'Answer Directly' to get a direct answer without decomposition.":
            "我已把你的问题拆解为多个并行子调查（见下方计划卡）：可在卡片里查看或修改子调查，"
            "然后点“确认并执行”开始深度研究；也可以点“直接作答”跳过拆解、直接回答。",

        # ================= 绘图方案卡（plot_plan） =================
        "Proposed Plotting Plan": "绘图方案（待确认）",
        "Click the suggestion below to copy. You may edit the plan freely; if it contains non-English text it will be translated to English automatically.":
            "点击下方方案即可复制。你可以自由修改；若含非英文内容，发送前会自动译为英文。",
        "(no suggestion)": "（暂无建议）",
        "Click to copy the suggestion": "点击复制方案",
        "Edit the plotting requirements here...": "在此修改绘图需求…",
        "Plotting plan copied to clipboard.": "绘图方案已复制到剪贴板。",
        "Translate to English": "译为英文",
        "Confirm & Draw": "确认并绘图",
        "Nothing to copy.": "没有可复制的内容。",
        "Translating to English...": "正在译为英文…",
        "Nothing to translate.": "没有可翻译的内容。",
        "No translator model selected. Enable one in the ribbon first.":
            "未选择翻译模型，请先在功能区启用。",
        "Translated to English. Review and confirm to draw.": "已译为英文，请确认后绘图。",
        "Plan translated to English.": "方案已译为英文。",
        "Translation failed. Check the translator model and try again.":
            "翻译失败，请检查翻译模型后重试。",
        "Translation failed. Check the translator model.": "翻译失败，请检查翻译模型。",
        "The plan is empty. Please enter or edit your requirement.":
            "方案为空，请输入或修改绘图需求。",
        "Translation in progress. Please wait.": "正在翻译，请稍候。",
        "Plan contains non-English text. Translating before sending...":
            "方案含非英文内容，发送前正在翻译…",
        "The plan contains non-English text but no translator is selected. Select a translator model and click 'Translate to English' first.":
            "方案含非英文内容，但未选择翻译模型；请先选择翻译模型并点“译为英文”。",

        # ================= 澄清卡（ask_user） =================
        "Question: {question}": "问题：{question}",
        "My own answer (type below)": "我的答案（在下方输入）",
        "Type your own answer...": "在此输入你自己的答案…",
        "Submit Answer": "提交答案",
        "Submitted": "已提交",
        "Your answer: {answer}": "你的回答：{answer}",
        "Paused for your input — answer the question card above and the task will continue.":
            "已暂停并等待你的输入 — 请在上方问题卡片中作答，任务将继续。",
        "Select an option, or choose “My own answer” to type a reply, then submit.":
            "选择一个选项，或选“我的答案”后输入回答，然后提交。",
        "Answer submitted; waiting for the agent to continue.": "已提交答案，正在等待 agent 继续。",
        "Select an option or type your own answer first.": "请先选择一个选项或填写你自己的答案。",

        # ================= 气泡与复制按钮 =================
        "Copy": "复制",
        "Copied": "已复制",
        "Copy MD": "复制 MD",
        "Copy Suggestion": "复制方案",
        "Copy citation": "复制引文",
        "Copy link": "复制链接",
        "Copy title": "复制标题",
        "Copy DOI": "复制 DOI",
        # ---- External File Write Approval Dialog ----
        "File write approval required": "需要审批本地文件写入",
        "File write approved from browser extension.": "已在浏览器扩展中批准本次文件写入。",
        "File write denied from browser extension.": "已在浏览器扩展中拒绝本次文件写入。",
        "FILE WRITE · Requires approval every time": "文件写入 · 每次均需手动审批",
        "OVERWRITE EXISTING FILE": "将覆盖已有文件",
        "APPEND TO EXISTING FILE": "将追加到已有文件",
        "CREATE NEW FILE": "新建文件",
        "1. Requesting Program": "1. 发起程序与来源",
        "Purpose: {reason}": "写入说明：{reason}",
        "2. Target Location": "2. 写入目标位置",
        "Existing file ({size}) will be overwritten": "已有文件（{size}）将被覆盖",
        "Will append to existing file ({size})": "将向已有文件（{size}）末尾追加内容",
        "New file will be created": "将在该位置新建文件",
        "Show Folder": "打开所在目录",
        "3. Content to Write": "3. 即将写入的内容",
        "(empty content)": "（空内容）",
        "Deny Remaining": "拒绝全部剩余",
        "Approve This Write": "允许本次写入",
        "Write queue: {current} / {total} ({remaining} more waiting)": "写入队列：第 {current} / {total} 项（另有 {remaining} 项等待审批）",
        "Write queue: {current} / {total} (last in queue)": "写入队列：第 {current} / {total} 项（最后一项）",
        "Edit": "编辑",
        "Copy Plain Text": "复制纯文本",
        "Copy Markdown": "复制 Markdown",
        "Plain text successfully copied to clipboard.": "纯文本已复制到剪贴板。",
        "Markdown successfully copied to clipboard.": "Markdown 已复制到剪贴板。",
        "Show Translated Query": "显示译后问题",
        "Hide Translated Query": "隐藏译后问题",
        "Remove Selected Link": "移除所选关联",
        "Clear All Links": "清除全部关联",
        "This PDF is no longer there.": "这份 PDF 已经不在了。",
        "Could not open the file with the system viewer.": "无法用系统查看器打开该文件。",
        "Select the links to remove first.": "请先选中要移除的关联。",
        "{n} link(s) removed.": "已移除 {n} 条关联。",

        # ================= 取全文：系统通知与选择窗口 =================
        "Paper: {paper}": "论文：{paper}",
        "Needed for: {reason}": "用途：{reason}",
        "Link: {url}": "链接：{url}",
        "No response.": "本轮没有产生可显示的回答。",
        "No model provider is configured. Pick one in Global Settings first.":
            "尚未配置模型服务商，请先在全局设置里选择一个。",
        "Download the PDF, then hand it over in the Scholar Navis window.":
            "请下载该论文的 PDF，然后在 Scholar Navis 窗口中交给它。",
        "The full-text picker is waiting for your PDF.":
            "取全文窗口正在等待你选择 PDF。",
        "(no title provided)": "（未提供标题）",
        "(no DOI or link provided)": "（未提供 DOI 或链接）",
        "The answer needs the full text of this paper. Download the PDF in "
        "your browser, then hand it over here.":
            "这条回答需要这篇论文的正文。请在浏览器里下载 PDF，然后交给这个窗口。",
        "The automatic download did not succeed ({detail}).":
            "自动下载没有成功（{detail}）。",
        "No open-access copy was found for this paper.":
            "未找到这篇论文的开放获取副本。",
        "Drop the downloaded PDF here\nor pick it from disk":
            "把下载好的 PDF 拖到这里\n或从磁盘选择",
        "Open Page": "打开页面",
        "Choose PDF": "选择 PDF",
        "Choose the paper's PDF": "选择论文 PDF",
        "That is not a readable PDF file: {name}": "这不是可读取的 PDF 文件：{name}",
        "This file is not a complete PDF yet: {name} "
        "(the download may still be running)":
            "这个文件还不是完整的 PDF：{name}（下载可能尚未完成）",
        "This PDF has no text layer (it looks like a scan), so its text "
        "cannot be read. Please download the publisher's text PDF instead.":
            "这份 PDF 没有文字层（看起来是扫描件），无法读取其中的文字。"
            "请下载出版社的文字版 PDF。",
        "This run is no longer waiting for the full text (it may have been "
        "stopped or timed out). Send the PDF as an attachment instead.":
            "本轮已不再等待全文（可能已被终止或已超时）。请把该 PDF 作为附件直接发送。",

        "Search conversation...": "搜索对话…",
        "Failed to load existing skill: {err}": "加载已有技能失败：{err}",
        "Scholar Navis Conversation (*.schat *.sqlite3 *.db *.json)":
            "Scholar Navis 会话 (*.schat *.sqlite3 *.db *.json)",

        # ================= 工具环境面板（R 运行时与生信工具） =================
        "Tool Environment": "工具环境",
        "External Tools (R and Bioinformatics)": "外置工具（R 与生信）",
        "Detecting external tools...": "正在检测外置工具…",
        "Tool": "工具",
        "Version": "版本",
        "Help": "帮助",
        "Path": "路径",
        "Available": "可用",
        "available": "可用",
        "Unavailable": "不可用",
        "not detected": "未检测到",
        "Platform:": "平台：",
        "Tools:": "工具：",
        "missing:": "缺失：",
        "Re-detect": "重新检测",
        "Open data folder": "打开数据目录",
        "Copy install command": "复制安装命令",
        "Detection failed:": "检测失败：",
        "Failed to build this panel:": "构建本面板失败：",
        "Cannot open:": "无法打开：",
        "Install command copied:": "安装命令已复制：",
        "No build for this platform; the command installs the packages inside WSL.":
            "此平台没有可装的构建；已改为复制在 WSL 发行版内安装这些包的命令。",
        "No build for this platform.": "此平台没有可装的构建。",
        "Tools already installed on this machine are used in preference to the private prefix. A tool's help output is captured once before its first use, so option names always match the installed version.":
            "本机已安装的工具优先于私有前缀使用。每个工具第一次被使用前会先抓取一次"
            "帮助信息，因此参数名始终与已安装的版本一致。",

        # ================= 其他界面提示（存量补全） =================
        # 以下键里是**字面**的反斜杠加 n（不是换行符），因此源串与译文都写 \\n。
        "{name}\\n{path}\\nClick to open": "{name}\\n{path}\\n点击打开",
        "Category: {category}\\nSource: {name}\\nURL: {url}":
            "分类：{category}\\n来源：{name}\\nURL：{url}",
        "Failed to apply settings to UI:\\n{err}": "无法把设置应用到界面：\\n{err}",
        "Configuration bundle has been securely saved to:\\n{path}":
            "配置包已安全保存到：\\n{path}",
        "Imported {n} message(s) from:\\n{name}": "已从以下来源导入 {n} 条消息：\\n{name}",
        "Imported {tabs} conversation(s), {n} message(s) from:\\n{name}":
            "已从以下来源导入 {tabs} 个会话、{n} 条消息：\\n{name}",
        "Failed to render chat history:\\n{err}": "渲染对话历史失败：\\n{err}",
        "1. sub-investigation A\\n2. sub-investigation B":
            "1. 子调查 A\\n2. 子调查 B",
        # Windows 路径示例；源串本身用了双反斜杠，译文保持一致以免视觉上不一致。
        "Rscript path, e.g. C:\\\\Program Files\\\\R\\\\R-4.3.1\\\\bin\\\\Rscript.exe":
            "Rscript 路径，例如 C:\\\\Program Files\\\\R\\\\R-4.3.1\\\\bin\\\\Rscript.exe",
        # ================= 开发者：LiteLLM 模型表视图 =================
        "LiteLLM Model Configuration": "LiteLLM 模型配置",
        "Search models, e.g. gpt-4o / gemini / deepseek":
            "搜索模型，例如 gpt-4o / gemini / deepseek",
        "Search a model above to inspect its metadata.":
            "在上方搜索模型以查看它的元数据。",
        "No metadata for '{name}' in the current table.":
            "当前模型表中没有 {name} 的元数据。",
        "{n} models · updated {when} · v{version}":
            "{n} 个模型 · 更新于 {when} · v{version}",
        "Using the table bundled with litellm": "使用 litellm 自带模型表",
        "Overview": "概览",
        "Table key": "表中键名",
        "Model type": "模型类型",
        "Provider": "服务商",
        "Context window": "上下文窗口",
        "Max output": "最大输出",
        "Input price": "输入价格",
        "Output price": "输出价格",
        "Cached input price": "缓存输入价格",
        "Knowledge cutoff": "知识截止",
        "Deprecation date": "弃用日期",
        "Capabilities": "能力",
        "Other metadata": "其他元数据",
        "Chat": "对话",
        "Completion": "补全",
        "Image generation": "生图",
        "Video generation": "视频生成",
        "Embedding": "向量化",
        "Rerank": "重排",
        "Speech synthesis": "语音合成",
        "Audio transcription": "语音转写",
        "Responses": "Responses",
        "Moderation": "内容审核",
        "Search": "搜索",
        "OCR": "OCR",
        "Function calling": "函数调用",
        "Vision input": "视觉输入",
        "Image input": "图像输入",
        "Image output": "图像输出",
        "Video input": "视频输入",
        "Video output": "视频输出",
        "Audio input": "音频输入",
        "Audio output": "音频输出",
        "Img": "图像",
        "Vid": "视频",
        "Aud": "音频",
        "Capabilities: Unknown": "能力：未知",
        "Input modalities": "输入模态",
        "Output modalities": "输出模态",
        "Input:": "输入：",
        "Output:": "输出：",
        "Unknown (LiteLLM has no entry for this model)": "未知（LiteLLM 无该模型条目）",
        "Capabilities:": "能力：",
        "Supported": "支持",
        "Not supported": "不支持",
        " (handled by {model})": "（由 {model} 负责）",
        "Handled by {model}": "由 {model} 负责",
        "fallback: {model}": "回退：{model}",
        "No multimodal fallback configured.": "未配置多模态回退模型。",
        "No vision fallback configured.": "未配置识图回退模型。",
        "PDF input": "PDF 输入",
        "JSON schema response": "JSON Schema 响应",
        "Prompt caching": "提示缓存",
        "Reasoning": "推理",
        "System messages": "系统消息",
        "Tool choice": "工具选择",
        "Parallel tool calls": "并行工具调用",
        "Image embedding input": "图像向量输入",
        "Web search": "联网搜索",
        "Copied to clipboard.": "已复制到剪贴板。",
        "Yes": "是",
        "No": "否",
        "Type to filter…": "输入以筛选…",
        "Ask the provider's /models metadata for the context window and max "
        "output tokens; fall back to LiteLLM's table when the provider does "
        "not expose them.":
            "向服务商的 /models 元数据查询上下文窗口与最大输出 token；"
            "服务商未提供时回落到 LiteLLM 模型表。",
        "Detected: context {ctx} tokens · max output {out} tokens":
            "已探测：上下文 {ctx} token · 最大输出 {out} token",
        "Detected context window: {n} tokens · max output unknown":
            "已探测上下文窗口：{n} token · 最大输出未知",
        "Detected max output: {n} tokens · context window unknown":
            "已探测最大输出：{n} token · 上下文窗口未知",
        "Neither the provider nor LiteLLM exposes limits for this model. "
        "Fill them manually.":
            "服务商与 LiteLLM 都没有该模型的上限信息，请手动填写。",

        # ================= 对话错误面板（llm_errors / error_panel / r_engine） =================
        "▸ Show Technical Details": "▸ 查看技术详情",
        "▾ Hide Technical Details": "▾ 收起技术详情",
        "Generation Error": "生成出错",
        "Generation Terminated": "生成已终止",
        "Provider message: {provider}": "服务端返回：{provider}",
        "API Key Missing": "缺少 API Key",
        "Authentication Failed (HTTP 401)": "认证失败（HTTP 401）",
        "Permission Denied (HTTP 403)": "权限不足（HTTP 403）",
        "Model Not Found (HTTP 404)": "未找到模型或接口（HTTP 404）",
        "Request Timeout": "请求超时",
        "Request Timeout (HTTP 408)": "请求超时（HTTP 408）",
        "Rate Limit (HTTP 429)": "请求频率或额度受限（HTTP 429）",
        "Rate Limit Exceeded": "触发速率限制",
        "Service Unavailable (HTTP 503)": "服务暂不可用（HTTP 503）",
        "Connection Failed": "网络连接失败",
        "Context Window Exceeded": "超出上下文长度上限",
        "Content Blocked by Safety Filter": "内容未通过安全审查",
        "Model Does Not Support Chat (HTTP 400)": "当前模型不支持对话模式（HTTP 400）",
        "Tool Calling Not Supported (HTTP 400)": "当前模型不支持工具调用（HTTP 400）",
        "Image Format Not Accepted": "图片格式不被支持",
        "Model Cannot Read Images": "当前模型不支持读取图片",
        "Image Reading Failed": "图片识别失败",
        "No Model Configured": "未配置主模型",
        "Translation Failed": "查询翻译失败",
        "Provider Error": "服务商返回错误",
        "Provider Server Error": "服务商服务端错误",
        "System Error": "系统错误",
        "Provider Error (HTTP {code})": "服务商请求错误（HTTP {code}）",
        "Provider Server Error (HTTP {code})": "服务商服务端错误（HTTP {code}）",
        "The request could not be completed. See Technical Details for the raw error.":
            "请求未能完成，请展开下方「技术详情」查看原始报错。",
        "The model provider rejected the request because the selected model does not "
        "support image input.\n\n"
        "How to fix (choose one):\n"
        "1. Switch the Main Model to a model that accepts images, or configure a "
        "Vision Fallback under Global Settings > LLM;\n"
        "2. Or remove the image attachments and retry with plain text.\n\n"
        "{provider_block}":
            "服务商拒绝了本次请求，因为当前所选模型不支持图片输入。\n\n"
            "解决方法（任选其一）：\n"
            "1. 前往「全局设置 > LLM」，切换为支持图片输入的主模型，或在「识图回退」中配置辅助识图模型；\n"
            "2. 或移除图片附件，仅用纯文本重新发送。\n\n"
            "{provider_block}",
        "The provider rejected the image file format. The model may still support "
        "images in general, just not this format.\n\n"
        "How to fix (choose one):\n"
        "1. Convert the image to PNG or JPEG and re-attach;\n"
        "2. Or re-export / re-screenshot the chart as PNG, then retry;\n"
        "3. Or remove the image attachments and send the question as plain text.\n\n"
        "{provider_block}":
            "服务商拒绝了该图片文件格式。模型本身可能支持图片，但不支持当前格式。\n\n"
            "解决方法（任选其一）：\n"
            "1. 将图片转换为 PNG 或 JPEG 后重新添加；\n"
            "2. 或将图表重新导出 / 截图为 PNG 后重试；\n"
            "3. 或移除图片附件，改为纯文本提问。\n\n"
            "{provider_block}",
        "The selected model does not support multi-turn chat or system+conversation "
        "requests (it may be a specialized, preview, or single-turn-only model).\n\n"
        "How to fix:\n"
        "1. Open Global Settings > LLM and switch to a standard chat model "
        "(e.g., Gemini Pro/Flash, GPT, DeepSeek, Qwen);\n"
        "2. Start a new conversation and resend your question.\n\n"
        "{provider_block}":
            "当前所选模型不支持多轮对话或系统提示词对话模式（它可能是专用模型、内部预览模型或仅支持单轮补全的模型）。\n\n"
            "解决方法：\n"
            "1. 打开「全局设置 > LLM」，切换为标准对话模型（如 Gemini Pro/Flash、GPT、DeepSeek、Qwen 等）；\n"
            "2. 新建对话后重新发送问题。\n\n"
            "{provider_block}",
        "Claude / Anthropic Prohibited": "已禁止使用 Claude / Anthropic",
        "Claude and Anthropic models, endpoints, and clients are strictly prohibited by the Scholar Navis NO CLAUDE license and policy.":
            "根据 Scholar Navis 的 NO CLAUDE 许可协议与代码级限制策略，严禁使用任何 Claude / Anthropic 模型、接口端点或客户端。",
        "The selected model or endpoint rejected the tool/function-calling parameters "
        "sent by the agent.\n\n"
        "How to fix:\n"
        "1. Switch to a model that supports function/tool calling in Global Settings > LLM;\n"
        "2. Or disable external MCP / local tools if this endpoint only supports plain chat.\n\n"
        "{provider_block}":
            "当前模型或接口拒绝了 Agent 发送的工具/函数调用（tool calling）参数。\n\n"
            "解决方法：\n"
            "1. 在「全局设置 > LLM」中切换为支持函数/工具调用的模型；\n"
            "2. 或若该接口仅支持纯文本对话，请先停用外部 MCP / 本地工具后再试。\n\n"
            "{provider_block}",
        "The provider rejected this request under its safety or content policy. "
        "If retrieved context was attached, the app already retried once with it removed.\n\n"
        "How to fix:\n"
        "1. Rephrase the prompt or remove sensitive excerpts from attachments or chat history;\n"
        "2. Start a new chat if earlier turns contain flagged content;\n"
        "3. Or switch to another model or provider.\n\n"
        "{provider_block}":
            "服务商依据安全或内容审核策略拒绝了本次请求。若附带了检索上下文，程序已自动剥离并重试过一次。\n\n"
            "解决方法：\n"
            "1. 调整提问措辞，或移除附件与历史记录中可能触发敏感词的内容；\n"
            "2. 若早期对话轮次触发了风控，请新建对话后重试；\n"
            "3. 或切换其他模型/服务商。\n\n"
            "{provider_block}",
        "The conversation history, attachments, or retrieved evidence exceed this model's "
        "maximum context window.\n\n"
        "How to fix:\n"
        "1. Start a new chat or shorten your prompt;\n"
        "2. Remove large attachments, or switch to a model with a larger context window "
        "in Global Settings > LLM.\n\n"
        "{provider_block}":
            "当前对话历史、附件或检索到的证据文本超出了该模型的最大上下文窗口。\n\n"
            "解决方法：\n"
            "1. 新建对话或精简当前提问内容；\n"
            "2. 移除体积较大的附件，或在「全局设置 > LLM」中切换为上下文窗口更大的模型。\n\n"
            "{provider_block}",
        "The provider rejected the request (HTTP 400 Bad Request). This usually means "
        "the selected model rejected a parameter, message format, or account setting.\n\n"
        "How to fix:\n"
        "1. Verify the Model ID and API Base URL in Global Settings > LLM;\n"
        "2. Check whether this model supports chat and tool calling, or switch to another model;\n"
        "3. Inspect Technical Details below for the provider's full error payload.\n\n"
        "{provider_block}":
            "服务商拒绝了本次请求（HTTP 400 Bad Request），通常是因为所选模型不接受当前参数、消息格式或账号配置。\n\n"
            "解决方法：\n"
            "1. 前往「全局设置 > LLM」核对模型名称（Model ID）与 API Base URL；\n"
            "2. 确认该模型支持常规对话与工具调用，或尝试切换其他模型；\n"
            "3. 展开下方「技术详情」查看服务商返回的完整错误信息。\n\n"
            "{provider_block}",
        "The provider rejected your API key (HTTP 401 Unauthorized).\n\n"
        "How to fix:\n"
        "1. Open Global Settings > LLM and verify the API key was copied completely without extra spaces;\n"
        "2. Confirm the key belongs to this provider/endpoint and has not expired or been revoked;\n"
        "3. Save and retry.\n\n"
        "{provider_block}":
            "服务商拒绝了你的 API Key（HTTP 401 未授权）。\n\n"
            "解决方法：\n"
            "1. 打开「全局设置 > LLM」，检查 API Key 是否复制完整且前后无多余空格；\n"
            "2. 确认该 Key 属于当前服务商/端点，且未过期或被吊销；\n"
            "3. 保存设置后重试。\n\n"
            "{provider_block}",
        "Your API key is recognized, but access to this model or endpoint was denied "
        "(HTTP 403 Forbidden).\n\n"
        "How to fix:\n"
        "1. Confirm the selected model is enabled for your account and billing/quota is active;\n"
        "2. Check whether your region or IP is supported by this provider;\n"
        "3. Or switch to another model or provider.\n\n"
        "{provider_block}":
            "API Key 有效，但当前账号无权访问该模型或接口（HTTP 403 拒绝访问）。\n\n"
            "解决方法：\n"
            "1. 确认账号已开通所选模型，且计费/额度状态正常；\n"
            "2. 检查当前网络出口地区或 IP 是否在服务商支持范围内；\n"
            "3. 或切换其他模型/服务商。\n\n"
            "{provider_block}",
        "The requested model or API endpoint could not be found (HTTP 404 Not Found).\n\n"
        "How to fix:\n"
        "1. Open Global Settings > LLM and check the API Base URL (including '/v1' if required);\n"
        "2. Click Fetch to refresh available models and pick a valid Model ID;\n"
        "3. Save and retry.\n\n"
        "{provider_block}":
            "找不到指定的模型或 API 端点（HTTP 404 Not Found）。\n\n"
            "解决方法：\n"
            "1. 打开「全局设置 > LLM」，检查 API Base URL 是否正确（部分服务商需包含 /v1 后缀）；\n"
            "2. 点击获取（Fetch）刷新可用模型列表，重新选择有效的 Model ID；\n"
            "3. 保存设置后重试。\n\n"
            "{provider_block}",
        "The model provider did not respond before the request timed out.\n\n"
        "How to fix:\n"
        "1. Check your network connection or proxy settings;\n"
        "2. Retry, shorten a very large prompt/attachment, or switch to a faster model "
        "in Global Settings > LLM.\n\n"
        "{provider_block}":
            "模型服务商在超时时间内未返回响应。\n\n"
            "解决方法：\n"
            "1. 检查当前网络连接与代理配置是否稳定；\n"
            "2. 稍后重试、精简过长的输入/附件，或在「全局设置 > LLM」中换用响应更快的模型。\n\n"
            "{provider_block}",
        "Too many requests were sent in a short time, or your account has reached its "
        "rate or quota limit.\n\n"
        "How to fix:\n"
        "1. Wait a moment and retry;\n"
        "2. Check your API quota, balance, or concurrency limits on the provider dashboard;\n"
        "3. Or switch to another model or provider.\n\n"
        "{provider_block}":
            "短时间内发送了过多请求，或账号已达到速率/配额上限。\n\n"
            "解决方法：\n"
            "1. 稍等片刻后重试；\n"
            "2. 前往服务商控制台检查 API 配额、账户余额或并发限制；\n"
            "3. 或切换其他模型/服务商。\n\n"
            "{provider_block}",
        "The upstream model provider or proxy gateway encountered an internal error (HTTP {code}).\n\n"
        "How to fix:\n"
        "1. Wait a moment and retry — upstream 5xx errors are usually temporary;\n"
        "2. If using a third-party relay or local proxy, verify that the gateway and upstream service are healthy;\n"
        "3. Or switch to an alternative model or provider.\n\n"
        "{provider_block}":
            "上游模型服务商或中转网关发生内部错误（HTTP {code}）。\n\n"
            "解决方法：\n"
            "1. 稍等片刻后重试（上游 5xx 错误通常为临时故障）；\n"
            "2. 若使用了第三方中转站或本地代理，请确认网关与上游服务状态正常；\n"
            "3. 或切换为备用模型/服务商。\n\n"
            "{provider_block}",
        "The provider service is currently overloaded, under maintenance, or temporarily "
        "unavailable (HTTP 503).\n\n"
        "How to fix:\n"
        "1. Wait a few moments and retry;\n"
        "2. Or switch to another model or provider in Global Settings > LLM.\n\n"
        "{provider_block}":
            "服务商当前负载过高、正在维护或暂时不可用（HTTP 503）。\n\n"
            "解决方法：\n"
            "1. 稍等片刻后重试；\n"
            "2. 或前往「全局设置 > LLM」切换其他模型/服务商。\n\n"
            "{provider_block}",
        "Failed to establish a network connection to the API endpoint.\n\n"
        "How to fix:\n"
        "1. Check your internet connection and verify the API Base URL in Global Settings > LLM;\n"
        "2. Check Proxy Settings (System Proxy / Custom Proxy / Off) — if using a local endpoint "
        "such as Ollama, make sure the service is running;\n"
        "3. Expand Technical Details below for the underlying network/TLS error.\n\n"
        "{provider_block}":
            "无法连接到 API 服务端点。\n\n"
            "解决方法：\n"
            "1. 检查网络连接，并在「全局设置 > LLM」中核对 API Base URL；\n"
            "2. 检查网络代理设置（系统代理 / 自定义代理 / 关闭）——若连接 Ollama 等本地服务，请确认服务已启动；\n"
            "3. 展开下方「技术详情」查看底层网络/TLS 报错。\n\n"
            "{provider_block}",
        "No API key is configured for the selected provider.\n\n"
        "How to fix:\n"
        "1. Open Global Settings > LLM;\n"
        "2. Enter a valid API key for the active provider (or switch to a local provider such as Ollama);\n"
        "3. Save and resend your question.":
            "当前所选服务商尚未配置 API Key。\n\n"
            "解决方法：\n"
            "1. 打开「全局设置 > LLM」；\n"
            "2. 为当前启用的服务商填写有效的 API Key（或切换为 Ollama 等本地模型）；\n"
            "3. 保存设置后重新发送问题。",
        "The provider returned HTTP {code} and could not complete the request.\n\n"
        "How to fix:\n"
        "1. Verify the API Base URL, Model ID, and parameters in Global Settings > LLM;\n"
        "2. Expand Technical Details below for the provider's raw response.\n\n"
        "{provider_block}":
            "服务商返回了 HTTP {code}，未能完成请求。\n\n"
            "解决方法：\n"
            "1. 前往「全局设置 > LLM」核对 API Base URL、模型名称与请求参数；\n"
            "2. 展开下方「技术详情」查看服务商原始返回。\n\n"
            "{provider_block}",
        "An unexpected error interrupted this request.\n\n"
        "How to fix:\n"
        "1. Retry the request; if it persists, verify your model and network settings in Global Settings > LLM;\n"
        "2. Expand Technical Details below for the full error trace.\n\n"
        "{provider_block}":
            "发生未预期错误，请求被中断。\n\n"
            "解决方法：\n"
            "1. 请重试；若持续出现，请前往「全局设置 > LLM」检查模型与网络设置；\n"
            "2. 展开下方「技术详情」查看完整错误信息。\n\n"
            "{provider_block}",
        "The current model cannot accept image input, and no vision "
        "fallback model is selected.\n\nHow to fix:\n"
        "1. Open Global Settings > LLM;\n"
        "2. Pick a provider under 'Vision Fallback' (or set 'Image Input' "
        "to 'Supports images' if this model can read images);\n"
        "3. Save, then send the question again.":
            "当前主模型不支持图片输入，且未配置识图回退模型。\n\n解决方法：\n"
            "1. 打开「全局设置 > LLM」；\n"
            "2. 在「识图回退」下选择一个支持识图的服务商（若当前模型本身支持识图，也可将「图片输入」设为「支持图片」）；\n"
            "3. 保存设置后重新发送问题。",
        "The vision fallback model {model} could not read the attached "
        "image(s).\n\nHow to fix:\n"
        "1. Check that its provider has a valid API key and a vision-capable "
        "model;\n2. Pick a different model under 'Vision Fallback';\n"
        "3. Send the question again.":
            "识图回退模型 {model} 无法读取附加的图片。\n\n解决方法：\n"
            "1. 检查该服务商是否配置了有效的 API Key 与具备视觉能力的模型；\n"
            "2. 在「识图回退」中换用其他模型；\n"
            "3. 重新发送问题。",
        "This turn cannot start because no main model is available.\n\n"
        "How to fix:\n"
        "1. Open Global Settings and pick a provider with a valid API key;\n"
        "2. Make sure the selected provider has a model name;\n"
        "3. Save, then send the question again.":
            "当前没有可用的主模型，无法开始本轮对话。\n\n解决方法：\n"
            "1. 打开「全局设置」，选择一个已填写有效 API Key 的服务商；\n"
            "2. 确保所选服务商已设置模型名称；\n"
            "3. 保存设置后重新发送问题。",
        "The translation model failed while translating your query.\n\n"
        "How to fix:\n"
        "1. Verify the Translation Model API key, Base URL, and model name in "
        "Global Settings > LLM;\n"
        "2. Or uncheck separate translation so the main model handles the query directly.":
            "翻译模型在翻译你的提问时请求失败。\n\n解决方法：\n"
            "1. 前往「全局设置 > LLM」核对翻译模型的 API Key、Base URL 与模型名称；\n"
            "2. 或关闭独立翻译步骤，直接由主模型理解并处理提问。",
        "R Runtime Not Found": "未检测到 R 运行时",
        "R Plotting Packages Missing": "缺少 R 绘图包",
        "Chart Rendering Failed": "图表渲染失败",
        "  NixOS: nix-shell -p R   (or add pkgs.R to environment.systemPackages)\n"
        "  For plotting you additionally need the R packages — see the R.withPackages "
        "command in the package guidance.":
            "  NixOS：nix-shell -p R   （或将 pkgs.R 加入 environment.systemPackages）\n"
            "  绘图还需额外安装 R 包——请参考下方包安装指引中的 R.withPackages 命令。",
        "  Windows: winget install RProject.R   "
        "(or download the installer from {url}bin/windows/base/)":
            "  Windows：winget install RProject.R   （或从 {url}bin/windows/base/ 下载安装包）",
        "  macOS: brew install r": "  macOS：brew install r",
        "  Debian/Ubuntu: sudo apt install -y r-base": "  Debian/Ubuntu：sudo apt install -y r-base",
        "  Fedora/RHEL: sudo dnf install -y R": "  Fedora/RHEL：sudo dnf install -y R",
        "  Arch: sudo pacman -S --needed r": "  Arch：sudo pacman -S --needed r",
        "  Alpine: sudo apk add R": "  Alpine：sudo apk add R",
        "  Download and install R from {url}": "  请从 {url} 下载并安装 R",
        "Visualization needs an R runtime, and none was found on this machine.\n\n"
        "How to fix:\n"
        "{install_hint}\n"
        "Then set the Rscript path under Settings > R Environment, or add it to PATH.":
            "可视化绘图需要 R 运行时，当前机器未检测到可用的 R。\n\n"
            "解决方法：\n"
            "{install_hint}\n"
            "随后在「设置 > R 环境」中指定 Rscript 路径，或将其加入系统 PATH。",
        "The figure was not rendered: R is installed, but these plotting packages "
        "are missing:\n"
        "  {missing}\n\n"
        "{pkg_guidance}":
            "未能渲染图表：已检测到 R，但缺少以下绘图包：\n"
            "  {missing}\n\n"
            "{pkg_guidance}",
        "How to fix:\n"
        "  Settings > R Environment > Install missing packages\n"
        "  Packages are installed into the private library: {lib_dir}\n"
        "  Your system R stays untouched; R_LIBS_USER points at that library, so the "
        "packages are used without changing the system environment.\n\n"
        "The R interpreter on PATH here lives in a read-only store, so running "
        "install.packages() by hand cannot work; the in-app install writes to the "
        "private library instead.\n"
        "Alternative: nix-shell -p 'R.withPackages (ps: with ps; [ {nix_expr} ])'\n\n"
        "If this machine has no usable R runtime at all: Settings > R Environment > "
        "Download private R runtime installs a prebuilt runtime that needs no compiler.":
            "解决方法：\n"
            "  设置 > R 环境 > 安装缺失包\n"
            "  绘图包将安装到应用私有库：{lib_dir}\n"
            "  系统 R 保持不动；通过 R_LIBS_USER 指向该私有库即可生效。\n\n"
            "当前 PATH 中的 R 位于只读存储区，手动执行 install.packages() 会失败；应用内安装会自动写入上述私有库。\n"
            "备选方案：nix-shell -p 'R.withPackages (ps: with ps; [ {nix_expr} ])'\n\n"
            "若本机完全没有可用的 R 运行时：可在「设置 > R 环境 > 下载私有 R 运行时」获取免编译预构建版本。",
        "How to fix:\n"
        "  Settings > R Environment > Install missing packages\n"
        "  Packages are installed into the private library: {lib_dir}\n"
        "  Your system R stays untouched; R_LIBS_USER points at that library, so the "
        "packages are used without changing the system environment.\n\n"
        "Alternative: install your distribution's packaged R libraries "
        "(apt: r-cran-*, dnf: R-*, pacman: r-*).\n\n"
        "If this machine has no usable R runtime at all: Settings > R Environment > "
        "Download private R runtime installs a prebuilt runtime that needs no compiler.":
            "解决方法：\n"
            "  设置 > R 环境 > 安装缺失包\n"
            "  绘图包将安装到应用私有库：{lib_dir}\n"
            "  系统 R 保持不动；通过 R_LIBS_USER 指向该私有库即可生效。\n\n"
            "备选方案：也可使用发行版软件源提供的 R 包（apt: r-cran-*、dnf: R-*、pacman: r-*）。\n\n"
            "若本机完全没有可用的 R 运行时：可在「设置 > R 环境 > 下载私有 R 运行时」获取免编译预构建版本。",
        "R could not render this figure. Typical causes: an optional package for this "
        "chart type is absent, a column/type mismatch in the data, a timeout, or an "
        "error in the generated plot spec.\n\n"
        "R: {version} ({executable})\n"
        "See Technical Details for R's own error output.":
            "R 未能成功渲染该图表。常见原因包括：缺少该图型所需的可选扩展包、数据列类型不匹配、运行超时，或生成的绘图脚本存在错误。\n\n"
            "R 版本：{version}（{executable}）\n"
            "请展开下方「技术详情」查看 R 的原始报错输出。",
        # ---- Generation & Gemini Native Parameters ----
        "Sampling temperature (0.0 - 2.0).\nLeave empty for the model/provider default.":
            "采样温度（0.0 - 2.0）。\n留空则使用模型/服务商默认值。",
        "Nucleus sampling Top-P (0.0 - 1.0).\nLeave empty for the model/provider default.":
            "核采样阈值 Top-P（0.0 - 1.0）。\n留空则使用模型/服务商默认值。",
        "Temperature:": "温度 (Temp):",
        "Top P:": "Top P:",
        "Generation Params:": "生成参数:",
        "Gemini Native Parameters": "Gemini 原生专属参数",
        "DeepSeek Native Parameters": "DeepSeek 原生专属参数",
        "Enabled (Thinking)": "开启（深度思考）",
        "Disabled (Fast)": "关闭（快速模式）",
        "None (Off)": "关闭（None）",
        "High (Recommended)": "高（推荐）",
        "Max (Deepest)": "最高（Max）",
        "Auto (Text)": "自动（文本）",
        "JSON Object": "JSON 对象",
        "Disabled (Local Parser Only)": "关闭（仅本地解析）",
        "Text Recognition (Scanned PDF / Docs)": "文本识别（扫描版 PDF / 文档兜底）",
        "Rich Layout (Tables & Formulas)": "富版面识别（表格与公式优先）",
        "Mode:": "模式:",
        "Effort:": "思考强度:",
        "Freq Penalty:": "频率惩罚:",
        "Pres Penalty:": "存在惩罚:",
        "Format:": "输出格式:",
        "Penalties & Output:": "惩罚与输出:",
        "DeepSeek Web Search & Fetch": "DeepSeek 网页搜索与抓取",
        "OCR:": "OCR 识别:",
        "DeepSeek Tools:": "DeepSeek 工具:",
        "Toggle DeepSeek thinking mode (extra_body.thinking.type).\nAuto leaves control to the selected model (e.g. deepseek-reasoner vs deepseek-chat).":
            "切换 DeepSeek 思考模式（extra_body.thinking.type）。\n自动模式下由所选模型决定（如 deepseek-reasoner 与 deepseek-chat）。",
        "Reasoning effort level for DeepSeek thinking models (none / low / high / max).\nUse 'none' to disable thinking, 'high' for general research, 'max' for deepest reasoning.":
            "控制 DeepSeek 思考强度（none / low / high / max）。\n选 none 关闭思考，high 适合日常科研检索，max 适合最高难度复杂推理。",
        "Whether to display DeepSeek reasoning_content in the thinking panel.":
            "是否在思考面板中展示 DeepSeek 返回的推理过程（reasoning_content）。",
        "Frequency penalty (-2.0 to 2.0). Positive values reduce repetition.\nLeave empty for the model default.":
            "频率惩罚（-2.0 到 2.0），正值可减少重复用词。\n留空则使用模型默认值。",
        "Presence penalty (-2.0 to 2.0). Positive values encourage introducing new topics.\nLeave empty for the model default.":
            "存在惩罚（-2.0 到 2.0），正值鼓励引入新主题与表达。\n留空则使用模型默认值。",
        "Output format for non-tool DeepSeek completions (Text or JSON Object).":
            "DeepSeek 非工具调用回复的输出格式（普通文本或 JSON 对象）。",
        "Prefer DeepSeek official Search & Fetch APIs (/v1/tools/search & /v1/tools/fetch)\nfor web search and Markdown page fetching, with automatic local fallback.":
            "优先使用 DeepSeek 官方网页搜索与抓取接口（/v1/tools/search 与 /v1/tools/fetch）获取搜索结果与干净 Markdown，失败时自动回退本地抓取。",
        "Use DeepSeek official OCR API (/v1/tools/ocr) for scanned PDFs or complex layouts.\nText Recognition activates on scanned PDFs; Rich Layout parses tables & formulas page-by-page.":
            "使用 DeepSeek 官方 OCR 接口（/v1/tools/ocr）识别扫描版 PDF 或复杂排版文档。\n文本识别会在本地抽不到文字时自动兜底；富版面识别逐页高精度解析表格与公式。",
        "Reasoning depth for Gemini 3+ models (auto-mapped on Gemini 2.5).":
            "Gemini 3+ 模型的思考深度（在 Gemini 2.5 模型上会自动映射为思考预算）。",
        "Thinking token budget (>= 0; 0 disables thinking on Gemini 2.5).\nLeave empty for the model default.":
            "思考 Token 预算（≥ 0 的整数；在 Gemini 2.5 上填 0 可关闭思考）。\n留空则使用模型默认值。",
        "Whether to include Gemini thought summaries in the thinking panel.":
            "是否在思考面板中展示 Gemini 返回的思维摘要。",
        "Level:": "思考深度:",
        "Budget:": "思考预算:",
        "Thoughts:": "思维摘要:",
        "Thinking:": "思考配置:",
        "Top-K candidate tokens sampled per step (positive integer).\nLeave empty for the model default.":
            "每步采样的候选词数量 Top-K（正整数）。\n留空则使用模型默认值。",
        "Token resolution for image / video / PDF inputs sent to Gemini.":
            "发送给 Gemini 的图片 / 视频 / PDF 输入媒体的分辨率等级。",
        "Google Search Grounding": "Google 搜索增强",
        "Enable native Google Search grounding in Gemini chat.\nAutomatically bypassed if a model rejects mixing Search with local tools.":
            "在 Gemini 对话中启用原生 Google 搜索增强。\n若某模型不允许搜索与本地工具声明混用，将自动绕过。",
        "Top K:": "Top K:",
        "Media Res:": "媒体分辨率:",
        "Sampling & Context:": "采样与上下文:",
        "Aspect Ratio:": "纵横比:",
        "Image Size:": "图像尺寸:",
        "Image Defaults:": "生图默认:",
        "Resolution:": "分辨率:",
        "Duration:": "时长:",
        "Video Defaults:": "视频默认:",
        "Auto (Model Default)": "自动（模型默认）",
        "Minimal": "极简 (Minimal)",
        "Low": "低 (Low)",
        "Medium": "中 (Medium)",
        "High": "高 (High)",
        "Auto (Show when supported)": "自动（支持时展示）",
        "Show thinking": "显示思考过程",
        "Hide thinking": "隐藏思考过程",
        "Auto (Default)": "自动（默认）",
        "Low (faster / fewer tokens)": "低（更快 / 更省 Token）",
        "High (more detail)": "高（更多细节）",
        "1:1 (Square)": "1:1（正方形）",
        "16:9 (Landscape)": "16:9（横屏）",
        "9:16 (Portrait)": "9:16（竖屏）",
        "21:9 (Ultrawide)": "21:9（超宽屏）",
        # ---- Document & PDF Viewers ----
        "Text Document Viewer": "文本文档查看器",
        "Text Viewer - {name}": "文本查看器 - {name}",
        "Advanced PDF Viewer": "PDF 查看器",
        "Advanced PDF Viewer - {name}": "PDF 查看器 - {name}",
        "Zoom In": "放大",
        "Zoom Out": "缩小",
        "Open in System": "在系统默认程序中打开",
        "Export File": "导出文件",
        "Export Full PDF": "导出完整 PDF",
        "Search (Ctrl+F)": "搜索 (Ctrl+F)",
        "Export Original File": "导出原始文件",
        "Export Original PDF": "导出原始 PDF",
        "All Files (*.*)": "所有文件 (*.*)",
        "Failed to open text document:\n{error}": "无法打开文本文档：\n{error}",
        "Failed to open with system app:\n{error}": "无法在系统默认程序中打开：\n{error}",
        "File exported successfully to:\n{path}": "文件已成功导出到：\n{path}",
        "Failed to export file:\n{error}": "导出文件失败：\n{error}",
        "Full PDF exported successfully to:\n{path}": "完整 PDF 已成功导出到：\n{path}",
        "Failed to export PDF:\n{error}": "导出 PDF 失败：\n{error}",
        "Search in document (Enter to find next)...": "在文档中搜索（按回车查找下一个）…",
        "Prev": "上一个",
        "Next": "下一个",
        # ---- Unified Welcome & Disclaimer Dialog ----
        "Welcome to Scholar Navis": "欢迎使用 Scholar Navis",
        "Local-First Scientific Research Workbench & Browser Co-Pilot": "本地化生命科学研究工作台与认证态浏览器副驾",
        "Welcome! Scholar Navis combines verifiable literature retrieval, authoritative biological databases, an authenticated browser extension, and a standard MCP Server in one local-first workspace.":
            "欢迎！Scholar Navis 将可核验文献检索、权威生物数据库、认证态浏览器副驾与标准 MCP 服务融合在一个本地优先的科研工作台中。",
        "Core Capabilities": "核心能力一览",
        "OA & Non-OA Full-Text + Evidence Gate:": "OA / 非 OA 全文闭环与逐字证据门禁：",
        "6-source literature search with same-turn institutional PDF/page handoff and character-for-character verbatim citation verification.":
            "聚合 6 大文献库，支持桌面端或浏览器扩展一键回填机构权限 PDF / 期刊正文并同轮续跑，所有引文均经逐字校验。",
        "Authenticated Browser Co-Pilot & 25 Bio Tools:": "认证态浏览器副驾与 25 个原生生信工具：",
        "Guide complex bio-database forms, capture cookie-protected tables/datasets into your workspace, and query NCBI + 13 life-science databases natively.":
            "高亮引导复杂生信数据库表单、复用浏览器登录态采数进工作区，并零延迟原生调用 NCBI 与 13 个生物/化学数据库。",
        "Built-In Python Sandbox & Standard MCP Server:": "内置 Python 沙盒出图与标准 MCP 服务：",
        "Analyze data and render inline matplotlib PNG/SVG figures out of the box, or expose your tools and local PDF library to Cursor / Antigravity / Windsurf via MCP.":
            "开箱内置 matplotlib 沙盒分析并在聊天气泡内联展示 PNG/SVG 图表；同时通过标准 MCP 协议赋能 Cursor / Antigravity / Windsurf。",
        "Important AI Usage Disclaimer": "重要 AI 使用免责声明",
        "Accuracy & Hallucinations:": "准确性与幻觉风险：",
        "AI-generated content may contain inaccuracies or hallucinations, even with authoritative database tools and verbatim evidence verification.":
            "即使结合了权威数据库工具与逐字证据核验，AI 生成的内容仍可能存在不准确或幻觉。",
        "Mandatory Verification:": "必须人工核验：",
        "Users must manually verify all information via the provided citations and source links.":
            "用户必须通过提供的引文与来源链接自行核验所有信息，切勿仅依赖 AI 摘要。",
        "Responsibility:": "责任声明：",
        "Developers are not liable for any research errors or academic misconduct resulting from the use of this software.":
            "开发者不对因使用本软件而导致的任何研究失误或学术不端承担责任。",
        "Quick Setup & Free API Keys": "快速配置与免费 API 密钥",
        "Ensure network access for your configured LLM provider and academic APIs, and verify you downloaded Scholar Navis from the official source.":
            "请确保设备能够顺畅访问您配置的 AI 模型与学术检索接口，并确认您从官方渠道下载本软件以保障数据安全。",
        "NCBI PubMed, OpenAlex, and Semantic Scholar work without API keys under strict rate limits — configuring free API keys in Global Settings is strongly recommended.":
            "NCBI PubMed、OpenAlex 与 Semantic Scholar 在未填密钥时也可使用但受严格限流，强烈建议前往「全局设置」配置免费 API 密钥以获得最佳速度与配额。",
        "In Global Settings you can also connect the Chrome/Edge Web Guide extension and copy one-click Stdio / HTTP MCP Server configs.":
            "您还可在「全局设置」中联动 Chrome/Edge 科研浏览器扩展，并一键复制 Stdio / HTTP MCP 服务配置接入外部 AI Agent。",
        "Accepting these terms is required to use the software. Please proceed to Global Settings to configure your AI models and API keys.":
            "需接受上述条款方可使用本软件。请前往「全局设置」配置您的 AI 模型与 API 密钥。",
        "Reject and Exit": "拒绝并退出",
        "Accept & Go to Settings": "接受并前往设置",
        "Acknowledge & Go to Settings": "已知晓并前往设置",
        "Third-party components and open-source licenses are listed under Licenses.":
            "第三方组件与开源许可协议详见「许可证」界面。",
        # ---- Standard MCP Server One-Click Config Copy ----
        "MCP Server:": "MCP 服务配置：",
        "Copy Stdio Config": "复制 Stdio 配置",
        "Copy HTTP Config": "复制 HTTP 配置",
        "Copy zero-Qt stdio MCP JSON config for Cursor / Antigravity / Windsurf":
            "复制适用于 Cursor / Antigravity / Windsurf 的零 Qt stdio MCP 配置 JSON",
        "Copy Streamable HTTP (/mcp) JSON config using the host, port, and key above":
            "使用上方主机、端口与访问密钥复制 Streamable HTTP (/mcp) 配置 JSON",
        "Expose 25+ bio/literature tools, linked non-OA PDFs, browser workspace & verbatim evidence gate to external AI agents via MCP.":
            "通过标准 MCP 协议向外部 AI Agent 开放 25+ 生信/文献工具、本地非 OA 全文、浏览器工作区与逐字证据门禁。",
        "Copied Streamable HTTP MCP config ({url}) to clipboard.":
            "已复制 Streamable HTTP MCP 配置（{url}）到剪贴板。",
        "Copied Stdio MCP config (--mcp-server) to clipboard.":
            "已复制 Stdio MCP 配置（--mcp-server）到剪贴板。",
        "Copied Stdio MCP config ({cmd} --mcp-server) to clipboard.":
            "已复制 Stdio MCP 配置（{cmd} --mcp-server）到剪贴板。",
        # ---- External Read-Only File Authorization Dialog ----
        "Read-only access request": "工作区外只读访问授权",
        "READ-ONLY · Cannot modify or delete files": "仅只读权限 · 无法修改或删除文件",
        "The AI wants to read a file outside the workspace:": "AI 请求只读访问工作区之外的本地文件：",
        "The AI wants to list a directory outside the workspace:": "AI 请求只读查看工作区之外的本地目录：",
        "Directory": "目录",
        "File": "文件",
        "Resolved from symlink": "已解析符号链接真实路径",
        "Show in Folder": "打开所在目录",
        "Open File Location": "打开文件位置",
        "Could not open folder: {path}": "无法打开目录：{path}",
        "File not found: {name}": "文件不存在：{name}",
        "A tab with this name already exists.": "已存在同名标签页，不能重复命名。",
        "Tab name cannot contain path characters (\\ / : * ? \" < > |) or reserved names.":
            "标签名称不能包含系统路径非法字符（\\ / : * ? \" < > |）或系统保留名。",
        "Reason: {reason}": "申请原因：{reason}",
        "Authorization syncs automatically with the connected browser extension and applies read-only access to this conversation.":
            "授权决定将与已联动的浏览器扩展实时同步，且仅对当前对话生效（严格只读）。",
        "Deny": "拒绝",
        "Allow Once": "仅本次允许",
        "Allow File (This Chat)": "本对话允许此文件",
        "Allow Folder (This Chat)": "本对话允许此目录 (只读)",
        "Read-only authorization synced from browser extension.": "已从浏览器扩展同步只读访问授权。",
        "Read-only request denied from browser extension.": "已在浏览器扩展拒绝该只读访问请求。",
        # ---- Archive Workspace Files Export / Import Options ----
        "Export Conversation": "导出对话",
        "Export 1 conversation with {n} message(s) as a .schat archive.":
            "将导出 1 个对话（共 {n} 条消息）为 .schat 归档文件。",
        "Export {tabs} conversation(s) with {n} message(s) as a .schat archive.":
            "将导出 {tabs} 个对话（共 {n} 条消息）为 .schat 归档文件。",
        "Found {n} message(s).\nThis will replace the current conversation. Continue?":
            "检测到 {n} 条消息。\n导入将替换当前对话，是否继续？",
        "Found {tabs} conversation(s) with {n} message(s).\nThey will be opened as new conversations. Continue?":
            "检测到 {tabs} 个对话（共 {n} 条消息）。\n将以新对话标签页打开，是否继续？",
        "Include workspace files (outputs & scratch)": "同时导出工作区内的文件（outputs 与 scratch）",
        "Disable size limits (pack all large files)": "关闭体积上限限制（完整打包所有大文件）",
        "Default limits: 8 MB per non-image attachment (256 MB total) and 512 MB total for workspace files. Enable to export without size limits.":
            "默认上限：单个非图片附件 8 MB（总计 256 MB）、工作区文件总计 512 MB；勾选后将不受体积限制完整导出。",
        "Import workspace files (outputs & scratch)": "同时导入工作区内的文件（outputs 与 scratch）",
        "Workspace files: {count} file(s), total {size}": "工作区文件：共 {count} 个，总计 {size}",
        "Current conversation workspace has no files.": "当前工作区暂无文件。",
        "This archive does not contain any workspace files.": "此归档不包含工作区文件。",
        "No workspace files": "无工作区文件",
        "{count} file(s), {size}": "共 {count} 个文件，{size}",
        "Images": "图片",
        "Tables": "表格",
        "PDFs": "PDF",
        "Other": "其他",
        "{n} workspace file(s) packed into the archive.": "已打包 {n} 个工作区文件到归档。",
        "{n} workspace file(s) restored.": "已恢复 {n} 个工作区文件到工作目录。",
        # ---- CSV/TSV Table Viewer in InternalTextViewer ----
        "Raw Text": "原始文本",
        "Table View": "表格视图",
        "Switch between Table View and Raw Text": "在表格视图与原始文本之间切换",
        "{rows} rows × {cols} cols": "共 {rows} 行 × {cols} 列",
        "Showing {visible} / {total} rows × {cols} cols": "筛选显示 {visible} / {total} 行 × {cols} 列",
        "Truncated at {limit} rows": "已截断至前 {limit} 行",
        "Click header to sort · Drag headers to reorder · Ctrl+C to copy":
            "点击表头排序 · 拖拽表头调序 · Ctrl+C 复制选中单元格",
        # ---- Common Dialogs, Unsaved Changes, Password Prompts & Chat Typography ----
        "Preparing the workspace...": "正在准备工作区…",
        "OK": "确定",
        "Notification": "提示",
        "Processing": "处理中",
        "Please wait...": "请稍候…",
        "Task is still in progress. Large models or network latency may take extra time, please wait...":
            "任务仍在进行中。大模型或网络延迟可能需要更长时间，请耐心等待…",
        "Cancel Task": "取消任务",
        "Task completed successfully.": "任务已成功完成。",
        "Cancelling... waiting for background task to safely terminate.":
            "正在取消…等待后台任务安全终止。",
        "Unsaved Modifications": "存在未保存的更改",
        "You have unsaved configuration changes.\nPlease specify how you would like to proceed before navigating away:":
            "当前有尚未保存的配置更改。\n请在离开前选择如何处理：",
        "Revert Changes": "撤销更改",
        "Save Settings": "保存设置",
        "Changes reverted to the last saved state.": "已撤销更改并恢复为上次保存的状态。",
        "Export Security": "导出加密保护",
        "Set a password to encrypt the exported configuration archive (.scfg) with AES-256-GCM.\nLeave completely blank for an unencrypted compressed archive.":
            "设置口令以使用 AES-256-GCM 加密导出的压缩配置归档（.scfg）。\n留空则导出未加密的压缩归档。",
        "Scholar Navis Config (*.scfg)": "Scholar Navis 配置归档 (*.scfg)",
        "Scholar Navis Config (*.scfg *.json)": "Scholar Navis 配置归档 (*.scfg *.json)",
        "Invalid configuration file: {err}": "无效的配置文件：{err}",
        "Archive size: {size}": "归档体积：{size}",
        "Included {n} linked full-text paper(s).": "已包含 {n} 篇已关联论文全文。",
        "Export linked full-text papers ({n})": "导出已关联的论文全文（{n} 篇）",
        "Export linked full-text papers (none)": "导出已关联的论文全文（暂无）",
        "Estimated bundle increase: ~{est} (original {raw}). Uncheck to export settings only.":
            "预计配置包增加约 {est}（原文件共 {raw}），取消勾选则仅导出配置。",
        "No linked PDF or full-text files are currently stored.":
            "当前没有已关联的本地 PDF 或全文文件。",
        "\n\nLinked full-text papers: {restored} restored, {skipped} kept existing, {failed} failed.":
            "\n\n已关联论文全文：已恢复 {restored} 篇，保留本机已有 {skipped} 篇，失败 {failed} 篇。",
        "Set a password to encrypt the exported configuration.\nLeave completely blank for an unencrypted JSON export.":
            "设置密码以加密导出的配置文件。\n若留空，则导出为未加密的 JSON 文件。",
        "Min 6 chars (a-zA-Z0-9@_-+=!#$&^*)": "至少 6 位字符（支持字母、数字及 @_-+=!#$&^*）",
        "Invalid password! Min 6 chars. Allowed: a-zA-Z0-9@_-+=!#$&^*":
            "密码格式无效！需至少 6 位，仅允许字母、数字及 @_-+=!#$&^*",
        "Encrypted Bundle Detected": "检测到加密配置包",
        "This configuration is encrypted.\nPlease enter the password to unlock:":
            "该配置文件已加密。\n请输入解密密码以解锁：",
        "Enter decryption password...": "输入解密密码…",
        "Password cannot be empty.": "密码不能为空。",
        "Add Custom Model": "添加自定义模型",
        "Enter model ID/name...": "输入模型 ID / 名称…",
        "Chat Typography": "聊天气泡排版",
        "● Unsaved changes": "● 有未保存的更改",
        "Control how LLM answers and your own messages are rendered. Changes also apply to messages already on screen.\nLine spacing is a percentage of the font size (100% = single spacing). Headings (H1–H6) have no controls of their own: their size and spacing offsets are derived automatically from these values.":
            "控制 AI 回复与用户消息的排版渲染效果，修改后对当前页面已有消息即时生效。\n行距为字号的百分比（100% = 单倍行距）。标题（H1–H6）无需单独调节，其字号与段距偏移量将基于此处参数自动推导。",
        "Restore Defaults": "恢复默认",
        "Apply": "应用",
        "Parameters": "排版参数",
        "Live preview": "实时预览",
        "LLM Bubble": "AI 回答气泡",
        "Your Bubble": "用户提问气泡",
        "Font size": "字号",
        "Letter spacing": "字符间距",
        "Line spacing": "行距",
        "Space before": "段前距",
        "Space after": "段后距",
        "Unsaved Changes": "存在未保存的更改",
        "You have unsaved chat typography changes.\nClose this panel and discard them?":
            "当前有未保存的聊天气泡排版更改。\n确定要关闭面板并放弃这些更改吗？",
        "Keep Editing": "继续编辑",
        "Discard Changes": "放弃更改",
        # ---- Browser Extension Store & Offline Installation ----
        "Browser Extension:": "浏览器扩展：",
        "Install for Chrome": "安装 Chrome 扩展",
        "Install for Edge": "安装 Edge 扩展",
        "Local / Offline Install": "本地 / 离线安装",
        "Open Chrome Web Store in Chrome so you can review permissions and click Install":
            "在 Chrome 中打开 Chrome 应用商店页面，由您查看权限并手动点击安装",
        "Open Microsoft Edge Add-ons in Edge so you can review permissions and click Get":
            "在 Edge 中打开 Microsoft Edge 加载项商店页面，由您查看权限并手动点击获取",
        "Open local browser_extension folder and step-by-step Developer Mode instructions":
            "打开本地 browser_extension 目录并查看开发者模式离线加载步骤",
        "Opens the official Chrome Web Store or Microsoft Edge Add-ons page in your browser — you review permissions and manually click Install to authorize.":
            "点击后将在浏览器中打开官方 Chrome 应用商店 / Microsoft Edge 加载项页面，由您审阅权限并手动点击安装授权。",
        "Chrome Web Store": "Chrome 应用商店",
        "Microsoft Edge Add-ons": "Microsoft Edge 加载项商店",
        "Opened {store} — review permissions and click Install in your browser to authorize.":
            "已打开 {store} — 请在浏览器中审阅权限并手动点击安装完成授权。",
        "Could not open {store}: {error}": "无法打开 {store}：{error}",
        "Install Browser Extension": "安装浏览器扩展",
        "{store} listing is not linked yet (awaiting store review / ID configuration).\nYou can install immediately from the local extension folder below or download the release package from GitHub.":
            "尚未关联 {store} 上架链接（等待商店审核通过并填入扩展 ID）。\n您可立即通过下方本地扩展目录加载安装，或前往 GitHub Releases 下载安装包。",
        "Manual Installation Steps ({browser}):": "{browser} 手动加载步骤：",
        "Open {url} in {browser} and enable Developer mode.":
            "在 {browser} 中打开 {url} 并开启右上角「开发者模式」。",
        "Click Load unpacked and select the local browser_extension folder below.":
            "点击「加载已解压的扩展程序」，选择下方本地 browser_extension 目录。",
        "Confirm extension permissions and pin Scholar Navis Web Guide to the toolbar.":
            "确认扩展权限后，将 Scholar Navis Web Guide 固定到浏览器工具栏即可使用。",
        "Copied {url} to clipboard.": "已复制 {url} 到剪贴板。",
        "Opened local browser_extension folder.": "已打开本地 browser_extension 目录。",
        "Copy {url}": "复制 {url}",
        "Open Extension Folder": "打开扩展目录",
        "GitHub Releases": "前往 GitHub Releases",
        # ---- Diff Viewer ----
        "Diff View": "差异视图",
        "Switch between Diff View and Raw Text": "在差异视图与原始文本之间切换",
        "{n} hunk(s)": "共 {n} 处变更块",
    },
}
