"""App shell: the Graphite left sidebar + a content area (design canvas: every screen).

The sidebar replaces the old menu bar and per-screen header buttons:
Projects · My Tasks · Project Sheet · Review (count: to review + playlists); the notification bell and the
dark/light toggle sit in a top bar above the pages,
then Users & Teams (admin) and Settings, a project switcher at the top and the user chip
(logout) at the bottom. It only emits signals; main.py decides what each one does.
"""

import os

from PySide6.QtCore import Qt, Signal, QByteArray, QSize
from PySide6.QtGui import QIcon, QPixmap, QPainter
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (QWidget, QHBoxLayout, QVBoxLayout, QLabel, QPushButton, QFrame,
                               QStackedWidget, QMenu, QButtonGroup, QSizePolicy)

from ui import theme

# stroke icons (24-unit viewBox), drawn in a colour per state
ICONS = {
    "projects": '<rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/>'
                '<rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/>',
    "tasks": '<path d="M9 11l3 3 8-8"/><path d="M20 12v7a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h9"/>',
    "sheet": '<path d="M3 6h18M3 12h18M3 18h18"/>',
    "review": '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M10 9l5 3-5 3z"/>',
    "bell": '<path d="M18 8a6 6 0 0 0-12 0c0 7-3 9-3 9h18s-3-2-3-9"/><path d="M13.7 21a2 2 0 0 1-3.4 0"/>',
    "users": '<circle cx="9" cy="8" r="4"/><path d="M2 21a7 7 0 0 1 14 0"/><path d="M17 11a3 3 0 1 0 0-6M22 21a6 6 0 0 0-4-5.6"/>',
    "settings": '<circle cx="12" cy="12" r="3"/><path d="M12 2v3M12 19v3M4.2 4.2l2.1 2.1M17.7 17.7l2.1 2.1M2 12h3M19 12h3M4.2 19.8l2.1-2.1M17.7 6.3l2.1-2.1"/>',
    "chevron": '<path d="M7 10l5 5 5-5"/>',
    "plus": '<path d="M12 5v14M5 12h14"/>',
    "refresh": '<path d="M21 12a9 9 0 1 1-3-6.7L21 8"/><path d="M21 3v5h-5"/>',
    "search": '<circle cx="11" cy="11" r="7"/><path d="M21 21l-4.3-4.3"/>',
    "dots": '<circle cx="5" cy="12" r="1.2"/><circle cx="12" cy="12" r="1.2"/><circle cx="19" cy="12" r="1.2"/>',
    "play": '<path d="M7 4l13 8-13 8z"/>',
    "playlist": '<path d="M3 6h13M3 11h13M3 16h8"/><path d="M16 14l6 3.5-6 3.5z"/>',
    "pause": '<path d="M8 5v14M16 5v14"/>',
    "step_back": '<path d="M6 5v14"/><path d="M19 5l-10 7 10 7z"/>',
    "step_fwd": '<path d="M18 5v14"/><path d="M5 5l10 7-10 7z"/>',
    "check": '<path d="M5 12l5 5L20 7"/>',
    "back": '<path d="M15 18l-6-6 6-6"/>',
    "forward": '<path d="M9 18l6-6-6-6"/>',
    "tools": '<path d="M14.7 6.3a4 4 0 0 0-5.4 5.4L3 18l3 3 6.3-6.3a4 4 0 0 0 5.4-5.4l-2.5 2.5-2.4-.6-.6-2.4z"/>',
    "pulse": '<path d="M3 12h4l3-8 4 16 3-8h4"/>',
    "sun": '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/>',
    "moon": '<path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z"/>',
}


def icon(name, color=theme.TEXT2, size=16, width=2.0):
    """A QIcon from one of the stroke icons above, in one colour."""
    color = theme.remap(color)
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{color}" '
           f'stroke-width="{width}" stroke-linecap="round" stroke-linejoin="round">{ICONS[name]}</svg>')
    r = QSvgRenderer(QByteArray(svg.encode()))
    pm = QPixmap(size * 2, size * 2)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    r.render(p)
    p.end()
    pm.setDevicePixelRatio(2.0)
    return QIcon(pm)


def project_thumbnail(project, w, h, radius=8):
    """The project's thumbnail cropped to w×h with rounded corners, or (no image) its
    placeholder tone with the project's initials, so every project is recognisable."""
    from PySide6.QtGui import QPainterPath, QColor, QFont
    out = QPixmap(w * 2, h * 2)
    out.fill(Qt.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.SmoothPixmapTransform)
    path = QPainterPath()
    path.addRoundedRect(0, 0, w * 2, h * 2, radius * 2, radius * 2)
    p.setClipPath(path)
    src = (project or {}).get("thumbnail") or ""
    if not (src and os.path.exists(src)):
        from core.utils import get_placeholder_thumbnail
        src = get_placeholder_thumbnail()   # no thumbnail picked: the grey checker
    pm = QPixmap(src) if src and os.path.exists(src) else QPixmap()
    if not pm.isNull():
        pm = pm.scaled(w * 2, h * 2, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
        p.drawPixmap((w * 2 - pm.width()) // 2, (h * 2 - pm.height()) // 2, pm)
    else:
        name = (project or {}).get("name", "")
        p.fillPath(path, QColor(theme.tone_for(name)))   # placeholder tones stay dark, like footage
        f = QFont(theme.UI_FONT)
        f.setPixelSize(max(10, int(h * 0.8)))
        f.setBold(True)
        p.setFont(f)
        p.setPen(QColor(255, 255, 255, 170))
        p.drawText(out.rect(), Qt.AlignCenter, theme.initials(name))
    p.end()
    out.setDevicePixelRatio(2.0)
    return out


class NavButton(QPushButton):
    """Sidebar entry: icon (amber when active), label, optional count badge."""

    def __init__(self, key, text, icon_name, badge_colors=None):
        super().__init__("  " + text)
        self.key = key
        self.setProperty("variant", "nav")
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self._icons = (icon(icon_name, theme.TEXT2), icon(icon_name, theme.AMBER))
        self.setIcon(self._icons[0])
        self.setIconSize(QSize(16, 16))
        self.toggled.connect(lambda on: self.setIcon(self._icons[1 if on else 0]))
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 8, 0)
        lay.addStretch()
        self.badge = QLabel("")
        bg, fg = badge_colors or ("#2A3A5C", "#A9C2FF")
        self.badge.setStyleSheet(f"background: {bg}; color: {fg}; border-radius: 9px; padding: 1px 7px; "
                                 f"font-size: 11px; font-weight: 600;")
        self.badge.setFixedHeight(18)
        self.badge.setAlignment(Qt.AlignCenter)
        self.badge.setVisible(False)
        lay.addWidget(self.badge, 0, Qt.AlignVCenter)

    def set_badge(self, n):
        self.badge.setText(str(n))
        self.badge.setVisible(bool(n))


class Sidebar(QFrame):
    navigate = Signal(str)            # projects · tasks · sheet · review · notifications · users
    settings_action = Signal(str)     # root · dcc · kitsu
    project_switch = Signal(dict)
    logout = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Sidebar")
        self.setFixedWidth(232)
        self.projects = []
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 20, 14, 14)
        lay.setSpacing(4)

        # (no brand block: the window title already says MuffinPipeline)

        # current project: thumbnail + big name; click to switch
        self.project_btn = QPushButton()
        self.project_btn.setObjectName("ProjectSwitch")
        self.project_btn.setCursor(Qt.PointingHandCursor)
        self.project_btn.setToolTip("Switch project")
        switch_css = (
            f"QPushButton#ProjectSwitch {{ background: {theme.PANEL}; border: 1px solid {theme.LINE}; "
            f"border-radius: 12px; padding: 0; text-align: left; }}"
            f"QPushButton#ProjectSwitch:hover {{ border-color: {theme.AMBER}; }}"
            f"QPushButton#ProjectSwitch::menu-indicator {{ width: 0; image: none; }}")
        pl = QVBoxLayout(self.project_btn)
        pl.setContentsMargins(6, 6, 6, 10)
        pl.setSpacing(8)
        self.project_thumb = QLabel()
        self.project_thumb.setFixedSize(190, 96)
        self.project_thumb.setAlignment(Qt.AlignCenter)
        pl.addWidget(self.project_thumb)
        prow = QHBoxLayout()
        prow.setContentsMargins(6, 0, 4, 0)
        pcol = QVBoxLayout()
        pcol.setSpacing(1)
        cap = QLabel("CURRENT PROJECT")
        cap.setStyleSheet(f"color: {theme.MUTED}; font-size: 10px; font-weight: 700; letter-spacing: 1px; background: transparent;")
        pcol.addWidget(cap)
        self.project_name = QLabel()
        self.project_name.setStyleSheet(f"color: {theme.TEXT}; font-size: 18px; font-weight: 700; background: transparent;")
        pcol.addWidget(self.project_name)
        self.project_meta = QLabel()
        self.project_meta.setStyleSheet(f"color: {theme.TEXT2}; font-size: 11px; background: transparent;")
        pcol.addWidget(self.project_meta)
        prow.addLayout(pcol, 1)
        chev = QLabel()
        chev.setPixmap(icon("chevron", theme.TEXT2, 16).pixmap(16, 16))
        chev.setStyleSheet("background: transparent;")
        prow.addWidget(chev, 0, Qt.AlignVCenter)
        pl.addLayout(prow)
        for w in (self.project_thumb, cap, self.project_name, self.project_meta, chev):
            w.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.project_menu = QMenu(self)
        self.project_btn.setMenu(self.project_menu)
        self.project_menu.aboutToShow.connect(self._fill_project_menu)
        h = pl.sizeHint().height() - 2   # the app stylesheet's min-height would win over setFixedHeight
        # set once: styleSheet() already holds translated colours and must not be translated again
        self.project_btn.setStyleSheet(switch_css + f"QPushButton#ProjectSwitch {{ min-height: {h}px; max-height: {h}px; }}")
        self.project_btn.setVisible(False)
        lay.addWidget(self.project_btn)
        lay.addSpacing(8)

        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self.buttons = {}
        for key, text, ic, badge in (("projects", "Projects", "projects", None),
                                     ("tasks", "My Tasks", "tasks", None),
                                     ("sheet", "Project Sheet", "sheet", None),
                                     ("review", "Review", "review", ("#2A3A5C", "#A9C2FF")),
                                     ):
            b = NavButton(key, text, ic, badge)
            b.clicked.connect(lambda _=False, k=key: self.navigate.emit(k))
            if key in ("projects", "tasks", "sheet"):
                self.group.addButton(b)
            else:
                b.setCheckable(False)   # these open windows; they never become "the page"
            self.buttons[key] = b
            lay.addWidget(b)

        div = QFrame()
        div.setFixedHeight(1)
        div.setStyleSheet(f"background: {theme.LINE_SOFT}; margin: 10px 4px;")
        lay.addWidget(div)
        sec = theme.label("STUDIO", "section")
        sec.setContentsMargins(10, 4, 0, 4)
        lay.addWidget(sec)
        self.status_btn = NavButton("status", "Studio Status", "pulse")
        self.status_btn.clicked.connect(lambda: self.navigate.emit("status"))
        self.group.addButton(self.status_btn)
        self.buttons["status"] = self.status_btn
        lay.addWidget(self.status_btn)
        self.users_btn = NavButton("users", "Users && Teams", "users")   # && = a literal & in Qt
        self.users_btn.setCheckable(False)
        self.users_btn.clicked.connect(lambda: self.navigate.emit("users"))
        lay.addWidget(self.users_btn)
        self.settings_btn = NavButton("settings", "Settings", "settings")
        self.settings_btn.setCheckable(False)
        self.settings_menu = QMenu(self)
        self._is_admin = False
        self.settings_btn.clicked.connect(self._show_settings_menu)
        lay.addWidget(self.settings_btn)
        lay.addStretch()

        self.user_chip = QPushButton()
        self.user_chip.setObjectName("UserChip")
        self.user_chip.setCursor(Qt.PointingHandCursor)
        self.user_chip.setStyleSheet(f"QPushButton#UserChip {{ background: #1A1C20; border: 1px solid {theme.LINE_SOFT}; "
                                     f"border-radius: 10px; min-height: 50px; text-align: left; padding: 0; }}"
                                     f"QPushButton#UserChip:hover {{ border-color: #3A3F48; }}")
        chip = QHBoxLayout(self.user_chip)
        chip.setContentsMargins(10, 8, 10, 8)
        self.avatar = QLabel()
        self.avatar.setFixedSize(30, 30)
        self.avatar.setAlignment(Qt.AlignCenter)
        chip.addWidget(self.avatar)
        who = QVBoxLayout()
        who.setSpacing(0)
        self.user_name = QLabel()
        self.user_name.setStyleSheet("font-weight: 600;")
        self.user_role = theme.label("", "muted")
        self.user_role.setStyleSheet("font-size: 11px;")
        who.addWidget(self.user_name)
        who.addWidget(self.user_role)
        chip.addLayout(who)
        chip.addStretch()
        umenu = QMenu(self)
        umenu.addAction("Log out", self.logout.emit)
        self.user_chip.clicked.connect(lambda: umenu.exec(self.user_chip.mapToGlobal(self.user_chip.rect().topRight())))
        lay.addWidget(self.user_chip)

    def _show_settings_menu(self):
        self._build_settings_menu().exec(self.settings_btn.mapToGlobal(self.settings_btn.rect().topRight()))

    def _build_settings_menu(self):
        """Studio settings (project root, DCC paths, Kitsu) are admin-only; everyone can
        pick dark / light."""
        m = self.settings_menu
        m.clear()
        if self._is_admin:
            m.addAction("Project Root…", lambda: self.settings_action.emit("root"))
            m.addAction("DCC Paths…", lambda: self.settings_action.emit("dcc"))
            m.addSeparator()
            m.addAction("Kitsu Production Tracker…", lambda: self.settings_action.emit("kitsu"))
            m.addSeparator()
        sec = m.addAction("APPEARANCE")
        sec.setEnabled(False)
        for mode, text in (("dark", "Dark mode"), ("light", "Light mode")):
            a = m.addAction(text, lambda mode=mode: self.settings_action.emit("mode:" + mode))
            a.setCheckable(True)
            a.setChecked(theme.MODE == mode)
        return m

    # ------------------------------------------------------------------ state
    def set_user(self, user, is_admin=False):
        name = (user or {}).get("username", "")
        role = (user or {}).get("role", "")
        teams = ", ".join((user or {}).get("teams") or [])
        bg, fg = theme.avatar_colors(name)
        self.avatar.setText(theme.initials(name))
        self.avatar.setStyleSheet(f"background: {bg}; color: {fg}; border-radius: 15px; font-weight: 600; font-size: 11px;")
        self.user_name.setText(name or "-")
        self.user_role.setText(role.title() + (f" · {teams}" if teams else ""))
        self.users_btn.setVisible(is_admin)
        self._is_admin = bool(is_admin)
        from core.constants import can_manage
        manager = bool(is_admin) or can_manage(role)
        self._is_manager = manager
        self.status_btn.setVisible(manager)

    def set_project(self, project):
        """project dict or None (on the hub). Enables My Tasks / Project Sheet."""
        on = bool(project)
        self.project_btn.setVisible(on)
        if on:
            name = project.get("name", "")
            fm = self.project_name.fontMetrics()
            self.project_name.setText(fm.elidedText(name, Qt.ElideRight, 170))
            self.project_name.setToolTip(name)
            self.project_meta.setText("  ·  ".join(str(x) for x in (
                f"{project['fps']} fps" if project.get("fps") else "", project.get("color_management", "")) if x))
            self.project_meta.setVisible(bool(self.project_meta.text()))
            self.project_thumb.setPixmap(project_thumbnail(project, 190, 96))
            self.project_thumb.setStyleSheet("background: transparent;")
        self.current_project = project
        for k in ("tasks", "sheet"):
            self.buttons[k].setEnabled(on)
        # with a current project the card above is the way to other projects
        self.buttons["projects"].setVisible(not on)

    def set_page(self, key):
        b = self.buttons.get(key)
        if b and b.isCheckable():
            b.setChecked(True)

    def set_counts(self, review=0, notifications=0):
        self.buttons["review"].set_badge(review)

    def _fill_project_menu(self):
        self.project_menu.clear()
        self.project_menu.setStyleSheet("QMenu { icon-size: 40px; } QMenu::item { padding: 8px 18px 8px 10px; font-size: 13px; }")
        cur = os.path.normpath((getattr(self, "current_project", None) or {}).get("path", "") or "?")
        for p in self.projects:
            a = self.project_menu.addAction(QIcon(project_thumbnail(p, 48, 27, radius=4)), p.get("name", "?"),
                                            lambda p=p: self.project_switch.emit(p))
            if os.path.normpath(p.get("path", "")) == cur:
                f = a.font()
                f.setBold(True)
                a.setFont(f)
                a.setText(a.text() + "   (current)")
        if not self.projects:
            a = self.project_menu.addAction("No other projects")
            a.setEnabled(False)
        self.project_menu.addSeparator()
        self.project_menu.addAction(icon("projects", theme.TEXT2, 16), "All projects…",
                                    lambda: self.navigate.emit("projects"))


class IconButton(QPushButton):
    """Round icon button with an optional count badge on its corner (top bar)."""

    def __init__(self, icon_name, tip, parent=None):
        super().__init__(parent)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(tip)
        self.setProperty("variant", "quiet")
        self.setFixedSize(38, 38)
        self.setStyleSheet("QPushButton { border-radius: 19px; padding: 0; min-height: 36px; max-height: 36px; }")
        self.set_icon(icon_name)
        self.badge = QLabel("", self)
        self.badge.setAlignment(Qt.AlignCenter)
        self.badge.setStyleSheet(f"background: {theme.AMBER}; color: {theme.AMBER_INK}; border-radius: 8px; "
                                 f"font-size: 10px; font-weight: 700; padding: 0 4px;")
        self.badge.setFixedHeight(16)
        self.badge.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.badge.hide()

    def set_icon(self, icon_name):
        self.setIcon(icon(icon_name, theme.TEXT2, 18))
        self.setIconSize(QSize(18, 18))

    def set_badge(self, n):
        self._count = n
        self.badge.setText(str(n) if n < 100 else "99+")
        self.badge.adjustSize()
        self.badge.setFixedWidth(max(16, self.badge.sizeHint().width() + 2))
        self._place_badge()

    def _place_badge(self):
        """The badge overlaps the button's top-right edge. A child is clipped to the button, so
        it lives on the button's parent (the top bar), kept in step on move / resize / show."""
        parent = self.parentWidget()
        if parent is not None and self.badge.parentWidget() is not parent:
            self.badge.setParent(parent)
        g = self.geometry()
        self.badge.move(g.right() - self.badge.width() + 5, g.top() - 3)
        self.badge.setVisible(bool(getattr(self, "_count", 0)) and self.isVisible())
        self.badge.raise_()

    def moveEvent(self, e):
        super().moveEvent(e)
        self._place_badge()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._place_badge()

    def showEvent(self, e):
        super().showEvent(e)
        self._place_badge()

    def hideEvent(self, e):
        super().hideEvent(e)
        self.badge.hide()


class AppShell(QWidget):
    """Sidebar + (top bar with the mode toggle and the notification bell) + content stack.
    main.py puts the hub / workspace views in `content`."""

    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.sidebar = Sidebar()
        lay.addWidget(self.sidebar)
        right = QVBoxLayout()
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(0)
        bar = QHBoxLayout()
        bar.setContentsMargins(24, 12, 28, 0)
        bar.setSpacing(8)
        bar.addStretch()
        self.mode_btn = IconButton("sun" if theme.MODE == "dark" else "moon",
                                   "Switch to light mode" if theme.MODE == "dark" else "Switch to dark mode")
        self.mode_btn.clicked.connect(lambda: self.sidebar.settings_action.emit("mode:toggle"))
        bar.addWidget(self.mode_btn)
        self.bell = IconButton("bell", "Notifications")
        self.bell.clicked.connect(lambda: self.sidebar.navigate.emit("notifications"))
        bar.addWidget(self.bell)
        right.addLayout(bar)
        self.content = QStackedWidget()
        self.content.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        right.addWidget(self.content, 1)
        lay.addLayout(right, 1)

    def set_counts(self, review=0, notifications=0):
        self.sidebar.set_counts(review=review)
        self.bell.set_badge(notifications)

    def show_page(self, widget):
        if self.content.indexOf(widget) < 0:
            self.content.addWidget(widget)
        old = [self.content.widget(i) for i in range(self.content.count()) if self.content.widget(i) is not widget]
        self.content.setCurrentWidget(widget)
        return old
