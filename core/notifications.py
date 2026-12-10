"""Task-status notifications.

Statuses are written to a project's registry.json from many places — the app's
project sheet, and the Maya / Houdini / Blender publish panels, which edit the
JSON directly. Rather than hook every one of those writers, the app detects
changes by diffing each project's statuses against a snapshot kept next to the
registry, and turns interesting transitions into events:

    -> "Waiting For Approval"   notify reviewers (admin / supervisor)
    -> "Retake" / "Done"        notify the task's assigned artist

Shared state lives in <project>/.pipeline/notifications.json so every machine
looking at the same project drive sees the same events, whichever app instance
spotted the change first. Read/unread is per user and kept locally in the
system folder (core.paths).

Pure stdlib on purpose: no Qt, so it can be tested and reused headless.
"""

import json
import os
import time
import uuid
from datetime import datetime

from . import paths

from .constants import REVIEWER_ROLES   # admin / supervisor / lead
STATUS_WFA = "Waiting For Approval"
ARTIST_STATUSES = ("Retake", "Done")
MAX_EVENTS = 500          # per project; oldest are dropped
LOCK_STALE_SECONDS = 10


def is_reviewer(role):
    return (role or "") in REVIEWER_ROLES


def _store_path(project_path):
    return os.path.join(project_path, ".pipeline", "notifications.json")


class _FileLock:
    """Tiny cross-process lock (O_EXCL lock file) so two app instances on a shared
    drive don't clobber each other's writes. Stale locks are broken after a few
    seconds; on timeout we proceed anyway rather than block the UI."""

    def __init__(self, path, timeout=3.0):
        self.path = path + ".lock"
        self.timeout = timeout
        self.fd = None

    def __enter__(self):
        deadline = time.time() + self.timeout
        while True:
            try:
                self.fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                return self
            except FileExistsError:
                try:
                    if time.time() - os.path.getmtime(self.path) > LOCK_STALE_SECONDS:
                        os.remove(self.path)
                        continue
                except OSError:
                    pass
                if time.time() > deadline:
                    return self
                time.sleep(0.05)
            except OSError:
                return self  # read-only drive etc. — work unlocked

    def __exit__(self, *exc):
        if self.fd is not None:
            os.close(self.fd)
            try:
                os.remove(self.path)
            except OSError:
                pass


def _load_store(project_path):
    try:
        with open(_store_path(project_path), "r") as f:
            data = json.load(f)
            data.setdefault("snapshot", None)
            data.setdefault("events", [])
            return data
    except (OSError, ValueError):
        return {"snapshot": None, "events": []}


def _save_store(project_path, data):
    path = _store_path(project_path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, path)


def _load_registry(project_path):
    try:
        with open(os.path.join(project_path, "registry.json"), "r") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _make_event(task, project_path, project_name, old, new):
    # Who changed it: the app records status_changed_by on update_task; DCC writes
    # don't, so fall back to the assignee (they're the one publishing).
    by = task.get("status_changed_by") or {}
    actor = by.get("user") if by.get("status") == new else ""
    artist = task.get("assigned_to", "")
    if new == STATUS_WFA:
        audience = "reviewers"
        actor = actor or artist
    else:
        audience = "artist:" + artist
    return {
        "id": str(uuid.uuid4()),
        "time": datetime.now().isoformat(timespec="seconds"),
        "project": project_name,
        "project_path": project_path,
        "task_id": task.get("id"),
        "entity": task.get("name", ""),
        "category": task.get("category", ""),
        "sub_category": task.get("sub_category", ""),
        "task_type": task.get("type", ""),
        "from": old,
        "status": new,
        "artist": artist,
        "actor": actor or "",
        "audience": audience,
        "note": task.get("review_note", "") if new == "Retake" else "",
    }


def scan_project(project_path, project_name=""):
    """Diff the project's task statuses against the stored snapshot, record new
    events, and return them. The first scan of a project only seeds the snapshot
    (no flood of events for tasks that were already waiting)."""
    project_path = os.path.normpath(project_path)
    reg = _load_registry(project_path)
    if reg is None:
        return []
    project_name = project_name or reg.get("project_name") or os.path.basename(project_path)
    current = {t["id"]: t for t in reg.get("tasks", []) if t.get("id")}

    with _FileLock(_store_path(project_path)):
        store = _load_store(project_path)
        snap = store["snapshot"]
        new_events = []
        if snap is not None:
            for tid, task in current.items():
                new = task.get("status", "")
                old = snap.get(tid)
                if old is None or old == new:
                    continue  # new task or unchanged
                if new == STATUS_WFA or new in ARTIST_STATUSES:
                    new_events.append(_make_event(task, project_path, project_name, old, new))
        new_snap = {tid: t.get("status", "") for tid, t in current.items()}
        if new_events or new_snap != snap:
            store["snapshot"] = new_snap
            store["events"] = (store["events"] + new_events)[-MAX_EVENTS:]
            try:
                _save_store(project_path, store)
            except OSError as e:
                print(f"MuffinPipeline: could not write notifications for {project_path}: {e}")
                return []
    return new_events


def add_event(project_path, task, kind, actor, audience, text="", rev=None, project_name=""):
    """Record an event that isn't a status transition (those come from scan_project):
    kind "comment" (a note on the review thread) or "revision" (a new submission while
    the task was already waiting). Returns the event."""
    project_path = os.path.normpath(project_path)
    ev = {
        "id": str(uuid.uuid4()),
        "time": datetime.now().isoformat(timespec="seconds"),
        "kind": kind,
        "project": project_name or os.path.basename(project_path),
        "project_path": project_path,
        "task_id": task.get("id"),
        "entity": task.get("name", ""),
        "category": task.get("category", ""),
        "sub_category": task.get("sub_category", ""),
        "task_type": task.get("type", ""),
        "status": task.get("status", ""),
        "artist": task.get("assigned_to", ""),
        "actor": actor or "",
        "audience": audience,
        "note": text,
        "rev": rev,
    }
    with _FileLock(_store_path(project_path)):
        store = _load_store(project_path)
        store["events"] = (store["events"] + [ev])[-MAX_EVENTS:]
        try:
            _save_store(project_path, store)
        except OSError as e:
            print(f"MuffinPipeline: could not write notification for {project_path}: {e}")
    return ev


def _visible_to(event, username, role):
    aud = event.get("audience", "")
    if aud == "reviewers":
        return is_reviewer(role) and event.get("actor") != username
    if aud.startswith("artist:"):
        return aud[len("artist:"):] == username
    return False


def events_for(project_paths, username, role):
    """All events across the given projects that this user should see, newest first."""
    out = []
    for p in project_paths:
        p = os.path.normpath(p)
        if not os.path.isfile(_store_path(p)):
            continue
        out.extend(e for e in _load_store(p)["events"] if _visible_to(e, username, role))
    out.sort(key=lambda e: e.get("time", ""), reverse=True)
    return out


def filter_visible(events, username, role):
    return [e for e in events if _visible_to(e, username, role)]


# ---- per-user read state (local) -------------------------------------------

def _read_path(username):
    safe = "".join(c if c.isalnum() or c in "-_." else "_" for c in (username or "unknown"))
    return paths.system_file(f"notifications_read_{safe}.json")


def read_ids(username):
    try:
        with open(_read_path(username), "r") as f:
            return set(json.load(f))
    except (OSError, ValueError):
        return set()


def mark_read(username, event_ids):
    ids = read_ids(username) | set(event_ids)
    try:
        with open(_read_path(username), "w") as f:
            json.dump(sorted(ids), f)
    except OSError as e:
        print(f"MuffinPipeline: could not save notification read state: {e}")


def describe(event):
    """One-line human text for an event."""
    what = f"{event.get('entity', '?')} · {event.get('task_type', '?')}"
    kind = event.get("kind")
    if kind == "assigned":
        return f"{event.get('actor') or 'A supervisor'} assigned you {what}"
    if kind == "comment":
        return f"{event.get('actor') or 'Someone'} commented on {what}: {event.get('note', '')}"
    if kind == "revision":
        return f"{event.get('actor') or 'An artist'} submitted v{event.get('rev') or '?':0>3} of {what} for review"
    st = event.get("status")
    if st == STATUS_WFA:
        who = event.get("actor") or event.get("artist") or "An artist"
        return f"{who} submitted {what} for approval"
    if st == "Done":
        return f"{what} was approved" + (f" by {event['actor']}" if event.get("actor") else "")
    if st == "Retake":
        text = f"{what} needs a retake" + (f" ({event['actor']})" if event.get("actor") else "")
        return text + (f": {event['note']}" if event.get("note") else "")
    return f"{what} → {st}"
