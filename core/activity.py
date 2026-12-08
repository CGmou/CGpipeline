"""Activity log — who did what, when, to which task — plus studio-wide disk use and workload.

    <project>/.pipeline/activity.jsonl      one JSON object per line, append-only

    {"id": ..., "time": "2026-12-08T14:03:11", "kind": "publish", "user": "bob",
     "host": "WS-07", "project": "Hero", "task_id": ..., "entity": "sh010",
     "task_type": "Lighting", "category": "Shots", "details": {...}}

Writers call log_event() from wherever something happens (a publish, a review submit, a
status change, a DCC launch …). Several machines may append to the same file on a project
drive: each line is ONE write on a handle opened for append-only access (FILE_APPEND_DATA
on Windows, O_APPEND elsewhere), so the OS puts each line at the end of the file atomically
and lines never overwrite or interleave; the reader also skips anything that doesn't parse.
log_event() never raises — logging must not break a publish.

read_events() merges the log with events derived read-only from what the pipeline already
records — the review threads (<project>/.pipeline/reviews/<task_id>.json: submits and
comments) and notifications.json (status changes) — so the feed is useful before any code
calls log_event(). disk_usage() and workload() feed the Studio Status page.

Pure stdlib, no Qt: importable from the app AND inside Maya / Houdini / Blender / Nuke
(with the repo root on sys.path).
"""

import json
import os
import socket
import threading
import time
import uuid
from datetime import datetime, timedelta

LOG_NAME = "activity.jsonl"
MAX_LINE = 8000            # bytes; longer detail values are trimmed so one write stays small
STATUS_MERGE_WINDOW = timedelta(hours=6)

KIND_LABELS = {
    "publish": "Publish", "submit": "Submit", "status": "Status", "comment": "Comment",
    "task_created": "Task created", "task_deleted": "Task deleted", "launch": "Launch",
    "delivery": "Delivery", "farm_submit": "Farm", "edit_import": "Edit import",
}

_write_lock = threading.Lock()     # same-process threads: one writer at a time
_HOST = None


# ---- helpers ----------------------------------------------------------------

def log_path(project_path):
    return os.path.join(project_path, ".pipeline", LOG_NAME)


def _host():
    global _HOST
    if _HOST is None:
        try:
            _HOST = socket.gethostname()
        except Exception:
            _HOST = ""
    return _HOST


def default_user():
    """Who is acting: CGP_USER (set by the hub when it launches a DCC), else the last
    logged-in hub user from settings.json, else the OS login name."""
    u = os.environ.get("CGP_USER", "").strip()
    if u:
        return u
    try:
        docs = os.path.join(os.path.expanduser("~"), "Documents")
        for folder in ("muffinpipeline_system", "cgpipeline_system"):
            p = os.path.join(docs, folder, "settings.json")
            if os.path.isfile(p):
                with open(p, "r") as f:
                    u = json.load(f).get("last_user", "") or ""
                if u:
                    return u
    except Exception:
        pass
    try:
        import getpass
        return getpass.getuser()
    except Exception:
        return ""


def _now():
    return datetime.now().isoformat(timespec="seconds")


def _jsonable(v):
    try:
        json.dumps(v)
        return v
    except (TypeError, ValueError):
        return str(v)


def _task_fields(task):
    """Accept a task dict (from registry.json) or a bare task id."""
    if not task:
        return {}
    if isinstance(task, dict):
        return {"task_id": task.get("id"), "entity": task.get("name", ""),
                "task_type": task.get("type", ""), "category": task.get("category", ""),
                "sub_category": task.get("sub_category", "")}
    return {"task_id": str(task)}


def _project_name(project_path):
    try:
        with open(os.path.join(project_path, "registry.json"), "r") as f:
            return json.load(f).get("project_name") or os.path.basename(project_path)
    except Exception:
        return os.path.basename(os.path.normpath(project_path))


# ---- writing ----------------------------------------------------------------

def _append_windows(path, data):
    """Append with a handle opened for FILE_APPEND_DATA only: Windows then writes every
    WriteFile at the current end of file atomically (also over SMB), so lines from several
    processes / machines never overwrite each other. The CRT's O_APPEND is only a
    seek-then-write and does lose lines under contention."""
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    k32.WriteFile.argtypes = [wintypes.HANDLE, wintypes.LPCVOID, wintypes.DWORD,
                              ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    FILE_APPEND_DATA, SYNCHRONIZE = 0x0004, 0x00100000
    SHARE_ALL = 0x1 | 0x2 | 0x4
    OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL = 4, 0x80
    INVALID = wintypes.HANDLE(-1).value
    h = None
    for attempt in range(20):        # sharing violations are brief (another writer opening)
        h = k32.CreateFileW(path, FILE_APPEND_DATA | SYNCHRONIZE, SHARE_ALL, None,
                            OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL, None)
        if h and h != INVALID:
            break
        err = ctypes.get_last_error()
        if err not in (32, 33):      # ERROR_SHARING_VIOLATION / ERROR_LOCK_VIOLATION
            raise OSError(err, ctypes.FormatError(err), path)
        time.sleep(0.01 * (attempt + 1))
    else:
        raise OSError(32, "activity log is busy", path)
    try:
        written = wintypes.DWORD(0)
        if not k32.WriteFile(h, data, len(data), ctypes.byref(written), None):
            err = ctypes.get_last_error()
            raise OSError(err, ctypes.FormatError(err), path)
    finally:
        k32.CloseHandle(h)


def _append(path, data):
    """One append of `data` (a whole line) to `path`."""
    if os.name == "nt":
        try:
            return _append_windows(path, data)
        except (ImportError, AttributeError):
            pass                     # no ctypes (odd embedded Pythons): fall back below
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_BINARY", 0), 0o666)
    try:
        os.write(fd, data)           # POSIX O_APPEND: atomic per write on local disks
    finally:
        os.close(fd)


def log_event(project_path, kind, user="", task=None, **details):
    """Append one event to <project>/.pipeline/activity.jsonl. Returns the event dict,
    or None if it couldn't be written. Never raises.

    task: the task dict (preferred — the entity/type are stored so the line reads on its
    own even after the task is deleted) or a task id. details: anything JSON-able, e.g.
    version="v003", path=..., dcc="Maya", frames="1001-1100", note=...
    """
    try:
        project_path = os.path.normpath(project_path)
        ev = {"id": str(uuid.uuid4()), "time": _now(), "kind": str(kind or "event"),
              "user": user or default_user(), "host": _host(),
              "project": _project_name(project_path)}
        ev.update(_task_fields(task))
        if details:
            ev["details"] = {str(k): _jsonable(v) for k, v in details.items()}
        line = json.dumps(ev, ensure_ascii=True, separators=(",", ":"))
        if len(line) > MAX_LINE and ev.get("details"):   # keep a single write small
            ev["details"] = {k: (v[:200] + "…" if isinstance(v, str) and len(v) > 200 else v)
                             for k, v in ev["details"].items()}
            line = json.dumps(ev, ensure_ascii=True, separators=(",", ":"))
            if len(line) > MAX_LINE:
                ev["details"] = {"truncated": True}
                line = json.dumps(ev, ensure_ascii=True, separators=(",", ":"))
        data = (line + "\n").encode("ascii")
        path = log_path(project_path)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with _write_lock:
            _append(path, data)
        return ev
    except Exception as e:   # never break the caller
        try:
            print(f"MuffinPipeline: activity log write failed ({kind}): {e}")
        except Exception:
            pass
        return None


# ---- reading ----------------------------------------------------------------

def _read_log(project_path):
    out = []
    try:
        with open(log_path(project_path), "rb") as f:
            for raw in f:
                raw = raw.strip()
                if not raw:
                    continue
                try:
                    ev = json.loads(raw.decode("utf-8", "replace"))
                except ValueError:
                    continue            # half-written / corrupt line: skip it
                if isinstance(ev, dict) and ev.get("time") and ev.get("kind"):
                    ev["source"] = "log"
                    out.append(ev)
    except OSError:
        pass
    return out


def _derived_reviews(project_path, project_name, tasks_by_id):
    out = []
    folder = os.path.join(project_path, ".pipeline", "reviews")
    try:
        names = os.listdir(folder)
    except OSError:
        return out
    for fn in names:
        if not fn.endswith(".json") or fn.endswith("_drawings.json") or "_draft" in fn:
            continue
        try:
            with open(os.path.join(folder, fn), "r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        tid = data.get("task_id") or fn[:-5]
        task = tasks_by_id.get(tid) or {}
        base = {"project": project_name, "task_id": tid,
                "entity": task.get("name") or data.get("entity", ""),
                "task_type": task.get("type") or data.get("task_type", ""),
                "category": task.get("category", ""), "host": "", "source": "review"}
        for e in data.get("entries", []) or []:
            t = e.get("type")
            if t not in ("submit", "comment") or not e.get("time"):
                continue
            ev = dict(base, id=e.get("id") or str(uuid.uuid4()), time=e["time"], kind=t,
                      user=e.get("author", ""))
            d = {}
            if e.get("rev") is not None:
                d["rev"] = e.get("rev")
            if t == "submit":
                if e.get("note"):
                    d["note"] = e["note"]
                if e.get("source"):
                    d["dcc"] = e["source"]
                d["media_kind"] = e.get("kind", "")
            else:
                if e.get("text"):
                    d["text"] = e["text"]
                if e.get("status"):
                    d["status"] = e["status"]
                if e.get("annotations"):
                    d["drawings"] = len(e["annotations"])
            ev["details"] = d
            out.append(ev)
    return out


def _derived_notifications(project_path, project_name):
    try:
        with open(os.path.join(project_path, ".pipeline", "notifications.json"), "r") as f:
            events = json.load(f).get("events", [])
    except (OSError, ValueError, AttributeError):
        return []
    out = []
    for n in events:
        if n.get("kind"):          # "comment" / "revision": the review thread has these
            continue
        if not n.get("status") or not n.get("time"):
            continue
        out.append({"id": n.get("id") or str(uuid.uuid4()), "time": n["time"], "kind": "status",
                    "user": n.get("actor", ""), "host": "", "project": project_name,
                    "task_id": n.get("task_id"), "entity": n.get("entity", ""),
                    "task_type": n.get("task_type", ""), "category": n.get("category", ""),
                    "details": {"from": n.get("from", ""), "status": n.get("status"),
                                "artist": n.get("artist", ""), "note": n.get("note", "")},
                    "source": "notifications"})
    return out


def _parse(t):
    try:
        return datetime.fromisoformat(str(t)[:19])
    except (TypeError, ValueError):
        return None


def _project_entries(project_paths):
    """[(path, name)] from paths or hub project dicts."""
    out, seen = [], set()
    for p in project_paths or []:
        if isinstance(p, dict):
            path, name = p.get("path"), p.get("name")
        else:
            path, name = p, None
        if not path:
            continue
        path = os.path.normpath(path)
        key = os.path.normcase(path)
        if key in seen:
            continue
        seen.add(key)
        out.append((path, name or _project_name(path)))
    return out


def _load_tasks(project_path):
    try:
        with open(os.path.join(project_path, "registry.json"), "r") as f:
            return json.load(f).get("tasks", []) or []
    except (OSError, ValueError, AttributeError):
        return []


def read_events(project_paths, since=None, kinds=None, user=None, limit=500):
    """Activity across projects, newest first.

    project_paths: project folders, or hub project dicts ({"path", "name"}).
    since: datetime or ISO string — only events at/after it. kinds: iterable of kinds.
    user: only this user's events. limit: max events returned (None = all).

    Each event: id, time, kind, user, host, project, project_path, task_id, entity,
    task_type, category, details{}, source ("log" | "review" | "notifications").
    """
    if isinstance(since, datetime):
        since = since.isoformat(timespec="seconds")
    kinds = set(kinds) if kinds else None
    merged = []
    for path, name in _project_entries(project_paths):
        try:
            tasks = {t.get("id"): t for t in _load_tasks(path) if t.get("id")}
            logged = _read_log(path)
            derived = _derived_reviews(path, name, tasks) + _derived_notifications(path, name)
        except Exception as e:     # one bad project must not empty the feed
            print(f"MuffinPipeline: activity read failed for {path}: {e}")
            continue

        # De-duplicate: a logged event may name the review entry it mirrors (ref=...),
        # and the same action seen by two sources lands on the same key.
        refs = {str((e.get("details") or {}).get("ref")) for e in logged if (e.get("details") or {}).get("ref")}
        keys = set()

        def key(e):
            return (e.get("kind"), e.get("task_id"), (e.get("user") or "").lower(), str(e.get("time"))[:16])

        for e in logged:
            keys.add(key(e))

        # A submit / status-comment already says what the status became; drop the
        # notifications' copy of that same transition.
        implied = []   # (task_id, status, time)
        for e in derived:
            d = e.get("details") or {}
            if e["kind"] == "submit":
                implied.append((e.get("task_id"), "Waiting For Approval", _parse(e["time"])))
            elif e["kind"] == "comment" and d.get("status"):
                implied.append((e.get("task_id"), d["status"], _parse(e["time"])))
        logged_status = [(e.get("task_id"), (e.get("details") or {}).get("status"), _parse(e["time"]))
                         for e in logged if e.get("kind") == "status"]

        def implied_by(e):
            st, t = (e.get("details") or {}).get("status"), _parse(e["time"])
            if t is None:
                return False
            for tid, s, it in implied + logged_status:
                if tid == e.get("task_id") and s == st and it is not None \
                        and abs(t - it) <= STATUS_MERGE_WINDOW:
                    return True
            return False

        out = list(logged)
        for e in derived:
            if e["id"] in refs or key(e) in keys:
                continue
            if e["kind"] == "status" and implied_by(e):
                continue
            keys.add(key(e))
            out.append(e)
        for e in out:
            e["project_path"] = path
            e.setdefault("project", name)
            e.setdefault("details", {})
        merged.extend(out)

    res = []
    for e in merged:
        if since and str(e.get("time", "")) < since:
            continue
        if kinds and e.get("kind") not in kinds:
            continue
        if user and (e.get("user") or "") != user:
            continue
        res.append(e)
    res.sort(key=lambda e: str(e.get("time", "")), reverse=True)
    return res[:limit] if limit else res


def describe(event):
    """One-line text, without the actor: 'published v003 of sh010 · Lighting'."""
    d = event.get("details") or {}
    what = event.get("entity") or ""
    if event.get("task_type"):
        what = f"{what} · {event['task_type']}" if what else event["task_type"]
    what = what or "the project"
    kind = event.get("kind", "")
    ver = d.get("version") or (f"v{int(d['rev']):03d}" if isinstance(d.get("rev"), int) else "")
    if kind == "publish":
        return f"published {ver + ' of ' if ver else ''}{what}" + (f" from {d['dcc']}" if d.get("dcc") else "")
    if kind == "submit":
        return f"submitted {ver + ' of ' if ver else ''}{what} for review"
    if kind == "comment":
        st = d.get("status")
        text = d.get("text") or ("(drawing)" if d.get("drawings") else "")
        head = f"set {what} to {st}" if st else f"commented on {what}"
        return head + (f": {text}" if text else "")
    if kind == "status":
        st = d.get("status", "?")
        return f"set {what} to {st}" + (f" (was {d['from']})" if d.get("from") else "")
    if kind == "task_created":
        return f"created {what}"
    if kind == "task_deleted":
        return f"deleted {what}"
    if kind == "launch":
        return f"opened {what}" + (f" in {d['dcc']}" if d.get("dcc") else "")
    if kind == "delivery":
        return f"delivered {what}" + (f" to {d['to']}" if d.get("to") else "")
    if kind == "farm_submit":
        return f"sent {what} to the farm" + (f" ({d['frames']})" if d.get("frames") else "")
    if kind == "edit_import":
        return "imported an edit" + (f" ({d['file']})" if d.get("file") else "") + \
            (f" into {event['entity']}" if event.get("entity") else "")
    label = KIND_LABELS.get(kind, kind.replace("_", " "))
    return f"{label.lower()} · {what}"


# ---- disk usage --------------------------------------------------------------

def _cancelled(cancel):
    if cancel is None:
        return False
    try:
        return cancel.is_set() if hasattr(cancel, "is_set") else bool(cancel())
    except Exception:
        return False


class Cancelled(Exception):
    pass


def _tree_size(top, cancel=None, progress=None):
    """(bytes, files, dirs) of a whole subtree; iterative, no symlink following."""
    total = files = dirs = 0
    stack = [top]
    while stack:
        if _cancelled(cancel):
            raise Cancelled()
        d = stack.pop()
        dirs += 1
        if progress is not None and dirs % 200 == 0:
            progress(d)
        try:
            it = os.scandir(d)
        except OSError:
            continue
        with it:
            for ent in it:
                try:
                    if ent.is_dir(follow_symlinks=False):
                        stack.append(ent.path)
                    elif ent.is_file(follow_symlinks=False):
                        total += ent.stat(follow_symlinks=False).st_size
                        files += 1
                except OSError:
                    pass
    return total, files, dirs


def _node(path, levels, cancel, progress, counter):
    """One reported folder: files directly in it + children. levels(sub) says how many
    more levels to report below `sub` (0 = just sum it up)."""
    node = {"name": os.path.basename(path) or path, "path": path, "size": 0, "files": 0, "children": []}
    if _cancelled(cancel):
        raise Cancelled()
    counter[0] += 1
    if progress is not None:
        progress(path)
    try:
        it = os.scandir(path)
    except OSError:
        return node
    subdirs = []
    with it:
        for ent in it:
            try:
                if ent.is_dir(follow_symlinks=False):
                    subdirs.append(ent.path)
                elif ent.is_file(follow_symlinks=False):
                    node["size"] += ent.stat(follow_symlinks=False).st_size
                    node["files"] += 1
            except OSError:
                pass
    for sub in subdirs:
        if levels(sub) > 0:
            child = _node(sub, levels, cancel, progress, counter)
        else:
            size, files, dirs = _tree_size(sub, cancel, progress)
            counter[0] += dirs
            child = {"name": os.path.basename(sub), "path": sub, "size": size, "files": files, "children": []}
        node["size"] += child["size"]
        node["files"] += child["files"]
        node["children"].append(child)
    node["children"].sort(key=lambda c: c["size"], reverse=True)
    return node


def disk_usage(project_path, depth=2, cancel=None, progress=None):
    """Sizes of a project folder, largest first:

        {"name", "path", "size", "files", "children": [
            {"name": "Assets", ..., "children": [{"name": "Character", ..., "children": [
                {"name": "Hero", "size": ...}]}]},
            {"name": "Shots", ..., "children": [{"name": "sh010", ...}]},
            {"name": "Editorial", ..., "children": [...]},     # other folders: `depth` levels
        ],
         "entities": [{"name": "Assets/Character/Hero", "path", "size", "files"}, ...],
         "scanned_dirs": n, "cancelled": False}

    Assets are always broken down to Assets/<category>/<name> and Shots to Shots/<name>
    (the entities); other top-level folders to `depth` levels (1 = just the folder).
    cancel: threading.Event or a callable returning True to stop early (the result then
    comes back incomplete with "cancelled": True). progress: callable(path) called now and
    then while scanning (from the scanning thread)."""
    project_path = os.path.normpath(project_path)
    counter = [0]
    root_sep = project_path.rstrip("\\/").count(os.sep)

    def levels(p):
        rel = p.rstrip("\\/").count(os.sep) - root_sep     # 1 = top-level folder
        top = os.path.relpath(p, project_path).replace("\\", "/").split("/")[0]
        want = 3 if top == "Assets" else 2 if top == "Shots" else max(1, depth)
        return want - rel

    result = {"name": os.path.basename(project_path), "path": project_path, "size": 0, "files": 0,
              "children": [], "entities": [], "scanned_dirs": 0, "cancelled": False}
    try:
        node = _node(project_path, levels, cancel, progress, counter)
        result.update(node)
    except Cancelled:
        result["cancelled"] = True
    except Exception as e:
        result["error"] = str(e)
    result["scanned_dirs"] = counter[0]
    ents = []
    for top in result["children"]:
        if top["name"] == "Assets":
            for cat in top["children"]:
                for ent in cat["children"]:
                    ents.append({"name": f"Assets/{cat['name']}/{ent['name']}", "path": ent["path"],
                                 "size": ent["size"], "files": ent["files"]})
        elif top["name"] == "Shots":
            for ent in top["children"]:
                ents.append({"name": f"Shots/{ent['name']}", "path": ent["path"],
                             "size": ent["size"], "files": ent["files"]})
    ents.sort(key=lambda e: e["size"], reverse=True)
    result["entities"] = ents
    return result


def format_bytes(n):
    """1536 -> '1.5 KB'; 0 -> '0 B'."""
    try:
        n = float(n or 0)
    except (TypeError, ValueError):
        return "?"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024 or unit == "TB":
            return f"{int(n)} {unit}" if unit == "B" else f"{n:.1f} {unit}" if n < 100 else f"{n:.0f} {unit}"
        n /= 1024.0
    return f"{n:.1f} PB"


# ---- workload ----------------------------------------------------------------

ACTIVE_STATUSES = ("Work In Progress", "Retake")


def workload(project_paths):
    """Per artist, across the given projects, busiest first:

        [{"user": "bob", "total": 7, "counts": {"Todo": 2, "Work In Progress": 3, ...},
          "active": [{"project", "project_path", "task_id", "entity", "task_type",
                      "category", "status", "priority", "updated_at"}, ...]}, ...]

    "active" are the WIP / Retake tasks (Retake first). Unassigned tasks are grouped
    under user "" so the page can show them as "Unassigned"."""
    people = {}
    for path, name in _project_entries(project_paths):
        for t in _load_tasks(path):
            u = t.get("assigned_to") or ""
            if u == "Unknown Artist":
                u = ""
            st = t.get("status") or "Todo"
            p = people.setdefault(u, {"user": u, "total": 0, "counts": {}, "active": []})
            p["total"] += 1
            p["counts"][st] = p["counts"].get(st, 0) + 1
            if st in ACTIVE_STATUSES:
                p["active"].append({"project": name, "project_path": path, "task_id": t.get("id"),
                                    "entity": t.get("name", ""), "task_type": t.get("type", ""),
                                    "category": t.get("category", ""), "status": st,
                                    "priority": t.get("priority", ""),
                                    "updated_at": t.get("updated_at") or t.get("created_at", "")})
    for p in people.values():
        p["active"].sort(key=lambda a: (a["status"] != "Retake", a["project"], a["entity"]))
    return sorted(people.values(),
                  key=lambda p: (p["user"] == "", -len(p["active"]), -p["total"], p["user"].lower()))
