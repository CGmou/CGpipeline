from PySide6.QtWidgets import QWidget, QVBoxLayout, QStackedWidget, QDialog, QHBoxLayout, QPushButton, QMessageBox, QLabel
from PySide6.QtCore import Signal, Qt
from core.registry import TaskRegistry
from ui.dashboard import Dashboard
from ui.project_sheet import ProjectSheet
from ui.header import Header
from ui.new_task_dialog import NewTaskDialog
from ui.modify_task_dialog import ModifyTaskDialog
from core.utils import build_work_filename, get_latest_version
from core.launcher import launch_dcc
from core.constants import DEFAULT_STATUS
import os

class WorkspaceView(QWidget):
    exit_requested = Signal()
    logout_requested = Signal()

    def __init__(self, project_path, auth_manager, project_id=None):
        super().__init__()
        self.project_path = project_path
        self.project_id = project_id
        self.auth = auth_manager
        self.registry = TaskRegistry(project_path)
        # Per-session only — never persisted, so concurrent users on the same
        # project don't overwrite each other's "MY TASKS" filter.
        self.registry.current_user = self.auth.current_user["username"]
        self.setup_ui()

    def setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.header = Header(self.registry)
        layout.addWidget(self.header)
        self.views = QStackedWidget()
        layout.addWidget(self.views)
        self.dashboard = Dashboard(self.registry)
        self.project_sheet = ProjectSheet(self.registry)
        self.views.addWidget(self.dashboard)
        self.views.addWidget(self.project_sheet)
        # managers (admin / supervisor / lead / project manager / coordinator) see all tasks,
        # create and edit them — core/constants.py MANAGER_ROLES
        if not self.auth.can_manage(): self.dashboard.add_btn.hide()
        self.dashboard.current_role = self.auth.role
        self.header.view_changed.connect(self.switch_view)
        self.header.back_to_hub.connect(self.exit_requested.emit)
        self.header.logout_requested.connect(self.logout_requested.emit)
        self.dashboard.add_btn.clicked.connect(self.on_new_task)
        self.dashboard.modify_requested.connect(self.on_modify_task)
        self.dashboard.start_work_requested.connect(self.on_start_new_work)
        self.dashboard.continue_work_requested.connect(self.on_continue_work)
        self.dashboard.status_change_requested.connect(self.on_status_change)
        self.dashboard.assign_requested.connect(self.assign_tasks)
        self.project_sheet.assign_callback = self.assign_tasks
        self.dashboard.review_queue_requested.connect(
            lambda: getattr(self.window(), "on_open_review_queue", lambda: None)())
        self.refresh_all()

    def refresh_all(self):
        is_admin = self.auth.can_manage()
        self.dashboard.people = self.project_sheet.people = self.auth.users   # for "Assign to"
        self.dashboard.refresh(is_admin=is_admin)
        self.project_sheet.refresh(is_admin=is_admin)

    def _grant(self, usernames):
        """Assigned artists get the project on their Projects page (core/auth.grant_projects)."""
        pid = self.project_id
        if not pid:
            try:   # look it up in the studio's project_index.json (next to the project)
                import json
                want = os.path.normpath(self.project_path)
                with open(os.path.join(os.path.dirname(want), "project_index.json"), encoding="utf-8") as f:
                    pid = next((p.get("id") for p in json.load(f)
                                if os.path.normpath(p.get("path", "")) == want), None)
            except Exception:
                pid = None
        try:
            return self.auth.grant_projects(usernames, pid)
        except Exception as e:
            print(f"MuffinPipeline: couldn't give project access: {e}")
            return []

    def assign_tasks(self, task_ids, username):
        """Quick assign (task card / project sheet "Assign to"): no Edit tasks dialog needed.
        The artist gets a notification."""
        if not self.auth.can_manage():
            QMessageBox.warning(self, "Assign", "Only supervisors, leads and coordinators can assign tasks.")
            return
        from core import notifications
        changed = 0
        for tid in task_ids:
            task = next((t for t in self.registry.tasks if t["id"] == tid), None)
            if not task or (task.get("assigned_to") or "") == username:
                continue
            self.registry.update_task(tid, assigned_to=username)
            changed += 1
            if username:
                try:
                    notifications.add_event(self.project_path, dict(task, assigned_to=username), "assigned",
                                            self.registry.current_user or "", "artist:" + username,
                                            project_name=self.registry.project_name)
                except Exception as e:
                    print(f"MuffinPipeline: assignment notification failed: {e}")
        if changed:
            self._grant([username])
            self.refresh_all()

    def on_status_change(self, task_obj, status):
        """Status picked on a task card. Goes through the review history so it's recorded
        (who / when), notifies the right people and mirrors to Kitsu, like a review action."""
        from core import reviews
        from core.constants import allowed_statuses
        user = self.registry.current_user
        if status not in allowed_statuses(self.auth.role, user, task_obj):
            QMessageBox.warning(self, "Status", f"You can't set '{status}' on this task.")
            return
        if task_obj.get("status") == status:
            return
        latest = reviews.latest_revision(self.project_path, task_obj["id"])
        try:
            reviews.comment(self.project_path, task_obj["id"], user, text="", status=status,
                            rev=latest["rev"] if latest else None)
        except Exception as e:
            QMessageBox.warning(self, "Status", f"Could not change the status:\n{e}")
            return
        self.refresh_all()

    def switch_view(self, view):
        if view == "desk": self.views.setCurrentWidget(self.dashboard)
        else: self.views.setCurrentWidget(self.project_sheet)
        self.refresh_all()

    def on_new_task(self):
        dialog = NewTaskDialog(self.auth, self)
        dialog.add_requested.connect(self.create_tasks_from_data)
        if dialog.exec(): self.create_tasks_from_data(dialog.get_data())

    def create_tasks_from_data(self, data):
        if data["name"] and data["types"]:
            for t_type in data["types"]:
                if self.registry.task_exists(data["name"], t_type): continue
                task = self.registry.add_task(data["name"], data["category"], data["sub_category"], t_type, thumbnail=data.get("thumbnail", ""))
                if task:
                    upd = {"assigned_to": data["assigned_to"]}
                    if data.get("frame_range"): upd["frame_start"], upd["frame_end"] = data["frame_range"]
                    from core.constants import is_single_frame_type, SINGLE_FRAME
                    if is_single_frame_type(t_type):   # asset-style task: one frame
                        upd["frame_start"] = upd["frame_end"] = SINGLE_FRAME
                    self.registry.update_task(task["id"], **upd)
            self._grant([data.get("assigned_to")])
            self.refresh_all()

    def on_modify_task(self, task_id):
        main_task = next((t for t in self.registry.tasks if t["id"] == task_id), None)
        if not main_task: return
        entity_name = main_task["name"]
        def get_current_tasks(): return [t for t in self.registry.tasks if t["name"] == entity_name]
        dialog = ModifyTaskDialog(entity_name, get_current_tasks(), self.auth, self)
        def handle_delete_selected(selected_ids):
            if QMessageBox.question(dialog, "Confirm", "Delete selected tasks?", QMessageBox.Yes|QMessageBox.No) == QMessageBox.Yes:
                for tid in selected_ids: self.registry.delete_task(tid)
                self.refresh_all()
                new_tasks = get_current_tasks()
                if not new_tasks: dialog.accept()
                else: dialog.refresh_tasks(new_tasks)
        def handle_add_type():
            from PySide6.QtWidgets import QInputDialog
            all_types = ["Model", "Texture", "Lookdev", "Rig"] if main_task["category"] == "Assets" else ["Blocking", "Animation", "Layout", "Lighting", "FX", "CFX", "Comp", "Assembly", "Setdress"]
            available = [t for t in all_types if t not in [tk["type"] for tk in get_current_tasks()]]
            if not available: return
            val, ok = QInputDialog.getItem(dialog, "Add Task", "Select Task Type:", available, 0, False)
            if ok:
                nt = self.registry.add_task(entity_name, main_task["category"], main_task["sub_category"], val, thumbnail=main_task.get("thumbnail", ""))
                if main_task.get("frame_start"): self.registry.update_task(nt["id"], frame_start=main_task["frame_start"], frame_end=main_task["frame_end"])
                self.refresh_all(); dialog.refresh_tasks(get_current_tasks())

        def handle_delete_all():
            if QMessageBox.question(dialog, "Confirm", f"Delete ALL tasks for '{entity_name}'?", QMessageBox.Yes|QMessageBox.No) == QMessageBox.Yes:
                for t in get_current_tasks():
                    self.registry.delete_task(t["id"])
                self.refresh_all()
                dialog.accept()

        dialog.delete_selected_requested.connect(handle_delete_selected)
        dialog.add_type_requested.connect(handle_add_type)
        dialog.delete_all_requested.connect(handle_delete_all)
        if dialog.exec():
            data = dialog.get_data()
            for t_data in data["tasks"]:
                self.registry.update_task(t_data["id"], name=data["name"], thumbnail=data["thumbnail"], status=t_data["status"], priority=t_data["priority"], assigned_to=t_data["assigned_to"])
            self._grant([t.get("assigned_to") for t in data["tasks"]])
            self.refresh_all()

    def on_continue_work(self, task_obj):
        # Auto-detect DCC from latest file extension
        _, latest_file = get_latest_version(task_obj["path"])
        if not latest_file:
             # If no file found, this is actually a "Start New" situation
             self.show_dcc_selector(task_obj)
             return
             
        # Robust extension check
        ext = os.path.splitext(latest_file)[1].lower()
        
        if ext == ".blend":
            dcc_name = "Blender"
        elif ext in [".ma", ".mb"]:
            dcc_name = "Maya"
        elif ext in [".hip", ".hipnc", ".hiplc"]:
            dcc_name = "Houdini"
        elif ext == ".nk":
            dcc_name = "Nuke"
        elif ext == ".spp":
            dcc_name = "Painter"
        else:
            # If extension is unknown, show selector
            self.show_dcc_selector(task_obj)
            return

        dcc_exe = self.auth.dcc_paths.get(dcc_name)
        reg_path = os.path.join(self.project_path, "registry.json")
        
        if not dcc_exe or not os.path.exists(dcc_exe):
            QMessageBox.warning(self, "DCC Path Missing", 
                                f"This task was created in {dcc_name}, but the path to {dcc_name} is not configured.\n\n"
                                "Please set it in Settings -> DCC Paths.")
            return

        if not self.versions_ok(dcc_name, dcc_exe):
            return
        success, err = launch_dcc(dcc_name, dcc_exe, task_obj, reg_path, user=self.registry.current_user)
        if success:
            self._log_launch(dcc_name, task_obj)
        if success:
            if task_obj["status"] == DEFAULT_STATUS:
                self.registry.update_task(task_obj["id"], status="Work In Progress")
            self.refresh_all()
        else: 
            QMessageBox.critical(self, "Launch Error", f"Failed to launch {dcc_name}:\n{err}")

    def on_start_new_work(self, task_obj):
        # Check if work already exists in this folder
        _, latest_file = get_latest_version(task_obj["path"])
        
        if latest_file:
            # If work exists, treat it as "Continue" to avoid asking for DCC again
            self.on_continue_work(task_obj)
        else:
            # ONLY ask for DCC if this is truly the first time
            self.show_dcc_selector(task_obj)

    def show_dcc_selector(self, task_obj):
        """Ask the user which DCC to use for a brand-new task (no existing version)."""
        from PySide6.QtWidgets import QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton

        dialog = QDialog(self)
        dialog.setWindowTitle("Select DCC")
        dialog.setMinimumWidth(320)
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel(
            f"Choose a DCC for new task:\n"
            f"  {task_obj.get('name', '')}  —  {task_obj.get('type', '')}"
        ))

        row = QHBoxLayout()
        configured = self.auth.dcc_paths or {}
        for dcc in ("Blender", "Maya", "Houdini", "Nuke", "Painter"):
            btn = QPushButton(dcc)
            if not configured.get(dcc):
                btn.setEnabled(False)
                btn.setToolTip(f"{dcc} path not set — Settings → DCC Paths")
            btn.clicked.connect(lambda checked=False, d=dcc: self.launch_task(d, task_obj, dialog))
            row.addWidget(btn)
        layout.addLayout(row)
        dialog.exec()

    def _log_launch(self, dcc_name, task_obj):
        try:
            from core import activity
            activity.log_event(self.project_path, "launch", self.registry.current_user or "", task_obj, dcc=dcc_name)
        except Exception as e:
            print(f"MuffinPipeline: activity log failed: {e}")

    def versions_ok(self, dcc_name, dcc_exe):
        """Compare this launch with the project's pinned software versions (project card >
        Software). 'warn' asks; 'block' refuses unless you're an admin."""
        from core import versioncheck, ocio
        ok, msg = ocio.check(self.registry.data.get("ocio_config"), self.project_path)
        if not ok and QMessageBox.warning(
                self, "OCIO config", msg + "\n\nThe DCC would open with its own default colour setup. Launch anyway?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return False
        bad = ocio.incompatible(self.registry.data.get("ocio_config"), self.project_path, {dcc_name: dcc_exe})
        if bad and QMessageBox.warning(
                self, "OCIO config",
                f"{dcc_name} uses OCIO {bad[0][1]} and can't read this project's OCIO {bad[0][2]} config: it would open "
                f"with its own default colour setup instead.\n\nPick an OCIO {bad[0][1]} config in the project "
                f"settings. Launch anyway?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return False
        software = self.registry.data.get("software") or {}
        problems = versioncheck.check(dcc_name, dcc_exe, software)
        if not problems:
            return True
        block = self.registry.data.get("version_policy") == "block"
        admin = self.auth.is_admin()
        box = QMessageBox(self)
        box.setWindowTitle("Software version mismatch")
        box.setIcon(QMessageBox.Warning)
        box.setText(f"This project is pinned to other versions than this {dcc_name} launch:")
        box.setInformativeText(versioncheck.describe(problems) + "\n\n"
                               "Point Settings > DCC Paths at the right version, or install the plug-in "
                               "build the project uses." + ("\n\nThis project blocks other versions." if block else ""))
        cancel = box.addButton("Cancel", QMessageBox.RejectRole)
        go = None
        if not block or admin:
            go = box.addButton("Launch anyway (admin)" if block else "Launch anyway", QMessageBox.AcceptRole)
        box.setDefaultButton(cancel)
        box.exec()
        return go is not None and box.clickedButton() is go

    def launch_task(self, dcc_name, task_obj, dialog=None):
        dcc_exe = self.auth.dcc_paths.get(dcc_name)
        reg_path = os.path.join(self.project_path, "registry.json")
        if not dcc_exe:
            target = dialog if dialog else self
            QMessageBox.warning(target, "Not Configured", "Path for " + dcc_name + " is not set in Settings.")
            return
        if not self.versions_ok(dcc_name, dcc_exe):
            return
        success, err = launch_dcc(dcc_name, dcc_exe, task_obj, reg_path, user=self.registry.current_user)
        if success:
            self._log_launch(dcc_name, task_obj)
        if success:
            if task_obj["status"] == DEFAULT_STATUS: self.registry.update_task(task_obj["id"], status="Work In Progress")
            self.refresh_all()
            if dialog: dialog.accept()
        else: 
            target = dialog if dialog else self
            QMessageBox.critical(target, "Error", err)

