"""Regression tests for Linux reveal env sanitization, bubble file-location menu,
new-conversation workspace cleanup, and cross-platform tab name validation."""

import os
import tempfile
import unittest
from unittest import mock

from tests._helpers import ensure_qapp

ensure_qapp()

from PySide6.QtCore import QPoint

from src.core import chat_archive, chat_session, platform_env, workspace_files
from src.tools.chat_tool import ChatTool
from src.ui.components.chat_bubble import ChatBubbleWidget as ChatBubble


class TestLinuxRevealAndBubbleFileLocation(unittest.TestCase):
    def test_linux_desktop_open_env_strips_qt_and_ld_vars(self):
        fake_env = {
            "PATH": "/usr/bin:/bin",
            "LD_LIBRARY_PATH": "/opt/pyside6/lib",
            "QT_PLUGIN_PATH": "/opt/pyside6/plugins",
            "QT_QPA_PLATFORM": "offscreen",
            "PYTHONHOME": "/opt/py",
            "HOME": "/home/test",
        }
        with (
            mock.patch.object(platform_env, "is_linux", return_value=True),
            mock.patch.dict(os.environ, fake_env, clear=True),
        ):
            clean = platform_env._desktop_open_env()
            self.assertNotIn("LD_LIBRARY_PATH", clean)
            self.assertNotIn("QT_PLUGIN_PATH", clean)
            self.assertNotIn("QT_QPA_PLATFORM", clean)
            self.assertNotIn("PYTHONHOME", clean)
            self.assertEqual(clean["HOME"], "/home/test")

        # When LD_LIBRARY_PATH_ORIG is set, restore it
        fake_env["LD_LIBRARY_PATH_ORIG"] = "/usr/local/lib"
        with (
            mock.patch.object(platform_env, "is_linux", return_value=True),
            mock.patch.dict(os.environ, fake_env, clear=True),
        ):
            clean = platform_env._desktop_open_env()
            self.assertEqual(clean.get("LD_LIBRARY_PATH"), "/usr/local/lib")
            self.assertNotIn("LD_LIBRARY_PATH_ORIG", clean)

    def test_launch_first_skips_immediately_failing_launcher(self):
        class _BadProc:
            stderr = mock.MagicMock(read=lambda: b"xdg-open: failed")

            def wait(self, timeout=None):
                return 4

        class _GoodProc:
            stderr = mock.MagicMock()

            def wait(self, timeout=None):
                raise platform_env.subprocess.TimeoutExpired(cmd="gio", timeout=timeout)

        launched = []

        def fake_popen(cmd, **kwargs):
            launched.append(cmd[0])
            return _BadProc() if cmd[0] == "/usr/bin/xdg-open" else _GoodProc()

        with (
            mock.patch.object(platform_env, "is_linux", return_value=True),
            mock.patch.object(platform_env.subprocess, "Popen", side_effect=fake_popen),
        ):
            ok = platform_env._launch_first(
                [("/usr/bin/xdg-open", ["/tmp"]), ("/usr/bin/gio", ["open", "/tmp"])],
                "/tmp",
            )
            self.assertTrue(ok)
            self.assertEqual(launched, ["/usr/bin/xdg-open", "/usr/bin/gio"])

    def test_bubble_resolve_local_file_at_and_open_location(self):
        class _FakeBrowser:
            def __init__(self, href):
                self._href = href

            def anchorAt(self, _pos):
                return self._href

        uri = "file:///home/shiyora/outputs/%E7%B2%BE%E8%AF%BB%E6%8A%A5%E5%91%8A.md?reveal=1#sec1"
        resolved = ChatBubble._resolve_local_file_at(_FakeBrowser(uri), QPoint(5, 5))
        self.assertEqual(resolved, os.path.abspath("/home/shiyora/outputs/精读报告.md"))

        self.assertEqual(
            ChatBubble._resolve_local_file_at(_FakeBrowser("https://example.com/a.pdf"), QPoint(5, 5)),
            "",
        )
        self.assertEqual(
            ChatBubble._resolve_local_file_at(_FakeBrowser("ref://1"), QPoint(5, 5)),
            "",
        )

        with tempfile.TemporaryDirectory() as tmp:
            fpath = os.path.join(tmp, "report.md")
            with open(fpath, "w", encoding="utf-8") as f:
                f.write("# ok")
            with mock.patch.object(platform_env, "reveal_in_file_manager", return_value=True) as mock_rev:
                ChatBubble._open_file_location(fpath)
                mock_rev.assert_called_once_with(os.path.abspath(fpath))


class TestNewConversationWorkspaceCleanup(unittest.TestCase):
    def test_stale_workspace_cleaned_for_new_conversation_but_kept_for_same_conversation(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(workspace_files, "BASE_DIR", tmp):
                # 1. Old conversation writes files into outputs/Analysis and scratch/Analysis
                workspace_files.write_file(
                    "old_report.md",
                    "old content",
                    scope=workspace_files.SCOPE_OUTPUT,
                    tab_name="Analysis",
                    conversation_id="conv_old",
                )
                workspace_files.write_file(
                    "old_note.txt",
                    "old scratch",
                    scope=workspace_files.SCOPE_SCRATCH,
                    tab_name="Analysis",
                    conversation_id="conv_old",
                )

                # Owner marker must stay invisible in list_files
                listed_old = workspace_files.list_files(
                    scope="all", tab_name="Analysis", conversation_id="conv_old"
                )
                out_rels = [f["relative_path"] for f in listed_old["files"]["output"]]
                self.assertEqual(out_rels, ["old_report.md"])

                # 2. Brand new conversation with same tab name triggers first write -> cleans old files first!
                workspace_files.write_file(
                    "new_report.md",
                    "fresh content",
                    scope=workspace_files.SCOPE_OUTPUT,
                    tab_name="Analysis",
                    conversation_id="conv_new",
                )
                listed_new = workspace_files.list_files(
                    scope="output", tab_name="Analysis", conversation_id="conv_new"
                )
                self.assertEqual(
                    [f["relative_path"] for f in listed_new["files"]["output"]],
                    ["new_report.md"],
                )

                # 3. Same conversation writes a second file -> does NOT wipe new_report.md!
                workspace_files.write_file(
                    "second.md",
                    "more content",
                    scope=workspace_files.SCOPE_OUTPUT,
                    tab_name="Analysis",
                    conversation_id="conv_new",
                )
                listed_same = workspace_files.list_files(
                    scope="output", tab_name="Analysis", conversation_id="conv_new"
                )
                self.assertEqual(
                    sorted(f["relative_path"] for f in listed_same["files"]["output"]),
                    ["new_report.md", "second.md"],
                )

                # 4. Reading scratch in new conversation also cleans leftover old_note.txt!
                read_old = workspace_files.read_file(
                    "old_note.txt",
                    scope=workspace_files.SCOPE_SCRATCH,
                    tab_name="Analysis",
                    conversation_id="conv_new",
                )
                self.assertEqual(read_old["status"], "not_found")

                # 5. Releasing ownership (e.g. reset last tab) causes next R/W to clean again
                workspace_files.release_conversation_workspace(
                    tab_name="Analysis", conversation_id="conv_new"
                )
                listed_after_reset = workspace_files.list_files(
                    scope="output", tab_name="Analysis", conversation_id="conv_new"
                )
                self.assertEqual(listed_after_reset["files"]["output"], [])


class TestCrossPlatformTabNameRules(unittest.TestCase):
    def test_validate_and_clean_tab_name_rejects_illegal_path_chars_and_reserved(self):
        bad_names = [
            "a/b",
            "a\\b",
            "report:2026",
            "foo*bar",
            "what?",
            'quote"name',
            "a<b",
            "a>b",
            "a|b",
            ".",
            "..",
            "trailing.",
            "CON",
            "nul",
            "COM1.txt",
            "LPT9",
            "   ",
        ]
        for bad in bad_names:
            ok, _norm, err = chat_archive.validate_tab_name(bad)
            self.assertFalse(ok, f"Expected {bad!r} to be rejected")
            self.assertTrue(err)

        ok, norm, err = chat_archive.validate_tab_name("气候变化精读 2026-01")
        self.assertTrue(ok)
        self.assertEqual(norm, "气候变化精读 2026-01")
        self.assertEqual(err, "")

        # clean_tab_name strips forbidden characters for programmatic imports
        self.assertEqual(chat_archive.clean_tab_name("a/b\\c:d*e?"), "a b c d e")
        self.assertEqual(chat_archive.clean_tab_name("CON"), "_CON")

    def test_chat_tool_rejects_duplicate_and_illegal_tab_renames(self):
        with (
            mock.patch.object(chat_session, "load_manifest", return_value=(None, [])),
            mock.patch.object(chat_session, "save_manifest"),
            mock.patch.object(chat_session, "clear_tab"),
            mock.patch.object(chat_session, "save_tab"),
            mock.patch.object(chat_session, "register_flush_hook"),
        ):
            tool = ChatTool()
            widget = tool.get_ui_widget()
            self.addCleanup(widget.deleteLater)

            t1 = tool.add_tab("CottonGen", activate=False)
            t2 = tool.add_tab("TAIR", activate=False)
            # Case-insensitive duplicate on add_tab auto-deduplicates
            t3 = tool.add_tab("cottongen", activate=False)
            self.assertNotEqual(tool.tab_name(t3).casefold(), "cottongen")

            # Renaming t2 to an illegal path name must be rejected
            tool.rename_tab(t2, "bad/name\\here")
            self.assertEqual(tool.tab_name(t2), "TAIR")

            tool.rename_tab(t2, "CON")
            self.assertEqual(tool.tab_name(t2), "TAIR")

            # Renaming t2 to duplicate name (case-insensitive) must be rejected
            tool.rename_tab(t2, "cottongen")
            self.assertEqual(tool.tab_name(t2), "TAIR")

            # Valid unique rename succeeds
            tool.rename_tab(t2, "Rice Genomics")
            self.assertEqual(tool.tab_name(t2), "Rice Genomics")


if __name__ == "__main__":
    unittest.main()
