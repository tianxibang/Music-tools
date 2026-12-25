"""Merging a device's changes with the main PC's, the way git merges two branches.

Every device keeps the state of its files as of the last sync: the merge base. A sync compares the files here
with the base ("what changed here") and the main PC's manifest with the base ("what changed there"), and
combines the two:
- a change on one side only is passed on: sent to the main PC, or fetched from it;
- changes on both sides that don't touch the same thing are combined (a rename here, new lyrics there);
- changes that do touch the same thing are conflicts: by default you choose, or a setting decides
  (the main PC wins, or the newest change wins).

Songs are followed by their audio fingerprint (see audiofile.hashes), so a renamed or moved file is a move,
not a removal plus a new song.

Each device also keeps a change log (Journal): every change made here, sent, fetched or in conflict, so you can
look back at what happened, like git log.
"""

import json
import os
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

# What a file is, for the merge: {"size", "mtime", "sha", "audio", "tags"}. tags holds the tag fields, "lyrics"
# and "cover" (a checksum of the picture), for the songs whose tags were read: the base of a 3-way tag merge.

POLICIES = ("ask", "main", "newest")


@dataclass
class Change:
    """One change on one side since the base. kind: add | delete | move | edit (only tags, cover or lyrics)
    | replace (the audio changed). path is the base path (for add: the new one); to is where it is now."""
    kind: str
    path: str
    to: str = ""
    rec: dict = field(default_factory=dict)     # the file as it is now on that side (empty for delete)

    @property
    def where(self):
        return self.to or self.path


def diff(base, now):
    """Changes from base to now (both {path: rec}). Files are matched by path first, then gone/new files with
    the same audio fingerprint (or the same checksum) are moves. Returns {base path or new path: Change}."""
    out = {}
    gone = [p for p in base if p not in now]
    new = [p for p in now if p not in base]
    for p in base:
        if p in now:
            b, n = base[p], now[p]
            if n.get("sha") and n["sha"] == b.get("sha"):
                continue
            kind = "edit" if n.get("audio") and n["audio"] == b.get("audio") else "replace"
            out[p] = Change(kind, p, rec=n)
    by_audio = {}
    for p in sorted(new):
        by_audio.setdefault(_ident(now[p]), []).append(p)
    for p in sorted(gone):
        match = by_audio.get(_ident(base[p]))
        if _ident(base[p]) and match:
            q = match.pop(0)
            out[p] = Change("move", p, to=q, rec=now[q])
            new.remove(q)
        else:
            out[p] = Change("delete", p)
    for q in new:
        out[q] = Change("add", q, rec=now[q])
    return out


def _ident(rec):
    return rec.get("audio") or rec.get("sha") or ""


def song_tags(path):
    """What a 3-way tag merge compares: the tag fields, the lyrics text and a checksum of the cover."""
    import hashlib

    from .. import lyrics
    from ..tags import get_picture, read_track
    out = dict(read_track(path).tags)
    out["lyrics"] = lyrics.load(path)[0] or ""
    pic = get_picture(path)
    out["cover"] = hashlib.sha256(pic[0]).hexdigest()[:16] if pic else ""
    return out


def merge_tags(base, mine, theirs):
    """3-way merge of tag dicts. Returns (merged, conflicts) where conflicts is {field: (mine, theirs)}:
    fields changed differently on both sides. A field changed on one side takes that side's value."""
    merged, conflicts = {}, {}
    for k in sorted(set(base) | set(mine) | set(theirs)):
        b, m, t = base.get(k, ""), mine.get(k, ""), theirs.get(k, "")
        if m == t or m == b:
            merged[k] = t
        elif t == b:
            merged[k] = m
        else:
            merged[k] = t
            conflicts[k] = (m, t)
    return merged, conflicts


@dataclass
class Plan:
    """What a sync does. push/pull: Changes to send to / fetch from the main PC. combine: songs edited on both
    sides in different fields: [(local Change, remote Change, merged tags)]. conflicts: [Conflict].
    same: base paths where both sides ended up the same (only the base needs updating)."""
    push: list = field(default_factory=list)
    pull: list = field(default_factory=list)
    combine: list = field(default_factory=list)
    conflicts: list = field(default_factory=list)
    same: list = field(default_factory=list)

    def empty(self):
        return not (self.push or self.pull or self.combine or self.conflicts)


@dataclass
class Conflict:
    """The same song changed on both sides in ways that don't combine. fields: for tag conflicts,
    {field: (here, main PC)}. merged: the tags with the main PC's value in each conflicting field."""
    path: str
    mine: Change
    theirs: Change
    fields: dict = field(default_factory=dict)
    merged: dict = field(default_factory=dict)

    def describe(self):
        m, t = self.mine.kind, self.theirs.kind
        if self.fields:
            return "changed here and on the main PC: " + ", ".join(sorted(self.fields))
        if m == "delete":
            return "removed here, changed on the main PC"
        if t == "delete":
            return "changed here, removed on the main PC"
        if m == t == "move":
            return f"moved to {self.mine.to} here, to {self.theirs.to} on the main PC"
        if m == t == "add":
            return "added here and on the main PC, differently"
        return f"{_KIND[m]} here, {_KIND[t]} on the main PC"


_KIND = {"add": "added", "delete": "removed", "move": "moved", "edit": "tags changed", "replace": "replaced"}


def plan(local, remote, base_tags=None, local_tags=None, remote_tags=None, policy="ask"):
    """Combine local and remote (from diff) into a Plan.
    base_tags / local_tags / remote_tags: path -> tags (functions or dicts) for songs edited on both sides;
    remote_tags is keyed by the main PC's path. Missing tags make such an edit a conflict.
    policy: ask (conflicts stay for you), main (the main PC wins) or newest (the later change wins, by the
    files' modification times)."""
    p = Plan()
    get = _getter
    for key in sorted(set(local) | set(remote)):
        mine, theirs = local.get(key), remote.get(key)
        if not theirs:
            p.push.append(mine)
            continue
        if not mine:
            p.pull.append(theirs)
            continue
        if _same(mine, theirs):
            p.same.append(key)
            continue
        c = _both(key, mine, theirs, get(base_tags, key), get(local_tags, mine.where),
                  get(remote_tags, theirs.where))
        if isinstance(c, tuple):
            p.combine.append(c)
            continue
        if isinstance(c, list):          # changes that don't touch each other: do both
            for side, ch in c:
                (p.push if side == "push" else p.pull).append(ch)
            continue
        winner = _decide(c, policy)
        if winner == "main":
            p.pull.append(_take_theirs(c))
        elif winner == "mine":
            p.push.append(_take_mine(c))
        else:
            p.conflicts.append(c)
    return p


def _getter(src, key):
    if src is None:
        return None
    return src(key) if callable(src) else src.get(key)


def _same(mine, theirs):
    """Both sides made the same change."""
    if mine.kind == theirs.kind == "delete":
        return True
    if mine.kind == "delete" or theirs.kind == "delete":
        return False
    return mine.where == theirs.where and mine.rec.get("sha") == theirs.rec.get("sha")


def _both(key, mine, theirs, base, here, there):
    """Changes on both sides of one song: a Conflict, a list of (push|pull, Change) to do both, or
    (mine, theirs, merged tags) for tags combined field by field."""
    m, t = mine.kind, theirs.kind
    if "delete" in (m, t) or "replace" in (m, t):
        return Conflict(key, mine, theirs)
    if m == t == "move":
        # moved to different places (same place but different tags is a move plus an edit on both)
        if mine.to != theirs.to:
            return Conflict(key, mine, theirs)
        m = t = "edit"
    if m == "add" and t == "add":
        if _ident(mine.rec) != _ident(theirs.rec):
            return Conflict(key, mine, theirs)
        base = {}
    if "move" in (m, t):
        # a move on one side and a tag edit on the other: do both
        return [("push", mine), ("pull", theirs)]
    if base is None or here is None or there is None:
        return Conflict(key, mine, theirs)
    merged, fields = merge_tags(base, here, there)
    if fields:
        return Conflict(key, mine, theirs, fields, merged)
    return (mine, theirs, merged)


def _decide(c, policy):
    if policy == "main":
        return "main"
    if policy == "newest":
        tm, tt = c.mine.rec.get("mtime", 0), c.theirs.rec.get("mtime", 0)
        if c.mine.kind == "delete":
            tm = c.mine.rec.get("time", 0)
        if c.theirs.kind == "delete":
            tt = c.theirs.rec.get("time", 0)
        if tm and tt and tm != tt:
            return "mine" if tm > tt else "main"
    return None


def _take_theirs(c):
    """The main PC's side of a conflict, as something to fetch: a removal there removes it here too."""
    return c.theirs


def _take_mine(c):
    return c.mine


class Journal:
    """A device's change log: one JSON object a line (time, device, kind, path, to, detail, state), oldest
    first. state: here (made on this device, not sent yet), sent, fetched, combined, conflict, waiting
    (a removal waiting for your OK on the main PC), done, refused."""

    def __init__(self, path, device=""):
        self.path = Path(path)
        self.device = device
        self._lock = threading.Lock()

    def add(self, kind, path, state, to="", detail="", device=None, t=None):
        entry = {"time": t or time.time(), "device": device or self.device, "kind": kind, "path": path,
                 "state": state}
        if to:
            entry["to"] = to
        if detail:
            entry["detail"] = detail
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
                f.flush()
                os.fsync(f.fileno())
        return entry

    def entries(self, since=0, limit=None):
        """Entries newer than since, oldest first (the last `limit` of them)."""
        out = []
        try:
            with open(self.path, encoding="utf-8") as f:
                for line in f:
                    try:
                        e = json.loads(line)
                    except ValueError:
                        continue          # a line cut off by a crash
                    if e.get("time", 0) > since:
                        out.append(e)
        except OSError:
            return []
        return out[-limit:] if limit else out

    def trim(self, keep=20000):
        """Keep the log from growing forever: the newest `keep` entries stay."""
        with self._lock:
            entries = self.entries()
            if len(entries) <= keep:
                return
            tmp = self.path.with_name(self.path.name + ".tmp")
            with open(tmp, "w", encoding="utf-8") as f:
                for e in entries[-keep:]:
                    f.write(json.dumps(e, ensure_ascii=False) + "\n")
            os.replace(tmp, self.path)
