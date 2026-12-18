# dotfiles

My macOS dotfiles, Dock layout, Homebrew Brewfile, Chrome, IINA, SeeleSeek, and VirtualDJ configs.

## Usage

```bash
# Export configs/Brewfile from this Mac and push to GitHub
python3 sync.py push

# Full restore on a new Mac (Homebrew packages + direct-download apps + macOS settings)
python3 sync.py restore --brew --apps --macos

# Download/update seeleseek, RemoveMacAI, and the latest VirtualDJ Early Access beta
python3 sync.py restore --only apps --apps --force

# Preview resolved download URLs without downloading or installing
python3 sync.py restore --only apps --apps --force --dry-run
```

## Codex workspace preference

The home sync includes `~/.codex/AGENTS.md`. It asks Codex to keep work under `~/projects` so that build files stay out of iCloud Drive. The app can still create a default workspace for projectless chats. No other Codex files are included.

## Microsoft AutoUpdate

After installing Office, run this from the repo to configure only the updater.

```bash
python3 sync.py restore --only microsoft
```

A full restore with `--macos` also runs this setup. It switches Microsoft
AutoUpdate (MAU) to manual app updates, hides the post-install window and
opt-in prompt, and sets the Office update reminder interval to seven days.
MAU can still update itself. Its background services stay enabled.

- `ms-check` lists available updates.
- `ms-update` requests installation of all available MAU updates. Save your work
  and close Office apps first. Run these regularly for security fixes.

Setup installs both commands in Homebrew’s bin directory. Without Homebrew,
run `./microsoft/ms-check` and `./microsoft/ms-update` from the repo.
On each Mac, check **System Settings → Notifications** and turn off notifications
for **Microsoft Update Assistant** and **Microsoft AutoUpdate** if listed.

Run `python3 microsoft/setup.py --undo` to restore the four original preferences
and remove the unchanged commands installed by this setup. The backup stays
on that Mac in `~/Library/Application Support/dotfiles/mau-before.json`.
Notification switches are separate.
