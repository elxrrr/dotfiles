#!/usr/bin/env python3
"""Sync VirtualDJ lists, mappers, filters, pads, sideview, and sanitized settings."""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

REPO_DIR = Path(__file__).resolve().parent
DEFAULT_VDJ_DIR = Path(
    os.environ.get(
        "VDJ_DIR",
        str(Path.home() / "Library" / "Application Support" / "VirtualDJ"),
    )
)

SYNC_DIRS = [
    "MyLists",
    "Mappers",
    "Folders/Filters",
    "Pads",
    "Sideview",
]

SENSITIVE_EXACT_TAGS = {
    "internetlogin",
    "internetproxyusername",
    "internetproxypassword",
    "broadcastvideokey",
    "broadcastservers",
}
SENSITIVE_SUBSTRINGS = (
    "password",
    "secret",
    "token",
    "oauth",
    "cookie",
    "session",
)


def is_sensitive_element(el: ET.Element) -> bool:
    """Return True if an XML settings element holds credentials, tokens, or emails."""
    tag = el.tag.lower()
    if tag in SENSITIVE_EXACT_TAGS or tag.endswith("refreshcode"):
        return True
    if any(sub in tag for sub in SENSITIVE_SUBSTRINGS):
        return True
    if el.text and "@" in el.text:
        return True
    return False


def mirror_directory(src: Path, dst: Path) -> int:
    """Mirror src directory into dst, skipping .DS_Store and removing stale files."""
    if not src.exists():
        return 0
    if dst.exists():
        shutil.rmtree(dst)

    copied = 0
    for root, dirs, files in os.walk(src):
        rel_root = Path(root).relative_to(src)
        target_dir = dst / rel_root
        target_dir.mkdir(parents=True, exist_ok=True)
        for name in files:
            if name == ".DS_Store":
                continue
            shutil.copy2(Path(root) / name, target_dir / name)
            copied += 1

    # Ensure empty synced directory is still represented cleanly when needed?
    # Git ignores empty dirs, so only create dst if src had files or subdirs.
    if copied == 0 and dst.exists():
        shutil.rmtree(dst)
    return copied


def sanitize_settings(src_xml: Path, dst_xml: Path) -> int:
    """Copy settings.xml to dst_xml with all sensitive tags blanked out."""
    tree = ET.parse(src_xml)
    root = tree.getroot()
    redacted = 0

    for el in root.iter():
        if el is root:
            continue
        if is_sensitive_element(el):
            if el.text and el.text.strip():
                redacted += 1
            el.text = ""
        for attr_key, attr_val in list(el.attrib.items()):
            ak = attr_key.lower()
            if (
                ak in SENSITIVE_EXACT_TAGS
                or ak.endswith("refreshcode")
                or any(sub in ak for sub in SENSITIVE_SUBSTRINGS)
                or "@" in attr_val
            ):
                if attr_val.strip():
                    redacted += 1
                el.attrib[attr_key] = ""

    tree.write(dst_xml, encoding="utf-8", xml_declaration=True)
    raw = dst_xml.read_text(encoding="utf-8")
    if "@" in raw:
        raise RuntimeError(
            "Sanitization check failed: '@' still present in exported settings.xml"
        )
    return redacted


def merge_restore_settings(repo_xml: Path, local_xml: Path) -> None:
    """Restore repo settings.xml to local_xml while preserving local sensitive values."""
    local_secrets: dict[tuple[str, str], str] = {}
    if local_xml.exists():
        shutil.copy2(local_xml, local_xml.with_suffix(".xml.bak"))
        local_tree = ET.parse(local_xml)
        local_root = local_tree.getroot()
        for parent in local_root:
            for el in parent.iter():
                if el is parent:
                    continue
                if is_sensitive_element(el) and el.text and el.text.strip():
                    local_secrets[(parent.tag, el.tag)] = el.text

    repo_tree = ET.parse(repo_xml)
    repo_root = repo_tree.getroot()
    for parent in repo_root:
        for el in parent.iter():
            if el is parent:
                continue
            key = (parent.tag, el.tag)
            if key in local_secrets and is_sensitive_element(el):
                el.text = local_secrets[key]

    local_xml.parent.mkdir(parents=True, exist_ok=True)
    repo_tree.write(local_xml, encoding="utf-8", xml_declaration=True)


def check_vdj_not_running(force: bool) -> None:
    """Refuse to overwrite live VirtualDJ config while VirtualDJ is running."""
    if force:
        return
    res = subprocess.run(
        ["pgrep", "-i", "virtualdj"],
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode == 0 and res.stdout.strip():
        print(
            "Error: VirtualDJ appears to be running. Quit VirtualDJ first (or pass --force).",
            file=sys.stderr,
        )
        sys.exit(1)


def cmd_export(vdj_dir: Path) -> None:
    """Export VirtualDJ config and lists from local VirtualDJ folder into this repo."""
    if not vdj_dir.exists():
        print(f"Error: VirtualDJ directory not found: {vdj_dir}", file=sys.stderr)
        sys.exit(1)

    total_files = 0
    for rel in SYNC_DIRS:
        count = mirror_directory(vdj_dir / rel, REPO_DIR / rel)
        total_files += count
        print(f"Exported {rel}: {count} file(s)")

    settings_src = vdj_dir / "settings.xml"
    if settings_src.exists():
        redacted = sanitize_settings(settings_src, REPO_DIR / "settings.xml")
        print(f"Exported settings.xml (redacted {redacted} sensitive field(s))")
    else:
        print("Skipped settings.xml (not found locally)")

    print(f"Done. Exported {total_files} file(s) to {REPO_DIR}")


def cmd_push(vdj_dir: Path, message: str) -> None:
    """Export current VirtualDJ config/lists, commit changes, and push to origin."""
    cmd_export(vdj_dir)
    subprocess.run(["git", "-C", str(REPO_DIR), "add", "-A"], check=True)
    status = subprocess.run(
        ["git", "-C", str(REPO_DIR), "status", "--porcelain"],
        capture_output=True,
        text=True,
        check=True,
    )
    if not status.stdout.strip():
        print("No changes to commit.")
        return
    subprocess.run(
        ["git", "-C", str(REPO_DIR), "commit", "-m", message],
        check=True,
    )
    subprocess.run(["git", "-C", str(REPO_DIR), "push"], check=True)


def cmd_import(vdj_dir: Path, force: bool, skip_settings: bool) -> None:
    """Restore lists, mappers, filters, and settings from this repo to VirtualDJ."""
    check_vdj_not_running(force)
    vdj_dir.mkdir(parents=True, exist_ok=True)

    total_files = 0
    for rel in SYNC_DIRS:
        src = REPO_DIR / rel
        if not src.exists():
            continue
        count = mirror_directory(src, vdj_dir / rel)
        total_files += count
        print(f"Imported {rel}: {count} file(s)")

    repo_settings = REPO_DIR / "settings.xml"
    if not skip_settings and repo_settings.exists():
        merge_restore_settings(repo_settings, vdj_dir / "settings.xml")
        print("Imported settings.xml (preserved existing local login/tokens)")

    print(f"Done. Imported {total_files} file(s) into {vdj_dir}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Sync VirtualDJ lists, mappers, filters, and sanitized settings."
    )
    parser.add_argument(
        "--vdj-dir",
        type=Path,
        default=DEFAULT_VDJ_DIR,
        help=f"Path to VirtualDJ data folder (default: {DEFAULT_VDJ_DIR})",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("export", help="Copy VirtualDJ config/lists into this repo (sanitized)")

    push_p = sub.add_parser("push", help="Export, commit, and push changes to GitHub")
    push_p.add_argument(
        "-m",
        "--message",
        default="Sync VirtualDJ config",
        help="Git commit message",
    )

    for name in ("import", "restore"):
        imp_p = sub.add_parser(
            name, help="Restore repo config/lists into your VirtualDJ folder"
        )
        imp_p.add_argument(
            "--force",
            action="store_true",
            help="Run even if VirtualDJ appears to be running",
        )
        imp_p.add_argument(
            "--skip-settings",
            action="store_true",
            help="Restore lists/mappers/filters only, leaving settings.xml untouched",
        )

    args = parser.parse_args()
    if args.command == "export":
        cmd_export(args.vdj_dir)
    elif args.command == "push":
        cmd_push(args.vdj_dir, args.message)
    elif args.command in ("import", "restore"):
        cmd_import(args.vdj_dir, args.force, args.skip_settings)


if __name__ == "__main__":
    main()
