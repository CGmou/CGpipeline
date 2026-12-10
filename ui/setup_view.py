"""First-run setup: where this PC's studio data lives.

Shown instead of sign-in the first time the hub runs on a PC with no studio folder (none
picked before, no studio_root.txt, no MUFFIN_PROJECT_ROOT). Three ways in:
  Join a studio      - the studio already uses Muffin: pick its shared projects folder
  Create a studio    - first PC: pick a shared folder and make the admin account
  This PC only       - no NAS: the same, in a local folder (Documents/MuffinProjects)
"""
import os

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QStackedWidget, QVBoxLayout, QWidget)

from ui import theme

MIN_PASSWORD = 4


class _Tile(QFrame):
    """A big clickable choice (title + description) on the first page."""
    clicked = Signal()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit()
        super().mouseReleaseEvent(e)


def _local_default():
    return os.path.join(os.path.expanduser("~"), "Documents", "MuffinProjects")


class SetupView(QWidget):
    joined = Signal()            # studio picked: go to sign-in
    created = Signal(dict)       # new studio made: signed in as its admin

    def __init__(self, auth):
        super().__init__()
        self.auth = auth
        self._local = False
        root = QVBoxLayout(self)
        root.setAlignment(Qt.AlignCenter)
        card = QFrame()
        card.setObjectName("Card")
        card.setFixedWidth(440)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(32, 28, 32, 26)
        lay.setSpacing(12)

        head = QHBoxLayout()
        head.setSpacing(12)
        mark = QLabel()
        pm = theme.app_pixmap(44)
        if not pm.isNull():
            mark.setPixmap(pm)
            head.addWidget(mark)
        names = QVBoxLayout()
        names.setSpacing(0)
        t = QLabel("Welcome to Muffin Pipeline")
        t.setStyleSheet("font-weight: 700; font-size: 19px; background: transparent;")
        names.addWidget(t)
        self.sub = theme.label("Set up this PC", "muted")
        self.sub.setStyleSheet("background: transparent;")
        names.addWidget(self.sub)
        head.addLayout(names, 1)
        lay.addLayout(head)

        self.pages = QStackedWidget()
        self.pages.addWidget(self._choice_page())
        self.pages.addWidget(self._join_page())
        self.pages.addWidget(self._create_page())
        lay.addWidget(self.pages)
        root.addWidget(card)

    # ---- page 0: what to do ----------------------------------------------------------
    def _option(self, title, text, slot):
        b = _Tile()
        b.setObjectName("SetupTile")
        b.setCursor(Qt.PointingHandCursor)
        b.setStyleSheet(f"QFrame#SetupTile {{ background: {theme.RAISED}; border: 1px solid {theme.LINE_SOFT}; "
                        f"border-radius: 8px; }} QFrame#SetupTile:hover {{ border-color: {theme.AMBER}; }}")
        inner = QVBoxLayout(b)
        inner.setContentsMargins(14, 10, 14, 11)
        inner.setSpacing(3)
        a = QLabel(title)
        a.setStyleSheet("font-weight: 600; font-size: 14px; background: transparent; border: none;")
        d = QLabel(text)
        d.setWordWrap(True)
        d.setStyleSheet(f"color: {theme.TEXT2}; font-size: 12px; background: transparent; border: none;")
        for w in (a, d):
            w.setAttribute(Qt.WA_TransparentForMouseEvents)
            inner.addWidget(w)
        b.clicked.connect(slot)
        return b

    def _choice_page(self):
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 4, 0, 0)
        v.setSpacing(10)
        v.addWidget(theme.label("Where should projects and user accounts live?", "muted"))
        v.addWidget(self._option("Join my studio",
                                 "Your studio already uses Muffin. Pick its shared projects folder on the NAS.",
                                 lambda: self._go(1)))
        v.addWidget(self._option("Create a new studio",
                                 "First PC in the studio. Pick a shared folder everyone can reach and "
                                 "make the admin account.", lambda: self._go_create(local=False)))
        v.addWidget(self._option("Use on this PC only",
                                 "No NAS. Projects and accounts stay on this computer. You can move to a "
                                 "studio folder later in Settings.", lambda: self._go_create(local=True)))
        v.addStretch()
        return w

    def _folder_row(self, edit, title):
        row = QHBoxLayout()
        row.setSpacing(6)
        edit.setMinimumHeight(30)
        row.addWidget(edit, 1)
        b = theme.button("Browse…", "secondary")
        b.clicked.connect(lambda: self._browse(edit, title))
        row.addWidget(b)
        return row

    def _browse(self, edit, title):
        path = QFileDialog.getExistingDirectory(self, title, edit.text() or "")
        if path:
            edit.setText(os.path.normpath(path))

    def _caption(self, text):
        c = QLabel(text)
        c.setStyleSheet(f"color: {theme.TEXT2}; font-size: 12px; font-weight: 500;")
        return c

    def _buttons(self, ok_text, ok_slot):
        row = QHBoxLayout()
        back = theme.button("Back", "quiet")
        back.clicked.connect(lambda: self._go(0))
        ok = theme.button(ok_text, "primary")
        ok.setMinimumHeight(40)
        ok.clicked.connect(ok_slot)
        row.addWidget(back)
        row.addStretch()
        row.addWidget(ok)
        return row, ok

    # ---- page 1: join ----------------------------------------------------------------
    def _join_page(self):
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 4, 0, 0)
        v.setSpacing(8)
        v.addWidget(self._caption("Studio folder (the shared projects folder)"))
        self.join_edit = QLineEdit()
        self.join_edit.setPlaceholderText(r"\\NAS\projects")
        self.join_edit.textChanged.connect(self._check_join)
        v.addLayout(self._folder_row(self.join_edit, "Studio folder: the shared projects folder on the NAS"))
        self.join_msg = QLabel("")
        self.join_msg.setWordWrap(True)
        self.join_msg.setTextFormat(Qt.RichText)
        v.addWidget(self.join_msg)
        v.addStretch()
        row, self.join_ok = self._buttons("Join studio", self._do_join)
        v.addLayout(row)
        self._check_join()
        return w

    def _check_join(self):
        path = self.join_edit.text().strip()
        n = self.auth.studio_users_at(path) if path else None
        if not path:
            self.join_msg.setText(f"<span style='color:{theme.MUTED}'>Ask your admin for the folder if "
                                  f"you're not sure.</span>")
        elif not os.path.isdir(path):
            self.join_msg.setText("<span style='color:#FF9A80'>Can't reach this folder. Check the path "
                                  "and the network.</span>")
        elif n is None:
            self.join_msg.setText(f"<span style='color:{theme.AMBER}'>No Muffin studio in this folder yet.</span> "
                                  f"<span style='color:{theme.TEXT2}'>Pick the folder your admin set up, or go "
                                  f"Back and choose Create a new studio.</span>")
        else:
            self.join_msg.setText(f"<span style='color:{theme.GREEN}'>●</span> Studio found: "
                                  f"{n} account{'s' if n != 1 else ''}.")
        self.join_ok.setEnabled(n is not None) if hasattr(self, "join_ok") else None

    def _do_join(self):
        path = self.join_edit.text().strip()
        if self.auth.studio_users_at(path) is None:
            return
        self.auth.join_studio(path)
        self.joined.emit()

    # ---- page 2: create (shared or this PC) -----------------------------------------
    def _create_page(self):
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 4, 0, 0)
        v.setSpacing(8)
        self.create_cap = self._caption("Studio folder")
        v.addWidget(self.create_cap)
        self.create_edit = QLineEdit()
        self.create_edit.textChanged.connect(self._check_create)
        v.addLayout(self._folder_row(self.create_edit, "Folder for projects and accounts"))
        v.addSpacing(4)
        v.addWidget(self._caption("Admin account"))
        self.admin_edit = QLineEdit("admin")
        self.admin_edit.setPlaceholderText("Username")
        self.admin_edit.setMinimumHeight(30)
        v.addWidget(self.admin_edit)
        self.pw_edit = QLineEdit()
        self.pw_edit.setPlaceholderText(f"Password (at least {MIN_PASSWORD} characters)")
        self.pw2_edit = QLineEdit()
        self.pw2_edit.setPlaceholderText("Confirm password")
        for e in (self.pw_edit, self.pw2_edit):
            e.setEchoMode(QLineEdit.Password)
            e.setMinimumHeight(30)
            e.textChanged.connect(self._check_create)
            v.addWidget(e)
        self.admin_edit.textChanged.connect(self._check_create)
        self.pw2_edit.returnPressed.connect(self._do_create)
        self.create_msg = QLabel("")
        self.create_msg.setWordWrap(True)
        self.create_msg.setTextFormat(Qt.RichText)
        v.addWidget(self.create_msg)
        v.addStretch()
        row, self.create_ok = self._buttons("Create studio", self._do_create)
        v.addLayout(row)
        return w

    def _go(self, i):
        self.pages.setCurrentIndex(i)
        self.sub.setText(["Set up this PC", "Join my studio", "Create a new studio"][i]
                         if not (i == 2 and self._local) else "Use on this PC only")

    def _go_create(self, local):
        self._local = local
        self.create_cap.setText("Projects folder on this PC" if local
                                else "Studio folder (a shared folder every PC can reach)")
        self.create_edit.setPlaceholderText(r"\\NAS\projects" if not local else _local_default())
        if local and not self.create_edit.text():
            self.create_edit.setText(_local_default())
        elif not local and self.create_edit.text() == _local_default():
            self.create_edit.clear()
        self.create_ok.setText("Start" if local else "Create studio")
        self._go(2)
        self._check_create()

    def _create_problem(self):
        path = self.create_edit.text().strip()
        if not path:
            return "Pick a folder."
        if not os.path.isabs(path):
            return "Use a full path (for example D:\\Projects or \\\\NAS\\projects)."
        parent = path if os.path.isdir(path) else os.path.dirname(path.rstrip("\\/"))
        if not os.path.isdir(parent):
            return "Can't reach this folder. Check the path and the network."
        if self.auth.studio_users_at(path) is not None:
            return "There's already a studio in this folder. Go Back and choose Join my studio."
        name = self.admin_edit.text().strip()
        if not name or " " in name:
            return "Enter an admin username (no spaces)."
        pw, pw2 = self.pw_edit.text(), self.pw2_edit.text()
        if len(pw) < MIN_PASSWORD:
            return f"Choose a password of at least {MIN_PASSWORD} characters."
        if pw != pw2:
            return "The passwords don't match."
        return ""

    def _check_create(self):
        problem = self._create_problem()
        if problem:
            self.create_msg.setText(f"<span style='color:{theme.MUTED}'>{problem}</span>")
        else:
            where = "this PC" if self._local else "every PC that uses this folder"
            self.create_msg.setText(f"<span style='color:{theme.GREEN}'>●</span> Ready. You'll sign in as "
                                    f"<b>{self.admin_edit.text().strip()}</b>; the account is shared by {where}. "
                                    f"Add artists later in Settings → Users.")
        self.create_ok.setEnabled(not problem)

    def _do_create(self):
        if self._create_problem():
            return
        path = self.create_edit.text().strip()
        name, pw = self.admin_edit.text().strip(), self.pw_edit.text()
        try:
            self.auth.create_studio(path, name, pw)
        except (OSError, ValueError) as e:
            self.create_msg.setText(f"<span style='color:#FF9A80'>Couldn't create the studio: {e}</span>")
            return
        user = self.auth.login(name, pw)
        if user:
            self.created.emit(user)
        else:
            self.joined.emit()
