"""The app frame: the sidebar, the Ctrl K palette and the Activity bar."""

import os
import time

import pytest

from musictools.core.util import SETTINGS, Settings


@pytest.fixture(scope="module")
def qapp():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        from PySide6.QtWidgets import QApplication
    except ImportError as e:  # a CI runner without Qt's graphics libraries (libEGL)
        pytest.skip(f"Qt widgets unavailable: {e}")
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(tmp_path, monkeypatch, qapp):
    monkeypatch.setattr(Settings, "path", tmp_path / "settings.json")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    saved = dict(SETTINGS)
    SETTINGS["auto_upkeep"] = False                    # no upkeep jobs of its own while a test runs
    from musictools.core import undo
    from musictools.ui import theme, update_dialog
    monkeypatch.setattr(update_dialog, "check_on_startup", lambda win: None)
    monkeypatch.setattr(undo, "_LOG", undo.UndoLog(tmp_path / "undo"))      # each test its own undo log
    (tmp_path / "data").mkdir(exist_ok=True)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))          # and its own trash
    theme.apply(qapp, "dark", "violet", write_dir=tmp_path)
    from musictools.ui.main_window import MainWindow
    win = MainWindow()
    yield win
    if win.jobs.busy:                   # a test that failed half-way: stop its job, or closing asks about it
        win.jobs.cancel()
        wait(qapp, lambda: not win.jobs.busy, timeout=10)
    win.close()
    _delete(win)
    SETTINGS.clear()
    SETTINGS.update(saved)


def wait(qapp, until, timeout=5):
    end = time.time() + timeout
    while not until() and time.time() < end:
        qapp.processEvents()
        time.sleep(0.01)
    return until()


def test_sidebar_switches_pages_and_remembers_collapsing(window):
    from musictools.ui.pages.lyrics import LyricsPage
    from musictools.ui.pages.settings import SettingsPage
    side = window.sidebar
    idx = window.pages.index(window.page(LyricsPage))
    side.buttons[idx].click()
    assert window.stack.currentWidget() is window.page(LyricsPage)
    assert side.buttons[idx].isChecked()
    assert window.go(SettingsPage) is window.page(SettingsPage) and side.buttons[window.stack.currentIndex()].isChecked()

    side.set_collapsed(True, animate=False)
    assert side.width() == 68 and not side.name.isVisible() and SETTINGS["sidebar_collapsed"] is True
    assert side.buttons[idx].toolTip() == "Lyrics"
    side.set_badge(idx, 3)
    assert side.buttons[idx].toolTip() == "Lyrics · 3"
    side.set_collapsed(False, animate=False)
    assert side.width() == 236 and SETTINGS["sidebar_collapsed"] is False


def test_palette_finds_pages_actions_and_settings(window, qapp):
    from musictools.ui import theme
    entries = window.palette_entries()
    titles = {e["title"] for e in entries}
    for page in window.pages:
        assert page.title in titles or f"{page.title} Music Tools" in titles     # About: "About Music Tools"
    assert {"Bring everything up to date", "Check every song now", "Accent colour: Teal"} <= titles
    assert all(callable(e["run"]) for e in entries)

    pal = window.palette
    pal.open_()
    pal.box.setText("accent teal")
    item = pal.list.currentItem()
    assert item.text().startswith("Accent colour: Teal")
    pal._run(item)
    assert theme.ACCENT_NAME == "teal" and SETTINGS["accent"] == "teal"

    pal.open_()
    pal.box.setText("no such thing at all")
    assert pal.list.item(0).text() == "Nothing found"


def test_activity_bar_follows_jobs(window, qapp):
    bar = window.activity

    def job(ctx):
        ctx.log("Working on it", "head")
        ctx.progress(1, 2, "half way")
        ctx.log("2 songs converted", "ok")

    assert window.jobs.start("Convert", job)
    assert wait(qapp, lambda: not window.jobs.busy and bar.entries)
    e = bar.entries[0]
    assert (e["name"], e["outcome"], e["summary"]) == ("Convert", "ok", "2 songs converted")
    assert "Convert: 2 songs converted" in bar.text.text()
    assert "2 songs converted" in bar.panel.log.toPlainText()
    assert bar.panel.history.count() == 1

    def broken(ctx):
        raise OSError("disk full")

    assert window.jobs.start("Import", broken)
    assert wait(qapp, lambda: len(bar.entries) == 2)
    assert bar.entries[0]["outcome"] == "error" and "disk full" in bar.entries[0]["summary"]

    bar.toggle_btn.setChecked(True)
    assert bar.panel.isVisibleTo(bar.panel.parentWidget()) and bar.panel.width() > 200
    bar.toggle_btn.setChecked(False)
    assert not bar.panel.isVisibleTo(bar.panel.parentWidget())


def test_cancel_says_stopping_at_once_and_ends_the_job(window, qapp):
    bar = window.activity

    def slow(ctx):
        for i in range(500):
            ctx.progress(i, 500, f"step {i}")
            time.sleep(0.01)
            ctx.check()

    assert window.jobs.start("Health check", slow)
    assert wait(qapp, lambda: bar.cancel.isVisibleTo(bar) and bar.bar.isVisibleTo(bar))
    bar.cancel.click()
    assert bar.cancel.text() == "Stopping…" and not bar.cancel.isEnabled() and bar.text.text() == "Stopping…"
    assert wait(qapp, lambda: not window.jobs.busy, timeout=3)
    assert bar.entries[0]["outcome"] == "cancelled"
    assert window.jobs.start("Again", lambda ctx: None)       # the button is ready for the next job
    assert wait(qapp, lambda: not window.jobs.busy)
    assert bar.cancel.text() == "Cancel"


def test_home_shows_the_library_and_what_needs_you(window, qapp, monkeypatch):
    from pathlib import Path

    from musictools.core.tags import Track
    from musictools.ui.pages.home import HomePage, greeting
    home = window.page(HomePage)
    assert window.stack.currentWidget() is home and window.sidebar.buttons[window.pages.index(home)].isChecked()
    tracks = [Track(path=Path(f"/lib/{n}.flac"), mtime=time.time(), size=10, duration=60,
                    tags={"title": n, "artist": "A", "album": "X"}, has_art=n != "b") for n in "abc"]
    monkeypatch.setattr(window.store, "tracks", tracks)
    from musictools.core.overview import summarize
    home._show((summarize(tracks, {t.path: t.mtime for t in tracks}, [tracks[0].path]), None, [tracks[0].path], {}))
    assert home.stats["songs"][0].text() == "3" and "this week" in home.stats["songs"][1].text()
    assert set(home.cards) == {"copies", "covers"}
    assert window.sidebar.buttons[window.pages.index(home)].badge == "2"
    assert "1 song without a cover" in home.cards["covers"].title.text()
    assert home.recent.tracks[0].title in "abc" and home.recent.tiles
    home._mark("covers", "Looking them up")
    assert all(b.isHidden() for b in home.cards["covers"].buttons)
    assert greeting(8) == "Good morning" and greeting(20) == "Good evening"
    home.resize(900, 700)
    home._lay_out(False)
    assert home.numbers.parentWidget() is not None and home.below_head.indexOf(home.numbers) == 0
    home._lay_out(True)
    assert home.below_head.indexOf(home.numbers) == -1

    # the same song twice in two formats: they'd share one phone copy, so Home says so and shows the duplicates
    twin = Track(path=Path("/lib/a.m4a"), mtime=time.time(), size=5, duration=60, tags={})
    monkeypatch.setattr(window.store, "tracks", tracks + [twin])
    window.store.loaded_once = True
    home.refresh_attention()
    assert "2 songs would share one phone copy" in home.cards["shared"].title.text()
    from musictools.ui.pages import health as health_page
    shown = []
    monkeypatch.setattr(health_page.DuplicatesDialog, "exec", lambda self: shown.append(self) or 0)
    home.cards["shared"].buttons[0].click()
    assert len(shown) == 1 and window.stack.currentWidget() is window.page(health_page.HealthPage)


def test_a_cancelled_automatic_sync_isnt_started_again_at_once(window, monkeypatch):
    from musictools.ui.pages.phone import PhonePage
    panel = window.page(PhonePage).follower_panel
    started = []
    monkeypatch.setattr(panel, "sync", lambda manual, full=False: started.append(manual))
    monkeypatch.setitem(SETTINGS, "role", "follower")
    monkeypatch.setitem(SETTINGS, "follow_auto", True)
    monkeypatch.setattr(type(panel.follower), "main", property(lambda self: {"name": "Main"}))
    panel.follower.state["last"] = {}
    panel._tick()
    assert started == [False]                                  # overdue: it starts
    window.jobs.finished.emit("Automatic sync", "cancelled", "")
    panel._tick()
    assert started == [False]                                  # cancelled: it waits a whole interval
    panel._paused_until = 0
    panel._tick()
    assert started == [False, False]


def test_home_starts_the_pipeline(window, qapp, monkeypatch):
    from musictools.ui.pages.home import HomePage
    ran = []
    monkeypatch.setattr(window.upkeep, "check", lambda manual=False: ran.append(manual))
    home = window.page(HomePage)
    assert "Make phone copies" in home.update_btn.toolTip()
    home.update_btn.click()
    assert ran == [True]
    assert window.jobs.start("Something", lambda ctx: time.sleep(0.3))
    assert not home.update_btn.isEnabled()
    assert wait(qapp, lambda: not window.jobs.busy) and wait(qapp, lambda: home.update_btn.isEnabled())


def test_upkeep_runs_when_songs_arrive_and_says_what_it_did(window, qapp, tmp_path, monkeypatch):
    from musictools.core import pipeline
    page, lib = _library_window(window, qapp, tmp_path, 1)
    ran = []
    monkeypatch.setattr(pipeline, "run", lambda ctx, settings, steps: ran.append(list(steps)))
    up = window.upkeep
    monkeypatch.setitem(SETTINGS, "auto_upkeep", True)
    up._snap, up._due = None, False
    up._compare(frozenset({("a", 1)}))                         # the first look: nothing new since the start
    assert not ran
    up._compare(frozenset({("a", 1), ("b", 2)}))               # a song arrived: wait until it's settled
    assert not ran and "waiting" in up.status
    up._compare(frozenset({("a", 1), ("b", 2)}))               # settled: what needs doing?
    assert wait(qapp, lambda: ran, timeout=10)                 # the song has no phone copy yet
    assert ran[0][:2] == ["convert", "art"]
    assert wait(qapp, lambda: not window.jobs.busy)
    assert wait(qapp, lambda: "phone cop" in window.undoer.toast.text.text())


def test_dropped_music_is_added_and_can_be_undone(window, qapp, tmp_path, monkeypatch):
    import shutil
    import subprocess
    if not shutil.which("ffmpeg"):
        pytest.skip("needs ffmpeg")
    from musictools.core import pipeline
    monkeypatch.setattr(pipeline, "run", lambda *a, **k: None)
    page, lib = _library_window(window, qapp, tmp_path, 1)
    src = tmp_path / "downloads"
    src.mkdir()
    new = src / "fresh.flac"
    subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    "sine=frequency=550:duration=1", "-metadata", "title=Fresh", "-metadata", "artist=Other",
                    "-metadata", "album=New One", str(new)], check=True)
    monkeypatch.setitem(SETTINGS, "new_music", "auto")
    monkeypatch.setattr("musictools.core.convert.convert", lambda *a, **k: None)
    window.adder.add([src])
    assert wait(qapp, lambda: "Added 1 song" in window.undoer.toast.text.text(), timeout=20)
    added = [p for p in lib.rglob("*.flac") if "Fresh" in p.name]
    assert added and new.exists()                              # copied in: the source stays as it was
    window.undoer.undo()
    assert not added[0].exists()
    window.adder.add([lib])                                    # the library itself isn't added to itself
    assert "in your library already" in window.undoer.toast.text.text()


def _library_window(window, qapp, tmp_path, n=3):
    import shutil
    import subprocess
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg isn't installed")
    lib = tmp_path / "lib"
    for i in range(n):
        p = lib / "Band" / "Record" / f"{i + 1:02} Song {i + 1}.flac"
        p.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                        "sine=frequency=440:duration=1", "-metadata", f"title=Song {i + 1}", "-metadata",
                        "artist=Band", "-metadata", "album=Record", str(p)], check=True)
    SETTINGS.update(library=str(lib), opus=str(tmp_path / "opus"))
    from musictools.ui.pages.library import LibraryPage
    page = window.go(LibraryPage)
    assert wait(qapp, lambda: not window.store.loading, timeout=15)   # the scan the window started itself
    window.store.reload()
    assert wait(qapp, lambda: len(page.model.tracks) == n, timeout=15)
    return page, lib


def test_library_edits_the_selected_songs(window, qapp, tmp_path):
    from musictools.core.tags import read_track
    page, lib = _library_window(window, qapp, tmp_path)
    first = lib / "Band" / "Record" / "01 Song 1.flac"
    page.select_path(first)
    assert [t.path for t in page.panel.tracks] == [first] and page.panel.name.text() == "Song 1"
    page.panel.fields["genre"].setText("Jazz")
    page.panel._dirty(page.panel.fields["genre"])
    page.panel.fields["genre"].editingFinished.emit()          # Enter, or leaving the field: saved
    assert read_track(first).tag("genre") == "Jazz"
    assert not page.panel.changes()                            # nothing waiting any more
    toast = window.undoer.toast
    assert not toast.isHidden() and "genre" in toast.text.text() and not toast.action.isHidden()
    toast.action.click()                                       # Undo
    assert wait(qapp, lambda: read_track(first).tag("genre") != "Jazz")
    assert "Undone" in toast.text.text()
    page.panel.fields["genre"].setText("Jazz")
    page.panel._dirty(page.panel.fields["genre"])
    page.panel.save_tags()
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent
    qapp.sendEvent(window, QKeyEvent(QEvent.KeyPress, Qt.Key_Z, Qt.ControlModifier))      # Ctrl+Z
    qapp.sendEvent(window, QKeyEvent(QEvent.KeyRelease, Qt.Key_Z, Qt.ControlModifier))
    qapp.sendEvent(window, QKeyEvent(QEvent.KeyRelease, Qt.Key_Control, Qt.NoModifier))
    assert wait(qapp, lambda: read_track(first).tag("genre") != "Jazz")
    page.panel.fields["genre"].setText("Jazz")
    page.panel._dirty(page.panel.fields["genre"])
    page.panel.save_tags()

    # many at once: a field that differs stays as it is, a changed one goes on all of them
    page.view.selectAll()
    assert len(page.panel.tracks) == 3 and page.panel.fields["title"].placeholderText() == "(multiple values)"
    page.panel.fields["album"].setText("Other Record")
    page.panel._dirty(page.panel.fields["album"])
    page.panel.save_tags()
    tracks = [read_track(p) for p in sorted(lib.rglob("*.flac"))]
    assert {t.album for t in tracks} == {"Other Record"} and [t.title for t in tracks] == ["Song 1", "Song 2", "Song 3"]


def test_library_views_and_search(window, qapp, tmp_path):
    page, lib = _library_window(window, qapp, tmp_path)
    page.search.setText("song 2")
    assert page.proxy.rowCount() == 1 and page.count.text() == "1 of 3"
    page.search.clear()
    assert wait(qapp, lambda: page.model.pending)              # no phone copies yet: all need attention
    page.set_view("attention")
    assert page.proxy.rowCount() == 3 and "3" in page.view_buttons["attention"].text()
    page.set_view("albums")
    assert page.groups.model_.rowCount() == 1 and page.count.text() == "1 album"
    page._group_picked(page.groups.model_.groups[0]["key"])
    assert page.proxy.rowCount() == 3 and len(page.panel.tracks) == 3 and page.group_chip.isVisibleTo(page)
    page.group_chip.click()
    assert page.lists.currentWidget() is page.groups


def test_library_lyrics_and_cover(window, qapp, tmp_path, monkeypatch):
    from musictools.core import lyrics, tags
    page, lib = _library_window(window, qapp, tmp_path, n=1)
    song = next(lib.rglob("*.flac"))
    page.select_path(song)
    found = [{"artist": "Band", "title": "Song 1", "album": "Record", "duration": 1, "instrumental": False,
              "synced": "[00:00.50]Hello there\n[00:00.90]Goodbye", "plain": "Hello there\nGoodbye"}]
    monkeypatch.setattr(lyrics, "search_online", lambda *a, **k: found)
    page.panel.find_lyrics()
    assert wait(qapp, lambda: not page.panel.found.isHidden())
    assert "Synced lyrics found online" in page.panel.found_kind.text()
    page.panel.use_lyrics()
    assert "Hello there" in lyrics.load(song)[0] and page.panel.lyrics_state.text().startswith("Synced")
    assert "[00" not in page.panel.lyrics_text.toPlainText()

    from PySide6.QtCore import QBuffer, QByteArray
    from PySide6.QtGui import QImage
    img, data = QImage(40, 40, QImage.Format_RGB32), QByteArray()
    img.fill(0x7c5cff)
    buf = QBuffer(data)
    buf.open(QBuffer.WriteOnly)
    img.save(buf, "PNG")
    page.panel._offer_cover(bytes(data), "From test.png")
    assert not page.panel.use_cover_btn.isHidden()
    page.panel.save_cover()
    assert tags.get_picture(song) and page.panel.use_cover_btn.isHidden()


def test_lyrics_page_writes_syncs_and_saves(window, qapp, tmp_path):
    from musictools.core import lyrics
    from musictools.ui.pages.lyrics import LyricsPage
    _, lib = _library_window(window, qapp, tmp_path, n=2)
    page = window.go(LyricsPage)
    assert wait(qapp, lambda: len(page.model.tracks) == 2)
    song = sorted(lib.rglob("*.flac"))[0]
    page.open_path(song)
    assert page.track.path == song and page.song_title.text() == "Song 1"
    assert page.tabs.currentIndex() == 0 and page.mode_seg.group.checkedId() == 1     # no lyrics: Edit text

    page.text.setPlainText("First line\nSecond line")
    page._flush()
    assert page.dirty and page.save_btn.isEnabled() and page.song_title.text().startswith("●")
    page.mode_seg.set(0)                                        # Sync
    assert page.tabs.currentIndex() == 1 and page.table.rowCount() == 2 and not page.grain.isHidden()
    page.grain.set(1)
    assert page.mode.currentData() is True and page.tap_btn.text() == "Word starts now"
    page.grain.set(0)
    assert page.save()
    assert "First line" in lyrics.load(song)[0] and not page.dirty

    # the More… menu: where lyrics are saved
    page._fill_more()
    texts = [a.text() for a in page.more_menu.actions()]
    assert "Shift all times…" in texts and "Save to" in texts
    next(a for a in page.more_menu.actions() if a.text() == lyrics.SAVE_MODES["file"]).trigger()
    assert SETTINGS["lyrics_save"] == "file"

    # the chips filter the songs, and one shows the songs found online
    page._pick_filter("none")
    assert page.proxy.rowCount() == 1 and page.chips["none"].isChecked()
    assert "review" not in page.chips                          # "Found online" is a tab, not a filter
    page.source.set(1)
    assert page.pages.currentIndex() == 1
    page.open_path(song)
    assert page.pages.currentIndex() == 0 and page.source.group.checkedId() == 0

    # a click on a timed line puts the playhead at its start
    page.mode_seg.set(0)
    assert wait(qapp, lambda: page.song is not None, timeout=10)
    page.doc.lines[1].start = 0.6
    page._fill_table()
    page.seek(0.0)
    page._row_clicked(page._row_of(page.doc.lines[1]), 4)
    assert abs(page.player.position() - 0.6) < 0.05
    page.loaded_text = lyrics.serialize(page.doc)              # nothing unsaved: closing doesn't ask


def test_devices_page_cards_removals_and_add_a_device(window, qapp, monkeypatch):
    import time as _time
    from musictools.core.netsync import security
    from musictools.ui.pages.device_cards import AddDeviceDialog, status_of
    from musictools.ui.pages.phone import PhonePage
    page = window.page(PhonePage)
    s = page.app.server
    monkeypatch.setitem(SETTINGS, "role", "main")
    monkeypatch.setitem(SETTINGS, "phone_mode", "app")
    page._show_mode()
    assert s.registry.devices or page.app.empty.isVisibleTo(page.app.grid_box)      # "No devices yet"
    s.registry.add("a" * 32, "Pixel", "phone")
    s.registry.add("b" * 32, "Laptop", "pc")
    s.registry.devices["a" * 32].last_seen = _time.time() - 60
    s.reports.add("a" * 32, {"songs": 10, "ok": 9, "new": 0, "checked": 1, "damaged": ["A/B/03 Song.opus"],
                             "damaged_count": 1})
    s.deletions.request("b" * 32, "Laptop", "library", "Artist/Album/Gone.flac", "0" * 64)
    page.app.on_show()
    qapp.processEvents()
    phone, laptop = page.app.cards["a" * 32], page.app.cards["b" * 32]
    assert phone.state.text() == "Needs a look" and "“Song” was damaged" in phone.note.text()
    assert laptop.state.text() == "Waits for you" and not laptop.removals.isHidden()
    assert "Wants to remove 1 song" in laptop.removal_title.text()

    laptop.decide.emit(laptop._ids, False)                     # keep it: no question asked
    assert not s.deletions.waiting() and laptop.removals.isHidden()

    phone.check.emit("a" * 32)
    assert s.reports.wants_full("a" * 32) and not phone.check_btn.isEnabled()

    d = s.registry.devices["b" * 32]
    assert status_of(d, None, [], False, 7)[0] == "Not synced yet"
    d.last_seen = _time.time() - 9 * 86400
    assert status_of(d, None, [], False, 7)[0] == "Not seen for 9 days"

    # a phone without the app gets a card of its own
    monkeypatch.setitem(SETTINGS, "phone_mode", "adb")
    page._show_mode()
    assert page.adb_card in page.app.extra_cards
    monkeypatch.setitem(SETTINGS, "phone_mode", "app")
    page._show_mode()

    # Add a device: kind, code, connected
    monkeypatch.setattr(s, "start_pairing", lambda: setattr(s, "pairing", security.PairingSession()) or s.pairing)
    monkeypatch.setattr(s, "pairing_uri", lambda: "musictools://pair?test")
    dlg = AddDeviceDialog(page, s, lambda: True)
    assert dlg.pages.currentIndex() == 0
    dlg._code("pc")
    assert dlg.pages.currentIndex() == 1 and dlg.qr.isHidden()
    assert "".join(t.text() for t in dlg.tiles) == dlg.session.code
    dlg.session.used = True
    s.registry.add("c" * 32, "New laptop", "pc")
    dlg._tick()
    assert dlg.pages.currentIndex() == 2 and "New laptop is connected" in dlg.done_title.text()
    dlg.reject()
    assert s.pairing is None


def test_device_removal_is_undone_from_the_trash(window, qapp, tmp_path):
    from musictools.core import undo
    from musictools.ui.pages.phone import PhonePage
    page, lib = _library_window(window, qapp, tmp_path, 1)
    song = next(lib.rglob("*.flac"))
    devices = window.page(PhonePage).app
    s = devices.server
    s.registry.add("b" * 32, "Laptop", "pc")
    s.deletions.request("b" * 32, "Laptop", "library", song.relative_to(lib).as_posix(), "0" * 64)
    item = s.deletions.waiting()[0]
    devices.decide([item["id"]], True)                         # at once, no question
    assert not song.exists() and "moved to the trash" in window.undoer.toast.text.text()
    window.undoer.undo()
    assert song.exists()                                       # back from the trash
    assert [w["id"] for w in s.deletions.waiting()] == [item["id"]]      # and the request waits again
    devices.decide([item["id"]], False)                        # keep: undoable too
    assert not s.deletions.waiting()
    window.undoer.undo()
    assert s.deletions.waiting() and undo.log().latest() is None
    assert window.undoer.recent.rows.count() >= 2              # listed in Activity


def test_review_sheet_ticks_and_counts(window, qapp):
    from musictools.ui.review import ReviewSheet
    rows = [((f"a{i}", f"b{i}"), i) for i in range(4)]
    sheet = ReviewSheet(window, "Sort", "text", ["Now", "Becomes"], rows, "Move")
    assert sheet.go.text() == "Move 4 files"
    from PySide6.QtCore import Qt
    sheet.table.item(1, 0).setCheckState(Qt.Unchecked)
    assert sheet.go.text() == "Move 3 files" and sheet.chosen() == [0, 2, 3]
    sheet._tick_all(False)
    assert not sheet.go.isEnabled()
    sheet.reject()


def test_about_and_the_connection_settings_in_settings(window, qapp):
    from musictools.core.util import APP_VERSION
    from musictools.ui.pages.about import AboutPage
    from musictools.ui.pages.phone import PhonePage
    from musictools.ui.pages.settings import SettingsPage
    about = window.go(AboutPage)
    assert APP_VERSION in about.version.text()
    titles = {e["title"] for e in window.palette_entries()}
    assert {"About Music Tools", "Connection settings"} <= titles
    assert "About" not in [b.text() for b in window.sidebar.buttons.values()]      # not in the sidebar
    devices, settings = window.page(PhonePage), window.page(SettingsPage)
    assert settings.isAncestorOf(devices.connection)                  # run by Devices, shown in Settings
    window.go(PhonePage)
    devices.conn_btn.click()
    assert window.stack.currentWidget() is settings and not devices.connection.isHidden()
    settings.search.setText("firewall")
    assert not settings.adv_box.isHidden()
    settings.search.setText("bitrate")
    assert settings.adv_box.isHidden()
    settings.search.clear()


def test_the_icon_files_are_the_app_mark(qapp):    # qapp: skips on a runner without Qt's graphics libraries
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent / "assets"
    from musictools.ui.icons import app_icon_svg
    assert (root / "icon.svg").read_text(encoding="utf-8") == app_icon_svg()
    ico = (root / "icon.ico").read_bytes()
    assert ico[:4] == b"\0\0\1\0" and int.from_bytes(ico[4:6], "little") == 7      # 16 to 256 px
    assert (root / "icon.png").read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"


def _delete(win):
    """Really delete a test window: closed ones that stay alive pile up, and each theme change restyles them all."""
    from PySide6.QtCore import QCoreApplication, QEvent
    win.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
