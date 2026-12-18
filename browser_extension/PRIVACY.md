# Privacy Policy — Scholar Navis Web Guide

*Last updated: 2026-12-18*

Scholar Navis Web Guide ("the Extension") is an open-source, local-first browser co-pilot built for bioinformatics and scientific research workflows ([GitHub Repository](https://github.com/scholarnavis/scholar_navis)).

## 1. Local-First Principle & Zero Developer Data Collection

- **No developer servers**: The Extension does **not** connect to any server operated by the Scholar Navis developers.
- **No analytics, tracking, or advertising**: We do not collect usage telemetry, browsing history, personal identifiers, cookies, or crash reports.
- **No data sale or third-party sharing**: We never sell, rent, or transfer user data to third parties or data brokers.

## 2. What Data the Extension Accesses (Only Upon Explicit User Action)

The Extension only inspects a web page when you actively open the Side Panel and click an action (such as sending a guidance query, scanning site menus, capturing a table/dataset/article, or submitting a requested full-text PDF):

- **Page structure & scientific content**: Navigation menus, form labels, `<select>` options, tables, sequence blocks, downloadable dataset links, and article body text on the active or pinned research tab.
- **Strict exclusion of sensitive form fields**: Password inputs (`input[type="password"]`) and hidden credential values are **never** collected or sent.
- **Browser cookies / authenticated session**: When you click **Import** or **Submit Full Text** on a database or journal page you are already logged into, the browser's standard authenticated `fetch(..., { credentials: "include" })` is used solely to download the specific file or article you selected and deliver it to your **local** Scholar Navis workspace (`http://127.0.0.1:48600`). Cookies themselves are never read or exported.

## 3. Where Your Data Goes

All network destinations are strictly controlled by you in the Extension Settings:

1. **Local Scholar Navis Desktop App (Default)**: Requests go exclusively to your local loopback address (`http://127.0.0.1:48600` or your configured local port). No data leaves your machine unless your local Scholar Navis app calls the LLM provider you configured.
2. **User-Configured LLM API (Optional Direct Mode)**: If you manually configure an OpenAI-compatible or Google Gemini API endpoint and enter your own API key, your chat prompts and selected page context are sent directly from your browser to that provider under that provider's own privacy policy.

## 4. Local Storage & Data Retention

- Extension settings (selected backend mode, local port, API key if entered, language, theme, tab binding preferences, and cached site-tool indexes) are stored locally in `chrome.storage.local` on your device.
- You can clear cached indexes or settings at any time inside the Extension, or remove all stored data completely by uninstalling the Extension.

## 5. Contact

For privacy questions or security reports, please open an issue at:
https://github.com/scholarnavis/scholar_navis/issues

---

# 隐私政策 — Scholar Navis Web Guide（简体中文）

*最后更新：2026-12-18*

Scholar Navis Web Guide（以下简称「本扩展」）是一款开源、本地优先的科研与生物信息学网页副驾扩展程序（[GitHub 仓库](https://github.com/scholarnavis/scholar_navis)）。

## 1. 本地优先与零开发者采集

- **无开发者服务器**：本扩展**不会**向 Scholar Navis 开发者运营的任何远程服务器发送数据。
- **无统计埋点与广告追踪**：本扩展不采集浏览历史、个人身份信息、Cookie、分析遥测或广告画像。
- **不出售或共享数据**：我们绝不向任何第三方或数据经纪商出售、出租或转让用户数据。

## 2. 本扩展访问的数据范围（仅在用户主动触发时）

仅当您主动打开 Side Panel 并点击操作（如发送引导提问、扫描全站菜单、导入表格/数据集/正文，或一键回填受限论文全文）时，本扩展才会读取当前绑定或活动标签页的以下信息：

- **科研页面结构与内容**：导航菜单、表单标签与 `<select>` 选项、HTML 数据表格、序列代码块、可下载科研数据链接以及学术文章正文。
- **严格排除敏感字段**：密码框（`input[type="password"]`）与登录凭据**永远不会**被读取或发送。
- **认证态数据抓取**：当您主动点击「导入工作区」或「一键提交当前页」时，浏览器仅通过标准 `credentials: "include"` 下载您指定的科研文件或论文 PDF，并直接传入您本机的 Scholar Navis 工作区（`http://127.0.0.1:48600`）。本扩展不读取也不导出您的 Cookie。

## 3. 数据流向

所有网络目标完全由您在扩展设置中自主指定：

1. **本地 Scholar Navis 桌面端（默认）**：数据仅发往本机回环地址（默认 `http://127.0.0.1:48600`）。
2. **用户自配 LLM 接口（可选直连模式）**：若您自行配置了 OpenAI 兼容或 Google Gemini API 地址与密钥，提问内容与所选页面上下文将由浏览器直连该服务商，并遵循对应服务商的隐私政策。

## 4. 本地存储与删除

- 扩展设置、连接地址、语言/主题偏好及网站工具索引缓存仅保存在您本机浏览器的 `chrome.storage.local` 中。
- 您可随时在扩展内清空缓存，或通过卸载本扩展彻底删除全部本地存储数据。

## 5. 联系方式

如有隐私或安全问题，请通过 GitHub Issues 联系我们：
https://github.com/scholarnavis/scholar_navis/issues
