"""Tests for /api/media/local endpoint and sandboxed local image resolution."""

import base64
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from src.api import api_server
from src.core import chat_assets, workspace_files, workspace_refs

_TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


class _FakeConfigManager:
    def __init__(self):
        self.user_settings = {"api_server_key": "media-secret"}


class TestLocalMediaApi(unittest.TestCase):
    def test_serves_workspace_asset_and_output_images_and_blocks_escapes(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as outside:
            asset_dir = os.path.join(tmp, "scholar_workspace", "assets", "d4")
            os.makedirs(asset_dir, exist_ok=True)
            asset_png = os.path.join(asset_dir, "d4c6cd0c.png")
            with open(asset_png, "wb") as f:
                f.write(_TINY_PNG)

            out_dir = os.path.join(tmp, "scholar_workspace", "outputs", "tab_demo")
            os.makedirs(out_dir, exist_ok=True)
            out_svg = os.path.join(out_dir, "fig.svg")
            with open(out_svg, "w", encoding="utf-8") as f:
                f.write('<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"></svg>')

            secret_txt = os.path.join(out_dir, "notes.txt")
            with open(secret_txt, "w", encoding="utf-8") as f:
                f.write("not an image")

            outside_png = os.path.join(outside, "leak.png")
            with open(outside_png, "wb") as f:
                f.write(_TINY_PNG)

            symlink_png = os.path.join(asset_dir, "link.png")
            try:
                os.symlink(outside_png, symlink_png)
                has_symlink = True
            except OSError:
                has_symlink = False

            with (
                mock.patch.object(chat_assets, "BASE_DIR", tmp),
                mock.patch.object(workspace_files, "BASE_DIR", tmp),
                mock.patch.object(workspace_refs, "BASE_DIR", tmp),
                mock.patch.object(api_server, "ConfigManager", _FakeConfigManager),
            ):
                client = TestClient(api_server.app)
                headers = {"Authorization": "Bearer media-secret"}
                asset_uri = Path(asset_png).as_uri()
                svg_uri = Path(out_svg).as_uri()

                # 1. Auth enforced
                unauth = client.get("/api/media/local", params={"file_uri": asset_uri})
                self.assertEqual(unauth.status_code, 401)

                # 2. JSON mode returns data_url & base64 for scholar_workspace/assets image
                resp_json = client.get(
                    "/api/media/local",
                    params={"file_uri": asset_uri, "mode": "json"},
                    headers=headers,
                )
                self.assertEqual(resp_json.status_code, 200)
                payload = resp_json.json()
                self.assertTrue(payload["ok"])
                self.assertEqual(payload["content_type"], "image/png")
                self.assertEqual(base64.b64decode(payload["content_base64"]), _TINY_PNG)
                self.assertTrue(payload["data_url"].startswith("data:image/png;base64,"))

                # 3. Raw mode returns image bytes + nosniff
                resp_raw = client.get(
                    "/api/media/local",
                    params={"file_uri": asset_uri, "mode": "raw"},
                    headers=headers,
                )
                self.assertEqual(resp_raw.status_code, 200)
                self.assertEqual(resp_raw.content, _TINY_PNG)
                self.assertEqual(resp_raw.headers.get("x-content-type-options"), "nosniff")

                # 4. SVG raw mode sets CSP sandbox
                resp_svg = client.get(
                    "/api/media/local",
                    params={"file_uri": svg_uri, "mode": "raw"},
                    headers=headers,
                )
                self.assertEqual(resp_svg.status_code, 200)
                self.assertIn("image/svg+xml", resp_svg.headers.get("content-type", ""))
                self.assertEqual(resp_svg.headers.get("content-security-policy"), "sandbox")

                # 5. Non-image file inside workspace rejected (400)
                resp_txt = client.get(
                    "/api/media/local",
                    params={"file_uri": Path(secret_txt).as_uri()},
                    headers=headers,
                )
                self.assertEqual(resp_txt.status_code, 400)

                # 6. File outside workspace rejected (400)
                resp_out = client.get(
                    "/api/media/local",
                    params={"file_uri": Path(outside_png).as_uri()},
                    headers=headers,
                )
                self.assertEqual(resp_out.status_code, 400)

                # 7. Symlink escape rejected (400)
                if has_symlink:
                    resp_sym = client.get(
                        "/api/media/local",
                        params={"file_uri": Path(symlink_png).as_uri()},
                        headers=headers,
                    )
                    self.assertEqual(resp_sym.status_code, 400)

                # 8. Missing image inside workspace returns 404
                missing_uri = Path(os.path.join(asset_dir, "missing.png")).as_uri()
                resp_404 = client.get(
                    "/api/media/local",
                    params={"file_uri": missing_uri},
                    headers=headers,
                )
                self.assertEqual(resp_404.status_code, 404)

                # 9. resolve_open_target also accepts scholar_workspace/assets image URIs
                resolved, is_dir = workspace_files.resolve_open_target(file_uri=asset_uri)
                self.assertEqual(os.path.abspath(resolved), os.path.abspath(asset_png))
                self.assertFalse(is_dir)


if __name__ == "__main__":
    unittest.main()
