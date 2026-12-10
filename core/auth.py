import os
import json
import hashlib

# Studio data shared by every machine lives in the project root (normally on the NAS):
#   <project root>/.muffin_studio/users.json    accounts, roles, teams, assigned projects
#   <project root>/.muffin_studio/studio.json   studio-wide settings (team list)
# Machine settings (DCC paths, "keep me signed in", last project, dark/light) stay in
# Documents/muffinpipeline_system/settings.json on each PC.
STUDIO_DIR = ".muffin_studio"
STUDIO_ROOT_FILE = "studio_root.txt"    # optional, next to main.py: preset project root for every PC

DEFAULT_USERS = [
    {"username": "admin", "role": "admin", "password": "123"},
    {"username": "artist", "role": "artist", "password": "123", "projects": []},
]


def _atomic_write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=4)
    os.replace(tmp, path)


def _lock(path):
    try:
        from .notifications import _FileLock
        return _FileLock(path)
    except Exception:
        import contextlib
        return contextlib.nullcontext()


def _hide(path):
    """Mark the studio folder hidden on Windows (fewer accidental deletes in Explorer)."""
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.kernel32.SetFileAttributesW(str(path), 0x02)
        except Exception:
            pass


class AuthManager:
    def __init__(self, system_root):
        self.system_root = system_root
        self.local_users_file = os.path.join(system_root, "users.json")
        self.settings_file = os.path.join(system_root, "settings.json")
        self.users = []
        self.current_user = None
        self.settings = self.load_settings()
        self.load_users()

    # ---- where the shared studio data lives ----------------------------------------
    @property
    def project_root(self):
        return (self.settings.get("project_root") or "").strip()

    def studio_state(self):
        """"shared" (project root reachable), "unreachable" (set, but the NAS / folder can't
        be reached) or "unset" (no project root on this PC yet)."""
        root = self.project_root
        if not root:
            return "unset"
        return "shared" if os.path.isdir(root) else "unreachable"

    @property
    def studio_dir(self):
        return os.path.join(self.project_root, STUDIO_DIR) if self.studio_state() == "shared" else None

    @property
    def users_file(self):
        d = self.studio_dir
        return os.path.join(d, "users.json") if d else self.local_users_file

    @property
    def studio_file(self):
        d = self.studio_dir
        return os.path.join(d, "studio.json") if d else None

    def users_are_shared(self):
        return self.studio_dir is not None

    def set_project_root(self, path):
        """Point this PC at the studio's project root and switch to its shared users."""
        self.settings["project_root"] = os.path.normpath(path) if path else ""
        self.save()
        self.load_users()

    # ---- first run (ui/setup_view.py) --------------------------------------------------
    def needs_setup(self):
        """First run on this PC: no studio folder yet (none picked, no studio_root.txt or
        MUFFIN_PROJECT_ROOT) and the setup screen hasn't been finished or skipped."""
        return self.studio_state() == "unset" and not self.settings.get("setup_done")

    @staticmethod
    def studio_users_at(path):
        """Number of accounts in an existing studio at `path` (None if there's no studio there)."""
        f = os.path.join(path or "", STUDIO_DIR, "users.json")
        try:
            with open(f, "r", encoding="utf-8") as fh:
                return len(json.load(fh))
        except (OSError, ValueError, TypeError):
            return None

    def finish_setup(self):
        self.settings["setup_done"] = True
        self.save()

    def join_studio(self, path):
        """Use an existing studio folder (its users already live there)."""
        self.set_project_root(path)
        self.finish_setup()

    def create_studio(self, path, admin, password):
        """Start a new studio at `path` with a single admin account (no default passwords).
        Refuses to touch a folder that already holds a studio."""
        if self.studio_users_at(path) is not None:
            raise ValueError("There's already a studio in this folder: join it instead.")
        os.makedirs(path, exist_ok=True)
        users_file = os.path.join(path, STUDIO_DIR, "users.json")
        with _lock(users_file):
            _atomic_write(users_file, [{"username": admin, "role": "admin", "password": password,
                                        "projects": []}])
        _hide(os.path.join(path, STUDIO_DIR))
        self.set_project_root(path)
        self._seed_studio_settings()
        self.finish_setup()

    def reload(self):
        """Re-read users (another PC may have changed them) — e.g. before showing sign-in."""
        self.load_users()

    # ---- users -------------------------------------------------------------------------
    def _read_users(self, path):
        with open(path, "r", encoding="utf-8") as f:
            users = json.load(f)
        for u in users:
            if "password" not in u:
                u["password"] = "123"
                u.setdefault("projects", [])
        return users

    def load_users(self):
        path = self.users_file
        try:
            if os.path.exists(path):
                self.users = self._read_users(path)
            elif self.users_are_shared():
                # First PC on this project root: seed the shared file from this PC's users
                # (kept as they were locally, so nothing is lost), else the defaults.
                seed = self._read_users(self.local_users_file) if os.path.exists(self.local_users_file) \
                    else [dict(u) for u in DEFAULT_USERS]
                with _lock(path):
                    if not os.path.exists(path):
                        _atomic_write(path, seed)
                        _hide(self.studio_dir)
                self.users = self._read_users(path)
                self._seed_studio_settings()
            else:
                self.users = [dict(u) for u in DEFAULT_USERS]
                _atomic_write(path, self.users)
        except Exception as e:
            print("Error loading users: " + str(e))
            self.users = []
        if self.current_user:   # keep the signed-in user pointing at the fresh record
            self.current_user = next((u for u in self.users
                                      if u["username"] == self.current_user.get("username")), self.current_user)

    def save_users(self):
        """Write the whole list (used after bulk edits such as Kitsu sync)."""
        try:
            with _lock(self.users_file):
                _atomic_write(self.users_file, self.users)
        except Exception as e:
            print("Error saving users: " + str(e))

    def _edit_users(self, change):
        """Lock, re-read (another admin may have just saved), apply `change(users)`, write.
        Returns change()'s result."""
        path = self.users_file
        with _lock(path):
            try:
                if os.path.exists(path):
                    self.users = self._read_users(path)
            except Exception as e:
                print("Error re-reading users: " + str(e))
            result = change(self.users)
            if result is not False:
                _atomic_write(path, self.users)
        if self.current_user:
            self.current_user = next((u for u in self.users
                                      if u["username"] == self.current_user.get("username")), self.current_user)
        return result

    def login(self, username, password, remember=False):
        for user in self.users:
            if user["username"] == username and user["password"] == password:
                self.current_user = user
                self.settings["last_login_method"] = "local"
                self.save_settings(username, password if remember else "", remember)
                return user
        return None

    def add_user(self, username, role, password):
        def change(users):
            if any(u["username"] == username for u in users):
                return False
            users.append({"username": username, "role": role, "password": password, "projects": []})
            return True
        return self._edit_users(change)

    def grant_projects(self, usernames, project_id):
        """Give these users access to a project (it shows on their Projects page). Called when a
        task is assigned to them. Admins see every project anyway; nothing is ever removed here.
        Returns the usernames that were newly given access."""
        names = {n for n in usernames if n}
        if not names or not project_id:
            return []
        added = []

        def change(users):
            for u in users:
                if u["username"] in names and u.get("role") != "admin":
                    projs = u.setdefault("projects", [])
                    if project_id not in projs:
                        projs.append(project_id)
                        added.append(u["username"])
            return bool(added)
        self._edit_users(change)
        return added

    def login_with_kitsu(self, email, full_name, role="artist"):
        """Log in via Kitsu. Finds the local user linked to this Kitsu account
        (by kitsu_email, else by matching username), or creates one, links it,
        sets it as the current user, and returns it."""
        email_l = (email or "").lower()

        def change(users):
            user = next((u for u in users if u.get("kitsu_email", "").lower() == email_l and email_l), None)
            if not user and full_name:
                user = next((u for u in users if u["username"].lower() == full_name.lower()), None)
            if not user:
                username = full_name or (email.split("@")[0] if email else "kitsu_user")
                base, i = username, 1
                while any(u["username"] == username for u in users):
                    i += 1
                    username = f"{base}{i}"
                user = {
                    "username": username, "role": role, "password": "",
                    "projects": [], "kitsu_email": email, "kitsu_name": full_name,
                }
                users.append(user)
            else:
                user["kitsu_email"] = email
                user["kitsu_name"] = full_name
                if role:
                    user["role"] = role
            return user
        user = self._edit_users(change)
        self.current_user = user
        self.settings["last_login_method"] = "kitsu"
        self.save()
        return user

    def update_user(self, username, **kwargs):
        def change(users):
            for user in users:
                if user["username"] == username:
                    user.update(kwargs)
                    return True
            return False
        return self._edit_users(change)

    def delete_user(self, username):
        if username == "admin": return False

        def change(users):
            users[:] = [u for u in users if u["username"] != username]
            return True
        return self._edit_users(change)

    def logout(self):
        self.current_user = None

    def forget_login(self):
        """After an explicit log out: don't sign anyone in automatically next time (the
        username stays filled in; the saved password and Kitsu auto sign-in are dropped)."""
        self.settings["remember"] = False
        self.settings["last_pass"] = ""
        self.settings["last_login_method"] = ""
        self.save()

    def load_settings(self):
        default_settings = {
            "last_user": "",
            "last_pass": "",
            "remember": False,
            "project_root": "",
            "dcc_paths_win": {"Maya": "", "Blender": "", "Houdini": "", "Nuke": ""},
            "dcc_paths_mac": {"Maya": "", "Blender": "", "Houdini": "", "Nuke": ""},
            "dcc_args": {"Nuke": ""},
            "kitsu_host": "",
            "kitsu_email": "",
            "kitsu_pass": "",
            "kitsu_remember": False,
            "last_login_method": "",
        }
        
        if os.path.exists(self.settings_file):
            try:
                with open(self.settings_file, "r") as f:
                    settings = json.load(f)
                    
                    # Migration: if old dcc_paths exists, move it to the correct platform
                    if "dcc_paths" in settings and "dcc_paths_win" not in settings:
                        import platform
                        if platform.system() == "Windows":
                            settings["dcc_paths_win"] = settings.pop("dcc_paths")
                            settings["dcc_paths_mac"] = default_settings["dcc_paths_mac"]
                        else:
                            settings["dcc_paths_mac"] = settings.pop("dcc_paths")
                            settings["dcc_paths_win"] = default_settings["dcc_paths_win"]
                    
                    # Ensure all keys exist
                    for k, v in default_settings.items():
                        if k not in settings:
                            settings[k] = v
                            
                    if not settings.get("project_root"):
                        settings["project_root"] = self._preset_root()
                    return settings
            except: pass
        default_settings["project_root"] = self._preset_root()
        return default_settings

    @staticmethod
    def _preset_root():
        """A project root preset for every PC: MUFFIN_PROJECT_ROOT, or studio_root.txt next to
        main.py (handy when the app itself runs from the NAS). Empty if neither."""
        env = os.environ.get("MUFFIN_PROJECT_ROOT", "").strip()
        if env:
            return env
        f = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), STUDIO_ROOT_FILE)
        try:
            with open(f, "r", encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if line and not line.startswith("#"):
                        return line
        except OSError:
            pass
        return ""

    @property
    def dcc_paths(self):
        import platform
        if platform.system() == "Windows":
            return self.settings.get("dcc_paths_win", {})
        else:
            return self.settings.get("dcc_paths_mac", {})

    @dcc_paths.setter
    def dcc_paths(self, value):
        import platform
        if platform.system() == "Windows":
            self.settings["dcc_paths_win"] = value
        else:
            self.settings["dcc_paths_mac"] = value

    def save_settings(self, username, password, remember):
        try:
            self.settings.update({
                "last_user": username,
                "last_pass": password,
                "remember": remember
            })
            with open(self.settings_file, "w") as f:
                json.dump(self.settings, f, indent=4)
        except: pass

    def save_active_project(self, project_path):
        try:
            self.settings["active_project_path"] = project_path
            # per user too, so the next person to log in doesn't land in someone else's project
            name = (self.current_user or {}).get("username")
            if name:
                self.settings.setdefault("active_project_by_user", {})[name] = project_path
            with open(self.settings_file, "w") as f:
                json.dump(self.settings, f, indent=4)
        except: pass

    def save(self):
        """Persist the current settings dict as-is (used by feature dialogs that
        write their own keys, e.g. Kitsu)."""
        try:
            with open(self.settings_file, "w") as f:
                json.dump(self.settings, f, indent=4)
        except Exception as e:
            print("Error saving settings: " + str(e))

    def is_admin(self):
        return self.current_user and self.current_user.get("role") == "admin"

    # ---- roles (core/constants.py) ------------------------------------------------
    @property
    def role(self):
        return (self.current_user or {}).get("role", "")

    def can_manage(self):
        """See / create / edit all tasks and set any status (managers)."""
        from .constants import can_manage
        return bool(self.current_user) and can_manage(self.role)

    def can_review(self):
        from .constants import can_review
        return bool(self.current_user) and can_review(self.role)

    # ---- teams ----------------------------------------------------------------
    def _studio(self):
        try:
            with open(self.studio_file, "r", encoding="utf-8") as f:
                return json.load(f)
        except (TypeError, OSError, ValueError):
            return {}

    def _seed_studio_settings(self):
        """First PC on a project root: carry this PC's team list into studio.json."""
        if self.studio_file and not os.path.exists(self.studio_file) and self.settings.get("teams"):
            _atomic_write(self.studio_file, {"teams": list(self.settings["teams"])})

    def _set_teams(self, teams):
        if self.studio_file:
            with _lock(self.studio_file):
                data = self._studio()
                data["teams"] = teams
                _atomic_write(self.studio_file, data)
        else:
            self.settings["teams"] = teams
            self.save()

    def teams(self):
        """Studio team names: shared studio.json when the project root is reachable, else
        this PC's settings, defaulting to DEFAULT_TEAMS."""
        from .constants import DEFAULT_TEAMS
        t = self._studio().get("teams") if self.studio_file else None
        t = t or self.settings.get("teams")
        return list(t) if t else list(DEFAULT_TEAMS)

    def add_team(self, name):
        name = (name or "").strip()
        teams = self.teams()
        if not name or name in teams:
            return False
        self._set_teams(teams + [name])
        return True

    def remove_team(self, name):
        teams = self.teams()
        if name not in teams:
            return False
        self._set_teams([t for t in teams if t != name])

        def change(users):
            for u in users:
                if name in (u.get("teams") or []):
                    u["teams"] = [t for t in u["teams"] if t != name]
            return True
        self._edit_users(change)
        return True

