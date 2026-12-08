"""Studio Status — the activity feed, who is working on what, and where the disk went.

    page = StudioStatusPage(hub, auth)      # hub: core.hub.HubManager, auth: core.auth.AuthManager
    shell.show_page(page); page.refresh()

Three sections, in the Graphite look (ui/theme.py):
  * Activity — core.activity.read_events() across the visible projects, filter chips by
    kind and a user filter, newest first.
  * Workload — core.activity.workload(): one row per artist, status counts as pills and
    their WIP / Retake tasks.
  * Disk usage — core.activity.disk_usage() per project, largest folders / entities first.
    Scanned on a background thread (polled by a QTimer) so the UI never blocks.

Visibility: admins see every project; anyone else only the projects whose id is in
auth.current_user["projects"].
"""

import os
import threading
from datetime import datetime

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QScrollArea, QFrame, QLabel,
                               QComboBox, QSizePolicy, QGridLayout)

from core import activity
from ui import theme

KIND_CHIPS = [   # chip label -> kinds it shows (None = all)
    ("All", None),
    ("Publish", {"publish"}),
    ("Review", {"submit", "comment"}),
    ("Status", {"status"}),
    ("Tasks", {"task_created", "task_deleted"}),
    ("Launch", {"launch"}),
    ("Delivery", {"delivery", "farm_submit", "edit_import"}),
]
KIND_TAG = {   # kind -> (short label, dark-look bg, fg)
    "publish": ("PUBLISH", "#15321F", "#7FE0A6"),
    "submit": ("SUBMIT", "#1E2B47", "#A9C2FF"),
    "comment": ("NOTE", "#26292F", "#B4B9C2"),
    "status": ("STATUS", "#3A2A12", "#FFC06B"),
    "task_created": ("TASK", "#2A3040", "#C9CDD4"),
    "task_deleted": ("TASK", "#3D1D16", "#FF9A80"),
    "launch": ("OPEN", "#123B36", "#6FE3D2"),
    "delivery": ("DELIVERY", "#3A2F5C", "#D6C8FF"),
    "farm_submit": ("FARM", "#3A2F5C", "#D6C8FF"),
    "edit_import": ("EDIT", "#3A2F5C", "#D6C8FF"),
}
FEED_PAGE = 60
STATUS_ORDER = ["Work In Progress", "Retake", "Waiting For Approval", "Todo", "Done", "Omit"]

_DISK_CACHE = {}   # project path -> disk_usage() result (kept while the app runs)


def relative_time(iso, now=None):
    try:
        t = datetime.fromisoformat(str(iso)[:19])
    except (TypeError, ValueError):
        return ""
    now = now or datetime.now()
    s = (now - t).total_seconds()
    if s < 60:
        return "just now"
    if s < 3600:
        return f"{int(s // 60)} min ago"
    if s < 86400 and t.date() == now.date():
        return f"{int(s // 3600)} h ago"
    days = (now.date() - t.date()).days
    if days == 1:
        return "yesterday"
    if days < 7:
        return f"{days} d ago"
    return t.strftime("%d %b %Y") if t.year != now.year else t.strftime("%d %b")


def _avatar(name, size=28):
    a = QLabel(theme.initials(name or "?"))
    a.setFixedSize(size, size)
    a.setAlignment(Qt.AlignCenter)
    bg, fg = theme.avatar_colors(name or "?")
    a.setStyleSheet(f"background: {bg}; color: {fg}; border-radius: {size // 2}px; "
                    f"font-size: {max(9, size // 3)}px; font-weight: 700;")
    return a


def _pill(text, bg, fg, size=10):
    p = QLabel(text)
    # Qt drops the rounding entirely if the radius is over half the height: keep it small
    p.setStyleSheet(f"background: {bg}; color: {fg}; border-radius: 7px; padding: 2px 8px; "
                    f"font-size: {size}px; font-weight: 700;")
    p.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
    return p


def _clear(layout):
    while layout.count():
        it = layout.takeAt(0)
        w = it.widget()
        if w is not None:
            w.setParent(None)
            w.deleteLater()
        elif it.layout() is not None:
            _clear(it.layout())


class _Bar(QWidget):
    """A thin horizontal bar: `frac` of the width filled."""

    def __init__(self, frac, color=theme.AMBER, parent=None):
        super().__init__(parent)
        self.frac = max(0.0, min(1.0, frac))
        self.color = color
        self.setFixedHeight(8)
        self.setMinimumWidth(60)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        r = self.rect()
        p.setBrush(theme.qc(theme.LINE_SOFT))
        p.drawRoundedRect(r, 4, 4)
        if self.frac > 0:
            w = max(4, int(r.width() * self.frac))
            p.setBrush(theme.qc(self.color))
            p.drawRoundedRect(0, 0, w, r.height(), 4, 4)
        p.end()


class StudioStatusPage(QWidget):
    """Activity feed, workload per artist and disk usage per project."""

    def __init__(self, hub, auth, parent=None):
        super().__init__(parent)
        self.hub = hub
        self.auth = auth
        self.kind_filter = "All"
        self.user_filter = ""
        self._events = []
        self._shown = FEED_PAGE
        self._scan = None          # {"thread", "cancel", "paths", "results", "current", "dirs", "done"}
        self._poll = QTimer(self)
        self._poll.setInterval(150)
        self._poll.timeout.connect(self._poll_scan)
        self._build()

    # ------------------------------------------------------------------ layout
    def _build(self):
        from ui.shell import icon
        root = QVBoxLayout(self)
        root.setContentsMargins(36, 28, 36, 20)
        root.setSpacing(18)

        header = QHBoxLayout()
        header.setSpacing(10)
        titles = QVBoxLayout()
        titles.setSpacing(4)
        self.meta_label = theme.label("", "subtitle")
        self.meta_label.setStyleSheet("font-size: 12px;")
        titles.addWidget(self.meta_label)
        titles.addWidget(theme.label("Studio Status", "title"))
        header.addLayout(titles, 1)
        self.project_combo = QComboBox()
        self.project_combo.setMinimumWidth(220)
        self.project_combo.currentIndexChanged.connect(self._on_project_changed)
        header.addWidget(self.project_combo, 0, Qt.AlignBottom)
        self.refresh_btn = theme.button("", "quiet")
        self.refresh_btn.setIcon(icon("refresh", theme.TEXT2, 15))
        self.refresh_btn.setToolTip("Reload activity and workload")
        self.refresh_btn.setFixedWidth(40)
        self.refresh_btn.clicked.connect(self.refresh)
        header.addWidget(self.refresh_btn, 0, Qt.AlignBottom)
        root.addLayout(header)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        body = QWidget()
        cols = QHBoxLayout(body)
        cols.setContentsMargins(0, 0, 6, 0)
        cols.setSpacing(22)
        left = QVBoxLayout()
        left.setSpacing(12)
        right = QVBoxLayout()
        right.setSpacing(12)
        cols.addLayout(left, 3)
        cols.addLayout(right, 2)

        # ---- activity
        left.addWidget(theme.label("ACTIVITY", "section"))
        chips = QHBoxLayout()
        chips.setSpacing(8)
        self.chips = {}
        for label, _ in KIND_CHIPS:
            c = theme.button(label, "chip")
            c.setChecked(label == "All")
            c.clicked.connect(lambda _=False, k=label: self._set_kind(k))
            self.chips[label] = c
            chips.addWidget(c)
        chips.addStretch()
        self.user_combo = QComboBox()
        self.user_combo.setMinimumWidth(150)
        self.user_combo.currentIndexChanged.connect(self._on_user_changed)
        chips.addWidget(self.user_combo)
        left.addLayout(chips)

        self.feed_panel = QFrame()
        self.feed_panel.setObjectName("Panel")
        self.feed_layout = QVBoxLayout(self.feed_panel)
        self.feed_layout.setContentsMargins(6, 6, 6, 6)
        self.feed_layout.setSpacing(0)
        left.addWidget(self.feed_panel)
        self.more_btn = theme.button("Show more", "quiet")
        self.more_btn.clicked.connect(self._show_more)
        left.addWidget(self.more_btn, 0, Qt.AlignLeft)
        left.addStretch(1)

        # ---- workload
        right.addWidget(theme.label("WORKLOAD", "section"))
        self.work_panel = QFrame()
        self.work_panel.setObjectName("Panel")
        self.work_layout = QVBoxLayout(self.work_panel)
        self.work_layout.setContentsMargins(6, 6, 6, 6)
        self.work_layout.setSpacing(0)
        right.addWidget(self.work_panel)

        # ---- disk
        right.addSpacing(10)
        disk_head = QHBoxLayout()
        disk_head.addWidget(theme.label("DISK USAGE", "section"))
        disk_head.addStretch()
        self.scan_label = theme.label("", "muted")
        self.scan_label.setStyleSheet("font-size: 12px;")
        disk_head.addWidget(self.scan_label)
        self.rescan_btn = theme.button("Rescan", "quiet")
        self.rescan_btn.setToolTip("Measure the project folders again")
        self.rescan_btn.clicked.connect(lambda: self.start_scan(force=True))
        disk_head.addWidget(self.rescan_btn)
        right.addLayout(disk_head)
        self.disk_box = QVBoxLayout()
        self.disk_box.setSpacing(12)
        right.addLayout(self.disk_box)
        right.addStretch(1)

        scroll.setWidget(body)
        root.addWidget(scroll)

    # ------------------------------------------------------------------ projects
    def visible_projects(self):
        projects = list(getattr(self.hub, "projects", None) or [])
        user = getattr(self.auth, "current_user", None) or {}
        if user.get("role") != "admin":
            allowed = set(user.get("projects") or [])
            projects = [p for p in projects if p.get("id") in allowed]
        return [p for p in projects if not p.get("hidden") and p.get("path")]

    def selected_projects(self):
        pid = self.project_combo.currentData()
        vis = self.visible_projects()
        return [p for p in vis if p.get("id") == pid] if pid else vis

    def _fill_projects(self):
        cur = self.project_combo.currentData()
        self.project_combo.blockSignals(True)
        self.project_combo.clear()
        vis = self.visible_projects()
        self.project_combo.addItem(f"All projects · {len(vis)}", None)
        for p in vis:
            self.project_combo.addItem(p.get("name", "?"), p.get("id"))
        i = self.project_combo.findData(cur) if cur else 0
        self.project_combo.setCurrentIndex(max(0, i))
        self.project_combo.blockSignals(False)

    def _on_project_changed(self, _i):
        self._shown = FEED_PAGE
        self._reload_data()
        self.start_scan()

    # ------------------------------------------------------------------ public
    def refresh(self):
        """Reload the project list, activity and workload; rescan disk for projects not
        measured yet (the Rescan button forces a fresh measure)."""
        try:
            self.hub.load_projects()
        except Exception:
            pass
        self._fill_projects()
        self._reload_data()
        self.start_scan()

    def _reload_data(self):
        projs = self.selected_projects()
        user = (getattr(self.auth, "current_user", None) or {})
        n = len(projs)
        crumb = projs[0].get("name", "") if n == 1 else f"{n} project{'s' if n != 1 else ''}"
        self.meta_label.setText(theme.project_crumb(crumb, "Signed in as " + user.get("username", "?")))
        self._events = activity.read_events(projs, limit=2000)
        users = sorted({e.get("user") for e in self._events if e.get("user")}, key=str.lower)
        self.user_combo.blockSignals(True)
        self.user_combo.clear()
        self.user_combo.addItem("Everyone", "")
        for u in users:
            self.user_combo.addItem(u, u)
        i = self.user_combo.findData(self.user_filter)
        if i < 0:
            self.user_filter = ""
            i = 0
        self.user_combo.setCurrentIndex(i)
        self.user_combo.blockSignals(False)
        self._render_feed()
        self._render_workload(activity.workload(projs))
        self._render_disk()

    # ------------------------------------------------------------------ activity
    def _set_kind(self, key):
        self.kind_filter = key
        self._shown = FEED_PAGE
        for k, c in self.chips.items():
            c.setChecked(k == key)
        self._render_feed()

    def _on_user_changed(self, _i):
        self.user_filter = self.user_combo.currentData() or ""
        self._shown = FEED_PAGE
        self._render_feed()

    def _show_more(self):
        self._shown += FEED_PAGE
        self._render_feed()

    def _filtered(self):
        kinds = dict(KIND_CHIPS).get(self.kind_filter)
        out = self._events
        if kinds:
            out = [e for e in out if e.get("kind") in kinds]
        if self.user_filter:
            out = [e for e in out if e.get("user") == self.user_filter]
        return out

    def _render_feed(self):
        _clear(self.feed_layout)
        evs = self._filtered()
        counts = {}
        for e in self._events:
            for label, kinds in KIND_CHIPS:
                if kinds is None or e.get("kind") in kinds:
                    counts[label] = counts.get(label, 0) + 1
        for label, c in self.chips.items():
            n = counts.get(label, 0)
            c.setText(f"{label} · {n}" if n else label)
        if not evs:
            empty = theme.label("No activity yet. Publishes, review submits and status changes show up here.",
                                "muted")
            empty.setWordWrap(True)
            empty.setContentsMargins(12, 14, 12, 14)
            self.feed_layout.addWidget(empty)
        now = datetime.now()
        shown = evs[:self._shown]
        for i, e in enumerate(shown):
            self.feed_layout.addWidget(self._event_row(e, now, last=i == len(shown) - 1))
        self.more_btn.setVisible(len(evs) > self._shown)
        self.more_btn.setText(f"Show more ({len(evs) - self._shown} older)")

    def _event_row(self, e, now, last=False):
        from html import escape
        row = QFrame()
        if not last:
            row.setStyleSheet(f"QFrame#FeedRow {{ border-bottom: 1px solid {theme.LINE_SOFT}; }}")
        row.setObjectName("FeedRow")
        lay = QHBoxLayout(row)
        lay.setContentsMargins(10, 9, 10, 9)
        lay.setSpacing(12)
        who = e.get("user") or "Someone"
        lay.addWidget(_avatar(who), 0, Qt.AlignTop)
        mid = QVBoxLayout()
        mid.setSpacing(2)
        desc = activity.describe(e)
        short = desc if len(desc) <= 110 else desc[:107].rstrip() + "…"
        text = QLabel()
        text.setTextFormat(Qt.RichText)
        # setText (not the constructor) so light mode translates the colours
        text.setText(f'<span style="color:{theme.TEXT}; font-weight:600;">{escape(who)}</span> '
                     f'<span style="color:{theme.TEXT2};">{escape(short)}</span>')
        text.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)   # long notes clip, never widen the page
        if short != desc:
            text.setToolTip(desc)
        mid.addWidget(text)
        bits = [e.get("project", "")]
        if e.get("category"):
            bits.append(e["category"])
        d = e.get("details") or {}
        if d.get("dcc"):
            bits.append(str(d["dcc"]))
        if e.get("host"):
            bits.append(e["host"])
        sub = theme.label("  ·  ".join(b for b in bits if b), "muted")
        sub.setStyleSheet("font-size: 11px;")
        mid.addWidget(sub)
        lay.addLayout(mid, 1)
        tag = KIND_TAG.get(e.get("kind"))
        right = QVBoxLayout()
        right.setSpacing(4)
        t = theme.label(relative_time(e.get("time"), now), "muted")
        t.setStyleSheet("font-size: 11px;")
        t.setToolTip(str(e.get("time", "")).replace("T", " "))
        t.setAlignment(Qt.AlignRight)
        right.addWidget(t, 0, Qt.AlignRight)
        if tag:
            right.addWidget(_pill(tag[0], tag[1], tag[2], 9), 0, Qt.AlignRight)
        lay.addLayout(right)
        lay.setAlignment(right, Qt.AlignTop)
        lay.setAlignment(mid, Qt.AlignTop)
        return row

    # ------------------------------------------------------------------ workload
    def _render_workload(self, people):
        _clear(self.work_layout)
        if not people:
            empty = theme.label("No tasks in the selected projects.", "muted")
            empty.setContentsMargins(12, 14, 12, 14)
            self.work_layout.addWidget(empty)
            return
        multi = len(self.selected_projects()) > 1
        for i, p in enumerate(people):
            row = QFrame()
            row.setObjectName("WorkRow")
            if i < len(people) - 1:
                row.setStyleSheet(f"QFrame#WorkRow {{ border-bottom: 1px solid {theme.LINE_SOFT}; }}")
            lay = QVBoxLayout(row)
            lay.setContentsMargins(10, 10, 10, 10)
            lay.setSpacing(8)
            top = QHBoxLayout()
            top.setSpacing(10)
            name = p["user"] or "Unassigned"
            top.addWidget(_avatar(name if p["user"] else "?"))
            nl = QLabel(name)
            nl.setStyleSheet("font-weight: 600;" + ("" if p["user"] else f" color: {theme.MUTED};"))
            top.addWidget(nl)
            tot = theme.label(f"{p['total']} task{'s' if p['total'] != 1 else ''}", "muted")
            tot.setStyleSheet("font-size: 11px;")
            top.addWidget(tot)
            top.addStretch()
            for st in STATUS_ORDER + sorted(set(p["counts"]) - set(STATUS_ORDER)):
                n = p["counts"].get(st)
                if not n:
                    continue
                bg, fg, short = theme.status_colors(st)
                pill = _pill(f"{short} {n}", bg, fg)
                pill.setToolTip(f"{n} × {st}")
                top.addWidget(pill)
            lay.addLayout(top)
            if p["active"]:
                grid = QGridLayout()
                grid.setContentsMargins(38, 0, 0, 0)
                grid.setHorizontalSpacing(10)
                grid.setVerticalSpacing(4)
                for r, a in enumerate(p["active"][:8]):
                    bg, fg, short = theme.status_colors(a["status"])
                    grid.addWidget(_pill(short, bg, fg, 9), r, 0, Qt.AlignLeft)
                    what = f"{a['entity']} · {a['task_type']}"
                    lbl = QLabel(what)
                    lbl.setStyleSheet("font-size: 12px;")
                    grid.addWidget(lbl, r, 1)
                    if multi:
                        pl = theme.label(a["project"], "muted")
                        pl.setStyleSheet("font-size: 11px;")
                        grid.addWidget(pl, r, 2, Qt.AlignRight)
                grid.setColumnStretch(1, 1)
                if len(p["active"]) > 8:
                    more = theme.label(f"+ {len(p['active']) - 8} more", "muted")
                    more.setStyleSheet("font-size: 11px;")
                    grid.addWidget(more, 8, 1)
                lay.addLayout(grid)
            self.work_layout.addWidget(row)

    # ------------------------------------------------------------------ disk
    def start_scan(self, force=False):
        """Measure the selected projects on a background thread. Already-measured
        projects come from the cache unless force=True."""
        projs = self.selected_projects()
        todo = [p["path"] for p in projs if force or p["path"] not in _DISK_CACHE]
        if self._scan is not None and not self._scan["done"]:
            if not force and set(todo) <= set(self._scan["paths"]):
                return   # already measuring these
            self._scan["cancel"].set()
        if not todo:
            self._scan = None
            self._render_disk()
            return
        state = {"cancel": threading.Event(), "paths": todo, "current": "", "dirs": 0,
                 "done": False, "results": {}}

        def run():
            for path in todo:
                if state["cancel"].is_set():
                    break
                state["current"] = path

                def prog(_p):
                    state["dirs"] += 1
                res = activity.disk_usage(path, cancel=state["cancel"], progress=prog)
                if not res.get("cancelled"):
                    state["results"][path] = res
            state["done"] = True

        state["thread"] = threading.Thread(target=run, name="studio-disk-scan", daemon=True)
        self._scan = state
        self.rescan_btn.setEnabled(False)
        state["thread"].start()
        self._poll.start()
        self._render_disk()

    def is_scanning(self):
        """True until the background scan has finished AND its results are on screen."""
        return self._scan is not None

    def _poll_scan(self):
        s = self._scan
        if s is None:
            self._poll.stop()
            return
        if s["results"]:
            _DISK_CACHE.update(s["results"])
            s["results"] = {}
            self._render_disk()
        if s["done"]:
            self._poll.stop()
            self._scan = None
            self.rescan_btn.setEnabled(True)
            self._render_disk()
            return
        self.scan_label.setText(f"Scanning {os.path.basename(s['current']) or '…'}…  "
                                f"{s['dirs']:,} folders")

    def _render_disk(self):
        _clear(self.disk_box)
        projs = self.selected_projects()
        scanning = self.is_scanning()
        if not scanning:
            sizes = [_DISK_CACHE[p["path"]]["size"] for p in projs if p["path"] in _DISK_CACHE]
            self.scan_label.setText(f"{activity.format_bytes(sum(sizes))} total" if sizes else "")
            self.rescan_btn.setEnabled(True)
        if not projs:
            self.disk_box.addWidget(theme.label("No projects to measure.", "muted"))
            return
        ordered = sorted(projs, key=lambda p: -(_DISK_CACHE.get(p["path"]) or {}).get("size", -1))
        biggest = max([(_DISK_CACHE.get(p["path"]) or {}).get("size", 0) for p in projs] + [1])
        for p in ordered:
            self.disk_box.addWidget(self._disk_card(p, _DISK_CACHE.get(p["path"]), biggest,
                                                    single=len(projs) == 1))

    def _disk_card(self, proj, res, biggest, single):
        card = QFrame()
        card.setObjectName("Panel")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(8)
        head = QHBoxLayout()
        head.addWidget(theme.label(proj.get("name", "?"), "cardtitle"))
        head.addStretch()
        if res is None:
            st = theme.label("scanning…" if self.is_scanning() else "not measured", "muted")
            st.setStyleSheet("font-size: 12px;")
            head.addWidget(st)
            lay.addLayout(head)
            return card
        size = theme.label(activity.format_bytes(res["size"]), "mono")
        head.addWidget(size)
        lay.addLayout(head)
        if not single:
            lay.addWidget(_Bar(res["size"] / biggest if biggest else 0, theme.AMBER))
        files = theme.label(f"{res.get('files', 0):,} files", "muted")
        files.setStyleSheet("font-size: 11px;")
        lay.addWidget(files)

        def rows(title, items, color, n):
            items = [i for i in items if i["size"] > 0][:n]
            if not items:
                return
            lay.addSpacing(4)
            lay.addWidget(theme.label(title, "section"))
            top = items[0]["size"] or 1
            grid = QGridLayout()
            grid.setHorizontalSpacing(10)
            grid.setVerticalSpacing(5)
            for r, it in enumerate(items):
                nm = QLabel(it["name"])
                nm.setStyleSheet("font-size: 12px;")
                nm.setToolTip(it.get("path", ""))
                nm.setMinimumWidth(150)
                grid.addWidget(nm, r, 0)
                grid.addWidget(_Bar(it["size"] / top, color), r, 1)
                sz = theme.label(activity.format_bytes(it["size"]), "mono")
                sz.setStyleSheet("font-size: 11px;")
                sz.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
                sz.setMinimumWidth(64)
                grid.addWidget(sz, r, 2)
            grid.setColumnStretch(1, 1)
            lay.addLayout(grid)

        rows("FOLDERS", res.get("children", []), theme.AMBER, 8 if single else 5)
        rows("LARGEST ASSETS & SHOTS", res.get("entities", []), theme.BLUE, 10 if single else 5)
        return card

    # ------------------------------------------------------------------ cleanup
    def closeEvent(self, e):
        self.stop_scan()
        super().closeEvent(e)

    def stop_scan(self):
        """Cancel a running disk scan (call before the page is thrown away)."""
        if self._scan is not None:
            self._scan["cancel"].set()
            self._scan = None
        self._poll.stop()
