"""Changes that follower computers send to the main PC, applied here.

Each change names the version of the file it was made on (expect: the file's SHA-256 at the last sync).
When the file here is no longer that version, the change is refused with Stale, like a rejected git push:
the device merges what changed here first, then sends it again.

- new tags, cover or lyrics: the device sends the file's new head (see audiofile); the file here is rebuilt
  from it and its own audio, which must stay the same. For a library song, the changes are carried over to
  its copy in the Opus export.
- a move or rename: the song moves here too, with its .lrc file, Opus copy and playlist entries.
- a whole file: an Opus copy made on the device, an .lrc file, a playlist, or a song whose audio was
  replaced. New songs for the library go through the inbox instead, which files them by this PC's rules.
- a removal: waits in Deletions until you approve it here.
"""

import hashlib
import json
import os
import threading
import time
import uuid
from pathlib import Path

from .. import lyrics, tags
from ..jobs import Context
from ..util import AUDIO_EXTS, export_path_for, trash as util_trash
from . import audiofile
from .library import safe_join
from .merge import song_tags
from .security import state_dir

FILE_EXTS = AUDIO_EXTS | {".lrc", ".mlrc", ".m3u8", ".m3u"}     # .mlrc: lyrics files from another app
MAX_HEAD = 64 * 1024 * 1024     # tags with a big cover and word-synced lyrics


class Stale(Exception):
    """The file here isn't the version the change was made on. current: its SHA-256 now ("" when missing)."""

    def __init__(self, current, message="Changed on the main PC since the last sync: merge first"):
        super().__init__(message)
        self.current = current


class Refused(Exception):
    """A change that can't be applied (a message the device can show)."""


def _roots(library, opus):
    """The library and export folders as real paths, like the ones safe_join returns."""
    return Path(library).resolve(), Path(opus).resolve()


def _sha(path, hashes=None):
    if not path.is_file():
        return ""
    return hashes.get(path) if hashes else audiofile.hashes(path)[0]


def _check(path, expect, hashes):
    cur = _sha(path, hashes)
    if cur != (expect or ""):
        raise Stale(cur)


def _read(stream, size, limit, out):
    """Copy size bytes of stream into the file out. Returns their SHA-256."""
    if not 0 <= size <= limit:
        raise Refused("Too large")
    h = hashlib.sha256()
    left = size
    with open(out, "wb") as f:
        while left > 0:
            chunk = stream.read(min(1 << 20, left))
            if not chunk:
                raise Refused("The upload was cut off")
            f.write(chunk)
            h.update(chunk)
            left -= len(chunk)
    return h.hexdigest()


def _drain(stream, size):
    """Read a refused request's body, so the connection stays usable."""
    while size > 0 and (chunk := stream.read(min(1 << 20, size))):
        size -= len(chunk)


def _result(path, hashes):
    st = path.stat()
    return {"sha256": _sha(path, hashes), "size": st.st_size, "mtime": int(st.st_mtime)}


def carry_to_export(path, before, after, library, opus, lyrics_mode="embed"):
    """A library song's tags changed from before to after (song_tags): make the same changes to its Opus copy."""
    library, opus = _roots(library, opus)
    try:
        o = export_path_for(path, library, opus)
    except ValueError:
        return
    if not o.exists() or o == Path(path):
        return
    fields = {k: v for k, v in after.items() if k not in ("lyrics", "cover") and before.get(k, "") != v}
    fields.update({k: "" for k in before if k not in after and k not in ("lyrics", "cover")})
    if fields:
        tags.write_tags(o, fields)
    if after.get("lyrics", "") != before.get("lyrics", ""):
        lyrics.save_one(o, after.get("lyrics", ""), lyrics_mode)
    if after.get("cover", "") != before.get("cover", "") and (pic := tags.get_picture(path)):
        tags.set_picture(o, *pic)


def apply_head(root, rel, stream, size, expect, library, opus, hashes=None, lyrics_mode="embed"):
    """New tags, cover and lyrics for a file (its new head, from stream). Returns
    {"sha256", "size", "mtime", "changed": [fields]}."""
    library, opus = _roots(library, opus)
    base = Path(library if root == "library" else opus)
    path = safe_join(base, rel)
    if not path or not path.is_file():
        _drain(stream, size)
        raise Stale("", "Not on the main PC any more")
    tmp = path.with_name(f".incoming-{path.name}")       # keeps the extension: hashes() goes by it
    head = path.with_name(f".{path.name}.head")
    try:
        _read(stream, size, MAX_HEAD, head)
        _check(path, expect, hashes)
        before = song_tags(path)
        old_audio = audiofile.hashes(path)[1]
        audiofile.rebuild(path, head.read_bytes(), tmp)
        if not old_audio or audiofile.hashes(tmp)[1] != old_audio:
            raise Refused("That would change the audio, not just the tags")
        os.replace(tmp, path)
    finally:
        for p in (tmp, head):
            if p.exists():
                p.unlink()
    after = song_tags(path)
    if root == "library":
        carry_to_export(path, before, after, library, opus, lyrics_mode)
    return {**_result(path, hashes), "changed": sorted(k for k in set(before) | set(after)
                                                       if before.get(k, "") != after.get(k, ""))}


def apply_move(root, src_rel, dst_rel, expect, library, opus, hashes=None):
    """Move or rename a file. A library song takes its .lrc file, Opus copy and playlist entries along.
    Asking again after it was done (e.g. for the Opus copy, which moved along with its song) is fine."""
    library, opus = _roots(library, opus)
    base = Path(library if root == "library" else opus)
    src, dst = safe_join(base, src_rel), safe_join(base, dst_rel)
    if not src or not dst:
        raise Refused("Bad path")
    if not src.exists() and dst.is_file() and _sha(dst, hashes) == expect:
        return {**_result(dst, hashes), "already": True}
    if not src.is_file():
        raise Stale("", "Not on the main PC any more")
    _check(src, expect, hashes)
    if dst.exists() and dst.resolve() != src.resolve():
        raise Refused(f"There's another file at {dst_rel} on the main PC")
    if root == "library":
        from ..organize import apply_moves
        done = apply_moves(_Quiet(), [(src, dst)], library=library, opus=opus)
        if src not in done:
            raise Refused("The main PC couldn't move it")
    else:
        dst.parent.mkdir(parents=True, exist_ok=True)
        os.replace(src, dst)
        lyrics.move_sidecar(src, dst)
        _remove_empty_parents(src.parent, base)
    return _result(dst, hashes)


def _remove_empty_parents(folder, stop):
    folder, stop = Path(folder), Path(stop)
    while folder != stop and folder.is_relative_to(stop):
        try:
            folder.rmdir()
        except OSError:
            return
        folder = folder.parent


class _Quiet(Context):
    def log(self, msg, level="info"):
        pass


def receive_file(root, rel, stream, size, sha256, expect, library, opus, hashes=None, trash=None):
    """A whole file from a device: an Opus copy it made, an .lrc file, a playlist, or a song whose audio was
    replaced (expect = the version it replaces; "" = there must be none yet). The old version goes to the trash."""
    library, opus = _roots(library, opus)
    base = Path(library if root == "library" else opus)
    path = safe_join(base, rel)
    if not path or path.suffix.lower() not in FILE_EXTS:
        _drain(stream, size)
        raise Refused("Only music, lyrics and playlist files can be sent")
    if root == "library" and not expect and path.suffix.lower() in AUDIO_EXTS:
        _drain(stream, size)
        raise Refused("New songs go through the inbox, which files them by the main PC's rules")
    if len(sha256 or "") != 64:
        _drain(stream, size)
        raise Refused("Missing sha256")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.incoming")
    try:
        got = _read(stream, size, 4 * 1024 ** 3, tmp)
        if got != sha256.lower():
            raise Refused("The file got damaged on the way (checksum mismatch)")
        _check(path, expect, hashes)
        if path.exists():
            (trash or util_trash)(path)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()
    return _result(path, hashes)


class Deletions:
    """Removals asked for by devices. They wait for your OK here: approving one moves the file (and, for a
    library song, its Opus copy and .lrc file) to the trash; refusing it keeps the file, and the device gets
    it back with its next sync."""

    def __init__(self, path=None, trash=None):
        self.path = Path(path or state_dir() / "deletions.json")
        self.trash = trash or util_trash
        self._lock = threading.Lock()
        try:
            self.items = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.items = []

    def _save(self):
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps(self.items, indent=1), encoding="utf-8")
        os.replace(tmp, self.path)

    def request(self, device, device_name, root, rel, sha256):
        """Ask for a removal. Returns (request, new). Asking again for the same file returns the waiting one."""
        with self._lock:
            for it in self.items:
                if (it["device"], it["root"], it["path"], it["state"]) == (device, root, rel, "waiting"):
                    return dict(it), False
            it = {"id": uuid.uuid4().hex, "device": device, "device_name": device_name, "root": root,
                  "path": rel, "sha256": sha256, "time": time.time(), "state": "waiting"}
            self.items.append(it)
            self._save()
            return dict(it), True

    def waiting(self):
        with self._lock:
            return [dict(it) for it in self.items if it["state"] == "waiting"]

    def for_device(self, device):
        with self._lock:
            return [dict(it) for it in self.items if it["device"] == device]

    def decide(self, item_id, approve, library, opus):
        """Approve (remove the file) or refuse a request. Returns the request, or None when there's no such
        waiting request."""
        with self._lock:
            it = next((i for i in self.items if i["id"] == item_id and i["state"] == "waiting"), None)
            if not it:
                return None
            it["state"], it["decided"] = ("approved" if approve else "refused"), time.time()
            self._save()
        trashed = []
        if approve:
            library, opus = _roots(library, opus)
            base = Path(library if it["root"] == "library" else opus)
            path = safe_join(base, it["path"])
            if path and path.exists():
                extra = []
                if it["root"] == "library":
                    try:
                        extra.append(export_path_for(path, library, opus))
                    except ValueError:
                        pass
                for p in [path, *extra]:
                    for q in (p, *lyrics.all_sidecars(p)):
                        if q.exists() and self.trash(q) is not False:
                            trashed.append(str(q))
                _remove_empty_parents(path.parent, base)
        return {**it, "trashed": trashed}

    def reopen(self, ids):
        """Undo a decision: the requests wait for one again (their files were put back first)."""
        with self._lock:
            for it in self.items:
                if it["id"] in ids and it["state"] in ("approved", "refused"):
                    it["state"] = "waiting"
                    it.pop("decided", None)
            self._save()

    def forget(self, device):
        """A device was unpaired: its waiting requests go."""
        with self._lock:
            self.items = [i for i in self.items if not (i["device"] == device and i["state"] == "waiting")]
            self._save()

    def tidy(self, days=30):
        """Decided requests are kept a while (so the device learns the answer), then dropped."""
        with self._lock:
            cut = time.time() - days * 86400
            self.items = [i for i in self.items if i["state"] == "waiting" or i.get("decided", 0) > cut]
            self._save()
