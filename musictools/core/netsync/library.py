"""What the server offers (the Opus export as a manifest) and what it takes in (the inbox).

Inbox flow for a FLAC sent from a phone:
  received -> (already in the library?) duplicate | imported -> converting -> ready | failed
The phone downloads the Opus once it's ready, deletes its own FLAC, then acknowledges the item.
"""

import hashlib
import hmac
import json
import os
import shutil
import threading
import time
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path

from .. import convert, tags
from ..jobs import Context
from ..util import AUDIO_EXTS, converts_to_opus, export_path_for, safe_filename, trash as util_trash
from . import audiofile
from .security import state_dir

ACCEPTED = AUDIO_EXTS
MAX_UPLOAD = 2 * 1024 ** 3


def safe_join(root, rel):
    """root/rel, or None if rel tries to leave root (.., absolute paths, symlinks out)."""
    root = Path(root).resolve()
    if not rel or rel.startswith(("/", "\\")) or "\\" in rel or "\x00" in rel:
        return None
    path = (root / rel).resolve()
    return path if path.is_relative_to(root) and path != root else None


def manifest(root, hashes=None):
    """Every file under root (the Opus export, or the library for computers that mirror it) with size and
    mtime, plus its SHA-256 when hashes (a HashCache) already knows it. Hidden files and folders and
    unfinished files are left out."""
    root = Path(root)
    files = []
    if root.is_dir():
        for p in sorted(root.rglob("*")):
            rel = p.relative_to(root)
            if p.is_file() and not p.name.endswith(".part") and not any(x.startswith(".") for x in rel.parts):
                st = p.stat()
                f = {"path": p.relative_to(root).as_posix(), "size": st.st_size, "mtime": int(st.st_mtime)}
                if hashes is not None and (sha := hashes.known(p, st)):
                    f["sha256"] = sha
                    if audio := hashes.known_audio(p, st):
                        f["audio"] = audio
                files.append(f)
    return files


def sha256_file(path, check=None):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
            if check:
                check()
    return h.hexdigest()


class Reports:
    """What each device found when it last checked its copy of the music against this PC, and which devices
    were asked to check every file at their next sync. Kept in the state folder."""
    LISTS = ("repaired", "damaged", "missing", "restored")
    LIMIT = 100         # paths kept per list; the counts stay exact

    def __init__(self):
        self.path = state_dir() / "reports.json"
        self.lock = threading.Lock()
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        self.reports = data.get("reports", {})
        self.requested = set(data.get("requested", []))

    def _save(self):
        data = json.dumps({"reports": self.reports, "requested": sorted(self.requested)})
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(data, encoding="utf-8")
        os.replace(tmp, self.path)

    def request(self, device):
        with self.lock:
            self.requested.add(device)
            self._save()

    def wants_full(self, device):
        with self.lock:
            return device in self.requested

    def add(self, device, report):
        """Store a device's report (checked and trimmed: it comes from the network)."""
        def num(k):
            v = report.get(k, 0)
            return v if isinstance(v, int) and v >= 0 else 0
        clean = {k: num(k) for k in ("songs", "ok", "new", "checked")}
        clean["full"] = bool(report.get("full"))
        clean["time"] = time.time()
        for k in self.LISTS:
            v = report.get(k)
            paths = [p for p in v if isinstance(p, str)][:self.LIMIT] if isinstance(v, list) else []
            clean[k] = [p[:400] for p in paths]
            clean[f"{k}_count"] = max(num(f"{k}_count"), len(paths))
        with self.lock:
            self.reports[device] = clean
            if clean["full"]:
                self.requested.discard(device)
            self._save()
        return clean

    def get(self, device):
        with self.lock:
            return self.reports.get(device)

    def forget(self, device):
        with self.lock:
            self.reports.pop(device, None)
            self.requested.discard(device)
            self._save()


def describe_report(r):
    """One line for a report: 'All 742 songs OK' or '3 missing, 1 damaged (2 repaired)'."""
    if not r:
        return "Not checked yet"
    bad = [f"{r[k + '_count']} {k}" for k in ("missing", "damaged") if r.get(k + "_count")]
    fixed = r.get("repaired_count", 0)
    if bad:
        text = ", ".join(bad) + (f" ({fixed} repaired)" if fixed else "")
    else:
        text = f"All {r.get('songs', 0):,} songs OK" + (f", {fixed} repaired" if fixed else "")
    return text + (" · every file checked" if r.get("full") else "")


class HashCache:
    """Checksums of the files the server offers: the SHA-256 of each file and of its audio part (see audiofile).
    Devices check what they download against them, and keep tag-only changes cheap. Hashing the whole library
    takes a while, so they're remembered by path, size and modification time (in the state folder) and
    filled in the background; the manifest lists only the ones known so far.

    The same records catch damage on this PC: a file whose content changed while its size and time didn't
    wasn't edited, the disk changed it. Spot-checks re-read a few files every hour (verify_all re-reads
    all of them); when the audio changed and the file no longer decodes cleanly, it's marked damaged: its
    good checksum is kept (so no device takes the damaged copy), it isn't served, and a device that still
    has the good copy can send it back (restore)."""

    SPOT_EVERY = 3600           # seconds between spot-checks
    SPOT_SHARE = 50             # each spot-check re-reads 1/50 of the files (at least 10)

    def __init__(self, name="hashes.json", on_change=None):
        self.path = state_dir() / name
        self.lock = threading.Lock()
        self.dirty = False
        self.worker = None
        self.last_spot = 0.0
        self.on_change = on_change or (lambda what: None)
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        if "files" not in data:     # the first version kept only {path: [size, mtime_ns, sha]}
            data = {"files": data}
        self.data = {k: v for k, v in data["files"].items() if isinstance(v, list) and len(v) >= 3}
        self.damaged = data.get("damaged", {})

    @staticmethod
    def _key(st):
        return [st.st_size, st.st_mtime_ns]

    @staticmethod
    def _k(path):
        """The record's name: the file's real path, however it was reached."""
        return os.path.realpath(path)

    def _entry(self, path, st=None):
        st = st or Path(path).stat()
        with self.lock:
            e = self.data.get(self._k(path))
        return e if e and e[:2] == self._key(st) and len(e) >= 5 else None

    def known(self, path, st=None):
        e = self._entry(path, st)
        return e[2] if e else ""

    def known_audio(self, path, st=None):
        e = self._entry(path, st)
        return e[3] if e else ""

    def get(self, path, check=None):
        """The file's SHA-256, hashing it now if it isn't known (or changed since)."""
        path = Path(path)
        st = path.stat()
        if sha := self.known(path, st):
            return sha
        sha, audio = audiofile.hashes(path, check)
        if self._key(path.stat()) == self._key(st):     # not changed while we read it
            with self.lock:
                self.data[self._k(path)] = [*self._key(st), sha, audio, time.time()]
                self.dirty = True
        return sha

    def is_damaged(self, path):
        with self.lock:
            return self._k(path) in self.damaged

    def verify(self, path):
        """Read a known file again. Returns "ok", "changed" (a real edit: its new checksums are taken) or
        "damaged" (the audio changed by itself and doesn't decode cleanly any more)."""
        path, k = Path(path), self._k(path)
        with self.lock:
            e = self.data.get(k)
        if not e or k in self.damaged:
            return "ok"
        st = path.stat()
        sha, audio = audiofile.hashes(path)
        if sha == e[2]:
            with self.lock:
                e[4:] = [time.time()]
                self.dirty = True
            return "ok"
        same_time = e[:2] == self._key(st)
        if same_time and audio and audio != e[3] and (err := decode_error(path)):
            with self.lock:
                self.damaged[k] = {"sha256": e[2], "size": e[0], "mtime_ns": e[1], "found": time.time(),
                                           "error": err}
                self.dirty = True
            self.save()
            self.on_change("damaged")
            return "damaged"
        # Edited (a new time or size), or edited by a tool that keeps the old time: tags only, or it still
        # decodes cleanly. Take the new version.
        with self.lock:
            self.data[k] = [*self._key(st), sha, audio, time.time()]
            self.dirty = True
        return "changed"

    def restore(self, path, stream, size):
        """Put back a damaged file from a device's good copy. The copy must match the checksum the file had
        before it was damaged. Returns True when the file was restored."""
        path, k = Path(path), self._k(path)
        with self.lock:
            d = self.damaged.get(k)
        if not d or size != d["size"]:
            return False
        tmp = path.with_name(f".{path.name}.restore")
        h = hashlib.sha256()
        try:
            with open(tmp, "wb") as f:
                left = size
                while left > 0 and (chunk := stream.read(min(1 << 20, left))):
                    f.write(chunk)
                    h.update(chunk)
                    left -= len(chunk)
            if left or h.hexdigest() != d["sha256"]:
                return False
            os.utime(tmp, ns=(d["mtime_ns"], d["mtime_ns"]))    # as it was: nothing changed for the devices
            os.replace(tmp, path)
        finally:
            if tmp.exists():
                tmp.unlink()
        with self.lock:
            self.damaged.pop(k, None)
            self.data[k] = [d["size"], d["mtime_ns"], d["sha256"], audiofile.hashes(path)[1], time.time()]
            self.dirty = True
        self.save()
        self.on_change("damaged")
        return True

    def forget_damage(self, path):
        """The user dealt with it (e.g. replaced the file): stop treating it as damaged."""
        with self.lock:
            self.damaged.pop(self._k(path), None)
            self.data.pop(self._k(path), None)
            self.dirty = True
        self.save()
        self.on_change("damaged")

    def save(self):
        with self.lock:
            if not self.dirty:
                return
            data = json.dumps({"files": self.data, "damaged": self.damaged}, separators=(",", ":"))
            self.dirty = False
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(data, encoding="utf-8")
        os.replace(tmp, self.path)

    def _spot_check(self, stop, everything=False, progress=None):
        with self.lock:
            entries = sorted((e[4], k) for k, e in self.data.items() if len(e) >= 5 and k not in self.damaged)
        if not everything:
            entries = entries[:max(10, len(entries) // self.SPOT_SHARE)]
        counts = {"ok": 0, "changed": 0, "damaged": 0}
        for i, (_, k) in enumerate(entries, 1):
            if stop and stop.is_set():
                break
            try:
                counts[self.verify(k)] += 1
            except OSError:
                continue
            if progress:
                progress(i, len(entries))
            if i % 50 == 0:
                self.save()
        self.save()
        return counts

    def verify_all(self, stop=None, progress=None):
        """Re-read every known file now (the "Check this PC's files" button). Returns the counts."""
        return self._spot_check(stop, everything=True, progress=progress)

    def fill(self, roots, stop=None):
        """Hash every file under roots that isn't known yet, then spot-check a few known ones (at most once an
        hour), in a background thread (one at a time)."""
        if self.worker and self.worker.is_alive():
            return
        roots = [Path(r) for r in roots]

        def work():
            done = 0
            for root in roots:
                for f in manifest(root):
                    if stop and stop.is_set():
                        break
                    try:
                        if not self.known(root / f["path"]):
                            self.get(root / f["path"])
                            done += 1
                    except OSError:
                        continue
                    if done and done % 50 == 0:
                        self.save()
            # forget files that are gone, so the cache doesn't grow forever
            with self.lock:
                for k in [k for k in self.data if not os.path.exists(k)]:
                    del self.data[k]
                    self.dirty = True
                for k in [k for k in self.damaged if not os.path.exists(k)]:
                    del self.damaged[k]
                    self.dirty = True
            self.save()
            if time.time() - self.last_spot >= self.SPOT_EVERY and not (stop and stop.is_set()):
                self.last_spot = time.time()
                self._spot_check(stop)

        self.worker = threading.Thread(target=work, daemon=True, name="hash-cache")
        self.worker.start()


def decode_error(path):
    """The first error ffmpeg reports while decoding a file with all its checksums checked, or "" when it
    plays cleanly (or there's no ffmpeg to ask)."""
    import subprocess
    from ..util import NO_WINDOW, find_tool
    ffmpeg = find_tool("ffmpeg")
    if not ffmpeg:
        return ""
    p = subprocess.run([ffmpeg, "-nostdin", "-v", "error", "-err_detect", "crccheck+bitstream", "-i", str(path),
                        "-map", "0:a", "-f", "null", "-"], capture_output=True, creationflags=NO_WINDOW)
    err = p.stderr.decode("utf-8", "replace").strip()
    return err.splitlines()[0] if err else ("" if p.returncode == 0 else f"ffmpeg exited with {p.returncode}")


def flac_md5(path):
    """The audio checksum stored in the FLAC header: same music = same value, whatever the tags."""
    try:
        from mutagen.flac import FLAC
        md5 = FLAC(path).info.md5_signature
        return f"{md5:032x}" if md5 else ""
    except Exception:
        return ""


@dataclass
class Item:
    id: str
    device: str
    name: str
    sha256: str
    state: str = "receiving"
    detail: str = ""
    library_path: str = ""     # relative to the library
    opus_path: str = ""        # relative to the Opus export: what the phone should download
    created: float = 0


class _InboxContext(Context):
    """Quiet while importing an upload; errors go to the server log."""
    def __init__(self, log):
        super().__init__()
        self._log, self.error = log, ""

    def log(self, msg, level="info"):
        if level == "error":
            self.error = msg.strip()
            self._log(msg.strip(), "error")


class Inbox:
    """Receives uploads into a staging folder, then imports and converts them one at a time."""

    def __init__(self, settings, log=None, folder=None, trash=None):
        self.settings = settings
        self.trash = trash or util_trash
        self.folder = Path(folder or state_dir() / "inbox")
        self.folder.mkdir(parents=True, exist_ok=True)
        self.log = log or (lambda msg, level="info": None)
        self.items = {}
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._stop = False
        for f in self.folder.glob("*/item.json"):
            try:
                item = Item(**json.loads(f.read_text(encoding="utf-8")))
            except (OSError, ValueError, TypeError):
                continue
            if item.state == "receiving" or (item.state == "failed" and not item.library_path
                                              and not (f.parent / "upload").exists()):
                shutil.rmtree(f.parent, ignore_errors=True)  # half an upload: the phone sends it again
                continue
            if item.state in ("converting", "imported"):
                item.state = "received"  # interrupted while processing: do it again
            self.items[item.id] = item
        self._thread = threading.Thread(target=self._worker, daemon=True)
        self._thread.start()
        self._wake.set()

    def stop(self):
        self._stop = True
        self._wake.set()

    def _save(self, item):
        d = self.folder / item.id
        d.mkdir(exist_ok=True)
        (d / "item.json").write_text(json.dumps(asdict(item), indent=2), encoding="utf-8")

    def get(self, item_id, device):
        item = self.items.get(item_id)
        return item if item and item.device == device else None

    def list(self, device=None):
        return [i for i in self.items.values() if device is None or i.device == device]

    def receive(self, device, name, sha256, size, stream):
        """Store an upload. Raises ValueError with a message the client can show."""
        name = safe_filename(Path(name).name)
        if Path(name).suffix.lower() not in ACCEPTED:
            raise ValueError("Only music files can be sent to the library")
        if not 0 < size <= MAX_UPLOAD:
            raise ValueError("File is empty or too large")
        if len(sha256) != 64:
            raise ValueError("Missing sha256")
        # Same file sent again (e.g. the phone retried after a lost answer): reuse that item
        with self._lock:
            for item in self.items.values():
                if item.device == device and item.sha256 == sha256.lower() and item.state != "failed":
                    remaining = size
                    while remaining > 0:  # still drain the body so the connection stays usable
                        chunk = stream.read(min(1 << 20, remaining))
                        if not chunk:
                            break
                        remaining -= len(chunk)
                    return item
        item = Item(uuid.uuid4().hex, device, name, sha256.lower(), created=time.time())
        self._save(item)
        with self._lock:
            self.items[item.id] = item
        target = self.folder / item.id / "upload"
        h = hashlib.sha256()
        remaining = size
        try:
            with open(target, "wb") as f:
                while remaining > 0:
                    chunk = stream.read(min(1 << 20, remaining))
                    if not chunk:
                        raise ValueError("Upload was cut off")
                    h.update(chunk)
                    f.write(chunk)
                    remaining -= len(chunk)
            if not hmac.compare_digest(h.hexdigest(), item.sha256):
                raise ValueError("Checksum mismatch: the file got damaged on the way")
        except Exception as e:
            # A broken upload leaves nothing to show or import: forget it, the phone sends the file again
            with self._lock:
                self.items.pop(item.id, None)
            shutil.rmtree(self.folder / item.id, ignore_errors=True)
            self.log(f"Upload of {name} failed: {e}", "warn")
            raise ValueError(f"Upload failed: {e}") from None
        item.state = "received"
        self._save(item)
        self.log(f"Received {name} from {device[:8]}")
        self._wake.set()
        return item

    def acknowledge(self, item_id, device):
        """The phone has the Opus (or gave up): forget the item and its staging folder."""
        item = self.get(item_id, device)
        if not item:
            return False
        with self._lock:
            self.items.pop(item_id, None)
        shutil.rmtree(self.folder / item_id, ignore_errors=True)
        return True

    # --- worker

    def _worker(self):
        while not self._stop:
            self._wake.wait(30)
            self._wake.clear()
            while not self._stop:
                todo = next((i for i in list(self.items.values()) if i.state == "received"), None)
                if not todo:
                    break
                try:
                    self._process(todo)
                except Exception as e:
                    todo.state, todo.detail = "failed", str(e)
                    self.log(f"Import of {todo.name} failed: {e}", "error")
                self._save(todo)

    def _process(self, item):
        """Same rules as importing from a drive: duplicates are recognised, better copies replace worse
        ones (keeping the library's tags), lossy files go to the Lossy folder."""
        from .. import importer, library as lib_scan
        library, opus = self.settings.library, self.settings.opus
        upload = self.folder / item.id / "upload"
        if item.library_path:  # imported before a restart; only the conversion is left
            dst = library / item.library_path
        else:
            staged = upload.with_name(item.name)
            if upload.exists():
                upload.rename(staged)
            [c] = importer.plan(Context(), [tags.read_track(staged)], lib_scan.scan(library))
            if c.action == "broken":
                raise RuntimeError(f"Can't read the file: {c.reason}")
            if c.action in ("same", "worse", "dupe"):
                dst = c.target.path
                item.state = "duplicate"
                item.detail = "Already in the library" + (f" ({c.reason})" if c.action == "worse" else "")
                self.log(f"{item.name} is already in the library as {dst.relative_to(library)}")
            else:
                c.tick = True
                ctx = _InboxContext(self.log)
                importer.apply(ctx, [c], self.settings, self.trash)
                if c.dest is None:
                    raise RuntimeError(ctx.error or "Import failed")
                dst = c.dest
                item.state = "imported"
                item.detail = {"upgrade": f"Replaced a worse copy ({c.reason})",
                               "lossy": f"Added to the {self.settings['lossy_folder']} folder",
                               "version": "Added as another version"}.get(c.action, "")
                self.log(f"Added {dst.relative_to(library)} to the library", "ok")
            staged.unlink(missing_ok=True)
            item.library_path = dst.relative_to(library).as_posix()
            self._save(item)

        out = export_path_for(dst, library, opus)
        if not out.exists() and not converts_to_opus(dst):
            convert.copy_lossy(Context(), library, opus)
        elif not out.exists():
            kind, exe = convert.encoder()
            if not kind:
                raise RuntimeError("No Opus encoder found (install opus-tools or ffmpeg)")
            item.state = "converting"
            self._save(item)
            out.parent.mkdir(parents=True, exist_ok=True)
            ok, err = convert.encode(Context(), kind, exe, dst, out, self.settings["bitrate"], part=".inbox.part")
            if not ok:
                raise RuntimeError(err or "Encoding failed")
            self.log(f"Converted {out.name}", "ok")
        item.opus_path = out.relative_to(opus).as_posix()
        if item.state != "duplicate":
            item.state = "ready"
        (self.folder / item.id / "upload").unlink(missing_ok=True)
