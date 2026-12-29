"""First-run setup: who sees it, and what the answers set."""

import json
import os

import pytest

from musictools.core.util import SETTINGS, Settings


def test_only_a_new_install_is_asked(tmp_path, monkeypatch):
    monkeypatch.setattr(Settings, "path", tmp_path / "settings.json")
    assert Settings.load()["setup_done"] is False                      # nothing saved yet: a new install
    (tmp_path / "settings.json").write_text(json.dumps({"library": "/music"}))
    assert Settings.load()["setup_done"] is True                       # set up before there was a setup
    (tmp_path / "settings.json").write_text(json.dumps({"setup_done": False}))
    assert Settings.load()["setup_done"] is False                      # closed half-way through


@pytest.fixture
def wizard(qapp_, tmp_path, monkeypatch):
    saved = dict(SETTINGS)
    SETTINGS.update(library=str(tmp_path / "lib"), opus=str(tmp_path / "opus"))
    from musictools.ui.setup import SetupWizard
    w = SetupWizard(None, first_run=True)
    yield w
    _close(w)
    SETTINGS.clear()
    SETTINGS.update(saved)
    from musictools.ui import theme
    theme.apply()


_APP = []


@pytest.fixture
def qapp_():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        from PySide6.QtWidgets import QApplication
    except ImportError as e:        # a CI runner without Qt's graphics libraries (libEGL)
        pytest.skip(f"Qt widgets unavailable: {e}")
    if not _APP:        # keep it for the whole run: once Python drops it, Qt's app goes too, and later tests hang
        _APP.append(QApplication.instance() or QApplication([]))
    return _APP[0]


def _close(w):
    """Close and delete a test wizard the way Qt does it (deleteLater), not abruptly: a widget deleted behind
    Qt's back can crash the next restyle."""
    import shiboken6
    from PySide6.QtCore import QCoreApplication, QEvent
    if shiboken6.isValid(w):
        w.done(0)
        w.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def _pick(choices, value):
    choices.group.button(choices.values.index(value)).click()


def test_a_follower_says_what_it_keeps_and_how_conflicts_go(wizard):
    from musictools.ui.setup import STEPS
    _pick(wizard.role_pick, "follower")
    _pick(wizard.gets_pick, "opus")
    _pick(wizard.conflict_pick, "newest")
    _pick(wizard.quality_pick, 160)
    wizard.go(STEPS.index("Automation"), animate=False)
    assert not wizard.conflict_box.isHidden()
    v = wizard.values()
    assert (v["role"], v["follow_get"], v["follow_conflicts"], v["bitrate"]) == ("follower", "opus", "newest", 160)
    assert v["setup_done"] and "net_enabled" not in v


def test_main_and_solo_computers(wizard):
    _pick(wizard.role_pick, "main")
    assert wizard.values()["net_enabled"] is True and wizard.values()["role"] == "main"
    _pick(wizard.role_pick, "solo")
    _pick(wizard.phone_pick, "later")
    v = wizard.values()
    assert (v["role"], v["net_enabled"], v["phone_mode"]) == ("main", False, "app")
    _pick(wizard.phone_pick, "adb")
    assert wizard.values()["phone_mode"] == "adb"
    assert "follow_get" not in wizard.values()


def test_the_songs_and_phone_copies_need_their_own_folders(wizard, tmp_path):
    from musictools.ui.setup import STEPS
    wizard.go(STEPS.index("Folders"), animate=False)
    wizard.opus_pick.setText(str(tmp_path / "lib"))
    wizard.next()
    assert wizard.pages.currentIndex() == STEPS.index("Folders") and "different" in wizard.opus_note.text()
    wizard.opus_pick.setText(str(tmp_path / "lib" / "phone"))
    wizard.next()
    assert wizard.pages.currentIndex() == STEPS.index("Folders")
    wizard.opus_pick.setText(str(tmp_path / "opus"))
    wizard.next()
    assert wizard.pages.currentIndex() == STEPS.index("Folders") + 1


def test_skip_and_cancel_keep_the_look(wizard):
    from musictools.ui import theme
    from musictools.ui.setup import SetupWizard
    before = theme.ACCENT_NAME
    other = next(n for n in theme.ACCENTS if n != before)
    next(b for b in wizard.swatches.buttons() if b.name == other).click()
    assert theme.ACCENT_NAME == other                                  # seen right away
    wizard.skip()
    assert wizard.skipped and theme.ACCENT_NAME == before              # skipped: as it was
    again = SetupWizard(None, first_run=False)
    next(b for b in again.swatches.buttons() if b.name == other).click()
    again.reject()
    assert theme.ACCENT_NAME == before
    _close(again)


def test_saving_makes_the_folders(wizard, tmp_path):
    from musictools.ui import setup
    saved = dict(SETTINGS)
    try:
        setup.save(wizard.values())
        assert (tmp_path / "lib").is_dir() and (tmp_path / "opus").is_dir() and SETTINGS["setup_done"]
    finally:
        SETTINGS.clear()
        SETTINGS.update(saved)
