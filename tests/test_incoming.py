"""The main PC's side of merging: changes a follower computer sends (netsync.incoming and its routes)."""

import shutil

import pytest

from musictools.core import tags
from musictools.core.jobs import Context
from musictools.core.netsync import audiofile
from musictools.core.netsync.client import SyncError

from test_follow import files, make, pcs  # noqa: F401  (pcs is a fixture)

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")


def synced(f, root="library"):
    """{path: sha256 at the last sync}"""
    return {k: v[2] for k, v in f.state["synced"][root].items()}


@pytest.fixture
def two(pcs):  # noqa: F811
    main, laptop, f, server = pcs
    f.sync(Context())
    return main, laptop, f, server, f.client()


def test_new_tags_go_to_the_song_and_its_opus_copy(two):
    main, laptop, f, server, c = two
    song = laptop.library / "Band-One.flac"
    tags.write_tags(song, {"title": "One (Live)", "genre": ""})
    tags.set_picture(song, b"\xff\xd8\xff\xe0 not really a jpeg", "image/jpeg")
    before = audiofile.hashes(main.library / "Band-One.flac")[1]
    res = c.push_head("Band-One.flac", audiofile.read_head(song), synced(f)["Band-One.flac"])
    assert set(res["changed"]) == {"title", "genre", "cover"}
    there = main.library / "Band-One.flac"
    assert audiofile.hashes(there) == (res["sha256"], before)
    assert res["sha256"] == audiofile.hashes(song)[0]            # byte for byte what the laptop has
    opus = tags.read_track(main.opus / "Band-One.opus").tags
    assert opus["title"] == "One (Live)" and "genre" not in opus
    assert tags.get_picture(main.opus / "Band-One.opus")[0].startswith(b"\xff\xd8")
    assert [e["kind"] for e in server.journal.entries() if e["state"] == "done"] == ["edit"]

    # sent again on top of the old version: refused, with the main PC's version to merge with
    with pytest.raises(SyncError) as e:
        c.push_head("Band-One.flac", audiofile.read_head(song), synced(f)["Band-One.flac"])
    assert e.value.stale and e.value.data["current"] == res["sha256"]


def test_a_head_that_would_change_the_audio_is_refused(two):
    main, laptop, f, server, c = two
    other = laptop.library / "Band-Two.flac"
    with pytest.raises(SyncError) as e:      # Two's head on One's audio is fine, but a head with no fLaC isn't
        c.push_head("Band-One.flac", b"not a head" + audiofile.read_head(other)[:100], synced(f)["Band-One.flac"])
    assert e.value.status == 400
    assert audiofile.hashes(main.library / "Band-One.flac")[0] == synced(f)["Band-One.flac"]


def test_moves_take_the_opus_copy_along(two):
    main, laptop, f, server, c = two
    sha = synced(f)["Band-Two.flac"]
    c.move("Band-Two.flac", "Band/Two.flac", sha)
    assert (main.library / "Band/Two.flac").exists() and (main.opus / "Band/Two.opus").exists()
    assert not (main.library / "Band-Two.flac").exists() and not (main.opus / "Band-Two.opus").exists()
    # the laptop moved its Opus copy too: already done
    assert c.move("Band-Two.opus", "Band/Two.opus", synced(f, "opus")["Band-Two.opus"], root="opus")["already"]
    with pytest.raises(SyncError) as e:
        c.move("Band-Three.flac", "Band-One.flac", synced(f)["Band-Three.flac"])
    assert e.value.status == 400 and "another file" in str(e.value)


def test_whole_files_new_opus_copies_and_replaced_songs(two, tmp_path):
    main, laptop, f, server, c = two
    made = laptop.opus / "Extra.opus"
    shutil.copy(laptop.opus / "Band-One.opus", made)
    assert c.put_file("Extra.opus", made)["sha256"] == audiofile.hashes(made)[0]
    assert (main.opus / "Extra.opus").read_bytes() == made.read_bytes()
    with pytest.raises(SyncError) as e:                          # new songs go through the inbox
        c.put_file("Five.flac", laptop.library / "Band-One.flac", root="library")
    assert e.value.status == 400
    new = make(tmp_path / "re-ripped.flac", "One", 900)
    c.put_file("Band-One.flac", new, expect=synced(f)["Band-One.flac"], root="library")
    assert (main.library / "Band-One.flac").read_bytes() == new.read_bytes()
    assert len(list((tmp_path / "trash").iterdir())) == 1        # the old version is in the trash


def test_removals_wait_for_approval(two):
    main, laptop, f, server, c = two
    it = c.request_delete("Band-Three.flac", synced(f)["Band-Three.flac"])
    assert it["state"] == "waiting" and (main.library / "Band-Three.flac").exists()
    assert c.request_delete("Band-Three.flac", synced(f)["Band-Three.flac"])["id"] == it["id"]
    assert [i["path"] for i in server.deletions.waiting()] == ["Band-Three.flac"]
    server.decide_deletion(it["id"], approve=True)
    assert not (main.library / "Band-Three.flac").exists() and not (main.opus / "Band-Three.opus").exists()
    assert [i["state"] for i in c.deletions()] == ["approved"]

    it = c.request_delete("Band-Two.flac", synced(f)["Band-Two.flac"])
    server.decide_deletion(it["id"], approve=False)
    assert (main.library / "Band-Two.flac").exists()
    assert {i["path"]: i["state"] for i in c.deletions()}["Band-Two.flac"] == "refused"
    assert [e["state"] for e in server.journal.entries() if e["kind"] == "delete" and e["state"] != "fetched"] == \
        ["waiting", "done", "waiting", "refused"]


def test_change_logs_are_shared(two):
    main, laptop, f, server, c = two
    c.send_log([{"time": 5, "kind": "edit", "path": "Band-One.flac", "state": "sent", "detail": "title"},
                {"kind": 3}])                                       # junk is skipped
    log = [e for e in c.log() if e["state"] == "sent"]
    assert [(e["kind"], e["path"], e["time"]) for e in log] == [("edit", "Band-One.flac", 5)]
    assert log[0]["device"] != "" and c.log(since=5) == [e for e in c.log() if e["time"] > 5]
    assert {e["state"] for e in c.log()} == {"sent", "fetched"}   # the first sync's downloads, from the laptop


def test_lyrics_files_from_other_apps_are_accepted_and_move_with_their_song(tmp_path):
    """.mlrc files (lyrics with translations, from another player) sync and move like .lrc files."""
    import hashlib
    import io
    from musictools.core import lyrics
    library, opus = tmp_path / "lib", tmp_path / "opus"
    library.mkdir()
    opus.mkdir()
    data = b"[x-mlrc:2]\nHello\n[x-translated:0:Hallo]\n"
    from musictools.core.netsync import incoming
    incoming.receive_file("library", "A - Song.mlrc", io.BytesIO(data), len(data), hashlib.sha256(data).hexdigest(),
                          "", library, opus)
    assert (library / "A - Song.mlrc").read_bytes() == data
    (library / "A - Song.flac").write_bytes(b"x")
    lyrics.move_sidecar(library / "A - Song.flac", library / "B" / "A - Song.flac")
    assert (library / "B" / "A - Song.mlrc").read_bytes() == data and not (library / "A - Song.mlrc").exists()
