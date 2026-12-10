from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QGridLayout,
                             QLabel, QPushButton, QScrollArea, QFrame, QFileDialog, QDialog, QLineEdit, QMenu, QFormLayout, QMessageBox, QComboBox, QSpinBox, QApplication, QCheckBox, QProgressBar)
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QPixmap, QAction, QPainter, QPainterPath
import json
import os
import re
import time
import webbrowser
from .user_management_dialog import UserManagementDialog
from ui import theme

CARD_W = 300


def _project_stats(path):
    """(tasks, done, waiting, last change) from the project's registry.json."""
    reg = os.path.join(path or "", "registry.json")
    try:
        with open(reg, "r") as f:
            tasks = json.load(f).get("tasks", [])
        mtime = os.path.getmtime(reg)
    except Exception:
        return 0, 0, 0, None
    done = sum(1 for t in tasks if t.get("status") == "Done")
    waiting = sum(1 for t in tasks if t.get("status") == "Waiting For Approval")
    return len(tasks), done, waiting, mtime


def _ago(ts):
    if not ts:
        return ""
    s = time.time() - ts
    if s < 3600:
        return f"{max(1, int(s // 60))}m ago"
    if s < 86400:
        return f"{int(s // 3600)}h ago"
    if s < 172800:
        return "yesterday"
    if s < 14 * 86400:
        return f"{int(s // 86400)}d ago"
    return f"{int(s // 604800)}w ago"


def _rounded_top(pm, w, h, radius=12):
    """Crop/scale a pixmap to w×h with rounded top corners (cards' thumbnails)."""
    pm = pm.scaled(w, h, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
    pm = pm.copy((pm.width() - w) // 2, (pm.height() - h) // 2, w, h)
    out = QPixmap(w, h)
    out.fill(Qt.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.Antialiasing)
    path = QPainterPath()
    path.addRoundedRect(0, 0, w, h + radius, radius, radius)
    p.setClipPath(path)
    p.drawPixmap(0, 0, pm)
    p.end()
    return out


class ProjectCard(QFrame):
    clicked = Signal(dict)
    modify_requested = Signal(dict)
    delete_requested = Signal(dict)
    upload_requested = Signal(dict)
    hide_requested = Signal(dict)

    def __init__(self, project_data, is_admin=False):
        super().__init__()
        self.project_data = project_data
        self.is_admin = is_admin
        self.is_kitsu = bool(project_data.get("kitsu_id"))
        self.setObjectName("Card")
        self.setFixedWidth(CARD_W)
        from PySide6.QtWidgets import QSizePolicy
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Maximum)   # never stretch to the window height
        self.setCursor(Qt.PointingHandCursor)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self.show_context_menu)
        tasks, done, waiting, mtime = _project_stats(project_data.get("path"))

        layout = QVBoxLayout(self)
        layout.setContentsMargins(1, 1, 1, 1)
        layout.setSpacing(0)

        # thumbnail (16:9) with badge + folder name on top
        tw, th = CARD_W - 2, int((CARD_W - 2) * 9 / 16)
        # thumbnails look like footage: same dark tones and overlay text in both modes
        with theme.dark_scope():
            self.thumb = QLabel()
            self.thumb.setFixedSize(tw, th)
            self.thumb.setProperty("muffinDark", True)
            self.thumb.setStyleSheet(f"background: {theme.tone_for(project_data.get('name'))}; "
                                     f"border-top-left-radius: 11px; border-top-right-radius: 11px;")
            self._thumb_size = (tw, th)
            self.update_thumbnail()
            over = QVBoxLayout(self.thumb)
            over.setContentsMargins(12, 12, 12, 10)
            badge = QLabel("KITSU" if self.is_kitsu else "LOCAL")
            bg, fg = (theme.TEAL_BG, theme.TEAL_FG) if self.is_kitsu else ("#26292F", theme.TEXT2)
            badge.setStyleSheet(f"background: {bg}; color: {fg}; font-size: 10px; font-weight: 700; "
                                f"border-radius: 6px; padding: 3px 8px;")
            top = QHBoxLayout()
            top.addWidget(badge)
            top.addStretch()
            if project_data.get("hidden"):
                hid = QLabel("HIDDEN")
                hid.setStyleSheet("background: rgba(15,16,18,0.75); color: #B4B9C2; font-size: 10px; font-weight: 700; border-radius: 6px; padding: 3px 8px;")
                top.addWidget(hid)
            over.addLayout(top)
            over.addStretch()
            code = QLabel(os.path.basename(project_data.get("path", "") or ""))
            code.setFont(theme.mono_font(11))
            code.setStyleSheet("color: rgba(236,238,242,0.8); background: transparent;")
            over.addWidget(code)
        layout.addWidget(self.thumb)

        body = QVBoxLayout()
        body.setContentsMargins(15, 13, 15, 14)
        body.setSpacing(10)
        row = QHBoxLayout()
        name = QLabel(self.project_data["name"])
        name.setProperty("role", "cardtitle")
        row.addWidget(name, 1)
        upd = theme.label(_ago(mtime), "muted")
        upd.setStyleSheet("font-size: 11px;")
        row.addWidget(upd)
        body.addLayout(row)

        tags = QHBoxLayout()
        tags.setSpacing(6)
        renderers = self.project_data.get("renderers") or []
        for t in (f"{self.project_data.get('fps', 24)} fps", self.project_data.get("color_management", "ACES 1.3"),
                  " · ".join(renderers[:2]) + (" +" if len(renderers) > 2 else "") if renderers else "No renderer"):
            tag = QLabel(t)
            tag.setStyleSheet(f"background: {theme.RAISED}; border: 1px solid {theme.LINE}; color: {theme.TEXT2}; "
                              f"border-radius: 6px; padding: 2px 7px; font-size: 11px;")
            tags.addWidget(tag)
        tags.addStretch()
        if renderers:
            self.setToolTip("Renderers: " + ", ".join(renderers))
        body.addLayout(tags)

        # software / plug-in versions the project is locked to (Houdini 22.0.508, MtoA 5.5.5.2 …)
        software = self.project_data.get("software") or {}
        from core.autodetect import SOFTWARE_KEYS, RETIRED_KEYS
        items = [(k, software[k]) for k in SOFTWARE_KEYS if software.get(k)] + \
                [(k, v) for k, v in software.items()
                 if v and k not in SOFTWARE_KEYS and k not in RETIRED_KEYS]
        sw = QLabel()
        sw.setWordWrap(True)
        sw.setTextFormat(Qt.RichText)
        if items:
            sw.setText(" &nbsp; ".join(   # plain space between items so the line can wrap
                f"<span style='color:{theme.MUTED}'>{k}</span>&nbsp;"
                f"<span style='color:{theme.TEXT}; font-family:\"{theme.MONO_FONT}\"'>{v}</span>" for k, v in items))
            sw.setToolTip("Software versions for this project:\n" + "\n".join(f"{k}  {v}" for k, v in items))
        else:
            sw.setText(f"<span style='color:{theme.MUTED}'>Software versions not set</span>")
        sw.setStyleSheet("font-size: 11px;")
        body.addWidget(sw)

        pct = int(round(100 * done / tasks)) if tasks else 0
        prow = QHBoxLayout()
        pl = theme.label(f"{tasks} tasks · {done} done" if tasks else "No tasks yet", "muted")
        pl.setStyleSheet("font-size: 11px;")
        prow.addWidget(pl, 1)
        pv = QLabel(f"{pct}%")
        pv.setStyleSheet("font-size: 11px; font-weight: 600;")
        prow.addWidget(pv)
        body.addLayout(prow)
        bar = QProgressBar()
        bar.setRange(0, 100)
        bar.setValue(pct)
        bar.setFixedHeight(6)
        body.addWidget(bar)

        frow = QHBoxLayout()
        wl = QLabel(f"{waiting} waiting for review" if waiting else "Nothing waiting")
        wl.setStyleSheet(f"color: {'#A9C2FF' if waiting else theme.MUTED}; font-size: 12px; font-weight: 500;")
        frow.addWidget(wl, 1)
        if self.is_admin:
            more = QPushButton()
            more.setToolTip("Project options")
            from ui.shell import icon
            more.setIcon(icon("dots", theme.MUTED, 16, 3))
            more.setFixedSize(30, 28)
            more.setStyleSheet("QPushButton { border: none; background: transparent; min-height: 0; padding: 0; } "
                               f"QPushButton:hover {{ background: {theme.RAISED}; }}")
            more.clicked.connect(lambda: self.show_context_menu(more.mapTo(self, more.rect().bottomLeft())))
            frow.addWidget(more)
        body.addLayout(frow)
        layout.addLayout(body)

    def update_thumbnail(self):
        thumb_path = self.project_data.get("thumbnail", "")
        if not (thumb_path and os.path.exists(thumb_path)):
            from core.utils import get_placeholder_thumbnail
            thumb_path = get_placeholder_thumbnail()   # no thumbnail picked: the grey checker
        if thumb_path and os.path.exists(thumb_path):
            pm = QPixmap(thumb_path)
            if not pm.isNull():
                self.thumb.setPixmap(_rounded_top(pm, *self._thumb_size, radius=11))

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.clicked.emit(self.project_data)

    def show_context_menu(self, pos):
        menu = QMenu(self)
        if self.is_admin:
            modify_action = QAction("Project settings…", self)
            modify_action.triggered.connect(lambda: self.modify_requested.emit(self.project_data))
            menu.addAction(modify_action)

            if self.is_kitsu:
                open_action = QAction("Open in Kitsu (browser)", self)
                open_action.triggered.connect(self.open_in_kitsu)
                menu.addAction(open_action)
            else:
                upload_action = QAction("Upload to Kitsu…", self)
                upload_action.triggered.connect(lambda: self.upload_requested.emit(self.project_data))
                menu.addAction(upload_action)

            hide_action = QAction("Unhide project" if self.project_data.get("hidden") else "Hide project", self)
            hide_action.triggered.connect(lambda: self.hide_requested.emit(self.project_data))
            menu.addAction(hide_action)

            menu.addSeparator()
            delete_action = QAction("Delete project…", self)
            delete_action.triggered.connect(lambda: self.delete_requested.emit(self.project_data))
            menu.addAction(delete_action)

        if not menu.isEmpty():
            menu.exec(self.mapToGlobal(pos))

    def open_in_kitsu(self):
        kid = self.project_data.get("kitsu_id", "")
        host = self.project_data.get("kitsu_host", "")
        if not kid or not host:
            return
        web = host[:-4] if host.endswith("/api") else host  # strip /api for the web URL
        webbrowser.open(f"{web.rstrip('/')}/productions/{kid}/assets")


class ProjectHubView(QWidget):
    project_selected = Signal(dict)
    projects_changed = Signal()   # after every refresh (a project may have been deleted / hidden)

    def __init__(self, hub_manager, auth_manager, kitsu=None):
        super().__init__()
        self.hub = hub_manager
        self.auth = auth_manager
        if kitsu is None:
            from core.kitsu import KitsuManager
            kitsu = KitsuManager()
        self.kitsu = kitsu
        self.show_hidden = False
        self.filter = "All"
        self._cards = []
        self.setup_ui()

    def setup_ui(self):
        from ui.shell import icon
        layout = QVBoxLayout(self)
        layout.setContentsMargins(36, 28, 36, 24)
        layout.setSpacing(20)

        header = QHBoxLayout()
        header.setSpacing(10)
        titles = QVBoxLayout()
        titles.setSpacing(4)
        titles.addWidget(theme.label("Projects", "title"))
        self.root_label = theme.label("", "subtitle")
        titles.addWidget(self.root_label)
        header.addLayout(titles, 1)

        self.search = QLineEdit()
        self.search.setPlaceholderText("Search projects")
        self.search.addAction(icon("search", theme.MUTED, 15), QLineEdit.LeadingPosition)
        self.search.setFixedWidth(260)
        self.search.textChanged.connect(lambda _t: self.refresh())
        header.addWidget(self.search)

        self.refresh_btn = theme.button("", "quiet")
        self.refresh_btn.setIcon(icon("refresh", theme.TEXT2, 15))
        self.refresh_btn.setToolTip("Refresh")
        self.refresh_btn.setFixedWidth(40)
        self.refresh_btn.clicked.connect(self.refresh)
        header.addWidget(self.refresh_btn)

        if self.auth.is_admin():
            self.show_hidden_btn = theme.button("Show hidden", "quiet")
            self.show_hidden_btn.clicked.connect(self.toggle_show_hidden)
            header.addWidget(self.show_hidden_btn)
            self.new_proj_btn = theme.button("  New project", "primary")
            self.new_proj_btn.setIcon(icon("plus", theme.AMBER_INK, 14, 2.5))
            self.new_proj_btn.clicked.connect(self.on_new_project)
            header.addWidget(self.new_proj_btn)
        layout.addLayout(header)

        chips = QHBoxLayout()
        chips.setSpacing(8)
        self.chips = {}
        for key in ("All", "Kitsu-linked", "Local", "Has reviews waiting"):
            c = theme.button(key, "chip")
            c.setChecked(key == "All")
            c.clicked.connect(lambda _=False, k=key: self._set_filter(k))
            self.chips[key] = c
            chips.addWidget(c)
        chips.addStretch()
        layout.addLayout(chips)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        container = QWidget()
        self.grid = QGridLayout(container)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setHorizontalSpacing(20)
        self.grid.setVerticalSpacing(20)
        self.grid.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        scroll.setWidget(container)
        self.scroll = scroll
        layout.addWidget(scroll)
        self.refresh()

    def _set_filter(self, key):
        self.filter = key
        for k, c in self.chips.items():
            c.setChecked(k == key)
        self.refresh()

    def _columns(self):
        w = self.width() - 72 - 14          # page margins + scrollbar
        return max(1, (w + 20) // (CARD_W + 20))

    def showEvent(self, e):
        super().showEvent(e)
        from PySide6.QtCore import QTimer
        QTimer.singleShot(0, lambda: self._cards and self._place_cards())

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self._cards and getattr(self, "_cols", 0) != self._columns():
            self._place_cards()

    def _place_cards(self):
        self._cols = self._columns()
        for r in range(self.grid.rowCount()):
            self.grid.setRowStretch(r, 0)
        for i, card in enumerate(self._cards):
            self.grid.addWidget(card, i // self._cols, i % self._cols, Qt.AlignTop)
        self.grid.setRowStretch((len(self._cards) - 1) // self._cols + 1, 1)   # spare height goes below

    def on_set_root(self):
        root = QFileDialog.getExistingDirectory(self, "Select Project Root folder (contains project_index.json)")
        if root:
            self.auth.set_project_root(os.path.normpath(root))   # also switches to that folder's users
            self.refresh()

    def show_user_menu(self):
        menu = QMenu(self)
        logout_action = QAction("Log out", self)
        logout_action.triggered.connect(lambda: self.window().on_logout())
        menu.addAction(logout_action)
        menu.exec(self.mapToGlobal(self.rect().topRight()))

    def refresh(self):
        root = self.auth.settings.get("project_root", "")
        if root and os.path.exists(root):
            self.hub.set_project_root(root)

        for i in reversed(range(self.grid.count())):
            widget = self.grid.itemAt(i).widget()
            if widget:
                widget.setParent(None)
        self._cards = []

        # Non-admins only see the projects assigned to them.
        projects = self.hub.projects
        if not self.auth.is_admin():
            assigned = set((self.auth.current_user or {}).get("projects", []))
            projects = [p for p in projects if p.get("id") in assigned]
        # Hide hidden projects unless an admin has toggled "Show hidden".
        if not (self.auth.is_admin() and self.show_hidden):
            projects = [p for p in projects if not p.get("hidden")]
        total = len(projects)

        q = self.search.text().strip().lower() if hasattr(self, "search") else ""
        if q:
            projects = [p for p in projects if q in p.get("name", "").lower()]
        if self.filter == "Kitsu-linked":
            projects = [p for p in projects if p.get("kitsu_id")]
        elif self.filter == "Local":
            projects = [p for p in projects if not p.get("kitsu_id")]
        elif self.filter == "Has reviews waiting":
            projects = [p for p in projects if _project_stats(p.get("path"))[2] > 0]

        if root and os.path.exists(root):
            self.root_label.setText(f"{total} project{'s' if total != 1 else ''}")
        elif self.auth.is_admin():
            self.root_label.setText("No project root set — Settings › Project Root")
        else:
            self.root_label.setText("No project root set — ask your admin")

        for project in projects:
            card = ProjectCard(project, is_admin=self.auth.is_admin())
            card.clicked.connect(self.project_selected.emit)
            if self.auth.is_admin():
                card.modify_requested.connect(self.on_modify_project)
                card.delete_requested.connect(self.on_delete_project)
                card.upload_requested.connect(self.on_upload_to_kitsu)
                card.hide_requested.connect(self.on_hide_project)
            if project.get("hidden"):
                from PySide6.QtWidgets import QGraphicsOpacityEffect
                eff = QGraphicsOpacityEffect(card)
                eff.setOpacity(0.5)
                card.setGraphicsEffect(eff)
            self._cards.append(card)
        if self._cards:
            self._place_cards()
        elif root:
            text = ("No projects match." if (q or self.filter != "All") else
                    "No projects found in this root folder." if self.auth.is_admin()
                    else "No projects assigned to you yet.")
            placeholder = theme.label(text, "muted")
            placeholder.setStyleSheet("font-size: 14px; padding: 20px 0;")
            self.grid.addWidget(placeholder, 0, 0)

        self.projects_changed.emit()

    def toggle_show_hidden(self):
        self.show_hidden = not self.show_hidden
        self.show_hidden_btn.setText("Hide hidden" if self.show_hidden else "Show hidden")
        self.refresh()

    def on_hide_project(self, project_data):
        new_hidden = not project_data.get("hidden")
        self.hub.update_project(project_data["id"], hidden=new_hidden)
        self.refresh()

    def on_open_user_mgmt(self):
        dialog = UserManagementDialog(self.auth, self)
        dialog.exec()

    def on_new_project(self):
        root = self.auth.settings.get("project_root", "")
        if not root or not os.path.exists(root):
            QMessageBox.warning(self, "Root Required", "Please set a Project Root folder before creating a project.")
            self.on_set_root()
            return
        self.show_project_dialog()

    def on_modify_project(self, project_data):
        self.show_project_dialog(project_data)

    def on_upload_to_kitsu(self, project_data):
        from core.kitsu import KitsuManager
        if not KitsuManager.available():
            QMessageBox.warning(self, "Kitsu", "The 'gazu' package is not installed.\nRun: pip install gazu")
            return

        ok, msg = self.kitsu.ensure_connected(self.auth)
        if not ok:
            QMessageBox.information(self, "Connect to Kitsu", msg)
            return

        reply = QMessageBox.question(
            self, "Upload to Kitsu",
            f"Create '{project_data['name']}' on Kitsu and upload its assets, shots, "
            f"and tasks?\n\nThis pushes the project up to {self.kitsu.host}.",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            return

        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            summary = self.kitsu.upload_project_to_kitsu(project_data, self.hub)
        except Exception as e:
            QApplication.restoreOverrideCursor()
            QMessageBox.critical(self, "Kitsu Upload Failed", str(e))
            return
        finally:
            QApplication.restoreOverrideCursor()

        if not summary.get("ok"):
            QMessageBox.warning(self, "Kitsu", summary.get("error", "Upload failed."))
            return

        QMessageBox.information(
            self, "Uploaded to Kitsu",
            f"'{summary['project']}' is now on Kitsu:\n"
            f"{summary['assets']} assets, {summary['shots']} shots, "
            f"{summary['tasks']} tasks"
            + (f" ({summary['skipped']} skipped)" if summary.get("skipped") else "")
            + ".",
        )
        self.refresh()

    def on_delete_project(self, project_data):
        # A Kitsu-linked project is deleted on the Kitsu server too (the user's rule:
        # deleting it here must not leave it behind in Kitsu).
        kitsu_id = project_data.get("kitsu_id")
        host = project_data.get("kitsu_host") or self.auth.settings.get("kitsu_host", "") or "the Kitsu server"
        # LEVEL 1: Standard Question
        msg = f"Are you sure you want to delete project '{project_data['name']}'?\n\nThis will PERMANENTLY remove all project files from your drive."
        if kitsu_id:
            msg += (f"\n\nIt is linked to Kitsu, so it will ALSO be deleted on {host}: its shots, assets, "
                    f"tasks, comments and previews, for everyone. This can't be undone.")
        reply = QMessageBox.question(self, "Delete Project - Step 1/2", msg, QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        
        if reply == QMessageBox.Yes:
            # LEVEL 2: Name Verification
            from PySide6.QtWidgets import QInputDialog, QLineEdit
            text, ok = QInputDialog.getText(self, "Delete Project - Step 2/2", 
                                          f"To confirm permanent deletion, type the project name exactly:\n\n'{project_data['name']}'", 
                                          QLineEdit.Normal, "")
            
            if ok and text == project_data["name"]:
                if kitsu_id:
                    QApplication.setOverrideCursor(Qt.WaitCursor)
                    try:
                        conn, cmsg = self.kitsu.ensure_connected(self.auth)
                        done, kmsg = self.kitsu.delete_project(kitsu_id) if conn else (False, cmsg)
                    finally:
                        QApplication.restoreOverrideCursor()
                    if not done and QMessageBox.question(
                            self, "Kitsu",
                            f"{kmsg}\n\nDelete the local project anyway? (It will stay on Kitsu.)",
                            QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                        return
                self.hub.delete_project(project_data["id"])
                self.refresh()   # emits projects_changed -> main drops it if it was the current one
            elif ok:
                QMessageBox.warning(self, "Deletetion Cancelled", "Project name did not match. Deletion aborted.")

    def show_project_dialog(self, project_data=None):
        dialog = QDialog(self)
        dialog.setWindowTitle("Project Settings")
        dialog.setMinimumWidth(350)
        layout = QFormLayout(dialog)
        
        name_edit = QLineEdit(project_data["name"] if project_data else "")
        layout.addRow("Project Name:", name_edit)
        
        fps_spin = QSpinBox()
        fps_spin.setRange(1, 120)
        fps_spin.setValue(project_data.get("fps", 24) if project_data else 24)
        layout.addRow("FPS:", fps_spin)
        
        color_combo = QComboBox()
        color_combo.addItems(["ACES 1.3", "ACES 2.0", "Legacy sRGB", "Custom"])
        if project_data:
            color_combo.setCurrentText(project_data.get("color_management", "ACES 1.3"))
        layout.addRow("Color Management:", color_combo)

        # OCIO config handed to every DCC as $OCIO at launch (core/ocio.py)
        from core import ocio as _ocio
        ocio_row = QHBoxLayout()
        ocio_combo = QComboBox()
        ocio_combo.setEditable(True)
        ocio_combo.lineEdit().setPlaceholderText("None: each DCC uses its own default")
        ocio_combo.addItem("", "")
        for path, label in _ocio.detect_configs():
            ocio_combo.addItem(f"{label}   ({path})" if not path.startswith("ocio://") else label, path)
        current_ocio = (project_data or {}).get("ocio_config", "")
        idx = ocio_combo.findData(current_ocio) if current_ocio else 0
        if idx >= 0:
            ocio_combo.setCurrentIndex(idx)
        else:
            ocio_combo.setEditText(current_ocio)
        ocio_combo.setToolTip("Every DCC opened for this project gets OCIO set to this config, so Maya, "
                              "Houdini, Blender, Nuke and Painter show colour the same way.\n"
                              "Best: a .ocio on the NAS. $PROJECT means the project folder.")
        ocio_row.addWidget(ocio_combo, 1)
        ocio_browse = QPushButton("Browse…")

        def pick_ocio():
            p, _ = QFileDialog.getOpenFileName(dialog, "OCIO config", "", "OCIO config (*.ocio)")
            if p:
                ocio_combo.setEditText(os.path.normpath(p))
        ocio_browse.clicked.connect(pick_ocio)
        ocio_row.addWidget(ocio_browse)
        layout.addRow("OCIO config:", ocio_row)

        def ocio_value():
            i = ocio_combo.currentIndex()
            text = ocio_combo.currentText().strip()
            if i >= 0 and ocio_combo.itemText(i) == text:
                return ocio_combo.itemData(i) or ""
            return text

        ocio_info = QLabel("")
        ocio_info.setWordWrap(True)
        ocio_info.setTextFormat(Qt.RichText)
        layout.addRow("", ocio_info)
        ocio_copy = QCheckBox("Copy the config into the project folder (every PC then reads the same file on the NAS)")
        ocio_copy.setChecked(True)
        layout.addRow("", ocio_copy)

        def update_ocio_info(*_):
            """Which DCCs can read the config: a DCC only loads configs up to its OCIO version."""
            val = ocio_value()
            proj_path = (project_data or {}).get("path", "")
            ocio_copy.setVisible(bool(val) and not val.startswith("ocio://") and "$PROJECT" not in val)
            if not val:
                ocio_info.setText("")
                return
            if val.startswith("ocio://"):
                ocio_info.setText(f"<span style='color:{theme.AMBER}'>Built-in configs differ between OCIO "
                                  f"versions: Maya / Nuke (OCIO 2.4) and Houdini / Blender / Painter (OCIO 2.5) would "
                                  f"each get a different one. Prefer a .ocio file.</span>")
                return
            cfg = _ocio.config_version(val, proj_path)
            bad = _ocio.incompatible(val, proj_path, self.auth.dcc_paths)
            if bad:
                names = ", ".join(f"{d} (OCIO {lib})" for d, lib, _c in bad)
                ocio_info.setText(f"<span style='color:#FF9A80'>This is an OCIO {cfg} config: {names} can't read it "
                                  f"and would fall back to their own default. Pick a config made for OCIO "
                                  f"{min(lib for _d, lib, _c in bad)}, e.g. Painter's aces_2.0 "
                                  f"(cg-config ACES 2.0, OCIO 2.4).</span>")
            elif cfg:
                ocio_info.setText(f"<span style='color:{theme.GREEN}'>OCIO {cfg} config: every DCC on this PC can "
                                  f"read it.</span>")
            else:
                ocio_info.setText("")
        ocio_combo.currentTextChanged.connect(update_ocio_info)
        update_ocio_info()

        # Renderers used by the project: one row per DCC group, a checkbox per renderer.
        from core.constants import RENDERER_GROUPS
        current_renderers = set(project_data.get("renderers", [])) if project_data else set()
        renderer_boxes = []
        renderer_box = QFrame()
        renderer_grid = QGridLayout(renderer_box)
        renderer_grid.setContentsMargins(0, 0, 0, 0)
        renderer_grid.setHorizontalSpacing(12)
        renderer_grid.setVerticalSpacing(4)
        for row, (group, names) in enumerate(RENDERER_GROUPS):
            group_lbl = QLabel(group)
            group_lbl.setStyleSheet("color: #888;")
            renderer_grid.addWidget(group_lbl, row, 0)
            for col, rname in enumerate(names, start=1):
                cb = QCheckBox(rname)
                cb.setChecked(rname in current_renderers)
                renderer_grid.addWidget(cb, row, col)
                renderer_boxes.append(cb)
        layout.addRow("Renderers:", renderer_box)

        # Software / plug-in versions the project uses — shown on the project card so
        # everyone can check they're on the right Houdini / MtoA / HtoA build.
        from core.autodetect import SOFTWARE_KEYS
        current_sw = dict((project_data or {}).get("software") or {})
        sw_box = QFrame()
        sw_grid = QGridLayout(sw_box)
        sw_grid.setContentsMargins(0, 0, 0, 0)
        sw_grid.setHorizontalSpacing(8)
        sw_grid.setVerticalSpacing(4)
        sw_edits = {}
        for i, key in enumerate(SOFTWARE_KEYS):
            lbl = QLabel(key)
            lbl.setProperty("role", "muted")
            cb = QComboBox()
            cb.setEditable(True)
            cb.setMinimumWidth(120)
            cb.lineEdit().setPlaceholderText("not used")
            cb.setEditText(str(current_sw.get(key, "")))
            sw_grid.addWidget(lbl, i // 2, (i % 2) * 2)
            sw_grid.addWidget(cb, i // 2, (i % 2) * 2 + 1)
            sw_edits[key] = cb
        detect_btn = QPushButton("Detect from this PC")
        detect_btn.setToolTip("Fill in the versions installed on this machine (newest of each).\n"
                              "Pick another from each list, or type one; clear a field if the project doesn't use it.")

        def do_detect():
            from core.autodetect import detect_software
            found = detect_software()
            # portable installs (e.g. Blender in Documents) come from the DCC Paths setting
            paths = self.auth.settings.get("dcc_paths_win" if os.name == "nt" else "dcc_paths_mac") or {}
            for k, path in paths.items():
                m = re.search(r"(\d+\.\d+(?:\.\d+)?)", path or "")
                if m and k in found and m.group(1) not in found[k]:
                    found[k].append(m.group(1))
            for key, cb in sw_edits.items():
                versions = found.get(key) or []
                keep = cb.currentText()
                cb.clear()
                cb.addItems(versions)
                cb.setEditText(versions[0] if versions else keep)
        detect_btn.clicked.connect(do_detect)
        sw_grid.addWidget(detect_btn, (len(SOFTWARE_KEYS) + 1) // 2, 0, 1, 4)
        block_cb = QCheckBox("Block launching a DCC with other versions (admins can still override)")
        block_cb.setChecked((project_data or {}).get("version_policy") == "block")
        sw_grid.addWidget(block_cb, (len(SOFTWARE_KEYS) + 1) // 2 + 1, 0, 1, 4)
        layout.addRow("Software:", sw_box)

        thumb_path = [project_data["thumbnail"] if project_data else ""]
        thumb_btn = QPushButton("Select Thumbnail")
        if thumb_path[0]: thumb_btn.setText(os.path.basename(thumb_path[0]))
        
        def pick_thumb():
            p, _ = QFileDialog.getOpenFileName(self, "Select Thumbnail", "", "Images (*.png *.jpg *.jpeg)")
            if p: 
                thumb_path[0] = p
                thumb_btn.setText(os.path.basename(p))
        thumb_btn.clicked.connect(pick_thumb)
        layout.addRow("Thumbnail:", thumb_btn)
        
        save_btn = QPushButton("SAVE" if project_data else "CREATE PROJECT")
        layout.addRow(save_btn)
        
        def do_save():
            if not name_edit.text().strip():
                QMessageBox.warning(dialog, "Required Field", "Please enter a Project Name.")
                return

            fps_val = fps_spin.value()
            color_val = color_combo.currentText()
            renderers_val = [cb.text() for cb in renderer_boxes if cb.isChecked()]
            software_val = {k: cb.currentText().strip() for k, cb in sw_edits.items() if cb.currentText().strip()}
            policy_val = "block" if block_cb.isChecked() else "warn"
            ocio_val = ocio_value()
            if project_data and ocio_copy.isVisible() and ocio_copy.isChecked():
                ocio_val = _ocio.copy_into_project(ocio_val, project_data["path"])
            ok_ocio, ocio_msg = _ocio.check(ocio_val, (project_data or {}).get("path", ""))
            if not ok_ocio and QMessageBox.question(dialog, "OCIO config", ocio_msg + "\n\nSave it anyway?") \
                    != QMessageBox.Yes:
                return

            if project_data:
                self.hub.update_project(project_data["id"],
                    name=name_edit.text(),
                    thumbnail=thumb_path[0],
                    fps=fps_val,
                    color_management=color_val,
                    renderers=renderers_val,
                    software=software_val,
                    version_policy=policy_val,
                    ocio_config=ocio_val
                )
            else:
                root = self.auth.settings.get("project_root")
                if root:
                    created = self.hub.create_project(name_edit.text(), root, thumbnail=thumb_path[0], fps=fps_val,
                                                      color_management=color_val, renderers=renderers_val)
                    if created:
                        if ocio_copy.isVisible() and ocio_copy.isChecked():
                            ocio_val = _ocio.copy_into_project(ocio_val, created["path"])
                        self.hub.update_project(created["id"], software=software_val, version_policy=policy_val,
                                                ocio_config=ocio_val)
                else:
                    return # Should not happen with new validation
            dialog.accept()
            self.refresh()
        save_btn.clicked.connect(do_save)
        dialog.exec()

