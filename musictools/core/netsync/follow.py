"""Follower mode: this computer mirrors the library of a main PC, and can send changes back to it.

The main PC holds the truth. A follower
- downloads the main PC's FLAC library and/or Opus export (what it gets is a setting) and removes what the main
  PC removed, but only files a sync put there itself;
- works on its own copy like the main PC does (tags, lyrics, covers, organizing, converting, importing), and
  merges those changes with the main PC's at each sync, like git (see follow_merge and merge);
- keeps an outbox for new music dropped in its "New music" folder. Sending (by hand, or automatically) hands
  it to the main PC, which files it like any other import and passes it on to every device.
"""

import json
import os
import threading
import time
import uuid
from pathlib import Path

from ..health import corruption
from ..tags import FIELD_LABELS
from ..util import AUDIO_EXTS, human_size as _size, remove_empty_dirs, trash as util_trash
from . import audiofile
from .client import Client, SyncError
from .follow_merge import MergeMixin
from .security import Identity, state_dir

ROOTS = {"flac": ["library"], "opus": ["opus"], "both": ["library", "opus"]}
_NAMES = {"library": "Library", "opus": "Opus export"}


def _when(t):
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(t))


def _rec(v):
    """A synced record as (main PC size, main PC mtime, sha256, audio hash, last checked). Older versions
    stored only the first two or three."""
    v = list(v or [])
    return tuple(v[:5] + [0, 0, "", "", 0][len(v):])


class Follower(MergeMixin):
    def __init__(self, settings, path=None, trash=None):
        self.settings = settings
        self.path = Path(path or state_dir() / "follow.json")
        self.trash = trash or util_trash
        self._lock = threading.Lock()
        try:
            self.state = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.state = {}
        self.state.setdefault("main", None)
        self.state.setdefault("synced", {"library": {}, "opus": {}})
        self.state.setdefault("edits", [])
        self.state.setdefault("errors", {})  # new music that couldn't be sent: {path: error}
        self.state.setdefault("last", {})
        self._merge_init()

    def save(self):
        with self._lock:
            tmp = self.path.with_name(self.path.name + ".tmp")
            tmp.write_text(json.dumps(self.state, indent=1), encoding="utf-8")
            os.replace(tmp, self.path)

    # --- pairing

    @property
    def main(self):
        return self.state["main"]

    def pair(self, host, port, code, short_fp=""):
        me = Identity()
        c = Client(host, port, me.id, name=me.name, kind="pc")
        res = c.pair(code)
        if short_fp and not c.fingerprint.startswith(short_fp):
            raise SyncError(0, "This PC doesn't match the one announced on the network")
        self.state["main"] = {"id": res["id"], "name": res["name"], "hosts": [host], "port": port,
                              "fingerprint": c.fingerprint, "token": c.token}
        self.state["synced"] = {"library": {}, "opus": {}}
        self.save()
        return self.main

    def unpair(self):
        if self.main:
            try:
                self.client().unpair()
            except (OSError, SyncError):
                pass
        self.state["main"] = None
        self.save()

    def client(self):
        """A connected client: last known address first, then the network announcement for the main PC."""
        m = self.main
        if not m:
            raise SyncError(0, "Not paired with a main PC yet")
        me = Identity()
        last = None
        for host in m["hosts"]:
            c = Client(host, m["port"], me.id, kind="pc", fingerprint=m["fingerprint"], token=m["token"])
            try:
                c.info()
                return c
            except SyncError:
                raise  # it answered but refused, e.g. a different certificate: don't look elsewhere
            except OSError as e:
                last = e
        try:
            from .discovery import browse
            for pc in browse(3):
                if pc["id"] == m["id"]:
                    c = Client(pc["host"], pc["port"], me.id, kind="pc", fingerprint=m["fingerprint"], token=m["token"])
                    c.info()
                    m["hosts"] = [pc["host"]] + [h for h in m["hosts"] if h != pc["host"]][:4]
                    m["port"] = pc["port"]
                    self.save()
                    return c
        except SyncError:
            raise
        except Exception:
            pass
        raise OSError(f"Couldn't reach {m['name']}. Is Music Tools running there with sync turned on?"
                      + (f" ({last})" if last else ""))

    # --- mirror the main PC

    def _local(self, root):
        return self.settings.library if root == "library" else self.settings.opus

    def protected(self):
        """Files with tag edits not sent yet (and their .lrc files): a sync must not overwrite them."""
        out = {(e["root"], e["path"]) for e in self.state["edits"]}
        out |= {(e["root"], Path(e["path"]).with_suffix(".lrc").as_posix()) for e in self.state["edits"]
                if "lyrics" in e["changes"]}
        return out

    SPOT_SHARE = 50     # each sync re-reads the 1/50 of the copies here that were checked longest ago,
    SPOT_MIN = 10       # and at least this many

    def plan(self, ctx, client, full=False):
        """What a sync would change: {root: (downloads [(file info, dest, why, how)], removals [Path])}.
        how is "full" (download the file) or "tags" (the audio here is the same as the main PC's: fetch only
        the tag part and rebuild the file, see audiofile). Copies here are checked against the main PC's
        checksums the first time, after a change, and a few each sync (spot-checks); full checks all of them.
        Also fills self.check: how many songs there should be, and how many copies were hashed."""
        out = {}
        self.check = {"songs": 0, "checked": 0}
        guarded = self.protected() | self.pending
        for root in ROOTS[self.settings["follow_get"]]:
            files = client.manifest(root)
            self._remote_paths[root] = {f["path"] for f in files}
            for f in files:     # checksums the merge asked for, of files not hashed there yet
                k = self._remote_hashes.get(root, {}).get(f["path"])
                if not f.get("sha256") and k and k[:2] == (f["size"], f["mtime"]):
                    f["sha256"], f["audio"] = k[2], k[3]
            local = Path(self._local(root))
            if not files:
                ctx.log(f"The main PC's {_NAMES[root].lower()} is empty: "
                        f"not touching this computer's copy.", "warn")
                continue
            synced = self.state["synced"][root]
            remote = {f["path"]: f for f in files}
            downloads = []
            # FLAC and Opus copies of the same songs: count the songs once
            self.check["songs"] = max(self.check["songs"],
                                      sum(Path(f["path"]).suffix.lower() in AUDIO_EXTS for f in files))
            oldest = sorted((rec[4], rel) for rel, v in synced.items() if (rec := _rec(v))[2])
            spot = {rel for _, rel in oldest[:max(self.SPOT_MIN, len(oldest) // self.SPOT_SHARE)]}
            told = False
            for i, f in enumerate(files, 1):
                if (root, f["path"]) in guarded:
                    continue
                dest = local / f["path"]
                if not dest.exists():
                    downloads.append((f, dest, "new", "full"))
                    continue
                st = dest.stat()
                rec = _rec(synced.get(f["path"]))
                same_file = st.st_size == f["size"] and (int(st.st_mtime) == f["mtime"] or not rec[0])
                sha = audio = ""
                if same_file:
                    # Same size and the main PC's time, or a copy that was here already (e.g. from a USB stick):
                    # in sync, as long as its checksum agrees
                    known = rec[:2] == (f["size"], f["mtime"]) and rec[2]
                    sha, audio = (rec[2], rec[3]) if known else ("", "")
                    if f.get("sha256") and (not known or full or f["path"] in spot or sha != f["sha256"]):
                        if not told:
                            ctx.log("Checking copies here against the main PC's checksums…")
                            told = True
                        ctx.check()
                        ctx.progress(i, len(files), f"Checking {dest.name}")
                        sha, audio = audiofile.hashes(dest, ctx.check)
                        self.check["checked"] += 1
                    if not f.get("sha256") or sha == f["sha256"]:
                        if sha and st.st_mtime_ns != f["mtime"] * 1_000_000_000:
                            # the same file with another time (e.g. copied over by hand): take the main PC's
                            # time, so later syncs see it's unchanged without reading it again
                            os.utime(dest, (f["mtime"], f["mtime"]))
                        synced[f["path"]] = [f["size"], f["mtime"], sha, audio, time.time() if sha else 0]
                        continue
                    if rec[:2] == (f["size"], f["mtime"]) and rec[2] in ("", f["sha256"]):    # unchanged there
                        # Changed here without a new date: damaged, if the Health check's test says so
                        err = corruption(dest)
                        why = (f"the copy here is damaged ({err})" if err else
                               "the copy here was changed (it still plays fine)")
                    else:
                        why = "the copy here differs from the main PC's"
                elif not rec[0]:
                    why = f"the copy here differs ({_size(st.st_size)} here, {_size(f['size'])} there)"
                elif st.st_size != f["size"]:
                    why = f"changed on the main PC ({_size(st.st_size)} → {_size(f['size'])})"
                else:
                    why = (f"changed on the main PC (modified {_when(f['mtime'])}, "
                           f"the copy here {_when(st.st_mtime)})")
                # Only the tags changed? Then the audio here is the main PC's, and the tag part is enough
                how = "full"
                if f.get("audio") and not why.startswith("the copy here is damaged"):
                    if not audio:
                        unchanged = rec[0] and st.st_size == rec[0] and int(st.st_mtime) == rec[1]
                        audio = rec[3] if unchanged and rec[3] else audiofile.hashes(dest, ctx.check)[1]
                    if audio == f["audio"]:
                        how = "tags"
                downloads.append((f, dest, why, how))
            removals = [local / rel for rel in synced if rel not in remote and (root, rel) not in guarded
                        and (local / rel).exists()]
            out[root] = (downloads, removals)
            new = sum(why == "new" for _, _, why, _ in downloads)
            tags_only = sum(how == "tags" for *_, how in downloads)
            ctx.log(f"{_NAMES[root]}: {len(files)} files on the main PC, {len(downloads)} to update "
                    f"({new} new, {len(downloads) - new} changed, {tags_only} of them only in their tags), "
                    f"{len(removals)} to remove.")
        return out

    def _restore(self, ctx, client, items):
        """Send back good copies of files that got damaged on the main PC. Returns the paths restored."""
        done = []
        roots = ROOTS[self.settings["follow_get"]]
        for item in items:
            root, rel, want = item.get("root"), item.get("path", ""), item.get("sha256", "")
            if root not in roots:
                continue
            p = Path(self._local(root)) / rel
            if not p.is_file() or not Path(os.path.realpath(p)).is_relative_to(os.path.realpath(self._local(root))):
                continue
            ctx.check()
            if audiofile.hashes(p, ctx.check)[0] != want:
                continue
            try:
                client.restore(root, rel, p)
                done.append(rel)
                ctx.log(f"  ↑ sent the good copy of {rel} back to {self.main['name']} (it was damaged there)", "ok")
            except (OSError, SyncError) as e:
                ctx.log(f"  couldn't send {rel} back: {e}", "error")
        return done

    def _update_tags(self, client, root, f, dest):
        """Rebuild dest from the main PC's tag part and the audio here; checked against the main PC's checksum."""
        head, sha = client.head(f["path"], root=root)
        tmp = dest.with_name(f".{dest.name}.part")
        try:
            got, size = audiofile.rebuild(dest, head, tmp)
            if got != (f.get("sha256") or sha) or size != f["size"]:
                raise SyncError(0, "the rebuilt file doesn't match the main PC's")
            os.utime(tmp, (f["mtime"], f["mtime"]))
            os.replace(tmp, dest)
        finally:
            if tmp.exists():
                tmp.unlink()
        return got

    def sync(self, ctx, send=None, full=False):
        """Optionally send the outbox first, then mirror. Returns a summary dict.
        full: check every copy here against the main PC's checksums (also when the main PC asked for it).
        Files damaged on the main PC are sent back when the copy here is good. Afterwards the main PC gets a
        report of what's missing or damaged here."""
        client = self.client()
        ctx.log(f"Connected to {self.main['name']}.", "ok")
        asked = client.check_requested(details=True)
        if not full and asked.get("full"):
            full = True
            ctx.log(f"{self.main['name']} asked for every file to be checked.")
        restored = self._restore(ctx, client, asked.get("restore") or [])
        sent = {}
        if send is None:
            send = self.settings["follow_send_auto"]
        self._remote_hashes = {}
        merged = self.merge(ctx, client, send)
        if merged is None and send:          # an older main PC: tag edits go the old way
            sent = self.send(ctx, client)
        elif merged is not None:
            if send:
                sent = self.send(ctx, client, edit_ids=[])     # the New music folder
            sent = {"sent": merged["sent"] + sent.get("sent", 0), "conflicts": merged["conflicts"],
                    "waiting": merged["waiting"], "here": merged["here"]}
            if merged["here"]:
                ctx.log(f"{merged['here']} changes made here wait to be sent.")
            if merged["conflicts"]:
                ctx.log(f"{merged['conflicts']} songs were changed here and on the main PC: choose which "
                        f"version to keep on the Sync page.", "warn")
        plans = self.plan(ctx, client, full)
        got = removed = tagged = 0
        found = {"new": 0, "repaired": [], "damaged": [], "missing": [], "restored": restored}
        for root, (downloads, removals) in plans.items():
            synced = self.state["synced"][root]
            if len(removals) > self.settings["follow_big_delete"] and len(removals) > len(synced) / 10:
                if not ctx.ask("Remove songs?", f"The main PC no longer has {len(removals)} files that are on this "
                                               f"computer. Remove them here too (they go to the trash)?"):
                    ctx.log(f"Kept {len(removals)} files the main PC no longer has.", "warn")
                    removals = []
            for i, (f, dest, why, how) in enumerate(downloads, 1):
                ctx.check()
                ctx.progress(i, len(downloads), f"Updating {i} / {len(downloads)}: {Path(f['path']).name}")
                damaged, new = why.startswith("the copy here is damaged"), why == "new"
                sha = ""
                if how == "tags":
                    try:
                        sha = self._update_tags(client, root, f, dest)
                        tagged += 1
                        ctx.log(f"  ✎ {f['path']} (only the tags changed)")
                    except (OSError, ValueError, SyncError) as e:
                        ctx.log(f"  tags of {f['path']} couldn't be updated alone ({e}); downloading it")
                if not sha:
                    ctx.log(f"  ↓ {f['path']} ({why})")
                    try:
                        sha = client.download(f["path"], dest, f["size"], f["mtime"], root=root,
                                              sha256=f.get("sha256"), check=ctx.check)
                    except (OSError, SyncError) as e:
                        ctx.log(f"  couldn't download {f['path']}: {e}", "error")
                        if damaged or new:
                            found["damaged" if damaged else "missing"].append(f["path"])
                if sha:
                    # the audio fingerprint tells a tag edit from new audio: work it out if the main PC hasn't yet
                    audio = f.get("audio") or (audiofile.hashes(dest, ctx.check)[1] if how != "tags" else "")
                    synced[f["path"]] = [f["size"], f["mtime"], sha, audio, time.time()]
                    self._remember_tags(root, f["path"], dest)
                    if not damaged:
                        self._note("add" if new else "edit", root, f["path"], "fetched",
                                   detail="" if new else why)
                    got += 1
                    if damaged:
                        found["repaired"].append(f["path"])
                    found["new"] += new
                if i % 25 == 0:
                    self.save()
            for p in removals:
                ctx.check()
                rel = p.relative_to(self._local(root)).as_posix()
                if self.trash(p):
                    synced.pop(rel, None)
                    self._note("delete", root, rel, "fetched")
                    removed += 1
                    ctx.log(f"  removed {rel}", "warn")
            if removals:
                remove_empty_dirs(self._local(root))
        self.state["last"] = {"time": time.time(), "got": got, "tags": tagged, "removed": removed, **sent}
        self.after_mirror(ctx.check)
        try:
            self.share_log(client)
        except (OSError, SyncError) as e:
            ctx.log(f"Couldn't send the change log to the main PC: {e}", "warn")
        bad = len(found["damaged"]) + len(found["missing"])
        report = {**found, **self.check, "full": full, "ok": max(0, self.check["songs"] - bad)}
        self.state["check"] = {**report, "time": time.time(),
                               **{f"{k}_count": len(found[k]) for k in ("repaired", "damaged", "missing")}}
        self.save()
        try:
            client.send_report(report)
        except (OSError, SyncError) as e:
            ctx.log(f"Couldn't send the check report to the main PC: {e}", "warn")
        ctx.log(f"Sync finished: {got} updated ({tagged} only in their tags), {removed} removed"
                + (f", {len(restored)} sent back to repair the main PC" if restored else "")
                + (f", {sent.get('sent', 0)} sent" if sent else "") + ".", "ok")
        return self.state["last"]

    # --- the outbox

    def new_music(self):
        folder = Path(self.settings["follow_new_music"])
        if not folder.is_dir():
            return []
        return sorted(p for p in folder.rglob("*") if p.is_file() and p.suffix.lower() in AUDIO_EXTS
                      and not any(x.startswith(".") for x in p.relative_to(folder).parts))

    def record_tag_edit(self, path, old_tags, changes):
        """Remember a tag edit made here. Edits of the same file merge, keeping the first old value."""
        path = Path(path)
        for root in ("library", "opus"):
            base = Path(self._local(root))
            if path.is_relative_to(base):
                rel = path.relative_to(base).as_posix()
                break
        else:
            return
        with self._lock:
            edit = next((e for e in self.state["edits"] if e["root"] == root and e["path"] == rel), None)
            if edit is None:
                edit = {"id": uuid.uuid4().hex, "root": root, "path": rel, "changes": {}, "conflicts": {},
                        "time": time.time()}
                self.state["edits"].append(edit)
            for field, new in changes.items():
                old = edit["changes"].get(field, [old_tags.get(field, ""), None])[0]
                if old == new:
                    edit["changes"].pop(field, None)  # changed back: nothing to send
                    edit["conflicts"].pop(field, None)
                else:
                    edit["changes"][field] = [old, new]
            if not edit["changes"]:
                self.state["edits"].remove(edit)
        self.save()

    def discard_edits(self, ids, fields=None):
        """Drop edits (or some of their fields); the next sync brings back the main PC's version."""
        for e in list(self.state["edits"]):
            if e["id"] in ids:
                for f in list(fields or e["changes"]):
                    e["changes"].pop(f, None)
                    e["conflicts"].pop(f, None)
                if not e["changes"]:
                    self.state["edits"].remove(e)
        self.save()

    def send(self, ctx, client=None, files=None, edit_ids=None, force=()):
        """Send new music and tag edits (all, or the chosen ones). force: edit ids whose conflicts we overrule."""
        client = client or self.client()
        files = self.new_music() if files is None else files
        edits = [e for e in self.state["edits"] if edit_ids is None or e["id"] in edit_ids]
        if edit_ids is None:
            edits = [e for e in edits if not e["conflicts"]]  # automatic sends leave conflicts to you
        sent = conflicts = 0
        for e in edits:
            ctx.check()
            try:
                res = client.edit_tags(e["path"], {k: tuple(v) for k, v in e["changes"].items()}, e["root"],
                                       force=e["id"] in force)
            except SyncError as err:
                ctx.log(f"  tags of {e['path']}: {err}", "error")
                continue
            for f in res["applied"]:
                e["changes"].pop(f, None)
                e["conflicts"].pop(f, None)
            e["conflicts"].update(res["conflicts"])
            # neither applied nor in conflict: the main PC doesn't know the field (an older Music Tools there)
            e["ignored"] = [f for f in e["changes"] if f not in res["conflicts"]]
            if e["ignored"]:
                names = ", ".join(FIELD_LABELS.get(f, f).lower() for f in e["ignored"])
                ctx.log(f"  {e['path']}: the main PC didn't take the {names} change. Update Music Tools there "
                        f"and send it again.", "warn")
            if res["conflicts"]:
                conflicts += 1
                ctx.log(f"  {e['path']}: changed on the main PC too ({', '.join(res['conflicts'])})", "warn")
            if not e["changes"]:
                self.state["edits"].remove(e)
                sent += 1
            self.save()
        for i, p in enumerate(files, 1):
            ctx.check()
            ctx.progress(i, len(files), f"Sending {p.name}")
            try:
                item = client.upload(p, check=ctx.check)
                end = time.time() + 600
                while item["state"] not in ("ready", "duplicate", "failed") and time.time() < end:
                    ctx.check()
                    time.sleep(1)
                    item = client.inbox(item["id"])
                if item["state"] == "failed":
                    raise SyncError(0, item["detail"] or "The main PC couldn't import it")
                if item["state"] not in ("ready", "duplicate"):
                    raise SyncError(0, "The main PC is still working on it; try again later")
                client.acknowledge(item["id"])
                self.trash(p)  # it's in the main library now and comes back with the next sync
                self.state["errors"].pop(str(p), None)
                sent += 1
                ctx.log(f"  sent {p.name}" + (" (already there)" if item["state"] == "duplicate" else ""), "ok")
            except (OSError, SyncError) as err:
                self.state["errors"][str(p)] = str(err)
                ctx.log(f"  couldn't send {p.name}: {err}", "error")
            self.save()
        if files:
            remove_empty_dirs(Path(self.settings["follow_new_music"]))
        return {"sent": sent, "conflicts": conflicts}
