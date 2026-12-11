# Scholar Navis Web Guide（Chrome / Edge 扩展程序）

面向生物信息学数据库（如 CottonGen、TAIR、NCBI、Ensembl 等）与各类科研门户网站的 **Manifest V3 Side Panel AI 操作引导助手**。无需开启浏览器调试模式，开箱即用。

## 核心能力

1. **通用全站工具索引（动态扫描，无硬编码）**
   - 自动读取当前页面多级导航菜单（含折叠/悬停子菜单）及同域 `sitemap.xml` / BFS 浅层页面。
   - 按科研关键词与中英生信同义词实时排序，快速定位隐藏在多层菜单下的工具入口（如 BLAST+、JBrowse、Synteny、QTL Search 等），支持关键词检索与一键直达。
2. **表单与 `<select>` 选项解析**
   - 自动读取主页面及同/跨来源可访问 `iframe`（`all_frames: true`）内的 `<form>`、`<select>`（含 `<optgroup>` 与全部选项）、输入框及按钮。
   - 用通俗科研语言解释基因组组装版本、特征类型等参数，支持**定位**与**一键填入**推荐选项。
3. **Shadow DOM 视觉高亮与跨页 / 新标签页 / iframe 状态机**
   - 动态计算目标元素坐标并渲染防样式污染的 Shadow DOM 聚光灯高亮框与浮动引导气泡，支持 `rAF` 滚动/缩放/DOM 变动实时跟随。
   - 高亮前自动展开祖先悬停/折叠菜单（`parent_selectors`）。
   - 支持跨页跳转、新标签页（`openerTabId`）与 `iframe` 帧重匹配，多步引导不断线。
4. **与 Scholar Navis 桌面端双向实时同步 & 持久化**
   - 接入 Scholar Navis 桌面应用后，扩展侧边栏与软件内部聊天标签页实时同步、写入同一份 SQLite 对话历史，并保存当前网页菜单/表单/站点索引，软件重启或切换任务回来仍可继续引导。
   - 同步模式支持开启 Scholar Navis 全部工具（文献检索、生信库、R 绘图、工作区写文件等），并支持实时流式思考过程与正文字节流输出。
5. **浅色 / 深色模式自适应**
   - Side Panel 与网页高亮浮层均自适应系统浅色/深色外观，也可在扩展设置中手动切换主题。

## 安装方法（Chrome / Edge）

1. 打开 `chrome://extensions/`（Edge 为 `edge://extensions/`）。
2. 打开右上角 **开发者模式（Developer mode）**。
3. 点击 **加载已解压的扩展程序（Load unpacked）**，选择本仓库的 `browser_extension/` 目录（即包含 `manifest.json` 的这一层目录）。
4. 建议点击浏览器右上角拼图图标（扩展），将 **Scholar Navis Web Guide** 固定到工具栏；点击扩展图标即可在右侧打开 **Side Panel**。

## 连接 AI 后端

在 Side Panel 右上角点击设置图标可切换三种后端：

- **方式 A：Scholar Navis**
  1. 直接启动 Scholar Navis 桌面端（`.venv/bin/python main.py`），应用会自动在后台启动内嵌同步桥接（默认 `http://127.0.0.1:48600`，可在全局设置中更换端口并检测端口可用性）；若无界面运行，也可启动 `.venv/bin/python main.py --api-server`。
  2. 扩展设置中保持连接方式为 **Scholar Navis**、服务地址 `http://127.0.0.1:48600`（若软件设置里配置了 API Key，请一并填写），点击 **测试连接并拉取模型** 后点 **保存设置**。
  3. 状态徽标变为 **`GUI 已联动`** 即成功。
- **方式 B：OpenAI 兼容 API**（填写 Base URL、API Key、Model，如 OpenAI / DeepSeek / 本地 vLLM / Ollama，支持 SSE 流式输出）。
- **方式 C：Google Gemini 原生 REST API**（填写 Gemini API Key 与模型名，如 `gemini-2.5-flash`，支持 SSE 流式输出与思考摘要）。

## 运行自动化测试

```bash
node --test browser_extension/tests/*.test.mjs
```
