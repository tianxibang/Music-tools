"""Put a file that went to the system trash back where it was (for Undo).

Qt moves files to the trash but doesn't say where they went. Both trashes keep a record of where each file came
from, though, so the newest trashed file with that origin is found by reading them:
- Linux (freedesktop.org trash): ``Trash/info/<name>.trashinfo`` holds ``Path=`` and ``DeletionDate=``, the file
  itself is ``Trash/files/<name>``. Files on another drive go to ``<drive>/.Trash-<uid>`` or ``.Trash/<uid>``.
- Windows (Recycle Bin): ``<drive>:\\$Recycle.Bin\\<user SID>\\$I<id>.ext`` records the original path and when,
  ``$R<id>.ext`` is the file (or folder).
"""

import os
import shutil
import struct
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import unquote


def restore(path):
    """Move the most recently trashed file that came from `path` back there. Returns whether it did: not when
    the trash was emptied since, or something new already sits at `path`."""
    path = Path(path)
    if path.exists():
        return False
    found = _find_windows(path) if os.name == "nt" else _find_freedesktop(path)
    if not found:
        return False
    item, record = found
    path.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(item), str(path))
    try:
        record.unlink()
    except OSError:
        pass
    return True


# --------------------------------------------------------------------------------------------- Linux

def _trash_dirs(path):
    """The trash folders a file at `path` may have gone to: the home trash, then the ones on its drive."""
    data = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    dirs = [data / "Trash"]
    top = _mount_point(path.parent if path.parent.exists() else _existing_parent(path))
    if top is not None and hasattr(os, "getuid"):
        uid = os.getuid()
        dirs += [top / ".Trash" / str(uid), top / f".Trash-{uid}"]
    return [d for d in dirs if (d / "info").is_dir()]


def _existing_parent(path):
    p = path
    while not p.exists() and p.parent != p:
        p = p.parent
    return p


def _mount_point(path):
    p = Path(path).resolve()
    while not os.path.ismount(p) and p.parent != p:
        p = p.parent
    return p


def _find_freedesktop(path):
    want = str(path.absolute())
    best = None
    for trash in _trash_dirs(path):
        for info in (trash / "info").glob("*.trashinfo"):
            try:
                fields = dict(line.split("=", 1) for line in info.read_text("utf-8", "replace").splitlines()
                              if "=" in line)
            except (OSError, ValueError):
                continue
            origin = unquote(fields.get("Path", ""))
            if not origin.startswith("/"):       # relative to the drive the trash is on
                top = trash.parent if trash.name.startswith(".Trash-") else trash.parent.parent
                origin = str(top / origin)
            if origin != want:
                continue
            item = trash / "files" / info.name[:-len(".trashinfo")]
            if not item.exists():
                continue
            when = fields.get("DeletionDate", "")
            if best is None or when > best[0]:
                best = (when, item, info)
    return best[1:] if best else None


# --------------------------------------------------------------------------------------------- Windows

def parse_recycle_record(data):
    """(original path, deleted at as a FILETIME number) from a $I file; None if it isn't one."""
    if len(data) < 24:
        return None
    version, _size, when = struct.unpack_from("<qqq", data, 0)
    if version == 1:                         # Vista to 8.1: a fixed 260-character field
        raw = data[24:24 + 520]
    elif version == 2:                       # Windows 10 and later: the length, then the path
        if len(data) < 28:
            return None
        (n,) = struct.unpack_from("<i", data, 24)
        raw = data[28:28 + n * 2]
    else:
        return None
    text = raw.decode("utf-16-le", "replace").split("\x00", 1)[0]
    return (text, when) if text else None


def _find_windows(path):
    drive = path.absolute().drive or "C:"
    root = Path(drive + "\\") / "$Recycle.Bin"
    return newest_record([d for d in _listdir(root) if d.is_dir()], str(path.absolute()))


def newest_record(bins, original):
    """(the trashed item, its $I record) of the newest file in these Recycle Bin folders that came from
    `original`; None if there's none."""
    want = os.path.normcase(original)
    best = None
    for folder in bins:
        for rec in _listdir(folder):
            if not rec.name.startswith("$I"):
                continue
            try:
                parsed = parse_recycle_record(rec.read_bytes())
            except OSError:
                continue
            if not parsed or os.path.normcase(parsed[0]) != want:
                continue
            item = rec.with_name("$R" + rec.name[2:])
            if item.exists() and (best is None or parsed[1] > best[0]):
                best = (parsed[1], item, rec)
    return best[1:] if best else None


def _listdir(folder):
    try:
        return list(Path(folder).iterdir())
    except OSError:                          # other users' bins can't be read
        return []


def deletion_date(now=None):
    """The DeletionDate format of .trashinfo files (for tests)."""
    return (now or datetime.now()).strftime("%Y-%m-%dT%H:%M:%S")


if sys.platform == "darwin":                 # not built for macOS; Undo of removals just isn't offered there
    def restore(path):                       # noqa: F811
        return False
