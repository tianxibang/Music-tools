"""The lyrics preview: long lines wrap instead of being cut off, ad-libs stay until they're sung."""

import os

import pytest


@pytest.fixture(scope="module")
def qapp():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        from PySide6.QtWidgets import QApplication
    except ImportError as e:
        pytest.skip(f"Qt widgets unavailable: {e}")
    return QApplication.instance() or QApplication([])


def test_long_lines_wrap(qapp):
    from PySide6.QtGui import QFont, QFontMetricsF
    from musictools.ui.lyrics_widgets import _two_rows, _wrap
    fm = QFontMetricsF(QFont("Sans", 12))
    words = "The shadows, yeah, they keep me pretty like a movie star ".split(" ")
    pieces = [w + " " for w in words if w]
    rows = _wrap(pieces, fm, 150)
    assert len(rows) > 1 and [j for r in rows for j in r] == list(range(len(pieces)))
    assert all(sum(fm.horizontalAdvance(pieces[j]) for j in r[:-1]) +
               fm.horizontalAdvance(pieces[r[-1]].rstrip()) <= 150 or len(r) == 1 for r in rows)
    assert _two_rows("Short line", fm, 300) == "Short line"
    assert "\n" in _two_rows(" ".join(words * 4), fm, 150)


def test_an_adlib_stays_after_its_line_ends(qapp):
    from PySide6.QtGui import QImage
    from musictools.core import lyrics
    from musictools.ui import lyrics_widgets
    doc = lyrics.parse("[00:10.00]First line\n[bg:<00:11.00>(ooh <00:15.00>yeah)<00:17.00>]\n[00:12.00]Second line\n")
    drawn = []
    preview = lyrics_widgets.Preview()
    preview.resize(300, 400)
    real = lyrics_widgets.Preview._paint_line
    preview._paint_line = lambda p, line, *a, **k: (drawn.append(line.text), real(preview, p, line, *a, **k))
    for t, want in ((11.5, True), (14.0, True), (18.0, False)):    # the line changed at 12 s; the ad-lib ends at 17
        drawn.clear()
        preview.set_time(doc, t)
        preview.render(QImage(300, 400, QImage.Format_ARGB32))
        assert any("ooh" in d for d in drawn) is want, (t, drawn)
