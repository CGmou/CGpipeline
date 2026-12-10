"""Notification bell + panel, tray toasts, and the hook into the built-in review player.

NotificationService polls every project's registry (core.notifications.scan_project)
on a timer, so status changes made anywhere — the project sheet, or a Maya /
Houdini / Blender publish — turn into notifications without those writers
knowing about it.
"""

import os
from datetime import datetime

from PySide6.QtCore import QObject, QTimer, Signal, Qt
from PySide6.QtGui import QIcon, QPixmap, QPainter, QColor, QFont
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QListWidget, QListWidgetItem, QWidget,
                               QPushButton, QLabel, QToolButton, QSystemTrayIcon, QMessageBox,
                               QInputDialog, QCheckBox)

from core import notifications as notif
from ui import theme
from core import review

POLL_MS = 15000

DIALOG_STYLE = """
    QDialog { background-color: #1E1E1E; }
    QLabel { color: #BBB; }
    QListWidget { background-color: #252525; color: #DDD; border: 1px solid #3D3D3D; }
    QListWidget::item { padding: 8px; border-bottom: 1px solid #333; }
    QListWidget::item:selected { background-color: #0078D4; color: white; }
    QPushButton { background-color: #444; color: white; border: none; padding: 7px 14px; border-radius: 4px; }
    QPushButton:hover { background-color: #555; }
    QPushButton:disabled { background-color: #2E2E2E; color: #666; }
    #Approve { background-color: #28A745; } #Retake { background-color: #E0702A; }
    QCheckBox { color: #BBB; }
"""


def app_icon():
    """The MuffinPipeline icon for the tray (falls back to a drawn "M")."""
    from ui import theme
    ic = theme.app_icon()
    if not ic.isNull():
        return ic
    pm = QPixmap(64, 64)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(QColor("#F2A33A"))   # Graphite amber
    p.setPen(Qt.NoPen)
    p.drawEllipse(2, 2, 60, 60)
    p.setPen(QColor("white"))
    f = QFont("Segoe UI", 30, QFont.Bold)
    p.setFont(f)
    p.drawText(pm.rect(), Qt.AlignCenter, "M")
    p.end()
    return QIcon(pm)


class NotificationService(QObject):
    """Scans projects on a timer. `changed` fires when the visible list or unread
    count may have changed; `arrived` carries events new to this session that this
    user should see (for toasts)."""
    changed = Signal()
    arrived = Signal(list)

    def __init__(self, hub, auth, parent=None):
        super().__init__(parent)
        self.hub = hub
        self.auth = auth
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)

    @property
    def username(self):
        return (self.auth.current_user or {}).get("username", "")

    @property
    def role(self):
        return (self.auth.current_user or {}).get("role", "")

    def project_list(self):
        """(path, name) for every project in the hub index the user can see."""
        out = []
        user = self.auth.current_user or {}
        # Same rule as the project hub: admins see every project, everyone else
        # (supervisors included) only the projects assigned to them.
        allowed = None if self.auth.is_admin() else set(user.get("projects") or [])
        for p in getattr(self.hub, "projects", []) or []:
            path = p.get("path")
            if not path or not os.path.isdir(path):
                continue
            if allowed is not None and p.get("id") not in allowed:
                continue
            out.append((path, p.get("name", "")))
        return out

    def start(self):
        self.poll()
        self.timer.start(POLL_MS)

    def stop(self):
        self.timer.stop()

    def poll(self):
        if not self.auth.current_user:
            return
        fresh = []
        for path, name in self.project_list():
            try:
                fresh.extend(notif.scan_project(path, name))
            except Exception as e:  # never let a bad project kill the timer
                print(f"MuffinPipeline: notification scan failed for {path}: {e}")
        mine = notif.filter_visible(fresh, self.username, self.role)
        if mine:
            self.arrived.emit(mine)
        self.changed.emit()

    def events(self):
        return notif.events_for([p for p, _ in self.project_list()], self.username, self.role)

    def unread_count(self):
        read = notif.read_ids(self.username)
        return sum(1 for e in self.events() if e["id"] not in read)


class NotificationBell(QToolButton):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Notifications")
        self.set_count(0)

    def set_count(self, n):
        self.setText(f"🔔 {n}" if n else "🔔")
        bg = "#E0702A" if n else "transparent"
        self.setStyleSheet(f"QToolButton {{ color: white; background: {bg}; border: none; "
                           f"border-radius: 9px; padding: 2px 10px; font-size: 13px; margin: 2px 6px; }}"
                           "QToolButton:hover { background: #1F2227; }")


def _rel_time(iso):
    try:
        dt = datetime.fromisoformat(iso)
    except (TypeError, ValueError):
        return iso or ""
    secs = (datetime.now() - dt).total_seconds()
    if secs < 60:
        return "just now"
    if secs < 3600:
        return f"{int(secs // 60)} min ago"
    if secs < 86400:
        return f"{int(secs // 3600)} h ago"
    return dt.strftime("%Y-%m-%d %H:%M")


def _load_task(event):
    from core.registry import TaskRegistry
    reg = TaskRegistry(event["project_path"])
    task = next((t for t in reg.tasks if t.get("id") == event.get("task_id")), None)
    return reg, task


def _parts(event):
    """(who, verb, verb colour, what, note) for one event, so each piece can be styled."""
    what = f"{event.get('entity', '?')} · {event.get('task_type', '?')}"
    actor = event.get("actor") or ""
    kind, st, note = event.get("kind"), event.get("status"), event.get("note") or ""
    if kind == "assigned":
        return actor or "A supervisor", "assigned you", "#FFC06B", what, note
    if kind == "comment":
        return actor or "Someone", "commented on", "#C9CDD4", what, note
    if kind == "revision":
        return actor or "An artist", f"submitted v{event.get('rev') or '?':0>3} of", "#A9C2FF", what, note
    if st == notif.STATUS_WFA:
        return actor or event.get("artist") or "An artist", "sent for approval", "#A9C2FF", what, note
    if st == "Done":
        return actor or "Supervisor", "approved", "#7FE0A6", what, note
    if st == "Retake":
        return actor or "Supervisor", "asked for a retake on", "#FF9A80", what, note
    return actor or "", f"set to {st}:", "#C9CDD4", what, note


class NotificationRow(QWidget):
    """One notification: unread dot · avatar · "who verb WHAT" · note · project/time · status pill."""

    def __init__(self, event, unread, parent=None):
        super().__init__(parent)
        from ui import theme
        from html import escape
        who, verb, vcol, what, note = _parts(event)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 12, 14, 12)
        lay.setSpacing(12)
        dot = QLabel()
        dot.setFixedSize(8, 8)
        dot.setStyleSheet(f"background: {theme.AMBER if unread else 'transparent'}; border-radius: 4px;")
        lay.addWidget(dot, 0, Qt.AlignTop | Qt.AlignHCenter)
        bg, fg = theme.avatar_colors(who)
        av = QLabel(theme.initials(who))
        av.setFixedSize(34, 34)
        av.setAlignment(Qt.AlignCenter)
        av.setStyleSheet(f"background: {bg}; color: {fg}; border-radius: 17px; font-weight: 700; font-size: 12px;")
        lay.addWidget(av, 0, Qt.AlignTop)
        col = QVBoxLayout()
        col.setSpacing(4)
        name_col = theme.TEXT if unread else theme.TEXT2
        head = QLabel(theme.remap(f'<span style="color:{name_col}; font-weight:700;">{escape(who)}</span> '
                      f'<span style="color:{vcol};">{escape(verb)}</span> '
                      f'<span style="color:{name_col}; font-weight:700;">{escape(what)}</span>'))
        head.setTextFormat(Qt.RichText)
        head.setWordWrap(True)
        head.setStyleSheet("font-size: 14px;")
        col.addWidget(head)
        if note:
            n = QLabel(note if len(note) < 240 else note[:240] + "…")
            n.setWordWrap(True)
            n.setStyleSheet(f"color: {theme.TEXT2 if unread else theme.MUTED}; font-size: 13px; "
                            f"background: #1B1E23; border-left: 3px solid {vcol}; border-radius: 4px; padding: 6px 10px;")
            col.addWidget(n)
        meta = QLabel(f"{escape(event.get('project', ''))}  ·  {escape(_rel_time(event.get('time')))}")
        meta.setStyleSheet(f"color: {theme.MUTED}; font-size: 12px;")
        col.addWidget(meta)
        lay.addLayout(col, 1)
        st = event.get("status") or ""
        if st:
            pill = QLabel(theme.status_colors(st)[2])
            pill.setStyleSheet(theme.pill_css(st))
            pill.setToolTip(f"Status when this happened: {st}")
            lay.addWidget(pill, 0, Qt.AlignTop)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)   # clicks go to the list item


class NotificationsDialog(QDialog):
    """List of the user's notifications with Review / Approve / Retake actions."""
    task_status_changed = Signal(str)   # project_path

    def __init__(self, service, parent=None):
        super().__init__(parent)
        self.service = service
        self.setWindowTitle("Notifications")
        self.setMinimumSize(680, 560)

        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        self.title = QLabel()
        self.title.setStyleSheet("font-size: 20px; font-weight: 700;")
        top.addWidget(self.title)
        top.addStretch()
        self.unread_only = QCheckBox("Unread only")
        self.unread_only.toggled.connect(self.refresh)
        top.addWidget(self.unread_only)
        lay.addLayout(top)

        self.list = QListWidget()
        self.list.setSpacing(0)
        self.list.setStyleSheet("QListWidget { padding: 4px; } QListWidget::item { border-bottom: 1px solid #23262C; "
                                "padding: 0; } QListWidget::item:hover { background: #1A1D22; } "
                                "QListWidget::item:selected { background: #22262D; border-left: 2px solid #F2A33A; }")
        self.list.itemSelectionChanged.connect(self.update_buttons)
        self.list.itemDoubleClicked.connect(lambda *_: self.on_review())
        lay.addWidget(self.list)

        btns = QHBoxLayout()
        self.review_btn = QPushButton("Review…")
        self.review_btn.setToolTip("Open this task's renders / playblasts in Muffin Review")
        self.review_btn.clicked.connect(self.on_review)
        self.approve_btn = QPushButton("Approve")
        self.approve_btn.setObjectName("Approve")
        self.approve_btn.clicked.connect(lambda: self.set_status("Done"))
        self.retake_btn = QPushButton("Retake…")
        self.retake_btn.setObjectName("Retake")
        self.retake_btn.clicked.connect(lambda: self.set_status("Retake"))
        self.folder_btn = QPushButton("Open Folder")
        self.folder_btn.clicked.connect(self.on_folder)
        read_all = QPushButton("Mark All Read")
        read_all.clicked.connect(self.mark_all_read)
        for b in (self.review_btn, self.approve_btn, self.retake_btn, self.folder_btn):
            btns.addWidget(b)
        btns.addStretch()
        btns.addWidget(read_all)
        lay.addLayout(btns)

        service.changed.connect(self.refresh)
        self.refresh()

    def refresh(self):
        sel = self.current_event()
        sel_id = sel["id"] if sel else None
        read = notif.read_ids(self.service.username)
        events = self.service.events()
        unread = sum(1 for e in events if e["id"] not in read)
        self.title.setText(f"Notifications  ({unread} unread)")
        if self.unread_only.isChecked():
            events = [e for e in events if e["id"] not in read]
        self.list.clear()
        if not events:
            it = QListWidgetItem("No notifications yet.")
            it.setFlags(Qt.NoItemFlags)
            self.list.addItem(it)
        today = datetime.now().date()
        last_group = None
        for e in events:
            try:
                group = "TODAY" if datetime.fromisoformat(e.get("time")).date() == today else "EARLIER"
            except (TypeError, ValueError):
                group = "EARLIER"
            if group != last_group:
                last_group = group
                h = QListWidgetItem(group)
                h.setFlags(Qt.NoItemFlags)
                h.setForeground(theme.qc("#8A909B"))
                f = h.font()
                f.setPixelSize(11)
                f.setBold(True)
                h.setFont(f)
                self.list.addItem(h)
            it = QListWidgetItem()
            it.setData(Qt.UserRole, e)
            row = NotificationRow(e, e["id"] not in read)
            row.setFixedWidth(max(300, self.list.viewport().width() - 12))
            row.adjustSize()
            it.setSizeHint(row.sizeHint())
            self.list.addItem(it)
            self.list.setItemWidget(it, row)
            if e["id"] == sel_id:
                it.setSelected(True)
        self.update_buttons()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if not hasattr(self, "_relayout"):
            self._relayout = QTimer(self)
            self._relayout.setSingleShot(True)
            self._relayout.timeout.connect(self.refresh)
        self._relayout.start(120)   # rows wrap to the new width

    def current_event(self):
        items = self.list.selectedItems() if hasattr(self, "list") else []
        return items[0].data(Qt.UserRole) if items else None

    def update_buttons(self):
        e = self.current_event()
        reviewer = notif.is_reviewer(self.service.role)
        pending = bool(e) and e.get("status") == notif.STATUS_WFA
        self.review_btn.setEnabled(bool(e))
        self.folder_btn.setEnabled(bool(e))
        self.approve_btn.setVisible(reviewer)
        self.retake_btn.setVisible(reviewer)
        self.approve_btn.setEnabled(reviewer and pending)
        self.retake_btn.setEnabled(reviewer and pending)
        if e and e["id"] not in notif.read_ids(self.service.username):
            notif.mark_read(self.service.username, [e["id"]])
            QTimer.singleShot(0, self.service.changed.emit)   # update bold + bell count

    def mark_all_read(self):
        notif.mark_read(self.service.username, [e["id"] for e in self.service.events()])
        self.service.changed.emit()

    def on_review(self):
        e = self.current_event()
        if not e:
            return
        _reg, task = _load_task(e)
        if not task:
            QMessageBox.warning(self, "Review", "That task no longer exists.")
            return
        if notif.is_reviewer(self.service.role) and task.get("status") == notif.STATUS_WFA:
            # reviewers land in the queue, positioned on this task
            open_review_queue([p for p, _ in self.service.project_list()], self.parent(),
                              on_status_changed=self._player_status_changed,
                              start=(e["project_path"], task["id"]))
        else:
            open_review(e["project_path"], task, self.parent(), on_status_changed=self._player_status_changed)

    def _player_status_changed(self, project_path):
        self.task_status_changed.emit(project_path)
        self.service.poll()

    def on_folder(self):
        e = self.current_event()
        if not e:
            return
        _reg, task = _load_task(e)
        folder = task.get("path") if task else e["project_path"]
        if folder and os.path.isdir(folder):
            os.startfile(folder) if os.name == "nt" else None

    def set_status(self, status):
        e = self.current_event()
        if not e:
            return
        reg, task = _load_task(e)
        if not task:
            QMessageBox.warning(self, "Review", "That task no longer exists.")
            return
        if task.get("status") != notif.STATUS_WFA:
            QMessageBox.information(self, "Review", f"This task is already '{task.get('status')}'.")
            self.refresh()
            return
        note = ""
        if status == "Retake":
            note, ok = QInputDialog.getMultiLineText(self, "Retake",
                                                     f"Notes for {task.get('assigned_to') or 'the artist'}:")
            if not ok:
                return
        # Goes through the review history so the decision + note are kept with the task.
        from core import reviews
        latest = reviews.latest_revision(e["project_path"], task["id"])
        reviews.comment(e["project_path"], task["id"], self.service.username, text=note,
                        status=status, rev=latest["rev"] if latest else None)
        self.task_status_changed.emit(e["project_path"])
        self.service.poll()   # records the artist's notification right away


def open_review(project_path, task, parent=None, on_status_changed=None):
    """Open the task in Muffin Review on its review history (latest revision first)."""
    from ui.review_player import open_task_review
    return open_task_review(project_path, task["id"], parent, on_status_changed=on_status_changed)


def open_review_queue(project_paths, parent=None, on_status_changed=None, start=None):
    """Supervisor queue of every task Waiting For Approval; `start` = (project_path, task_id)."""
    from ui.review_player import open_queue
    return open_queue(project_paths, parent, on_status_changed=on_status_changed, task=start)


class TrayNotifier:
    """System-tray icon that pops a toast for new notifications."""

    def __init__(self, window, on_click):
        self.tray = None
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        self.tray = QSystemTrayIcon(app_icon(), window)
        self.tray.setToolTip("MuffinPipeline")
        self.tray.messageClicked.connect(on_click)
        self.tray.activated.connect(lambda reason: on_click())
        self.tray.show()

    def show(self, events):
        if not self.tray or not events:
            return
        if len(events) == 1:
            title, body = "MuffinPipeline", notif.describe(events[0])
        else:
            title = f"MuffinPipeline — {len(events)} new notifications"
            body = "\n".join(notif.describe(e) for e in events[:4])
        self.tray.showMessage(title, body, QSystemTrayIcon.Information, 8000)
