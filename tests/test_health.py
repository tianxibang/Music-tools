"""Duplicate detection: copies vs. other versions of the same song, and cleaning up playlists after removal."""

from pathlib import Path

import pytest

from musictools.core import health, playlists
from musictools.core.tags import Track


def track(name, title, duration=200.0, artist="Caligula's Horse", bits=16):
    return Track(path=Path(f"/lib/{name}.flac"), duration=duration, bits=bits, sample_rate=44100,
                 tags={"artist": artist, "title": title})


def notes(tracks):
    """{file: (note, suggested for removal)} for the first duplicate group."""
    [group] = health.duplicate_groups(tracks)
    return {f.track.path.stem: (f.note, f.remove) for f in group}


def kinds(tracks):
    return {i.path.stem: i.kind for i in health.duplicate_issues(tracks)}


def test_demo_is_another_version_not_a_copy():
    # The case that went wrong: the demo was treated as a copy and the album version got trashed
    album, demo = track("Turntail", "Turntail", 270), track("Turntail demo", "Turntail (Pre-Production Demo 2015)",
                                                          271, bits=24)
    assert kinds([album, demo]) == {"Turntail": "Possible duplicate", "Turntail demo": "Possible duplicate"}
    assert notes([album, demo]) == {"Turntail": ("Original", False),
                                    "Turntail demo": ("Other version: demo", False)}


def test_real_copies_are_exact():
    a, b = track("a", "Marigold"), track("b", "Marigold", 201, bits=24)
    assert notes([a, b]) == {"b": ("Best copy (kept)", False), "a": ("Copy", True)}  # 24-bit kept


def test_remasters_and_features_are_the_same_recording():
    a, b = track("a", "Song (2011 Remaster)"), track("b", "Song (feat. Someone)")
    assert set(kinds([a, b]).values()) == {"Duplicate"}


def test_live_and_different_lengths_are_only_possible():
    studio, live, longer = track("s", "Song"), track("l", "Song (Live at Wembley)"), track("x", "Song", 260)
    n = notes([studio, live, longer])
    assert n["l"] == ("Other version: live", False)
    assert not any(remove for _, remove in n.values())


def test_copies_and_other_versions_are_one_group():
    # "Ain't It Fun": two copies plus a live version, every file listed exactly once
    a, b, live = track("a", "Song"), track("b", "Song", 199, bits=24), track("l", "Song (Live)")
    groups = health.duplicate_groups([a, b, live])
    assert len(groups) == 1 and len(groups[0]) == 3
    assert notes([a, b, live]) == {"b": ("Best copy (kept)", False), "a": ("Copy", True),
                                   "l": ("Other version: live", False)}


def test_songs_with_copies_come_first():
    versions_only = [track("o", "Alpha", artist="A"), track("od", "Alpha (Demo)", artist="A")]
    copies = [track("c1", "Zulu", artist="Z"), track("c2", "Zulu", artist="Z")]
    groups = health.duplicate_groups(versions_only + copies)
    assert groups[0][0].track.title == "Zulu"


def test_drop_removes_deleted_files_from_playlists(tmp_path):
    keep, gone = tmp_path / "keep.flac", tmp_path / "gone.flac"
    for f in (keep, gone):
        f.write_bytes(b"x")
    pl = playlists.new_path(tmp_path, "Mix")
    playlists.save(pl, [keep, gone])
    assert playlists.drop(tmp_path, [gone]) == 1
    assert playlists.load(pl) == [keep.resolve()]
    assert playlists.drop(tmp_path, [gone]) == 0


def test_non_latin_titles_are_different_songs():
    # These all used to normalise to an empty title, so one artist's songs looked like one song
    songs = [track(t, t, 200 + i * 10, artist="Vaundy") for i, t in enumerate(["東京フラッシュ", "怪獣の花唄", "踊り子"])]
    assert health.duplicate_groups(songs) == []
    assert health.duplicate_issues(songs) == []


def test_non_latin_copies_still_match():
    a, b = track("a", "怪獣の花唄", artist="Vaundy"), track("b", "怪獣の花唄", 201, artist="Vaundy")
    assert notes([a, b]) == {"a": ("Best copy (kept)", False), "b": ("Copy", True)}


def test_accents_fold_only_for_latin():
    assert health._norm("Café") == health._norm("CAFE")
    assert health._norm("が") != health._norm("か")
    assert health._norm("Кино") != health._norm("Кина")


def _flac(path, title, seconds=3, freq=440):
    import subprocess
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    f"sine=frequency={freq}:duration={seconds}", "-metadata", f"title={title}",
                    "-metadata", "artist=Band", "-metadata", "album=Record", "-metadata", "tracknumber=3/12",
                    str(path)], check=True)
    return path


def test_opus_copies_are_checked_against_their_source(tmp_path):
    import shutil

    import pytest

    from musictools.core import convert, library, tags
    from musictools.core.jobs import Context
    if not shutil.which("ffmpeg"):
        pytest.skip("needs ffmpeg")
    lib, opus = tmp_path / "lib", tmp_path / "opus"
    for name in ("Good", "Renamed", "Cut", "Garbage"):
        _flac(lib / f"{name}.flac", name)
    convert.convert(Context(), lib, opus, 64, 2)
    assert health.opus_checks(Context(), library.scan(lib), lib, opus) == []      # fresh copies are fine

    tags.write_tags(lib / "Renamed.flac", {"title": "Renamed (new title)"})        # edited outside the app
    _flac(tmp_path / "other" / "Cut.flac", "Cut", seconds=1)                       # a copy that's cut short
    [short] = convert.convert(Context(), tmp_path / "other", tmp_path / "other-opus", 64, 1)
    shutil.copy(short, opus / "Cut.opus")
    (opus / "Garbage.opus").write_bytes(b"not an opus file at all")
    found = {(i.path.name, i.kind) for i in health.opus_checks(Context(), library.scan(lib), lib, opus)}
    assert found == {("Renamed.opus", "Outdated phone copy"), ("Cut.opus", "Broken phone copy"),
                     ("Garbage.opus", "Broken phone copy")}
    issues = health.opus_checks(Context(), library.scan(lib), lib, opus)
    [renamed] = [i for i in issues if i.path.name == "Renamed.opus"]
    assert "title “Renamed”" in renamed.detail and renamed.source == lib / "Renamed.flac"


def test_copy_comparison_ignores_number_formats():
    src = track("a", "Song")
    src.tags.update(tracknumber="3/12", album="Record")
    copy = track("a", "Song")
    copy.tags.update(tracknumber="03", album="Record")
    assert health.compare_copy(src, copy) == []
    src.lyrics = "words"
    copy.lyrics = "lines"
    copy.duration = 150.0
    found = dict(health.compare_copy(src, copy))
    assert "cut short" in found["Broken phone copy"]
    assert found["Outdated phone copy"] == "Synced lyrics, the source has word-synced ones"


def test_the_same_file_in_two_formats_is_a_duplicate_even_without_tags():
    """Song.flac and Song.m4a with no tags: the same song, and they'd make one phone copy between them."""
    flac = Track(path=Path("/lib/100 Years.flac"), duration=298.4, bits=16, sample_rate=44100, size=2)
    m4a = Track(path=Path("/lib/100 Years.m4a"), duration=298.4, bits=16, sample_rate=44100, size=1)
    other = Track(path=Path("/lib/Other/100 Years.flac"), duration=200.0, size=1)    # another folder: not the same
    [group] = health.duplicate_groups([flac, m4a, other])
    assert {f.track.path.name: f.remove for f in group} == {"100 Years.flac": False, "100 Years.m4a": True}
    assert [[t.path.name for t in g] for g in health.shared_phone_copies([flac, m4a, other])] == \
        [["100 Years.flac", "100 Years.m4a"]]


def test_lossless_audio_inside_an_m4a_has_its_length(tmp_path):
    import shutil
    import subprocess
    if not shutil.which("ffmpeg"):
        pytest.skip("needs ffmpeg")
    from musictools.core.tags import read_track
    path = tmp_path / "song.m4a"
    r = subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                        "sine=frequency=440:duration=4", "-c:a", "flac", "-strict", "experimental", "-f", "mp4",
                        str(path)])
    if r.returncode:
        pytest.skip("this ffmpeg can't put FLAC in an .m4a")
    import mutagen

    from musictools.core import tags
    real = tags._open_easy

    def zero_length(p):                 # how mutagen reads some FLAC-in-.m4a files (made by other apps): 0 s long
        m = real(p)
        m.info.length = 0
        return m
    tags._open_easy, before = zero_length, tags._open_easy
    try:
        assert mutagen.File(path).info.length > 0 and abs(read_track(path).duration - 4) < 0.2
    finally:
        tags._open_easy = before
