"""About-style informational dialogs: data providers and open-source licenses.

拆分自 src/ui/components/dialog.py。
"""

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import (QAbstractItemView, QFrame, QHBoxLayout,
                               QHeaderView, QLabel, QScrollArea, QTableWidget,
                               QTableWidgetItem, QTextBrowser, QVBoxLayout,
                               QWidget)

from src.ui.components.dialogs.base import BaseDialog
from src.ui.components.dialogs.common import StandardDialog
from src.ui.components.text_formatter import TextFormatter

#: ReleaseNotesDialog 正文浏览器的 objectName：QSS 用它把选择器提升到"含 id"级别，
#: 以压过父类 BaseDialog 的通用输入框规则（详见 _apply_theme 内的说明）。
_BROWSER_OBJECT_NAME = "ReleaseNotesBrowser"


class ApiProvidersDialog(BaseDialog):
    def __init__(self, parent=None):
        super().__init__(parent, title="Data Providers & External APIs", width=850)
        self.setMinimumHeight(600)

        self.providers = [
            ("AlphaFold DB", "Structural Biology",
             "Comprehensive database of high-accuracy protein structure predictions developed by Google DeepMind."),
            ("ChEBI", "Metabolomics",
             "Dictionary and ontology of molecular entities focused on small chemical compounds of biological interest."),
            ("ChEMBL", "Pharmacology", "Manually curated database of bioactive molecules with drug-like properties."),
            ("Crossref", "Literature Search", "Digital Object Identifier (DOI) registration and metadata tracking."),
            ("EBI Expression Atlas", "Transcriptomics",
             "Open science resource for gene and protein expression across species and biological conditions."),
            ("Ensembl", "Genomics", "Centralized resource for genetics, molecular biology, and genomic annotations."),
            ("Europe PMC", "Preprints", "Access to life sciences publications and preprints (bioRxiv, medRxiv)."),
            ("GBIF", "Ecology & Taxonomy",
             "Global Biodiversity Information Facility providing open access to species occurrence and distribution data."),
            ("g:Profiler", "Systems Biology", "Functional enrichment analysis and gene identifier conversion tool."),
            ("GitHub API", "Code & Repositories", "Search for open-source bioinformatics pipelines and academic code."),
            ("JASPAR", "Gene Regulation",
             "Open-access database of curated, non-redundant transcription factor binding profiles."),
            ("KEGG", "Pathways", "Database resource for understanding high-level functions of the biological system."),
            ("MyGene.info & TAIR", "Genomics",
             "High-performance gene annotation API and The Arabidopsis Information Resource."),
            ("NCBI Entrez", "Genomics & Literature", "Access to PubMed, Taxonomy, SRA, GEO, and other core databases."),
            ("OpenAlex", "Literature Search", "Open catalog of the global research system and citation metrics."),
            ("PubChem", "Cheminformatics", "World's largest collection of freely accessible chemical information."),
            ("QuickGO", "Systems Biology",
             "High-performance browser and API for Gene Ontology (GO) terms and functional annotations."),
            ("RCSB PDB", "Structural Biology",
             "Information about the 3D shapes of proteins, nucleic acids, and complexes."),
            ("Search Engines (Web)", "General Web",
             "Integration with DuckDuckGo, Google, Bing, and Baidu for general internet searches."),
            ("Semantic Scholar", "Literature Search", "AI-backed academic search and citation graph traversal."),
            ("STRING DB", "Systems Biology",
             "Protein-protein interaction networks and functional enrichment analysis."),
            ("UniProt", "Protein Database", "Comprehensive resource for protein sequences, annotations, and mapping."),
            ("Unpaywall", "Literature Search",
             "Open database of free scholarly articles for fetching Open Access PDFs."),
            ("Wikipedia", "General Knowledge", "Free online encyclopedia for quick concept and entity summaries.")
        ]

        self.providers.sort(key=lambda item: item[0].lower())

        self.table = QTableWidget(len(self.providers), 3)
        self.table.setHorizontalHeaderLabels(["Data Provider", "Domain / Type", "Purpose & Description"])
        self.table.setWordWrap(True)

        self.table.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)

        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.Stretch)

        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.NoSelection)
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)

        for i, (pkg, domain, desc) in enumerate(self.providers):
            pkg_item = QTableWidgetItem(f" {pkg}")
            pkg_item.setForeground(QColor(self.tm.color('academic_blue')))

            domain_item = QTableWidgetItem(domain)
            domain_item.setForeground(QColor(self.tm.color('text_main')))

            self.table.setItem(i, 0, pkg_item)
            self.table.setItem(i, 1, domain_item)
            self.table.setItem(i, 2, QTableWidgetItem(desc))

        self.table.resizeRowsToContents()
        total_h = self.table.horizontalHeader().height()
        for r in range(self.table.rowCount()):
            row_h = self.table.rowHeight(r) + 24
            self.table.setRowHeight(r, row_h)
            total_h += row_h

        self.table.setFixedHeight(total_h + 10)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setStyleSheet("background: transparent;")

        scroll_content = QWidget()
        scroll_content.setStyleSheet("background: transparent;")
        scroll_layout = QVBoxLayout(scroll_content)
        scroll_layout.setContentsMargins(0, 0, 0, 0)
        scroll_layout.setSpacing(0)
        scroll_layout.addWidget(self.table)

        bottom_spacer = QWidget()
        bottom_spacer.setFixedHeight(50)
        scroll_layout.addWidget(bottom_spacer)

        scroll.setWidget(scroll_content)
        self.content_layout.addWidget(scroll)

        lbl_thanks = QLabel("Powered by the generous open APIs of the global scientific community.")
        lbl_thanks.setStyleSheet(f"color: {self.tm.color('text_muted')}; font-style: italic; font-size: 11px;")
        lbl_thanks.setAlignment(Qt.AlignCenter)
        self.content_layout.addWidget(lbl_thanks)

        self.add_button("Close", self.accept, is_primary=True)
        self._apply_theme()

    def _apply_theme(self):
        super()._apply_theme()
        tm = self.tm

        self.table.setStyleSheet(f"""
                    QTableWidget {{ 
                        background-color: transparent; 
                        border: none;
                        alternate-background-color: {tm.color('bg_input')};
                    }}
                    QHeaderView::section {{ 
                        background-color: {tm.color('bg_card')}; 
                        border-bottom: 2px solid {tm.color('border')};
                    }}
                    QTableWidget::item {{ 
                        padding: 12px; 
                        border: none;
                    }}
                """)

class LicenseDialog(BaseDialog):
    def __init__(self, parent=None):
        super().__init__(parent, title="Open Source Licenses", width=800)
        self.setMinimumHeight(600)

        # 收录口径（不是"装了什么都列"）：
        #   1. pyproject.toml 里声明的直接依赖；
        #   2. 会随发布产物一起分发的、提供实际功能的传递依赖（纯辅助的小包不单列）。
        # 许可证字段取自各发行包自带的 METADATA（License-Expression → License →
        # "License ::" Classifier 依次回退）。
        self.licenses = [
            # ---- 应用与界面 ----
            ("PySide6 / Shiboken6", "LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only",
             "Official Python bindings for Qt (UI framework)."),
            ("Qt WebEngine & Chromium", "LGPL-3.0 / GPL-3.0 (Qt) · BSD-3-Clause and others (Chromium)",
             "Embedded browser used by the PDF and Mermaid viewers."),
            ("PyQtDarkTheme", "MIT", "Flat dark/light theme for PySide."),
            ("Darkdetect", "BSD-3-Clause", "OS appearance detection backing the theme."),
            # ---- 科学计算与 AI 模型栈 ----
            ("BioPython", "Biopython License Agreement",
             "Tools for biological computation and sequence handling."),
            ("LiteLLM", "MIT", "Unified interface and metadata map for LLM providers."),
            ("OpenAI SDK", "Apache-2.0", "Client library used by compatible LLM providers."),
            ("Google GenAI SDK", "Apache-2.0", "Native Google Gemini & Imagen/Veo SDK."),
            ("tiktoken", "MIT", "BPE tokenizer used for context budgeting."),
            ("Langdetect", "MIT", "Language detection library port."),
            ("Jinja2 / MarkupSafe", "BSD-3-Clause", "Templating used by model configs."),
            # ---- 文档处理 ----
            ("PyMuPDF / PyMuPDF4LLM", "AGPL-3.0 or Artifex Commercial",
             "High-performance PDF parsing and text extraction."),
            ("python-docx", "MIT", "Create and update Microsoft Word .docx files."),
            ("lxml", "BSD-3-Clause", "XML/HTML parsing backend."),
            ("BeautifulSoup4 / SoupSieve", "MIT", "HTML parsing and CSS selector engine."),
            ("Markdown", "BSD-3-Clause", "Markdown to HTML rendering."),
            ("Pygments", "BSD-2-Clause", "Syntax highlighting for code blocks."),
            # ---- 网络与本地 API 服务 ----
            ("Curl-cffi", "MIT", "TLS-impersonating HTTP client for WAF-protected sources."),
            ("aiohttp", "Apache-2.0 AND MIT", "Async HTTP client/server for API and search backends."),
            ("HTTPX / HTTPCore", "BSD-3-Clause", "Sync/async HTTP client stack."),
            ("truststore", "MIT", "Native system trust store verification."),
            ("requests / urllib3", "Apache-2.0 / MIT", "HTTP client with connection pooling."),
            ("certifi", "MPL-2.0", "Curated CA bundle for TLS verification."),
            ("idna / charset-normalizer", "BSD-3-Clause / MIT", "IDNA and encoding handling for HTTP."),
            ("Chardet", "LGPL-2.1", "Universal character encoding detector."),
            ("starlette / sse-starlette", "BSD-3-Clause", "ASGI framework and server-sent events transport."),
            ("FastAPI", "MIT", "Web framework for the local API server."),
            ("Uvicorn", "BSD-3-Clause", "ASGI server for the local HTTP API."),
            ("anyio / sniffio", "MIT / MIT OR Apache-2.0", "Async I/O primitives shared by HTTP stacks."),
            ("multidict / yarl / frozenlist", "Apache-2.0",
             "Data structures backing the async HTTP stack."),
            ("MCP SDK", "MIT", "Model Context Protocol Python SDK."),
            ("PyJWT", "MIT", "JSON Web Token encoding and validation."),
            ("Email-validator / dnspython", "Unlicense / ISC",
             "Email syntax and deliverability validation."),
            ("Disposable-email-domains", "MIT", "Blocklist of disposable email domains."),
            ("python-multipart", "Apache-2.0", "Multipart form parsing for uploads."),
            ("pydantic / pydantic-core", "MIT", "Data validation and settings management."),
            ("orjson", "MPL-2.0 AND (Apache-2.0 OR MIT)", "High-performance JSON serialization."),
            ("JSONSchema / referencing / rpds-py", "MIT",
             "Schema validation for tool definitions."),
            ("PyYAML", "MIT", "YAML parsing for configuration files."),
            ("Cryptography", "Apache-2.0 OR BSD-3-Clause",
             "Core cryptographic recipes and primitives."),
            ("cffi / pycparser", "MIT / BSD-3-Clause", "C foreign function interface for Cryptography."),
            ("packaging / setuptools", "Apache-2.0 OR BSD-2-Clause / MIT",
             "Version handling and packaging utilities."),
            ("typing_extensions", "PSF-2.0",
             "Backported typing features for supported interpreters."),
            # ---- 桌面与系统集成 ----
            ("Psutil", "BSD-3-Clause", "Cross-platform process and system utilities."),
            ("NVIDIA-ML-PY", "BSD-3-Clause", "Python bindings for the NVIDIA Management Library."),
            ("SecretStorage / jeepney / keyring", "BSD-3-Clause / MIT",
             "OS keychain integration and credential storage."),
            ("Mermaid.js", "MIT", "Diagram and flowchart rendering in the document viewer."),
            # ---- 构建与发布工具（不随运行时功能被调用）----
            ("PyInstaller", "GPL-2.0 with bootloader exception",
             "Build-time only: freezes the application into a standalone binary."),
            ("Boto3 / botocore", "Apache-2.0",
             "Build-time only: publishes release artifacts to Cloudflare R2."),
        ]

        self.licenses.sort(key=lambda item: item[0].lower())
        self.table = QTableWidget(len(self.licenses), 3)
        self.table.setHorizontalHeaderLabels(["Package", "License", "Purpose"])

        self.table.setWordWrap(True)

        # 显式列宽而非 ResizeToContents：本对话框宽度固定（BaseDialog setFixedWidth），
        # 而许可证名可能很长（如 "LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only"）。
        # 实测 ResizeToContents 会把前两列撑到 260+362px，把 Purpose 列挤成 40px 的
        # 窄缝、行高被拉到 186px。固定宽度配合已开启的 WordWrap 让长文本换行，列间
        # 留白可控。
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Interactive)
        header.setSectionResizeMode(1, QHeaderView.Interactive)
        header.setSectionResizeMode(2, QHeaderView.Stretch)
        self.table.setColumnWidth(0, 210)
        self.table.setColumnWidth(1, 200)

        self.table.verticalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.NoSelection)
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)

        for i, (pkg, lic, desc) in enumerate(self.licenses):
            if pkg == "PyTorch":
                link_label = QLabel(
                    f'<a href="#pytorch" style="color: {self.tm.color("accent")}; text-decoration: underline;">{pkg}</a>')
                link_label.setOpenExternalLinks(False)  # 禁止外部浏览器打开
                link_label.setCursor(Qt.PointingHandCursor)
                link_label.linkActivated.connect(self._show_pytorch_license)

                container = QWidget()
                cell_layout = QHBoxLayout(container)
                cell_layout.setContentsMargins(12, 0, 0, 0)
                cell_layout.addWidget(link_label)
                self.table.setCellWidget(i, 0, container)
            else:
                pkg_item = QTableWidgetItem(pkg)
                pkg_item.setForeground(QColor(self.tm.color('accent')))
                self.table.setItem(i, 0, pkg_item)

            self.table.setItem(i, 1, QTableWidgetItem(lic))
            self.table.setItem(i, 2, QTableWidgetItem(desc))

        self.content_layout.addWidget(self.table)

        lbl_note = QLabel(
            "Components with functional impact are listed; trivial transitive glue packages are "
            "omitted. Rows marked \u201cBuild-time only\u201d contribute no runtime code, except the "
            "PyInstaller bootloader embedded in frozen builds. Full license texts for frozen "
            "distributions are collected in THIRD_PARTY_LICENSES / LICENSES. Licenses are as "
            "declared by each project's own package metadata.")
        lbl_note.setWordWrap(True)
        lbl_note.setStyleSheet(f"color: {self.tm.color('text_muted')}; font-size: 11px;")
        lbl_note.setAlignment(Qt.AlignLeft)
        self.content_layout.addWidget(lbl_note)

        lbl_thanks = QLabel("Thanks to all the maintainers of these incredible projects.")
        lbl_thanks.setStyleSheet(f"color: {self.tm.color('text_muted')}; font-style: italic; font-size: 11px;")
        lbl_thanks.setAlignment(Qt.AlignCenter)
        self.content_layout.addWidget(lbl_thanks)

        self.add_button("Close", self.accept, is_primary=True)
        self._apply_theme()

    def _apply_theme(self):
        super()._apply_theme()
        tm = self.tm
        self.table.setStyleSheet(f"""
            QTableWidget {{ 
                background-color: transparent; 
                border: none;
                alternate-background-color: {tm.color('bg_input')};
            }}
            QHeaderView::section {{ 
                background-color: {tm.color('bg_card')}; 
                border-bottom: 2px solid {tm.color('border')};
            }}
            QTableWidget::item {{ 
                padding: 12px; 
                border: none;
            }}
        """)


class ReleaseNotesDialog(BaseDialog):
    """应用内查看更新日志（GitHub Release 的 Markdown 正文）。

    渲染复用 :class:`TextFormatter` 的 Markdown→Qt 富文本管线（与对话气泡同一条
    管线，表格/代码块/引用的观感一致）。主题色是**内联**写进 HTML 的，所以主题
    切换时必须整体重渲染，见 :meth:`_render`。
    """

    def __init__(self, parent=None, version="", markdown_text="", current_version="",
                 channel="", release_url="", download_url=""):
        super().__init__(parent, title=f"Release Notes · v{version}", width=780)
        self.setMinimumHeight(560)

        self._markdown = markdown_text or ""
        self._release_url = release_url or ""
        self._download_url = download_url or ""

        self.lbl_header = QLabel()
        self.lbl_header.setWordWrap(True)
        self.content_layout.addWidget(self.lbl_header)

        self.browser = QTextBrowser()
        # objectName 供 _apply_theme 里的带 id 选择器使用（见那里的说明）
        self.browser.setObjectName(_BROWSER_OBJECT_NAME)
        # 日志正文里的 GitHub / PR 链接交给系统浏览器打开；此处不拦截链接，
        # 也不做内嵌导航（setOpenExternalLinks 对 http(s) 生效）。
        self.browser.setOpenExternalLinks(True)
        self.browser.setOpenLinks(True)
        self.browser.setFrameShape(QFrame.NoFrame)
        self.content_layout.addWidget(self.browser, 1)

        self._header_html = (
            f"New release <b>v{version}</b>"
            + (f" · {channel} channel" if channel else "")
            + (f"<br>You are currently on v{current_version}." if current_version else "")
        )

        if self._download_url:
            self.add_button("Download", self._open_download, is_primary=True)
        if self._release_url:
            self.add_button("Open on GitHub", self._open_release)
        self.add_button("Close", self.accept)

        self._apply_theme()

    def _open_download(self):
        QDesktopServices.openUrl(QUrl(self._download_url))

    def _open_release(self):
        QDesktopServices.openUrl(QUrl(self._release_url))

    def _render(self):
        """把 Markdown 渲染进浏览器控件；无内容时给出可操作的兜底文案。"""
        if not self._markdown.strip():
            self.browser.setHtml(
                '<div style="color:%s; font-size:14px;">'
                'Release notes are not available in-app right now.<br>'
                'Use <b>Open on GitHub</b> to read them in your browser.'
                '</div>' % self.tm.color('text_muted'))
            return
        self.browser.setHtml(TextFormatter.markdown_to_html(self._markdown))

    def _apply_theme(self):
        super()._apply_theme()
        tm = self.tm
        self.lbl_header.setText(
            f'<span style="color:{tm.color("text_main")}; font-size:15px;">'
            f'{self._header_html}</span>')
        # 选择器必须带 id：父类 BaseDialog 的通用输入框规则是
        # ``QLineEdit, QTextEdit, ... { background-color/border/border-radius/padding }``，
        # 与本规则**特异性相同**，而 Qt 在特异性相同时是祖先样式优先；
        # QTextBrowser 又是 QTextEdit 的子类，于是"透明无边框"会被盖成
        # 输入框样式的底色块（正文外多一层底纹）。加 id 后特异性升至 (0,0,1,1)，
        # 稳定压过父类的类型选择器。
        self.browser.setStyleSheet(
            f"QTextBrowser#{_BROWSER_OBJECT_NAME} {{ background-color: transparent; "
            f"border: none; color: {tm.color('text_main')}; }}")
        self._render()
