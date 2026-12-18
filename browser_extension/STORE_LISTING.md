# Chrome Web Store & Microsoft Edge Add-ons 上架提审清单

本文件汇总上传 **Scholar Navis Web Guide** 到 **Chrome Web Store** 与 **Microsoft Edge Add-ons** 所需的全部安装包命令、表单文案、权限说明、隐私政策链接与上架后回填步骤。

---

## 1. 一键生成商店提审包（Chrome / Edge 共用同一 MV3 ZIP）

在仓库根目录执行：

```bash
uv run python build_support/pack_extension.py --store-assets
```

生成的产物位于 `dist/`：
- `dist/scholar_navis_web_guide_v1.1.0.zip` — 直接上传至 Chrome Web Store 和 Microsoft Edge Partner Center 的纯净 MV3 安装包（自动校验 `_locales` 与 132 字符上限，自动剔除 `tests/`、`README.md`、`PRIVACY.md`、`STORE_LISTING.md`）。
- `dist/store_assets/chrome_store_icon_128x128.png` — Chrome 商店图标（128×128 PNG）。
- `dist/store_assets/edge_store_logo_300x300.png` — Edge Add-ons 必需的商店 Logo（300×300 PNG）。

> 提审前建议准备 2–4 张 **1280×800** 截图（PNG/JPEG），展示：
> 1. 科研数据库（如 GWAS Atlas / NCBI / Ensembl）右侧 Side Panel + Shadow DOM 表单高亮引导；
> 2. 「页面资源与工作区文件」抽屉导入表格/数据并与桌面端联动；
> 3. 非 OA 期刊页面一键回填全文触发同轮续跑；
> 4. 固定/跟随双模式与中文/英文双语界面。

---

## 2. 隐私政策 URL（上传前请先将 `PRIVACY.md` 推送至 GitHub `main`）

- **Privacy Policy URL**:
  `https://github.com/scholarnavis/scholar_navis/blob/main/browser_extension/PRIVACY.md`
- **Homepage / Support URL**:
  `https://github.com/scholarnavis/scholar_navis`

---

## 3. Chrome Web Store / Edge Partner Center 表单参考文案

### 3.1 Single Purpose Description（单一用途说明）

> **English (recommended for CWS review):**
> Assists researchers in navigating complex bioinformatics and scientific web portals via a Side Panel co-pilot that indexes site tools, highlights and fills search forms, captures user-selected tables/datasets/articles into the local Scholar Navis workbench, and supports user-initiated full-text PDF handoff.

> **简体中文：**
> 通过浏览器侧边栏为科研人员提供生物信息学与学术网站引导：动态索引站内工具菜单、解析并高亮科研表单、按用户指令采集表格/数据集/正文到本地 Scholar Navis 工作台，并支持用户手动触发非 OA 论文全文回填。

### 3.2 Permission Justifications（权限逐条说明，直接粘贴进审核表单）

| 权限 | 英文提审说明（Chrome Web Store / Edge Add-ons） |
|---|---|
| `sidePanel` | Displays the Scholar Navis Web Guide AI assistant, site tool index, form suggestions, and data capture drawer in the browser Side Panel alongside research web pages without obscuring the page. |
| `activeTab` | Allows the user to inspect, highlight, fill form fields, or capture selected tables/text/articles on the currently active research tab upon explicit user interaction. |
| `scripting` | Injects the lightweight DOM inspector and Shadow DOM highlight overlay on demand into tabs that were already open prior to installation or into newly navigated/embedded research frames when the user starts a guidance session. |
| `storage` | Persists user preferences locally (`chrome.storage.local`), including local Scholar Navis bridge URL/port, optional user-provided LLM API settings, UI language/theme, pinned/follow tab mode, and per-domain cached site tool indexes. |
| `tabs` | Supports Pinned vs. Follow tab modes across multiple browser windows, tracks cross-page / new-tab navigation (`openerTabId`) during multi-step database guidance, and lets the user reopen or focus a previously bound research page. |
| `webNavigation` | Enumerates accessible `iframe` frames (`getAllFrames`) on complex bioinformatics portals (e.g., Drupal/Tripal/JBrowse portals) so forms and tables inside embedded frames can be indexed and highlighted accurately. |
| Host permission (`<all_urls>`) | Scientific databases, university institutional portals, and academic publishers span thousands of independent domains worldwide (e.g., NCBI, Ensembl, UniProt, CNCB/NGDC, CottonGen, TAIR, institutional proxies, and journal platforms) that cannot be enumerated statically. The extension also communicates with the user's local Scholar Navis desktop bridge (`http://127.0.0.1:48600`) or user-configured LLM endpoint. Page reading and highlighting only occur when the user actively uses the Side Panel; password fields are strictly excluded. |
| Remote Code (`Are you using remote code?`) | **No, I am not using remote code.** All JavaScript, CSS, SVG icons, and Markdown/LaTeX rendering logic are bundled directly inside the extension package (`eval` and `new Function` are never used). |

### 3.3 Data Usage Disclosures（数据使用披露勾选建议）

- **Website content**: Checked — *only* read when user actively interacts with the Side Panel to guide or capture the page, sent only to the user's local Scholar Navis app or user-configured LLM API.
- **Personally identifiable information / Financial / Health / Authentication info / Personal communications / Location / Web history / User activity**: **Unchecked** (password inputs are explicitly skipped; no telemetry or tracking).
- Certifications (all 3 checked):
  - I do not sell or transfer user data to third parties, outside of the approved use cases.
  - I do not use or transfer user data for purposes that are unrelated to the item's single purpose.
  - I do not use or transfer user data to determine creditworthiness or for lending purposes.

### 3.4 Test Notes for Reviewers（审核员测试说明）

> The extension works in two modes:
> 1. **Standalone Direct Mode (no desktop app needed)**: Open the Side Panel on any public bioinformatics portal (e.g., https://www.ncbi.nlm.nih.gov/ or https://ngdc.cncb.ac.cn/gwas/), accept the local privacy notice, click the top-right Settings icon, and optionally enter an OpenAI-compatible or Gemini API key. Even without an API key, you can test **Scan Site** (menu indexing), **Data & Workspace** drawer (table/accession/download link detection & Locate highlight), **Highlight** overlay, and **Language / Theme / Pinned-Follow mode** switching.
> 2. **Scholar Navis Desktop Mode (default `http://127.0.0.1:48600`)**: Connects locally to the open-source Scholar Navis desktop application (https://github.com/scholarnavis/scholar_navis) to sync chats, import datasets into the local Python sandbox, and submit institutional PDFs.

---

## 4. 审核通过后回填商店 ID（启用程序内一键直达商店安装）

审核通过后，Chrome Web Store 和 Microsoft Edge Add-ons 会各自生成 32 位扩展 ID：
- Chrome 商店链接形如：`https://chromewebstore.google.com/detail/scholar-navis-web-guide/<32位ChromeID>`
- Edge 商店链接形如：`https://microsoftedge.microsoft.com/addons/detail/scholar-navis-web-guide/<32位EdgeID>`

只需将这两个 ID 填入单一事实源 [src/core/extension_store.py](../src/core/extension_store.py)：

```python
CHROME_WEB_STORE_ID = "<你的32位Chrome扩展ID>"
EDGE_ADDONS_ID = "<你的32位Edge扩展ID>"
```

保存并重新打包发布软件后，用户在 **全局设置 → 本地 API 服务与浏览器扩展** 点击「安装 Chrome 扩展」或「安装 Edge 扩展」即可直接拉起对应浏览器打开官方商店详情页，由用户手动点击「添加至 Chrome / 获取」并确认授权完成安装。
