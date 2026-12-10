"""Review: one window, two tabs.

    To review   every task Waiting For Approval across your projects (the review player)
    Playlists   shots back to back for the current project (the playlist player)

Both players are embedded as they are (ui/review_player.py, ui/playlist_player.py). Only the
visible tab's keyboard shortcuts are live (both use Space, arrows…). "Open in Review" in a
playlist switches to the To review tab on that task. Always dark, like the players.
"""

from PySide6.QtCore import Qt
from PySide6.QtGui import QShortcut
from PySide6.QtWidgets import QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QStackedWidget, QLabel, QFrame

from ui import theme

_open = []


class ReviewCenter(QMainWindow):
    def __init__(self, *args, **kwargs):
        with theme.dark_scope():
            self._init(*args, **kwargs)

    def _init(self, project_paths, project=None, parent=None, on_status_changed=None, start=None):
        super().__init__(parent)
        self.setProperty("muffinDark", True)
        if theme.MODE == "light":
            self.setStyleSheet(theme.stylesheet(dark=True))
            self.setPalette(theme.dark_palette(self.palette()))
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setWindowTitle("Muffin Review")
        self.resize(1560, 940)
        self.project_paths = list(project_paths)
        self.project = project
        self.on_status_changed = on_status_changed
        self.playlists = None

        root = QWidget()
        self.setCentralWidget(root)
        lay = QVBoxLayout(root)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        bar = QFrame()
        bar.setStyleSheet(f"QFrame {{ background: {theme.BG}; border-bottom: 1px solid {theme.LINE_SOFT}; }}")
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(14, 8, 14, 8)
        bl.setSpacing(6)
        self.tabs = {}
        for key, text in (("review", "To review"), ("playlists", "Playlists")):
            b = theme.button(text, "chip")
            b.setCheckable(True)
            b.clicked.connect(lambda _=False, k=key: self.show_tab(k))
            bl.addWidget(b)
            self.tabs[key] = b
        bl.addStretch()
        self.hint = QLabel("")
        self.hint.setStyleSheet(f"color: {theme.MUTED}; border: none;")
        bl.addWidget(self.hint)
        lay.addWidget(bar)
        self.stack = QStackedWidget()
        lay.addWidget(self.stack, 1)

        from ui import review_player as RP
        p, tid = start if start else ("", None)
        self.review = RP.ReviewPlayer(project_path=p, task_id=tid, parent=self, queue_projects=self.project_paths)
        self.review.setWindowFlags(Qt.Widget)
        self.review.setAttribute(Qt.WA_DeleteOnClose, False)
        if on_status_changed:
            self.review.status_changed.connect(on_status_changed)
        self.stack.addWidget(self.review)
        if not project:
            self.tabs["playlists"].setToolTip("Open a project first: playlists belong to a project")
        self.show_tab("review")

    # ------------------------------------------------------------------ tabs
    def _playlist_page(self):
        if self.playlists is not None or not self.project:
            return self.playlists
        from ui import playlist_player as PP
        self.playlists = PP.PlaylistWindow(self.project, self)
        self.playlists.setWindowFlags(Qt.Widget)
        self.playlists.setAttribute(Qt.WA_DeleteOnClose, False)
        self.playlists._open_review = lambda task_id: self.show_review(self.project["path"], task_id)
        self.stack.addWidget(self.playlists)
        return self.playlists

    def show_tab(self, key):
        page = self.review
        if key == "playlists":
            page = self._playlist_page()
            if page is None:
                self.hint.setText("Open a project first: playlists belong to a project.")
                key, page = "review", self.review
        if key == "review":
            self.hint.setText("")
        elif self.project:
            self.hint.setText(self.project.get("name", ""))
        for k, b in self.tabs.items():
            b.setChecked(k == key)
        for w in (self.review, self.playlists):
            if w is None:
                continue
            on = w is page
            if not on and hasattr(w, "pause"):
                w.pause()
            for sc in w.findChildren(QShortcut):   # Space / arrows belong to the visible tab only
                sc.setEnabled(on)
        self.stack.setCurrentWidget(page)
        self.current = key

    def show_review(self, project_path, task_id):
        self.show_tab("review")
        self.review.load_task(project_path, task_id)

    def closeEvent(self, e):
        for w in (self.review, self.playlists):
            if w is not None:
                w.close()
        super().closeEvent(e)


def open_review_center(project_paths, project=None, parent=None, on_status_changed=None, tab="review", start=None):
    """Bring up the Review window (one per hub), on `tab` ("review" or "playlists")."""
    for w in list(_open):
        try:
            if w.isVisible():
                if project and (w.project or {}).get("path") != project.get("path"):
                    w.close()
                    continue
                w.show_tab(tab)
                w.raise_()
                w.activateWindow()
                return w
        except RuntimeError:
            pass
        _open.remove(w)
    w = ReviewCenter(project_paths, project, parent, on_status_changed, start)
    _open.append(w)
    w.destroyed.connect(lambda *_: _open.remove(w) if w in _open else None)
    w.show_tab(tab)
    w.show()
    w.raise_()
    w.activateWindow()
    return w
