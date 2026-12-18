"""Keep Microsoft AutoUpdate available for manual updates from Terminal."""

import argparse
import json
import plistlib
import shutil
import subprocess
import sys
from pathlib import Path

DOMAIN = "com.microsoft.autoupdate2"
SETTINGS = {
    "HowToCheck": "Manual",
    "IgnoreUIOpenAfterInstall": True,
    "DisableOptInNotification": True,
    "UpdateReadyReminderIntervalInHours": 168,
}
HERE = Path(__file__).resolve().parent
BACKUP = Path.home() / "Library/Application Support/dotfiles/mau-before.json"


def preferences():
    return plistlib.loads(subprocess.check_output(["defaults", "export", DOMAIN, "-"]))


def matches_command(dest):
    return (
        dest.name in ("ms-check", "ms-update")
        and not dest.is_symlink()
        and dest.is_file()
        and dest.read_bytes() == (HERE / dest.name).read_bytes()
    )


def configure(undo=False):
    if sys.platform != "darwin":
        raise SystemExit("Microsoft AutoUpdate setup requires macOS.")
    current = preferences()
    if undo:
        if not BACKUP.exists():
            raise SystemExit("No previous Microsoft AutoUpdate settings saved.")
        saved = json.loads(BACKUP.read_text())
        target = saved["preferences"]
        commands = [Path(name) for name in saved["commands"]]
    else:
        target = SETTINGS
        commands = []
        if shutil.which("brew"):
            prefix = subprocess.check_output(["brew", "--prefix"], text=True).strip()
            for name in ("ms-check", "ms-update"):
                dest = Path(prefix) / "bin" / name
                if matches_command(dest):
                    continue
                if dest.is_symlink() or dest.exists() or shutil.which(name):
                    raise SystemExit(f"Existing command {name} would conflict. Leaving it alone.")
                commands.append(dest)
        else:
            print("Homebrew missing. Run ./microsoft/ms-check and ./microsoft/ms-update directly.")

        # Retain the original values across repeated restores.
        saved = json.loads(BACKUP.read_text()) if BACKUP.exists() else {
            "preferences": {key: current.get(key) for key in SETTINGS},
            "commands": [],
        }
        saved["commands"] = sorted(set(saved["commands"]).union(map(str, commands)))
        BACKUP.parent.mkdir(parents=True, exist_ok=True)
        BACKUP.write_text(json.dumps(saved, indent=2) + "\n")

    for dest in commands:
        if undo:
            if matches_command(dest):
                dest.unlink()
        else:
            with dest.open("xb") as output:
                output.write((HERE / dest.name).read_bytes())
            dest.chmod(0o755)

    for key in SETTINGS:
        value = target[key]
        if current.get(key) == value and type(current.get(key)) is type(value):
            continue
        if value is None:
            subprocess.run(["defaults", "delete", DOMAIN, key], check=True)
        else:
            flag = {str: "-string", bool: "-bool", int: "-int"}[type(value)]
            subprocess.run(["defaults", "write", DOMAIN, key, flag, str(value)], check=True)

    actual = preferences()
    if any(actual.get(key) != target[key] for key in SETTINGS):
        raise SystemExit(f"Check Microsoft AutoUpdate preferences. Backup kept at {BACKUP}")
    if undo:
        BACKUP.unlink()
        print("Restored previous Microsoft AutoUpdate preferences.")
    else:
        print("Microsoft AutoUpdate is in manual mode. Run ms-check and ms-update regularly.")
        print("In System Settings > Notifications, turn off Microsoft Update Assistant or Microsoft AutoUpdate if listed.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--undo", action="store_true", help="Restore settings and remove installed commands")
    configure(parser.parse_args().undo)
