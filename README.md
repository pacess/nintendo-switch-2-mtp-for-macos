# Nintendo Switch 2 Album Downloader for macOS

## How it works

macOS has no native MTP driver, so the script delegates all USB/MTP communication to libmtp (a well-maintained C library) that you install once via Homebrew. 
The Python code wraps its CLI tools with subprocess.

One-time setup

### 1. Install libmtp
brew install libmtp

### 2. On your Nintendo Switch 2:
Album  →  press (+) or options  →  USB Connection  →  MTP
(or: System Settings → Data Management → Copy to PC via USB Connection)

### 3. Plug in a USB-C cable
Running the script

#### Default: saves to ~/Downloads/Nintendo-Switch-2/
python3 ns2_transfer.py

#### Custom destination
python3 ns2_transfer.py ~/Desktop/SwitchAlbum

#### Preview what would be downloaded (no actual transfer)
python3 ns2_transfer.py --dry-run

#### Re-download everything (don't skip existing files)
python3 ns2_transfer.py --no-skip

#### Verbose mode + saves raw mtp-* output to disk for debugging
python3 ns2_transfer.py --debug

## What it does
┌──────────────────┬──────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┐
│       Step       │                                                            Detail                                                            │
├──────────────────┼──────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┤
│ Dependency check │ Verifies mtp-detect, mtp-files, mtp-folders, mtp-getfile are on PATH                                                         │
├──────────────────┼──────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┤
│ Device detection │ Runs mtp-detect, checks for Nintendo vendor ID 057e                                                                          │
├──────────────────┼──────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┤
│ Folder scan      │ Runs mtp-folders, parses all folder IDs + parent IDs to reconstruct the full tree                                            │
├──────────────────┼──────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┤
│ File scan        │ Runs mtp-files, filters for .jpg/.png/.mp4/.mov/ etc., reads size & parent folder                                            │
├──────────────────┼──────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┤
│ Download         │ Calls mtp-getfile <id> <local_path> per file, skips files whose size already matches, cleans up partial downloads on failure │
├──────────────────┼──────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┤
│ Folder structure │ Mirror of the Switch album hierarchy is recreated under your destination folder (e.g. Album/2025/05/04/)                     │
└──────────────────┴──────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┘

Return codes

- 0 — all files downloaded (or nothing to do)
- 1 — one or more files failed (script keeps going and reports them at the end)
