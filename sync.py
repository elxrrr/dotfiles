#!/usr/bin/env python3
"""Sync macOS dotfiles, Dock layout, Homebrew Brewfile, Chrome, IINA, SeeleSeek, and VirtualDJ config."""

from __future__ import annotations

import argparse
import datetime
import json
import os
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

REPO_DIR = Path(__file__).resolve().parent
HOME_DIR = Path.home()

HOME_FILES = [".gitconfig", ".zprofile", ".codex/AGENTS.md"]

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

DOCK_DOMAIN = "com.apple.dock"
DOCK_REL_PLIST = Path("Library/Preferences/com.apple.dock.plist")
DOCK_CONFIG_FILE = "dock.json"
DOCK_SPACER_TYPES = {"spacer-tile", "small-spacer-tile", "flex-spacer-tile"}
DOCK_FOLDER_OPTS = ("arrangement", "displayas", "showas", "preferreditemsize")
DOCK_SAFE_SETTINGS = (
    "autohide",
    "autohide-delay",
    "autohide-time-modifier",
    "tilesize",
    "magnification",
    "largesize",
    "orientation",
    "mineffect",
    "minimize-to-application",
    "show-recents",
    "static-only",
    "showhidden",
    "launchanim",
    "enable-spring-load-actions-on-all-items",
    "mru-spaces",
    "expose-group-apps",
    "wvous-tl-corner",
    "wvous-tl-modifier",
    "wvous-tr-corner",
    "wvous-tr-modifier",
    "wvous-bl-corner",
    "wvous-bl-modifier",
    "wvous-br-corner",
    "wvous-br-modifier",
)

IINA_DOMAIN = "com.colliderli.iina"
IINA_REL_PLIST = Path("Library/Preferences/com.colliderli.iina.plist")
IINA_INPUT_CONF_REL_DIR = Path("Library/Application Support/com.colliderli.iina/input_conf")
IINA_SKIP_PREFIXES = (
    "NS",
    "Apple",
    "WebKit",
    "com.apple.",
    "SUHas",
    "SULast",
    "SUUpdate",
    "MainWindowLast",
    "iinaLastPlayed",
)
IINA_SKIP_EXACT = {"lastPlayedFilePath", "lastPlayedFilePosition"}
IINA_SENSITIVE_SUBSTRINGS = (
    "password",
    "token",
    "secret",
    "apikey",
    "api_key",
    "auth",
    "cookie",
    "session",
    "username",
    "account",
    "email",
    "lastplayed",
    "recentfile",
    "lastroot",
    "window frame",
    "windowframe",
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
            dst = REPO_DIR / name
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            print(f"Exported ~/{name}")


def import_home() -> None:
    for name in HOME_FILES:
        src = REPO_DIR / name
        if src.exists():
            dst = HOME_DIR / name
            dst.parent.mkdir(parents=True, exist_ok=True)
            if dst.exists():
                shutil.copy2(dst, dst.with_name(dst.name + ".bak"))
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


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Stop redirects so Location headers can be inspected without downloading the body."""

    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> None:
        return None


def _http_get_text(url: str, headers: dict[str, str] | None = None, timeout: int = 30) -> str:
    req_headers = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Safari/605.1.15"}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, headers=req_headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def resolve_github_release_asset(app: dict[str, Any]) -> tuple[str, str, str]:
    """Resolve the latest GitHub release asset URL, filename, and tag for an app."""
    repo = app["github"]
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "dotfiles-sync",
    }
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"

    release = json.loads(
        _http_get_text(f"https://api.github.com/repos/{repo}/releases/latest", headers=headers)
    )
    tag = str(release.get("tag_name") or "latest")
    asset_re = re.compile(app.get("asset_regex") or r"\.(pkg|dmg|zip)$", re.IGNORECASE)
    exclude_re = re.compile(app.get("exclude_regex") or r"(dSYMs|\.sha256$)", re.IGNORECASE)

    for asset in release.get("assets") or []:
        name = str(asset.get("name") or "")
        url = str(asset.get("browser_download_url") or "")
        if not name or not url:
            continue
        if exclude_re.search(name):
            continue
        if asset_re.search(name):
            return url, name, tag

    raise RuntimeError(f"No matching macOS release asset found in {repo} ({tag})")


def resolve_virtualdj_beta(app: dict[str, Any]) -> tuple[str, str, str]:
    """Resolve the latest VirtualDJ macOS Early Access/beta .pkg URL and build label."""
    build_page_url = app.get("url") or "https://virtualdj.com/download/build.html"
    html = _http_get_text(build_page_url)

    select_match = re.search(r'<select[^>]*name=["\']build["\'][^>]*>([\s\S]*?)</select>', html, re.IGNORECASE)
    if not select_match:
        raise RuntimeError(f"Could not find build selector at {build_page_url}")

    options = re.findall(
        r'<option[^>]*value=["\'](\d+)["\'][^>]*>([^<]+)</option>',
        select_match.group(1),
        re.IGNORECASE,
    )
    if not options:
        raise RuntimeError(f"No build options found at {build_page_url}")

    chosen_build, chosen_label = next(
        ((b, lbl.strip()) for b, lbl in options if "early access" in lbl.lower() or "beta" in lbl.lower()),
        (options[0][0], options[0][1].strip()),
    )

    redirect_url = f"https://virtualdj.com/download/mac/{chosen_build}"
    opener = urllib.request.build_opener(_NoRedirectHandler())
    req = urllib.request.Request(
        redirect_url,
        headers={"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Safari/605.1.15"},
    )
    location: str | None = None
    try:
        with opener.open(req, timeout=30) as resp:
            location = resp.headers.get("Location") or resp.geturl()
    except urllib.error.HTTPError as err:
        if err.code in (301, 302, 303, 307, 308):
            location = err.headers.get("Location")
        else:
            raise

    if not location:
        raise RuntimeError(f"VirtualDJ did not return a download redirect for build {chosen_build}")

    pkg_url = urllib.parse.urljoin(redirect_url, location)
    filename = Path(urllib.parse.urlparse(pkg_url).path).name or f"install_virtualdj_b{chosen_build}_mac.pkg"
    return pkg_url, filename, chosen_label


def resolve_app_download(app: dict[str, Any]) -> tuple[str, str, str]:
    """Dispatch app download URL resolution by configured source type."""
    source = app.get("source")
    if source == "github_release":
        return resolve_github_release_asset(app)
    if source == "virtualdj_beta":
        return resolve_virtualdj_beta(app)
    raise RuntimeError(f"Unsupported app source for {app.get('name')}: {source!r}")


def download_file(url: str, dst: Path, timeout: int = 180) -> None:
    """Stream url to dst on disk."""
    req = urllib.request.Request(url, headers={"User-Agent": "dotfiles-sync"})
    with urllib.request.urlopen(req, timeout=timeout) as resp, dst.open("wb") as out:
        while True:
            chunk = resp.read(65536)
            if not chunk:
                break
            out.write(chunk)


def install_app_bundle(src_app: Path, app_bundle: str) -> None:
    """Copy a .app bundle into /Applications, using sudo if needed."""
    dst_app = Path("/Applications") / app_bundle
    needs_sudo = not os.access("/Applications", os.W_OK) or (dst_app.exists() and not os.access(dst_app, os.W_OK))
    prefix = ["sudo"] if needs_sudo else []

    if dst_app.exists():
        subprocess.run([*prefix, "rm", "-rf", str(dst_app)], check=True)
    subprocess.run([*prefix, "ditto", str(src_app), str(dst_app)], check=True)


def _find_app_bundle(root_dir: Path, app_bundle: str) -> Path:
    exact = [p for p in root_dir.rglob(app_bundle) if p.is_dir() and "__MACOSX" not in p.parts]
    if exact:
        return exact[0]
    fallback = [p for p in root_dir.rglob("*.app") if p.is_dir() and "__MACOSX" not in p.parts]
    if fallback:
        return fallback[0]
    raise RuntimeError(f"Could not find {app_bundle} inside {root_dir}")


def install_downloaded_artifact(artifact: Path, app_bundle: str) -> None:
    """Install a downloaded .pkg, .zip, or .dmg into /Applications."""
    suffix = artifact.suffix.lower()
    if suffix == ".pkg":
        subprocess.run(["sudo", "installer", "-pkg", str(artifact), "-target", "/"], check=True)
        return

    if suffix == ".zip":
        extract_dir = artifact.parent / "extracted"
        extract_dir.mkdir(parents=True, exist_ok=True)
        subprocess.run(["ditto", "-x", "-k", str(artifact), str(extract_dir)], check=True)
        src_app = _find_app_bundle(extract_dir, app_bundle)
        install_app_bundle(src_app, app_bundle)
        return

    if suffix == ".dmg":
        proc = subprocess.run(
            ["hdiutil", "attach", str(artifact), "-nobrowse", "-quiet", "-plist"],
            capture_output=True,
            check=True,
        )
        info = plistlib.loads(proc.stdout)
        mount_point = next(
            (Path(ent["mount-point"]) for ent in info.get("system-entities", []) if ent.get("mount-point")),
            None,
        )
        if mount_point is None:
            raise RuntimeError(f"Failed to determine mount point for {artifact.name}")
        try:
            src_app = _find_app_bundle(mount_point, app_bundle)
            install_app_bundle(src_app, app_bundle)
        finally:
            subprocess.run(["hdiutil", "detach", str(mount_point), "-quiet"], check=False)
        return

    raise RuntimeError(f"Unsupported installer format: {artifact.name}")


def check_manual_apps() -> None:
    """Print download links for non-Homebrew apps missing from /Applications."""
    apps_file = REPO_DIR / "apps.json"
    if not apps_file.exists():
        return
    apps = json.loads(apps_file.read_text(encoding="utf-8"))
    missing = [a for a in apps if not (Path("/Applications") / a["app_bundle"]).exists()]
    if missing:
        print("Non-Homebrew apps to install (pass --apps to download & install automatically):")
        for a in missing:
            note = f" ({a['notes']})" if a.get("notes") else ""
            print(f"  - {a['name']}: {a['url']}{note}")
    else:
        print("All tracked non-Homebrew apps are installed.")


def install_apps(force: bool, dry_run: bool) -> None:
    """Download and install apps listed in apps.json (missing ones, or all with --force)."""
    apps_file = REPO_DIR / "apps.json"
    if not apps_file.exists():
        return
    apps = json.loads(apps_file.read_text(encoding="utf-8"))

    for app in apps:
        name = app["name"]
        app_bundle = app["app_bundle"]
        installed_path = Path("/Applications") / app_bundle
        if installed_path.exists() and not force:
            print(f"Already installed: {name} (pass --force to reinstall/update)")
            continue

        url, filename, version_label = resolve_app_download(app)
        if dry_run:
            print(f"[dry-run] Would download & install {name} ({version_label}): {url}")
            continue

        with tempfile.TemporaryDirectory() as tmpdir:
            artifact = Path(tmpdir) / filename
            print(f"Downloading {name} ({version_label})...")
            download_file(url, artifact)
            print(f"Installing {name}...")
            install_downloaded_artifact(artifact, app_bundle)
            print(f"Installed {name} ({version_label})")


def import_brew(run_brew: bool) -> None:
    brewfile = REPO_DIR / "Brewfile"
    if not brewfile.exists():
        return
    if run_brew:
        subprocess.run(["brew", "bundle", "--file", str(brewfile)], check=True)
        print("Installed packages from Brewfile")
    else:
        print(f"Brewfile ready: run `brew bundle --file {brewfile}` (or pass --brew)")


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


def load_domain_plist(domain: str, plist_path: Path, default_plist_path: Path) -> dict[str, Any] | None:
    """Load preferences from live cfprefsd via `defaults export` or from plist_path."""
    if plist_path == default_plist_path:
        res = subprocess.run(
            ["defaults", "export", domain, "-"],
            capture_output=True,
            check=False,
        )
        if res.returncode == 0 and res.stdout:
            return plistlib.loads(res.stdout)
    if plist_path.exists():
        with plist_path.open("rb") as f:
            return plistlib.load(f)
    return None


def _normalize_dock_path(cfurl: str) -> str:
    """Convert a Dock tile _CFURLString into a portable POSIX path."""
    parsed = urllib.parse.urlparse(cfurl)
    path = urllib.parse.unquote(parsed.path) if parsed.scheme == "file" else cfurl
    if len(path) > 1:
        path = path.rstrip("/")
    cryptex_prefix = "/System/Volumes/Preboot/Cryptexes/App/System/Applications/"
    if path.startswith(cryptex_prefix):
        app_name = Path(path).name
        if (Path("/Applications") / app_name).exists():
            path = f"/Applications/{app_name}"
    home_str = str(HOME_DIR)
    if path == home_str:
        return "~"
    if path.startswith(home_str + "/"):
        return "~" + path[len(home_str) :]
    return path


def _dock_tile_to_entry(tile: dict[str, Any], include_folder_opts: bool = False) -> dict[str, Any] | None:
    """Convert a com.apple.dock persistent tile dict into a portable dock.json entry."""
    tile_type = tile.get("tile-type")
    if tile_type in DOCK_SPACER_TYPES:
        return {"type": tile_type}

    tile_data = tile.get("tile-data") or {}
    cfurl = (tile_data.get("file-data") or {}).get("_CFURLString")
    if not cfurl:
        return None

    entry: dict[str, Any] = {
        "type": tile_type or "file-tile",
        "path": _normalize_dock_path(str(cfurl)),
    }
    if tile_data.get("file-label"):
        entry["label"] = str(tile_data["file-label"])
    if include_folder_opts:
        for opt in DOCK_FOLDER_OPTS:
            if opt in tile_data:
                entry[opt] = tile_data[opt]
    return entry


def _entry_to_dock_tile(entry: dict[str, Any]) -> dict[str, Any] | None:
    """Convert a dock.json entry back into a com.apple.dock tile dict."""
    tile_type = entry.get("type", "file-tile")
    if tile_type in DOCK_SPACER_TYPES:
        return {"tile-type": tile_type, "tile-data": {}}

    raw_path = entry.get("path", "")
    if not raw_path:
        return None
    target = Path(raw_path).expanduser()
    if not target.exists():
        print(f"Skipped missing Dock item: {raw_path}")
        return None

    url = f"file://{urllib.parse.quote(str(target), safe='/')}"
    if target.is_dir() and not url.endswith("/"):
        url += "/"

    tile_data: dict[str, Any] = {
        "file-data": {
            "_CFURLString": url,
            "_CFURLStringType": 15,
        }
    }
    for opt in DOCK_FOLDER_OPTS:
        if opt in entry:
            tile_data[opt] = entry[opt]
    return {"tile-type": tile_type, "tile-data": tile_data}


def export_dock(dock_plist: Path) -> None:
    """Export Dock app layout, folders/others, and safe settings to dock.json."""
    data = load_domain_plist(DOCK_DOMAIN, dock_plist, HOME_DIR / DOCK_REL_PLIST)
    if data is None:
        print(f"Skipped Dock (not found: {dock_plist})")
        return

    settings = {k: data[k] for k in sorted(DOCK_SAFE_SETTINGS) if k in data}
    apps = [
        entry
        for tile in data.get("persistent-apps", [])
        if (entry := _dock_tile_to_entry(tile, include_folder_opts=False)) is not None
    ]
    others = [
        entry
        for tile in data.get("persistent-others", [])
        if (entry := _dock_tile_to_entry(tile, include_folder_opts=True)) is not None
    ]

    payload = {
        "settings": settings,
        "apps": apps,
        "others": others,
    }
    (REPO_DIR / DOCK_CONFIG_FILE).write_text(
        json.dumps(payload, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"Exported {DOCK_CONFIG_FILE} ({len(apps)} app(s), {len(others)} other(s), {len(settings)} setting(s))")


def import_dock(dock_plist: Path) -> None:
    """Restore Dock layout and settings from dock.json and restart Dock."""
    src = REPO_DIR / DOCK_CONFIG_FILE
    if not src.exists():
        return

    cfg = json.loads(src.read_text(encoding="utf-8"))
    if dock_plist.exists():
        shutil.copy2(dock_plist, dock_plist.with_suffix(".plist.bak"))
    local_data = load_domain_plist(DOCK_DOMAIN, dock_plist, HOME_DIR / DOCK_REL_PLIST) or {}

    apps = [
        tile
        for entry in cfg.get("apps", [])
        if (tile := _entry_to_dock_tile(entry)) is not None
    ]
    others = [
        tile
        for entry in cfg.get("others", [])
        if (tile := _entry_to_dock_tile(entry)) is not None
    ]

    local_data["persistent-apps"] = apps
    local_data["persistent-others"] = others
    for k, v in cfg.get("settings", {}).items():
        local_data[k] = v

    with tempfile.NamedTemporaryFile(suffix=".plist", delete=False) as tmp:
        tmp_path = Path(tmp.name)
        plistlib.dump(local_data, tmp, fmt=plistlib.FMT_XML, sort_keys=True)
    try:
        subprocess.run(["defaults", "import", DOCK_DOMAIN, str(tmp_path)], check=True)
    finally:
        tmp_path.unlink(missing_ok=True)
    subprocess.run(["killall", "Dock"], check=False)
    print(f"Imported {DOCK_CONFIG_FILE} ({len(apps)} app(s), {len(others)} other(s))")


def _contains_sensitive_iina_value(val: Any) -> bool:
    """Return True if an IINA preference value contains paths, URLs, emails, or timestamps."""
    if isinstance(val, datetime.datetime):
        return True
    if isinstance(val, bytes):
        return val.startswith(b"book") or b"/Users/" in val or b"Mobile Documents" in val
    if isinstance(val, str):
        low = val.lower()
        return (
            "@" in val
            or "http://" in low
            or "https://" in low
            or "/Users/" in val
            or "Mobile Documents" in val
        )
    if isinstance(val, list):
        return any(_contains_sensitive_iina_value(item) for item in val)
    if isinstance(val, dict):
        return any(_contains_sensitive_iina_value(v) for v in val.values())
    return False


def is_iina_portable_key(key: str, val: Any) -> bool:
    """Return True if an IINA plist key is safe and portable to back up."""
    if key in IINA_SKIP_EXACT or key.startswith(IINA_SKIP_PREFIXES):
        return False
    low = key.lower()
    if any(sub in low for sub in IINA_SENSITIVE_SUBSTRINGS):
        return False
    if _contains_sensitive_iina_value(val):
        return False
    return True


def export_iina(plist_path: Path, input_conf_dir: Path) -> None:
    """Export sanitized IINA preferences and custom keybindings to the dotfiles repo."""
    data = load_domain_plist(IINA_DOMAIN, plist_path, HOME_DIR / IINA_REL_PLIST)
    if data is None:
        print(f"Skipped IINA (not found: {plist_path})")
        return

    exported = {k: v for k, v in data.items() if is_iina_portable_key(k, v)}
    dst = REPO_DIR / IINA_REL_PLIST
    dst.parent.mkdir(parents=True, exist_ok=True)
    with dst.open("wb") as f:
        plistlib.dump(exported, f, fmt=plistlib.FMT_XML, sort_keys=True)

    conf_count = mirror_directory(input_conf_dir, REPO_DIR / IINA_INPUT_CONF_REL_DIR)
    extra = f", {conf_count} input_conf file(s)" if conf_count else ""
    print(f"Exported {IINA_REL_PLIST} ({len(exported)} setting(s){extra})")


def import_iina(plist_path: Path, input_conf_dir: Path, force: bool) -> None:
    """Restore IINA preferences and custom keybindings, preserving local window/history state."""
    src = REPO_DIR / IINA_REL_PLIST
    repo_input_conf = REPO_DIR / IINA_INPUT_CONF_REL_DIR
    if not src.exists() and not repo_input_conf.exists():
        return

    check_process_not_running("^IINA$", "IINA", force)
    imported_settings = 0
    if src.exists():
        with src.open("rb") as f:
            exported = plistlib.load(f)
        if plist_path.exists():
            shutil.copy2(plist_path, plist_path.with_suffix(".plist.bak"))
        local_data = load_domain_plist(IINA_DOMAIN, plist_path, HOME_DIR / IINA_REL_PLIST) or {}
        local_data.update(exported)
        with tempfile.NamedTemporaryFile(suffix=".plist", delete=False) as tmp:
            tmp_path = Path(tmp.name)
            plistlib.dump(local_data, tmp, fmt=plistlib.FMT_XML, sort_keys=True)
        try:
            subprocess.run(["defaults", "import", IINA_DOMAIN, str(tmp_path)], check=True)
        finally:
            tmp_path.unlink(missing_ok=True)
        imported_settings = len(exported)

    conf_count = 0
    if repo_input_conf.exists():
        conf_count = mirror_directory(repo_input_conf, input_conf_dir)

    extra = f", {conf_count} input_conf file(s)" if conf_count else ""
    print(f"Imported {IINA_DOMAIN} ({imported_settings} setting(s){extra})")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Sync macOS dotfiles, Dock layout, Homebrew Brewfile, Chrome, IINA, SeeleSeek, and VirtualDJ config."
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
    parser.add_argument(
        "--dock-plist",
        type=Path,
        default=Path(os.environ.get("DOCK_PLIST", str(HOME_DIR / DOCK_REL_PLIST))),
    )
    parser.add_argument(
        "--iina-plist",
        type=Path,
        default=Path(os.environ.get("IINA_PLIST", str(HOME_DIR / IINA_REL_PLIST))),
    )
    parser.add_argument(
        "--iina-input-conf-dir",
        type=Path,
        default=Path(os.environ.get("IINA_INPUT_CONF_DIR", str(HOME_DIR / IINA_INPUT_CONF_REL_DIR))),
    )
    sub = parser.add_subparsers(dest="command", required=True)

    for cmd_name in ("export", "push"):
        p = sub.add_parser(cmd_name)
        p.add_argument(
            "--only",
            choices=("all", "vdj", "chrome", "seeleseek", "iina", "dock", "home", "brew"),
            default="all",
        )
        if cmd_name == "push":
            p.add_argument("-m", "--message", default="Sync dotfiles")

    for cmd_name in ("import", "restore"):
        p = sub.add_parser(cmd_name)
        p.add_argument(
            "--only",
            choices=("all", "vdj", "chrome", "seeleseek", "iina", "dock", "home", "brew", "apps", "microsoft"),
            default="all",
        )
        p.add_argument("--force", action="store_true")
        p.add_argument("--skip-settings", action="store_true")
        p.add_argument("--brew", action="store_true", help="Run `brew bundle` during import")
        p.add_argument("--apps", action="store_true", help="Download and install apps from apps.json (seeleseek, RemoveMacAI, VirtualDJ beta)")
        p.add_argument("--dry-run", action="store_true", help="Resolve app download URLs without downloading or installing")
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
        if only in ("all", "iina"):
            export_iina(args.iina_plist, args.iina_input_conf_dir)
        if only in ("all", "dock"):
            export_dock(args.dock_plist)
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
        if only in ("all", "apps"):
            if args.apps:
                install_apps(args.force, args.dry_run)
            else:
                check_manual_apps()
        if only in ("all", "home"):
            import_home()
        if only in ("all", "vdj"):
            import_vdj(args.vdj_dir, args.force, args.skip_settings)
        if only in ("all", "chrome"):
            import_chrome(args.chrome_dir, args.force)
        if only in ("all", "seeleseek"):
            import_seeleseek(args.seeleseek_plist, args.force)
        if only in ("all", "iina"):
            import_iina(args.iina_plist, args.iina_input_conf_dir, args.force)
        if only == "microsoft" or (only == "all" and args.macos):
            if args.dry_run:
                print("Would set Microsoft AutoUpdate to manual and add ms-check and ms-update")
            else:
                subprocess.run([sys.executable, str(REPO_DIR / "microsoft/setup.py")], check=True)
        macos_script = REPO_DIR / "macos.sh"
        if only == "all" and macos_script.exists():
            if args.macos:
                subprocess.run(["bash", str(macos_script)], check=True)
            else:
                print(f"macOS defaults script ready: run {macos_script} (or pass --macos)")
        if only in ("all", "dock"):
            import_dock(args.dock_plist)


if __name__ == "__main__":
    main()
