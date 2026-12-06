# virtualdj-config

Synced VirtualDJ lists, custom controller mappings, folder filters, and sanitized preferences.

## What's synced
- `MyLists/` — VirtualDJ playlists and folder structures (`.vdjfolder` + `order` files)
- `Mappers/` — Custom MIDI/controller mappings
- `Folders/Filters/` — Smart folder filter definitions
- `Pads/` & `Sideview/` — Custom pad pages and sideview lists (when present)
- `settings.xml` — VirtualDJ settings, automatically sanitized on export

## Privacy & exclusions
- `license.dat`, `database.xml`, `Cache/`, `History/`, `Backup/`, and `systemreport_session.txt` are excluded via `.gitignore` and never copied by `sync.py`.
- `sync.py export` strips `internetLogin`, `*RefreshCode`, passwords, secrets, tokens, broadcast keys, and any value containing `@` from `settings.xml`.
- `sync.py import` preserves your existing local login and refresh tokens when restoring `settings.xml` (and creates `settings.xml.bak`).

## Usage

```bash
# Export current VirtualDJ config/lists into this repo (without committing)
./sync.py export

# Export, commit, and push updates to GitHub
./sync.py push -m "Update mix lists"

# Restore lists, mappers, and settings back into VirtualDJ (quit VirtualDJ first)
./sync.py import
```

Override the VirtualDJ directory if needed via `VDJ_DIR=/path/to/VirtualDJ ./sync.py ...` or `--vdj-dir`.
