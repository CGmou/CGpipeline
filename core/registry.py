import os
import copy
import json
import uuid
import shutil
from datetime import datetime
from .folder_template import create_asset_structure, create_shot_structure, create_project_base
from .utils import is_safe_subpath
from .constants import DEFAULT_STATUS, LEGACY_STATUS_MIGRATION, is_single_frame_type, SINGLE_FRAME

class _NullLock:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _merge_dict(base, ours, theirs):
    """Field-level 3-way merge: our change wins, otherwise theirs."""
    out = dict(theirs)
    for k in set(ours) | set(base):
        if k in ours and ours.get(k) != base.get(k):
            out[k] = ours[k]                 # we changed / added it
        elif k not in ours and k in base:
            out.pop(k, None)                 # we removed it
    return out


def merge_registry(base, ours, theirs):
    """Merge our in-memory registry into the one on disk. base = what we loaded."""
    base = base or {}
    merged = _merge_dict({k: v for k, v in base.items() if k != "tasks"},
                         {k: v for k, v in ours.items() if k != "tasks"},
                         {k: v for k, v in theirs.items() if k != "tasks"})
    b = {t.get("id"): t for t in base.get("tasks", [])}
    o = {t.get("id"): t for t in ours.get("tasks", [])}
    tasks = []
    seen = set()
    for t in theirs.get("tasks", []):
        tid = t.get("id")
        seen.add(tid)
        if tid in o:
            tasks.append(_merge_dict(b.get(tid, {}), o[tid], t) if tid in b else o[tid])
        elif tid in b:
            continue                         # we deleted it
        else:
            tasks.append(t)                  # added by someone else
    for t in ours.get("tasks", []):
        tid = t.get("id")
        if tid not in seen and tid not in b:
            tasks.append(t)                  # added by us
        # in base but gone from disk: deleted elsewhere — stays deleted unless we edited it
        elif tid not in seen and tid in b and t != b[tid]:
            tasks.append(t)
    merged["tasks"] = tasks
    return merged


class TaskRegistry:
    def __init__(self, root_path):
        self.root_path = os.path.normpath(root_path)
        self.registry_file = os.path.join(self.root_path, "registry.json")
        self.data = {
            "project_name": "New Project",
            "color_management": "ACES 1.3",
            "tasks": []
        }
        # Per-session, not persisted to JSON. Set by the workspace view after login.
        self.current_user = "Unknown Artist"
        self.load()

    def load(self):
        if os.path.exists(self.registry_file):
            try:
                with open(self.registry_file, "r") as f:
                    disk = json.load(f)
                self.data.update(disk)
                self._snapshot = copy.deepcopy(self.data)   # what we read: the base for merging on save
                needs_save = False

                # Legacy cleanup: older registries persisted current_user, which leaked
                # across logins. Strip it from data so it never gets re-saved.
                if "current_user" in self.data:
                    self.data.pop("current_user", None)
                    needs_save = True

                # Ensure color_management exists
                if "color_management" not in self.data:
                    self.data["color_management"] = "ACES 1.3"; needs_save = True

                for task in self.data["tasks"]:
                    if "category" not in task:
                        task["category"] = "Assets"; needs_save = True
                    if "sub_category" not in task:
                        task["sub_category"] = "Legacy"; needs_save = True
                    if "priority" not in task:
                        task["priority"] = "Normal"; needs_save = True
                    # modeling / texture / rig / lookdev tasks are a single frame
                    if is_single_frame_type(task.get("type")) and task.get("frame_start") is None:
                        task["frame_start"] = task["frame_end"] = SINGLE_FRAME; needs_save = True

                    # Migrate legacy status names to the Kitsu-aligned vocabulary.
                    st = task.get("status")
                    if st in LEGACY_STATUS_MIGRATION:
                        task["status"] = LEGACY_STATUS_MIGRATION[st]; needs_save = True
                    elif not st:
                        task["status"] = DEFAULT_STATUS; needs_save = True

                    # Cross-platform fix: resolve absolute paths from other systems
                    old_path = task.get("path", "")
                    if old_path and not os.path.exists(old_path):
                        parts = old_path.replace("\\", "/").split("/")
                        for marker in ["Assets", "Shots"]:
                            if marker in parts:
                                idx = parts.index(marker)
                                rel_path = os.path.join(*parts[idx:])
                                new_path = os.path.normpath(os.path.join(self.root_path, rel_path))
                                if os.path.exists(new_path):
                                    task["path"] = new_path
                                    needs_save = True
                                break
                if needs_save: self.save()
            except Exception as e:
                print("Error loading registry: " + str(e))
        else:
            create_project_base(self.root_path)
            self.save()

    @property
    def tasks(self): return self.data.get("tasks", [])
    @property
    def project_name(self): return self.data.get("project_name", "Unknown Project")

    def save(self):
        """Save without clobbering anyone else's changes.

        The hub keeps a registry in memory for a long time while DCC panels, other hubs
        and Kitsu sync write the same file. So: lock, re-read the file, keep every field
        WE changed since we loaded (vs. the snapshot) and take everything else from disk —
        tasks added or edited elsewhere survive, tasks we deleted stay deleted — then write
        atomically (temp file + replace) so nobody ever reads half a file."""
        if not os.path.exists(self.root_path): os.makedirs(self.root_path)
        try:
            from .notifications import _FileLock
        except Exception:
            _FileLock = None
        try:
            lock = _FileLock(self.registry_file) if _FileLock else _NullLock()
            with lock:
                disk = None
                snap = getattr(self, "_snapshot", None)
                if snap is not None and os.path.exists(self.registry_file):
                    try:
                        with open(self.registry_file, "r") as f:
                            disk = json.load(f)
                    except (OSError, ValueError):
                        disk = None
                merged = merge_registry(snap, self.data, disk) if disk is not None else self.data
                tmp = self.registry_file + ".tmp"
                with open(tmp, "w") as f:
                    json.dump(merged, f, indent=4)
                os.replace(tmp, self.registry_file)
                if merged is not self.data:
                    self.data.clear()
                    self.data.update(merged)
                self._snapshot = copy.deepcopy(self.data)
        except Exception as e:
            print("Error saving registry: " + str(e))

    def _log(self, kind, task, **details):
        try:
            from . import activity
            activity.log_event(self.root_path, kind, self.current_user or "", dict(task), **details)
        except Exception as e:
            print(f"MuffinPipeline: activity log failed: {e}")

    def task_exists(self, name, task_type):
        for t in self.tasks:
            if t["name"] == name and t["type"] == task_type: return True
        return False

    def add_task(self, name, category, sub_category, task_type, thumbnail=""):
        if self.task_exists(name, task_type): return None
        task_id = str(uuid.uuid4())
        clean_name = name.replace(" ", "_")
        entity_rel_path = ""
        if category == "Assets":
            entity_rel_path = os.path.join("Assets", sub_category, clean_name)
        else:
            entity_rel_path = os.path.join("Shots", clean_name)
        entity_full_path = os.path.normpath(os.path.join(self.root_path, entity_rel_path))

        if category == "Assets": create_asset_structure(entity_full_path)
        else: create_shot_structure(entity_full_path)

        dept_map = {
            "Model": "Model/_wip", "Texture": "Textures/_wip", "Lookdev": "Lookdev/_wip",
            "Rig": "Rig/_wip", "Animation": "Anim", "Blocking": "Blocking",
            "Lighting": "Lgt", "FX": "Vfx", "Comp": "Comp",
            "Layout": "Layout", "CFX": "Cfx/_wip", "Assembly": "Assembly", "Setdress": "Layout"
        }
        dept_sub = dept_map.get(task_type, "")
        task_path = os.path.normpath(os.path.join(entity_full_path, dept_sub))
        os.makedirs(task_path, exist_ok=True)

        task = {
            "id": task_id, "name": name, "category": category, "sub_category": sub_category,
            "type": task_type, "path": task_path, "thumbnail": thumbnail,
            "status": DEFAULT_STATUS, "priority": "Normal", "assigned_to": self.current_user,
            "created_at": datetime.now().isoformat()
        }
        if is_single_frame_type(task_type):   # modeling / texture / rig / lookdev: one frame
            task["frame_start"] = task["frame_end"] = SINGLE_FRAME
        self.data["tasks"].append(task)
        self.save()
        self._log("task_created", task)
        return task

    def update_task(self, task_id, **kwargs):
        for task in self.data["tasks"]:
            if task["id"] == task_id:
                # Remember who set the status so notifications can name them
                # (core/notifications.py). DCC publishes write the JSON directly and
                # don't set this; the notification then falls back to the assignee.
                if "status" in kwargs and kwargs["status"] != task.get("status"):
                    task["status_changed_by"] = {"status": kwargs["status"], "user": self.current_user,
                                                 "time": datetime.now().isoformat(timespec="seconds")}
                    self._log("status", task, status=kwargs["status"], **{"from": task.get("status")})
                task.update(kwargs)
                task["updated_at"] = datetime.now().strftime("%Y-%m-%d")
                self.save()
                return True
        return False

    def delete_task(self, task_id):
        target_task = next((t for t in self.data["tasks"] if t["id"] == task_id), None)
        if not target_task: return False
        
        task_path = target_task.get("path")
        entity_name = target_task.get("name")
        category = target_task.get("category")
        
        self._log("task_deleted", target_task)
        # Remove from registry first
        self.data["tasks"] = [t for t in self.data["tasks"] if t["id"] != task_id]
        
        # Check if any other tasks for this entity still exist
        remaining = [t for t in self.data["tasks"] if t.get("name") == entity_name]
        
        try:
            if not remaining:
                # If no tasks left, delete the entire entity folder
                if category == "Assets":
                    # task_path is .../Asset/Model/_wip -> entity_root is .../Asset
                    entity_root = os.path.dirname(os.path.dirname(task_path))
                else:
                    # task_path is .../Shot/Lighting -> entity_root is .../Shot
                    entity_root = os.path.dirname(task_path)

                if not is_safe_subpath(entity_root, self.root_path):
                    print(f"MuffinPipeline Error: Refusing to delete entity folder outside project root: {entity_root}")
                elif os.path.exists(entity_root):
                    shutil.rmtree(entity_root)
                    print(f"MuffinPipeline: Deleted entity folder: {entity_root}")
            else:
                # Just delete the specific task wip folder
                if not is_safe_subpath(task_path, self.root_path):
                    print(f"MuffinPipeline Error: Refusing to delete task folder outside project root: {task_path}")
                elif os.path.exists(task_path):
                    shutil.rmtree(task_path)
                    print(f"MuffinPipeline: Deleted task folder: {task_path}")
        except Exception as e:
            print(f"MuffinPipeline Error: Failed to remove task folders: {e}")
            
        self.save()
        return True

