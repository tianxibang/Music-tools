"""The git-like merge of a device's changes with the main PC's (netsync.merge)."""

from musictools.core.netsync.merge import Journal, diff, merge_tags, plan


def rec(sha, audio, mtime=0):
    return {"size": 1, "mtime": mtime, "sha": sha, "audio": audio}


BASE = {"a.flac": rec("A", "a"), "b.flac": rec("B", "b"), "c.flac": rec("C", "c")}


def test_diff_finds_edits_moves_removals_and_new_songs():
    now = {"a.flac": rec("A2", "a"),                 # tags changed
           "x/b.flac": rec("B", "b"),                # moved
           "d.flac": rec("D", "d")}                  # new; c.flac removed
    ch = diff(BASE, now)
    assert {k: (c.kind, c.to) for k, c in ch.items()} == {
        "a.flac": ("edit", ""), "b.flac": ("move", "x/b.flac"), "c.flac": ("delete", ""), "d.flac": ("add", "")}
    assert diff(BASE, {**BASE, "a.flac": rec("A3", "other")})["a.flac"].kind == "replace"
    assert diff(BASE, dict(BASE)) == {}


def test_merge_tags_three_way():
    base = {"title": "One", "artist": "Band", "genre": "Rock"}
    mine = {"title": "One (Live)", "artist": "Band", "genre": "Rock"}
    theirs = {"title": "One", "artist": "The Band", "genre": "Pop"}
    assert merge_tags(base, mine, theirs) == ({"title": "One (Live)", "artist": "The Band", "genre": "Pop"}, {})
    merged, conflicts = merge_tags(base, {**mine, "genre": "Jazz"}, theirs)
    assert conflicts == {"genre": ("Jazz", "Pop")} and merged["genre"] == "Pop"


def test_one_sided_changes_are_sent_or_fetched():
    local = diff(BASE, {**BASE, "a.flac": rec("A2", "a")})
    remote = diff(BASE, {k: v for k, v in BASE.items() if k != "b.flac"})
    p = plan(local, remote)
    assert [(c.kind, c.path) for c in p.push] == [("edit", "a.flac")]
    assert [(c.kind, c.path) for c in p.pull] == [("delete", "b.flac")]
    assert not p.conflicts


def test_edits_of_different_fields_combine():
    local = diff(BASE, {**BASE, "a.flac": rec("A2", "a")})
    remote = diff(BASE, {**BASE, "a.flac": rec("A3", "a")})
    tags = {"title": "One", "artist": "Band"}
    p = plan(local, remote, {"a.flac": tags}, {"a.flac": {**tags, "title": "Uno"}},
             {"a.flac": {**tags, "artist": "Banda"}})
    assert not p.conflicts and len(p.combine) == 1
    assert p.combine[0][2] == {"title": "Uno", "artist": "Banda"}


def test_same_field_is_a_conflict_unless_a_setting_decides():
    local = diff(BASE, {**BASE, "a.flac": rec("A2", "a", mtime=200)})
    remote = diff(BASE, {**BASE, "a.flac": rec("A3", "a", mtime=100)})
    args = ({"a.flac": {"title": "One"}}, {"a.flac": {"title": "Uno"}}, {"a.flac": {"title": "Eins"}})
    p = plan(local, remote, *args)
    assert len(p.conflicts) == 1 and p.conflicts[0].fields == {"title": ("Uno", "Eins")}
    assert "title" in p.conflicts[0].describe()
    assert [c.rec["sha"] for c in plan(local, remote, *args, policy="main").pull] == ["A3"]
    assert [c.rec["sha"] for c in plan(local, remote, *args, policy="newest").push] == ["A2"]


def test_move_here_and_tag_edit_there_both_happen():
    local = diff(BASE, {**{k: v for k, v in BASE.items() if k != "b.flac"}, "x/b.flac": rec("B", "b")})
    remote = diff(BASE, {**BASE, "b.flac": rec("B2", "b")})
    p = plan(local, remote)
    assert not p.conflicts
    assert [(c.kind, c.to) for c in p.push] == [("move", "x/b.flac")]
    assert [c.kind for c in p.pull] == ["edit"]


def test_removed_on_one_side_and_changed_on_the_other_is_a_conflict():
    local = diff(BASE, {k: v for k, v in BASE.items() if k != "a.flac"})
    remote = diff(BASE, {**BASE, "a.flac": rec("A2", "a")})
    p = plan(local, remote)
    assert len(p.conflicts) == 1 and p.conflicts[0].describe() == "removed here, changed on the main PC"
    assert plan(remote, local).conflicts[0].describe() == "changed here, removed on the main PC"


def test_moves_to_different_places_conflict_and_the_same_change_is_no_change():
    rest = {k: v for k, v in BASE.items() if k != "c.flac"}
    local = diff(BASE, {**rest, "x/c.flac": rec("C", "c")})
    remote = diff(BASE, {**rest, "y/c.flac": rec("C", "c")})
    assert plan(local, remote).conflicts[0].describe().startswith("moved to x/c.flac here")
    p = plan(local, diff(BASE, {**rest, "x/c.flac": rec("C", "c")}))
    assert p.empty() and p.same == ["c.flac"]


def test_journal_keeps_entries_in_order(tmp_path):
    j = Journal(tmp_path / "changes.jsonl", device="Laptop")
    j.add("edit", "a.flac", "here", detail="title", t=1)
    j.add("move", "b.flac", "sent", to="x/b.flac", t=2)
    (tmp_path / "changes.jsonl").open("a").write('{"cut off')
    assert [e["kind"] for e in j.entries()] == ["edit", "move"]
    assert [e["path"] for e in j.entries(since=1)] == ["b.flac"]
    assert j.entries()[0]["device"] == "Laptop"
    j.trim(keep=1)
    assert [e["kind"] for e in j.entries()] == ["move"]
