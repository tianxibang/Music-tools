"""A follower's side of merging (see merge for the rules, incoming for the main PC's side).

Before mirroring, a sync works out what changed on this computer since the last sync and what changed on the
main PC, and merges the two:
- changes made here are sent (when sending is on: automatically, or with "Send"): new tags, covers and lyrics,
  moves and renames, Opus copies made here, new songs (through the main PC's inbox), and removals (which wait
  for your OK on the main PC);
- until they're sent, a sync leaves them alone;
- conflicts wait for you (or the follow_conflicts setting decides): "Keep mine" sends this computer's version,
  "Use the main PC's" brings the main PC's back.
Everything is written to this computer's change log, which the main PC gets a copy of.
"""

import json
import os
import time
from pathlib import Path

from .. import lyrics, tags
from ..util import AUDIO_EXTS, export_path_for
from . import audiofile
from .client import SyncError
from .merge import Journal, diff, merge_tags, plan, song_tags, _decide
from .security import state_dir

_ROOT_NAMES = {"library": "library", "opus": "Opus export"}


def _hidden(rel):
    return any(x.startswith(".") for x in rel.parts) or rel.name.endswith(".part")


class MergeMixin:
    """Merging for Follower. Uses self.state: synced (the base), conflicts, deletions (waiting removals),
    take_main / force_mine (conflicts you decided), noted (changes already in the log), log_sent."""

    def _merge_init(self):
        for k, v in (("conflicts", {}), ("deletions", {}), ("take_main", []), ("force_mine", {}), ("noted", []),
                     ("log_sent", 0)):
            self.state.setdefault(k, v)
        self.journal = Journal(Path(self.path).with_name("changes.jsonl"), device="this computer")
        self._tags_path = Path(self.path).with_name("follow-tags.json")
        try:
            self.base_tags = json.loads(self._tags_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.base_tags = {}
        for root in ("library", "opus"):
            self.base_tags.setdefault(root, {})
        self.pending = set()       # (root, path) of changes here not sent yet: the mirror leaves them alone
        self._unsent = {}
        self._remote_paths = {}    # root: the main PC's paths, as the last manifest listed them
        self._remote_hashes = {}   # root: {path: (size, mtime, sha256, audio)} asked for during the merge

    def _save_tags(self):
        tmp = self._tags_path.with_name(self._tags_path.name + ".tmp")
        tmp.write_text(json.dumps(self.base_tags, separators=(",", ":")), encoding="utf-8")
        os.replace(tmp, self._tags_path)

    def _remember_tags(self, root, rel, path):
        if str(path).lower().endswith(audiofile.TAGGED):
            try:
                self.base_tags[root][rel] = song_tags(path)
            except Exception:
                self.base_tags[root].pop(rel, None)

    # --- what's where

    def _base_view(self, root):
        return {rel: {"size": r[0], "mtime": r[1], "sha": r[2], "audio": r[3]}
                for rel, v in self.state["synced"][root].items() if (r := _rec_of(v))[2]}

    def _local_view(self, ctx, root):
        """The files here: unchanged ones (same size and time as at the last sync) keep their checksums."""
        base = self.state["synced"][root]
        local = Path(self._local(root))
        out = {}
        if not local.is_dir():
            return out
        for p in local.rglob("*"):
            rel = p.relative_to(local)
            if _hidden(rel) or not p.is_file():
                continue
            rel = rel.as_posix()
            st = p.stat()
            r = _rec_of(base.get(rel))
            if r[2] and _unchanged(st, r):
                out[rel] = {"size": r[0], "mtime": r[1], "sha": r[2], "audio": r[3]}
            else:
                ctx.check()
                sha, audio = audiofile.hashes(p, ctx.check)
                out[rel] = {"size": st.st_size, "mtime": int(st.st_mtime), "sha": sha, "audio": audio}
        return out

    def _remote_view(self, client, root, files, check=None):
        """The main PC's files. A changed file it hasn't hashed yet: ask for its checksums."""
        base = self.state["synced"][root]
        out = {}
        paths = {f["path"] for f in files}
        gone = any(rel not in paths for rel in base)      # something moved there, maybe: match it by its audio
        known = self._remote_hashes.setdefault(root, {})
        for f in files:
            r = _rec_of(base.get(f["path"]))
            sha, audio = f.get("sha256", ""), f.get("audio", "")
            if not sha and (r[2] or gone):
                if check:
                    check()
                # Not hashed there since it last changed: maybe edited in the same second (same size and time to
                # the second as at the last sync). Ask for its checksum.
                try:
                    got = client.tags(f["path"], root, only_hash=True)
                    sha, audio = got.get("sha256", ""), got.get("audio", "")
                except (SyncError, OSError):
                    if (f["size"], f["mtime"]) == r[:2]:
                        sha, audio = r[2], r[3]
                if sha:
                    known[f["path"]] = (f["size"], f["mtime"], sha, audio)
            out[f["path"]] = {"size": f["size"], "mtime": f["mtime"], "sha": sha, "audio": audio}
        return out

    # --- the merge

    def merge(self, ctx, client, send):
        """Merge changes here with the main PC's. Returns {"sent", "conflicts", "waiting", "here"}. Afterwards
        self.pending holds what the mirror must leave alone."""
        out = {"sent": 0, "conflicts": 0, "waiting": 0, "here": 0}
        self.pending = set()
        self._unsent = {}
        try:
            requests = {it["id"]: it for it in client.deletions()}
        except SyncError as e:
            if e.status == 404:
                self.state["merges"] = False
                ctx.log("The main PC runs an older Music Tools: changes made here are sent the old way. "
                        "Update it to merge everything.", "warn")
                return None
            raise
        self._follow_deletions(requests)
        policy = self.settings.get("follow_conflicts", "ask")
        for attempt in (1, 2):              # a second round after conflicts were decided by the setting
            decided = False
            derived = set()                 # Opus copies of library songs changed here: the main PC makes those
            self.pending = set()
            self._unsent = {}
            for root in self._merge_roots():
                synced = self.state["synced"][root]
                if not synced and root in self._roots():
                    continue                # never synced: the first sync takes the main PC's copies
                files = client.manifest(root)
                self._remote_paths[root] = {f["path"] for f in files}
                if not files and root in self._roots():
                    continue
                base = self._base_view(root)
                local = diff(base, self._local_view(ctx, root))
                remote = diff(base, self._remote_view(client, root, files, ctx.check))
                local, remote, forced = self._apply_decisions(root, local, remote, derived)
                p = plan(local, remote, lambda k, r=root: self.base_tags[r].get(k),
                         lambda k, r=root: self._local_tags(r, k),
                         lambda k, r=root: _remote_tags(client, r, k), "ask")
                for c in p.conflicts:
                    winner = _decide(c, policy)
                    if winner and attempt == 1:
                        self.resolve(root, c.path, "main" if winner == "main" else "mine", c, quiet=True)
                        self._note("conflict", root, c.path, "decided",
                                   detail=f"{c.describe()}: kept {'the main PC' if winner == 'main' else 'mine'}"
                                          f"'s (setting)")
                        decided = True
                if decided:
                    break
                self._record_conflicts(root, p.conflicts, remote)
                out["conflicts"] += len(p.conflicts)
                self._pull_moves(ctx, root, p.pull, local)
                todo = [(ch, forced.get(ch.path, "")) for ch in p.push]
                for ch, _ in todo:
                    self._note(ch.kind, root, ch.path, "here", to=ch.to)
                for mine, theirs, merged in p.combine:
                    self._note("edit", root, mine.path, "here", detail="changed on both sides, different fields")
                if root == "library":
                    derived |= self._derived(root, [ch for ch, _ in todo] + [m for m, _, _ in p.combine])
                if not send:
                    for ch, _ in todo:
                        self._hold(root, ch)
                    for mine, _, _ in p.combine:
                        self._hold(root, mine)
                    out["here"] += len(todo) + len(p.combine)
                    continue
                for ch, expect in todo:
                    r = self._push(ctx, client, root, ch, expect or base.get(ch.path, {}).get("sha", ""))
                    out["sent" if r == "sent" else "waiting" if r == "waiting" else "here"] += 1
                for mine, theirs, merged in p.combine:
                    r = self._combine(ctx, client, root, mine, theirs, merged)
                    out["sent" if r == "sent" else "here"] += 1
            if not decided:
                break
        for key in list(self.state["conflicts"]):
            root, rel = key.split(":", 1)
            self.pending.add((root, rel))
            c = self.state["conflicts"][key]
            if c.get("to"):
                self.pending.add((root, c["to"]))
        for key in self.state["deletions"]:
            root, rel = key.split(":", 1)
            self.pending.add((root, rel))
        self.state["merges"] = True
        self.state["unsent"] = list(self._unsent.values())
        self._save_tags()
        self.save()
        return out

    def unsent(self):
        """Changes made here that the last sync found and didn't send: [{root, kind, path, to}]."""
        return self.state.get("unsent", [])

    def _roots(self):
        """What this computer mirrors."""
        from .follow import ROOTS
        return ROOTS[self.settings["follow_get"]]

    def _merge_roots(self):
        """What it merges: what it mirrors, and its Opus export too when it converts songs itself (those copies
        go to the main PC even when this computer doesn't download the main PC's)."""
        roots = list(self._roots())
        if "opus" not in roots and Path(self._local("opus")).is_dir():
            roots.append("opus")
        return roots

    def _apply_decisions(self, root, local, remote, derived):
        """Drop what decided conflicts, waiting removals and Opus copies made by the main PC say to drop.
        Returns (local, remote, {base path: the main PC's checksum to send over})."""
        forced = {}
        for key in self.state["take_main"]:
            r, rel = key.split(":", 1)
            if r == root:
                local.pop(rel, None)
        for key, sha in self.state["force_mine"].items():
            r, rel = key.split(":", 1)
            if r == root and rel in local:
                theirs = remote.pop(rel, None)
                forced[rel] = sha
                if theirs and theirs.kind == "delete" and local[rel].kind != "delete":
                    local[rel].kind, local[rel].path, local[rel].to = "add", local[rel].where, ""
                    forced[local[rel].path] = ""
                elif theirs and theirs.kind == "move" and local[rel].kind == "move":
                    local[rel].path = theirs.to          # move it on from where the main PC put it
                elif theirs and theirs.kind in ("edit", "replace") and local[rel].kind == "edit":
                    local[rel].kind = "force-edit"
        for key in self.state["deletions"]:
            r, rel = key.split(":", 1)
            if r == root:
                local.pop(rel, None)
        for rel in list(local):
            ch = local[rel]
            if root == "opus" and ch.where in derived:
                self.pending.add((root, ch.where))   # the main PC makes this copy from the song: fetch it later
                local.pop(rel)
            elif root == "opus" and ch.kind == "add" and rel in remote:
                local.pop(rel)                       # converted on both sides: the main PC's copy is used
        return local, remote, forced

    def _derived(self, root, changes):
        """Opus copies of the library songs in changes (where the main PC keeps its copy)."""
        out = set()
        lib, opus = Path(self._local("library")), Path(self._local("opus"))
        for ch in changes:
            for rel in (ch.path, ch.where):
                try:
                    out.add(export_path_for(lib / rel, lib, opus).relative_to(opus).as_posix())
                except ValueError:
                    pass
        return out

    def _as_synced(self, root, rel):
        """Whether the file here is still as the last sync left it (by size and time)."""
        p = Path(self._local(root)) / rel
        r = _rec_of(self.state["synced"][root].get(rel))
        try:
            st = p.stat()
        except OSError:
            return False
        return _unchanged(st, r)

    def _local_tags(self, root, rel):
        p = Path(self._local(root)) / rel
        return song_tags(p) if p.is_file() and str(p).lower().endswith(audiofile.TAGGED) else None

    def _hold(self, root, ch):
        self._unsent[(root, ch.path)] = {"root": root, "kind": ch.kind.replace("force-", ""), "path": ch.path,
                                         "to": ch.to}
        self.pending.add((root, ch.path))
        if ch.to:
            self.pending.add((root, ch.to))

    # --- sending

    def _push(self, ctx, client, root, ch, expect):
        """Send one change. Returns "sent", "waiting" (a removal waiting for approval) or "kept" (not sent)."""
        local = Path(self._local(root))
        synced = self.state["synced"][root]
        name = f"{ch.where}" + (f" ({_ROOT_NAMES[root]})" if root == "opus" else "")
        try:
            ctx.check()
            if ch.kind == "edit":
                res = client.push_head(ch.path, audiofile.read_head(local / ch.path), expect, root)
                self._took(root, ch.path, res)
                detail = ", ".join(res.get("changed", []))
                ctx.log(f"  ↑ {name}: {detail or 'tags'}", "ok")
            elif ch.kind == "force-edit":
                return self._force_edit(ctx, client, root, ch, expect)
            elif ch.kind == "move":
                res = client.move(ch.path, ch.to, expect, root)
                synced.pop(ch.path, None)
                self.base_tags[root].pop(ch.path, None)
                if ch.rec.get("sha") != res["sha256"]:      # moved and its tags changed (same audio)
                    res = client.push_head(ch.to, audiofile.read_head(local / ch.to), res["sha256"], root)
                self._took(root, ch.to, res)
                ctx.log(f"  ↑ {ch.path} → {ch.to}", "ok")
                detail = ""
            elif ch.kind == "delete":
                it = client.request_delete(ch.path, expect, root)
                if it.get("state") == "approved":
                    synced.pop(ch.path, None)
                    self.base_tags[root].pop(ch.path, None)
                    ctx.log(f"  ↑ removed {name}", "ok")
                else:
                    self.state["deletions"][f"{root}:{ch.path}"] = it["id"]
                    self.pending.add((root, ch.path))
                    self._note("delete", root, ch.path, "waiting")
                    ctx.log(f"  ↑ asked the main PC to remove {name}: it waits for your OK there", "warn")
                    return "waiting"
                detail = ""
            elif ch.kind == "add" and root == "library" and Path(ch.path).suffix.lower() in AUDIO_EXTS:
                return self._send_new_song(ctx, client, ch)
            else:                                           # an Opus copy made here, .lrc, playlist, new audio
                res = client.put_file(ch.where, local / ch.where, expect if ch.kind == "replace" else "", root,
                                      check=ctx.check)
                self._took(root, ch.where, res)
                ctx.log(f"  ↑ {name}", "ok")
                detail = ""
        except SyncError as e:
            self._hold(root, ch)
            if e.stale:
                ctx.log(f"  {name} changed on the main PC in the meantime: it's merged with the next sync", "warn")
            else:
                ctx.log(f"  couldn't send {name}: {e}", "error")
            return "kept"
        except (OSError, ValueError) as e:
            self._hold(root, ch)
            ctx.log(f"  couldn't send {name}: {e}", "error")
            return "kept"
        self._done(root, ch)
        self._note(ch.kind, root, ch.path, "sent", to=ch.to, detail=detail)
        return "sent"

    def _done(self, root, ch):
        key = f"{root}:{ch.path}"
        self.state["force_mine"].pop(key, None)
        if key in self.state["take_main"]:
            self.state["take_main"].remove(key)
        # tag edits of the old outbox for this file are in: drop them
        self.state["edits"] = [e for e in self.state.get("edits", [])
                               if not (e["root"] == root and e["path"] in (ch.path, ch.where))]

    def _took(self, root, rel, res):
        """The main PC has rel as res says ({sha256, size, mtime}): that's the new base. The file here takes
        the main PC's time when it's the same file."""
        p = Path(self._local(root)) / rel
        sha, audio = audiofile.hashes(p)
        if sha == res["sha256"]:
            os.utime(p, (res["mtime"], res["mtime"]))
        self.state["synced"][root][rel] = [res["size"], res["mtime"], res["sha256"], audio, time.time()]
        self._remember_tags(root, rel, p)

    def _combine(self, ctx, client, root, mine, theirs, merged):
        """Changed on both sides in different fields: take the main PC's version, put the changes made here
        on top, and send that."""
        rel = mine.where
        try:
            return self._write_merged(ctx, client, root, rel, merged, theirs.rec.get("sha", ""))
        except SyncError as e:
            self._hold(root, mine)
            ctx.log(f"  couldn't merge {rel}: {e}", "warn" if e.stale else "error")
        except (OSError, ValueError) as e:
            self._hold(root, mine)
            ctx.log(f"  couldn't merge {rel}: {e}", "error")
        return "kept"

    def _force_edit(self, ctx, client, root, ch, expect):
        """"Keep mine" for a tag conflict: the main PC's other changes stay, the fields in conflict take mine."""
        rel = ch.path
        theirs = client.tags(rel, root)
        base = self.base_tags[root].get(rel) or {}
        here = self._local_tags(root, rel) or {}
        merged, conflicts = merge_tags(base, here, theirs["tags"])
        merged.update({k: m for k, (m, _) in conflicts.items()})
        try:
            return self._write_merged(ctx, client, root, rel, merged, theirs["sha256"], ch)
        except (SyncError, OSError, ValueError) as e:
            self._hold(root, ch)
            ctx.log(f"  couldn't send {rel}: {e}", "error")
            return "kept"

    def _write_merged(self, ctx, client, root, rel, merged, expect, ch=None):
        p = Path(self._local(root)) / rel
        here = self._local_tags(root, rel) or {}
        pic = tags.get_picture(p) if merged.get("cover") == here.get("cover") else None
        head, sha = client.head(rel, root)
        tmp = p.with_name(f".merge-{p.name}")
        try:
            audiofile.rebuild(p, head, tmp)              # the main PC's tags on the audio here
            theirs = song_tags(tmp)
            fields = {k: v for k, v in merged.items() if k not in ("lyrics", "cover") and theirs.get(k, "") != v}
            if fields:
                tags.write_tags(tmp, fields)
            if merged.get("lyrics", "") != theirs.get("lyrics", ""):
                lyrics.write_embedded(tmp, merged.get("lyrics", ""))
            if pic and merged.get("cover") != theirs.get("cover"):
                tags.set_picture(tmp, *pic)
            os.replace(tmp, p)
        finally:
            if tmp.exists():
                tmp.unlink()
        res = client.push_head(rel, audiofile.read_head(p), expect or sha, root)
        self._took(root, rel, res)
        changed = ", ".join(res.get("changed", []))
        ctx.log(f"  ↑ {rel}: merged with the main PC's changes" + (f" ({changed})" if changed else ""), "ok")
        self._note("edit", root, rel, "combined", detail=changed)
        if ch:
            self._done(root, ch)
        else:
            self.state["force_mine"].pop(f"{root}:{rel}", None)
        return "sent"

    def _send_new_song(self, ctx, client, ch):
        """A song added to the library here goes through the main PC's inbox, which files it by its own rules.
        If it lands somewhere else, the song here moves there too."""
        local = Path(self._local("library"))
        p = local / ch.path
        item = client.upload(p, check=ctx.check)
        end = time.time() + 600
        while item["state"] not in ("ready", "duplicate", "failed") and time.time() < end:
            ctx.check()
            time.sleep(1)
            item = client.inbox(item["id"])
        if item["state"] == "failed":
            self._hold("library", ch)
            ctx.log(f"  the main PC couldn't take {ch.path}: {item.get('detail')}", "error")
            return "kept"
        if item["state"] not in ("ready", "duplicate"):
            self._hold("library", ch)
            ctx.log(f"  the main PC is still working on {ch.path}; it's checked again next sync", "warn")
            return "kept"
        client.acknowledge(item["id"])
        there = item.get("library_path") or ""
        if there and there != ch.path and not (local / there).exists():
            (local / there).parent.mkdir(parents=True, exist_ok=True)
            os.replace(p, local / there)
            lyrics.move_sidecar(p, local / there)
            ctx.log(f"  ↑ {ch.path} (the main PC filed it as {there})", "ok")
            self._note("add", "library", ch.path, "sent", to=there)
        else:
            ctx.log(f"  ↑ {ch.path}" + (" (it was there already)" if item["state"] == "duplicate" else ""), "ok")
            self._note("add", "library", ch.path, "sent")
        return "sent"

    # --- the main PC's changes

    def _pull_moves(self, ctx, root, pulls, local_changes):
        """Moves and renames on the main PC: move the copy here too instead of downloading it again."""
        base = Path(self._local(root))
        synced = self.state["synced"][root]
        for ch in pulls:
            if ch.kind != "move" or ch.path in local_changes:
                continue
            src, dst = base / ch.path, base / ch.to
            if not src.is_file() or dst.exists():
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            os.replace(src, dst)
            if src.with_suffix(".lrc").is_file() and not dst.with_suffix(".lrc").exists():
                os.replace(src.with_suffix(".lrc"), dst.with_suffix(".lrc"))
            synced[ch.to] = synced.pop(ch.path)
            if ch.path in self.base_tags[root]:
                self.base_tags[root][ch.to] = self.base_tags[root].pop(ch.path)
            _remove_empty_parents(src.parent, base)
            ctx.log(f"  ↓ {ch.path} → {ch.to} (moved on the main PC)")
            self._note("move", root, ch.path, "fetched", to=ch.to)

    def _follow_deletions(self, requests):
        """What became of removals asked for earlier: approved ones are gone; refused ones come back."""
        for key, item_id in list(self.state["deletions"].items()):
            root, rel = key.split(":", 1)
            it = requests.get(item_id)
            if it and it["state"] == "waiting":
                continue
            del self.state["deletions"][key]
            if it and it["state"] == "refused":
                self.state["take_main"].append(key)
                self._note("delete", root, rel, "refused", detail="kept on the main PC: it comes back here")
            else:
                self.state["synced"][root].pop(rel, None)
                self.base_tags[root].pop(rel, None)
                self._note("delete", root, rel, "done")

    def after_mirror(self, check=None):
        """Decisions to take the main PC's version are done once its copy is here."""
        keep = []
        for key in self.state["take_main"]:
            root, rel = key.split(":", 1)
            if rel in self.state["synced"][root] and not self._as_synced(root, rel):
                keep.append(key)            # not here yet (e.g. the download failed): next sync
        self.state["take_main"] = keep
        # a base for the 3-way tag merge, and the audio fingerprint, for songs that don't have them yet
        for root in self._roots():
            local = Path(self._local(root))
            for rel, v in self.state["synced"][root].items():
                if len(v) >= 4 and v[2] and not v[3] and (root, rel) not in self.pending \
                        and str(rel).lower().endswith(audiofile.TAGGED) and self._as_synced(root, rel):
                    v[3] = audiofile.hashes(local / rel, check)[1]
                if rel not in self.base_tags[root] and (root, rel) not in self.pending:
                    r, p = _rec_of(v), local / rel
                    if p.is_file() and _unchanged(p.stat(), r):
                        self._remember_tags(root, rel, p)
        for root in self._merge_roots():
            local = Path(self._local(root))
            synced = self.state["synced"][root]
            there = self._remote_paths.get(root)
            if there is None:
                continue
            for rel in [k for k in synced if (root, k) not in self.pending and k not in there
                        and not (local / k).exists()]:
                del synced[rel]             # gone on both sides (e.g. moved on both)
            for rel in [k for k in self.base_tags[root] if k not in synced]:
                del self.base_tags[root][rel]
        self._save_tags()
        self.save()

    # --- conflicts

    def _record_conflicts(self, root, conflicts, remote):
        for c in conflicts:
            key = f"{root}:{c.path}"
            new = key not in self.state["conflicts"]
            self.state["conflicts"][key] = {
                "root": root, "path": c.path, "to": c.mine.to, "what": c.describe(), "mine": c.mine.kind,
                "theirs": c.theirs.kind, "theirs_path": c.theirs.where, "theirs_sha": c.theirs.rec.get("sha", ""),
                "fields": {k: list(v) for k, v in c.fields.items()}, "time": time.time()}
            if new:
                self._note("conflict", root, c.path, "conflict", detail=c.describe())

    def conflicts(self):
        return list(self.state["conflicts"].values())

    def resolve(self, root, rel, choice, conflict=None, quiet=False):
        """Decide a conflict: "mine" sends this computer's version with the next sync, "main" brings the main
        PC's back (a song moved or added here goes to the trash first)."""
        key = f"{root}:{rel}"
        c = self.state["conflicts"].pop(key, None)
        if conflict is not None:
            c = {"to": conflict.mine.to, "mine": conflict.mine.kind, "theirs_sha": conflict.theirs.rec.get("sha", "")}
        if not c:
            return
        if choice == "main":
            if c.get("mine") in ("move", "add") and c.get("to") or c.get("mine") == "add":
                p = Path(self._local(root)) / (c.get("to") or rel)
                if p.exists():
                    self.trash(p)
            if key not in self.state["take_main"]:
                self.state["take_main"].append(key)
            self.state["force_mine"].pop(key, None)
        else:
            self.state["force_mine"][key] = c.get("theirs_sha", "")
            if key in self.state["take_main"]:
                self.state["take_main"].remove(key)
        if not quiet:
            self._note("conflict", root, rel, "decided",
                       detail="kept mine" if choice == "mine" else "took the main PC's")
        self.save()

    # --- the change log

    def _note(self, kind, root, rel, state, to="", detail=""):
        """Add to the change log; a change seen here is logged once, not at every sync."""
        if state == "here":
            mark = f"{kind}:{root}:{rel}:{to}"
            if mark in self.state["noted"]:
                return
            self.state["noted"] = (self.state["noted"] + [mark])[-5000:]
        elif state in ("sent", "done", "decided"):
            self.state["noted"] = [m for m in self.state["noted"] if f":{root}:{rel}:" not in m]
        path = rel if root == "library" else f"{_ROOT_NAMES[root]}/{rel}"
        to = (to if root == "library" else f"{_ROOT_NAMES[root]}/{to}") if to else ""
        self.journal.add(kind, path, state, to=to, detail=detail)

    def share_log(self, client):
        """Send the main PC the log entries it doesn't have yet."""
        entries = self.journal.entries(self.state.get("log_sent", 0))
        if not entries:
            return
        try:
            client.send_log(entries[-5000:])
            self.state["log_sent"] = entries[-1]["time"]
        except SyncError as e:
            if e.status != 404:
                raise


def _unchanged(st, r):
    """Whether a file is as the last sync left it: the main PC's size and its time to the second. Synced copies
    get that time exactly (a whole second), so an edit made in the same second still counts as a change."""
    return st.st_size == r[0] and st.st_mtime_ns == r[1] * 1_000_000_000


def _rec_of(v):
    v = list(v or [])
    return tuple(v[:5] + [0, 0, "", "", 0][len(v):])


def _remote_tags(client, root, rel):
    try:
        return client.tags(rel, root)["tags"]
    except (SyncError, OSError):
        return None


def _remove_empty_parents(folder, stop):
    folder, stop = Path(folder), Path(stop)
    while folder != stop and folder.is_relative_to(stop):
        try:
            folder.rmdir()
        except OSError:
            return
        folder = folder.parent
