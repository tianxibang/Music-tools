"""What the Home page shows about the library: counts, how complete it is, what was added when.

No Qt here, so it can be tested on its own; the page calls summarize() on a background thread.
"""

import json
import os
import shutil
import time
from collections import Counter
from pathlib import Path

from .util import LOSSLESS_EXTS, config_dir

WEEK = 7 * 86400


class AddedDates:
    """When each song first showed up in the library on this computer.

    A file's own date can't say that: on a follower it is the date of the copy, and tag edits change it. The
    first time this runs, songs that are already there get their file date (the best guess there is); songs
    that appear later get the moment they were first seen."""

    def __init__(self, path=None):
        self.path = Path(path or config_dir() / "library-added.json")
        try:
            self.dates = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.dates = None                    # never run: the songs there now get their file dates

    def update(self, tracks, library, now=None):
        """Note new songs, forget removed ones. Returns {track path: time added}."""
        now = now or time.time()
        library = Path(library)
        first = self.dates is None
        old = self.dates or {}
        dates = {}
        for t in tracks:
            try:
                key = t.path.relative_to(library).as_posix()
            except ValueError:
                key = t.path.as_posix()
            dates[key] = old.get(key) or (t.mtime if first and t.mtime else now)
        changed = dates != old
        self.dates = dates
        if changed:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                tmp = self.path.with_suffix(".tmp")
                tmp.write_text(json.dumps(dates), encoding="utf-8")
                os.replace(tmp, self.path)
            except OSError:
                pass
        return {t.path: dates[_key(t.path, library)] for t in tracks}


def _key(path, library):
    try:
        return path.relative_to(library).as_posix()
    except ValueError:
        return path.as_posix()


def _complete_tags(t):
    return all(t.tag(k) for k in ("title", "artist", "album"))


def summarize(tracks, added, pending=(), now=None):
    """tracks: the library; added: {path: time}; pending: songs without a phone copy yet."""
    now = now or time.time()
    songs = [t for t in tracks if not t.error]
    n = len(songs) or 1
    albums = {(t.tag("albumartist") or t.tag("artist"), t.tag("album")) for t in songs if t.tag("album")}
    artists = Counter(t.tag("artist") for t in songs if t.tag("artist"))
    genres = Counter(t.tag("genre") for t in songs if t.tag("genre"))
    lossless = [t for t in songs if t.path.suffix.lower() in LOSSLESS_EXTS]
    hires = sum(1 for t in lossless if t.bits > 16 or t.sample_rate > 48000)
    pending = {Path(p) for p in pending}
    synced_lyrics = sum(1 for t in songs if t.lyrics in ("lines", "words"))

    def share(count):
        return {"count": count, "of": len(songs), "pct": round(100 * count / n) if songs else 0}

    complete = {
        "tags": share(sum(1 for t in songs if _complete_tags(t))),
        "covers": share(sum(1 for t in songs if t.has_art)),
        "lyrics": {**share(sum(1 for t in songs if t.lyrics)), "synced": synced_lyrics},
        "levelling": share(sum(1 for t in songs if t.rg_gain is not None or t.r128 is not None)),
        "phone": share(sum(1 for t in songs if t.path not in pending)),
    }
    # songs added per calendar month, the last 12 (oldest first)
    lt = time.localtime(now)
    months = []
    for back in range(11, -1, -1):
        y, m = lt.tm_year, lt.tm_mon - back
        while m <= 0:
            y, m = y - 1, m + 12
        months.append((y, m))
    per_month = Counter(time.localtime(added[t.path])[:2] for t in songs if t.path in added)
    recent = sorted((t for t in songs if t.path in added), key=lambda t: (-added[t.path], t.title.lower()))
    return {
        "songs": len(songs),
        "albums": len(albums),
        "artists": len(artists),
        "hours": sum(t.duration for t in songs) / 3600,
        "size": sum(t.size for t in songs),
        "added_week": sum(1 for t in songs if now - added.get(t.path, 0) < WEEK),
        "complete": complete,
        "months": [(y, m, per_month.get((y, m), 0)) for y, m in months],
        "top_artist": artists.most_common(1)[0] if artists else None,
        "top_genre": genres.most_common(1)[0] if genres else None,
        "quality": {"cd": len(lossless) - hires, "hires": hires, "lossy": len(songs) - len(lossless)},
        "recent": recent[:12],
        "no_cover": [t for t in songs if not t.has_art],
    }


def folder_size(folder):
    total = 0
    for root, _, files in os.walk(folder):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return total


def storage(library, opus, library_size=None):
    """Sizes for the storage bar: {total, free, library, copies, other} in bytes (None when unknown)."""
    try:
        du = shutil.disk_usage(library)
    except OSError:
        return None
    lib = folder_size(library) if library_size is None else library_size
    copies = folder_size(opus) if Path(opus).is_dir() else 0
    try:                                    # the copies only count against this drive if they're on it
        same = os.stat(opus).st_dev == os.stat(library).st_dev
    except OSError:
        same = False
    used = du.total - du.free
    return {"total": du.total, "free": du.free, "library": lib, "copies": copies,
            "copies_here": same, "other": max(0, used - lib - (copies if same else 0))}
