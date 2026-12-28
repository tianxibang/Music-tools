"""Every colour set the app can show stays readable: dark and light, in each accent."""

import pytest

try:
    from musictools.ui import theme
except ImportError as e:        # a CI runner without Qt's graphics libraries (libEGL)
    pytest.skip(f"Qt unavailable: {e}", allow_module_level=True)

COMBOS = [(m, a) for m in theme.MODES for a in theme.ACCENTS]


@pytest.mark.parametrize("mode,accent", COMBOS)
def test_text_is_readable(mode, accent):
    c = theme.colors(mode, accent)
    for surface in ("BG", "CARD", "RAISED", "SIDEBAR", "MENU", "OVERLAY"):
        assert theme.contrast(c["TEXT"], c[surface]) >= 7, surface
        assert theme.contrast(c["MUTED"], c[surface]) >= 4.5, surface
        assert theme.contrast(c["FAINT"], c[surface]) >= 3, surface
    for surface in ("BG", "CARD"):
        assert theme.contrast(c["ACCENT_HI"], c[surface]) >= 4.5, f"accent text on {surface}"
        for state in ("OK", "WARN", "ERR"):
            assert theme.contrast(c[state], c[surface]) >= 4.5, f"{state} on {surface}"


@pytest.mark.parametrize("mode,accent", COMBOS)
def test_buttons_are_readable(mode, accent):
    c = theme.colors(mode, accent)
    for fill in ("ACCENT", "ACCENT_HOVER", "ACCENT_LO"):
        assert theme.contrast(c["ON_ACCENT"], c[fill]) >= 4.5, fill
    for surface in ("BG", "CARD"):
        soft = "#%02x%02x%02x" % theme.rgb(c["ACCENT_SOFT"], c[surface])
        assert theme.contrast(c["ACCENT_SOFT_TEXT"], soft) >= 4.5, f"soft button on {surface}"
        assert theme.contrast(c["TEXT"], soft) >= 7, f"selected row on {surface}"
    # the main button stands out from the page
    assert theme.contrast(c["ACCENT"], c["BG"]) >= 3


def test_stylesheet_builds_for_every_set(tmp_path):
    for mode, accent in COMBOS:
        theme.apply(None, mode, accent, write_dir=tmp_path)
        assert theme.MODE == mode and theme.ACCENT_NAME == accent
        assert theme.ACCENT in theme.STYLESHEET and "{" in theme.STYLESHEET
    theme.apply(None, "dark", "violet", write_dir=tmp_path)


def test_unknown_values_fall_back():
    assert theme.colors("sepia", "gold") == theme.colors("dark", "violet")
