"""Tests for sandboxed conversation workspace files and artifact references."""

import os
import tempfile
import unittest
from unittest.mock import patch

from src.core import workspace_files, workspace_refs


class TestWorkspaceSandbox(unittest.TestCase):
    def test_outputs_and_scratch_isolation_and_uri(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(workspace_files, "BASE_DIR", tmp):
                out_res = workspace_files.write_file(
                    "reports/summary.md",
                    "# Result\nOK\n",
                    scope="output",
                    tab_name="生物信息 分析",
                )
                self.assertEqual(out_res["status"], "success")
                self.assertEqual(out_res["scope"], "output")
                self.assertIn("markdown_link", out_res)
                self.assertTrue(out_res["file_uri"].startswith("file://"))
                self.assertTrue(os.path.isfile(out_res["local_path"]))
                self.assertIn(os.path.join(tmp, "scholar_workspace", "outputs"), out_res["local_path"])
                self.assertIn("生物信息 分析", out_res["local_path"])

                scr_res = workspace_files.write_file(
                    "notes/draft.txt",
                    "step1",
                    scope="scratch",
                    tab_name="生物信息 分析",
                )
                self.assertEqual(scr_res["scope"], "scratch")
                self.assertNotIn("markdown_link", scr_res)
                self.assertIn(os.path.join(tmp, "scholar_workspace", "scratch"), scr_res["local_path"])

                read_back = workspace_files.read_file(
                    "reports/summary.md",
                    scope="output",
                    tab_name="生物信息 分析",
                )
                self.assertEqual(read_back["status"], "success")
                self.assertIn("# Result", read_back["content"])

                listed = workspace_files.list_files(scope="output", tab_name="生物信息 分析")
                out_files = listed["files"]["output"]
                self.assertEqual(len(out_files), 1)
                self.assertEqual(out_files[0]["relative_path"], "reports/summary.md")

    def test_sandbox_blocks_traversal_absolute_and_symlinks(self):
        with tempfile.TemporaryDirectory() as tmp:
            outside = os.path.join(tmp, "outside.txt")
            with open(outside, "w", encoding="utf-8") as f:
                f.write("secret")

            with patch.object(workspace_files, "BASE_DIR", tmp):
                for bad_path in (
                    "",
                    "/etc/passwd",
                    "../escape.txt",
                    "a/../../escape.txt",
                    "C:\\temp\\bad.txt",
                    "\\\\server\\share\\x.txt",
                    "sub/CON.txt",
                ):
                    with self.assertRaises(workspace_files.SandboxViolationError, msg=bad_path):
                        workspace_files.write_file(bad_path, "x", scope="output", tab_name="tab1")

                t_root, _, _ = workspace_files.resolve_sandbox_path(
                    "output", "probe.txt", tab_name="tab1"
                )
                os.makedirs(t_root, exist_ok=True)
                sym_path = os.path.join(t_root, "link.txt")
                if hasattr(os, "symlink"):
                    os.symlink(outside, sym_path)
                    with self.assertRaises(workspace_files.SandboxViolationError):
                        workspace_files.write_file("link.txt", "overwrite", scope="output", tab_name="tab1")

    def test_workspace_refs_only_collects_outputs_not_scratch(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(workspace_files, "BASE_DIR", tmp), \
                 patch.object(workspace_refs, "BASE_DIR", tmp):
                out_res = workspace_files.write_file("final.csv", "a,b\n1,2\n", scope="output", tab_name="t")
                scr_res = workspace_files.write_file("tmp.txt", "scratch", scope="scratch", tab_name="t")
                text = f"See {out_res['markdown_link']} and {scr_res['local_path']}"
                found = workspace_refs.artifacts_in_text(text)
                self.assertEqual(found, [os.path.abspath(out_res["local_path"])])


if __name__ == "__main__":
    unittest.main()
