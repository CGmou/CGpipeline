"""Graphite — MuffinPipeline's look (design: the "MuffinPipeline — UI Redesign" canvas).

Dark, flat and quiet so footage is the brightest thing on screen. One warm amber accent
for the main action; otherwise colour means status. Apply once at start-up with
`apply(app)`; widgets pick variants by property, e.g. `button(text, "primary")` or
`label(text, "title")`, instead of carrying their own stylesheets.
"""

import os

from PySide6.QtGui import QFont, QFontDatabase, QColor
from PySide6.QtWidgets import QPushButton, QLabel

# ---------------------------------------------------------------------------- palette
BG = "#0F1012"           # window ground
SIDEBAR = "#131417"
PANEL = "#17191D"        # cards, panels, fields
RAISED = "#1F2227"       # hover, selected nav, secondary button
LINE = "#2A2E35"         # borders
LINE_SOFT = "#23262C"    # dividers, card borders
TEXT = "#ECEEF2"
TEXT2 = "#B4B9C2"
MUTED = "#8A909B"
AMBER = "#F2A33A"        # the one accent — main action
AMBER_HOVER = "#FFB24F"
AMBER_INK = "#1A1206"    # text on amber
AMBER_SOFT_BG = "#2B2113"
AMBER_SOFT_FG = "#FFC06B"
BLUE = "#5B8CFF"         # review
BLUE_SOFT_BG = "#141A26"
BLUE_SOFT_LINE = "#263552"
GREEN = "#3FB97A"
TEAL_BG, TEAL_FG = "#123B36", "#6FE3D2"   # Kitsu

STATUS = {   # status -> (pill background, pill text, short)
    "Todo": ("#26292F", "#B4B9C2", "TODO"),
    "Work In Progress": ("#3A2A12", "#FFC06B", "WIP"),
    "Waiting For Approval": ("#1E2B47", "#A9C2FF", "WFA"),
    "Retake": ("#3D1D16", "#FF9A80", "RETAKE"),
    "Done": ("#15321F", "#7FE0A6", "DONE"),
    "Omit": ("#222428", "#7D828C", "OMIT"),
}

THUMB_TONES = ["#2B3446", "#3A3128", "#2E3A33", "#33304A", "#3A3424", "#2C3340", "#3B2B2B"]

UI_FONT = "Segoe UI"
MONO_FONT = "Consolas"

_ICONS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "resources", "icons")


def _icon(name):
    return os.path.join(_ICONS, name).replace("\\", "/")


def status_colors(status):
    bg, fg, short = STATUS.get(status, ("#26292F", "#B4B9C2", (status or "").upper()))
    return bg, fg, short


def pill_css(status, size=11):
    bg, fg, _ = status_colors(status)   # dark values; remapped by setStyleSheet in light mode
    return (f"background: {bg}; color: {fg}; border-radius: 9px; padding: 2px 9px; "
            f"font-size: {size}px; font-weight: 600;")


def tone_for(name):
    """A stable placeholder tone for a thumbnail without an image."""
    return THUMB_TONES[sum(ord(c) for c in (name or "x")) % len(THUMB_TONES)]


def initials(name):
    parts = [p for p in (name or "?").replace("_", " ").split() if p]
    return (parts[0][:2] if len(parts) == 1 else parts[0][0] + parts[1][0]).upper()


def avatar_colors(name):
    pairs = [("#3A2F5C", "#D6C8FF"), ("#1F3A2C", "#8FE3B1"), ("#123B36", "#6FE3D2"),
             ("#3A2A12", "#FFC06B"), ("#2A3040", "#C9CDD4"), ("#3D1D16", "#FF9A80")]
    return pairs[sum(ord(c) for c in (name or "?")) % len(pairs)]


# ---------------------------------------------------------------------------- helpers
def button(text, variant="quiet", parent=None):
    """variant: primary (amber) · secondary · quiet (outlined) · approve · retake · danger · chip · review."""
    b = QPushButton(text, parent)
    b.setProperty("variant", variant)
    if variant == "chip":
        b.setCheckable(True)
    return b


def label(text="", role=None, parent=None):
    """role: title · subtitle · section · muted · mono · cardtitle."""
    l = QLabel(text, parent)
    if role:
        l.setProperty("role", role)
    return l


def repolish(w):
    w.style().unpolish(w)
    w.style().polish(w)


def mono_font(px=12):
    f = QFont(MONO_FONT)
    f.setPixelSize(px)
    return f


# ---------------------------------------------------------------------------- stylesheet
def stylesheet(dark=False):
    """The app stylesheet for the current mode (dark=True: always the dark look)."""
    sheet = _stylesheet()
    return sheet if dark else remap(sheet)


def _stylesheet():
    down, up, check, right = _icon("chevron-down.svg"), _icon("chevron-up.svg"), _icon("check.svg"), _icon("chevron-right.svg")
    return f"""
* {{ outline: none; }}
QWidget {{ color: {TEXT}; font-family: "{UI_FONT}"; font-size: 13px; }}
QMainWindow, QDialog {{ background: {BG}; }}
QLabel {{ background: transparent; }}
QLabel[role="title"] {{ font-size: 24px; font-weight: 700; }}
QLabel[role="subtitle"], QLabel[role="muted"] {{ color: {MUTED}; }}
QLabel[role="section"] {{ color: {MUTED}; font-size: 11px; font-weight: 700; letter-spacing: 1px; }}
QLabel[role="mono"] {{ font-family: "{MONO_FONT}"; color: {TEXT2}; font-size: 12px; }}
QLabel[role="cardtitle"] {{ font-size: 15px; font-weight: 600; }}
QToolTip {{ background: {RAISED}; color: {TEXT}; border: 1px solid {LINE}; padding: 6px 8px; border-radius: 6px; }}

/* ---------- buttons ---------- */
QPushButton, QToolButton {{
  background: {PANEL}; color: {TEXT2}; border: 1px solid {LINE}; border-radius: 8px;
  padding: 0 14px; min-height: 34px; font-size: 13px;
}}
QToolButton {{ padding: 0 10px; min-height: 32px; }}
QPushButton:hover, QToolButton:hover {{ background: {RAISED}; color: {TEXT}; }}
QPushButton:pressed, QToolButton:pressed {{ background: #262A31; }}
QPushButton:disabled, QToolButton:disabled {{ color: #555A63; background: #141518; border-color: {LINE_SOFT}; }}
QPushButton:checked, QToolButton:checked {{ background: {AMBER_SOFT_BG}; color: {AMBER_SOFT_FG}; border-color: {AMBER}; }}
QPushButton[variant="primary"], QPushButton#AddBtn, QPushButton#SaveBtn, QPushButton#UpdateBtn, QPushButton#Post {{
  background: {AMBER}; color: {AMBER_INK}; border: none; font-weight: 600; padding: 0 16px;
}}
QPushButton[variant="primary"]:hover, QPushButton#AddBtn:hover, QPushButton#SaveBtn:hover,
QPushButton#UpdateBtn:hover, QPushButton#Post:hover {{ background: {AMBER_HOVER}; color: {AMBER_INK}; }}
QPushButton[variant="primary"]:disabled, QPushButton#Post:disabled {{ background: #3A3022; color: #7A6A50; }}
QPushButton[variant="secondary"] {{ background: {LINE}; color: {TEXT}; border: none; font-weight: 600; }}
QPushButton[variant="secondary"]:hover {{ background: #343942; }}
QPushButton[variant="quiet"] {{ background: transparent; }}
QPushButton[variant="approve"], QPushButton#Approve {{ background: {GREEN}; color: #07210F; border: none; font-weight: 600; }}
QPushButton[variant="approve"]:hover, QPushButton#Approve:hover {{ background: #52CC8C; color: #07210F; }}
QPushButton[variant="approve"]:disabled, QPushButton#Approve:disabled {{ background: #17291F; color: #4E7A60; }}
QPushButton[variant="retake"], QPushButton#Retake {{ background: #2A1611; color: #FF9A80; border: 1px solid #5A2A1E; font-weight: 600; }}
QPushButton[variant="retake"]:hover, QPushButton#Retake:hover {{ background: #3A1E17; }}
QPushButton[variant="retake"]:disabled, QPushButton#Retake:disabled {{ background: #1A1311; color: #6E4A40; border-color: #3A221C; }}
QPushButton[variant="danger"], QPushButton#DeleteBtn {{ background: #2A1414; color: #FF8A8A; border: 1px solid #5A2222; font-weight: 600; }}
QPushButton[variant="danger"]:hover, QPushButton#DeleteBtn:hover {{ background: #3A1A1A; }}
QPushButton[variant="review"] {{ background: {BLUE}; color: #0B1430; border: none; font-weight: 600; }}
QPushButton[variant="review"]:hover {{ background: #7AA2FF; color: #0B1430; }}
QPushButton[variant="chip"] {{ border-radius: 14px; min-height: 28px; padding: 0 12px; font-size: 12px; background: transparent; }}
QPushButton[variant="chip"]:checked {{ background: {AMBER_SOFT_BG}; color: {AMBER_SOFT_FG}; border-color: {AMBER}; font-weight: 600; }}
QPushButton[variant="nav"] {{
  background: transparent; border: none; border-radius: 8px; text-align: left; padding: 0 10px;
  min-height: 36px; color: {TEXT2};
}}
QPushButton[variant="nav"]:hover {{ background: #1A1C20; color: {TEXT}; }}
QPushButton[variant="nav"]:checked {{ background: {RAISED}; color: {TEXT}; font-weight: 600; border: none; }}
QPushButton[variant="nav"]:disabled {{ background: transparent; color: #4E535C; }}
QPushButton::menu-indicator {{ image: url({down}); subcontrol-position: right center; subcontrol-origin: padding; right: 8px; }}

/* ---------- fields ---------- */
QLineEdit, QPlainTextEdit, QTextEdit, QSpinBox, QDoubleSpinBox, QComboBox, QDateEdit {{
  background: {PANEL}; color: {TEXT}; border: 1px solid {LINE}; border-radius: 8px;
  padding: 6px 10px; selection-background-color: {AMBER}; selection-color: {AMBER_INK};
}}
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox {{ min-height: 22px; }}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {{ border-color: {AMBER}; }}
QLineEdit:disabled, QPlainTextEdit:disabled, QTextEdit:disabled, QComboBox:disabled, QSpinBox:disabled {{ color: #5E636C; background: #141518; border-color: {LINE_SOFT}; }}
QComboBox {{ padding-right: 28px; }}
QComboBox::drop-down {{ border: none; width: 24px; }}
QComboBox::down-arrow {{ image: url({down}); width: 12px; height: 12px; }}
QComboBox QAbstractItemView {{ background: #1A1C20; border: 1px solid {LINE}; border-radius: 8px; padding: 4px;
  selection-background-color: {RAISED}; selection-color: {TEXT}; outline: none; }}
QSpinBox::up-button, QDoubleSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::down-button {{
  border: none; width: 18px; background: transparent; }}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{ image: url({up}); width: 10px; height: 10px; }}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{ image: url({down}); width: 10px; height: 10px; }}
QCheckBox {{ spacing: 8px; color: {TEXT2}; background: transparent; }}
QCheckBox::indicator {{ width: 16px; height: 16px; border-radius: 4px; border: 1px solid #3A3F48; background: {PANEL}; }}
QCheckBox::indicator:hover {{ border-color: {AMBER}; }}
QCheckBox::indicator:checked {{ background: {AMBER}; border-color: {AMBER}; image: url({check}); }}
QRadioButton {{ spacing: 8px; color: {TEXT2}; background: transparent; }}

/* ---------- lists, trees, tables ---------- */
QListWidget, QListView, QTreeWidget, QTreeView, QTableWidget, QTableView, QTextBrowser {{
  background: {PANEL}; border: 1px solid {LINE_SOFT}; border-radius: 10px; alternate-background-color: #191B1F;
}}
QListWidget::item, QListView::item {{ padding: 6px 8px; border-radius: 6px; color: {TEXT}; }}
QListWidget::item:hover, QListView::item:hover {{ background: #1C1F24; }}
QListWidget::item:selected, QListView::item:selected {{ background: {RAISED}; color: {TEXT}; }}
QTreeView::item, QTreeWidget::item {{ padding: 6px 4px; border-bottom: 1px solid #1E2025; }}
QTreeView::item:hover, QTreeWidget::item:hover {{ background: #1C1F24; }}
QTreeView::item:selected, QTreeWidget::item:selected {{ background: {RAISED}; color: {TEXT}; }}
QTreeView::branch {{ background: transparent; }}
QTreeView::branch:has-children:closed {{ image: url({right}); }}
QTreeView::branch:has-children:open {{ image: url({down}); }}
QHeaderView {{ background: transparent; }}
QHeaderView::section {{
  background: {PANEL}; color: {MUTED}; border: none; border-bottom: 1px solid {LINE_SOFT};
  padding: 10px 8px; font-size: 11px; font-weight: 700;
}}

/* ---------- containers ---------- */
QScrollArea {{ background: transparent; border: none; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
QSplitter::handle {{ background: {LINE_SOFT}; }}
QTabWidget::pane {{ border: 1px solid {LINE_SOFT}; border-radius: 10px; top: -1px; background: {PANEL}; }}
QTabBar::tab {{ background: transparent; color: {MUTED}; padding: 8px 14px; border: none; border-bottom: 2px solid transparent; }}
QTabBar::tab:selected {{ color: {TEXT}; border-bottom: 2px solid {AMBER}; }}
QTabBar::tab:hover {{ color: {TEXT}; }}
QGroupBox {{ border: 1px solid {LINE_SOFT}; border-radius: 10px; margin-top: 14px; padding: 12px; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 10px; color: {MUTED}; font-size: 11px; font-weight: 700; }}
QProgressBar {{ background: {LINE_SOFT}; border: none; border-radius: 3px; max-height: 6px; text-align: center; color: transparent; }}
QProgressBar::chunk {{ background: {GREEN}; border-radius: 3px; }}
QMenu {{ background: #1A1C20; border: 1px solid {LINE}; border-radius: 10px; padding: 6px; }}
QMenu::item {{ padding: 8px 22px 8px 14px; border-radius: 6px; color: {TEXT}; background: transparent; }}
QMenu::item:selected {{ background: {RAISED}; }}
QMenu::item:disabled {{ color: {MUTED}; }}
QMenu::separator {{ height: 1px; background: {LINE}; margin: 6px 8px; }}
QMenu::indicator {{ width: 14px; height: 14px; left: 4px; }}
QMenu::indicator:checked {{ image: url({check}); background: {AMBER}; border-radius: 3px; }}
QStatusBar {{ background: {SIDEBAR}; color: {MUTED}; border-top: 1px solid {LINE_SOFT}; }}
QMessageBox {{ background: {BG}; }}
QMessageBox QPushButton {{ min-width: 80px; }}
QInputDialog {{ background: {BG}; }}

/* ---------- scrollbars ---------- */
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle {{ background: #30353D; border-radius: 3px; min-height: 30px; min-width: 30px; }}
QScrollBar::handle:hover {{ background: #3D434C; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

/* ---------- named surfaces ---------- */
#Sidebar {{ background: {SIDEBAR}; border-right: 1px solid {LINE_SOFT}; }}
#Card {{ background: {PANEL}; border: 1px solid {LINE_SOFT}; border-radius: 12px; }}
#Card:hover {{ border-color: #3A3F48; }}
#Panel {{ background: {PANEL}; border: 1px solid {LINE_SOFT}; border-radius: 12px; }}
#ReviewStrip {{ background: {BLUE_SOFT_BG}; border: 1px solid {BLUE_SOFT_LINE}; border-radius: 12px; }}
#UserChip {{ background: #1A1C20; border: 1px solid {LINE_SOFT}; border-radius: 10px; }}
"""


_RES = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "resources")
APP_ICON = os.path.join(_RES, "muffin.ico")


def load_fonts():
    """Register the bundled Inter (resources/fonts, SIL Open Font License) with Qt."""
    folder = os.path.join(_RES, "fonts")
    if os.path.isdir(folder):
        for f in sorted(os.listdir(folder)):
            if f.lower().endswith((".ttf", ".otf")):
                QFontDatabase.addApplicationFont(os.path.join(folder, f))


def app_icon():
    """The MuffinPipeline icon (resources/muffin.ico)."""
    from PySide6.QtGui import QIcon
    return QIcon(APP_ICON) if os.path.exists(APP_ICON) else QIcon()


def app_pixmap(height):
    """The icon as a pixmap `height` px tall, for the sign-in card. Uses the 512 px PNG
    (an .ico opened as a QPixmap only gives its first, possibly small, frame)."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QPixmap
    png = os.path.splitext(APP_ICON)[0] + ".png"
    pm = QPixmap(png if os.path.exists(png) else APP_ICON)
    if pm.isNull():
        return pm
    pm = pm.scaledToHeight(height * 2, Qt.SmoothTransformation)
    pm.setDevicePixelRatio(2.0)
    return pm


def project_crumb(name, extra=""):
    """Rich text for the line above a page title: the project name in amber, big enough to read."""
    from html import escape
    t = f'<span style="color:{AMBER}; font-size:15px; font-weight:700;">{escape(name or "")}</span>'
    if extra:
        t += f'<span style="color:{MUTED}; font-size:12px;">&nbsp;&nbsp;·&nbsp;&nbsp;{escape(extra)}</span>'
    return t


# ---------------------------------------------------------------------------- light mode
# Every colour in the code is written for the dark look. Light mode translates them on the
# way out (stylesheets, rich text, painted colours): the main surfaces through LIGHT_MAP,
# anything else by flipping its lightness (dark tints -> pale tints, pastel text -> deep
# text). Mid-tone accents (amber, blue, green buttons) stay as they are. The review
# player always stays dark so footage is judged against a dark surround.
MODE = "dark"
LIGHT_MAP = {
    "#0F1012": "#F3F4F6", "#131417": "#FAFAFB", "#17191D": "#FFFFFF", "#1F2227": "#ECEEF1",
    "#2A2E35": "#D5D9DF", "#23262C": "#E4E7EB", "#ECEEF2": "#16181C", "#B4B9C2": "#4A505A",
    "#8A909B": "#6B7280", "#1A1C20": "#FFFFFF", "#191B1F": "#F7F8FA", "#1C1F24": "#F0F2F5",
    "#1E2025": "#EDEFF2", "#262A31": "#E2E5EA", "#141518": "#F0F1F3", "#555A63": "#A0A6B0",
    "#5E636C": "#9AA0AA", "#4E535C": "#A8AEB8", "#3A3F48": "#C4C9D1", "#30353D": "#C9CED6",
    "#3D434C": "#B3B9C2", "#343942": "#D0D4DA", "#1B1E23": "#F3F5F8", "#1A1D22": "#F5F6F8",
    "#22262D": "#FFF4E2", "#2B2113": "#FFF1DC", "#FFC06B": "#9A5A00", "#3A3022": "#F3E3C8",
    "#7A6A50": "#9C8A6A", "#FFFFFF": "#FFFFFF", "#26292F": "#E9EBEF", "#222428": "#ECEDF0",
    # inks on coloured buttons and drawing-pen colours keep their value
    "#1A1206": "#1A1206", "#07210F": "#07210F", "#0B1430": "#0B1430", "#F2A33A": "#F2A33A",
    "#FFB24F": "#FFB24F", "#5B8CFF": "#5B8CFF", "#7AA2FF": "#7AA2FF", "#3FB97A": "#3FB97A",
    "#52CC8C": "#52CC8C", "#FF3B3B": "#FF3B3B", "#FFD24A": "#FFD24A", "#4AD7FF": "#4AD7FF",
}
_HEX = None
_SUSPEND = 0


def _flip(hexcol):
    from colorsys import rgb_to_hls, hls_to_rgb
    h = hexcol.lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    r, g, b = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
    hu, l, sa = rgb_to_hls(r, g, b)
    if l < 0.40:                 # dark surfaces / tints -> pale tints
        l = 0.97 - l * 0.35
        sa = min(sa, 0.75)
    elif l > 0.60:               # light text -> dark text (pastels become deep colours)
        l = max(0.22, 1.02 - l) if sa > 0.25 else 1.0 - l
        if sa > 0.25:
            sa = min(1.0, sa * 0.9 + 0.1)
    else:
        return hexcol
    r, g, b = hls_to_rgb(hu, l, sa)
    return "#%02X%02X%02X" % (round(r * 255), round(g * 255), round(b * 255))


def remap(text):
    """Translate the dark-look colours in `text` (a stylesheet, HTML or one "#RRGGBB")
    for the current mode. Identity in dark mode."""
    global _HEX
    if MODE != "light" or _SUSPEND or not text or "#" not in text:
        return text   # dark mode, or building the always-dark review player
    if _HEX is None:
        import re
        _HEX = re.compile(r"#(?:[0-9A-Fa-f]{6}|[0-9A-Fa-f]{3})\b")

    def one(m):
        k = m.group(0).upper()
        if len(k) == 4:
            k = "#" + "".join(c * 2 for c in k[1:])
        return LIGHT_MAP.get(k) or _flip(k)
    return _HEX.sub(one, text)


def qc(col):
    """QColor for a dark-look colour, translated for the current mode."""
    return QColor(remap(col) if isinstance(col, str) else col)


class dark_scope:
    """Build widgets (the review player) in the dark look, whatever the mode."""
    def __enter__(self):
        global _SUSPEND
        _SUSPEND += 1

    def __exit__(self, *exc):
        global _SUSPEND
        _SUSPEND -= 1


def _in_dark_tree(w):
    try:
        while w is not None:
            if w.property("muffinDark"):
                return True
            w = w.parentWidget()
    except RuntimeError:
        pass
    return False


def _should_remap(w):
    return MODE == "light" and not _SUSPEND and not _in_dark_tree(w)


def _install_hooks():
    """Route every widget stylesheet and rich-text label through remap() (once)."""
    from PySide6.QtWidgets import QWidget
    if getattr(QWidget, "_muffin_hooked", False):
        return
    orig_ss, orig_text = QWidget.setStyleSheet, QLabel.setText

    def set_style_sheet(self, sheet):
        orig_ss(self, remap(sheet) if sheet and _should_remap(self) else sheet)

    def set_text(self, text):
        if text and "#" in text and "<" in text and _should_remap(self):
            text = remap(text)
        orig_text(self, text)
    QWidget.setStyleSheet = set_style_sheet
    QLabel.setText = set_text
    QWidget._muffin_hooked = True


def dark_palette(pal):
    for role, col in (("Window", BG), ("Base", PANEL), ("Text", TEXT), ("WindowText", TEXT),
                      ("Button", PANEL), ("ButtonText", TEXT2), ("Highlight", AMBER), ("HighlightedText", AMBER_INK),
                      ("ToolTipBase", RAISED), ("ToolTipText", TEXT), ("PlaceholderText", MUTED),
                      ("AlternateBase", "#191B1F")):
        pal.setColor(getattr(pal.ColorRole, role), QColor(col))
    return pal


def set_mode(mode, app=None):
    """"dark" or "light". Re-styles the application; widgets built before this keep their
    look until they are rebuilt (main.py rebuilds its pages)."""
    global MODE
    MODE = "light" if mode == "light" else "dark"
    if app is not None:
        app.setStyleSheet(stylesheet())
        pal = dark_palette(app.palette())
        for role in ("Window", "Base", "Text", "WindowText", "Button", "ButtonText", "ToolTipBase",
                     "ToolTipText", "PlaceholderText", "AlternateBase"):
            r = getattr(pal.ColorRole, role)
            pal.setColor(r, qc(pal.color(r).name().upper()))
        app.setPalette(pal)


def apply(app, mode=None):
    """Set fonts and the Graphite stylesheet on the whole application."""
    global UI_FONT, MONO_FONT
    _install_hooks()
    load_fonts()
    app.setWindowIcon(app_icon())
    fams = set(QFontDatabase.families())
    for f in ("Inter", "Segoe UI Variable Text", "Segoe UI", "Helvetica Neue", "Arial"):
        if f in fams:
            UI_FONT = f
            break
    for f in ("JetBrains Mono", "Cascadia Mono", "Consolas", "Menlo", "Courier New"):
        if f in fams:
            MONO_FONT = f
            break
    font = QFont(UI_FONT)
    font.setPixelSize(13)
    app.setFont(font)
    app.setStyle("Fusion")   # consistent, fully stylable base on every OS
    set_mode(mode or MODE, app)
