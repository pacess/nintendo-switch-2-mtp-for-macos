#!/usr/bin/env python3
"""
Nintendo Switch 2 MTP Transfer Tool for macOS
Downloads all images and videos from Nintendo Switch 2 to your Mac.

Requirements:
    brew install libmtp

Setup on Nintendo Switch 2:
    1. Connect to Mac via USB-C cable
    2. Navigate to: Album > (press + button or options) > USB Connection
       OR: System Settings > Data Management > Copy to PC via USB Connection
    3. Select MTP (not MSC)
    4. Run this script

Usage:
    python3 ns2_transfer.py                         # save to ~/Downloads/Nintendo-Switch-2
    python3 ns2_transfer.py ~/Desktop/SwitchAlbum   # save to custom folder
    python3 ns2_transfer.py --no-skip               # re-download existing files
    python3 ns2_transfer.py --dry-run               # preview without downloading
    python3 ns2_transfer.py --debug                 # verbose output + save raw MTP logs
"""

import argparse
import logging
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

# ── Logging ────────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger(__name__)

# ── Media type filters ─────────────────────────────────────────────────────
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".tiff", ".webp"}
VIDEO_EXT = {".mp4", ".mov", ".avi", ".mkv", ".webm", ".3gp", ".m4v"}
MEDIA_EXT = IMAGE_EXT | VIDEO_EXT


# ── Data classes ───────────────────────────────────────────────────────────

class MTPFolder:
    def __init__(self, folder_id: int, name: str, parent_id: int, storage_id: str):
        self.folder_id = folder_id
        self.name = name
        self.parent_id = parent_id
        self.storage_id = storage_id

    def __repr__(self) -> str:
        return f"MTPFolder(id={self.folder_id}, name={self.name!r}, parent={self.parent_id})"


class MTPFile:
    def __init__(
        self,
        file_id: int,
        name: str,
        parent_id: int,
        storage_id: str,
        size: int,
        filetype: str,
    ):
        self.file_id = file_id
        self.name = name
        self.parent_id = parent_id
        self.storage_id = storage_id
        self.size = size
        self.filetype = filetype

    @property
    def ext(self) -> str:
        return Path(self.name).suffix.lower()

    @property
    def is_media(self) -> bool:
        return self.ext in MEDIA_EXT

    @property
    def is_image(self) -> bool:
        return self.ext in IMAGE_EXT

    @property
    def is_video(self) -> bool:
        return self.ext in VIDEO_EXT

    def __repr__(self) -> str:
        return f"MTPFile(id={self.file_id}, name={self.name!r}, parent={self.parent_id})"


# ── Core MTP interface ─────────────────────────────────────────────────────

class NintendoSwitchMTP:
    """Wraps libmtp CLI tools to talk to a Nintendo Switch 2 over MTP."""

    # Nintendo's USB vendor ID
    NINTENDO_VID = "057e"

    def __init__(self, debug: bool = False):
        self.debug = debug
        self.folders: Dict[int, MTPFolder] = {}
        self.files: Dict[int, MTPFile] = {}
        self._folder_path_cache: Dict[int, Path] = {}

    # ── Dependency / device checks ─────────────────────────────────────────

    def check_dependencies(self) -> bool:
        """Verify libmtp CLI tools are on PATH."""
        needed = ["mtp-detect", "mtp-files", "mtp-folders", "mtp-getfile"]
        missing = [t for t in needed if not shutil.which(t)]
        if missing:
            log.error("Missing libmtp tools: %s", ", ".join(missing))
            log.error("Install with:  brew install libmtp")
            log.error("Then re-run this script.")
            return False
        return True

    def detect_device(self) -> bool:
        """Return True if an MTP device (ideally a Switch) is connected."""
        try:
            result = subprocess.run(
                ["mtp-detect"],
                capture_output=True,
                text=True,
                timeout=15,
            )
        except subprocess.TimeoutExpired:
            log.error("mtp-detect timed out — is the device connected?")
            return False

        combined = (result.stdout + result.stderr).lower()

        if self.debug:
            log.debug("mtp-detect stdout:\n%s", result.stdout)
            log.debug("mtp-detect stderr:\n%s", result.stderr)

        if self.NINTENDO_VID in combined or "nintendo" in combined:
            log.info("Nintendo Switch 2 detected.")
            return True
        if "device" in combined or "mtp" in combined:
            log.info("MTP device detected (vendor not confirmed as Nintendo).")
            return True

        log.error("No MTP device found.")
        log.error("Please check:")
        log.error("  1. USB-C cable is securely connected to both Mac and Switch 2")
        log.error("  2. Switch 2 is awake and on the Album / USB Connection screen")
        log.error("  3. USB connection mode is set to MTP (not MSC / charging-only)")
        return False

    # ── Raw MTP command runner ─────────────────────────────────────────────

    def _run(self, cmd: List[str], timeout: int = 120) -> Optional[str]:
        """Run an mtp-* command and return stdout, or None on error."""
        if self.debug:
            log.debug("Running: %s", " ".join(cmd))
        try:
            result = subprocess.run(
                cmd, capture_output=True, text=True, timeout=timeout
            )
        except subprocess.TimeoutExpired:
            log.error("Command timed out: %s", " ".join(cmd))
            return None
        except Exception as exc:
            log.error("Command error (%s): %s", " ".join(cmd), exc)
            return None

        if self.debug and result.stderr:
            log.debug("stderr: %s", result.stderr.strip())

        return result.stdout

    # ── Folder loading & parsing ───────────────────────────────────────────

    def load_folders(self) -> bool:
        """Fetch and parse the folder tree from the device."""
        log.info("Reading folder structure from device …")
        raw = self._run(["mtp-folders"], timeout=60)
        if raw is None:
            return False
        if self.debug:
            _save_debug("mtp_folders_raw.txt", raw)
        self.folders = self._parse_folders(raw)
        log.info("Found %d folder(s).", len(self.folders))
        return True

    @staticmethod
    def _parse_folders(raw: str) -> Dict[int, MTPFolder]:
        """
        Parse output from `mtp-folders`.

        Nintendo Switch 2 outputs a simple tab-separated format:
            folder_id\\tgame_name

        Standard libmtp outputs one block per folder (fallback):
            Folder ID: 1
            \\tFolder name: Album
            \\tParent folder ID: 0
            \\tStorage ID: 0x00010001
        """
        folders: Dict[int, MTPFolder] = {}

        # ── Try tab-separated format first ───────────────────────────────
        for line in raw.splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            m = re.match(r"(\d+)\t(.+)", stripped)
            if m:
                fid = int(m.group(1))
                name = m.group(2).strip()
                folders[fid] = MTPFolder(
                    folder_id=fid,
                    name=name,
                    parent_id=0,
                    storage_id="0x00010001",
                )

        if folders:
            return folders

        # ── Fall back to standard libmtp multi-line block format ─────────
        cur: Dict = {}

        def _commit(c: Dict) -> None:
            fid = c.get("id")
            if fid is not None:
                folders[fid] = MTPFolder(
                    folder_id=fid,
                    name=c.get("name", f"Folder_{fid}"),
                    parent_id=c.get("parent_id", 0),
                    storage_id=c.get("storage_id", "0x00010001"),
                )

        for line in raw.splitlines():
            stripped = line.strip()

            m = re.match(r"Folder\s+ID:\s*(\d+)", stripped, re.IGNORECASE)
            if m:
                _commit(cur)
                cur = {"id": int(m.group(1))}
                continue
            if not cur:
                continue

            m = re.match(r"Folder\s+name:\s*(.+)", stripped, re.IGNORECASE)
            if m:
                cur["name"] = m.group(1).strip()
                continue

            m = re.match(
                r"Parent\s+(?:folder\s+)?(?:ID|#):\s*(\d+)", stripped, re.IGNORECASE
            )
            if m:
                cur["parent_id"] = int(m.group(1))
                continue

            m = re.match(r"Storage\s+ID:\s*(\S+)", stripped, re.IGNORECASE)
            if m:
                cur["storage_id"] = m.group(1)
                continue

        _commit(cur)
        return folders

    # ── File loading & parsing ─────────────────────────────────────────────

    def load_files(self) -> bool:
        """Fetch and parse the file list from the device."""
        log.info("Reading file list from device (may take a moment) …")
        raw = self._run(["mtp-files"], timeout=180)
        if raw is None:
            return False
        if self.debug:
            _save_debug("mtp_files_raw.txt", raw)
        all_files = self._parse_files(raw)
        self.files = {fid: f for fid, f in all_files.items() if f.is_media}
        log.info(
            "Found %d media file(s): %d image(s), %d video(s).",
            len(self.files),
            sum(1 for f in self.files.values() if f.is_image),
            sum(1 for f in self.files.values() if f.is_video),
        )
        return True

    @staticmethod
    def _parse_files(raw: str) -> Dict[int, MTPFile]:
        """
        Parse output from `mtp-files`.

        libmtp format (from examples/files.c):
            File ID: 12
            \\tFilename: example.jpg
            \\tFile size 1048576 (0x...) bytes
            \\tParent ID: 5
            \\tStorage ID: 0x00010001
            \\tFiletype: JPEG file
        """
        files: Dict[int, MTPFile] = {}
        cur: Dict = {}

        def _commit(c: Dict) -> None:
            fid = c.get("id")
            if fid is not None:
                files[fid] = MTPFile(
                    file_id=fid,
                    name=c.get("name", f"file_{fid}"),
                    parent_id=c.get("parent_id", 0),
                    storage_id=c.get("storage_id", "0x00010001"),
                    size=c.get("size", 0),
                    filetype=c.get("filetype", ""),
                )

        for line in raw.splitlines():
            stripped = line.strip()

            # Start of a new file block
            m = re.match(r"File\s+ID:\s*(\d+)", stripped, re.IGNORECASE)
            if m:
                _commit(cur)
                cur = {"id": int(m.group(1))}
                continue
            if not cur:
                continue

            m = re.match(r"Filename:\s*(.+)", stripped, re.IGNORECASE)
            if m:
                cur["name"] = m.group(1).strip()
                continue

            # "File size 1048576 (0x...) bytes"
            m = re.match(r"File\s+size\s+(\d+)", stripped, re.IGNORECASE)
            if m:
                cur["size"] = int(m.group(1))
                continue

            m = re.match(
                r"Parent\s+(?:folder\s+|object\s+|ID\s+|#\s*)?(?:ID|#)?:?\s*(\d+)",
                stripped,
                re.IGNORECASE,
            )
            if m and "parent_id" not in cur:
                cur["parent_id"] = int(m.group(1))
                continue

            m = re.match(r"Storage\s+ID:\s*(\S+)", stripped, re.IGNORECASE)
            if m:
                cur["storage_id"] = m.group(1)
                continue

            m = re.match(r"Filetype:\s*(.+)", stripped, re.IGNORECASE)
            if m:
                cur["filetype"] = m.group(1).strip()
                continue

        _commit(cur)
        return files

    # ── Path resolution ────────────────────────────────────────────────────

    def folder_path(self, folder_id: int) -> Path:
        """Recursively build the local relative path for a folder ID."""
        if folder_id in self._folder_path_cache:
            return self._folder_path_cache[folder_id]

        # Root (or unknown) folder → current dir
        if folder_id == 0 or folder_id not in self.folders:
            self._folder_path_cache[folder_id] = Path(".")
            return Path(".")

        folder = self.folders[folder_id]
        parent = self.folder_path(folder.parent_id)
        path = parent / folder.name
        self._folder_path_cache[folder_id] = path
        return path

    def dest_for(self, mtp_file: MTPFile, base: Path) -> Path:
        """Absolute destination path on the Mac for a given MTP file.

        Files are saved into a subdirectory named after the game
        (the immediate parent folder of the file).
        """
        game_folder = self.folders.get(mtp_file.parent_id)
        game_name = game_folder.name if game_folder else "Unknown"
        return base / game_name / mtp_file.name

    # ── Download ───────────────────────────────────────────────────────────

    def download_file(self, mtp_file: MTPFile, dest: Path) -> bool:
        """Download one file. Returns True on success."""
        dest.parent.mkdir(parents=True, exist_ok=True)
        result = subprocess.run(
            ["mtp-getfile", str(mtp_file.file_id), str(dest)],
            capture_output=True,
            text=True,
            timeout=600,  # large videos can be slow
        )
        ok = result.returncode == 0 and dest.exists() and dest.stat().st_size > 0
        if not ok and dest.exists():
            dest.unlink(missing_ok=True)  # remove partial download
        return ok

    def download_all(
        self,
        base: Path,
        skip_existing: bool = True,
        dry_run: bool = False,
    ) -> Tuple[int, int, int]:
        """
        Download all media files into *base*, preserving folder hierarchy.

        Returns (downloaded, skipped, failed).
        """
        base.mkdir(parents=True, exist_ok=True)
        downloaded = skipped = failed = 0
        total = len(self.files)

        log.info("Starting download of %d file(s) → %s", total, base)
        print()

        for idx, (_, mtp_file) in enumerate(self.files.items(), start=1):
            dest = self.dest_for(mtp_file, base)
            size_mb = mtp_file.size / (1024 * 1024)
            pct = idx / total * 100

            folder_path = mtp_file.parent_id
            label = mtp_file.name[:44]
            print(
                f"\r[{idx:4d}/{total}] ({pct:5.1f}%)  {label:<44}  {size_mb:7.2f} MB",
                end="",
                flush=True,
            )

            if dry_run:
                downloaded += 1
                continue

            if skip_existing and dest.exists():
                if dest.stat().st_size == mtp_file.size:
                    skipped += 1
                    continue
                # Size mismatch → re-download
                log.debug("\nRe-downloading (size mismatch): %s", mtp_file.name)

            ok = self.download_file(mtp_file, dest)
            if ok:
                downloaded += 1
            else:
                failed += 1
                log.warning(
                    "\nFailed to download: %s (ID %d)", mtp_file.name, mtp_file.file_id
                )

        print()  # finish progress line
        return downloaded, skipped, failed


# ── Helpers ────────────────────────────────────────────────────────────────

def fmt_size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024:
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} PB"


def _save_debug(filename: str, content: str) -> None:
    path = Path(filename)
    path.write_text(content, encoding="utf-8")
    log.debug("Raw MTP output saved to %s", path.resolve())


# ── CLI entry point ────────────────────────────────────────────────────────

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="ns2_transfer.py",
        description="Download images & videos from Nintendo Switch 2 via MTP on macOS.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python3 ns2_transfer.py
  python3 ns2_transfer.py ~/Desktop/SwitchAlbum
  python3 ns2_transfer.py ~/Pictures/Switch --no-skip
  python3 ns2_transfer.py --dry-run

Requirements:
  brew install libmtp

Nintendo Switch 2 setup:
  1. Connect via USB-C cable
  2. Album > USB Connection  (or System Settings > Data Management > Copy to PC via USB)
  3. Choose MTP mode
  4. Run this script
""",
    )
    p.add_argument(
        "destination",
        nargs="?",
        default=str(Path.home() / "Downloads" / "Nintendo-Switch-2"),
        metavar="DESTINATION",
        help="Local folder to save files into (default: ~/Downloads/Nintendo-Switch-2)",
    )
    p.add_argument(
        "--no-skip",
        action="store_true",
        help="Re-download files that already exist locally",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="List files that would be downloaded without actually downloading",
    )
    p.add_argument(
        "--debug",
        action="store_true",
        help="Enable verbose logging and save raw MTP output to disk",
    )
    return p


def main() -> int:
    args = build_parser().parse_args()

    if args.debug:
        logging.getLogger().setLevel(logging.DEBUG)

    dest = Path(args.destination).expanduser().resolve()
    skip_existing = not args.no_skip

    print("=" * 62)
    print("  Nintendo Switch 2 — MTP Transfer Tool for macOS")
    print("=" * 62)
    if args.dry_run:
        print("  *** DRY RUN — no files will be downloaded ***")
        print("=" * 62)
    print(f"  Destination : {dest}")
    print(f"  Skip existing: {'yes' if skip_existing else 'no'}")
    print()

    ns2 = NintendoSwitchMTP(debug=args.debug)

    if not ns2.check_dependencies():
        return 1

    if not ns2.detect_device():
        return 1

    if not ns2.load_folders():
        log.error("Could not read folder list from device.")
        return 1

    if not ns2.load_files():
        log.error("Could not read file list from device.")
        return 1

    if not ns2.files:
        log.info("No media files found on the device.")
        return 0

    # Summary before download
    total_size = sum(f.size for f in ns2.files.values())
    print()
    print(f"  Ready to download:")
    print(f"    Files  : {len(ns2.files)}")
    print(f"    Images : {sum(1 for f in ns2.files.values() if f.is_image)}")
    print(f"    Videos : {sum(1 for f in ns2.files.values() if f.is_video)}")
    print(f"    Total  : {fmt_size(total_size)}")
    print()

    if not args.dry_run:
        try:
            answer = input("  Start download? [Y/n]: ").strip().lower()
        except (KeyboardInterrupt, EOFError):
            print("\n  Cancelled.")
            return 0
        if answer == "n":
            print("  Cancelled.")
            return 0

    start = datetime.now()
    downloaded, skipped, failed = ns2.download_all(
        dest,
        skip_existing=skip_existing,
        dry_run=args.dry_run,
    )
    elapsed = (datetime.now() - start).total_seconds()

    print()
    print("=" * 62)
    if args.dry_run:
        print(f"  DRY RUN complete — {downloaded} file(s) would be downloaded.")
    else:
        print("  Transfer complete!")
        print(f"    Downloaded : {downloaded}")
        print(f"    Skipped    : {skipped}  (already up-to-date)")
        print(f"    Failed     : {failed}")
        print(f"    Time       : {elapsed:.1f}s")
        print(f"    Saved to   : {dest}")
    print("=" * 62)

    return 1 if failed > 0 else 0


if __name__ == "__main__":
    sys.exit(main())
