"""Shared by every test: the tests never see or change the settings and music of the person running them."""

import os
import tempfile
from pathlib import Path

import pytest

# Before musictools is imported anywhere: its settings load from a throwaway config folder, not yours.
_SANDBOX = Path(tempfile.mkdtemp(prefix="musictools-tests-"))
os.environ["XDG_CONFIG_HOME"] = str(_SANDBOX / "config")
os.environ["APPDATA"] = str(_SANDBOX / "config")


@pytest.fixture(scope="session", autouse=True)
def _no_real_library():
    """The defaults point at ~/Music: point them at empty folders instead, so no test scans your library."""
    from musictools.core.util import SETTINGS
    SETTINGS.update(library=str(_SANDBOX / "lib"), opus=str(_SANDBOX / "opus"))
    yield


@pytest.fixture(autouse=True)
def _never_the_real_settings_file(tmp_path_factory, monkeypatch):
    """Any SETTINGS.save() in a test writes a throwaway file (a test that saved once pointed someone's library
    at a temporary folder)."""
    from musictools.core.util import Settings
    monkeypatch.setattr(Settings, "path", tmp_path_factory.mktemp("cfg") / "settings.json")
