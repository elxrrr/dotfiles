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
