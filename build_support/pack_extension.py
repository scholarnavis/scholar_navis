"""Package ``browser_extension/`` into a store-ready ZIP for Chrome Web Store & Edge Add-ons.

Usage:
    uv run python build_support/pack_extension.py
    uv run python build_support/pack_extension.py --out dist/custom_name.zip
"""

from __future__ import annotations

import argparse
import json
import sys
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
EXT_DIR = REPO_ROOT / "browser_extension"
DEFAULT_OUT_DIR = REPO_ROOT / "dist"

#: Directories and files excluded from store submissions.
EXCLUDED_DIRS = {"tests", "__pycache__", ".git", ".vscode", ".idea", "node_modules", "store_assets"}
EXCLUDED_FILES = {"README.md", "PRIVACY.md", "STORE_LISTING.md", ".DS_Store", "Thumbs.db"}
EXCLUDED_SUFFIXES = (".test.js", ".test.mjs", ".map", ".zip", ".log")

MAX_CWS_DESCRIPTION_CHARS = 132


def _resolve_i18n_field(ext_dir: Path, raw_value: str) -> dict[str, str]:
    """Resolve a manifest field or ``__MSG_key__`` across all ``_locales/*/messages.json``."""
    value = str(raw_value or "").strip()
    if not (value.startswith("__MSG_") and value.endswith("__") and len(value) > 8):
        return {"default": value}
    msg_key = value[6:-2]
    locales_dir = ext_dir / "_locales"
    if not locales_dir.is_dir():
        raise FileNotFoundError(
            f"Manifest uses i18n placeholder {value!r}, but '_locales/' directory is missing."
        )
    resolved: dict[str, str] = {}
    for locale_dir in sorted(p for p in locales_dir.iterdir() if p.is_dir()):
        msg_file = locale_dir / "messages.json"
        if not msg_file.is_file():
            raise FileNotFoundError(f"Missing messages.json under {locale_dir}")
        data = json.loads(msg_file.read_text(encoding="utf-8"))
        entry = data.get(msg_key)
        msg_text = str((entry or {}).get("message") or "").strip() if isinstance(entry, dict) else ""
        if not msg_text:
            raise ValueError(f"Locale '{locale_dir.name}' is missing non-empty message for '{msg_key}'.")
        resolved[locale_dir.name] = msg_text
    if not resolved:
        raise ValueError(f"No locale folders found under {locales_dir}")
    return resolved


def validate_manifest(ext_dir: Path) -> dict:
    manifest_path = ext_dir / "manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"manifest.json not found under {ext_dir}")

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("manifest_version") != 3:
        raise ValueError("manifest_version must be 3.")

    version = str(manifest.get("version") or "").strip()
    if not version:
        raise ValueError("manifest.json is missing a non-empty 'version'.")

    desc = str(manifest.get("description") or "").strip()
    if not desc:
        raise ValueError("manifest.json is missing 'description'.")
    desc_by_locale = _resolve_i18n_field(ext_dir, desc)
    for locale_name, localized_desc in desc_by_locale.items():
        if len(localized_desc) > MAX_CWS_DESCRIPTION_CHARS:
            raise ValueError(
                f"manifest description for locale '{locale_name}' length ({len(localized_desc)}) "
                f"exceeds Chrome Web Store limit ({MAX_CWS_DESCRIPTION_CHARS})."
            )
    # Also verify localized name & default_title when using __MSG_*__ placeholders
    _resolve_i18n_field(ext_dir, str(manifest.get("name") or ""))
    action_title = str((manifest.get("action") or {}).get("default_title") or "").strip()
    if action_title:
        _resolve_i18n_field(ext_dir, action_title)
    if str(manifest.get("default_locale") or "").strip():
        default_locale = str(manifest["default_locale"]).strip()
        if not (ext_dir / "_locales" / default_locale / "messages.json").is_file():
            raise FileNotFoundError(
                f"default_locale '{default_locale}' does not exist under _locales/"
            )

    # Verify all referenced icons & entry points exist
    required_rel_paths = set()
    for icon_path in (manifest.get("icons") or {}).values():
        required_rel_paths.add(str(icon_path))
    action = manifest.get("action") or {}
    if isinstance(action.get("default_icon"), dict):
        for icon_path in action["default_icon"].values():
            required_rel_paths.add(str(icon_path))
    sw = (manifest.get("background") or {}).get("service_worker")
    if sw:
        required_rel_paths.add(str(sw))
    sp = (manifest.get("side_panel") or {}).get("default_path")
    if sp:
        required_rel_paths.add(str(sp))
    for cs in manifest.get("content_scripts") or []:
        for js_file in cs.get("js") or []:
            required_rel_paths.add(str(js_file))
        for css_file in cs.get("css") or []:
            required_rel_paths.add(str(css_file))

    missing = [p for p in sorted(required_rel_paths) if not (ext_dir / p).is_file()]
    if missing:
        raise FileNotFoundError(f"Manifest references missing files: {missing}")

    return manifest


def collect_extension_files(ext_dir: Path) -> list[Path]:
    files: list[Path] = []
    for path in sorted(ext_dir.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(ext_dir)
        if any(part in EXCLUDED_DIRS or part.startswith(".") for part in rel.parts[:-1]):
            continue
        name = rel.name
        if name in EXCLUDED_FILES or name.startswith(".") or name.endswith(EXCLUDED_SUFFIXES):
            continue
        files.append(path)
    return files


def pack_extension(ext_dir: Path = EXT_DIR, out_path: Path | None = None) -> tuple[Path, list[str]]:
    manifest = validate_manifest(ext_dir)
    version = str(manifest["version"]).strip()

    if out_path is None:
        DEFAULT_OUT_DIR.mkdir(parents=True, exist_ok=True)
        out_path = DEFAULT_OUT_DIR / f"scholar_navis_web_guide_v{version}.zip"
    else:
        out_path.parent.mkdir(parents=True, exist_ok=True)

    files = collect_extension_files(ext_dir)
    if not files:
        raise RuntimeError(f"No extension files collected from {ext_dir}")

    archived_names: list[str] = []
    with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for fpath in files:
            arcname = fpath.relative_to(ext_dir).as_posix()
            zf.write(fpath, arcname)
            archived_names.append(arcname)

    return out_path, archived_names


def export_store_assets(out_dir: Path | None = None) -> list[Path]:
    """Generate crisp 128x128 (Chrome) and 300x300 (Edge Partner Center) store logos."""
    from PIL import Image

    target_dir = out_dir or (DEFAULT_OUT_DIR / "store_assets")
    target_dir.mkdir(parents=True, exist_ok=True)
    src_icon = REPO_ROOT / "Assets" / "icon.png"
    if not src_icon.is_file():
        src_icon = EXT_DIR / "icons" / "icon128.png"
    if not src_icon.is_file():
        raise FileNotFoundError("No source icon found for generating store assets.")

    generated: list[Path] = []
    with Image.open(src_icon) as im:
        rgba = im.convert("RGBA")
        for filename, size in (
            ("chrome_store_icon_128x128.png", (128, 128)),
            ("edge_store_logo_300x300.png", (300, 300)),
        ):
            dest = target_dir / filename
            rgba.resize(size, Image.Resampling.LANCZOS).save(dest, format="PNG")
            generated.append(dest)
    return generated


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Build a store-ready ZIP archive for the Scholar Navis browser extension."
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Optional output ZIP path (default: dist/scholar_navis_web_guide_v<version>.zip)",
    )
    parser.add_argument(
        "--store-assets",
        action="store_true",
        help="Also generate 128x128 (Chrome) & 300x300 (Edge) store logo PNGs under dist/store_assets/.",
    )
    args = parser.parse_args(argv)

    out_path, entries = pack_extension(EXT_DIR, args.out)
    size_kb = out_path.stat().st_size / 1024.0
    print(f"[+] Packed {len(entries)} files -> {out_path} ({size_kb:.1f} KiB)")
    for name in entries:
        print(f"    - {name}")
    if args.store_assets:
        assets = export_store_assets()
        for asset in assets:
            print(f"[+] Store asset -> {asset}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
