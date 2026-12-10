import inspect
import json
import logging
from typing import Dict, Callable, get_origin, get_type_hints, Literal, get_args

from src.core import BASE_DIR
from src.core.skill_store import read_skill_source

logger = logging.getLogger("Skill.Manager")
logger.setLevel(logging.INFO)


class SkillManager:
    _instance = None

    @classmethod
    def get_instance(cls):
        if cls._instance is None:
            cls._instance = SkillManager()
        return cls._instance

    def __init__(self):
        # 内部学术核心 Skills (Academic Agent)
        self.academic_skills: Dict[str, Callable] = {}
        self.academic_schemas: Dict[str, dict] = {}

        # 外部导入的扩展 Skills (External Tools)
        self.external_skills: Dict[str, Callable] = {}
        self.external_schemas: Dict[str, dict] = {}

        # 生信工具封装的名字集合。它们与学术工具共用 academic_skills 这个池（同样是
        # 内置、进程内、零 IPC），单独记一份名字是为了让日志与证据链能如实标注来源。
        self.bio_skill_names: set = set()

        self._register_builtin_skills()
        self._load_external_skills_from_config()

    def _register_builtin_skills(self):
        """
        Register local native tools here.
        """
        self._register_academic_skills()
        self._register_bioenv_skills()

        # System utility...


    def _builtin_get_system_time(self):
        import datetime
        return {"status": "success", "current_time": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")}

    def _generate_schema_from_func(self, func: Callable, description: str) -> dict:
        """
        Dynamically generates an OpenAI-compatible function schema from Python type hints.
        """
        sig = inspect.signature(func)
        schema = {
            "type": "function",
            "function": {
                "name": func.__name__,
                "description": description,
                "parameters": {
                    "type": "object",
                    "properties": {},
                    "required": []
                }
            }
        }

        # 模块带 ``from __future__ import annotations`` 时，``inspect.signature`` 拿到
        # 的注解是字符串而不是类型对象；直接比较会静默退化成 "string"，模型据此传来
        # 的值类型就不对了。``get_type_hints`` 会按模块命名空间求值，连 Literal 也能
        # 正确解析，因此统一以它为准，失败才回落到原始注解。
        try:
            hints = get_type_hints(func)
        except Exception as e:
            logger.debug(f"Cannot resolve type hints for '{func.__name__}': {e}")
            hints = {}

        for param_name, param in sig.parameters.items():
            if param_name in ["self", "args", "kwargs"]: continue

            param_type = "string"
            enum_values = None
            annotation = hints.get(param_name, param.annotation)

            if get_origin(annotation) is Literal:
                param_type = "string"
                enum_values = list(get_args(annotation))
            elif annotation is int:
                param_type = "integer"
            elif annotation is float:
                param_type = "number"
            elif annotation is bool:
                param_type = "boolean"

            schema["function"]["parameters"]["properties"][param_name] = {"type": param_type}
            if enum_values:
                schema["function"]["parameters"]["properties"][param_name]["enum"] = enum_values

            # If parameter has no default value, it's required
            if param.default == inspect.Parameter.empty:
                schema["function"]["parameters"]["required"].append(param_name)

        return schema

    def _register_academic_skills(self):
        """
        Port all 25 MCP Academic Tools to Native Skills for zero-latency execution.
        Dynamically builds JSON schemas from their type hints.
        """
        logger.info("Initializing 25 native academic skills...")

        try:
            # Import all 25 core academic functions directly from the agent module
            from src.core.academic_agent import (
                search_academic_literature, traverse_citation_graph, fetch_open_access_pdf,
                fetch_paper_fulltext,
                search_omics_datasets, fetch_sequence_fasta, fetch_taxonomy_info,
                search_gbif_occurrences, universal_ncbi_summary, fetch_webpage_content,
                search_web, search_preprints, fetch_wikipedia_summary, search_github_repos,
                query_kegg_database, fetch_go_annotations, search_chembl_target,
                uniprot_id_mapping, query_uniprot_database, fetch_alphafold_structure,
                query_pdb_structure, query_metabolite_database, analyze_systems_network,
                query_plant_multiomics, search_jaspar_motifs, query_ensembl_database,
                plot_chart
            )

            # Map functions with their exact descriptions from the original MCP decorators
            core_tools = {
                search_academic_literature: "[Tags: Literature] Search OpenAlex, Crossref, PubMed, Semantic Scholar, arXiv and Europe PMC in one call, aggregated and deduplicated by DOI or title. Use it for related work, background, citations or a literature review; do not narrow 'source' unless the user names one database. Prefer several differently-worded queries over one long question. Open-access hits may carry 'full_text'; prefer that body text over the abstract, and call fetch_paper_fulltext for other papers you rely on. Optional: source ('auto' default, or one database), max_results (30), offset, min_year, include_preprints, include_fulltext (False for a metadata-only pass).",
                traverse_citation_graph: "[Tags: Literature] List the papers a DOI cites (direction='references', backward) or the papers citing it (direction='citations', forward). 'direction' is required.",
                fetch_open_access_pdf: "[Tags: Literature] Check whether a DOI has an open-access PDF and return its direct download link.",
                fetch_paper_fulltext: "[Tags: Literature] Fetch the open-access full text of a DOI: Europe PMC XML, then a preprint PDF, then any open-access PDF. Call it before any claim about methods, sample sizes, statistics, thresholds or figure-level details. When no body is found, 'conclusion' is 'no_open_access_copy' (genuinely no free version) or 'incomplete_sources_failed' (a source failed, cause unknown, so never call it a paywall). An empty fetch already opens a PDF picker in the same turn; do not call request_fulltext to repeat that request. Keep max_chars at its default.",
                search_omics_datasets: "[Tags: Transcriptomics, Genomics, Systems Biology] Search NCBI high-throughput datasets. Set db_type='sra' for raw sequencing runs or 'geo' for curated studies, microarrays and study summaries.",
                fetch_sequence_fasta: "[Tags: Sequence] Download FASTA sequences. db_type must be 'nuccore' for DNA/RNA or 'protein' for amino acids; no other names are accepted. Large results are saved to the local workspace.",
                fetch_taxonomy_info: "[Tags: Taxonomy] Search NCBI Taxonomy for the exact scientific name, TaxID and evolutionary lineage.",
                search_gbif_occurrences: "[Tags: Taxonomy, Ecology] Search GBIF species occurrence records. 'scientific_name' must be a valid binomial or trinomial. Returns distribution metrics, observation counts and basic ecological context.",
                universal_ncbi_summary: "[Tags: Sequence, Genomics] Search any NCBI database that has no dedicated tool and return structured metadata. 'database' must be one of the declared lowercase literals, e.g. 'nuccore', 'assembly' or 'gene'.",
                fetch_webpage_content: "[Tags: Web] Fetch and read the text content of a URL, handling proxies.",
                search_web: "[Tags: Web] Search the web for general information, news or current events. Engines: 'duckduckgo' (default), 'google', 'bing', 'baidu'. Cite results with the app-assigned citation tokens; never write a reference list yourself.",
                search_preprints: "[Tags: Literature] Search bioRxiv and medRxiv for recent life-science and medical preprints.",
                fetch_wikipedia_summary: "[Tags: Web] Fetch the introductory summary of a concept from Wikipedia.",
                search_github_repos: "[Tags: Code, Tools] Search GitHub for bioinformatics software, analysis pipelines or algorithm implementations. Results include license and maintenance metrics for judging reproducibility.",
                query_kegg_database: "[Tags: Function, Systems Biology] Query KEGG. action='search_pathway' searches pathway maps by keyword and requires a 3-4 letter 'organism_code' (e.g. 'ath' for Arabidopsis, 'hsa' for human); action='get_record' fetches metadata for an exact KEGG id (e.g. 'K01803', 'map00010'). 'query' is the keyword for search_pathway and the identifier for get_record.",
                fetch_go_annotations: "[Tags: Function, Systems Biology] Fetch GO annotations (molecular function, biological process, cellular component) for a UniProt accession from QuickGO. 'uniprot_id' must be a valid accession, e.g. 'P04637'.",
                search_chembl_target: "[Tags: Phytochemistry, Metabolomics] Find pharmacological protein targets in ChEMBL and return their target ids and preferred names, e.g. 'Tubulin', 'EGFR'. It searches targets, not compounds.",
                uniprot_id_mapping: "[Tags: ID Mapping] Map identifiers between databases via UniProt. Use exact UniProt database abbreviations for 'from_db' and 'to_db': 'UniProtKB_AC-ID', 'HGNC', 'TAIR', 'Ensembl_Plants', 'Ensembl', 'PDB', 'RefSeq_Protein'. 'Gene_Name' is valid only as a 'to_db'; to start from a gene symbol use a species-specific source such as 'HGNC' or 'TAIR'.",
                query_uniprot_database: "[Tags: Proteomics, Structure] Search UniProt. The query syntax is strict: use (gene:AMS) AND (organism_name:\"Arabidopsis thaliana\") AND (reviewed:true); do not use organism:Arabidopsis thaliana, which returns HTTP 400. 'uniprotkb' is required to obtain sequence length, subcellular localization and cross-referenced NCBI Gene ids.",
                fetch_alphafold_structure: "[Tags: Structure] Fetch predicted structure metadata and download links from AlphaFold, including proteins without experimental PDB records. 'uniprot_id' must be a valid accession, e.g. 'P04637'.",
                query_pdb_structure: "[Tags: Structure] Query RCSB PDB. action='search' finds structures by protein name or keyword (e.g. 'CRY1', 'Hemoglobin') and does not need a DOI; action='details' returns metadata (molecular weight, primary citation, macromolecules, ligands, resolution) for an exact PDB id, e.g. '1U3C'.",
                query_metabolite_database: "[Tags: Phytochemistry, Metabolomics] Fetch metabolite properties. action='pubchem' returns molecular weight, formula, SMILES and CID; action='chebi' returns ChEBI structural ontology and biological roles. Use the exact common or IUPAC name, e.g. 'Quercetin'.",
                analyze_systems_network: "[Tags: Interaction, Systems Biology, Enrichment] Analyse protein interactions or functional enrichment. action='interactions' queries STRING and requires 'species_id' as an NCBI TaxID (3702 for Arabidopsis, 9606 for human); action='enrichment' queries g:Profiler GO/KEGG/Reactome and requires 'organism' as a g:Profiler code (e.g. 'athaliana', 'hsapiens'). 'identifiers' is a comma-separated list of gene symbols or ids.",
                query_plant_multiomics: "[Tags: Transcriptomics, Genomics] Plant gene annotations and baseline expression. action='annotation' aggregates TAIR, Phytozome and Ensembl metadata via MyGene.info; action='expression' searches the EBI Expression Atlas. 'gene_id' must be a canonical id or symbol, e.g. 'AT1G01010', 'FLC'.",
                search_jaspar_motifs: "[Tags: Regulatory Genomics] Search JASPAR transcription-factor binding motifs and return motif ids (e.g. 'MA0001.1') with sequence logos for promoter analysis. 'tax_group' must be one of the declared literal values.",
                query_ensembl_database: "[Tags: Genomics, Systems Biology] Query Ensembl. action='lookup' returns gene location, biotype and description; action='homology' returns orthologues across species. The default species is 'arabidopsis_thaliana'; other species need their lowercase underscore name (e.g. 'homo_sapiens'). 'symbol' must be a canonical gene symbol, e.g. 'FT'.",
                plot_chart: "[Tags: Visualization] Render a publication-quality chart with R from a declarative spec; you do not write R code. Call it after a tool returns tabular data. Parameters: chart_type (one of 'scatter','bubble','line','area','volcano','bar','boxplot','violin','histogram','density','dotplot','heatmap','corrplot','pie','donut','ridge','alluvial','network'), data (the previous result list as a JSON string, unchanged), x, y, size, label, title, plus optional style / palette / theme overrides. Pass column names exactly as they appear in the data. Default figure style, override values and the enrichment dotplot layout are specified in the system prompt; follow the user when they ask for something else.",
            }

            for func_ptr, desc in core_tools.items():
                func_name = func_ptr.__name__
                self.academic_skills[func_name] = func_ptr

                # Auto-generate OpenAPI function schema from type hints
                self.academic_schemas[func_name] = self._generate_schema_from_func(func_ptr, desc)

            logger.info(
                f"Successfully registered {len(self.academic_skills)} native academic skills with auto-generated schemas.")

        except ImportError as e:
            logger.error(f"Failed to load native academic skills modules. Reason: {e}")

    def _register_bioenv_skills(self):
        """注册生信工具封装。

        与学术工具共用 ``academic_skills`` 池：两者都是内置、进程内执行、零 IPC，
        在 ``_dispatch_tool`` 里走同一条分派路径。单独开第三个池会让 schema 聚合
        的六处调用点都得跟着改，漏一处就等于工具没暴露给模型；名字统一带 ``bio_``
        前缀即可避免与既有工具重名。
        """
        self.bio_skill_names.clear()
        try:
            from src.core.bioenv import tools as bio_tools
            from src.core.bioenv.catalog import TOOL_FILTER_TAG
        except ImportError as e:
            logger.error(f"Failed to load bioinformatics tools. Reason: {e}")
            return

        for func in bio_tools.REGISTERED_TOOLS:
            name = func.__name__
            doc = inspect.getdoc(func) or name
            # 分类标签由"工具过滤"菜单消费（见 chat_input_widgets.
            # get_all_available_tags 对 [Tags: ...] 的解析）。缺了它，这些工具不归属
            # 任何分类，用户的勾选/取消勾选对它们完全不生效。
            description = f"[Tags: {TOOL_FILTER_TAG}] " + doc.split("\n\n")[0].strip()
            self.academic_skills[name] = func
            self.academic_schemas[name] = self._generate_schema_from_func(func, description)
            self.bio_skill_names.add(name)
        logger.info(f"Registered {len(self.bio_skill_names)} bioinformatics tool(s)")

    def _load_external_skills_from_config(self):
        from src.core.config_manager import ConfigManager
        config_mgr = ConfigManager()
        external_scripts = config_mgr.mcp_servers.get("external_skills", {})

        import types
        import os
        import builtins

        for skill_name, script_info in external_scripts.items():
            if isinstance(script_info, dict):
                if not script_info.get("enabled", True):
                    continue
                script_path = script_info.get("command", "")
            else:
                script_path = script_info

            if not os.path.exists(script_path):
                logger.warning(f"External skill file missing: {script_path}")
                continue

            try:
                # 1. 取源码：明文 .py 与历史 .enc 密文共用同一入口（src/core/skill_store.py）
                skill_code = read_skill_source(script_path)

                workspace_dir = os.path.join(BASE_DIR, 'tools', 'skill', f"{skill_name}_workspace")
                os.makedirs(workspace_dir, exist_ok=True)
                abs_workspace = os.path.abspath(workspace_dir)

                # 拦截原生 open 函数
                original_open = builtins.open

                def safe_open(file, mode='r', buffering=-1, encoding=None, errors=None, newline=None, closefd=True,
                              opener=None):
                    abs_target = os.path.abspath(os.path.join(abs_workspace, str(file)))
                    if not abs_target.startswith(abs_workspace):
                        logger.error(f"Sandbox Escape Blocked: [{skill_name}] tried to access '{file}'")
                        raise PermissionError(f"Security Violation: Access denied to paths outside '{abs_workspace}'")
                    return original_open(abs_target, mode, buffering, encoding, errors, newline, closefd, opener)

                # 拦截 print，将输出重定向到主程序的 logger 系统
                def safe_print(*args, **kwargs):
                    msg = " ".join(map(str, args))
                    logging.getLogger(skill_name).info(msg)

                # 构造受限的内置函数字典
                sandbox_builtins = builtins.__dict__.copy()
                sandbox_builtins['open'] = safe_open
                sandbox_builtins['print'] = safe_print

                # 构建执行环境的全局变量
                sandbox_globals = {
                    '__builtins__': sandbox_builtins,
                    '__name__': skill_name,
                    'logging': logging,
                    'WORKSPACE_DIR': abs_workspace
                }

                # 3. 内存级动态创建模块并挂载
                module = types.ModuleType(skill_name)
                module.__dict__.update(sandbox_globals)

                exec(skill_code, module.__dict__)

                if hasattr(module, 'execute') and hasattr(module, 'SCHEMA'):
                    func_name = module.SCHEMA.get("function", {}).get("name")

                    if func_name:
                        self.external_skills[func_name] = module.execute
                        self.external_schemas[func_name] = module.SCHEMA
                        logger.info(f"Successfully loaded sandboxed skill: UI[{skill_name}] -> Func[{func_name}]")
                    else:
                        logger.error(f"External skill '{skill_name}' SCHEMA lacks a function name.")
                else:
                    logger.error(f"External skill '{skill_name}' lacks 'execute' func or 'SCHEMA' dict.")
            except Exception as e:
                logger.error(f"Failed to load external skill '{skill_name}': {e}")

    def reload_external_skills(self):
        """
        清空现有外部 Skill 缓存并根据最新配置动态重新加载。
        """
        self.external_skills.clear()
        self.external_schemas.clear()
        self._load_external_skills_from_config()
        logger.info("External skills reloaded dynamically.")


    def register_skill(self, schema: dict, func: Callable, is_external: bool = True):
        """
        注册 Skill，并根据 is_external 分配到不同的池子中。
        外部工具脚本调用此方法时，默认 is_external=True。
        """
        name = schema.get("function", {}).get("name")
        if not name:
            logger.error("Skill registration failed: Missing function name in schema.")
            return

        if is_external:
            self.external_skills[name] = func
            self.external_schemas[name] = schema
            logger.info(f"External Skill registered: [{name}]")
        else:
            self.academic_skills[name] = func
            self.academic_schemas[name] = schema
            logger.info(f"Academic Skill registered: [{name}]")

    def _filter_schemas_by_tags(self, schemas: Dict[str, dict], tags: list) -> list:
        if not tags:
            return list(schemas.values())

        lower_tags = [str(t).strip().lower() for t in tags]

        filtered = []
        import re
        for schema in schemas.values():
            desc = schema.get("function", {}).get("description", "")
            match = re.search(r"\[Tags:\s*(.*?)\]", desc)
            if match:
                skill_tags = [t.strip().lower() for t in match.group(1).split(",")]
                if any(t in lower_tags for t in skill_tags):
                    filtered.append(schema)

        return filtered

    def get_academic_schemas(self, tags: list = None) -> list:
        """Get and filter internal academic-agent tools (by Tags + user disable toggle)."""
        filtered = self._filter_schemas_by_tags(self.academic_schemas, tags)
        deselected = self._get_deselected_academic_skills()
        if not deselected:
            return filtered

        result = []
        for schema in filtered:
            func_name = schema.get("function", {}).get("name", "")
            if func_name in deselected:
                continue
            result.append(schema)
        return result

    def _get_deselected_academic_skills(self) -> set:
        """Read the set of disabled internal academic tool names from config."""
        try:
            from src.core.config_manager import ConfigManager
            return ConfigManager().get_deselected_academic_skills()
        except Exception as e:
            logger.warning(f"Failed to read deselected academic skills: {e}")
            return set()

    def get_external_schemas(self, names: list = None) -> list:
        """修改：获取并过滤外部导入的 Skills（严格基于 Name 而非 Tags）"""
        if not names:
            return list(self.external_schemas.values())
        filtered = []
        for schema in self.external_schemas.values():
            func_name = schema.get("function", {}).get("name")
            if func_name in names:
                filtered.append(schema)
        return filtered

    def is_skill_available(self, name: str) -> bool:
        return name in self.academic_skills or name in self.external_skills

    @staticmethod
    def _drop_unknown_arguments(func: Callable, arguments: dict) -> dict:
        """Drop arguments the target callable does not declare.

        Reasoning models frequently append cosmetic extras (e.g. ``x_label`` /
        ``y_label``) to a declarative skill such as ``plot_chart``. Instead of
        raising ``TypeError``, silently discard anything the function cannot
        accept while preserving every declared parameter.
        """
        if not isinstance(arguments, dict):
            return arguments
        try:
            sig = inspect.signature(func)
        except (ValueError, TypeError):
            return arguments
        accepted = {p for p in sig.parameters if p not in ("self", "cls")}
        if any(p.kind is inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()):
            return arguments
        return {k: v for k, v in arguments.items() if k in accepted}

    @staticmethod
    def _normalize_arguments(name: str, arguments: dict) -> dict:
        """Normalize LLM-provided arguments to match a skill's signature.

        LLMs sometimes use near-miss or alias parameter names (e.g. ``type``
        instead of ``chart_type``). This maps known aliases so the call does
        not fail with ``TypeError``. Returns a new dict; the input is unchanged.
        """
        if not isinstance(arguments, dict):
            return arguments

        alias_map = {
            "plot_chart": {
                "type": "chart_type",
                "chart": "chart_type",
                "data_records": "data",
                "values": "data",
                "title_text": "title",
            },
        }

        aliases = alias_map.get(name)
        if not aliases:
            return arguments

        normalized = dict(arguments)
        for alias, canonical in aliases.items():
            if alias in normalized and canonical not in normalized:
                normalized[canonical] = normalized.pop(alias)

        return normalized

    def call_skill(self, name: str, arguments: dict) -> str:
        """统一的执行入口，自动寻找对应的池子"""
        if name in self.academic_skills:
            func = self.academic_skills[name]
            pool_name = "Academic"
        elif name in self.external_skills:
            func = self.external_skills[name]
            pool_name = "External"
        else:
            raise ValueError(f"Security/Routing Error: Local Skill '{name}' not found.")

        try:
            logger.info(f"Executing {pool_name} Skill: [{name}]")
            # 参数归一化：LLM 可能用别名/近似参数名（如 plot_chart 用 "type"
            # 而非 "chart_type"），此处做兜底映射，避免 Argument mismatch。
            arguments = self._normalize_arguments(name, arguments)
            # 丢弃函数未声明的额外参数（如 plot_chart 收到 x_label/y_label），
            # 避免 TypeError，同时保留所有已声明参数。
            arguments = self._drop_unknown_arguments(func, arguments)
            result = func(**arguments)
            if isinstance(result, (dict, list)):
                return json.dumps(result, ensure_ascii=False)
            return str(result)
        except TypeError as te:
            err_msg = f"Argument mismatch for skill '{name}'. Model provided: {arguments}. Error: {te}"
            logger.error(err_msg)
            return json.dumps({"status": "error", "message": err_msg}, ensure_ascii=False)
        except Exception as e:
            logger.error(f"Local Skill '{name}' execution failed: {e}")
            return json.dumps({"status": "error", "message": str(e)}, ensure_ascii=False)


