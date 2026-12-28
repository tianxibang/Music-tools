"""Changes to the library that can be taken back: tags, covers, lyrics, renames and moves, removals.

Every change the app makes on your behalf is noted here with what it takes to undo it, and kept across restarts
(the last LIMIT changes, for KEEP_DAYS days). A cover's old picture is kept as a file next to the log.
"""

import json
import os
import threading
import time
import uuid
from pathlib import Path

from . import lyrics, organize, tags, trashbin
from .util import config_dir, export_path_for, plural

LIMIT = 50
KEEP_DAYS = 30


def snapshot_lyrics(path):
    """What a song's lyrics look like now, for undoing a lyrics change: embedded text and .lrc file (None = none)."""
    side = lyrics.sidecar(path)
    return {"path": str(path), "embedded": lyrics.read_embedded(path),
            "sidecar": lyrics.read_sidecar(path) if side.is_file() else None}


class UndoLog:
    def __init__(self, folder=None):
        self.folder = Path(folder or config_dir() / "undo")
        self.lock = threading.RLock()
        self.entries = []
        try:
            self.entries = json.loads((self.folder / "log.json").read_text("utf-8"))
        except (OSError, ValueError):
            pass
        self._prune()

    # --- recording

    def add(self, kind, title, items, blobs=None):
        """Note a change. kind: tags | cover | lyrics | moves | trash | added | requests; items: what undoing needs (see undo);
        blobs: {name: bytes} kept as files (old covers). Returns the entry."""
        if not items:
            return None
        entry = {"id": uuid.uuid4().hex, "time": time.time(), "kind": kind, "title": title, "items": items,
                 "state": "done"}
        with self.lock:
            if blobs:
                d = self.folder / entry["id"]
                d.mkdir(parents=True, exist_ok=True)
                for name, data in blobs.items():
                    (d / name).write_bytes(data)
            self.entries.append(entry)
            self._prune()
            self._save()
        return entry

    def tags(self, title, before, changes):
        """Tags were written: before = {path: {field: old value}} (only the fields that changed)."""
        items = [{"path": str(p), "old": {k: old.get(k, "") for k in changes}} for p, old in before.items()]
        return self.add("tags", title, items)

    @staticmethod
    def covers_before(paths):
        """Call BEFORE new covers are written: (items, blobs) with the old ones, for add("cover", …)."""
        items, blobs = [], {}
        for i, p in enumerate(paths):
            pic = tags.get_picture(p)
            item = {"path": str(p), "blob": None, "mime": None}
            if pic:
                item["blob"], item["mime"] = f"{i}.img", pic[1]
                blobs[item["blob"]] = pic[0]
            items.append(item)
        return items, blobs

    def moves(self, title, done):
        """Files were moved: done = {old path: new path}."""
        return self.add("moves", title, [[str(a), str(b)] for a, b in done.items()])

    def trashed(self, title, paths):
        """Files went to the system trash."""
        return self.add("trash", title, [str(p) for p in paths])

    def link(self, first, second):
        """Two changes made together (tags and a cover saved at once): undone together, listed as one."""
        with self.lock:
            first["also"], second["part_of"] = second["id"], first["id"]
            self._save()

    # --- looking back

    def latest(self):
        with self.lock:
            return next((e for e in reversed(self.entries) if e["state"] == "done" and not e.get("part_of")), None)

    def recent(self, n=20):
        with self.lock:
            return [e for e in reversed(self.entries) if not e.get("part_of")][:n]

    def get(self, entry_id):
        with self.lock:
            return next((e for e in self.entries if e["id"] == entry_id), None)

    # --- undoing

    def undo(self, ctx, entry_id, library=None, opus=None, on_tags=None):
        """Take a change back. on_tags(path, before, after) is told about tag edits (a follower notes them for
        the merge). Returns (things put back, [problems])."""
        entry = self.get(entry_id)
        if entry is None or entry["state"] != "done":
            return 0, ["That change was already undone."]
        kind, items = entry["kind"], entry["items"]
        ok, problems = 0, []
        if kind == "moves":
            back = [(Path(b), Path(a)) for a, b in reversed(items) if Path(b).exists() and not Path(a).exists()]
            problems += [f"{Path(b).name} has moved or is gone since" for a, b in items
                         if not (Path(b).exists() and not Path(a).exists())]
            done = organize.apply_moves(ctx, back, False, library, opus) if back else {}
            ok = len(done)
        else:
            for i, item in enumerate(items, 1):
                ctx.check()
                try:
                    if self._undo_one(kind, item, entry, library, opus, on_tags):
                        ok += 1
                    else:
                        problems.append(f"{Path(item if isinstance(item, str) else item['path']).name}: "
                                        + ("not in the trash anymore, or something new is in its place"
                                           if kind == "trash" else "the file is gone"))
                except Exception as e:
                    problems.append(f"{Path(item if isinstance(item, str) else item['path']).name}: {e}")
                ctx.progress(i, len(items), f"Undoing {i} / {len(items)}")
        with self.lock:
            entry["state"] = "undone"
            entry["undone"] = time.time()
            self._save()
        if entry.get("also"):           # a change made together with this one (tags and cover saved at once)
            more, trouble = self.undo(ctx, entry["also"], library, opus, on_tags)
            ok, problems = ok + more, problems + [p for p in trouble if "already undone" not in p]
        return ok, problems

    def _undo_one(self, kind, item, entry, library, opus, on_tags):
        if kind == "trash":
            return trashbin.restore(item)
        if kind == "requests":          # a decision only: what to do after undoing it is up to the caller
            return True
        path = Path(item["path"])
        if kind == "added":             # music was added: it goes to the trash, a replaced older copy comes back
            if not path.exists():
                return False
            for p in [path, *self._copies(path, library, opus)[1:]]:
                if p.exists():
                    from .util import trash
                    if not trash(p):
                        raise OSError(f"couldn't move {p.name} to the trash")
            if item.get("old"):
                old = Path(item["old"])
                if not trashbin.restore(old):
                    raise OSError(f"the replaced copy of {old.name} isn't in the trash any more")
                if library and opus:
                    try:
                        trashbin.restore(export_path_for(old, library, opus))
                    except ValueError:
                        pass
            return True
        if not path.exists():
            return False
        if kind == "tags":
            before = tags.read_tags(path)
            organize.save_tags(path, item["old"], library, opus)
            if on_tags:
                on_tags(path, {k: before.get(k, "") for k in item["old"]}, item["old"])
            return True
        copies = self._copies(path, library, opus)
        if kind == "cover":
            data = (self.folder / entry["id"] / item["blob"]).read_bytes() if item["blob"] else None
            for p in copies:
                if data:
                    tags.set_picture(p, data, item["mime"] or tags.image_mime(data))
                else:
                    tags.remove_picture(p)
            return True
        if kind == "lyrics":
            before = lyrics.load(path)[0]
            for p in copies:
                lyrics.write_embedded(p, item["embedded"])
                if item["sidecar"] is not None or lyrics.sidecar(p).exists():
                    lyrics.write_sidecar(p, item["sidecar"] or "")
            if on_tags:
                on_tags(path, {"lyrics": before}, {"lyrics": lyrics.load(path)[0]})
            return True
        raise ValueError(f"Unknown change: {kind}")

    @staticmethod
    def _copies(path, library, opus):
        """The file and its phone copy (when it has one)."""
        out = [path]
        if library and opus:
            try:
                copy = export_path_for(path, library, opus)
                if copy.exists() and copy != path:
                    out.append(copy)
            except ValueError:
                pass
        return out

    # --- storage

    def _prune(self):
        cutoff = time.time() - KEEP_DAYS * 86400
        keep = [e for e in self.entries if e.get("time", 0) >= cutoff][-LIMIT:]
        gone = {e["id"] for e in self.entries} - {e["id"] for e in keep}
        self.entries = keep
        for g in gone:
            d = self.folder / g
            if d.is_dir():
                for f in d.iterdir():
                    f.unlink(missing_ok=True)
                d.rmdir()

    def _save(self):
        self.folder.mkdir(parents=True, exist_ok=True)
        tmp = self.folder / "log.json.part"
        tmp.write_text(json.dumps(self.entries), "utf-8")
        os.replace(tmp, self.folder / "log.json")


def describe(entry, ok, problems):
    """What an undo did, for a toast: 'Undone: tags of 3 songs' or why not everything came back."""
    if not problems:
        return f"Undone: {entry['title'][:1].lower() + entry['title'][1:]}"
    if not ok:
        return f"Couldn't undo: {problems[0]}"
    return f"Undone, except {plural(len(problems), 'file')}: {problems[0]}"


_LOG = None


def log():
    """The app's undo log."""
    global _LOG
    if _LOG is None:
        _LOG = UndoLog()
    return _LOG
