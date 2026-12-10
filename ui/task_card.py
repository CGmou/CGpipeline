from PySide6.QtWidgets import QWidget, QVBoxLayout, QLabel, QPushButton, QFrame, QHBoxLayout, QMenu, QSizePolicy
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QPixmap, QColor, QAction
import os
from core.utils import get_latest_version, build_work_filename, get_placeholder_thumbnail
from core.constants import STATUS_COLORS, short_status
from ui import theme

CARD_W = 280


def entity_folder(task):
    """The asset / shot folder that holds a task's department folders:
    .../Assets/Props/Crate/Model/_wip -> .../Assets/Props/Crate,  .../Shots/SH010/Anim -> .../Shots/SH010."""
    path = os.path.normpath(task.get("path") or "")
    parts = path.split(os.sep)
    for cat, depth in (("Assets", 3), ("Shots", 2)):
        if cat in parts:
            i = len(parts) - 1 - parts[::-1].index(cat)
            if len(parts) >= i + depth:
                return os.sep.join(parts[:i + depth])
    return os.path.dirname(path)


def reveal(folder, select=None):
    """Open a folder in Explorer (Finder), highlighting `select` when it's given and exists."""
    import subprocess, sys
    if select and os.path.exists(select):
        if os.name == "nt":
            subprocess.Popen(["explorer", "/select,", os.path.normpath(select)])
            return
        if sys.platform == "darwin":
            subprocess.Popen(["open", "-R", select])
            return
        folder = os.path.dirname(select)
    if not folder:
        return
    os.makedirs(folder, exist_ok=True)
    if os.name == "nt":
        os.startfile(folder)
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", folder])


def reveal_task(task):
    """Reveal a task's work folder, with its latest work file selected."""
    _v, latest = get_latest_version(task.get("path", ""))
    reveal(task.get("path", ""), latest)


class TaskCard(QFrame):
    """Graphite task card: thumbnail with the entity name, one row per task (type ·
    version · status pill), then Continue / Status ▾ / … (design canvas: My Tasks)."""
    clicked = Signal(str)
    start_work_requested = Signal(dict)
    continue_work_requested = Signal(dict)
    modify_requested = Signal(str)
    status_change_requested = Signal(dict, str)   # task, new status
    assign_requested = Signal(list, str)          # task ids, username ("" = unassigned)

    def __init__(self, task_data, is_admin=False, show_thumbs=True):
        super().__init__()
        self.task_data = task_data
        self.is_admin = is_admin
        self.show_thumbs = show_thumbs
        self.setup_ui()
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self.show_context_menu)

    def setup_ui(self):
        from ui.shell import icon
        from ui.project_hub import _rounded_top
        self.setObjectName("Card")
        self.setFixedWidth(CARD_W)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Maximum)
        all_objs = self.task_data.get("all_task_objs", [])
        pending = any(t.get("status") == "Waiting For Approval" for t in all_objs)
        if pending:   # waiting for review: blue edge, like the review strip
            self.setStyleSheet(f"QFrame#Card {{ background: {theme.PANEL}; border: 1px solid #34507F; border-radius: 12px; }}")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(1, 1, 1, 1)
        layout.setSpacing(0)

        tw, th = CARD_W - 2, int((CARD_W - 2) / 2)
        # thumbnails look like footage: same dark tones and overlay text in both modes
        with theme.dark_scope():
            thumb = QLabel()
            thumb.setFixedSize(tw, th)
            thumb.setProperty("muffinDark", True)
            thumb.setStyleSheet(f"background: {theme.tone_for(self.task_data.get('name'))}; "
                                f"border-top-left-radius: 11px; border-top-right-radius: 11px;")
            thumb_path = self.task_data.get("thumbnail", "")
            if self.show_thumbs and thumb_path and os.path.exists(thumb_path):
                pm = QPixmap(thumb_path)
                if not pm.isNull():
                    thumb.setPixmap(_rounded_top(pm, tw, th, 11))
            over = QVBoxLayout(thumb)
            over.setContentsMargins(12, 12, 12, 10)
            cat = QLabel((self.task_data.get("sub_category") or self.task_data.get("category") or "").upper()
                         .lstrip("0123456789_") or self.task_data.get("category", "").upper())
            cat.setStyleSheet("background: rgba(15,16,18,0.72); color: #B4B9C2; font-size: 10px; font-weight: 600; "
                              "border-radius: 6px; padding: 3px 8px;")
            top = QHBoxLayout()
            top.addWidget(cat)
            top.addStretch()
            over.addLayout(top)
            over.addStretch()
            self.title_label = QLabel(self.task_data["name"])
            self.title_label.setStyleSheet("color: #FFFFFF; font-size: 16px; font-weight: 600; background: transparent;")
            over.addWidget(self.title_label)
        layout.addWidget(thumb)

        rows = QVBoxLayout()
        rows.setContentsMargins(10, 8, 10, 4)
        rows.setSpacing(0)
        current_user = self.task_data.get("current_user", "Unknown")
        display_tasks = all_objs if self.is_admin else [t for t in all_objs if t.get("assigned_to") == current_user]
        for task_obj in display_tasks:
            row = QHBoxLayout()
            row.setContentsMargins(6, 6, 6, 6)
            t_type = QLabel(task_obj["type"])
            t_type.setStyleSheet("font-weight: 500;")
            row.addWidget(t_type, 1)
            if task_obj.get("priority") in ("High", "Critical"):
                pr = QLabel("●")
                pr.setToolTip(f"{task_obj['priority']} priority")
                pr.setStyleSheet(f"color: {'#FF9A80' if task_obj['priority'] == 'Critical' else theme.AMBER_SOFT_FG}; font-size: 10px;")
                row.addWidget(pr)
            v_num, _ = get_latest_version(task_obj["path"])
            v_label = QLabel("v" + str(v_num).zfill(3) if v_num > 0 else "NEW")
            v_label.setFont(theme.mono_font(11))
            v_label.setStyleSheet(f"color: {theme.MUTED};")
            row.addWidget(v_label)
            bg, fg, short = theme.status_colors(task_obj.get("status"))
            pill = QLabel(short)
            pill.setAlignment(Qt.AlignCenter)
            pill.setMinimumWidth(46)
            pill.setToolTip(task_obj.get("status", ""))
            pill.setStyleSheet(theme.pill_css(task_obj.get("status")))
            row.addWidget(pill)
            rows.addLayout(row)
        layout.addLayout(rows)

        btn_row = QHBoxLayout()
        btn_row.setContentsMargins(12, 6, 12, 14)
        btn_row.setSpacing(8)
        self.launch_btn = theme.button("  Continue", "secondary")
        self.launch_btn.setIcon(icon("play", theme.TEXT, 12, 2.5))
        self.launch_btn.clicked.connect(self.show_dept_menu)
        btn_row.addWidget(self.launch_btn, 1)
        # Status ▾: change a task's status right here (who may set what: core/constants.py)
        self.status_btn = theme.button("Status  ▾", "quiet")
        self.status_btn.setToolTip("Change this task's status")
        self.status_btn.clicked.connect(self.show_status_menu)
        btn_row.addWidget(self.status_btn)
        more = theme.button("", "quiet")
        more.setIcon(icon("dots", theme.MUTED, 16, 3))
        more.setFixedWidth(36)
        more.setToolTip("More actions")
        more.clicked.connect(lambda: self.show_context_menu(more.mapTo(self, more.rect().bottomLeft())))
        btn_row.addWidget(more)
        layout.addLayout(btn_row)
        self.status_btn.setVisible(bool(self._status_tasks()))

    def _status_tasks(self):
        """[(task, allowed statuses)] for the tasks shown on this card that this user may change."""
        from core.constants import allowed_statuses
        role = self.task_data.get("current_role", "")
        user = self.task_data.get("current_user", "")
        out = []
        for t in self.task_data.get("all_task_objs", []):
            if not self.is_admin and t.get("assigned_to") != user:
                continue
            allowed = allowed_statuses(role, user, t)
            if allowed:
                out.append((t, allowed))
        return out

    def show_status_menu(self):
        tasks = self._status_tasks()
        if not tasks:
            return
        menu = QMenu(self)
        for t, allowed in tasks:
            target = menu if len(tasks) == 1 else menu.addMenu(f"{t.get('type', 'Task')}   ({short_status(t.get('status', ''))})")
            if len(tasks) == 1:
                head = menu.addAction(f"{t.get('type', 'Task')}  —  now: {t.get('status', '')}")
                head.setEnabled(False)
                menu.addSeparator()
            for st in allowed:
                act = QAction(st, self)
                act.setCheckable(True)
                act.setChecked(st == t.get("status"))
                act.triggered.connect(lambda _=False, t=t, st=st: self.status_change_requested.emit(t, st))
                target.addAction(act)
        menu.exec(self.status_btn.mapToGlobal(self.status_btn.rect().bottomLeft()))

    def show_dept_menu(self):
        all_tasks = self.task_data.get("all_task_objs", [])
        current_user = self.task_data.get("current_user", "Unknown")
        display_tasks = all_tasks if self.is_admin else [t for t in all_tasks if t.get("assigned_to") == current_user]

        if not display_tasks:
            return

        # Auto-launch if only one task
        if len(display_tasks) == 1:
            task_obj = display_tasks[0]
            v_num, latest_file = get_latest_version(task_obj["path"])
            if latest_file:
                self.continue_work_requested.emit(task_obj)
            else:
                self.start_work_requested.emit(task_obj)
            return

        # Otherwise show menu
        menu = QMenu(self)

        for task_obj in display_tasks:
            v_num, latest_file = get_latest_version(task_obj["path"])

            if latest_file:
                version_str = "v" + str(v_num).zfill(3) if v_num > 0 else "Existing File"
                action = QAction(f"Continue {task_obj['type']} ({version_str})", self)
                def make_cont(t=task_obj):
                    return lambda: self.continue_work_requested.emit(t)
                action.triggered.connect(make_cont())
            else:
                action = QAction("Start " + task_obj["type"] + " (New File)", self)
                def make_start(t=task_obj):
                    return lambda: self.start_work_requested.emit(t)
                action.triggered.connect(make_start())

            menu.addAction(action)

        menu.exec(self.launch_btn.mapToGlobal(self.launch_btn.rect().bottomLeft()))

    def show_context_menu(self, pos):
        menu = QMenu(self)

        if self.is_admin:
            self._add_assign_menu(menu)
            modify_action = QAction("Edit tasks…", self)
            modify_action.triggered.connect(lambda: self.modify_requested.emit(self.task_data["id"]))
            menu.addAction(modify_action)
            menu.addSeparator()

        # Reveal: the asset / shot folder (its department folders inside), or one task's folder
        tasks_all = [t for t in self.task_data.get("all_task_objs", []) if t.get("path")]
        if tasks_all:
            ent = entity_folder(tasks_all[0])
            menu.addAction("Reveal in Explorer").triggered.connect(lambda _=False, f=ent: reveal(f))
            if len(tasks_all) == 1:
                t = tasks_all[0]
                menu.addAction(f"Reveal {t.get('type', 'Task')} Folder").triggered.connect(
                    lambda _=False, t=t: reveal_task(t))
            else:
                sub = QMenu("Reveal Task Folder", menu)
                for t in tasks_all:
                    sub.addAction(t.get("type", "Task")).triggered.connect(lambda _=False, t=t: reveal_task(t))
                menu.addMenu(sub)

        # Review: open the task's review history in Muffin Review, or submit media to it.
        tasks = [t for t in self.task_data.get("all_task_objs", []) if t.get("path")]
        if tasks:
            from core.review import project_of
            from ui.notifications_ui import open_review
            menu.addSeparator()
            review_menu = menu.addMenu("Review…") if len(tasks) > 1 else menu
            for t in tasks:
                text = t.get("type", "Task") if len(tasks) > 1 else f"Review {t.get('type', '')}…"
                act = QAction(text, self)
                act.triggered.connect(lambda _=False, t=t: open_review(project_of(t["path"]), t, self.window()))
                review_menu.addAction(act)
            submit_menu = menu.addMenu("Submit for Review…") if len(tasks) > 1 else menu
            for t in tasks:
                text = t.get("type", "Task") if len(tasks) > 1 else f"Submit {t.get('type', '')} for Review…"
                act = QAction(text, self)
                act.triggered.connect(lambda _=False, t=t: self._submit_review(project_of(t["path"]), t))
                submit_menu.addAction(act)

        if not menu.isEmpty():
            menu.exec(self.mapToGlobal(pos))

    def _add_assign_menu(self, menu):
        """Assign to ▸ artist — one task straight away, several: per task type or all of them."""
        from ui.assign_menu import fill_assign_menu
        tasks = [t for t in self.task_data.get("all_task_objs", []) if t.get("id")]
        people = getattr(self, "people", None) or []
        if not tasks or not people:
            return

        def submenu(parent, title):
            # parented QMenu: a bare addMenu("…") result is garbage-collected once this
            # function returns, leaving an empty submenu when the menu opens
            m = QMenu(title, parent)
            parent.addMenu(m)
            return m
        top = submenu(menu, "Assign to")
        if len(tasks) == 1:
            t = tasks[0]
            fill_assign_menu(top, people, t.get("assigned_to") or "",
                             lambda name, t=t: self.assign_requested.emit([t["id"]], name))
            return
        everyone = {t.get("assigned_to") or "" for t in tasks}
        fill_assign_menu(submenu(top, f"All {len(tasks)} tasks"), people,
                         everyone.pop() if len(everyone) == 1 else None,
                         lambda name: self.assign_requested.emit([t["id"] for t in tasks], name))
        top.addSeparator()
        for t in tasks:
            sub = submenu(top, f"{t.get('type', 'Task')}    ({t.get('assigned_to') or 'unassigned'})")
            fill_assign_menu(sub, people, t.get("assigned_to") or "",
                             lambda name, t=t: self.assign_requested.emit([t["id"]], name))

    def _submit_review(self, project_path, task):
        """Same dialog the DCC panels use (no playblast here — that needs the DCC)."""
        from core.dcc.review_submit_qt import open_submit_dialog
        open_submit_dialog(project_path, task["id"], None, parent=self.window(), source="Hub")

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.clicked.emit(self.task_data["id"])

