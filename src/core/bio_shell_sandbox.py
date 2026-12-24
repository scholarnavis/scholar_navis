"""Bioinformatics CLI Tool Detector & Workspace Shell/PowerShell Runner
=======================================================================

Allows the AI agent to:
1. Discover locally installed bioinformatics CLI tools (BLAST+, samtools, bcftools,
   bedtools, plink/plink2, bwa, minimap2, seqkit, mafft, iqtree, fastp, hmmer, etc.)
   across ``PATH`` and common conda/mamba/homebrew/local-bin directories.
2. Write and execute cross-platform ``.sh`` (bash/sh on Linux/macOS) or ``.ps1``
   (PowerShell on Windows) scripts inside the conversation's sandboxed workspace
   (``cwd = scratch/<tab>/``, ``NAVIS_OUTPUT_DIR = outputs/<tab>/``).
3. Save reproducible analysis scripts (``.sh`` / ``.ps1``) directly to ``outputs/<tab>/``
   for the user — either alongside live execution (``execute=True``) or as ready-to-run
   deliverables for HPC/server use (``execute=False``).
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import uuid
from typing import Any, Dict, List, Optional, Sequence, Tuple

from src.core import safe_io, workspace_files
from src.core.platform_env import is_windows, no_window_flags, os_family
from src.core.python_sandbox import _clean_external_env

logger = logging.getLogger("Core.BioShellSandbox")

SHELL_TIMEOUT_SECONDS = 120
SHELL_MAX_TIMEOUT_SECONDS = 600
SHELL_MAX_SCRIPT_BYTES = 512 * 1024  # 512 KiB
SHELL_MAX_OUTPUT_CHARS = 16_000

#: High-frequency bioinformatics / genomics / GWAS / phylogenetics / sequence CLI tools.
KNOWN_BIO_CLI_TOOLS: Tuple[Tuple[str, str], ...] = (
    # Sequence alignment & homology
    ("blastn", "alignment"),
    ("blastp", "alignment"),
    ("blastx", "alignment"),
    ("makeblastdb", "alignment"),
    ("diamond", "alignment"),
    ("mmseqs", "alignment"),
    ("bwa", "alignment"),
    ("bwa-mem2", "alignment"),
    ("bowtie2", "alignment"),
    ("minimap2", "alignment"),
    ("hisat2", "alignment"),
    ("STAR", "alignment"),
    ("mafft", "msa"),
    ("muscle", "msa"),
    ("clustalo", "msa"),
    ("trimal", "msa"),
    ("iqtree2", "phylogeny"),
    ("iqtree", "phylogeny"),
    ("fasttree", "phylogeny"),
    ("FastTree", "phylogeny"),
    # NGS / BAM / VCF / GWAS
    ("samtools", "ngs"),
    ("bcftools", "ngs"),
    ("bedtools", "ngs"),
    ("vcftools", "ngs"),
    ("tabix", "ngs"),
    ("bgzip", "ngs"),
    ("plink", "gwas"),
    ("plink2", "gwas"),
    ("gcta64", "gwas"),
    ("gemma", "gwas"),
    ("admixture", "gwas"),
    ("fastp", "qc"),
    ("fastqc", "qc"),
    ("multiqc", "qc"),
    ("trimmomatic", "qc"),
    ("seqkit", "sequence"),
    ("seqtk", "sequence"),
    ("gffread", "annotation"),
    ("stringtie", "rnaseq"),
    ("featureCounts", "rnaseq"),
    ("salmon", "rnaseq"),
    ("kallisto", "rnaseq"),
    # Protein / domains / annotation
    ("hmmsearch", "hmmer"),
    ("hmmscan", "hmmer"),
    ("hmmbuild", "hmmer"),
    ("prodigal", "annotation"),
    ("orthofinder", "comparative"),
    ("cd-hit", "clustering"),
    # Scientific runtimes & utilities
    ("Rscript", "runtime"),
    ("conda", "env"),
    ("mamba", "env"),
    ("micromamba", "env"),
    ("awk", "unix"),
    ("sed", "unix"),
    ("jq", "unix"),
)

_IMAGE_EXTS = frozenset({".png", ".svg", ".jpg", ".jpeg", ".webp"})

#: Patterns for catastrophic commands that are always hard-blocked before execution.
_DANGEROUS_COMMAND_PATTERNS: Tuple[Tuple[re.Pattern, str], ...] = (
    (re.compile(r"\brm\s+[^\n]*-[a-zA-Z]*r[a-zA-Z]*f[a-zA-Z]*\s+(/(\s|$|\*)|~/?(\s|$)|\$HOME/?(\s|$))"), "recursive force-delete of root or home directory"),
    (re.compile(r"\brm\s+[^\n]*-[a-zA-Z]*f[a-zA-Z]*r[a-zA-Z]*\s+(/(\s|$|\*)|~/?(\s|$)|\$HOME/?(\s|$))"), "recursive force-delete of root or home directory"),
    (re.compile(r"\bmkfs(?:\.[a-z0-9]+)?\b", re.IGNORECASE), "filesystem format command (mkfs)"),
    (re.compile(r"\bdd\b[^\n]*\bof=/dev/", re.IGNORECASE), "raw block device overwrite (dd of=/dev/...)"),
    (re.compile(r"\b(?:shutdown|reboot|poweroff|halt|init\s+[06])\b", re.IGNORECASE), "system power/shutdown command"),
    (re.compile(r"\bformat\s+[a-zA-Z]:", re.IGNORECASE), "Windows drive format command"),
    (re.compile(r"\bRemove-Item\b[^\n]*-Recurse[^\n]*([A-Za-z]:\\(\s|$|['\"])|~\\?(\s|$)|\$HOME)", re.IGNORECASE), "PowerShell recursive delete of drive root or home"),
    (re.compile(r"(?:>|>>)\s*/etc/|/etc/passwd|/etc/shadow|~/\.ssh/|\$HOME/\.ssh/", re.IGNORECASE), "modification of protected system or SSH credential files"),
)


def _extra_bio_search_dirs() -> List[str]:
    """Return common conda/mamba/homebrew/user-local bin directories to enrich PATH lookup."""
    home = os.path.expanduser("~")
    candidates: List[str] = []
    if is_windows():
        for rel in (
            os.path.join("miniconda3", "Scripts"),
            os.path.join("miniconda3", "Library", "bin"),
            os.path.join("anaconda3", "Scripts"),
            os.path.join("anaconda3", "Library", "bin"),
            os.path.join("mambaforge", "Scripts"),
            os.path.join("AppData", "Local", "Programs"),
        ):
            candidates.append(os.path.join(home, rel))
    else:
        for rel in (
            ".local/bin",
            "bin",
            "miniconda3/bin",
            "anaconda3/bin",
            "mambaforge/bin",
            "miniforge3/bin",
            "micromamba/bin",
            ".pixi/bin",
        ):
            candidates.append(os.path.join(home, rel))
        candidates.extend(["/opt/homebrew/bin", "/usr/local/bin", "/usr/bin"])
    return [d for d in dict.fromkeys(candidates) if d and os.path.isdir(d)]


def _augmented_path(base_env: Optional[Dict[str, str]] = None) -> str:
    env = base_env if base_env is not None else os.environ
    existing = str(env.get("PATH") or "")
    parts = [p for p in existing.split(os.pathsep) if p]
    seen = {os.path.normcase(p) for p in parts}
    for d in _extra_bio_search_dirs():
        norm = os.path.normcase(d)
        if norm not in seen:
            parts.append(d)
            seen.add(norm)
    return os.pathsep.join(parts)


def build_user_run_command(
    script_path: str,
    kind: str,
    *,
    cwd: str = "",
    output_dir: str = "",
) -> str:
    """Build a copy-pasteable terminal command so the user can run a script manually."""
    k = str(kind or "").strip().lower()
    sp = str(script_path or "")
    if is_windows():
        cd_part = f'Set-Location "{cwd}"; ' if cwd else ""
        env_part = f'$env:NAVIS_OUTPUT_DIR="{output_dir}"; ' if output_dir else ""
        if k == "python":
            return f'{cd_part}{env_part}python "{sp}"'
        if k == "r":
            return f'{cd_part}{env_part}Rscript "{sp}"'
        if k in ("bash", "sh"):
            return f'{cd_part}{env_part}{k} "{sp}"'
        return f'{cd_part}{env_part}powershell -ExecutionPolicy Bypass -File "{sp}"'

    cd_part = f'cd "{cwd}" && ' if cwd else ""
    env_part = f'NAVIS_OUTPUT_DIR="{output_dir}" ' if output_dir else ""
    if k == "python":
        return f'{cd_part}{env_part}python3 "{sp}"'
    if k == "r":
        return f'{cd_part}{env_part}Rscript "{sp}"'
    if k == "powershell":
        return f'{cd_part}{env_part}pwsh -File "{sp}"'
    runner = "sh" if k == "sh" else "bash"
    return f'{cd_part}{env_part}{runner} "{sp}"'


def _detect_rscript_executable(search_path: str) -> Optional[str]:
    try:
        from src.core.r_engine import get_r_engine
        eng = get_r_engine()
        path = eng.rscript_path if hasattr(eng, "rscript_path") else None
        if path and os.path.isfile(path):
            return path
    except Exception:
        pass
    return shutil.which("Rscript", path=search_path) or shutil.which("Rscript.exe", path=search_path)


def detect_available_shells(base_env: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """Detect available shell & Rscript executables on the current host."""
    search_path = _augmented_path(base_env)
    found: Dict[str, str] = {}
    if is_windows():
        for name in ("pwsh", "powershell", "bash", "sh"):
            hit = shutil.which(name, path=search_path)
            if hit:
                found[name] = hit
        default_shell = "powershell" if ("pwsh" in found or "powershell" in found) else ("bash" if "bash" in found else "")
    else:
        for name in ("bash", "sh", "zsh", "pwsh"):
            hit = shutil.which(name, path=search_path)
            if hit:
                found[name] = hit
        default_shell = "bash" if "bash" in found else ("sh" if "sh" in found else "")
    rscript = _detect_rscript_executable(search_path)
    if rscript:
        found["r"] = rscript
    return {
        "os": os_family(),
        "default_shell": default_shell,
        "available": found,
    }


def detect_installed_bio_tools(query: str = "") -> Dict[str, Any]:
    """Probe installed bioinformatics CLI tools on the user's machine.

    When *query* is provided (space/comma-separated tool names), checks both the
    requested names directly via ``shutil.which`` and matches against the built-in
    bioinformatics catalog.
    """
    search_path = _augmented_path()
    shells = detect_available_shells()
    terms = [t.strip() for t in re.split(r"[,;\s]+", str(query or "")) if t.strip()]

    installed: List[Dict[str, str]] = []
    missing_requested: List[str] = []
    seen_names: set = set()

    if terms:
        for raw_term in terms[:40]:
            term_low = raw_term.lower()
            # 1) Direct exact binary lookup (supports any obscure bio tool)
            direct = shutil.which(raw_term, path=search_path)
            matched_any = False
            if direct:
                key = raw_term.lower()
                if key not in seen_names:
                    seen_names.add(key)
                    installed.append({"name": raw_term, "category": "custom", "path": direct})
                matched_any = True
            # 2) Substring match against known catalog
            for tool_name, cat in KNOWN_BIO_CLI_TOOLS:
                if term_low in tool_name.lower() or term_low == cat.lower():
                    hit = shutil.which(tool_name, path=search_path)
                    if hit:
                        key = tool_name.lower()
                        if key not in seen_names:
                            seen_names.add(key)
                            installed.append({"name": tool_name, "category": cat, "path": hit})
                        matched_any = True
            if not matched_any:
                missing_requested.append(raw_term)
    else:
        for tool_name, cat in KNOWN_BIO_CLI_TOOLS:
            hit = shutil.which(tool_name, path=search_path)
            if hit:
                key = tool_name.lower()
                if key not in seen_names:
                    seen_names.add(key)
                    installed.append({"name": tool_name, "category": cat, "path": hit})

    return {
        "status": "success",
        "os": shells["os"],
        "shells": shells,
        "query": str(query or "").strip(),
        "installed_count": len(installed),
        "installed": installed,
        "missing_requested": missing_requested,
    }


def check_script_safety(script: str) -> Optional[str]:
    """Return a human-readable block reason if *script* contains a catastrophic command."""
    text = str(script or "")
    for pattern, desc in _DANGEROUS_COMMAND_PATTERNS:
        if pattern.search(text):
            return f"Blocked unsafe shell command ({desc})."
    return None


def _resolve_shell_invocation(shell_choice: str, script_path: str, base_env: Dict[str, str]) -> Tuple[List[str], str]:
    """Return ``(argv, resolved_shell_name)`` for executing *script_path*."""
    search_path = base_env.get("PATH") or _augmented_path(base_env)
    choice = str(shell_choice or "auto").strip().lower()
    if choice in ("auto", ""):
        choice = "powershell" if is_windows() else "bash"

    if choice in ("powershell", "ps1", "pwsh"):
        exe = shutil.which("pwsh", path=search_path) or shutil.which("powershell", path=search_path)
        if not exe:
            raise RuntimeError("PowerShell (pwsh / powershell) is not installed on this system.")
        return [exe, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", script_path], "powershell"

    if choice == "bash":
        exe = shutil.which("bash", path=search_path)
        if not exe:
            exe = shutil.which("sh", path=search_path)
            if not exe:
                raise RuntimeError("Neither bash nor sh is available on this system.")
            return [exe, script_path], "sh"
        return [exe, script_path], "bash"

    if choice == "sh":
        exe = shutil.which("sh", path=search_path)
        if not exe:
            raise RuntimeError("POSIX sh is not available on this system.")
        return [exe, script_path], "sh"

    if choice in ("r", "rscript"):
        exe = _detect_rscript_executable(search_path)
        if not exe:
            raise RuntimeError("Rscript is not installed or not found on this system.")
        return [exe, "--vanilla", script_path], "r"

    raise ValueError(f"Unsupported shell '{shell_choice}'. Use 'auto', 'bash', 'sh', 'powershell', or 'r'.")


def _snapshot_outputs(out_dir: str) -> Dict[str, Tuple[float, int]]:
    snap: Dict[str, Tuple[float, int]] = {}
    if not os.path.isdir(out_dir):
        return snap
    for root, _dirs, files in os.walk(out_dir):
        for fname in files:
            fpath = os.path.join(root, fname)
            try:
                st = os.stat(fpath)
                snap[os.path.relpath(fpath, out_dir).replace("\\", "/")] = (st.st_mtime, st.st_size)
            except OSError:
                continue
    return snap


def _collect_new_outputs(out_dir: str, before: Dict[str, Tuple[float, int]]) -> List[Dict[str, Any]]:
    after = _snapshot_outputs(out_dir)
    produced: List[Dict[str, Any]] = []
    for rel, meta in sorted(after.items()):
        if before.get(rel) == meta:
            continue
        abs_path = os.path.join(out_dir, rel)
        ext = os.path.splitext(rel)[1].lower()
        norm_uri = abs_path.replace("\\", "/")
        file_uri = f"file:///{norm_uri}" if not norm_uri.startswith("/") else f"file://{norm_uri}"
        produced.append({
            "relative_path": rel,
            "path": abs_path,
            "file_uri": file_uri,
            "size_bytes": meta[1],
            "is_image": ext in _IMAGE_EXTS,
            "markdown_link": f"[{os.path.basename(rel)}]({file_uri})",
        })
    return produced


def _normalize_script_filename(raw_name: str, shell_kind: str) -> str:
    clean = str(raw_name or "").strip().replace("\\", "/").lstrip("/")
    if not clean:
        return ""
    if shell_kind == "powershell":
        ext = ".ps1"
    elif shell_kind == "r":
        ext = ".R"
    else:
        ext = ".sh"
    if not clean.lower().endswith((".sh", ".bash", ".ps1", ".r")):
        clean = clean + ext
    return clean


def _script_ext_for_kind(shell_kind: str) -> str:
    if shell_kind == "powershell":
        return ".ps1"
    if shell_kind == "r":
        return ".R"
    return ".sh"


def _save_fallback_script(
    script_text: str,
    shell_kind: str,
    *,
    existing_saved: Optional[Dict[str, Any]],
    tab_name: str,
    conversation_id: str,
    cwd: str,
    output_dir: str,
) -> Dict[str, Any]:
    """Ensure a failed script is saved to outputs/ and return manual run instructions."""
    saved = existing_saved
    if saved is None:
        ext = _script_ext_for_kind(shell_kind)
        fname = f"failed_{shell_kind}_{uuid.uuid4().hex[:6]}{ext}"
        saved = workspace_files.write_file(
            fname,
            script_text,
            scope=workspace_files.SCOPE_OUTPUT,
            tab_name=tab_name,
            conversation_id=conversation_id,
        )
        if not is_windows() and shell_kind in ("bash", "sh") and saved.get("path"):
            try:
                st = os.stat(saved["path"])
                os.chmod(saved["path"], st.st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
            except OSError:
                pass
    abs_path = str(saved.get("local_path") or saved.get("path") or "")
    run_cmd = build_user_run_command(abs_path, shell_kind, cwd=cwd, output_dir=output_dir)
    return {
        "relative_path": saved.get("relative_path") or "",
        "path": abs_path,
        "file_uri": saved.get("file_uri") or "",
        "markdown_link": saved.get("markdown_link") or "",
        "run_command": run_cmd,
        "hint": (
            "Execution failed in the sandbox. Provide the saved script link (`markdown_link`) "
            "and `run_command` to the user so they can run or adapt it in their own environment."
        ),
    }


def run_workspace_shell(
    script: str,
    *,
    shell: str = "auto",
    execute: bool = True,
    save_script_as: str = "",
    tab_name: str = "",
    conversation_id: str = "",
    timeout: int = SHELL_TIMEOUT_SECONDS,
) -> Dict[str, Any]:
    """Run or save a Shell (`.sh`) / PowerShell (`.ps1`) bioinformatics script in the workspace.

    - Working directory (``cwd``) is ``scratch/<tab>/`` (browser-imported files in ``inputs/``).
    - ``NAVIS_OUTPUT_DIR`` points to ``outputs/<tab>/``.
    - When ``save_script_as`` is supplied, saves a clean, reproducible script to ``outputs/<tab>/``
      (with executable bit on POSIX) and includes its ``markdown_link`` in the response.
    - When ``execute=False``, validates and saves the deliverable script without running it.
    """
    script_text = str(script or "")
    if not script_text.strip():
        return {"status": "error", "message": "Parameter 'script' must not be empty."}
    if len(script_text.encode("utf-8")) > SHELL_MAX_SCRIPT_BYTES:
        return {"status": "error", "message": f"Script exceeds maximum size ({SHELL_MAX_SCRIPT_BYTES} bytes)."}

    shell_choice = str(shell or "auto").strip().lower()
    if shell_choice in ("auto", ""):
        resolved_kind = "powershell" if is_windows() else "bash"
    elif shell_choice in ("powershell", "ps1", "pwsh"):
        resolved_kind = "powershell"
    elif shell_choice in ("bash", "sh"):
        resolved_kind = shell_choice
    elif shell_choice in ("r", "rscript"):
        resolved_kind = "r"
    else:
        return {"status": "error", "message": f"Unsupported shell '{shell}'. Use 'auto', 'bash', 'sh', 'powershell', or 'r'."}

    if execute:
        blocked = check_script_safety(script_text)
        if blocked:
            return {"status": "error", "message": blocked}

    scratch_dir = workspace_files.tab_dir(
        workspace_files.SCOPE_SCRATCH, tab_name, conversation_id=conversation_id
    )
    output_dir = workspace_files.tab_dir(
        workspace_files.SCOPE_OUTPUT, tab_name, conversation_id=conversation_id
    )
    os.makedirs(scratch_dir, exist_ok=True)
    os.makedirs(output_dir, exist_ok=True)

    before_outputs = _snapshot_outputs(output_dir)

    saved_script_info: Optional[Dict[str, Any]] = None
    if str(save_script_as or "").strip():
        rel_script = _normalize_script_filename(save_script_as, resolved_kind)
        try:
            saved_script_info = workspace_files.write_file(
                rel_script,
                script_text,
                scope=workspace_files.SCOPE_OUTPUT,
                tab_name=tab_name,
                conversation_id=conversation_id,
            )
            if not is_windows() and saved_script_info.get("path"):
                try:
                    st = os.stat(saved_script_info["path"])
                    os.chmod(saved_script_info["path"], st.st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
                except OSError:
                    pass
        except workspace_files.SandboxViolationError as exc:
            return {"status": "error", "message": f"Invalid save_script_as path: {exc}"}

    if not execute:
        if saved_script_info is None:
            default_name = f"bio_pipeline_{uuid.uuid4().hex[:6]}{_script_ext_for_kind(resolved_kind)}"
            saved_script_info = workspace_files.write_file(
                default_name,
                script_text,
                scope=workspace_files.SCOPE_OUTPUT,
                tab_name=tab_name,
                conversation_id=conversation_id,
            )
            if not is_windows() and resolved_kind in ("bash", "sh") and saved_script_info.get("path"):
                try:
                    st = os.stat(saved_script_info["path"])
                    os.chmod(saved_script_info["path"], st.st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
                except OSError:
                    pass
        run_cmd = build_user_run_command(
            str(saved_script_info.get("local_path") or saved_script_info.get("path") or ""),
            resolved_kind,
            cwd=scratch_dir,
            output_dir=output_dir,
        )
        return {
            "status": "success",
            "executed": False,
            "shell": resolved_kind,
            "saved_script": saved_script_info,
            "run_command": run_cmd,
            "produced_files": _collect_new_outputs(output_dir, before_outputs),
            "message": "Reproducible script saved to outputs/ without execution.",
        }

    # Prepare clean execution environment with augmented bioinformatics PATH
    env = _clean_external_env()
    env["PATH"] = _augmented_path(env)
    env["NAVIS_OUTPUT_DIR"] = output_dir
    env["NAVIS_SCRATCH_DIR"] = scratch_dir
    env["NAVIS_INPUT_DIR"] = os.path.join(scratch_dir, "inputs")
    env["PYTHONUTF8"] = "1"
    env["MPLBACKEND"] = "Agg"
    if resolved_kind == "r":
        try:
            from src.core.r_env import child_env as r_child_env
            env.update(r_child_env())
        except Exception:
            pass

    timeout_sec = max(5, min(int(timeout or SHELL_TIMEOUT_SECONDS), SHELL_MAX_TIMEOUT_SECONDS))
    ext = _script_ext_for_kind(resolved_kind)
    tmp_dir = tempfile.mkdtemp(prefix="navis_sh_", dir=scratch_dir)
    script_path = os.path.join(tmp_dir, f"run_{uuid.uuid4().hex[:8]}{ext}")
    env["TMPDIR"] = tmp_dir
    env["TEMP"] = tmp_dir
    env["TMP"] = tmp_dir

    try:
        safe_io.atomic_write_text(script_path, script_text)
        if not is_windows():
            try:
                os.chmod(script_path, 0o700)
            except OSError:
                pass
        argv, actual_shell = _resolve_shell_invocation(resolved_kind, script_path, env)

        popen_kwargs: Dict[str, Any] = {
            "cwd": scratch_dir,
            "env": env,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
        }
        flags = no_window_flags()
        if flags:
            popen_kwargs["creationflags"] = flags
        if not is_windows():
            popen_kwargs["start_new_session"] = True

        proc = subprocess.Popen(argv, **popen_kwargs)
        timed_out = False
        try:
            stdout, stderr = proc.communicate(timeout=timeout_sec)
        except subprocess.TimeoutExpired:
            timed_out = True
            try:
                if not is_windows():
                    import signal as _sig
                    os.killpg(os.getpgid(proc.pid), _sig.SIGKILL)
                else:
                    proc.kill()
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
            stdout, stderr = proc.communicate()

        out_text = str(stdout or "")
        err_text = str(stderr or "")
        if len(out_text) > SHELL_MAX_OUTPUT_CHARS:
            out_text = out_text[:SHELL_MAX_OUTPUT_CHARS] + "\n...[stdout truncated]"
        if len(err_text) > SHELL_MAX_OUTPUT_CHARS:
            err_text = err_text[:SHELL_MAX_OUTPUT_CHARS] + "\n...[stderr truncated]"

        produced = _collect_new_outputs(output_dir, before_outputs)
        res: Dict[str, Any] = {
            "status": "timeout" if timed_out else ("success" if proc.returncode == 0 else "error"),
            "executed": True,
            "shell": actual_shell,
            "returncode": proc.returncode,
            "timed_out": timed_out,
            "stdout": out_text,
            "stderr": err_text,
            "cwd": scratch_dir,
            "output_dir": output_dir,
            "produced_files": produced,
        }
        if saved_script_info is not None:
            res["saved_script"] = saved_script_info
        if timed_out:
            res["message"] = f"Shell script timed out after {timeout_sec}s."
        elif proc.returncode != 0:
            res["message"] = f"Shell script exited with code {proc.returncode}."
        if res["status"] != "success":
            fallback = _save_fallback_script(
                script_text,
                resolved_kind,
                existing_saved=saved_script_info,
                tab_name=tab_name,
                conversation_id=conversation_id,
                cwd=scratch_dir,
                output_dir=output_dir,
            )
            res["user_fallback"] = fallback
            res["produced_files"] = _collect_new_outputs(output_dir, before_outputs)
        return res
    except Exception as exc:
        fallback = _save_fallback_script(
            script_text,
            resolved_kind,
            existing_saved=saved_script_info,
            tab_name=tab_name,
            conversation_id=conversation_id,
            cwd=scratch_dir,
            output_dir=output_dir,
        )
        return {
            "status": "error",
            "executed": False,
            "shell": resolved_kind,
            "message": str(exc),
            "user_fallback": fallback,
            "produced_files": _collect_new_outputs(output_dir, before_outputs),
        }
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


__all__ = [
    "KNOWN_BIO_CLI_TOOLS",
    "SHELL_MAX_OUTPUT_CHARS",
    "SHELL_MAX_SCRIPT_BYTES",
    "SHELL_TIMEOUT_SECONDS",
    "build_user_run_command",
    "check_script_safety",
    "detect_available_shells",
    "detect_installed_bio_tools",
    "run_workspace_shell",
]
