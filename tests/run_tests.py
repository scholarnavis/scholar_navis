#!/usr/bin/env python3
"""Zero-dependency parallel test runner for Scholar Navis (Python + Browser Extension).

Features:
- Pure AST test discovery in the coordinator (<10ms, never imports Qt/matplotlib).
- Longest-processing-time (LPT) sharding across N worker subprocesses so slow
  tests (matplotlib sandbox, Qt UI sections, bridge/API) run concurrently.
- Runs ``node --test browser_extension/tests/*.test.mjs`` concurrently in the same pool.
- Compatible with standard ``python -m unittest discover -s tests``.

Usage:
    .venv/bin/python tests/run_tests.py                 # Run all Python + JS tests in parallel
    .venv/bin/python tests/run_tests.py -k tab_lock     # Filter tests by substring
    .venv/bin/python tests/run_tests.py --py-only       # Skip browser extension JS tests
    .venv/bin/python tests/run_tests.py --js-only       # Only run browser extension JS tests
    .venv/bin/python tests/run_tests.py -j 6            # Override worker count
"""

from __future__ import annotations

import argparse
import ast
import concurrent.futures
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import time
from typing import Dict, List, Tuple

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TESTS_DIR = os.path.join(REPO_ROOT, "tests")
JS_TESTS_GLOB = os.path.join(REPO_ROOT, "browser_extension", "tests", "*.test.mjs")

# Heuristic weights (seconds) so heavy tests are always placed on distinct workers first.
_HEAVY_WEIGHTS: Dict[str, float] = {
    "test_python_sandbox_matplotlib_plotting_and_inline_preview": 1.6,
    "test_toolenv_python_environment_ui_section_builds": 1.5,
    "test_developer_dialog_tool_pool_and_bridge_mcp_self_checks_pass": 0.9,
    "test_fulltext_bridge_pending_submit_pdf_and_markdown_and_cancel": 0.6,
    "test_python_sandbox_executes_and_collects_outputs": 0.4,
    "test_attachment_menu_has_no_removed_kb_action": 0.6,
    "test_format_response_preserves_ask_user_marker_and_mermaid": 0.6,
    "test_chat_tool_lock_blocks_close_and_persists_across_restart_and_archive": 0.3,
}
_RESULT_MARKER = "__NAVIS_TEST_RESULT_JSON__:"


def discover_python_tests(pattern: str = "") -> List[str]:
    """Fast AST-only discovery of tests.<mod>.<Class>.<method> without importing modules."""
    needle = pattern.lower().strip()
    compact_needle = needle.replace("_", "").replace("-", "")
    found: List[str] = []
    for path in sorted(glob.glob(os.path.join(TESTS_DIR, "test_*.py"))):
        mod = os.path.splitext(os.path.basename(path))[0]
        with open(path, "r", encoding="utf-8") as f:
            tree = ast.parse(f.read(), filename=path)
        for node in tree.body:
            if not isinstance(node, ast.ClassDef):
                continue
            is_testcase = any(
                (isinstance(b, ast.Attribute) and b.attr == "TestCase")
                or (isinstance(b, ast.Name) and b.id == "TestCase")
                for b in node.bases
            )
            if not is_testcase:
                continue
            for item in node.body:
                if isinstance(item, ast.FunctionDef) and item.name.startswith("test_"):
                    test_id = f"tests.{mod}.{node.name}.{item.name}"
                    low = test_id.lower()
                    if not needle or needle in low or compact_needle in low.replace("_", ""):
                        found.append(test_id)
    return found


def partition_tests(test_ids: List[str], workers: int) -> List[List[str]]:
    """Assign tests to N balanced shards with strong module affinity.

    Keeping each test module together avoids importing heavy stacks (PySide6,
    FastAPI, PyMuPDF, litellm, matplotlib) redundantly in every worker, while
    splitting single-test bottlenecks (>= 1.0s) onto separate workers.
    """
    if not test_ids:
        return []
    n = max(1, min(workers, len(test_ids)))
    units: List[Tuple[float, List[str]]] = []
    by_module: Dict[str, List[str]] = {}
    for tid in test_ids:
        parts = tid.split(".")
        mod, method = parts[1], parts[3]
        weight = _HEAVY_WEIGHTS.get(method, 0.0)
        if weight >= 1.0:
            units.append((weight, [tid]))
        else:
            by_module.setdefault(mod, []).append(tid)
    for _mod, ids in by_module.items():
        w = sum(_HEAVY_WEIGHTS.get(t.split(".")[3], 0.03) for t in ids) + 0.2
        units.append((w, ids))

    units.sort(key=lambda u: u[0], reverse=True)
    loads = [0.0] * n
    shards: List[List[str]] = [[] for _ in range(n)]
    for weight, ids in units:
        idx = min(range(n), key=lambda i: loads[i])
        shards[idx].extend(ids)
        loads[idx] += weight
    return [s for s in shards if s]


def _run_worker_mode() -> int:
    """Subprocess entrypoint: run assigned test IDs and emit a JSON summary line."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    if REPO_ROOT not in sys.path:
        sys.path.insert(0, REPO_ROOT)

    import unittest

    test_ids: List[str] = json.loads(sys.stdin.read() or "[]")
    t0 = time.perf_counter()
    loader = unittest.defaultTestLoader
    suite = unittest.TestSuite()
    load_errors: List[Dict[str, str]] = []
    for tid in test_ids:
        try:
            suite.addTests(loader.loadTestsFromName(tid))
        except Exception as exc:
            import traceback
            load_errors.append({"test": tid, "traceback": traceback.format_exc(), "error": str(exc)})

    result = unittest.TestResult()
    suite.run(result)
    elapsed = time.perf_counter() - t0

    payload = {
        "ran": result.testsRun,
        "elapsed": round(elapsed, 3),
        "skipped": len(result.skipped),
        "failures": [{"test": str(t), "traceback": tb} for t, tb in result.failures],
        "errors": load_errors + [{"test": str(t), "traceback": tb} for t, tb in result.errors],
    }
    sys.stdout.write("\n" + _RESULT_MARKER + json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()
    return 0 if (not payload["failures"] and not payload["errors"]) else 1


def _run_python_shard(shard_idx: int, test_ids: List[str]) -> Dict:
    env = os.environ.copy()
    env["QT_QPA_PLATFORM"] = "offscreen"
    env.setdefault("PYTHONWARNINGS", "ignore")
    proc = subprocess.run(
        [sys.executable, os.path.abspath(__file__), "--worker"],
        input=json.dumps(test_ids),
        text=True,
        capture_output=True,
        cwd=REPO_ROOT,
        env=env,
    )
    for line in reversed(proc.stdout.splitlines()):
        if line.startswith(_RESULT_MARKER):
            data = json.loads(line[len(_RESULT_MARKER):])
            data["shard"] = shard_idx
            return data
    return {
        "shard": shard_idx,
        "ran": 0,
        "elapsed": 0.0,
        "skipped": 0,
        "failures": [],
        "errors": [{
            "test": f"worker-shard-{shard_idx}",
            "traceback": f"Worker exited with code {proc.returncode}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
        }],
    }


def _run_js_tests(pattern: str = "") -> Dict:
    node = shutil.which("node")
    files = sorted(glob.glob(JS_TESTS_GLOB))
    if pattern:
        needle = pattern.lower().strip()
        files = [f for f in files if needle in os.path.basename(f).lower()]
    if not node or not files:
        return {"ran": 0, "passed": 0, "failed": 0, "elapsed": 0.0, "skipped_reason": "no node or no matching files", "output": ""}
    t0 = time.perf_counter()
    proc = subprocess.run(
        [node, "--test", *files],
        text=True,
        capture_output=True,
        cwd=REPO_ROOT,
    )
    elapsed = round(time.perf_counter() - t0, 3)
    combined = proc.stdout + ("\n" + proc.stderr if proc.stderr else "")
    m_tests = re.search(r"ℹ tests\s+(\d+)", combined)
    m_pass = re.search(r"ℹ pass\s+(\d+)", combined)
    m_fail = re.search(r"ℹ fail\s+(\d+)", combined)
    ran = int(m_tests.group(1)) if m_tests else 0
    passed = int(m_pass.group(1)) if m_pass else 0
    failed = int(m_fail.group(1)) if m_fail else (0 if proc.returncode == 0 else 1)
    return {
        "ran": ran,
        "passed": passed,
        "failed": failed,
        "returncode": proc.returncode,
        "elapsed": elapsed,
        "output": combined,
    }


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Parallel test runner for Scholar Navis.")
    parser.add_argument("-k", "--filter", default="", help="Substring filter for test names.")
    parser.add_argument("-j", "--jobs", type=int, default=min(os.cpu_count() or 4, 6),
                        help="Number of parallel Python worker processes.")
    parser.add_argument("--py-only", action="store_true", help="Run only Python tests.")
    parser.add_argument("--js-only", action="store_true", help="Run only browser extension JS tests.")
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    if args.worker:
        return _run_worker_mode()

    t_start = time.perf_counter()
    py_ids = [] if args.js_only else discover_python_tests(args.filter)
    shards = partition_tests(py_ids, args.jobs)
    run_js = not args.py_only

    py_results: List[Dict] = []
    js_result: Dict | None = None

    max_pool = max(1, len(shards) + (1 if run_js else 0))
    with concurrent.futures.ThreadPoolExecutor(max_workers=max_pool) as pool:
        py_futures = [pool.submit(_run_python_shard, i, shard) for i, shard in enumerate(shards)]
        js_future = pool.submit(_run_js_tests, args.filter) if run_js else None

        for fut in concurrent.futures.as_completed(py_futures):
            py_results.append(fut.result())
        if js_future is not None:
            js_result = js_future.result()

    wall = time.perf_counter() - t_start
    py_results.sort(key=lambda r: r.get("shard", 0))

    py_ran = sum(r["ran"] for r in py_results)
    py_failures = [f for r in py_results for f in r["failures"]]
    py_errors = [e for r in py_results for e in r["errors"]]

    ok = True
    if not args.js_only:
        status = "PASS" if (not py_failures and not py_errors) else "FAIL"
        shard_times = ", ".join(f"w{r['shard']}:{r['elapsed']:.2f}s" for r in py_results)
        print(f"[Python] {status}: {py_ran} tests across {len(shards)} worker(s) ({shard_times})")
        for item in py_failures + py_errors:
            ok = False
            print(f"\n--- FAIL/ERROR: {item['test']} ---\n{item['traceback'].rstrip()}")

    if js_result is not None and not js_result.get("skipped_reason"):
        js_ok = js_result.get("returncode", 0) == 0 and js_result.get("failed", 0) == 0
        print(f"[Ext JS] {'PASS' if js_ok else 'FAIL'}: {js_result['passed']}/{js_result['ran']} tests ({js_result['elapsed']:.2f}s)")
        if not js_ok:
            ok = False
            print(js_result["output"])

    total_ran = py_ran + (js_result["ran"] if js_result and not js_result.get("skipped_reason") else 0)
    print(f"Total: {total_ran} tests in {wall:.2f}s wall-clock ({'OK' if ok else 'FAILED'})")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
