# Scholar Navis

**English** | [简体中文](README_zh.md)

**A Local-First Scientific Research Workbench, Authenticated Browser Co-Pilot & Standard MCP Server for Life Sciences**

Scholar Navis is a native PySide6 desktop research application—paired with a **Chrome/Edge Manifest V3 companion browser extension**, an **OpenAI-compatible local HTTP bridge**, and a **standard MCP Server (`--mcp-server` stdio + `/mcp` HTTP)**—purpose-built for computational biology, bioinformatics, and molecular plant sciences.

Instead of competing as another generic AI chat wrapper, Scholar Navis focuses on the four workflows where general cloud chat UIs break down:

1. **Authenticated Browser Co-Pilot for Complex Bio-Databases**: Guides you through menu-heavy, form-heavy biological portals (NCBI GEO/SRA, CottonGen, TAIR, Ensembl Plants, UniProt, Drupal/Tripal sites) with Shadow DOM highlighting and one-click form filling, and captures login-protected tables, FASTA/GFF/VCF/CSV downloads, and article text directly into a sandboxed workspace using your browser's own session cookies.
2. **OA + Non-OA Institutional Full-Text Loop & Verbatim Evidence Gate**: Aggregates 6 academic databases with parallel context-aware screening, pauses mid-turn when a paywalled full text is required so you can hand over the PDF—or submit the authenticated page/PDF in one click from the browser extension—and verifies every cited snippet verbatim against primary source text.
3. **25 Native Bio/Literature Tools + Built-In Python Analysis & Inline Plotting**: Queries NCBI and 13 authoritative biological/chemical databases with zero IPC overhead, then analyzes and visualizes captured data directly in an isolated Python 3 sandbox with built-in **`matplotlib`** (`Agg`/`SVG`), **`numpy`**, **`pandas`**, **`scipy`**, and **`Biopython`**—automatically rendering high-DPI figures inline in chat bubbles and syncing deliverables back to the browser extension.
4. **Standard MCP Server for External Coding Agents**: Exposes Scholar Navis's 25 academic/bio tools, locally linked non-OA full-text PDFs, browser-captured workspace files, and verbatim evidence verification over standard JSON-RPC 2.0 MCP (`uv run main.py --mcp-server` or `POST /mcp`) so **Cursor**, **Antigravity**, **Windsurf**, and other permitted agents can plug directly into your verified local research stack.

---

## Core Capabilities

### 1. Companion Browser Extension (Chrome / Edge MV3) — Guidance, Authenticated Data Capture & Non-OA Full-Text Delivery
- **Universal zero-hardcoding site guide** ([`browser_extension/README.md`](browser_extension/README.md)): Dynamically indexes multi-level navigation menus and same-origin `sitemap.xml`/BFS pages, inspects `<form>` and `<select>`/`<optgroup>` elements across main pages and `iframe`s (including Drupal/Tripal layouts), explains biological parameters in plain language, and renders a Shadow DOM spotlight overlay with one-click value filling.
- **Authenticated dataset & table capture**: Sniffs downloadable bioinformatics files (`.fasta`, `.gff3`, `.vcf`, `.bed`, `.bigwig`, `.tsv`, `.csv`, `.pdf`), HTML tables (converted to CSV), sequence blocks, and accession IDs (DOI, GEO, SRA, BioProject, Assembly, Ensembl, PMID). Captures cookie-protected resources directly into `scholar_workspace/scratch/<tab>/inputs/` via `http://127.0.0.1:48600`.
- **One-click non-OA full-text handoff**: Whenever the desktop agent pauses mid-turn waiting for a paywalled paper, the extension displays a live **Pending Full Text** banner (even while streaming). Open the paper in your institutionally authenticated browser and click **Submit Current Page** to send either the authenticated PDF or clean article Markdown straight back to `fulltext_bridge`—resuming the exact same reasoning turn and auto-closing the desktop picker.
- **Two-way real-time sync**: Shares SQLite conversation history, split tool toggles (Literature vs. Bio/Python tools), streaming thought/response deltas, and output previews with the desktop app.

### 2. Verifiable Literature Pipeline, Non-OA Full-Text Bridge & Verbatim Evidence Gate
- **6-source deduplicated retrieval & parallel screening**: Aggregates OpenAlex, Crossref, PubMed, Semantic Scholar, arXiv, and Europe PMC (`src/core/academic/literature.py`), probes Europe PMC XML / preprints / OA PDFs (`src/core/oa.py`), and triages large result sets via context-budget-aware parallel subagents (`src/core/agent/literature_batcher.py`) that extract verbatim quotes and re-ground DOIs/tokens against authoritative records.
- **Same-turn non-OA full-text rendezvous & local PDF memory**: Associates DOIs with local PDFs using fingerprint + first-3-page content verification (`src/core/fulltext_store.py`). Missing bodies trigger `src/core/fulltext_bridge.py` to pause mid-turn (FIFO queue for concurrent hits) and accept delivery from either the desktop picker or the browser extension without losing working memory.
- **Verbatim evidence store & unverified-claim gate**: Every snippet submitted via `cite_references` is verified character-for-character (NFKC & PDF hyphenation tolerant) in `src/core/evidence.py`. Uncited high-risk claims (years, gene symbols, quantitative units) trigger a follow-up citation pass or receive an explicit `（未核实）` / `[unverified]` marker (`src/core/evidence_gate.py`), backed by interactive `ref://` citation popups (`src/core/references.py`) and optional JSONL provenance logs (`src/core/provenance.py`).

### 3. 25 Native Biological, Chemical & Academic Tools
- **NCBI E-utilities** (`src/core/academic/ncbi.py`): FASTA sequence retrieval, taxonomy lineage lookup, SRA/GEO omics dataset search, and universal NCBI summaries.
- **13 integrated bio/chemical databases** (`src/core/academic/bio_databases.py`): **UniProt** (including ID mapping), **AlphaFold**, **RCSB PDB**, **PubChem**, **ChEBI**, **ChEMBL**, **KEGG**, **QuickGO**, **STRING**, **g:Profiler**, **MyGene**, **JASPAR**, **Ensembl**, and **GBIF**.
- **Focused research tool pool** (`src/core/agent/tool_pool.py`, `src/core/feature_flags.py`): Keeps every turn laser-focused on research, workspace, and citation tools—general AI image/video generation tools are hard-gated off by default (`MEDIA_GENERATION_TOOLS_ENABLED = False`) to prevent tool-routing noise, and can be re-enabled in one flag when needed.

### 4. Built-In Python 3 Sandbox, Inline `matplotlib` Plotting & Two-Zone Workspace
- **Isolated Python analysis & visualization** (`src/core/python_sandbox.py`): Runs user-approved or agent-authored Python scripts with POSIX `ulimit` caps, private `TMPDIR`, UTC/single-thread BLAS determinism, and headless `MPLBACKEND=Agg`. Ships with built-in **`matplotlib`**, **`pillow`**, **`numpy`**, **`pandas`**, **`scipy`**, and **`Biopython`**, and automatically detects host conda/venv bioinformatics packages (`seaborn`, `scanpy`, `pydeseq2`, `pysam`, etc.).
- **Automatic inline figure previews**: High-DPI PNG and vector SVG charts written into `os.environ['NAVIS_OUTPUT_DIR']` are automatically deduplicated by stem, rendered inline inside desktop chat bubbles with click-to-zoom, and synced back to the browser extension's Data & Outputs drawer for preview and download.
- **Two-zone sandboxed workspace** (`src/core/workspace_files.py`):
  - `scholar_workspace/outputs/<tab>/` — persistent deliverables (figures, curated tables, reproducible scripts, reports) included in `.schat` archive exports and never touched by GC.
  - `scholar_workspace/scratch/<tab>/` — intermediate drafts and browser-captured raw files (`inputs/`), cleaned automatically by TTL via `src/core/workspace_gc.py`.
  - Strict path-traversal and symlink-escape blocking on every read/write/import, backed by atomic writes (`src/core/safe_io.py`).

### 5. Standard MCP Server (stdio & Streamable HTTP) for External AI Agents
- **Plug Scholar Navis into your existing coding agent** (`src/api/mcp_server.py`):
  - **Stdio mode** (`uv run main.py --mcp-server`): Starts with zero Qt imports, redirects all internal logging to `stderr` for clean JSON-RPC 2.0 framing, and does not contend for the GUI single-instance lock.
  - **Streamable HTTP mode** (`GET /mcp`, `POST /mcp` on `http://127.0.0.1:48600`): Shares your live desktop session, Bearer API key auth, and browser-captured workspace.
- **Exposed MCP capabilities**: All 25 built-in academic & biological tools plus 6 vertical Scholar Navis bridge tools: `navis_list_local_fulltext`, `navis_read_local_fulltext`, `navis_list_browser_tabs`, `navis_list_workspace_files`, `navis_read_workspace_file`, and `navis_verify_verbatim_evidence`.

### 6. Deep Research Mode, Multi-Provider LLMs & Portable Archives
- **Deep Research & HITL cards**: Decomposes complex queries into parallel subtasks (`src/core/agent/decomposer.py`, `src/core/agent/synthesizer.py`) and pauses cleanly for user clarification or plan approval via `AskUserCard` and `DeepPlanCard`.
- **OpenAI-compatible & native Google Gemini SDK**: Supports OpenAI-compatible providers (`src/core/llm_impl.py`), local endpoints (Ollama / vLLM), and the native `google-genai` SDK (`src/core/gemini_impl.py`) with `thought_signature` round-tripping and automatic capability/context-window resolution (`src/core/model_capabilities.py`, `src/core/token_estimator.py`).
- **SQLite sessions, `.schat` archives & WebDAV backup**: Auto-saves multi-tab sessions (`src/core/chat_store.py`), exports portable `.schat` bundles with remapped workspace assets (`src/core/chat_archive.py`), and supports encrypted config bundles plus WebDAV backup (`src/core/webdav_backup.py`).

---

## System Architecture

```mermaid
flowchart TB
    subgraph Clients["Clients & External Agents"]
        GUI["PySide6 Desktop GUI\n(src/ui, src/tools)"]
        EXT["Chrome / Edge MV3 Extension\n(Site Guide, Cookie Capture, Non-OA Full-Text)"]
        AGENTS["External Coding Agents\n(Cursor / Antigravity / Windsurf)"]
    end

    subgraph Bridges["Local API & Standard MCP Layer (src/api/)"]
        API["FastAPI Bridge (127.0.0.1:48600)\nOpenAI / Tab Sync / Workspace / Fulltext"]
        MCP["Standard MCP Server\n(--mcp-server stdio & POST /mcp)"]
        GCB["GuiChatBridge\n(Two-Way Live Sync)"]
    end

    subgraph Runtime["Shared Agent & Verification Runtime"]
        TASK["ChatGenerationTask\n(src/task/chat_tasks.py)"]
        AGENT["AgentRuntime & Deep Mode\n(src/core/agent/)"]
        LLM["LLM Layer\n(OpenAI-Compatible + Native Gemini SDK)"]
        GATE["Verbatim Evidence Store, Gate\n& Reference Registry"]
        FTB["In-Turn Full-Text Bridge\n& Local PDF Store"]
    end

    subgraph Tools["Vertical Research Tool Pool"]
        LIT["6-Source Literature, Parallel Batcher\n& OA/Non-OA Full-Text"]
        BIO["25 Native Bio/Chem Tools\n(NCBI + 13 Databases)"]
        PY["Built-In Python 3 Sandbox\n(matplotlib PNG/SVG, pandas, Biopython)"]
    end

    subgraph Storage["Local-First Persistence"]
        DB["SQLite Sessions & .schat Archives"]
        WS["scholar_workspace/\noutputs/<tab>/ & scratch/<tab>/inputs/"]
        CFG["Split Config & Secrets (0600)\n(+ WebDAV Backup)"]
    end

    GUI --> TASK
    EXT <-->|"HTTP / SSE + Cookie Capture"| API
    EXT -->|"Submit Non-OA PDF / Page Text"| FTB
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
    PY -->|"Inline Figures & Deliverables"| WS
    GUI <--> DB
    GUI <--> CFG
```

---

## Privacy & Security Model

- **Local-first storage & secret separation**: Conversation histories, workspace files, and settings remain strictly on your machine under the writable app root (`platform_env.app_root()`). Sensitive credentials (API keys, WebDAV passwords) are separated from plaintext JSON configs by `src/core/secrets_store.py` with `0600` permissions and atomic writes (`src/core/safe_io.py`).
- **Sandboxed execution boundaries**: Workspace file tools (`src/core/workspace_files.py`) reject absolute paths, `..` traversal, and symlink escapes.
- **User-controlled backends**: All LLM calls go directly to the providers you configure (including self-hosted local endpoints such as Ollama or vLLM); the companion browser extension requires explicit first-run privacy confirmation and only transmits data to your chosen backend.

---

## Evaluation Benchmarks

Quantitative evaluations comparing standalone foundation models against Scholar Navis with academic tool grounding demonstrate substantial improvements in citation accuracy, biological entity extraction precision, and end-to-end research efficiency:

### 1. Literature Retrieval Accuracy
![](./docs/Figure_Literature_Retrieval_Evaluation.png)

Standalone foundation models exhibit severe citation hallucination (<10% verified retrieval accuracy). Grounding inference through Scholar Navis's academic tool execution and strict source verification elevates retrieval accuracy for frontier models to over 90% ($P \le 0.001$).

### 2. Biological Entity Extraction Precision
![](./docs/Figure_Precision_in_Biological_Entity_Extraction_Evaluation.png)

Directing queries to authoritative biological databases anchors sequences, functional annotations, and interaction networks to primary records, improving extraction precision from a 30%–60% baseline to 60%–90%.

### 3. End-to-End Research Efficiency
![](./docs/Figure_End-to-End_Efficiency_Evaluation.png)

Across multi-source biological curation tasks (averaging ~870 seconds manually), Scholar Navis compresses turnaround time dramatically while preserving factual rigor.

---

## Repository Layout

| Path | Purpose |
| :--- | :--- |
| `main.py` | Application entry point (Desktop GUI, `--api-server`, `--mcp-server` zero-Qt stdio MCP server, and frozen `--run-python-sandbox`) |
| `src/core/` | Core headless logic: LLM/Gemini clients, capability/token estimation, evidence/references, `fulltext_bridge`/`fulltext_store`, built-in `matplotlib` Python sandbox, workspace files, SQLite sessions, `.schat` archives, config & WebDAV backup |
| `src/core/academic/` | 25 LLM-callable native tools: NCBI, 6-source literature & OA full text, 13 biological/chemical databases, web tools |
| `src/core/agent/` | Agent execution loop (`AgentRuntime`), parallel literature batcher (`literature_batcher.py`), focused tool pool (`tool_pool.py`), intent planner, Deep Mode decomposer & synthesizer |
| `src/task/` | Background `QThread` / subprocess task workers (`ChatGenerationTask`, backup/config tasks) |
| `src/tools/` | Sidebar UI panels (Chat tabs & mixins, Settings sections, Logs, About) |
| `src/ui/` | Main window shell, theme/typography system, interactive HITL cards, PDF/Markdown/Mermaid/Image/Code viewers, Developer self-test suite |
| `src/api/` | FastAPI local bridge (OpenAI API, tab sync, workspace import, non-OA full-text bridge, `/mcp` HTTP) & standard `mcp_server.py` |
| `browser_extension/` | Chrome/Edge Manifest V3 Side Panel extension (site index, form guide, cookie-authenticated data/workspace capture, one-click non-OA full-text delivery & Python plotting triggers) |
| `build_app.py` / `build_support/` | Cross-platform desktop packaging, release notes, license notices, and browser extension store packer |
| `tests/` | Modular `unittest` regression suite (headless-compatible) |

---

## Platform Support & Running from Source

| Platform | Packaged build | Run from source |
| :--- | :--- | :--- |
| Windows 10/11 (x64) | Frozen binary (`scholar_navis_win_*.zip`) | Supported |
| Linux (x86_64) | **Source bundle** (`scholar_navis_linux_*.zip`: unzip → `./run.sh`) | Supported |
| macOS | — | Supported (untested in CI) |

### Prerequisites
- **Python**: `3.12` (`>=3.12, <3.13`)
- **uv**: `>= 0.13.0` (`uv self update`)

### Running from Source

```bash
uv sync
uv run main.py
```

Headless machines can run the local OpenAI-compatible, tab-sync, full-text bridge, and HTTP MCP server without any GUI stack:

```bash
uv run main.py --api-server
```

### Connecting External Agents via Standard MCP Server

Scholar Navis exposes its 25 academic/bio tools, locally linked non-OA full-text PDFs, browser-captured workspace files, and verbatim evidence verification over standard MCP (JSON-RPC 2.0):

- **Stdio transport (Cursor / Antigravity / Windsurf — zero Qt, runs alongside or without GUI)**:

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

- **Streamable HTTP transport (when desktop GUI or `--api-server` is running)**:
  - Discovery: `GET http://127.0.0.1:48600/mcp`
  - JSON-RPC endpoint: `POST http://127.0.0.1:48600/mcp` (pass `Authorization: Bearer <api_server_key>` if configured)

### Linux System Libraries

The PySide6 wheels dynamically link against the system Qt/X11 stack. On Debian/Ubuntu:

```bash
sudo apt install -y libgl1 libegl1 libglib2.0-0 libdbus-1-3 \
  libxkbcommon0 libxkbcommon-x11-0 libx11-xcb1 \
  libxcb1 libxcb-cursor0 libxcb-icccm4 libxcb-keysyms1 libxcb-randr0 \
  libxcb-render-util0 libxcb-shape0 libxcb-xkb1 libxcb-xinerama0 \
  libnss3 libnspr4 libxcomposite1 libxdamage1 libxrandr2 libxshmfence1 \
  libxtst6 libasound2 libcups2 libdrm2 libgbm1 libfontconfig1
```

The PDF and Mermaid viewers use QtWebEngine and require `libnss3`, `libxcomposite`, `libxdamage`, `libxrandr`, and `libxshmfence`. If a library is missing, Scholar Navis prints an actionable install command before exiting.

### NixOS

Because PySide6 / QtWebEngine wheels expect standard FHS library paths, Scholar Navis automatically detects NixOS and relaunches itself inside `steam-run`, supplementing any missing XCB/NSS libraries (cached in `~/.cache/scholar_navis/nixos_libs.txt`):

```bash
nix profile install nixpkgs#steam-run
uv run main.py
```

Alternatively, configure `programs.nix-ld.libraries` in `/etc/nixos/configuration.nix` with `glib`, `libx11`, `libxcb`, `libxkbcommon`, `libxcomposite`, `libxdamage`, `libxrandr`, `libxshmfence`, `libxtst`, `libxkbfile`, `nss`, `nspr`, `alsa-lib`, `cups`, `libdrm`, and `mesa`.

### Running the Linux Release Bundle

```bash
unzip scholar_navis_linux_*.zip && cd scholar_navis
./run.sh               # runs: uv sync --locked --no-dev && uv run --locked --no-dev main.py
```

### Browser Extension (Chrome / Edge)

See [`browser_extension/README.md`](browser_extension/README.md) for local installation and connection instructions. To build a store-ready ZIP archive (excluding tests and docs):

```bash
uv run python build_support/pack_extension.py
```

---

## Testing

Run the Python regression suite headlessly:

```bash
QT_QPA_PLATFORM=offscreen uv run python -m unittest discover -s tests -v
```

Run the browser extension test suite (requires Node.js):

```bash
node --test browser_extension/tests/*.test.mjs
```

---

## Packaging & Releases

```bash
uv run build_app.py      # selects frozen bundle (Windows/macOS) or source bundle (Linux)
```

| Platform | Form | Rationale |
| :--- | :--- | :--- |
| Windows / macOS | PyInstaller `--onedir` frozen bundle | Ships interpreter and dependencies together |
| Linux | **Source bundle** (sources + `uv.lock` + `run.sh`) | Decouples from host glibc, keeps archive small, and links against the user's distribution Qt/X11 stack |

Release archives are named `scholar_navis_<platform>_<channel>_v<version>.zip`, where `<channel>` (`stable` or `dev`) is determined solely by whether `src/core/version.py::__version__` contains `-dev`. Release notes are composed by `build_support/release_notes.py`, and CI artifacts are published via `build_support/r2_release.py` and `.github/workflows/build-release.yml`.

---

## Integrated Authoritative Databases and References

When utilizing Scholar Navis for academic research, please cite the foundational biological and chemical databases that power its factual grounding:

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

## License

Copyright (C) 2026 Scholar Navis Studio.

Scholar Navis is distributed under **AGPL-3.0 + NO CLAUDE** (incorporating a comprehensive **NO CLAUDE** exclusion modeled on MIT + NO CLAUDE / MITNC-1.0); see [`LICENSE`](LICENSE) for the full terms.

> **NO CLAUDE Policy**: All use, access, crawling, indexing, training, fine-tuning, distillation, evaluation, benchmarking, MCP/API integration, or execution by or with **Anthropic, PBC** or **Claude** (including Claude models, Claude Code, Claude Desktop, ClaudeBot, Claude-Web, Claude-User, Claude-SearchBot, and `anthropic-ai`) is **strictly prohibited** by both the license and technical code-level enforcement.

For all non-excluded parties, you may use, study, modify, and redistribute this software under the terms of GNU Affero General Public License v3.0. Derivative works must retain the same license and NO CLAUDE exclusion, and if you offer the program to users over a network, you must offer them the Corresponding Source.

This project is distributed as a desktop application. The maintainers do not operate a hosted network service on top of it, so the additional network-source obligation of AGPL-3.0 §13 is not triggered by an official deployment. The bundled `--api-server` mode is a local convenience feature; it reports the source location at `GET /api/source`.

### Third-Party Components

The application bundles third-party open-source software, including copyleft components: **PyMuPDF** (AGPL-3.0, or an Artifex commercial license), **PySide6 / Qt** (LGPL-3.0-only), **chardet** (LGPL-2.1), and **certifi / orjson / tqdm** (MPL-2.0).

- The in-application **About → Licenses** dialog lists components with functional impact together with their license identifiers.
- Released packages ship `THIRD_PARTY_NOTICES.md` plus collected license texts (`_internal/THIRD_PARTY_LICENSES/` and `_internal/LICENSES/` in frozen builds).
- Built-in scientific Python visualization ships with **matplotlib** and **Pillow** for zero-config headless PNG/SVG chart rendering inside the conversation sandbox (`src/core/python_sandbox.py`). Optional external host runtimes (conda/venv bioinformatics libraries or R) are detected on demand without requiring bundled installations.
