"""Home's numbers: what's complete, what was added when."""

import time
from pathlib import Path

from musictools.core import overview
from musictools.core.tags import Track


def track(name, mtime=0, **kw):
    tags = {"title": name, "artist": kw.pop("artist", "A"), "album": kw.pop("album", "X")}
    if genre := kw.pop("genre", None):
        tags["genre"] = genre
    return Track(path=Path(f"/lib/{name}.flac"), mtime=mtime, tags=tags, size=1000, duration=180, **kw)


def test_first_run_dates_songs_by_their_files_later_songs_by_when_they_appear(tmp_path):
    store = overview.AddedDates(tmp_path / "added.json")
    old = [track("a", mtime=1000), track("b", mtime=2000)]
    dates = store.update(old, "/lib", now=50_000)
    assert dates == {Path("/lib/a.flac"): 1000, Path("/lib/b.flac"): 2000}
    # a song copied in later with an old file date still counts as added now; a removed one is forgotten
    again = overview.AddedDates(tmp_path / "added.json")
    dates = again.update([old[0], track("c", mtime=10)], "/lib", now=60_000)
    assert dates == {Path("/lib/a.flac"): 1000, Path("/lib/c.flac"): 60_000}
    assert "b.flac" not in (tmp_path / "added.json").read_text()


def test_summary_counts_and_shares():
    now = time.mktime((2026, 12, 26, 12, 0, 0, 0, 0, -1))
    songs = [track("a", artist="P", genre="Indie", has_art=True, lyrics="lines", rg_gain=-6.0),
             track("b", artist="P", genre="Indie", has_art=True, lyrics="plain"),
             track("c", artist="Q", album="Y", sample_rate=96000, bits=24),
             Track(path=Path("/lib/broken.flac"), error="Not a recognised audio file")]
    added = {songs[0].path: now - 86400, songs[1].path: now - 40 * 86400, songs[2].path: now - 400 * 86400}
    s = overview.summarize(songs, added, pending=[songs[2].path], now=now)
    assert (s["songs"], s["albums"], s["artists"], s["added_week"]) == (3, 2, 2, 1)
    c = s["complete"]
    assert c["covers"]["pct"] == 67 and c["lyrics"]["count"] == 2 and c["lyrics"]["synced"] == 1
    assert c["levelling"]["count"] == 1 and c["phone"]["count"] == 2 and c["tags"]["pct"] == 100
    assert s["top_artist"] == ("P", 2) and s["top_genre"] == ("Indie", 2)
    assert s["quality"] == {"cd": 2, "hires": 1, "lossy": 0}
    assert [t.title for t in s["recent"]] == ["a", "b", "c"]
    assert s["months"][-1] == (2026, 12, 1) and s["months"][-2] == (2026, 11, 1) and len(s["months"]) == 12
    assert [t.title for t in s["no_cover"]] == ["c"]


def test_empty_library():
    s = overview.summarize([], {})
    assert s["songs"] == 0 and s["complete"]["covers"]["pct"] == 0 and s["top_artist"] is None


def test_storage(tmp_path):
    (tmp_path / "lib").mkdir()
    (tmp_path / "lib" / "a.flac").write_bytes(b"x" * 5000)
    (tmp_path / "opus").mkdir()
    (tmp_path / "opus" / "a.opus").write_bytes(b"x" * 1000)
    sp = overview.storage(tmp_path / "lib", tmp_path / "opus")
    assert sp["library"] == 5000 and sp["copies"] == 1000 and sp["copies_here"] and sp["free"] > 0
    assert overview.storage(tmp_path / "missing", tmp_path / "opus") is None
