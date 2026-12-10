"""Review playlists — several shots played back to back (Kitsu-style), so a sequence can be
checked for continuity: cuts, screen direction, lighting / colour jumps, timing.

A playlist (core/playlists.py) is an ordered list of tasks; each entry plays the task's
latest submitted version unless a version is pinned. The window plays them as ONE
timeline (segment bands on the scrubber), and the note box posts to the shot under the
playhead, into the same review history the review window uses.

Reuses the review player's decoders, caches, viewer and timeline (ui/review_player.py).
Always dark, like the review window.
"""

import bisect
import os
import threading

from datetime import datetime

from PySide6.QtCore import Qt, QTimer, QRectF, QPointF, QSize, QEvent
from PySide6.QtGui import QImage, QPainter, QColor, QKeySequence, QShortcut, QPixmap, QIcon, QFont
from PySide6.QtWidgets import (QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QLabel, QListWidget,
                               QListWidgetItem, QPushButton, QSplitter, QDoubleSpinBox, QCheckBox,
                               QComboBox, QPlainTextEdit, QMenu, QMessageBox, QInputDialog, QDialog,
                               QLineEdit, QDialogButtonBox, QAbstractItemView, QFrame, QColorDialog)

from core import playlists, reviews, review
from ui import theme
from ui import review_player as RP
from ui.shell import icon


def _user():
    return RP.SESSION.get("user", "")


def _role():
    return RP.SESSION.get("role", "")


def _me():
    return RP.SESSION.get("user") or "Unknown"


# =====================================================================================
class SegmentTimeline(RP.TimelineSlider):
    """The review timeline plus one band per shot (name inside), so you see where the cuts are."""

    def __init__(self):
        super().__init__()
        self.segments = []      # [(start, length, label)]
        self.setFixedHeight(42)

    def set_segments(self, segs):
        self.segments = segs
        self.update()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        f = QFont(theme.UI_FONT)
        f.setPixelSize(10)
        p.setFont(f)
        cur = self.value()
        for k, (start, length, label) in enumerate(self.segments):
            x0, x1 = self._x(start), self._x(start + length)
            active = start <= cur < start + length
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#2B2113" if active else ("#1F2227" if k % 2 == 0 else "#191B1F")))
            p.drawRoundedRect(QRectF(x0 + 1, 2, max(2.0, x1 - x0 - 2), 16), 3, 3)
            p.setPen(QColor("#FFC06B" if active else "#8A909B"))
            rect = QRectF(x0 + 5, 2, max(0.0, x1 - x0 - 10), 16)
            p.drawText(rect, Qt.AlignVCenter | Qt.AlignLeft,
                       p.fontMetrics().elidedText(label, Qt.ElideRight, int(rect.width())))
        y = 30
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(theme.LINE))
        p.drawRoundedRect(QRectF(6, y - 2, self.width() - 12, 4), 2, 2)
        x = self._x(cur)
        p.setBrush(QColor(theme.AMBER))
        p.drawRoundedRect(QRectF(6, y - 2, max(0.0, x - 6), 4), 2, 2)
        p.setBrush(QColor("#FF5A4A"))
        for m in self.markers:
            p.drawEllipse(QPointF(self._x(m), 23), 3.5, 3.5)
        p.setBrush(QColor("#FFFFFF"))
        p.drawRoundedRect(QRectF(x - 2, y - 8, 4, 16), 2, 2)
        p.end()


# =====================================================================================
class AddShotsDialog(QDialog):
    """Pick tasks that have at least one submitted version."""

    def __init__(self, project_path, exclude=(), parent=None):
        super().__init__(parent)
        self.setWindowTitle("Add shots to playlist")
        self.resize(560, 560)
        from core.registry import TaskRegistry
        lay = QVBoxLayout(self)
        lay.addWidget(theme.label("Tasks with a submitted version. Tick the ones to add — they are "
                                  "added in this order (category, then name).", "muted"))
        row = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Filter, e.g. SQ010 or Lighting")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        row.addWidget(self.search, 1)
        self.type_combo = QComboBox()
        row.addWidget(self.type_combo)
        lay.addLayout(row)
        self.list = QListWidget()
        lay.addWidget(self.list, 1)
        sel = QHBoxLayout()
        all_btn = theme.button("Tick all shown", "quiet")
        all_btn.clicked.connect(lambda: self._tick(True))
        none_btn = theme.button("Untick all", "quiet")
        none_btn.clicked.connect(lambda: self._tick(False))
        sel.addWidget(all_btn)
        sel.addWidget(none_btn)
        sel.addStretch()
        lay.addLayout(sel)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Add to playlist")
        bb.button(QDialogButtonBox.Ok).setProperty("variant", "primary")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

        tasks = TaskRegistry(project_path).tasks
        types = set()
        rows = []
        for t in tasks:
            if t.get("id") in exclude:
                continue
            latest = reviews.latest_revision(project_path, t["id"])
            if not latest:
                continue
            types.add(t.get("type", ""))
            rows.append((t.get("category", ""), t.get("name", ""), t, latest))
        rows.sort(key=lambda r: (r[0] != "Shots", r[0], r[1].lower(), r[2].get("type", "")))
        for _c, _n, t, latest in rows:
            it = QListWidgetItem(f"{t.get('name')}  ·  {t.get('type')}      {reviews.vlabel(latest['rev'])}  ·  "
                                 f"{t.get('status', '')}")
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Unchecked)
            it.setData(Qt.UserRole, t["id"])
            it.setData(Qt.UserRole + 1, t.get("type", ""))
            self.list.addItem(it)
        self.type_combo.addItem("All task types")
        self.type_combo.addItems(sorted(x for x in types if x))
        self.type_combo.currentTextChanged.connect(self._filter)
        if not rows:
            it = QListWidgetItem("No tasks with a submitted version" + (" left to add." if exclude else "."))
            it.setFlags(Qt.NoItemFlags)
            self.list.addItem(it)

    def _filter(self, *_):
        words = self.search.text().lower().split()
        typ = self.type_combo.currentText()
        for i in range(self.list.count()):
            it = self.list.item(i)
            if it.data(Qt.UserRole) is None:
                continue
            ok = all(w in it.text().lower() for w in words) and (
                typ == "All task types" or it.data(Qt.UserRole + 1) == typ)
            it.setHidden(not ok)

    def _tick(self, on):
        for i in range(self.list.count()):
            it = self.list.item(i)
            if it.data(Qt.UserRole) is not None and not it.isHidden():
                it.setCheckState(Qt.Checked if on else Qt.Unchecked)

    def task_ids(self):
        return [self.list.item(i).data(Qt.UserRole) for i in range(self.list.count())
                if self.list.item(i).data(Qt.UserRole) is not None
                and self.list.item(i).checkState() == Qt.Checked]


# =====================================================================================
class ResolveDialog(QDialog):
    """Timeline name and which Resolve project to put it in."""

    def __init__(self, playlist_name, project_name, n, parent=None):
        super().__init__(parent)
        from datetime import date
        from PySide6.QtWidgets import QRadioButton, QFormLayout
        self.setWindowTitle("Send to DaVinci Resolve")
        self.setMinimumWidth(460)
        lay = QVBoxLayout(self)
        lay.addWidget(theme.label(f"Builds a timeline from the {n} shot{'s' if n != 1 else ''} of this playlist, in "
                                  f"this order, with the versions shown here. Resolve must be running.", "muted"))
        form = QFormLayout()
        self.tl_edit = QLineEdit(f"{playlist_name} {date.today().strftime('%Y%m%d')}")
        form.addRow("Timeline:", self.tl_edit)
        lay.addLayout(form)
        self.use_current = QRadioButton("Put it in the project open in Resolve")
        self.use_named = QRadioButton("Put it in this Resolve project (created if needed):")
        self.use_current.setChecked(True)
        self.proj_edit = QLineEdit(f"MuffinPipeline - {project_name}" if project_name else "MuffinPipeline")
        self.proj_edit.setEnabled(False)
        self.use_named.toggled.connect(self.proj_edit.setEnabled)
        for w in (self.use_current, self.use_named, self.proj_edit):
            lay.addWidget(w)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Send to Resolve")
        bb.button(QDialogButtonBox.Ok).setProperty("variant", "primary")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def timeline_name(self):
        return self.tl_edit.text().strip() or "MuffinPipeline"

    def project_name(self):
        return self.proj_edit.text().strip() if self.use_named.isChecked() else None


# =====================================================================================
class Segment:
    def __init__(self, entry, task, rev_entry, src, start):
        self.entry, self.task, self.rev_entry, self.src, self.start = entry, task, rev_entry, src, start

    @property
    def length(self):
        return self.src.length if self.src else 0

    @property
    def label(self):
        return f"{self.task.get('name', '?')} · {self.task.get('type', '')}"

    @property
    def rev(self):
        return self.rev_entry["rev"] if self.rev_entry else None

    @property
    def media(self):
        return RP._media_name(self.src.item) if self.src else ""

    def key(self, local):
        """Same drawing key as the review window, so drawings are shared between them."""
        return reviews.ann_key(self.rev, self.media, self.src.frame_number(local))


class PlaylistWindow(QMainWindow):
    def __init__(self, *args, **kwargs):
        with theme.dark_scope():
            self._init(*args, **kwargs)

    def _init(self, project, parent=None, playlist_id=None):
        super().__init__(parent)
        self.setProperty("muffinDark", True)
        if theme.MODE == "light":
            self.setStyleSheet(theme.stylesheet(dark=True))
            self.setPalette(theme.dark_palette(self.palette()))
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.project = project
        self.project_path = os.path.normpath(project["path"])
        self.setWindowTitle(f"Muffin Review — Playlists — {project.get('name', '')}")
        self.resize(1560, 900)
        self.cache = RP.FrameCache()
        self.dcache = RP.FrameCache(RP.DISPLAY_CACHE_BYTES, RP._img_size)
        self.prefetch = RP.Prefetcher(self.cache, self.dcache)
        self.prefetch.start()
        self.playlist = None          # the playlist dict being shown
        self.drawings = {}            # task_id -> {ann_key: {user: {"strokes", "posted"}}}
        self.segments = []
        self.starts = []
        self.g = 0                    # global frame across the playlist
        self._seg_shown = None
        self._thumb_token = None
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.PreciseTimer)
        self.timer.timeout.connect(self._tick)
        self._build_ui()
        self._shortcuts()
        self.reload_playlists(select=playlist_id)

    # ------------------------------------------------------------------ UI
    def _build_ui(self):
        root = QWidget()
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        top = QFrame()
        top.setStyleSheet(f"QFrame {{ background: {theme.SIDEBAR}; border-bottom: 1px solid {theme.LINE_SOFT}; }}")
        tl = QHBoxLayout(top)
        tl.setContentsMargins(18, 10, 18, 10)
        tl.setSpacing(8)
        crumb = QVBoxLayout()
        crumb.setSpacing(0)
        c = QLabel(f"{self.project.get('name', '')}  ·  PLAYLISTS")
        c.setStyleSheet(f"color: {theme.MUTED}; font-size: 11px; font-weight: 600;")
        crumb.addWidget(c)
        self.pl_combo = QComboBox()
        self.pl_combo.setMinimumWidth(280)
        self.pl_combo.setStyleSheet("QComboBox { font-size: 15px; font-weight: 700; }")
        self.pl_combo.currentIndexChanged.connect(self._on_pick_playlist)
        crumb.addWidget(self.pl_combo)
        tl.addLayout(crumb)
        for text, slot, var in (("New", self.new_playlist, "primary"), ("Rename", self.rename_playlist, "quiet"),
                                ("Delete", self.delete_playlist, "quiet")):
            b = theme.button(text, var)
            b.clicked.connect(slot)
            tl.addWidget(b, 0, Qt.AlignBottom)
            setattr(self, f"{text.lower()}_btn", b)
        tl.addStretch()
        self.summary = QLabel("")
        self.summary.setStyleSheet(f"color: {theme.TEXT2};")
        tl.addWidget(self.summary)
        self.resolve_btn = theme.button("Send to Resolve", "secondary")
        self.resolve_btn.setToolTip("Build a DaVinci Resolve timeline from this playlist, in this order, with the "
                                    "versions shown here: for the final edit / delivery")
        self.resolve_btn.clicked.connect(self.send_to_resolve)
        tl.addWidget(self.resolve_btn, 0, Qt.AlignBottom)
        outer.addWidget(top)

        split = QSplitter(Qt.Horizontal)
        split.setHandleWidth(1)
        outer.addWidget(split, 1)

        # ---- left: the shots, in play order (drag to reorder)
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(12, 12, 12, 12)
        ll.addWidget(theme.label("SHOTS IN PLAY ORDER", "section"))
        self.shot_list = QListWidget()
        self.shot_list.setIconSize(QSize(96, 54))
        self.shot_list.setDragDropMode(QAbstractItemView.InternalMove)
        self.shot_list.setDefaultDropAction(Qt.MoveAction)
        self.shot_list.model().rowsMoved.connect(lambda *_: QTimer.singleShot(0, self._on_reordered))
        self.shot_list.itemDoubleClicked.connect(lambda it: self.goto_segment(self.shot_list.row(it)))
        self.shot_list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.shot_list.customContextMenuRequested.connect(self._shot_menu)
        ll.addWidget(self.shot_list, 1)
        hint = theme.label("Drag to reorder · double-click to jump · right-click for version / remove.", "muted")
        hint.setWordWrap(True)
        hint.setStyleSheet("font-size: 11px;")
        ll.addWidget(hint)
        self.add_btn = theme.button("+  Add shots…", "secondary")
        self.add_btn.clicked.connect(self.add_shots)
        ll.addWidget(self.add_btn)
        left.setMinimumWidth(270)
        split.addWidget(left)

        # ---- centre: viewer + one timeline for the whole playlist
        mid = QWidget()
        ml = QVBoxLayout(mid)
        ml.setContentsMargins(0, 0, 0, 8)
        ml.setSpacing(6)
        self.viewer = RP.Viewer()
        self.viewer.setStyleSheet("background: #0B0C0E;")
        self.viewer.strokes_changed.connect(self._store_strokes)
        ml.addWidget(self.viewer, 1)
        self.draw_bar = QFrame(self.viewer)
        self.draw_bar.setObjectName("DrawBar")
        self.draw_bar.setStyleSheet(
            f"QFrame#DrawBar {{ background: {theme.PANEL}; border: 1px solid {theme.LINE}; border-radius: 10px; }}"
            "QFrame#DrawBar QPushButton { min-height: 30px; border: none; background: transparent; padding: 0 8px; }"
            f"QFrame#DrawBar QPushButton:hover {{ background: {theme.RAISED}; }}"
            f"QFrame#DrawBar QPushButton:checked {{ background: {theme.AMBER_SOFT_BG}; color: {theme.AMBER_SOFT_FG}; }}")
        db = QHBoxLayout(self.draw_bar)
        db.setContentsMargins(4, 4, 4, 4)
        db.setSpacing(2)
        self.draw_btn = QPushButton("✎ Draw")
        self.draw_btn.setCheckable(True)
        self.draw_btn.setToolTip("Draw on this frame — attached to your next note on this shot (D)")
        self.draw_btn.clicked.connect(self._toggle_draw)
        db.addWidget(self.draw_btn)
        self._swatches = []
        for col in ("#FF5A4A", "#F2D33A", "#4AD7FF"):
            sw = QPushButton()
            sw.setFixedSize(30, 30)
            sw.setToolTip("Pen colour")
            sw.clicked.connect(lambda _=False, c=col: self._set_pen(c))
            self._swatches.append((sw, col))
            db.addWidget(sw)
        more = QPushButton("…")
        more.setToolTip("Other pen colour")
        more.clicked.connect(self._pick_color)
        db.addWidget(more)
        sep = QFrame()
        sep.setFixedSize(1, 20)
        sep.setStyleSheet(f"background: {theme.LINE};")
        db.addWidget(sep)
        clear = QPushButton("Clear frame")
        clear.setToolTip("Clear your drawing on this frame")
        clear.clicked.connect(self._clear_strokes)
        db.addWidget(clear)
        self._set_pen("#FF5A4A")
        self.viewer.installEventFilter(self)
        self.slider = SegmentTimeline()
        self.slider.valueChanged.connect(self._on_slider)
        sl = QHBoxLayout()
        sl.setContentsMargins(14, 0, 14, 0)
        sl.addWidget(self.slider)
        ml.addLayout(sl)
        tr = QHBoxLayout()
        tr.setContentsMargins(14, 0, 14, 0)
        tr.setSpacing(6)

        def tb(ic, tip, slot, w=36):
            b = QPushButton()
            b.setIcon(icon(ic, theme.TEXT2, 16))
            b.setToolTip(tip)
            b.setFixedWidth(w)
            b.clicked.connect(slot)
            tr.addWidget(b)
            return b
        tb("back", "Previous shot  (Up)", lambda: self.jump_shot(-1))
        tb("step_back", "Previous frame  (Left)", lambda: self.step(-1))
        self._play_icons = (icon("play", theme.AMBER_INK, 16), icon("pause", theme.AMBER_INK, 16))
        self.play_btn = QPushButton()
        self.play_btn.setProperty("variant", "primary")
        self.play_btn.setIcon(self._play_icons[0])
        self.play_btn.setFixedWidth(44)
        self.play_btn.setToolTip("Play / pause  (Space)")
        self.play_btn.clicked.connect(self.toggle_play)
        tr.addWidget(self.play_btn)
        tb("step_fwd", "Next frame  (Right)", lambda: self.step(1))
        tb("forward", "Next shot  (Down)", lambda: self.jump_shot(1))
        self.frame_lbl = QLabel("")
        self.frame_lbl.setMinimumWidth(260)
        self.frame_lbl.setStyleSheet(f"color: {theme.TEXT}; padding-left: 8px;")
        tr.addWidget(self.frame_lbl)
        tr.addStretch()
        self.fps_spin = QDoubleSpinBox()
        self.fps_spin.setRange(1, 120)
        self.fps_spin.setDecimals(2)
        self.fps_spin.setSuffix(" fps")
        self.fps_spin.setValue(float(self.project.get("fps") or 24))
        self.fps_spin.setFixedWidth(100)
        self.fps_spin.valueChanged.connect(lambda *_: self.timer.isActive() and self.timer.start(self._interval()))
        tr.addWidget(self.fps_spin)
        self.loop_chk = QCheckBox("Loop")
        self.loop_chk.setChecked(True)
        tr.addWidget(self.loop_chk)
        self.exp_spin = QDoubleSpinBox()
        self.exp_spin.setRange(-10, 10)
        self.exp_spin.setSingleStep(0.5)
        self.exp_spin.setPrefix("EV ")
        self.exp_spin.setFixedWidth(92)
        self.exp_spin.valueChanged.connect(lambda *_: self.refresh())
        tr.addWidget(self.exp_spin)
        fit = theme.button("Fit", "quiet")
        fit.clicked.connect(self.viewer.fit)
        tr.addWidget(fit)
        ml.addLayout(tr)
        split.addWidget(mid)

        # ---- right: the shot under the playhead + a note for it
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(14, 14, 14, 14)
        rl.setSpacing(8)
        rl.addWidget(theme.label("NOW PLAYING", "section"))
        self.shot_title = QLabel("—")
        self.shot_title.setStyleSheet("font-size: 18px; font-weight: 700;")
        self.shot_title.setWordWrap(True)
        rl.addWidget(self.shot_title)
        self.shot_meta = QLabel("")
        self.shot_meta.setTextFormat(Qt.RichText)
        self.shot_meta.setWordWrap(True)
        rl.addWidget(self.shot_meta)
        pick = QVBoxLayout()   # stacked: department labels like "Lighting  v004 · WFA" need the width
        pick.setSpacing(6)
        dcol = QVBoxLayout()
        dcol.setSpacing(2)
        dcol.addWidget(theme.label("DEPARTMENT", "section"))
        self.dept_combo = QComboBox()
        self.dept_combo.setToolTip("Which department's work to play for this shot (Lighting, CFX, FX, Comp …)")
        self.dept_combo.activated.connect(self._on_dept)
        dcol.addWidget(self.dept_combo)
        pick.addLayout(dcol, 3)
        vcol = QVBoxLayout()
        vcol.setSpacing(2)
        vcol.addWidget(theme.label("VERSION", "section"))
        self.ver_combo = QComboBox()
        self.ver_combo.setToolTip("Play the latest version (follows new submissions) or pin one")
        self.ver_combo.activated.connect(self._on_version)
        vcol.addWidget(self.ver_combo)
        pick.addLayout(vcol, 2)
        rl.addLayout(pick)
        self.open_btn = theme.button("Open in Review (history, drawing)", "quiet")
        self.open_btn.clicked.connect(self.open_in_review)
        rl.addWidget(self.open_btn)
        rl.addSpacing(10)
        self.note_lbl = theme.label("Note on this shot", "muted")
        rl.addWidget(self.note_lbl)
        self.note_edit = QPlainTextEdit()
        self.note_edit.setPlaceholderText("Write a note for the shot under the playhead…")
        rl.addWidget(self.note_edit, 1)
        self.status_combo = QComboBox()
        rl.addWidget(self.status_combo)
        self.post_btn = theme.button("Post note", "primary")
        self.post_btn.clicked.connect(self.post_note)
        rl.addWidget(self.post_btn)
        right.setMinimumWidth(300)
        split.addWidget(right)
        split.setSizes([300, 960, 320])
        split.setStretchFactor(1, 1)

    def _shortcuts(self):
        for key, fn in ((Qt.Key_Space, self.toggle_play), (Qt.Key_Left, lambda: self.step(-1)),
                        (Qt.Key_Right, lambda: self.step(1)), (Qt.Key_Up, lambda: self.jump_shot(-1)),
                        (Qt.Key_Down, lambda: self.jump_shot(1)), (Qt.Key_Home, lambda: self.goto(0)),
                        (Qt.Key_F, self.viewer.fit), (Qt.Key_D, lambda: self.draw_btn.click())):
            s = QShortcut(QKeySequence(key), self)
            s.setContext(Qt.WindowShortcut)
            s.activated.connect(fn)

    # ------------------------------------------------------------------ playlists
    def reload_playlists(self, select=None):
        pls = playlists.load(self.project_path)
        cur = select or (self.playlist or {}).get("id")
        self.pl_combo.blockSignals(True)
        self.pl_combo.clear()
        for pl in pls:
            self.pl_combo.addItem(f"{pl.get('name')}   ({len(pl.get('entries') or [])})", pl["id"])
        if not pls:
            self.pl_combo.addItem("No playlists yet — click New", None)
        idx = max(0, self.pl_combo.findData(cur)) if cur else 0
        self.pl_combo.setCurrentIndex(idx)
        self.pl_combo.blockSignals(False)
        has = bool(pls)
        for b in (self.rename_btn, self.delete_btn, self.add_btn):
            b.setEnabled(has)
        self._on_pick_playlist()

    def _on_pick_playlist(self, *_):
        pid = self.pl_combo.currentData()
        self.playlist = playlists.get(self.project_path, pid) if pid else None
        self.build(keep_position=False)

    def new_playlist(self):
        name, ok = QInputDialog.getText(self, "New playlist", "Playlist name (e.g. SQ010 dailies, client review):")
        if not ok or not name.strip():
            return
        pl = playlists.create(self.project_path, name, author=_user())
        self.reload_playlists(select=pl["id"])
        self.add_shots()

    def rename_playlist(self):
        if not self.playlist:
            return
        name, ok = QInputDialog.getText(self, "Rename playlist", "Name:", text=self.playlist.get("name", ""))
        if ok and name.strip():
            playlists.update(self.project_path, self.playlist["id"], name=name.strip())
            self.reload_playlists()

    def delete_playlist(self):
        if not self.playlist:
            return
        if QMessageBox.question(self, "Delete playlist",
                                f"Delete the playlist '{self.playlist.get('name')}'?\n"
                                f"Only the list goes — versions and notes stay.") != QMessageBox.Yes:
            return
        playlists.delete(self.project_path, self.playlist["id"])
        self.playlist = None
        self.reload_playlists()

    def _save_entries(self):
        if self.playlist:
            playlists.set_entries(self.project_path, self.playlist["id"], self.playlist["entries"])
            i = self.pl_combo.currentIndex()
            self.pl_combo.setItemText(i, f"{self.playlist.get('name')}   ({len(self.playlist['entries'])})")

    def add_shots(self):
        if not self.playlist:
            return
        have = {e["task_id"] for e in self.playlist.get("entries") or []}
        dlg = AddShotsDialog(self.project_path, exclude=have, parent=self)
        if dlg.exec() != QDialog.Accepted:
            return
        ids = dlg.task_ids()
        if not ids:
            return
        self.playlist.setdefault("entries", []).extend({"task_id": t, "rev": None} for t in ids)
        self._save_entries()
        self.build(keep_position=True)

    def _on_reordered(self):
        if not self.playlist:
            return
        order = [self.shot_list.item(i).data(Qt.UserRole) for i in range(self.shot_list.count())]
        by_id = {e["task_id"]: e for e in self.playlist["entries"]}
        self.playlist["entries"] = [by_id[t] for t in order if t in by_id] + \
            [e for e in self.playlist["entries"] if e["task_id"] not in order]
        self._save_entries()
        self.build(keep_position=True)

    def _shot_menu(self, pos):
        it = self.shot_list.itemAt(pos)
        if not it or not self.playlist:
            return
        tid = it.data(Qt.UserRole)
        entry = next((e for e in self.playlist["entries"] if e["task_id"] == tid), None)
        if entry is None:
            return
        m = QMenu(self)
        vm = m.addMenu("Version")
        a = vm.addAction("Always the latest")
        a.setCheckable(True)
        a.setChecked(entry.get("rev") is None)
        a.triggered.connect(lambda: self._pin(entry, None))
        for r in reviews.revisions(self.project_path, tid):
            a = vm.addAction(f"{reviews.vlabel(r['rev'])}  ·  {r.get('author', '')}  ·  {RP._when(r.get('time'))}")
            a.setCheckable(True)
            a.setChecked(entry.get("rev") == r["rev"])
            a.triggered.connect(lambda _=False, rv=r["rev"]: self._pin(entry, rv))
        m.addAction("Jump here", lambda: self.goto_segment(self.shot_list.row(it)))
        m.addAction("Open in Review", lambda: self._open_review(tid))
        m.addSeparator()
        m.addAction("Remove from playlist", lambda: self._remove(entry))
        m.exec(self.shot_list.mapToGlobal(pos))

    def _pin(self, entry, rev):
        entry["rev"] = rev
        self._save_entries()
        self.build(keep_position=True)

    def _remove(self, entry):
        self.playlist["entries"] = [e for e in self.playlist["entries"] if e is not entry]
        self._save_entries()
        self.build(keep_position=True)

    # ------------------------------------------------------------------ building the timeline
    def _close_sources(self):
        self._thumb_token = None
        self.prefetch.request([])
        for s in self.segments:
            if s.src:
                s.src.close()
        self.segments, self.starts = [], []
        self.cache.clear()
        self.dcache.clear()

    def build(self, keep_position=True):
        """(Re)build the segments from the playlist entries."""
        keep_row, keep_local = None, 0
        if keep_position and self.segments:
            seg = self._seg_at(self.g)
            if seg:
                keep_row, keep_local = self.segments.index(seg), self.g - seg.start
                keep_entry = seg.entry
        self.pause()
        self._close_sources()
        self.shot_list.blockSignals(True)
        self.shot_list.clear()
        start = 0
        missing = []
        for entry in (self.playlist or {}).get("entries") or []:
            task = reviews.load_task(self.project_path, entry["task_id"])
            if not task:
                continue
            revs = reviews.revisions(self.project_path, entry["task_id"])
            rev = next((r for r in revs if r["rev"] == entry.get("rev")), None) if entry.get("rev") else \
                (revs[0] if revs else None)
            src = None
            for m in (rev or {}).get("media", []):
                if os.path.exists(m.get("path", "")):
                    try:
                        src = RP.Source(m)
                        break
                    except Exception as e:
                        print(f"Muffin Review: can't open {m.get('path')}: {e}")
            seg = Segment(entry, task, rev, src, start)
            if src is None or src.length < 1:
                missing.append(task.get("name", "?"))
                seg.src = None
            self.segments.append(seg)
            self.starts.append(start)
            start += seg.length
            self._add_row(seg)
            if task.get("id") not in self.drawings:
                self._load_drawings(task["id"])
        self.shot_list.blockSignals(False)
        total = start
        self.slider.blockSignals(True)
        self.slider.setRange(0, max(0, total - 1))
        self.slider.blockSignals(False)
        self.slider.set_segments([(s.start, s.length, s.task.get("name", "?")) for s in self.segments if s.length])
        n = len(self.segments)
        secs = total / max(1.0, self.fps_spin.value())
        self.summary.setText(f"{n} shot{'s' if n != 1 else ''}  ·  {total} frames  ·  {int(secs // 60)}:{int(secs % 60):02d}"
                             + (f"   ·   no playable version: {', '.join(missing)}" if missing else ""))
        self._seg_shown = None
        g = 0
        if keep_row is not None:
            # same entry object if it still exists (reorder), else the same row
            seg = next((s for s in self.segments if s.entry is keep_entry and s.length), None) or \
                (self.segments[keep_row] if keep_row < len(self.segments) and self.segments[keep_row].length else None)
            if seg:
                g = seg.start + min(keep_local, seg.length - 1)
        self._update_markers()
        self.goto(g)
        self._make_thumbnails()

    def _add_row(self, seg):
        t = seg.task
        st = t.get("status", "")
        ver = reviews.vlabel(seg.rev_entry["rev"]) if seg.rev_entry else "no version"
        pin = "" if seg.entry.get("rev") is None else "  (pinned)"
        it = QListWidgetItem(f"{t.get('name', '?')}  ·  {t.get('type', '')}\n{ver}{pin}  ·  "
                             f"{t.get('assigned_to') or '-'}  ·  {theme.status_colors(st)[2]}")
        it.setData(Qt.UserRole, t.get("id"))
        it.setToolTip(f"{t.get('name')} · {t.get('type')} — {st}\n{seg.length} frames")
        pm = QPixmap(96, 54)
        pm.fill(QColor(theme.tone_for(t.get("name"))))
        it.setIcon(QIcon(pm))
        if seg.src is None:
            it.setForeground(QColor(theme.MUTED))
        self.shot_list.addItem(it)

    def _make_thumbnails(self):
        segs = [(i, s.src) for i, s in enumerate(self.segments) if s.src]
        token = object()
        self._thumb_token = token
        done, state = [], {"finished": False}

        def work():
            try:
                for i, src in segs:
                    if self._thumb_token is not token:
                        return
                    try:
                        arr, fl = src.decode(src.length // 2)
                        img = RP.to_display(arr, fl, 0.0, "RGB", True)
                        if not img.isNull():
                            done.append((i, img.scaled(96, 54, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)))
                    except Exception:
                        pass
            finally:
                state["finished"] = True

        def apply():
            if self._thumb_token is not token:
                return
            try:
                while done:
                    i, img = done.pop(0)
                    if i < self.shot_list.count():
                        self.shot_list.item(i).setIcon(QIcon(QPixmap.fromImage(
                            img.copy((img.width() - 96) // 2, (img.height() - 54) // 2, 96, 54))))
            except RuntimeError:
                return
            if not state["finished"] or done:
                QTimer.singleShot(150, apply)
        threading.Thread(target=work, daemon=True).start()
        QTimer.singleShot(150, apply)

    # ------------------------------------------------------------------ playback
    def _total(self):
        return self.segments[-1].start + self.segments[-1].length if self.segments else 0

    def _seg_at(self, g):
        if not self.segments:
            return None
        k = bisect.bisect_right(self.starts, g) - 1
        k = max(0, min(k, len(self.segments) - 1))
        # skip empty segments (no playable version) forward
        while k < len(self.segments) - 1 and self.segments[k].length == 0:
            k += 1
        seg = self.segments[k]
        return seg if seg.length else None

    def _view(self):
        return (self.exp_spin.value(), "RGB", True)

    def _display(self, src, i, view):
        key = (id(src), i, view)
        img = self.dcache.get(key)
        if img is None:
            raw = self.cache.get((id(src), i))
            if raw is None:
                raw = src.decode(i)
                self.cache.put((id(src), i), raw)
            img = RP.to_display(raw[0], raw[1], *view)
            self.dcache.put(key, img)
        return img

    def refresh(self):
        seg = self._seg_at(self.g)
        if seg is None:
            self.viewer.set_images(QImage())
            self.frame_lbl.setText("Empty playlist — add shots on the left." if not self.segments else "")
            self._show_segment(None)
            return
        local = max(0, min(self.g - seg.start, seg.length - 1))
        view = self._view()
        mine, others, drawers = self._strokes_for(seg, local)
        self.viewer.strokes = mine
        self.viewer.posted_strokes = others
        self.viewer.set_images(self._display(seg.src, local, view))
        hud = [f"{seg.task.get('name')} · {seg.task.get('type')}   "
               f"{reviews.vlabel(seg.rev_entry['rev']) if seg.rev_entry else ''}"]
        if mine:
            hud.append("✎ your drawing" + (" (goes with your next note)" if self._is_unposted(seg, local) else ""))
        if drawers:
            hud.append("✎ drawn by " + ", ".join(drawers))
        self.viewer.set_hud("\n".join(hud))
        self.frame_lbl.setText(f"<b>{RP._esc(seg.task.get('name'))}</b>&nbsp;&nbsp;"
                               f"<span style='color:{theme.AMBER}'>{seg.src.frame_number(local)}</span>"
                               f"<span style='color:{theme.MUTED}'>&nbsp;&nbsp;·&nbsp;&nbsp;{self.g + 1} / {self._total()}</span>")
        self._show_segment(seg)
        self._prefetch_ahead(view)

    def _prefetch_ahead(self, view):
        jobs, total = [], self._total()
        for k in range(1, RP.PREFETCH + 1):
            g = self.g + k
            if g >= total:
                if not self.loop_chk.isChecked():
                    break
                g %= total
            seg = self._seg_at(g)
            if seg is None or not seg.src.threaded:
                continue
            i = g - seg.start
            if 0 <= i < seg.length and (id(seg.src), i, view) not in self.dcache:
                jobs.append((seg.src, i, view))
        self.prefetch.request(jobs)

    def _show_segment(self, seg):
        if seg is self._seg_shown:
            return
        self._seg_shown = seg
        row = self.segments.index(seg) if seg in self.segments else -1
        self.shot_list.blockSignals(True)
        self.shot_list.setCurrentRow(row)
        self.shot_list.blockSignals(False)
        self.slider.update()
        if seg is None:
            self.shot_title.setText("—")
            self.shot_meta.setText("")
            for w in (self.note_edit, self.post_btn, self.status_combo, self.open_btn, self.dept_combo,
                      self.ver_combo, self.draw_btn):
                w.setEnabled(False)
            return
        self._fill_pickers(seg)
        t = seg.task
        st = t.get("status", "")
        bg, fg, _short = theme.status_colors(st)
        ver = reviews.vlabel(seg.rev_entry["rev"]) if seg.rev_entry else "-"
        self.shot_title.setText(f"{t.get('name')}  ·  {t.get('type')}")
        note = (seg.rev_entry or {}).get("note", "")
        self.shot_meta.setText(
            f"<span style='color:{theme.AMBER}; font-weight:700'>{ver}</span>"
            f"&nbsp;&nbsp;<span style='background:{bg}; color:{fg}'>&nbsp;{RP._esc(st)}&nbsp;</span><br>"
            f"<span style='color:{theme.TEXT2}'>Artist <b>{RP._esc(t.get('assigned_to') or '-')}</b>"
            f"&nbsp;·&nbsp;submitted by {RP._esc((seg.rev_entry or {}).get('author', '-'))}"
            f"&nbsp;·&nbsp;{RP._when((seg.rev_entry or {}).get('time'))}</span>"
            + (f"<br><span style='color:{theme.MUTED}'>“{RP._esc(note)}”</span>" if note else ""))
        from core.constants import can_comment, can_review
        allowed = can_comment(_role(), _user(), t)
        for w in (self.note_edit, self.post_btn, self.status_combo, self.draw_btn):
            w.setEnabled(allowed)
        if not allowed and self.draw_btn.isChecked():
            self.draw_btn.click()
        self.open_btn.setEnabled(True)
        self.note_lbl.setText(f"Note on {t.get('name')} {ver}" if allowed else
                              f"Only reviewers and {t.get('assigned_to') or 'the artist'} can note this shot")
        self.status_combo.clear()
        self.status_combo.addItem("No status change", None)
        if can_review(_role()):
            self.status_combo.addItem("→ Retake", "Retake")
            self.status_combo.addItem("→ Done (approve)", "Done")

    def goto(self, g):
        total = self._total()
        self.g = max(0, min(int(g), max(0, total - 1)))
        self.slider.blockSignals(True)
        self.slider.setValue(self.g)
        self.slider.blockSignals(False)
        self.refresh()

    def goto_segment(self, row):
        if 0 <= row < len(self.segments) and self.segments[row].length:
            self.goto(self.segments[row].start)

    def jump_shot(self, d):
        seg = self._seg_at(self.g)
        if seg is None:
            return
        k = self.segments.index(seg)
        if d < 0 and self.g > seg.start:
            return self.goto(seg.start)      # first press: back to the start of this shot
        k += d
        while 0 <= k < len(self.segments) and not self.segments[k].length:
            k += d
        if 0 <= k < len(self.segments):
            self.goto(self.segments[k].start)

    def _on_slider(self, v):
        self.g = v
        self.refresh()

    def step(self, d):
        total = self._total()
        if not total:
            return
        n = self.g + d
        if n >= total or n < 0:
            if not self.loop_chk.isChecked():
                return self.pause()
            n %= total
        self.goto(n)

    def _interval(self):
        return int(round(1000 / max(1.0, self.fps_spin.value())))

    def toggle_play(self):
        self.pause() if self.timer.isActive() else self.play()

    def play(self):
        if self._total() < 2:
            return
        self.timer.start(self._interval())
        self.play_btn.setIcon(self._play_icons[1])

    def pause(self):
        self.timer.stop()
        self.play_btn.setIcon(self._play_icons[0])

    def _tick(self):
        total = self._total()
        n = self.g + 1
        if n >= total:
            if not self.loop_chk.isChecked():
                return self.pause()
            n = 0
        self.goto(n)

    # ------------------------------------------------------------------ notes
    def post_note(self):
        seg = self._seg_at(self.g)
        if seg is None:
            return
        text = self.note_edit.toPlainText().strip()
        status = self.status_combo.currentData()
        tid = seg.task["id"]
        pending = [k for k in self._unposted_keys(tid) if k.split("|", 2)[:2] == [str(seg.rev if seg.rev is not None else "-"), seg.media]]
        if not text and not status and not pending:
            return
        if status == "Retake" and not text:
            QMessageBox.information(self, "Retake", "Write what needs to change first.")
            return
        frame = seg.src.frame_number(self.g - seg.start)
        if text:
            text = f"[frame {frame}] {text}"
        anns = self._render_annotations(seg, pending)
        reviews.comment(self.project_path, tid, _user(), text=text, status=status,
                        rev=seg.rev, annotations=[{k: v for k, v in a.items() if k != "key"} for a in anns])
        if anns:
            reviews.mark_posted(self.project_path, tid, _me(), [a["key"] for a in anns])
            self._load_drawings(tid)
            self._update_markers()
        if self.draw_btn.isChecked():
            self.draw_btn.click()
        self.note_edit.clear()
        # re-read the status into this shot's row and panel
        seg.task = reviews.load_task(self.project_path, seg.task["id"]) or seg.task
        row = self.segments.index(seg)
        old = self.shot_list.item(row)
        self.shot_list.blockSignals(True)
        self.shot_list.takeItem(row)
        self._add_row(seg)
        moved = self.shot_list.takeItem(self.shot_list.count() - 1)
        moved.setIcon(old.icon())
        self.shot_list.insertItem(row, moved)
        self.shot_list.blockSignals(False)
        self._seg_shown = None
        self.refresh()

    # ------------------------------------------------------------------ department / version
    def _fill_pickers(self, seg):
        """Department = every task of this shot that has a submitted version; version = latest
        (follows new submissions) or a pinned one."""
        t = seg.task
        self.dept_combo.blockSignals(True)
        self.dept_combo.clear()
        from core.registry import TaskRegistry
        sibs = [x for x in TaskRegistry(self.project_path).tasks
                if x.get("name") == t.get("name") and x.get("category") == t.get("category")]
        order = ["Layout", "Animation", "CFX", "FX", "Lighting", "Comp"]
        sibs.sort(key=lambda x: (order.index(x.get("type")) if x.get("type") in order else 99, x.get("type", "")))
        for x in sibs:
            latest = reviews.latest_revision(self.project_path, x["id"])
            if not latest and x["id"] != t["id"]:
                continue
            label = f"{x.get('type')}   {reviews.vlabel(latest['rev']) if latest else '—'}  ·  {theme.status_colors(x.get('status', ''))[2]}"
            self.dept_combo.addItem(label, x["id"])
        self.dept_combo.setCurrentIndex(max(0, self.dept_combo.findData(t["id"])))
        self.dept_combo.setEnabled(self.dept_combo.count() > 1)
        self.dept_combo.blockSignals(False)
        self.ver_combo.blockSignals(True)
        self.ver_combo.clear()
        revs = reviews.revisions(self.project_path, t["id"])
        self.ver_combo.addItem(f"Latest ({reviews.vlabel(revs[0]['rev'])})" if revs else "Latest", None)
        for r in revs:
            self.ver_combo.addItem(f"{reviews.vlabel(r['rev'])}  ·  {r.get('author', '')}  ·  {RP._when(r.get('time'))}", r["rev"])
        self.ver_combo.setCurrentIndex(max(0, self.ver_combo.findData(seg.entry.get("rev"))) if seg.entry.get("rev") else 0)
        self.ver_combo.setEnabled(bool(revs))
        self.ver_combo.blockSignals(False)

    def _on_dept(self, _i):
        seg = self._seg_at(self.g)
        tid = self.dept_combo.currentData()
        if not seg or not tid or tid == seg.task.get("id"):
            return
        seg.entry["task_id"] = tid
        seg.entry["rev"] = None
        self._save_entries()
        self.build(keep_position=True)

    def _on_version(self, _i):
        seg = self._seg_at(self.g)
        if not seg:
            return
        rev = self.ver_combo.currentData()
        if rev == seg.entry.get("rev"):
            return
        self._pin(seg.entry, rev)

    # ------------------------------------------------------------------ drawing
    def eventFilter(self, obj, ev):
        if obj is self.viewer and ev.type() == QEvent.Resize:
            self.draw_bar.adjustSize()
            self.draw_bar.move((self.viewer.width() - self.draw_bar.width()) // 2, 12)
        return False

    def _set_pen(self, color):
        self.viewer.pen_color = QColor(color)
        for sw, col in self._swatches:
            ring = f"border: 2px solid {theme.TEXT};" if col.lower() == color.lower() else "border: none;"
            sw.setStyleSheet(f"QPushButton {{ background: {col}; border-radius: 8px; margin: 7px; {ring} "
                             f"min-height: 0; padding: 0; }}")

    def _pick_color(self):
        c = QColorDialog.getColor(self.viewer.pen_color, self, "Pen colour")
        if c.isValid():
            self.viewer.pen_color = c

    def _toggle_draw(self):
        self.viewer.draw_mode = self.draw_btn.isChecked()
        if self.viewer.draw_mode:
            self.pause()
        self.viewer.setCursor(Qt.CrossCursor if self.viewer.draw_mode else Qt.ArrowCursor)

    def _load_drawings(self, task_id):
        self.drawings[task_id] = reviews.load_drawings(self.project_path, task_id)

    def _strokes_for(self, seg, local):
        frames = self.drawings.get(seg.task.get("id"), {}).get(seg.key(local), {})
        me, mine, others, who = _me(), [], [], []
        for user, d in frames.items():
            st = RP._deser(d.get("strokes"))
            if not st:
                continue
            if user == me:
                mine = st
            else:
                others += st
                who.append(user)
        return mine, others, who

    def _is_unposted(self, seg, local):
        d = self.drawings.get(seg.task.get("id"), {}).get(seg.key(local), {}).get(_me())
        return bool(d) and not d.get("posted")

    def _unposted_keys(self, task_id):
        me = _me()
        return [k for k, by in self.drawings.get(task_id, {}).items()
                if by.get(me, {}).get("strokes") and not by.get(me, {}).get("posted")]

    def _store_strokes(self):
        seg = self._seg_at(self.g)
        if seg is None:
            return
        from core.constants import can_comment
        if not can_comment(_role(), _user(), seg.task):
            return
        local = self.g - seg.start
        key = seg.key(local)
        tid = seg.task["id"]
        reviews.save_drawing(self.project_path, tid, _me(), key, RP._ser(self.viewer.strokes))
        frames = self.drawings.setdefault(tid, {}).setdefault(key, {})
        if self.viewer.strokes:
            frames[_me()] = {"strokes": RP._ser(self.viewer.strokes), "posted": False}
        else:
            frames.pop(_me(), None)
        self._update_markers()

    def _clear_strokes(self):
        self.viewer.strokes = []
        self._store_strokes()
        self.refresh()

    def _update_markers(self):
        marks = []
        for seg in self.segments:
            if not seg.src:
                continue
            for key, by in self.drawings.get(seg.task.get("id"), {}).items():
                rev_s, media, fnum = key.split("|", 2)
                if rev_s == str(seg.rev if seg.rev is not None else "-") and media == seg.media and \
                        any(d.get("strokes") for d in by.values()):
                    try:
                        marks.append(seg.start + seg.src.index_of(int(fnum)))
                    except ValueError:
                        pass
        self.slider.set_markers(marks)

    def _render_annotations(self, seg, keys):
        """Burn your drawn frames of this shot into PNGs (like the review window) for the note."""
        if not keys:
            return []
        out_dir = os.path.join(review.entity_root(self.project_path, seg.task), "Review", "notes")
        os.makedirs(out_dir, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        name = seg.task.get("name", "shot").replace(" ", "_")
        saved = []
        keep = (self.viewer.img_a, self.viewer.strokes, self.viewer.posted_strokes)
        for key in keys:
            strokes = RP._deser(self.drawings[seg.task["id"]][key][_me()]["strokes"])
            fnum = int(key.split("|", 2)[2])
            local = seg.src.index_of(fnum)
            raw = self.cache.get((id(seg.src), local)) or seg.src.decode(local)
            self.viewer.img_a = RP.to_display(raw[0], raw[1], self.exp_spin.value(), "RGB", True)
            self.viewer.strokes, self.viewer.posted_strokes = strokes, []
            path = os.path.join(out_dir, f"{name}_{seg.task.get('type', '')}_{stamp}_f{fnum:04d}_note.png")
            if self.viewer.render_annotated().save(path):
                saved.append({"frame": fnum, "image": path, "rev": seg.rev, "media": seg.media,
                              "strokes": RP._ser(strokes), "in_store": True, "key": key})
        self.viewer.img_a, self.viewer.strokes, self.viewer.posted_strokes = keep
        return saved

    # ------------------------------------------------------------------ DaVinci Resolve
    def send_to_resolve(self):
        """Playlist -> Resolve timeline (same order, the versions playing here)."""
        from core import resolve
        shots = [{"name": s.task.get("name", ""), "task": s.task.get("type", ""),
                  "version": reviews.vlabel(s.rev) if s.rev else "", "item": s.src.item}
                 for s in self.segments if s.src is not None]
        if not shots:
            QMessageBox.information(self, "Send to Resolve", "This playlist has no playable shots yet.")
            return
        if not resolve.available():
            QMessageBox.warning(self, "Send to Resolve", "DaVinci Resolve doesn't seem to be installed on this PC.")
            return
        dlg = ResolveDialog(self.playlist.get("name", "Playlist") if self.playlist else "Playlist",
                            self.project.get("name", ""), len(shots), self)
        if dlg.exec() != QDialog.Accepted:
            return
        self.pause()
        from PySide6.QtWidgets import QApplication
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            res = resolve.send_shots(shots, dlg.timeline_name(), project_name=dlg.project_name(),
                                     fps=self.fps_spin.value())
        except resolve.ResolveError as e:
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "Send to Resolve", str(e))
            return
        except Exception as e:
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "Send to Resolve", f"Resolve reported an error:\n{e}")
            return
        QApplication.restoreOverrideCursor()
        msg = (f"Timeline '{res['timeline']}' created in the Resolve project '{res['project']}' "
               f"with {res['clips']} shot{'s' if res['clips'] != 1 else ''}.")
        if res["missing"]:
            msg += f"\n\nNot sent (media missing): {', '.join(res['missing'])}"
        QMessageBox.information(self, "Send to Resolve", msg)
        try:
            from core import activity
            activity.log_event(self.project_path, "delivery", _user(), None, target="resolve",
                               timeline=res["timeline"], shots=res["clips"])
        except Exception:
            pass

    def open_in_review(self):
        seg = self._seg_at(self.g)
        if seg:
            self._open_review(seg.task["id"])

    def _open_review(self, task_id):
        RP.open_task_review(self.project_path, task_id, self.parent())

    def closeEvent(self, e):
        self._thumb_token = None
        self.timer.stop()
        self.prefetch.stop()
        for s in self.segments:
            if s.src:
                s.src.close()
        self.cache.clear()
        self.dcache.clear()
        super().closeEvent(e)


def open_playlists(project, parent=None, playlist_id=None):
    """Open the playlist window for a project dict ({path, name, fps})."""
    w = PlaylistWindow(project, parent, playlist_id)
    RP._open_players.append(w)
    w.destroyed.connect(lambda *_: RP._open_players.remove(w) if w in RP._open_players else None)
    w.show()
    w.raise_()
    w.activateWindow()
    return w
