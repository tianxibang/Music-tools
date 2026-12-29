"""Colours, fonts and the application stylesheet: dark or light (or the system's), in one of three accents.

Everything is built from a few named colours. `apply()` picks the set for the chosen mode and accent and
sets the module's names (theme.TEXT, theme.ACCENT…), so code that reads them while painting follows a
switch right away; the stylesheet and palette are rebuilt at the same time.
"""

from pathlib import Path

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontDatabase, QGuiApplication, QPalette

FONT_DIR = Path(__file__).resolve().parent / "fonts"
FONT_FAMILIES = ["Inter Variable", "Inter", "Segoe UI Variable Text", "Segoe UI", "Cantarell", "Noto Sans",
                 "sans-serif"]
MONO_FAMILIES = ["JetBrains Mono", "Cascadia Mono", "Consolas", "Fira Code", "DejaVu Sans Mono", "monospace"]

# --- the colour sets -----------------------------------------------------------------------------------
# Surfaces are told apart by shade, not by outlines: BG < CARD < RAISED. MUTED text is readable on all
# of them (4.5:1), FAINT is for placeholders and hints (3:1). tests/test_theme.py checks every pair.
MODES = {
    "dark": {
        "BG": "#0f1115", "SIDEBAR": "#0b0d10", "CARD": "#171a20", "RAISED": "#1f232b", "INPUT": "#1f232b",
        "OVERLAY": "#1b1e25", "MENU": "#23272f", "LOG_BG": "#0b0d10",
        "BORDER": "#262a33", "BORDER_HI": "#353b48",
        "TEXT": "#eceef2", "MUTED": "#9aa1ae", "FAINT": "#737b8a",
        "OK": "#34d399", "WARN": "#fbbf24", "ERR": "#f87171",
        "HOVER": "rgba(255, 255, 255, 0.05)", "SCRIM": "rgba(5, 6, 8, 0.62)",
        "WARN_SOFT": "rgba(251, 191, 36, 0.13)", "ERR_SOFT": "rgba(248, 113, 113, 0.13)",
        "OK_SOFT": "rgba(52, 211, 153, 0.13)",
    },
    "light": {
        "BG": "#f5f6f8", "SIDEBAR": "#eceef2", "CARD": "#ffffff", "RAISED": "#eceef1", "INPUT": "#eceef1",
        "OVERLAY": "#ffffff", "MENU": "#ffffff", "LOG_BG": "#f0f1f4",
        "BORDER": "#e1e4e9", "BORDER_HI": "#c9ced6",
        "TEXT": "#15171c", "MUTED": "#596070", "FAINT": "#7b8291",
        "OK": "#0d7f57", "WARN": "#94590a", "ERR": "#c62828",
        "HOVER": "rgba(0, 0, 0, 0.045)", "SCRIM": "rgba(20, 22, 28, 0.38)",
        "WARN_SOFT": "rgba(148, 89, 10, 0.10)", "ERR_SOFT": "rgba(198, 40, 40, 0.09)",
        "OK_SOFT": "rgba(13, 127, 87, 0.10)",
    },
}

# ACCENT fills the main button (white text on it), ACCENT_HOVER/ACCENT_LO are its hover and pressed
# shades, ACCENT_HI is accent-coloured text and marks on the page, ACCENT_SOFT a tinted fill for
# secondary buttons and selections, with ACCENT_SOFT_TEXT on it.
ACCENTS = {
    "violet": {
        "dark": {"ACCENT": "#6e4dff", "ACCENT_HOVER": "#7758ff", "ACCENT_LO": "#5a3be0", "ACCENT_HI": "#a28fff",
                 "ACCENT_SOFT": "rgba(124, 92, 255, 0.18)", "ACCENT_SOFT_TEXT": "#c9bcff"},
        "light": {"ACCENT": "#5b3ce6", "ACCENT_HOVER": "#6b50e8", "ACCENT_LO": "#4a2fc4", "ACCENT_HI": "#5232dc",
                  "ACCENT_SOFT": "rgba(91, 60, 230, 0.11)", "ACCENT_SOFT_TEXT": "#4527b8"},
    },
    "coral": {
        "dark": {"ACCENT": "#c8431f", "ACCENT_HOVER": "#cb4e2c", "ACCENT_LO": "#a8361a", "ACCENT_HI": "#ff8a6b",
                 "ACCENT_SOFT": "rgba(255, 122, 89, 0.16)", "ACCENT_SOFT_TEXT": "#ffb4a0"},
        "light": {"ACCENT": "#c13f1c", "ACCENT_HOVER": "#c64e2e", "ACCENT_LO": "#a3341a", "ACCENT_HI": "#b13a19",
                  "ACCENT_SOFT": "rgba(200, 67, 31, 0.10)", "ACCENT_SOFT_TEXT": "#962f15"},
    },
    "teal": {
        "dark": {"ACCENT": "#0e7c6f", "ACCENT_HOVER": "#1c8478", "ACCENT_LO": "#0b6157", "ACCENT_HI": "#3fd2bd",
                 "ACCENT_SOFT": "rgba(44, 197, 176, 0.16)", "ACCENT_SOFT_TEXT": "#8fe6d9"},
        "light": {"ACCENT": "#0e7c6f", "ACCENT_HOVER": "#1c8478", "ACCENT_LO": "#0b6157", "ACCENT_HI": "#0b6e62",
                  "ACCENT_SOFT": "rgba(14, 124, 111, 0.10)", "ACCENT_SOFT_TEXT": "#095a50"},
    },
}
ACCENT_NAMES = {"violet": "Violet", "coral": "Coral", "teal": "Teal"}
ON_ACCENT = "#ffffff"

# the names below are replaced by apply(); these are the dark violet values, so importing works anyway
MODE, ACCENT_NAME = "dark", "violet"
globals().update(MODES["dark"], **ACCENTS["violet"]["dark"])
STYLESHEET = ""
LEVEL_COLORS = {"info": TEXT, "ok": OK, "warn": WARN, "error": ERR, "head": ACCENT_HI, "muted": MUTED}  # noqa: F821

# type scale, in points (Inter at 96 dpi: 10.5 pt ≈ 14 px)
SIZE = {"display": 26, "title": 20, "heading": 13, "body": 10.5, "small": 9.5, "tiny": 8.5}


class _Notifier(QObject):
    changed = Signal()            # after apply(): widgets that cache colours can rebuild


notifier = None


def _notifier():
    global notifier
    if notifier is None:
        notifier = _Notifier()
    return notifier


def load_fonts():
    """Register the bundled Inter (once)."""
    for f in ("InterVariable.ttf", "InterVariable-Italic.ttf"):
        if (FONT_DIR / f).is_file():
            QFontDatabase.addApplicationFont(str(FONT_DIR / f))


def app_font():
    f = QFont()
    f.setFamilies(FONT_FAMILIES)
    f.setPointSizeF(SIZE["body"])
    f.setHintingPreference(QFont.PreferNoHinting)
    return f


def font(size="body", weight=QFont.Normal):
    f = app_font()
    f.setPointSizeF(SIZE.get(size, size) if isinstance(size, str) else size)
    f.setWeight(weight if isinstance(weight, QFont.Weight) else QFont.Weight(int(weight)))
    return f


def mono_font():
    f = QFont()
    f.setFamilies(MONO_FAMILIES)
    f.setPointSizeF(9)
    f.setStyleHint(QFont.Monospace)
    return f


# --- choosing a set ------------------------------------------------------------------------------------

def system_mode():
    """'dark' or 'light' as the desktop says; dark when it doesn't say."""
    app = QGuiApplication.instance()
    try:
        scheme = app.styleHints().colorScheme() if app else Qt.ColorScheme.Unknown
    except AttributeError:      # Qt older than 6.5
        return "dark"
    return "light" if scheme == Qt.ColorScheme.Light else "dark"


def resolve(mode):
    return system_mode() if mode not in MODES else mode


def colors(mode="dark", accent="violet"):
    """The full colour set for a mode ('dark'/'light') and accent."""
    mode = mode if mode in MODES else "dark"
    accent = accent if accent in ACCENTS else "violet"
    return {**MODES[mode], **ACCENTS[accent][mode], "ON_ACCENT": ON_ACCENT}


def rgb(value, base=None):
    """A colour as (r, g, b) 0-255; an rgba() value is blended over `base` (a hex colour)."""
    value = value.strip()
    if value.startswith("rgba"):
        r, g, b, a = (float(x) for x in value[value.index("(") + 1:value.rindex(")")].split(","))
        br, bg, bb = rgb(base or "#000000")
        return (round(r * a + br * (1 - a)), round(g * a + bg * (1 - a)), round(b * a + bb * (1 - a)))
    c = QColor(value)
    return (c.red(), c.green(), c.blue())


def contrast(fg, bg):
    """WCAG contrast ratio of two hex colours (1-21)."""
    def lum(c):
        ch = [x / 255 for x in rgb(c)]
        ch = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in ch]
        return 0.2126 * ch[0] + 0.7152 * ch[1] + 0.0722 * ch[2]
    a, b = sorted((lum(fg), lum(bg)), reverse=True)
    return (a + 0.05) / (b + 0.05)


def qcolor(value, base=None):
    """A QColor for a token value, rgba() included (kept translucent unless `base` is given)."""
    value = value.strip()
    if value.startswith("rgba") and base is None:
        r, g, b, a = (float(x) for x in value[value.index("(") + 1:value.rindex(")")].split(","))
        return QColor(int(r), int(g), int(b), round(a * 255))
    return QColor(*rgb(value, base))


def apply(app=None, mode=None, accent=None, write_dir=None):
    """Switch the whole app to a mode ('system', 'dark', 'light') and accent; with no arguments, use the
    settings. Safe to call again at any time."""
    global MODE, ACCENT_NAME, STYLESHEET, LEVEL_COLORS
    from ..core.util import SETTINGS, config_dir
    app = app or QGuiApplication.instance()
    mode = mode or SETTINGS.get("theme", "system")
    accent = accent or SETTINGS.get("accent", "violet")
    MODE, ACCENT_NAME = resolve(mode), accent if accent in ACCENTS else "violet"
    globals().update(colors(MODE, ACCENT_NAME))
    LEVEL_COLORS = {"info": TEXT, "ok": OK, "warn": WARN, "error": ERR, "head": ACCENT_HI, "muted": MUTED}
    STYLESHEET = _stylesheet(write_dir or config_dir())
    if app is not None:
        app.setPalette(palette())
        if hasattr(app, "setStyleSheet"):
            app.setStyleSheet(STYLESHEET)
            for w in app.allWidgets():
                w.update()
    _notifier().changed.emit()


def follow_system(app):
    """Re-apply when the desktop switches between dark and light (and the setting says 'system')."""
    from ..core.util import SETTINGS
    try:
        hints = app.styleHints()
        hints.colorSchemeChanged.connect(lambda *_: SETTINGS.get("theme", "system") == "system" and apply(app))
    except AttributeError:
        pass


def palette():
    p = QPalette()
    for role, color in [
        (QPalette.Window, BG), (QPalette.WindowText, TEXT), (QPalette.Base, INPUT),
        (QPalette.AlternateBase, CARD), (QPalette.Text, TEXT), (QPalette.Button, RAISED),
        (QPalette.ButtonText, TEXT), (QPalette.Highlight, ACCENT), (QPalette.HighlightedText, ON_ACCENT),
        (QPalette.ToolTipBase, MENU), (QPalette.ToolTipText, TEXT), (QPalette.PlaceholderText, FAINT),
        (QPalette.Link, ACCENT_HI), (QPalette.Mid, BORDER_HI), (QPalette.Midlight, BORDER),
        (QPalette.Dark, SIDEBAR), (QPalette.Light, RAISED), (QPalette.Shadow, "#000000"),
    ]:
        p.setColor(role, qcolor(color))
    for role in (QPalette.Text, QPalette.ButtonText, QPalette.WindowText):
        p.setColor(QPalette.Disabled, role, qcolor(FAINT))
    return p


def _icon_files(folder):
    """QSS loads images only from files: write the few it needs (named by colour, so a switch takes)."""
    from . import icons
    out = {}
    for name, color, stroke in (("check", ON_ACCENT, 3), ("chev_down", MUTED, 2.5), ("chev_up", MUTED, 2.5)):
        f = Path(folder) / "theme" / f"{name}-{color.lstrip('#')}.svg"
        try:
            f.parent.mkdir(parents=True, exist_ok=True)
            if not f.exists():
                f.write_text(icons.svg(name, color, stroke), encoding="utf-8")
        except OSError:
            pass
        out[name] = f.as_posix()
    return out


def _stylesheet(folder):
    img = _icon_files(folder)
    return f"""
* {{ outline: none; }}
QWidget {{ color: {TEXT}; }}
QMainWindow, #content {{ background: {BG}; }}
QToolTip {{ background: {MENU}; color: {TEXT}; border: 1px solid {BORDER}; padding: 6px 9px; border-radius: 8px; }}
QLabel:disabled {{ color: {FAINT}; }}
a {{ color: {ACCENT_HI}; }}

/* ---- sidebar ---- */
#sidebar {{ background: {SIDEBAR}; border: none; }}
#brand {{ font-size: 12.5pt; font-weight: 700; }}
#brandSub {{ color: {MUTED}; font-size: {SIZE['tiny']}pt; }}
#nav {{ background: transparent; border: none; }}
#nav::item {{ padding: 9px 12px; margin: 1px 10px; border-radius: 10px; color: {MUTED}; }}
#nav::item:hover {{ background: {HOVER}; color: {TEXT}; }}
#nav::item:selected {{ background: {ACCENT_SOFT}; color: {TEXT}; }}
#jobBox {{ background: {CARD}; border: none; border-radius: 12px; }}
#jobTitle {{ font-weight: 600; font-size: {SIZE['small']}pt; }}
#jobText {{ color: {MUTED}; font-size: {SIZE['tiny']}pt; }}

/* ---- page chrome ---- */
#pageTitle {{ font-size: {SIZE['title']}pt; font-weight: 700; }}
#pageSub {{ color: {MUTED}; font-size: {SIZE['body']}pt; }}
#card {{ background: {CARD}; border: none; border-radius: 18px; }}
#cardTitle {{ font-size: {SIZE['heading'] - 1.5}pt; font-weight: 600; }}
#cardSub, .muted, #muted {{ color: {MUTED}; }}
#statValue {{ font-size: 17pt; font-weight: 700; }}
#statLabel {{ color: {MUTED}; font-size: {SIZE['small']}pt; }}
#statIcon {{ background: {ACCENT_SOFT}; border-radius: 10px; }}
#chip {{ background: {RAISED}; border: none; border-radius: 11px; padding: 2px 10px; color: {MUTED}; font-size: {SIZE['tiny']}pt; }}
#dot[state="ok"] {{ color: {OK}; }}
#dot[state="warn"] {{ color: {WARN}; }}
#dot[state="off"] {{ color: {FAINT}; }}
#hint {{ color: {FAINT}; font-size: {SIZE['tiny']}pt; }}

/* ---- buttons: primary (one per page), soft (secondary), plain, ghost, danger ---- */
QPushButton, QToolButton {{
    background: {RAISED}; border: none; border-radius: 10px;
    padding: 8px 15px; font-weight: 600; color: {TEXT};
}}
QPushButton:hover, QToolButton:hover {{ background: {BORDER_HI}; }}
QPushButton:pressed, QToolButton:pressed {{ background: {BORDER}; }}
QPushButton:disabled, QToolButton:disabled {{ color: {FAINT}; background: {RAISED}; }}
QPushButton[kind="primary"], QPushButton[kind="big"] {{ background: {ACCENT}; color: {ON_ACCENT}; }}
QPushButton[kind="primary"]:hover, QPushButton[kind="big"]:hover {{ background: {ACCENT_HOVER}; }}
QPushButton[kind="primary"]:pressed, QPushButton[kind="big"]:pressed {{ background: {ACCENT_LO}; }}
QPushButton[kind="primary"]:disabled, QPushButton[kind="big"]:disabled {{ background: {ACCENT_SOFT}; color: {FAINT}; }}
QPushButton[kind="big"] {{ padding: 12px 22px; font-size: 11pt; border-radius: 12px; }}
QPushButton[kind="soft"] {{ background: {ACCENT_SOFT}; color: {ACCENT_SOFT_TEXT}; }}
QPushButton[kind="soft"]:hover {{ background: {ACCENT_SOFT}; color: {TEXT}; }}
QPushButton[kind="danger"] {{ color: {ERR}; }}
QPushButton[kind="ghost"], QToolButton[kind="ghost"] {{ background: transparent; color: {MUTED}; }}
QPushButton[kind="ghost"]:hover, QToolButton[kind="ghost"]:hover {{ background: {HOVER}; color: {TEXT}; }}
QPushButton:focus, QToolButton:focus {{ border: 2px solid {ACCENT_HI}; padding: 6px 13px; }}
QPushButton[kind="big"]:focus {{ padding: 10px 20px; }}

/* ---- inputs ---- */
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QPlainTextEdit, QTextEdit {{
    background: {INPUT}; border: 1px solid transparent; border-radius: 10px;
    padding: 7px 10px; selection-background-color: {ACCENT}; selection-color: {ON_ACCENT}; min-height: 20px;
}}
QLineEdit:hover, QSpinBox:hover, QDoubleSpinBox:hover, QComboBox:hover {{ border-color: {BORDER_HI}; }}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus, QPlainTextEdit:focus, QTextEdit:focus {{ border-color: {ACCENT_HI}; }}
QLineEdit:disabled, QSpinBox:disabled, QComboBox:disabled {{ color: {FAINT}; }}
QSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {{ width: 16px; border: none; background: transparent; }}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{ image: url({img['chev_up']}); width: 10px; height: 10px; }}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{ image: url({img['chev_down']}); width: 10px; height: 10px; }}
QComboBox::drop-down {{ border: none; width: 24px; }}
QComboBox::down-arrow {{ image: url({img['chev_down']}); width: 11px; height: 11px; margin-right: 9px; }}
QComboBox QAbstractItemView {{ background: {MENU}; border: 1px solid {BORDER}; border-radius: 10px; padding: 4px; selection-background-color: {ACCENT_SOFT}; selection-color: {TEXT}; }}
QCheckBox, QRadioButton {{ spacing: 9px; }}
QCheckBox::indicator {{ width: 17px; height: 17px; border-radius: 5px; border: 1.5px solid {BORDER_HI}; background: transparent; }}
QCheckBox::indicator:hover, QRadioButton::indicator:hover {{ border-color: {ACCENT_HI}; }}
QCheckBox::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; image: url({img['check']}); }}
QRadioButton::indicator {{ width: 17px; height: 17px; border-radius: 9px; border: 1.5px solid {BORDER_HI}; background: transparent; }}
QRadioButton::indicator:checked {{ border-color: {ACCENT}; background: qradialgradient(cx:0.5, cy:0.5, radius:0.5, fx:0.5, fy:0.5, stop:0 {ON_ACCENT}, stop:0.32 {ON_ACCENT}, stop:0.42 {ACCENT}, stop:1 {ACCENT}); }}
QSlider::groove:horizontal {{ height: 4px; background: {RAISED}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {ACCENT}; border-radius: 2px; }}
QSlider::handle:horizontal {{ background: {TEXT}; width: 14px; height: 14px; margin: -5px 0; border-radius: 7px; }}

/* ---- log / progress ---- */
#log {{ background: {LOG_BG}; border: none; border-radius: 12px; padding: 8px; }}
QProgressBar {{ background: {RAISED}; border: none; border-radius: 3px; max-height: 6px; min-height: 6px; text-align: center; color: transparent; }}
QProgressBar::chunk {{ background: {ACCENT_HI}; border-radius: 3px; }}

/* ---- tables & lists ---- */
QTableView, QListWidget, QListView, QTreeView {{
    background: {CARD}; border: none; border-radius: 14px;
    gridline-color: transparent; selection-background-color: {ACCENT_SOFT}; selection-color: {TEXT};
    alternate-background-color: {CARD};
}}
QTableView::item, QListWidget::item, QListView::item {{ padding: 5px 6px; border: none; }}
QTreeView::item {{ padding: 4px 4px; border: none; }}
QTableView::item:hover, QListWidget::item:hover, QListView::item:hover, QTreeView::item:hover {{ background: {HOVER}; }}
QTableView::item:selected, QListWidget::item:selected, QListView::item:selected, QTreeView::item:selected {{ background: {ACCENT_SOFT}; color: {TEXT}; }}
#followerNote {{ background: {ACCENT_SOFT}; border: none; border-radius: 12px; padding: 10px 14px; color: {TEXT}; }}
QTreeView::indicator, QTableView::indicator, QListView::indicator {{ width: 15px; height: 15px; border-radius: 4px; border: 1.5px solid {BORDER_HI}; background: transparent; }}
QTreeView::indicator:checked, QTableView::indicator:checked, QListView::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; image: url({img['check']}); }}
QHeaderView {{ background: transparent; }}
QHeaderView::section {{
    background: {CARD}; color: {MUTED}; border: none; border-bottom: 1px solid {BORDER};
    padding: 8px 8px; font-weight: 600; font-size: {SIZE['tiny']}pt;
}}
QTableCornerButton::section {{ background: {CARD}; border: none; }}

/* ---- tabs: a segmented control ---- */
QTabWidget::pane {{ border: none; }}
QTabBar {{ background: transparent; }}
QTabBar::tab {{ background: transparent; color: {MUTED}; padding: 7px 15px; margin-right: 2px; border-radius: 9px; font-weight: 600; }}
QTabBar::tab:hover {{ color: {TEXT}; background: {HOVER}; }}
QTabBar::tab:selected {{ background: {RAISED}; color: {TEXT}; }}

/* ---- scrollbars ---- */
QScrollArea {{ background: transparent; border: none; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle {{ background: {BORDER_HI}; border-radius: 3px; min-height: 30px; min-width: 30px; }}
QScrollBar::handle:hover {{ background: {FAINT}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

QSplitter::handle {{ background: transparent; width: 10px; }}
QMenu {{ background: {MENU}; border: 1px solid {BORDER}; border-radius: 12px; padding: 6px; }}
QMenu::item {{ padding: 7px 18px 7px 12px; border-radius: 8px; }}
QMenu::item:selected {{ background: {HOVER}; }}
QMenu::item:disabled {{ color: {FAINT}; }}
QMenu::separator {{ height: 1px; background: {BORDER}; margin: 5px 8px; }}
QDialog {{ background: {OVERLAY}; }}
QMessageBox {{ background: {OVERLAY}; }}
QStatusBar {{ background: {SIDEBAR}; color: {MUTED}; }}

/* ---- app frame: sidebar search, Activity bar and panel, Ctrl K ---- */
#navHeading {{ color: {FAINT}; font-size: {SIZE['tiny'] - 0.5}pt; font-weight: 700; padding: 6px 12px 4px; }}
#searchButton {{ background: {CARD}; color: {MUTED}; text-align: left; padding: 9px 12px; font-weight: 500; border-radius: 10px; }}
#searchButton:hover {{ background: {RAISED}; color: {TEXT}; }}
#searchButton[collapsed="true"] {{ text-align: center; padding: 9px 0; }}
#activityBar {{ background: {SIDEBAR}; }}
#activityTitle {{ font-weight: 600; }}
#activityPanel {{ background: {MENU}; border-radius: 18px; }}
#sectionLabel {{ color: {MUTED}; font-size: {SIZE['tiny']}pt; font-weight: 700; }}
#activityList {{ background: transparent; border-radius: 0; }}
#activityList::item {{ padding: 2px 4px; border-radius: 8px; }}
#paletteCard {{ background: {MENU}; border-radius: 18px; }}
#paletteBox {{ background: transparent; border: none; font-size: 12pt; padding: 10px 8px; }}
#paletteList {{ background: transparent; border-radius: 0; }}
#paletteList::item {{ padding: 2px 8px; border-radius: 10px; }}
#paletteList::item:selected {{ background: {ACCENT_SOFT}; }}

/* ---- Home ---- */
#homeHello {{ font-size: {SIZE['title']}pt; font-weight: 700; }}
#homeSection {{ font-size: {SIZE['heading'] - 1}pt; font-weight: 650; }}
#homeHeading {{ font-weight: 650; }}
QPushButton#stat {{ background: transparent; border-radius: 12px; padding: 0; text-align: left; }}
QPushButton#stat:hover {{ background: {HOVER}; }}
QPushButton#stat:focus {{ border: 2px solid {ACCENT_HI}; }}
#statBig {{ font-size: 17pt; font-weight: 700; background: transparent; }}
#statCaption {{ color: {MUTED}; font-size: {SIZE['small']}pt; background: transparent; }}
#glanceName {{ color: {MUTED}; font-size: {SIZE['small']}pt; }}
#glancePct {{ font-size: {SIZE['small']}pt; font-weight: 650; }}
#glancePct[full="true"] {{ color: {OK}; }}
#glanceFact {{ font-size: {SIZE['small']}pt; }}
#attnTitle {{ font-weight: 650; }}
#tone_warn {{ background: {WARN_SOFT}; border-radius: 11px; }}
#tone_err {{ background: {ERR_SOFT}; border-radius: 11px; }}
#tone_accent {{ background: {ACCENT_SOFT}; border-radius: 11px; }}
#tone_ok {{ background: {OK_SOFT}; border-radius: 14px; }}
#okText {{ color: {OK}; font-weight: 600; }}
#warnText {{ color: {WARN}; }}
#dialogTitle {{ font-size: {SIZE['heading']}pt; font-weight: 700; }}
#sectionHead {{ font-size: {SIZE['title'] - 4}pt; font-weight: 700; margin-top: 18px; }}
QPushButton#choice {{ background: {CARD}; border: 2px solid {BORDER}; border-radius: 16px; padding: 0; text-align: left; }}
QPushButton#choice:hover {{ border-color: {ACCENT_HI}; }}
QPushButton#choice:focus {{ border: 2px solid {ACCENT_HI}; }}
QPushButton#choice:checked {{ border: 2px solid {ACCENT}; background: {ACCENT_SOFT}; }}
#setup {{ background: {BG}; }}
#setupRail {{ background: {SIDEBAR}; }}
#setupScroll, #setupScroll > QWidget > QWidget, #setupPage {{ background: {BG}; }}
#setupStep {{ border-radius: 10px; background: transparent; }}
#setupStep[state="now"] {{ background: {ACCENT_SOFT}; }}
#setupStepName {{ color: {MUTED}; background: transparent; }}
#setupStepName[state="now"] {{ color: {TEXT}; font-weight: 600; }}
#setupStepName[state="done"] {{ color: {TEXT}; }}
#setupDot {{ border-radius: 12px; background: transparent; border: 1px solid {BORDER}; color: {MUTED}; font-size: {SIZE['small']}pt; font-weight: 600; }}
#setupDot[state="now"] {{ background: {TEXT}; border-color: {TEXT}; color: {BG}; }}
#setupDot[state="done"] {{ background: {ACCENT}; border-color: {ACCENT}; color: #ffffff; }}
#setupTitle {{ font-size: {SIZE['display']}pt; font-weight: 700; background: transparent; }}
#setupBig {{ font-size: {SIZE['display'] + 8}pt; font-weight: 700; background: transparent; }}
#setupLead {{ font-size: {SIZE['heading']}pt; color: {MUTED}; background: transparent; }}
#setupBadge {{ border-radius: 14px; background: {ACCENT_SOFT}; }}
#setupDoneMark {{ border-radius: 36px; background: {OK_SOFT}; }}
QProgressBar#setupProgress {{ background: {CARD}; border: 0; border-radius: 0; }}
QProgressBar#setupProgress::chunk {{ background: {ACCENT}; border-radius: 0; }}
QPushButton#setupNext {{ min-height: 40px; padding: 0 26px; font-weight: 600; }}
QLabel#hint[tone="ok"] {{ color: {OK}; }}
QLabel#hint[tone="warn"] {{ color: {WARN}; }}
QLabel#hint[tone="error"] {{ color: {ERR}; }}
#choiceValue {{ font-size: {SIZE['heading'] - 1}pt; font-weight: 600; background: transparent; }}
#choiceAction {{ color: {ACCENT_HI}; font-weight: 600; background: transparent; }}
QPushButton[kind="link"] {{ background: transparent; color: {ACCENT_HI}; padding: 2px 4px; font-weight: 600; }}
QPushButton[kind="link"]:hover {{ text-decoration: underline; }}

/* ---- Toast (what just changed, with Undo) ---- */
#toast {{ background: {MENU}; border: 1px solid {BORDER}; border-radius: 14px; }}
#toast QLabel {{ background: transparent; }}
#toastText {{ font-weight: 500; }}
QPushButton#toastAction {{ background: transparent; color: {ACCENT_HI}; font-weight: 650; padding: 6px 12px; border-radius: 9px; }}
QPushButton#toastAction:hover {{ background: {HOVER}; }}
QPushButton#toastClose {{ background: transparent; color: {MUTED}; padding: 6px 10px; border-radius: 9px; }}
QPushButton#toastClose:hover {{ background: {HOVER}; }}

/* ---- Devices ---- */
#deviceIcon {{ background: {RAISED}; border-radius: 14px; }}
#deviceName {{ font-size: {SIZE['heading'] - 1}pt; font-weight: 650; }}
#deviceState {{ font-size: {SIZE['small']}pt; font-weight: 600; }}
#deviceStat {{ background: {BG}; border-radius: 12px; }}
#deviceStat QLabel {{ background: transparent; }}
#deviceStatValue {{ font-size: 14pt; font-weight: 700; }}
#deviceNote {{ border-radius: 12px; padding: 10px 14px; background: {RAISED}; }}
#deviceNote[tone="err"] {{ background: {ERR_SOFT}; }}
#deviceNote[tone="ok"] {{ background: {OK_SOFT}; }}
#deviceNote[tone="accent"] {{ background: {ACCENT_SOFT}; }}
#codeTile {{ background: {BG}; border-radius: 12px; padding: 10px 14px; }}
#waitingText {{ color: {ACCENT_HI}; font-weight: 600; }}

/* ---- Library ---- */
QPushButton[kind="chip"] {{ background: {CARD}; color: {MUTED}; border-radius: 14px; padding: 5px 14px; min-height: 18px; font-weight: 600; }}
QPushButton[kind="chip"]:hover {{ color: {TEXT}; background: {RAISED}; }}
QPushButton[kind="chip"]:checked {{ background: {TEXT}; color: {BG}; }}
QPushButton[kind="chip"]:focus {{ padding: 3px 12px; }}
QPushButton[kind="chipOn"] {{ background: {ACCENT_SOFT}; color: {ACCENT_SOFT_TEXT}; border-radius: 14px; padding: 5px 14px; min-height: 18px; font-weight: 600; }}
QTableView#songList {{ background: transparent; border: none; selection-background-color: transparent; }}
QTableView#songList QHeaderView::section {{ background: transparent; color: {MUTED}; border: none; padding: 4px 12px; font-size: {SIZE['small']}pt; font-weight: 600; }}
#sidePanel {{ background: {CARD}; border-radius: 18px; }}
#panelPage {{ background: transparent; }}
#panelTitle {{ font-size: {SIZE['heading']}pt; font-weight: 700; }}
#panelHeading {{ font-weight: 600; }}
#segmented {{ background: {BG}; border-radius: 11px; }}
#segmentedPage {{ background: {CARD}; border-radius: 11px; }}
QPushButton#segment {{ background: transparent; color: {MUTED}; border-radius: 9px; padding: 6px 12px; font-weight: 600; }}
QPushButton#segment:hover {{ color: {TEXT}; }}
QPushButton#segment:checked {{ background: {RAISED}; color: {TEXT}; }}
QPushButton#segment:focus {{ padding: 4px 10px; }}
#infoBox {{ background: {RAISED}; border-radius: 14px; }}
#infoBox QLabel {{ background: transparent; }}
#lyricsSongs {{ background: {CARD}; }}
#lyricsSongs QPushButton[kind="chip"] {{ background: {RAISED}; }}
#lyricsSongs QPushButton[kind="chip"]:checked {{ background: {TEXT}; color: {BG}; }}
QPushButton#playButton {{ background: {TEXT}; border-radius: 20px; padding: 0; }}
QPushButton#playButton:hover {{ background: {MUTED}; }}
QPlainTextEdit#lyricsText {{ background: {CARD}; border: none; border-radius: 14px; padding: 12px 14px; }}
QTableWidget#linesTable {{ background: transparent; border: none; }}
QTableWidget#linesTable QHeaderView::section {{ background: transparent; color: {MUTED}; border: none; padding: 4px 6px; font-size: {SIZE['small']}pt; font-weight: 600; }}
QPushButton[kind="ghost"]:checked {{ color: {TEXT}; background: {RAISED}; }}
QPlainTextEdit#lyricsPreview {{ background: {RAISED}; border: none; border-radius: 14px; padding: 10px; }}
"""
