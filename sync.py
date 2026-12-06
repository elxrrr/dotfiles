#!/usr/bin/env python3
"""Sync macOS dotfiles, Homebrew Brewfile, Chrome settings, and VirtualDJ config."""

from __future__ import annotations

import argparse
import json
import os
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

REPO_DIR = Path(__file__).resolve().parent
HOME_DIR = Path.home()

HOME_FILES = [".gitconfig", ".zprofile"]

VDJ_REL_DIR = Path("Library/Application Support/VirtualDJ")
VDJ_SYNC_SUBDIRS = ["MyLists", "Mappers", "History", "Pads", "Sideview"]
VDJ_SENSITIVE_EXACT = {
    "internetlogin",
    "internetproxyusername",
    "internetproxypassword",
    "broadcastvideokey",
    "broadcastservers",
}
VDJ_SENSITIVE_SUBSTRINGS = (
    "password",
    "secret",
    "token",
    "oauth",
    "cookie",
    "session",
)

CHROME_REL_DIR = Path("Library/Application Support/Google/Chrome/Default")
CHROME_SYSTEM_EXTENSIONS = {
    "ghbmnnjooekpmoecnnnilnnbdlolhkhi",  # Google Docs Offline
    "nmmhkkegccagdldgiimedpiccmgmieda",  # Chrome Web Store Payments
    "pkedcjkdefgpdelpbcmbmeomcjbeemfm",  # Chrome Media Router
}
CHROME_SAFE_SECTIONS = {
    "bookmark_bar",
    "credentials_enable_autosignin",
    "credentials_enable_service",
    "download_bubble",
    "intl",
    "payments",
    "spellcheck",
    "toolbar",
    "translate",
    "vertical_tabs",
}
CHROME_SAFE_SUBKEYS: dict[str, set[str]] = {
    "autofill": {
        "credit_card_enabled",
        "profile_enabled",
        "email_verification_enabled",
        "iban_enabled",
    },
    "browser": {
        "enable_spellchecking",
        "has_seen_welcome_page",
        "show_home_button",
    },
    "session": {"restore_on_startup"},
    "password_manager": {"leak_detection_enabled"},
}

SEELESEEK_REL_PLIST = Path("Library/Preferences/computerdata.seeleseek.plist")
SEELESEEK_DOMAIN = "computerdata.seeleseek"
SEELESEEK_REDACTED_KEYS = {"seeleseek.username", "seeleseek.password"}
SEELESEEK_SKIP_KEYS = {"settingsDownloadDefaultsMigratedV2"}
SEELESEEK_SENSITIVE_SUBSTRINGS = (
    "password",
    "token",
    "secret",
    "auth",
    "cookie",
    "session",
)


def is_vdj_sensitive(el: ET.Element) -> bool:
    """Return True if a VirtualDJ XML element holds credentials, tokens, or emails."""
    tag = el.tag.lower()
    if tag in VDJ_SENSITIVE_EXACT or tag.endswith("refreshcode"):
        return True
    if any(sub in tag for sub in VDJ_SENSITIVE_SUBSTRINGS):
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
    for root, _, files in os.walk(src):
        rel_root = Path(root).relative_to(src)
        target_dir = dst / rel_root
        target_dir.mkdir(parents=True, exist_ok=True)
        for name in files:
            if name == ".DS_Store":
                continue
            shutil.copy2(Path(root) / name, target_dir / name)
            copied += 1

    if copied == 0 and dst.exists():
        shutil.rmtree(dst)
    return copied


def sanitize_vdj_settings(src_xml: Path, dst_xml: Path) -> int:
    """Copy VirtualDJ settings.xml with all sensitive tags/attributes blanked out."""
    tree = ET.parse(src_xml)
    root = tree.getroot()
    redacted = 0

    for el in root.iter():
        if el is root:
            continue
        if is_vdj_sensitive(el):
            if el.text and el.text.strip():
                redacted += 1
            el.text = ""
        for attr_key, attr_val in list(el.attrib.items()):
            ak = attr_key.lower()
            if (
                ak in VDJ_SENSITIVE_EXACT
                or ak.endswith("refreshcode")
                or any(sub in ak for sub in VDJ_SENSITIVE_SUBSTRINGS)
                or "@" in attr_val
            ):
                if attr_val.strip():
                    redacted += 1
                el.attrib[attr_key] = ""

    dst_xml.parent.mkdir(parents=True, exist_ok=True)
    tree.write(dst_xml, encoding="utf-8", xml_declaration=True)
    if "@" in dst_xml.read_text(encoding="utf-8"):
        raise RuntimeError("Sanitization failed: '@' found in exported settings.xml")
    return redacted


def merge_restore_vdj_settings(repo_xml: Path, local_xml: Path) -> None:
    """Restore repo settings.xml while preserving existing local sensitive values."""
    local_secrets: dict[tuple[str, str], str] = {}
    if local_xml.exists():
        shutil.copy2(local_xml, local_xml.with_suffix(".xml.bak"))
        local_root = ET.parse(local_xml).getroot()
        for parent in local_root:
            for el in parent.iter():
                if el is not parent and is_vdj_sensitive(el) and el.text and el.text.strip():
                    local_secrets[(parent.tag, el.tag)] = el.text

    repo_tree = ET.parse(repo_xml)
    for parent in repo_tree.getroot():
        for el in parent.iter():
            if el is not parent:
                key = (parent.tag, el.tag)
                if key in local_secrets and is_vdj_sensitive(el):
                    el.text = local_secrets[key]

    local_xml.parent.mkdir(parents=True, exist_ok=True)
    repo_tree.write(local_xml, encoding="utf-8", xml_declaration=True)


def check_process_not_running(pattern: str, label: str, force: bool) -> None:
    """Exit if a target app is running unless --force is passed."""
    if force:
        return
    res = subprocess.run(["pgrep", "-i", pattern], capture_output=True, text=True, check=False)
    if res.returncode == 0 and res.stdout.strip():
        print(f"Error: {label} is running. Quit {label} first (or pass --force).", file=sys.stderr)
        sys.exit(1)


def sanitize_chrome_value(val: Any) -> Any:
    """Recursively drop strings containing emails or HTTP(S) URLs."""
    if isinstance(val, dict):
        out = {}
        for k, v in val.items():
            cleaned = sanitize_chrome_value(v)
            if cleaned is not None:
                out[k] = cleaned
        return out
    if isinstance(val, list):
        items = [sanitize_chrome_value(item) for item in val]
        return [item for item in items if item is not None]
    if isinstance(val, str):
        low = val.lower()
        if "@" in val or "http://" in low or "https://" in low:
            return None
        return val
    return val


def resolve_extension_name(ext_version_dir: Path, fallback_id: str) -> str:
    """Resolve Chrome extension display name from manifest.json and _locales."""
    manifest_path = ext_version_dir / "manifest.json"
    if not manifest_path.exists():
        return fallback_id
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception:
        return fallback_id

    raw_name = manifest.get("name", fallback_id)
    m = re.fullmatch(r"__MSG_([A-Za-z0-9_@]+)__", str(raw_name))
    if not m:
        return str(raw_name)

    msg_key = m.group(1)
    for locale in ("en", "en_US", "en_GB"):
        loc_file = ext_version_dir / "_locales" / locale / "messages.json"
        if not loc_file.exists():
            continue
        try:
            messages = json.loads(loc_file.read_text(encoding="utf-8"))
            for k, v in messages.items():
                if k.lower() == msg_key.lower() and isinstance(v, dict) and "message" in v:
                    return str(v["message"])
        except Exception:
            continue
    return str(raw_name)


def deep_merge(dst: dict[str, Any], src: dict[str, Any]) -> None:
    """Recursively merge src dict into dst dict in place."""
    for k, v in src.items():
        if isinstance(v, dict) and isinstance(dst.get(k), dict):
            deep_merge(dst[k], v)
        else:
            dst[k] = v


def export_home() -> None:
    for name in HOME_FILES:
        src = HOME_DIR / name
        if src.exists():
            shutil.copy2(src, REPO_DIR / name)
            print(f"Exported ~/{name}")


def import_home() -> None:
    for name in HOME_FILES:
        src = REPO_DIR / name
        if src.exists():
            dst = HOME_DIR / name
            if dst.exists():
                shutil.copy2(dst, dst.with_name(f"{name}.bak"))
            shutil.copy2(src, dst)
            print(f"Imported ~/{name}")


def export_brew() -> None:
    if shutil.which("brew") is None:
        print("Skipped Brewfile (brew not found)")
        return
    brewfile = REPO_DIR / "Brewfile"
    subprocess.run(
        ["brew", "bundle", "dump", "--force", "--file", str(brewfile)],
        check=True,
    )
    txt = brewfile.read_text(encoding="utf-8")
    if "6745342698" not in txt:
        if not txt.endswith("\n"):
            txt += "\n"
        txt += 'mas "uBlock Origin Lite", id: 6745342698\n'
        brewfile.write_text(txt, encoding="utf-8")
    print("Exported Brewfile")


def check_manual_apps() -> None:
    """Print download links for non-Homebrew apps missing from /Applications."""
    apps_file = REPO_DIR / "apps.json"
    if not apps_file.exists():
        return
    apps = json.loads(apps_file.read_text(encoding="utf-8"))
    missing = [a for a in apps if not (Path("/Applications") / a["app_bundle"]).exists()]
    if missing:
        print("Non-Homebrew apps to install manually:")
        for a in missing:
            note = f" ({a['notes']})" if a.get("notes") else ""
            print(f"  - {a['name']}: {a['url']}{note}")
    else:
        print("All tracked non-Homebrew apps are installed.")


def import_brew(run_brew: bool) -> None:
    brewfile = REPO_DIR / "Brewfile"
    if not brewfile.exists():
        return
    if run_brew:
        subprocess.run(["brew", "bundle", "--file", str(brewfile)], check=True)
        print("Installed packages from Brewfile")
    else:
        print(f"Brewfile ready: run `brew bundle --file {brewfile}` (or pass --brew)")
    check_manual_apps()


def export_vdj(vdj_dir: Path) -> None:
    if not vdj_dir.exists():
        print(f"Skipped VirtualDJ (not found: {vdj_dir})")
        return
    repo_vdj = REPO_DIR / VDJ_REL_DIR
    total = 0
    for sub in VDJ_SYNC_SUBDIRS:
        count = mirror_directory(vdj_dir / sub, repo_vdj / sub)
        total += count
        print(f"Exported VirtualDJ/{sub}: {count} file(s)")
    settings_src = vdj_dir / "settings.xml"
    if settings_src.exists():
        redacted = sanitize_vdj_settings(settings_src, repo_vdj / "settings.xml")
        print(f"Exported VirtualDJ/settings.xml (redacted {redacted} sensitive field(s))")
    print(f"VirtualDJ export complete ({total} file(s))")


def import_vdj(vdj_dir: Path, force: bool, skip_settings: bool) -> None:
    repo_vdj = REPO_DIR / VDJ_REL_DIR
    if not repo_vdj.exists():
        return
    check_process_not_running("virtualdj", "VirtualDJ", force)
    vdj_dir.mkdir(parents=True, exist_ok=True)
    total = 0
    for sub in VDJ_SYNC_SUBDIRS:
        src = repo_vdj / sub
        if src.exists():
            count = mirror_directory(src, vdj_dir / sub)
            total += count
            print(f"Imported VirtualDJ/{sub}: {count} file(s)")
    repo_settings = repo_vdj / "settings.xml"
    if not skip_settings and repo_settings.exists():
        merge_restore_vdj_settings(repo_settings, vdj_dir / "settings.xml")
        print("Imported VirtualDJ/settings.xml (preserved local login/tokens)")
    print(f"VirtualDJ import complete ({total} file(s))")


def export_chrome(chrome_dir: Path) -> None:
    if not chrome_dir.exists():
        print(f"Skipped Chrome (not found: {chrome_dir})")
        return
    repo_chrome = REPO_DIR / "chrome"
    repo_chrome.mkdir(parents=True, exist_ok=True)

    prefs_path = chrome_dir / "Preferences"
    if prefs_path.exists():
        prefs = json.loads(prefs_path.read_text(encoding="utf-8"))
        exported: dict[str, Any] = {}
        for key in sorted(CHROME_SAFE_SECTIONS):
            if key in prefs:
                cleaned = sanitize_chrome_value(prefs[key])
                if cleaned is not None:
                    exported[key] = cleaned
        for section, allowed_keys in sorted(CHROME_SAFE_SUBKEYS.items()):
            sec_val = prefs.get(section)
            if isinstance(sec_val, dict):
                sub_out = {}
                for k in sorted(allowed_keys):
                    if k in sec_val:
                        cleaned = sanitize_chrome_value(sec_val[k])
                        if cleaned is not None:
                            sub_out[k] = cleaned
                if sub_out:
                    exported[section] = sub_out
        (repo_chrome / "preferences.json").write_text(
            json.dumps(exported, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        print(f"Exported chrome/preferences.json ({len(exported)} section(s))")

    ext_root = chrome_dir / "Extensions"
    extensions = []
    if ext_root.exists():
        for ext_id in sorted(os.listdir(ext_root)):
            if ext_id == "Temp" or ext_id in CHROME_SYSTEM_EXTENSIONS:
                continue
            ext_path = ext_root / ext_id
            if not ext_path.is_dir():
                continue
            versions = sorted([d for d in ext_path.iterdir() if d.is_dir()])
            name = resolve_extension_name(versions[-1], ext_id) if versions else ext_id
            extensions.append(
                {
                    "id": ext_id,
                    "name": name,
                    "store_url": f"https://chromewebstore.google.com/detail/{ext_id}",
                }
            )
    (repo_chrome / "extensions.json").write_text(
        json.dumps(extensions, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"Exported chrome/extensions.json ({len(extensions)} extension(s))")


def import_chrome(chrome_dir: Path, force: bool) -> None:
    repo_chrome = REPO_DIR / "chrome"
    prefs_src = repo_chrome / "preferences.json"
    ext_src = repo_chrome / "extensions.json"

    if prefs_src.exists() and chrome_dir.exists():
        check_process_not_running("Google Chrome", "Google Chrome", force)
        prefs_dst = chrome_dir / "Preferences"
        if prefs_dst.exists():
            shutil.copy2(prefs_dst, prefs_dst.with_name("Preferences.bak"))
            local_prefs = json.loads(prefs_dst.read_text(encoding="utf-8"))
        else:
            local_prefs = {}
        deep_merge(local_prefs, json.loads(prefs_src.read_text(encoding="utf-8")))
        prefs_dst.write_text(json.dumps(local_prefs), encoding="utf-8")
        print("Imported Chrome Preferences (backup saved as Preferences.bak)")
    elif prefs_src.exists():
        print(f"Skipped Chrome Preferences import (launch Chrome once first so {chrome_dir} exists)")

    if ext_src.exists():
        ext_dir = chrome_dir / "Extensions"
        installed = set(os.listdir(ext_dir)) if ext_dir.exists() else set()
        missing = [
            e for e in json.loads(ext_src.read_text(encoding="utf-8")) if e["id"] not in installed
        ]
        if missing:
            print("Extensions to install from Chrome Web Store:")
            for e in missing:
                print(f"  - {e['name']}: {e['store_url']}")
        else:
            print("All tracked Chrome extensions are already installed.")


def is_seeleseek_portable_key(key: str, val: Any) -> bool:
    """Return True if a SeeleSeek plist key is safe and portable to back up."""
    if key in SEELESEEK_REDACTED_KEYS or key in SEELESEEK_SKIP_KEYS:
        return False
    low = key.lower()
    if any(sub in low for sub in SEELESEEK_SENSITIVE_SUBSTRINGS):
        return False
    if isinstance(val, str) and "@" in val:
        return False
    return key == "SeeleSeek.SharedFolders" or key.startswith("settings")


def export_seeleseek(plist_path: Path) -> None:
    """Export sanitized SeeleSeek preferences to the dotfiles repo as XML plist."""
    if not plist_path.exists():
        print(f"Skipped SeeleSeek (not found: {plist_path})")
        return
    with plist_path.open("rb") as f:
        data = plistlib.load(f)

    exported = {
        k: v for k, v in data.items() if is_seeleseek_portable_key(k, v)
    }
    dst = REPO_DIR / SEELESEEK_REL_PLIST
    dst.parent.mkdir(parents=True, exist_ok=True)
    with dst.open("wb") as f:
        plistlib.dump(exported, f, fmt=plistlib.FMT_XML, sort_keys=True)
    print(f"Exported {SEELESEEK_REL_PLIST} ({len(exported)} setting(s))")


def import_seeleseek(plist_path: Path, force: bool) -> None:
    """Restore SeeleSeek preferences via defaults import, preserving local login/bookmarks."""
    src = REPO_DIR / SEELESEEK_REL_PLIST
    if not src.exists():
        return
    check_process_not_running("seeleseek", "SeeleSeek", force)
    with src.open("rb") as f:
        exported = plistlib.load(f)

    local_data: dict[str, Any] = {}
    if plist_path.exists():
        shutil.copy2(plist_path, plist_path.with_suffix(".plist.bak"))
        with plist_path.open("rb") as f:
            local_data = plistlib.load(f)

    local_data.update(exported)
    with tempfile.NamedTemporaryFile(suffix=".plist", delete=False) as tmp:
        tmp_path = Path(tmp.name)
        plistlib.dump(local_data, tmp, fmt=plistlib.FMT_XML, sort_keys=True)
    try:
        subprocess.run(
            ["defaults", "import", SEELESEEK_DOMAIN, str(tmp_path)],
            check=True,
        )
    finally:
        tmp_path.unlink(missing_ok=True)
    print(f"Imported {SEELESEEK_DOMAIN} ({len(exported)} setting(s); local login/bookmarks preserved)")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Sync macOS dotfiles, Homebrew Brewfile, Chrome settings, and VirtualDJ config."
    )
    parser.add_argument(
        "--vdj-dir",
        type=Path,
        default=Path(os.environ.get("VDJ_DIR", str(HOME_DIR / VDJ_REL_DIR))),
    )
    parser.add_argument(
        "--chrome-dir",
        type=Path,
        default=Path(os.environ.get("CHROME_DIR", str(HOME_DIR / CHROME_REL_DIR))),
    )
    parser.add_argument(
        "--seeleseek-plist",
        type=Path,
        default=Path(os.environ.get("SEELESEEK_PLIST", str(HOME_DIR / SEELESEEK_REL_PLIST))),
    )
    sub = parser.add_subparsers(dest="command", required=True)

    for cmd_name in ("export", "push"):
        p = sub.add_parser(cmd_name)
        p.add_argument(
            "--only",
            choices=("all", "vdj", "chrome", "seeleseek", "home", "brew"),
            default="all",
        )
        if cmd_name == "push":
            p.add_argument("-m", "--message", default="Sync dotfiles")

    for cmd_name in ("import", "restore"):
        p = sub.add_parser(cmd_name)
        p.add_argument(
            "--only",
            choices=("all", "vdj", "chrome", "seeleseek", "home", "brew"),
            default="all",
        )
        p.add_argument("--force", action="store_true")
        p.add_argument("--skip-settings", action="store_true")
        p.add_argument("--brew", action="store_true", help="Run `brew bundle` during import")
        p.add_argument("--macos", action="store_true", help="Apply macOS defaults from macos.sh")

    args = parser.parse_args()
    only = args.only

    if args.command in ("export", "push"):
        if only in ("all", "home"):
            export_home()
        if only in ("all", "brew"):
            export_brew()
        if only in ("all", "vdj"):
            export_vdj(args.vdj_dir)
        if only in ("all", "chrome"):
            export_chrome(args.chrome_dir)
        if only in ("all", "seeleseek"):
            export_seeleseek(args.seeleseek_plist)
        if args.command == "push":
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
            subprocess.run(["git", "-C", str(REPO_DIR), "commit", "-m", args.message], check=True)
            subprocess.run(["git", "-C", str(REPO_DIR), "push"], check=True)
    else:
        if only in ("all", "brew"):
            import_brew(args.brew)
        if only in ("all", "home"):
            import_home()
        if only in ("all", "vdj"):
            import_vdj(args.vdj_dir, args.force, args.skip_settings)
        if only in ("all", "chrome"):
            import_chrome(args.chrome_dir, args.force)
        if only in ("all", "seeleseek"):
            import_seeleseek(args.seeleseek_plist, args.force)
        macos_script = REPO_DIR / "macos.sh"
        if only == "all" and macos_script.exists():
            if args.macos:
                subprocess.run(["bash", str(macos_script)], check=True)
            else:
                print(f"macOS defaults script ready: run {macos_script} (or pass --macos)")


if __name__ == "__main__":
    main()
