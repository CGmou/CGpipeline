import sys
import os
import time
_T0 = time.perf_counter()
import vendor_path
vendor_path.activate()   # bundled packages in vendor/ (no pip install needed); see vendor_path.py

if os.name == "nt":
    # The hub runs without a console (pythonw). Make every console program it starts —
    # ffmpeg, the Kitsu sync, the local farm queue — run hidden too, instead of flashing a
    # terminal. GUI programs (Maya, Houdini…) ignore this flag.
    import subprocess as _sp
    _popen_init = _sp.Popen.__init__

    def _popen_no_console(self, *args, **kwargs):
        if not kwargs.get("creationflags"):
            kwargs["creationflags"] = 0x08000000   # CREATE_NO_WINDOW
        _popen_init(self, *args, **kwargs)
    _sp.Popen.__init__ = _popen_no_console
import json
import platform
import subprocess
from PySide6.QtWidgets import QApplication, QMainWindow, QStackedWidget, QMessageBox
from PySide6.QtCore import Qt
from core.auth import AuthManager
from core.hub import HubManager
from ui.login_view import LoginView
from ui.project_hub import ProjectHubView
from ui.workspace_view import WorkspaceView
from ui.settings_dialog import ProjectRootDialog, DCCPathsDialog
from ui.notifications_ui import NotificationService, NotificationsDialog, TrayNotifier
from ui.shell import AppShell
from ui import theme
from core import paths

def get_system_root():
    # Also migrates the old cgpipeline_system folder on first run (core/paths.py).
    return paths.system_root()

def bring_to_front(pid):
    """Attempts to bring the existing process window to the front."""
    system = platform.system()
    if system == "Darwin":
        try:
            script = f'tell application "System Events" to set frontmost of every process whose unix id is {pid} to true'
            subprocess.run(["osascript", "-e", script])
        except Exception as e:
            print(f"Failed to focus existing window on macOS: {e}")
    elif system == "Windows":
        try:
            import ctypes
            from ctypes import wintypes

            # Define constants
            SW_RESTORE = 9
            
            def enum_window_callback(hwnd, lparam):
                window_pid = wintypes.DWORD()
                ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(window_pid))
                if window_pid.value == lparam:
                    # If we find ANY window belonging to this PID that is visible
                    if ctypes.windll.user32.IsWindowVisible(hwnd):
                        # Attempt to restore and bring to top
                        ctypes.windll.user32.ShowWindow(hwnd, SW_RESTORE)
                        ctypes.windll.user32.SetForegroundWindow(hwnd)
                        # We don't return False here because a process might have multiple windows (e.g. splash)
                        # but we want to find the "best" one. Usually the first visible one is good.
                        return False 
                return True

            callback_type = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
            callback = callback_type(enum_window_callback)
            ctypes.windll.user32.EnumWindows(callback, pid)
        except Exception as e:
            print(f"Failed to focus existing window on Windows: {e}")

def ensure_single_instance(system_root):
    """
    Ensures only one instance of the app is running.
    Uses a Named Mutex on Windows and a Lock File on macOS.
    """
    lock_file = os.path.join(system_root, "app.lock")
    
    if platform.system() == "Windows":
        try:
            import ctypes
            # Unique name for the mutex
            mutex_name = "Global\\MuffinPipeline_SingleInstance_Mutex"
            # CreateMutexW will return a handle even if it already exists
            kernel32 = ctypes.windll.kernel32
            # Handle to the mutex (we must keep this alive for the duration of the app)
            # We store it on the module level to prevent garbage collection
            global _app_mutex
            _app_mutex = kernel32.CreateMutexW(None, False, mutex_name)
            last_error = kernel32.GetLastError()
            
            # ERROR_ALREADY_EXISTS = 183
            if last_error == 183:
                # Already running! Try to find the PID from the lock file to bring it to front
                if os.path.exists(lock_file):
                    with open(lock_file, "r") as f:
                        try:
                            pid = int(f.read().strip())
                            bring_to_front(pid)
                        except: pass
                return False # Signal to exit
            
            # We are the first instance. Write our PID for others to find.
            with open(lock_file, "w") as f:
                f.write(str(os.getpid()))
            return True
            
        except Exception as e:
            print(f"Windows single instance check error: {e}")
            return True # Fallback to allowing launch
            
    else:
        # macOS / Linux logic (Standard Lock File)
        if os.path.exists(lock_file):
            try:
                with open(lock_file, "r") as f:
                    pid = int(f.read().strip())
                if pid != os.getpid():
                    try:
                        os.kill(pid, 0)
                        bring_to_front(pid)
                        return False
                    except (OSError, ProcessLookupError):
                        pass
            except: pass
            
        with open(lock_file, "w") as f:
            f.write(str(os.getpid()))
        return True

def _setup_log(system_root):
    """Without a console (pythonw) print() goes nowhere: send output and errors to
    <system folder>/hub.log instead (kept under ~1 MB)."""
    if sys.stdout is not None and sys.stderr is not None:
        return
    try:
        path = os.path.join(system_root, "hub.log")
        if os.path.exists(path) and os.path.getsize(path) > 1_000_000:
            os.replace(path, path + ".old")
        f = open(path, "a", encoding="utf-8", buffering=1)
        f.write(f"\n==== {time.strftime('%Y-%m-%d %H:%M:%S')} start ====\n")
        sys.stdout = sys.stderr = f
    except OSError:
        pass


def _splash(app):
    """The Muffin icon, shown the moment Qt is up."""
    try:
        from PySide6.QtWidgets import QSplashScreen
        from PySide6.QtCore import Qt
        pm = theme.app_pixmap(150)
        if pm.isNull():
            return None
        s = QSplashScreen(pm, Qt.WindowStaysOnTopHint)
        s.show()
        app.processEvents()
        return s
    except Exception:
        return None


class MuffinPipelineApp(QMainWindow):
    def __init__(self, system_root):
        super().__init__()
        self.system_root = system_root
        self.lock_file = os.path.join(system_root, "app.lock")
        
        from core.constants import APP_VERSION
        self.setWindowTitle(f"MuffinPipeline v{APP_VERSION}")
        self.resize(1360, 880)
        self.setMinimumSize(1024, 680)

        self.auth = AuthManager(system_root)
        self.hub = HubManager(system_root)
        # One shared Kitsu session for the whole app so connection state is
        # consistent between the Kitsu dialog and the project hub.
        from core.kitsu import KitsuManager
        self.kitsu = KitsuManager()

        # Graphite layout: sign-in page full-window, everything else in the sidebar shell.
        self.root = QStackedWidget()
        self.setCentralWidget(self.root)
        # dark / light: the last mode used on this machine until someone logs in
        theme.set_mode(self.auth.settings.get("ui_mode", "dark"), QApplication.instance())
        self.shell = AppShell()
        self.root.addWidget(self.shell)
        self.workspace_view = None
        self.hub_view = None
        self.current_project = None
        self.setWindowIcon(theme.app_icon())
        self._wire_sidebar()
        self.setup_notifications()

        settings = self.auth.settings
        # Honour the LAST login method so a Kitsu session resumes as the Kitsu user
        # (not the remembered local account).
        if settings.get("last_login_method") == "kitsu":
            if self._try_kitsu_autologin():
                self.enter_app()
            else:
                # Don't silently fall back to a different local account.
                self.show_login()
        elif settings.get("remember") and settings.get("last_user") and settings.get("last_pass"):
            user = self.auth.login(settings["last_user"], settings["last_pass"], remember=True)
            if user:
                self.enter_app()
            else:
                self.show_login()
        else:
            self.show_login()

    def _try_kitsu_autologin(self):
        """Resume a remembered Kitsu session. Returns True on success."""
        s = self.auth.settings
        host, email, pw = s.get("kitsu_host", ""), s.get("kitsu_email", ""), s.get("kitsu_pass", "")
        if not (s.get("kitsu_remember") and host and email and pw):
            return False
        try:
            ok, _ = self.kitsu.connect(host, email, pw)
        except Exception:
            ok = False
        if not ok:
            return False
        self.auth.login_with_kitsu(self.kitsu.email, self.kitsu.user_name, role=self.kitsu.pipeline_role())
        return True

    def enter_app(self):
        """After login: open the DCC's project when launched from a DCC, otherwise
        reopen the last project the user was working on so they don't have to find it
        again. Falls back to the project hub (already shown) when there's nothing valid
        to reopen."""
        mode = self._user_mode()
        if mode != theme.MODE:
            theme.set_mode(mode, QApplication.instance())
            old = self.shell
            self.workspace_view = self.hub_view = self._prev_ws = None
            self.shell = AppShell()
            self.root.addWidget(self.shell)
            self._wire_sidebar()
            self.root.removeWidget(old)
            old.deleteLater()
        self.show_hub()
        user = self.auth.current_user or {}
        from ui.review_player import set_session
        set_session(user.get("username", ""), user.get("role", ""))
        # Scanning every project for notifications can take a moment on a NAS: do it right
        # after the window is on screen instead of before.
        from PySide6.QtCore import QTimer
        QTimer.singleShot(300, self.notif_service.start)
        # Launched from a DCC: open that project's workspace.
        dcc_reg = os.environ.get("CGP_REGISTRY_PATH", "")
        in_dcc = os.environ.get("CGP_IN_DCC", "")
        if in_dcc and dcc_reg and os.path.exists(dcc_reg) and self._can_open(os.path.dirname(dcc_reg)):
            self._open_project_by_path(os.path.normpath(os.path.dirname(dcc_reg)))
            return
        # Normal launch: jump straight back to the last project THIS user worked on,
        # if they can still see it.
        last = ((self.auth.settings.get("active_project_by_user") or {}).get(user.get("username", "")) or "").strip()
        if last and os.path.exists(os.path.join(last, "registry.json")) and self._can_open(last):
            self._open_project_by_path(os.path.normpath(last))

    def _can_open(self, project_path):
        """Admins open anything; everyone else only projects assigned to them."""
        if self.auth.is_admin():
            return True
        assigned = set((self.auth.current_user or {}).get("projects") or [])
        want = os.path.normpath(project_path)
        return any(os.path.normpath(p.get("path", "")) == want and p.get("id") in assigned
                   for p in (self.hub.projects or []))

    def _open_project_by_path(self, project_path):
        """Open the workspace for the project at `project_path`. Uses the matching hub
        entry (to carry its settings, e.g. color management) when available, otherwise
        builds a minimal entry. Stays on the hub if the project no longer exists."""
        if not os.path.isdir(project_path):
            return
        project = None
        try:
            for p in self.hub.projects:
                if os.path.normpath(p.get("path", "")) == project_path:
                    project = p
                    break
        except Exception:
            project = None
        if not project:
            project = {"path": project_path, "name": os.path.basename(project_path)}
        self.on_project_selected(project)

    def closeEvent(self, event):
        if hasattr(self, 'lock_file') and os.path.exists(self.lock_file):
            try: os.remove(self.lock_file)
            except: pass
        super().closeEvent(event)

    def _wire_sidebar(self):
        sb = self.shell.sidebar
        sb.navigate.connect(self.on_nav)
        sb.settings_action.connect(self.on_settings_action)
        sb.project_switch.connect(self.on_project_selected)
        sb.logout.connect(self.on_logout)

    def on_nav(self, key):
        """Sidebar navigation."""
        sb = self.shell.sidebar
        if key == "projects":
            if self.hub_view is None:
                self.show_hub()
            else:
                self.hub_view.refresh()
                self.shell.show_page(self.hub_view)
            sb.set_page("projects")
        elif key in ("tasks", "sheet") and self.workspace_view is not None:
            self.workspace_view.switch_view("desk" if key == "tasks" else "sheet")
            self.shell.show_page(self.workspace_view)
            sb.set_page(key)
        elif key == "review":
            self.on_open_review_queue()
        elif key == "status":
            self.show_status_page()
        elif key == "playlists" and self.current_project:   # Playlists is a tab of the Review window
            self.on_open_review_queue("playlists")
        elif key == "notifications":
            self.show_notifications()
        elif key == "users":
            from ui.user_management_dialog import UserManagementDialog
            UserManagementDialog(self.auth, self).exec()
            self.shell.sidebar.set_user(self.auth.current_user, self.auth.is_admin())

    def _show_tools_menu(self):
        """Production tools for the current project."""
        from PySide6.QtWidgets import QMenu
        from core.constants import can_manage
        sb = self.shell.sidebar
        manager = self.auth.is_admin() or can_manage((self.auth.current_user or {}).get("role"))
        m = QMenu(self)
        m.addAction("Asset Library…", self.open_asset_library)
        m.addAction("Farm Jobs…", self.open_farm_jobs)
        a = m.addAction("Import Edit (EDL / OTIO)…", self.open_editorial)
        a.setEnabled(manager)
        a = m.addAction("Delivery…", self.open_delivery)
        a.setEnabled(manager)
        if not manager:
            m.addSeparator()
            n = m.addAction("Edit import and delivery: supervisors / coordinators")
            n.setEnabled(False)
        b = sb.buttons["tools"]
        m.exec(b.mapToGlobal(b.rect().topRight()))

    def _user_name(self):
        return (self.auth.current_user or {}).get("username", "")

    def open_asset_library(self):
        from ui.asset_library import AssetLibraryDialog
        AssetLibraryDialog(self.current_project["path"], self).exec()

    def open_farm_jobs(self):
        from ui.farm_dialog import open_jobs_window
        open_jobs_window(self.current_project["path"], self)

    def open_editorial(self):
        from ui.editorial_dialog import EditorialDialog
        dlg = EditorialDialog(self.current_project["path"], self._user_name(), self)
        try:
            dlg.fps_spin.setValue(float(self.current_project.get("fps") or 24))
        except Exception:
            pass
        dlg.exec()
        self.on_task_status_changed(self.current_project["path"])   # new shots -> reload the workspace

    def open_delivery(self):
        from ui.delivery_dialog import DeliveryDialog
        DeliveryDialog(self.current_project["path"], self._user_name(), self).exec()

    def _drop_status_page(self):
        page = getattr(self, "status_page", None)
        self.status_page = None
        if page is not None:
            try:
                page.stop_scan()
            except Exception:
                pass
            self.shell.content.removeWidget(page)
            page.deleteLater()

    def show_status_page(self):
        from ui.studio_status import StudioStatusPage
        old = getattr(self, "status_page", None)
        if old is not None:
            try:
                old.stop_scan()
            except Exception:
                pass
            self.shell.content.removeWidget(old)
            old.deleteLater()
        self.status_page = StudioStatusPage(self.hub, self.auth)
        self.shell.show_page(self.status_page)
        self.status_page.refresh()
        self.shell.sidebar.set_page("status")

    def on_settings_action(self, key):
        if key.startswith("mode:"):
            mode = key.split(":", 1)[1]
            if mode == "toggle":
                mode = "light" if theme.MODE == "dark" else "dark"
            self.set_ui_mode(mode)
            return
        if not self.auth.is_admin():   # studio settings are admin-only
            return
        if key == "root":
            self.on_open_root_settings()
            if self.hub_view is not None:
                self.hub_view.refresh()
        elif key == "dcc":
            self.on_open_dcc_settings()
        elif key == "kitsu":
            self.on_open_kitsu()

    # ------------------------------------------------------------------ dark / light
    def _user_mode(self):
        name = (self.auth.current_user or {}).get("username", "")
        return (self.auth.settings.get("ui_mode_by_user") or {}).get(name) or self.auth.settings.get("ui_mode", "dark")

    def set_ui_mode(self, mode, save=True):
        """Switch dark / light (per user, remembered) and rebuild the pages in it."""
        if save:
            s = self.auth.settings
            s["ui_mode"] = mode
            name = (self.auth.current_user or {}).get("username")
            if name:
                s.setdefault("ui_mode_by_user", {})[name] = mode
            self.auth.save()
        if mode == theme.MODE:
            return
        theme.set_mode(mode, QApplication.instance())
        self._rebuild_ui()

    def _rebuild_ui(self):
        """Widgets keep the colours they were built with, so rebuild the shell + pages."""
        on_login = self.root.currentWidget() is getattr(self, "login_view", None)
        project = self.current_project if self.workspace_view is not None else None
        page = None
        if self.workspace_view is not None and self.shell.content.currentWidget() is self.workspace_view:
            page = "sheet" if self.shell.sidebar.buttons["sheet"].isChecked() else "tasks"
        if self.notif_dialog is not None:
            self.notif_dialog.close()
            self.notif_dialog = None
        self._drop_status_page()
        old = self.shell
        self.workspace_view = self.hub_view = self._prev_ws = None
        self.shell = AppShell()
        self.root.addWidget(self.shell)
        self._wire_sidebar()
        if on_login:
            old_login = self.login_view
            self.login_view = self._new_login_view()
            self.root.addWidget(self.login_view)
            self.root.setCurrentWidget(self.login_view)
            old_login.deleteLater()
        else:
            self.show_hub()
            if project:
                self.on_project_selected(project)
                if page == "sheet":
                    self.on_nav("sheet")
            elif page is None and self.hub_view is not None:
                self.shell.sidebar.set_page("projects")
            self._update_counts()
        self.root.removeWidget(old)
        old.deleteLater()

    def _check_current_project(self):
        """The hub was refreshed (a project may have been deleted / hidden / unassigned):
        drop the current project if it's gone, so the sidebar doesn't show a dead one."""
        cur = self.current_project
        if not cur:
            return
        want = os.path.normpath(cur.get("path", ""))
        alive = os.path.isdir(want) and any(os.path.normpath(p.get("path", "")) == want
                                            for p in (self.hub.projects or []))
        sb = self.shell.sidebar
        sb.projects = self._visible_projects()
        if alive and self._can_open(want):
            return
        if self.workspace_view is not None:
            self.shell.content.removeWidget(self.workspace_view)
            self.workspace_view.deleteLater()
        self.workspace_view = self._prev_ws = None
        self.current_project = None
        name = (self.auth.current_user or {}).get("username")
        by_user = self.auth.settings.get("active_project_by_user") or {}
        if name and os.path.normpath(by_user.get(name, "") or "?") == want:
            by_user.pop(name, None)
            self.auth.save()
        sb.set_project(None)
        if self.hub_view is not None:
            self.shell.show_page(self.hub_view)
        sb.set_page("projects")

    def on_logout(self):
        self.auth.logout()
        self.auth.forget_login()   # an explicit log out ends "keep me signed in"
        self._close_session_views()
        self.show_login()

    def _close_session_views(self):
        """Drop everything the previous user had open (workspace, hub, review and
        notification windows) so the next login starts clean and can't see a
        project it isn't assigned to."""
        from PySide6.QtWidgets import QApplication
        for w in QApplication.topLevelWidgets():
            if w is not self and w.isVisible() and w.isWindow() and not w.inherits("QMenu"):
                w.close()
        self._drop_status_page()
        for attr in ("workspace_view", "hub_view", "_prev_ws"):
            w = getattr(self, attr, None)
            if w is not None:
                self.shell.content.removeWidget(w)
                w.deleteLater()
            setattr(self, attr, None)
        self.current_project = None
        sb = self.shell.sidebar
        sb.projects = []
        sb.set_project(None)

    def _visible_projects(self):
        projects = list(self.hub.projects or [])
        if not self.auth.is_admin():
            assigned = set((self.auth.current_user or {}).get("projects") or [])
            projects = [p for p in projects if p.get("id") in assigned]
        return [p for p in projects if not p.get("hidden")]

    def _update_counts(self):
        try:
            from core import reviews
            review = len(reviews.queue([p for p, _ in self.notif_service.project_list()])) \
                if self.auth.can_review() else 0
        except Exception:
            review = 0
        self.shell.set_counts(review=review, notifications=self.notif_service.unread_count())

    def setup_notifications(self):
        """Bell in the menu-bar corner + tray toasts, fed by a polling service
        (ui/notifications_ui.py). Started on login, stopped on logout."""
        self.notif_service = NotificationService(self.hub, self.auth, self)
        self.notif_dialog = None
        self.tray = TrayNotifier(self, self.show_notifications)
        self.notif_service.changed.connect(self._update_counts)   # sidebar badges
        self.notif_service.arrived.connect(self.tray.show)

    def show_notifications(self):
        if self.notif_dialog is None:
            self.notif_dialog = NotificationsDialog(self.notif_service, self)
            self.notif_dialog.task_status_changed.connect(self.on_task_status_changed)
        self.notif_dialog.refresh()
        self.notif_dialog.show()
        self.notif_dialog.raise_()
        self.notif_dialog.activateWindow()

    def on_open_review_queue(self, tab="review"):
        """Sidebar > Review: one window with "To review" (tasks Waiting For Approval across the
        user's projects) and "Playlists" (the current project's)."""
        from ui.review_center import open_review_center
        open_review_center([p for p, _ in self.notif_service.project_list()],
                           self.current_project if self.workspace_view is not None else None, self,
                           on_status_changed=self.on_task_status_changed, tab=tab)

    def on_task_status_changed(self, project_path):
        """A status was changed from the notifications panel: reload the open
        workspace if it's that project, so its in-memory registry isn't stale."""
        ws = getattr(self, "workspace_view", None)
        if ws is not None and os.path.normpath(ws.project_path) == os.path.normpath(project_path):
            try:
                ws.registry.load()
                ws.refresh_all()
            except Exception as e:
                print(f"MuffinPipeline: could not refresh workspace after review: {e}")

    def on_open_root_settings(self):
        dialog = ProjectRootDialog(self.auth, self)
        dialog.exec()

    def on_open_dcc_settings(self):
        dialog = DCCPathsDialog(self.auth, self)
        dialog.exec()

    def on_open_kitsu(self):
        # Imported lazily so the app starts even if gazu isn't installed.
        from ui.kitsu_dialog import KitsuDialog
        dialog = KitsuDialog(self.auth, self.hub, self.kitsu, self)
        dialog.imported.connect(self.on_kitsu_imported)
        dialog.exec()

    def on_kitsu_imported(self):
        # Refresh the hub so newly imported projects appear immediately.
        if hasattr(self, "hub_view"):
            try:
                self.hub_view.refresh()
            except Exception:
                pass

    def show_login(self):
        # End any Kitsu session on logout so the next login starts fresh and the
        # Kitsu dialog doesn't keep showing the previous Kitsu user.
        try:
            self.kitsu.disconnect()
        except Exception:
            pass
        self.notif_service.stop()
        self.shell.set_counts(0, 0)
        if self.notif_dialog is not None:
            self.notif_dialog.close()
            self.notif_dialog = None
        old = getattr(self, "login_view", None)
        self.login_view = self._new_login_view()
        self.root.addWidget(self.login_view)
        self.root.setCurrentWidget(self.login_view)
        self._set_compact(True)
        if self.auth.needs_setup():
            self.resize(max(self.width(), 520), max(self.height(), 640))
        if old is not None:
            old.deleteLater()

    def _new_login_view(self):
        """Sign-in, or on the first run on this PC the setup screen (ui/setup_view.py) that
        chooses / creates the studio folder first."""
        if self.auth.needs_setup():
            from ui.setup_view import SetupView
            v = SetupView(self.auth)
            v.joined.connect(self.show_login)
            v.created.connect(self.on_login_success)
            return v
        v = LoginView(self.auth, self.kitsu)
        v.login_success.connect(self.on_login_success)
        return v

    def _set_compact(self, on):
        """Sign-in shows as a small window; the app opens at its full size."""
        if on == getattr(self, "_compact", None):
            return
        self._compact = on
        if self.isMaximized():
            self.showNormal()
        centre = self.frameGeometry().center() if self.isVisible() else None
        if on:
            self.setMinimumSize(440, 480)
            self.resize(480, 540)
        else:
            self.setMinimumSize(1024, 680)
            self.resize(1360, 880)
        if centre is not None:
            g = self.frameGeometry()
            g.moveCenter(centre)
            self.move(g.topLeft())
        else:
            scr = QApplication.primaryScreen()
            if scr:
                g = self.frameGeometry()
                g.moveCenter(scr.availableGeometry().center())
                self.move(g.topLeft())

    def on_login_success(self, user_data):
        self.enter_app()

    def show_hub(self):
        old = self.hub_view
        self.hub_view = ProjectHubView(self.hub, self.auth, kitsu=self.kitsu)
        self.hub_view.project_selected.connect(self.on_project_selected)
        self.hub_view.projects_changed.connect(self._check_current_project)
        self.shell.show_page(self.hub_view)
        if old is not None:
            self.shell.content.removeWidget(old)
            old.deleteLater()
        self.root.setCurrentWidget(self.shell)
        self._set_compact(False)
        sb = self.shell.sidebar
        sb.set_user(self.auth.current_user, self.auth.is_admin())
        sb.projects = self._visible_projects()
        sb.set_project(self.current_project if self.workspace_view is not None else None)
        sb.set_page("projects")

    def on_project_selected(self, project_data):
        if not self._can_open(project_data.get("path", "")):
            QMessageBox.warning(self, "Project", "You are not assigned to this project.")
            return
        # prefer the hub entry (it carries the thumbnail, fps, colour…)
        want = os.path.normpath(project_data.get("path", ""))
        project_data = next((p for p in (self.hub.projects or [])
                             if os.path.normpath(p.get("path", "")) == want), project_data)
        self.current_project = project_data
        self.auth.save_active_project(project_data["path"])
        self._prev_ws = self.workspace_view
        self.workspace_view = WorkspaceView(project_data["path"], self.auth, project_data.get("id"))
        
        # Sync the project name from the hub (the authoritative source — project_index.json)
        # into the registry, which historically was left at the default "New Project".
        # The header reads the name from the registry, so without this it shows the
        # placeholder even though the hub shows the right name.
        hub_name = project_data.get("name")
        reg_name = self.workspace_view.registry.data.get("project_name", "")
        if hub_name and reg_name != hub_name:
            # Don't clobber a real registry name with the bare folder-name fallback that
            # _open_project_by_path builds when there's no hub entry (those have no "id").
            is_fallback = project_data.get("id") is None
            if not is_fallback or reg_name in ("", "New Project", "Unknown Project"):
                self.workspace_view.registry.data["project_name"] = hub_name
                self.workspace_view.registry.save()
                self.workspace_view.header.project_name.setText(hub_name)

        # Sync color management from hub to registry if needed
        if "color_management" in project_data:
            self.workspace_view.registry.data["color_management"] = project_data["color_management"]
            self.workspace_view.registry.save()
            self.workspace_view.header.color_label.setText(f"[{project_data['color_management']}]")

        # Mirror the project's renderer list so the DCC panels can read it from the registry.
        for key in ("software", "version_policy", "ocio_config"):   # mirrored so the launcher / DCC panels can read them
            if key in project_data and self.workspace_view.registry.data.get(key) != project_data[key]:
                self.workspace_view.registry.data[key] = project_data[key]
                self.workspace_view.registry.save()
        if "renderers" in project_data and self.workspace_view.registry.data.get("renderers") != project_data["renderers"]:
            self.workspace_view.registry.data["renderers"] = project_data["renderers"]
            self.workspace_view.registry.save()
            
        self.workspace_view.exit_requested.connect(lambda: self.on_nav("projects"))
        self.workspace_view.logout_requested.connect(self.on_logout)
        self.workspace_view.header.hide()   # the sidebar is the navigation now
        old = [w for w in (getattr(self, "_prev_ws", None),) if w is not None]
        self.shell.show_page(self.workspace_view)
        for w in old:
            self.shell.content.removeWidget(w)
            w.deleteLater()
        self._prev_ws = self.workspace_view
        self.root.setCurrentWidget(self.shell)
        sb = self.shell.sidebar
        sb.projects = self._visible_projects()
        sb.set_project(project_data)
        sb.set_page("tasks")

if __name__ == "__main__":
    system_root = get_system_root()

    # CRITICAL: Check single instance BEFORE creating QApplication or any Window
    # This prevents "ghost" windows from appearing when launching a second instance.
    if not ensure_single_instance(system_root):
        sys.exit(0)

    if platform.system() == "Windows":
        # own taskbar identity, so Windows shows the Muffin icon instead of Python's
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("MuffinPipeline.Hub")
        except Exception:
            pass
    _setup_log(system_root)
    app = QApplication(sys.argv)
    theme.apply(app)   # Graphite look: fonts, palette, stylesheet (ui/theme.py)
    splash = _splash(app)   # on screen right away while the rest loads

    window = MuffinPipelineApp(system_root)
    
    # Save current app path for DCCs to find
    window.auth.settings["app_main_path"] = os.path.abspath(__file__)
    window.auth.save_settings(window.auth.settings.get("last_user", ""), window.auth.settings.get("last_pass", ""), window.auth.settings.get("remember", False))
    
    window.show()
    if splash is not None:
        splash.finish(window)
    print(f"[muffinpipeline] window shown {time.perf_counter() - _T0:.2f}s after start")
    sys.exit(app.exec())

