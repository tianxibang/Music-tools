"""A follower computer working on its own and merging with the main PC (netsync.follow_merge), end to end."""

import shutil

import pytest

from musictools.core import tags
from musictools.core.jobs import Context
from musictools.core.organize import apply_moves

from test_follow import files, make, pcs  # noqa: F401  (pcs is a fixture)

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")


def title(p):
    return tags.read_track(p).tag("title")


@pytest.fixture
def two(pcs):  # noqa: F811
    main, laptop, f, server = pcs
    f.sync(Context())
    server.hashes.worker.join(10)
    return main, laptop, f, server


def test_tag_edits_made_anywhere_are_sent_and_the_opus_copies_follow(two):
    main, laptop, f, server = two
    tags.write_tags(laptop.library / "Band-One.flac", {"title": "One (Live)"})   # e.g. from the Enhance page
    f.sync(Context(), send=False)
    assert title(main.library / "Band-One.flac") == "One"                         # not sent yet
    assert title(laptop.library / "Band-One.flac") == "One (Live)"                # and not overwritten
    assert [e["state"] for e in f.journal.entries() if e["kind"] == "edit"] == ["here"]
    res = f.sync(Context(), send=True)
    assert res["sent"] == 1
    assert title(main.library / "Band-One.flac") == "One (Live)"
    assert title(main.opus / "Band-One.opus") == "One (Live)"                     # the main PC's Opus copy
    assert title(laptop.opus / "Band-One.opus") == "One (Live)"                   # fetched back here
    assert f.sync(Context(), send=True)["got"] == 0 and f.state["last"]["sent"] == 0


def test_different_fields_combine(two):
    main, laptop, f, server = two
    tags.write_tags(laptop.library / "Band-Two.flac", {"title": "Two (Remix)"})
    tags.write_tags(main.library / "Band-Two.flac", {"genre": "Pop"})
    f.sync(Context(), send=True)
    for p in (main.library / "Band-Two.flac", laptop.library / "Band-Two.flac"):
        t = tags.read_track(p)
        assert (t.tag("title"), t.tag("genre")) == ("Two (Remix)", "Pop")
    assert not f.conflicts()


def test_same_field_conflict_waits_then_keep_mine(two):
    main, laptop, f, server = two
    tags.write_tags(laptop.library / "Band-Two.flac", {"genre": "Jazz"})
    tags.write_tags(main.library / "Band-Two.flac", {"genre": "Metal", "title": "Two!"})
    res = f.sync(Context(), send=True)
    assert res["conflicts"] == 1
    [c] = f.conflicts()
    assert c["fields"] == {"genre": ["Jazz", "Metal"]} and "genre" in c["what"]
    assert tags.read_track(main.library / "Band-Two.flac").tag("genre") == "Metal"
    assert tags.read_track(laptop.library / "Band-Two.flac").tag("genre") == "Jazz"   # left alone
    f.resolve("library", "Band-Two.flac", "mine")
    f.sync(Context(), send=True)
    t = tags.read_track(main.library / "Band-Two.flac")
    assert (t.tag("genre"), t.tag("title")) == ("Jazz", "Two!")      # mine where they clashed, theirs elsewhere
    assert not f.conflicts()


def test_conflict_use_the_main_pcs(two):
    main, laptop, f, server = two
    tags.write_tags(laptop.library / "Band-Two.flac", {"genre": "Jazz"})
    tags.write_tags(main.library / "Band-Two.flac", {"genre": "Metal"})
    f.sync(Context(), send=True)
    f.resolve("library", "Band-Two.flac", "main")
    f.sync(Context(), send=True)
    assert tags.read_track(laptop.library / "Band-Two.flac").tag("genre") == "Metal"
    assert tags.read_track(main.library / "Band-Two.flac").tag("genre") == "Metal"
    assert not f.conflicts() and f.state["take_main"] == []


def test_the_setting_can_decide_conflicts(two):
    main, laptop, f, server = two
    laptop.update(follow_conflicts="main")
    tags.write_tags(laptop.library / "Band-Two.flac", {"genre": "Jazz"})
    tags.write_tags(main.library / "Band-Two.flac", {"genre": "Metal"})
    assert f.sync(Context(), send=True)["conflicts"] == 0
    assert tags.read_track(laptop.library / "Band-Two.flac").tag("genre") == "Metal"
    assert any(e["state"] == "decided" for e in f.journal.entries())


def test_organizing_here_moves_the_songs_on_the_main_pc(two):
    main, laptop, f, server = two
    apply_moves(Context(), [(laptop.library / "Band-Three.flac", laptop.library / "Band/Three.flac")],
                library=laptop.library, opus=laptop.opus)
    f.sync(Context(), send=True)
    assert (main.library / "Band/Three.flac").exists() and not (main.library / "Band-Three.flac").exists()
    assert (main.opus / "Band/Three.opus").exists()
    assert files(laptop.library) == files(main.library) and files(laptop.opus) == files(main.opus)
    assert f.sync(Context(), send=True)["got"] == 0


def test_moves_on_the_main_pc_move_the_copy_here(two):
    main, laptop, f, server = two
    apply_moves(Context(), [(main.library / "Band-One.flac", main.library / "Band/One.flac")],
                library=main.library, opus=main.opus)
    res = f.sync(Context())
    assert res["got"] == 0                                           # moved here too, not downloaded again
    assert files(laptop.library) == files(main.library) and files(laptop.opus) == files(main.opus)


def test_removals_wait_for_the_main_pc(two):
    main, laptop, f, server = two
    (laptop.library / "Band-One.flac").unlink()
    (laptop.opus / "Band-One.opus").unlink()
    f.sync(Context(), send=True)
    assert (main.library / "Band-One.flac").exists()                 # waiting for your OK there
    assert not (laptop.library / "Band-One.flac").exists()           # and not downloaded again here
    waiting = server.deletions.waiting()
    assert [i["path"] for i in waiting] == ["Band-One.flac"]   # its Opus copy goes with it
    for i in waiting:
        server.decide_deletion(i["id"], approve=True)
    f.sync(Context(), send=True)
    assert not (main.library / "Band-One.flac").exists() and not (main.opus / "Band-One.opus").exists()
    assert f.state["deletions"] == {} and "Band-One.flac" not in f.state["synced"]["library"]


def test_refused_removals_come_back(two):
    main, laptop, f, server = two
    laptop.update(follow_get="flac")
    (laptop.library / "Band-One.flac").unlink()
    f.sync(Context(), send=True)
    [i] = server.deletions.waiting()
    server.decide_deletion(i["id"], approve=False)
    f.sync(Context(), send=True)
    assert (laptop.library / "Band-One.flac").exists()
    assert f.sync(Context(), send=True)["got"] == 0 and not server.deletions.waiting()


def test_songs_converted_or_imported_here_go_to_the_main_pc(two, tmp_path):
    main, laptop, f, server = two
    laptop.update(follow_get="flac")                                 # it doesn't download the Opus versions
    shutil.rmtree(laptop.opus)
    new = make(laptop.library / "Band-Five.flac", "Five", 900)       # imported here
    f.sync(Context(), send=True)
    assert (main.library / "Band-Five.flac").exists() and (main.opus / "Band-Five.opus").exists()
    # converted here: an Opus copy the main PC doesn't have yet
    laptop.opus.mkdir(parents=True)
    shutil.copy(main.opus / "Band-One.opus", laptop.opus / "Extra.opus")
    shutil.copy(main.opus / "Band-Two.opus", laptop.opus / "Band-Two.opus")   # it has this one: kept as is
    before = (main.opus / "Band-Two.opus").stat().st_mtime_ns
    f.sync(Context(), send=True)
    assert (main.opus / "Extra.opus").exists()
    assert (main.opus / "Band-Two.opus").stat().st_mtime_ns == before
    assert new.exists()


def test_an_edit_in_the_same_second_as_the_sync_is_still_seen(two):
    import os
    main, laptop, f, server = two
    song = laptop.library / "Band-One.flac"
    size, mtime = f.state["synced"]["library"]["Band-One.flac"][:2]
    tags.write_tags(song, {"title": "Uno"})                       # FLAC padding: often the same size
    os.utime(song, ns=(mtime * 10**9 + 400_000_000,) * 2)          # and within the same second
    f.sync(Context(), send=True)
    assert title(main.library / "Band-One.flac") == "Uno"


def test_an_edit_on_the_main_pc_in_the_same_second_is_still_seen(two):
    import os
    main, laptop, f, server = two
    there = main.library / "Band-One.flac"
    size, mtime = f.state["synced"]["library"]["Band-One.flac"][:2]
    tags.write_tags(there, {"title": "Uno"})
    os.utime(there, ns=(mtime * 10**9 + 400_000_000,) * 2)         # same second as at the last sync
    f.sync(Context())
    assert title(laptop.library / "Band-One.flac") == "Uno"
