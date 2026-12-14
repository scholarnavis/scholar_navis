# Scholar Navis

**A Local-First Agentic Scientific Discovery Workbench for Computational Biology and Molecular Plant Sciences**

Scholar Navis is a native PySide6 desktop research application—paired with an OpenAI-compatible local HTTP API and a Chrome/Edge MV3 companion browser extension—engineered for computational biology, bioinformatics, and molecular plant sciences.

Rather than relying on ungrounded parametric memory, Scholar Navis combines an agentic execution loop (`plan → execute → observe`), authoritative biological and literature tool calls, verbatim evidence verification, sandboxed Python 3 & R analysis pipelines, and live browser-to-workspace data capture. Every analytical claim, citation, script output, and publication-grade figure stays transparent, reproducible, and traceable.

---

## Core Capabilities

### 1. Verifiable Literature Retrieval, Full-Text Bridge & Evidence Gate
- **Multi-source academic search & citation graphs**: Queries academic literature databases, traverses citation networks, and probes Open Access PDF sources (`src/core/academic/literature.py`, `src/core/oa.py`).
- **Local PDF linking & same-turn full-text handoff**: Associates DOIs with local PDFs using fingerprint and content verification (`src/core/fulltext_store.py`). When a paywalled full text is needed mid-turn, the agent pauses cleanly via `src/core/fulltext_bridge.py` and prompts the user with a non-intrusive picker so the same turn resumes with the full paper text.
- **Verbatim evidence gate & citation cards**: Snippets are verified against source text (`src/core/evidence.py`, `src/core/evidence_gate.py`), numbered references (`ref://` tokens) render with interactive hover cards (`src/core/references.py`), and optional JSONL provenance logs record the full evidence chain (`src/core/provenance.py`).

### 2. Authoritative Biological & Chemical Database Tools
- **NCBI E-utilities** (`src/core/academic/ncbi.py`): Sequence FASTA retrieval, taxonomy lookup, and omics dataset search.
- **13 integrated bio/chemical databases** (`src/core/academic/bio_databases.py`): **UniProt**, **AlphaFold**, **RCSB PDB**, **PubChem**, **ChEBI**, **ChEMBL**, **KEGG**, **QuickGO**, **STRING**, **g:Profiler**, **MyGene**, **JASPAR**, **Ensembl**, and **GBIF**.
- **Web & extensible skills**: General web fetching/search (`src/core/academic/web_tools.py`), custom Python Skills with automatic OpenAI schema generation (`src/core/skill_manager.py`), and MCP client support (`src/core/mcp_manager.py`).

### 3. Deep Research Mode & Human-in-the-Loop Interactive Cards
- **Task decomposition & synthesis**: Deep Research mode breaks complex comparative or review queries into parallel subtasks executed by isolated `AgentRuntime` instances and synthesizes grounded reports (`src/core/agent/decomposer.py`, `src/core/agent/synthesizer.py`).
- **Interactive workflow cards**: Structured `AskUserCard`, `DeepPlanCard`, and `PlotPlanCard` widgets pause execution for clarification or parameter approval, and freeze their resolved state into conversation history and portable archives.

### 4. Sandboxed Conversation Workspace, Python 3 Runner & Publication-Grade R Plotting
- **Two-zone conversation sandbox** (`src/core/workspace_files.py`):
  - `scholar_workspace/outputs/<tab>/` — persistent user deliverables (reports, cleaned tables, figures) included in archive exports and never touched by garbage collection.
  - `scholar_workspace/scratch/<tab>/` — intermediate drafts, notes, and browser-imported raw datasets (`inputs/`), automatically cleaned by TTL via `src/core/workspace_gc.py`.
  - Strict path-traversal and symlink-escape blocking on every read/write/import, backed by atomic writes (`src/core/safe_io.py`).
- **Sandboxed Python 3 execution** (`src/core/python_sandbox.py`): Runs user/agent data cleaning, statistical summaries, and sequence preprocessing in an isolated subprocess (`ulimit` CPU/memory/file caps, private `TMPDIR`, UTC timezone, single-thread BLAS, headless Matplotlib), automatically indexing newly produced deliverables in `NAVIS_OUTPUT_DIR` with clickable `file://` links.
- **Publication-grade R visualization** (`src/core/plot_engine.py`, `src/core/plot_styles.py`, `src/core/r_sandbox.py`): Generates declarative `ggplot2` charts in a `--vanilla` sandboxed R subprocess with curated journal styles, streaming SVG/PNG/PDF output, and an optional on-demand private conda-forge R runtime installer (`src/core/r_runtime.py`, `src/core/r_env.py`).

### 5. Multi-Provider LLM & Multimodal Support
- **OpenAI-compatible & native Google Gemini SDK**: Supports OpenAI-compatible streaming/non-streaming APIs (`src/core/llm_impl.py`) as well as the native `google-genai` SDK (`src/core/gemini_impl.py`) with `thought_signature` round-tripping, Nano Banana / Imagen image generation, and Gemini Omni / Veo video generation.
- **Dynamic capability & budget management**: Unifies context windows, max output tokens, vision support, media generation routing, and unsupported-parameter pruning via `src/core/model_capabilities.py` and `src/core/token_estimator.py` (with background LiteLLM metadata refresh and provider `/models` or Ollama `/api/show` probing).

### 6. Companion Browser Extension (Chrome / Edge MV3) & Local Sync API
- **Two-way live sync**: The desktop app automatically starts an embedded local HTTP bridge (default `http://127.0.0.1:48600`, configurable in Settings) via `src/api/gui_chat_bridge.py`, and also supports headless `--api-server` mode sharing the exact same `ChatGenerationTask` pipeline.
- **Research website guidance & data capture** ([`browser_extension/README.md`](browser_extension/README.md)):
  - Dynamically indexes site tools/menus, explains `<form>` and `<select>` parameters across pages and iframes, and guides users with a Shadow DOM spotlight overlay and one-click form filling.
  - Sniffs downloadable dataset links, HTML tables, sequence blocks, and accession IDs (DOI, GEO, SRA, BioProject, Assembly, Ensembl, PMID); imports links (reusing authenticated browser cookies), CSV tables, sequences, selections, or full-page Markdown directly into `scratch/<tab>/inputs/`.
  - Dispatches one-click **Analyze (Python)** or **Plot (R)** workflows and syncs `outputs/<tab>/` deliverables back to the side panel for inline text/image preview and local download.

### 7. Sessions, Portable `.schat` Archives, RSS & WebDAV Backup
- **SQLite session snapshots**: Auto-saves multi-tab conversations and throttled in-flight streaming drafts (`src/core/chat_store.py`, `src/core/chat_session.py`), with built-in chat search, bookmarks, typography controls, and integrated PDF / Markdown / Mermaid / Code / Image viewers.
- **Portable `.schat` archives**: Exports conversations with referenced workspace assets and remaps file paths transparently on import (`src/core/chat_archive.py`, `src/core/workspace_refs.py`).
- **RSS & WebDAV backup**: Tracks journal RSS feeds (`src/tools/rss_tool.py`) and supports passphrase-protected config bundle export/import as well as WebDAV remote backup (`src/core/config_bundle.py`, `src/core/webdav_backup.py`).

---

## System Architecture

```mermaid
flowchart TB
    subgraph Clients["Clients & Entry Points"]
        GUI["PySide6 Desktop GUI\n(src/ui, src/tools)"]
        EXT["Chrome / Edge MV3 Extension\n(browser_extension/)"]
        API["Local HTTP API / OpenAI Endpoint\n(src/api/api_server.py)"]
    end

    subgraph Orchestration["Shared Generation & Agent Runtime"]
        BRIDGE["GuiChatBridge\n(Two-Way Tab & Web Context Sync)"]
        TASK["ChatGenerationTask\n(src/task/chat_tasks.py)"]
        AGENT["AgentRuntime / Deep Mode\n(src/core/agent/)"]
        LLM["LLM & Multimodal Layer\n(OpenAI-Compatible + Native Gemini SDK)"]
        GATE["Evidence Store, Gate & Reference Registry\n(evidence.py / evidence_gate.py / references.py)"]
    end

    subgraph ToolPool["Tool Pool & Sandboxed Execution"]
        LIT["Literature Search, Citation Graph\n& Full-Text PDF Bridge"]
        BIO["NCBI + 13 Bio/Chem Databases\n& Web Tools"]
        PY["Sandboxed Python 3 Runner\n(python_sandbox.py)"]
        RPLOT["Sandboxed R Plotting Engine\n(plot_engine.py / r_sandbox.py)"]
        SKILL["Custom Skills & MCP Tools"]
    end

    subgraph Storage["Local Persistence & Sandboxed Workspace"]
        DB["SQLite Session Store & .schat Archives"]
        WS["scholar_workspace/\noutputs/<tab>/ & scratch/<tab>/inputs/"]
        CFG["Split Config & Secrets Store\n(+ WebDAV Backup)"]
    end

    GUI --> TASK
    EXT <-->|"HTTP / SSE (127.0.0.1:48600)"| API
    API <--> BRIDGE
    BRIDGE <--> GUI
    API --> TASK
    TASK --> AGENT
    AGENT <--> LLM
    AGENT --> ToolPool
    AGENT --> GATE
    PY <--> WS
    RPLOT --> WS
    EXT <-->|"Import inputs/ & Preview outputs/"| WS
    GUI <--> DB
    GUI <--> CFG
```

---

## Privacy & Security Model

- **Local-first storage & secret separation**: Conversation histories, workspace files, RSS caches, and settings remain strictly on your machine under the writable app root (`platform_env.app_root()`). Sensitive credentials (API keys, MCP tokens, WebDAV passwords) are separated from plaintext JSON configs by `src/core/secrets_store.py` with `0600` permissions and atomic writes (`src/core/safe_io.py`).
- **Sandboxed execution boundaries**: Workspace file tools (`src/core/workspace_files.py`), Python execution (`src/core/python_sandbox.py`), and R plotting (`src/core/r_sandbox.py`) reject absolute paths, `..` traversal, and symlink escapes, and enforce CPU, memory, file-size, and wall-clock limits.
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
| `main.py` | Application entry point (Desktop GUI, `--api-server`, and frozen `--run-python-sandbox` dispatcher) |
| `src/core/` | Core headless logic: LLM/Gemini clients, capability/token estimation, evidence/references, workspace & Python/R sandboxes, SQLite sessions, `.schat` archives, config & WebDAV backup |
| `src/core/academic/` | LLM-callable academic tools: NCBI, multi-source literature & OA full text, 13 biological/chemical databases, web tools, R plotting |
| `src/core/agent/` | Agent execution loop (`AgentRuntime`), tool pool assembly, intent planner, Deep Mode decomposer & synthesizer |
| `src/task/` | Background `QThread` / subprocess task workers (`ChatGenerationTask`, backup/config/RSS/R-env tasks) |
| `src/tools/` | Sidebar UI panels (Chat tabs & mixins, RSS, Settings sections, Logs, About) |
| `src/ui/` | Main window shell, theme/typography system, interactive HITL cards, PDF/Markdown/Mermaid/Image/Code viewers |
| `src/api/` | Local FastAPI OpenAI-compatible server & `GuiChatBridge` for live desktop ↔ browser sync |
| `browser_extension/` | Chrome/Edge Manifest V3 Side Panel extension (site index, form guide, data/workspace capture & analysis) |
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

Headless machines can run the local OpenAI-compatible & tab-sync HTTP server without any GUI stack:

```bash
uv run main.py --api-server
```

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

### R Runtime (Visualization)

Charts are rendered by R (`ggplot2`) in an isolated subprocess. You can either use your system R installation:

```bash
sudo apt install -y r-base              # or: dnf install R / pacman -S r
Rscript -e 'install.packages(c("ggplot2","dplyr","tidyr","scales","RColorBrewer"))'
```

or install a self-contained private conda-forge R runtime and plotting packages directly from **Settings → R Environment**.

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

Scholar Navis is free software released under the **GNU Affero General Public License v3.0**; see [`LICENSE`](LICENSE) for the full text. You may use, study, modify, and redistribute it. Derivative works must be distributed under the same license, and if you offer the program to users over a network, you must offer them the Corresponding Source.

This project is distributed as a desktop application. The maintainers do not operate a hosted network service on top of it, so the additional network-source obligation of AGPL-3.0 §13 is not triggered by an official deployment. The bundled `--api-server` mode is a local convenience feature; it reports the source location at `GET /api/source`.

### Third-Party Components

The application bundles third-party open-source software, including copyleft components: **PyMuPDF** (AGPL-3.0, or an Artifex commercial license), **PySide6 / Qt** (LGPL-3.0-only), **chardet** (LGPL-2.1), and **certifi / orjson / tqdm** (MPL-2.0).

- The in-application **About → Licenses** dialog lists components with functional impact together with their license identifiers.
- Released packages ship `THIRD_PARTY_NOTICES.md` plus collected license texts (`_internal/THIRD_PARTY_LICENSES/` and `_internal/LICENSES/` in frozen builds).
- External runtime components such as **R** (`Rscript`) and its visualization packages (`ggplot2`, `dplyr`, `tidyr`, `scales`, `viridis`, `patchwork`, `ragg`, `RColorBrewer`, `pheatmap`, `ggpubr`, `ggrepel`, `cowplot`) are detected on the user's machine (or installed into a private user runtime) and invoked as separate processes.
