"""Undo: tags, covers, lyrics, moves and removals come back; the system trash gives files back."""

import shutil
import struct
import subprocess

import pytest

from musictools.core import lyrics, tags, trashbin
from musictools.core.jobs import Context
from musictools.core.undo import UndoLog, describe, snapshot_lyrics

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")


def _flac(path, title="Song"):
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    "sine=frequency=440:duration=1", "-metadata", f"title={title}", "-metadata", "artist=A",
                    str(path)], check=True)
    return path


@pytest.fixture
def lib(tmp_path, monkeypatch):
    (tmp_path / "data").mkdir()                # Qt only trashes into a data folder that exists
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    return tmp_path / "lib", tmp_path / "opus"


def test_tags_cover_and_lyrics_come_back(tmp_path, lib):
    library, opus = lib
    song = _flac(library / "A" / "B" / "01 Song.flac")
    log = UndoLog(tmp_path / "undo")
    before = tags.read_tags(song)
    tags.write_tags(song, {"title": "New", "genre": "Pop"})
    e = log.tags("Tags of 1 song", {song: before}, {"title": "New", "genre": "Pop"})

    items, blobs = log.covers_before([song])
    tags.set_picture(song, b"\x89PNG\r\n\x1a\n" + b"0" * 50, "image/png")
    c = log.add("cover", "Cover of 1 song", items, blobs)

    old = snapshot_lyrics(song)
    lyrics.save(song, "[00:01.00]hello", "both")
    ly = log.add("lyrics", "Lyrics of Song", [old])

    seen = []
    ctx = Context()
    assert log.latest()["id"] == ly["id"]
    assert log.undo(ctx, ly["id"], library, opus, on_tags=lambda *a: seen.append(a)) == (1, [])
    assert lyrics.read_embedded(song) == "" and not lyrics.sidecar(song).exists()
    assert seen and seen[0][2] == {"lyrics": ""}
    assert log.undo(ctx, c["id"], library, opus) == (1, [])
    assert tags.get_picture(song) is None
    assert log.undo(ctx, e["id"], library, opus) == (1, [])
    assert tags.read_tags(song).get("title") == "Song" and "genre" not in tags.read_tags(song)
    assert log.undo(ctx, e["id"])[0] == 0                         # only once
    assert log.latest() is None
    assert UndoLog(tmp_path / "undo").get(e["id"])["state"] == "undone"     # kept across restarts
    assert describe(e, 1, []) == "Undone: tags of 1 song"


def test_moves_and_removals_come_back(tmp_path, lib):
    library, opus = lib
    a = _flac(library / "A" / "B" / "01 Song.flac")
    b = library / "A" / "B" / "01 Renamed.flac"
    from musictools.core import organize
    log = UndoLog(tmp_path / "undo")
    done = organize.apply_moves(Context(), [(a, b)], False, library, opus)
    m = log.moves("Renamed 1 song", done)
    assert log.undo(Context(), m["id"], library, opus) == (1, [])
    assert a.exists() and not b.exists()

    from musictools.core.util import trash
    assert trash(a) and not a.exists()
    r = log.trashed("Removed 1 song", [a])
    assert log.undo(Context(), r["id"]) == (1, [])
    assert a.exists() and tags.read_tags(a)["title"] == "Song"

    assert trash(a)
    a.write_bytes(b"new")                              # something new took its place: it isn't overwritten
    r = log.trashed("Removed 1 song", [a])
    ok, problems = log.undo(Context(), r["id"])
    assert ok == 0 and problems and a.read_bytes() == b"new"


def test_old_entries_go(tmp_path):
    log = UndoLog(tmp_path / "undo")
    for i in range(60):
        log.add("trash", f"x{i}", ["/nowhere"])
    assert len(log.entries) == 50 and log.entries[0]["title"] == "x10"


def test_windows_recycle_bin_records(tmp_path):
    path = "C:\\Music\\A\\Song.flac"
    data = struct.pack("<qqqi", 2, 123, 133_000_000_000_000_000, len(path) + 1) + (path + "\0").encode("utf-16-le")
    assert trashbin.parse_recycle_record(data) == (path, 133_000_000_000_000_000)
    old = struct.pack("<qqq", 1, 5, 7) + path.encode("utf-16-le").ljust(520, b"\0")
    assert trashbin.parse_recycle_record(old) == (path, 7)
    assert trashbin.parse_recycle_record(b"junk") is None
    # the newest record for a path wins
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    for name, when in (("$IAAA.flac", 1), ("$IBBB.flac", 9)):
        (bin_ / name).write_bytes(struct.pack("<qqqi", 2, 1, when, 3) + "a:x".encode("utf-16-le"))
        (bin_ / ("$R" + name[2:])).write_bytes(b"x")
    assert trashbin.newest_record([bin_], "a:x") == (bin_ / "$RBBB.flac", bin_ / "$IBBB.flac")
    assert trashbin.newest_record([bin_], "b:y") is None


def test_added_music_goes_and_a_replaced_copy_comes_back(tmp_path, lib):
    from musictools.core.util import trash
    library, opus = lib
    new = _flac(library / "A" / "B" / "02 New.flac")
    old = _flac(library / "A" / "B" / "01 Old.flac", "Old")
    better = library / "A" / "B" / "01 Old (better).flac"
    trash(old)                                   # what an upgrade does: the old copy goes to the trash
    shutil.copy(new, better)
    log = UndoLog(tmp_path / "undo")
    e = log.add("added", "Added 1 song and replaced 1", [{"path": str(new)}, {"path": str(better), "old": str(old)}])
    assert log.undo(Context(), e["id"], library, opus) == (2, [])
    assert not new.exists() and not better.exists() and old.exists()
