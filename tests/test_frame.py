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
    from musictools.ui import theme, update_dialog
    monkeypatch.setattr(update_dialog, "check_on_startup", lambda win: None)
    theme.apply(qapp, "dark", "violet", write_dir=tmp_path)
    from musictools.ui.main_window import MainWindow
    win = MainWindow()
    yield win
    win.close()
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
        assert page.title in titles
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
