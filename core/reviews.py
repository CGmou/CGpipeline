"""Task review history — Kitsu-style: every task has a thread of revisions and comments.

    <project>/.pipeline/reviews/<task_id>.json
    {
      "task_id": ..., "entity": ..., "task_type": ...,
      "entries": [
        {"type": "submit",  "rev": 1, "id", "time", "author", "kind": "render|playblast|file",
         "media": [item, ...], "note": "...", "source": "Maya"},
        {"type": "comment", "id", "time", "author", "text", "status": "Retake"|None,
         "rev": 1, "annotations": [{"frame": 1012, "image": "<path>"}]},
        ...
      ]
    }

A "submit" adds a numbered version (v001, v002 …) with the media the artist picked —
a render from the task's Render folder, a playblast, or any file — and by default sets
the task to Waiting For Approval. A "comment" is a note from anyone, optionally with a
status change (Retake / Done …) and drawn-over frames. The review player reads this
thread, so nobody has to dig for footage and the history is kept.

Media paths are stored both absolute and relative to the project so a project moved to
another drive letter still resolves. Small media (movies, stills) are copied into
<entity>/Review/<task_type>/v###/ so a later re-render can't overwrite what was
reviewed; frame sequences in versioned Render/.../v### folders are referenced in place.

Pure stdlib: imported by the app AND inside Maya / Houdini / Blender (with the repo
root on sys.path).
"""

import json
import os
import shutil
import sys
import uuid
from datetime import datetime

from . import review
from . import notifications

STATUS_WFA = "Waiting For Approval"
from .constants import REVIEWER_ROLES  # noqa: E402


# ---- paths ------------------------------------------------------------------

def _store_path(project_path, task_id):
    return os.path.join(project_path, ".pipeline", "reviews", f"{task_id}.json")


def review_dir(project_path, task, rev):
    """<entity>/Review/<task_type>/v###  — where copied/playblasted media for a version go."""
    return os.path.join(review.entity_root(project_path, task), "Review",
                        (task.get("type") or "task").replace(" ", "_"), vlabel(rev))


def vlabel(rev):
    """Display / folder name of a review version: 3 -> 'v003'."""
    try:
        return f"v{int(rev):03d}"
    except (TypeError, ValueError):
        return "v???"


def current_user():
    """Who is submitting: CGP_USER (set by the hub when it launches a DCC), else the
    last logged-in hub user from settings.json."""
    u = os.environ.get("CGP_USER", "").strip()
    if u:
        return u
    try:
        docs = os.path.join(os.path.expanduser("~"), "Documents")
        for folder in ("muffinpipeline_system", "cgpipeline_system"):
            p = os.path.join(docs, folder, "settings.json")
            if os.path.isfile(p):
                with open(p, "r") as f:
                    return json.load(f).get("last_user", "") or ""
    except (OSError, ValueError):
        pass
    return ""


# ---- registry helpers -------------------------------------------------------

def _registry_path(project_path):
    return os.path.join(project_path, "registry.json")


def load_task(project_path, task_id):
    try:
        with open(_registry_path(project_path), "r") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    return next((t for t in data.get("tasks", []) if t.get("id") == task_id), None)


def _set_task_fields(project_path, task_id, user, **fields):
    """Read-modify-write registry.json like the DCC panels do. Records who changed the
    status (status_changed_by) so notifications can name them."""
    path = _registry_path(project_path)
    with open(path, "r") as f:
        data = json.load(f)
    for t in data.get("tasks", []):
        if t.get("id") == task_id:
            if "status" in fields and fields["status"] != t.get("status"):
                t["status_changed_by"] = {"status": fields["status"], "user": user,
                                          "time": datetime.now().isoformat(timespec="seconds")}
            t.update(fields)
            t["updated_at"] = datetime.now().strftime("%Y-%m-%d")
            break
    with open(path, "w") as f:
        json.dump(data, f, indent=4)


# ---- store ------------------------------------------------------------------

def _load(project_path, task_id):
    try:
        with open(_store_path(project_path, task_id), "r", encoding="utf-8") as f:
            data = json.load(f)
            data.setdefault("entries", [])
            return data
    except (OSError, ValueError):
        return {"task_id": task_id, "entries": []}


def _log(project_path, kind, user, task, **details):
    """Activity log (core/activity.py) — never allowed to break a review action."""
    try:
        from . import activity
        activity.log_event(project_path, kind, user, task, **details)
    except Exception as e:
        print(f"MuffinPipeline: activity log failed: {e}")


def _save(project_path, task_id, data):
    path = _store_path(project_path, task_id)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, path)


def _lock(project_path, task_id):
    return notifications._FileLock(_store_path(project_path, task_id))


def _rel(project_path, p):
    try:
        r = os.path.relpath(p, project_path)
        return None if r.startswith("..") else r
    except ValueError:
        return None


def _pack_item(project_path, item):
    """Media item -> stored form (adds project-relative paths)."""
    out = dict(item)
    out["rel_path"] = _rel(project_path, item["path"])
    if item.get("dir"):
        out["rel_dir"] = _rel(project_path, item["dir"])
    return out


def _unpack_item(project_path, item):
    """Stored form -> usable item, re-rooting paths on this machine when needed."""
    it = dict(item)
    if it.get("rel_path") and not os.path.exists(it.get("path", "")):
        it["path"] = os.path.normpath(os.path.join(project_path, it["rel_path"]))
        if it.get("rel_dir"):
            it["dir"] = os.path.normpath(os.path.join(project_path, it["rel_dir"]))
    return it


def history(project_path, task_id):
    """The task's thread: entries oldest-first with media/annotation paths resolved."""
    data = _load(project_path, task_id)
    for e in data["entries"]:
        if e.get("type") == "submit":
            e["media"] = [_unpack_item(project_path, m) for m in e.get("media", [])]
        for a in e.get("annotations", []) or []:
            if a.get("rel_image") and not os.path.exists(a.get("image", "")):
                a["image"] = os.path.normpath(os.path.join(project_path, a["rel_image"]))
    data["entries"].sort(key=lambda e: e.get("time", ""))
    return data


def revisions(project_path, task_id):
    """Submit entries, newest revision first."""
    subs = [e for e in history(project_path, task_id)["entries"] if e.get("type") == "submit"]
    return sorted(subs, key=lambda e: e.get("rev", 0), reverse=True)


def latest_revision(project_path, task_id):
    revs = revisions(project_path, task_id)
    return revs[0] if revs else None


def next_rev(project_path, task_id):
    revs = [e.get("rev", 0) for e in _load(project_path, task_id)["entries"] if e.get("type") == "submit"]
    return (max(revs) if revs else 0) + 1


# ---- picking media ----------------------------------------------------------

def preview_candidates(project_path, task):
    """What an artist can submit without digging: renders / comps / movies found for the
    task, newest first, excluding the Review folder (already-submitted media)."""
    items = review.find_media(project_path, task, group=False)   # every image on its own
    review_root = os.path.join(review.entity_root(project_path, task), "Review")
    key = os.path.normcase(os.path.normpath(review_root)) + os.sep
    return [i for i in items if not os.path.normcase(os.path.normpath(i["path"])).startswith(key)]


def items_from_paths(paths, group=False):
    return review.items_from_paths(paths, group=group)


def _copy_into(item, dest_dir):
    """Copy a movie/still into the revision folder; sequences stay where they are."""
    if item["kind"] == "sequence":
        return item
    os.makedirs(dest_dir, exist_ok=True)
    dst = os.path.join(dest_dir, os.path.basename(item["path"]))
    if os.path.normcase(os.path.abspath(dst)) != os.path.normcase(os.path.abspath(item["path"])):
        shutil.copy2(item["path"], dst)
    new = dict(item)
    new["path"] = dst
    return new


# ---- actions ----------------------------------------------------------------

def submit(project_path, task_id, items, author="", kind="render", note="",
           set_status=STATUS_WFA, source="", copy_small=True, rev=None):
    """Add a revision with the given media. Returns the new entry.

    set_status: status to put the task in (default Waiting For Approval; None = keep).
    rev: pass the number when media was already written into review_dir(rev) (playblast)."""
    project_path = os.path.normpath(project_path)
    task = load_task(project_path, task_id)
    if task is None:
        raise ValueError("Task not found in registry.json")
    if not items:
        raise ValueError("Nothing to submit — pick a render, playblast or file.")
    author = author or current_user() or task.get("assigned_to", "")
    with _lock(project_path, task_id):
        data = _load(project_path, task_id)
        n = rev or (max([e.get("rev", 0) for e in data["entries"] if e.get("type") == "submit"] or [0]) + 1)
        dest = review_dir(project_path, task, n)
        media = [_copy_into(i, dest) if copy_small else i for i in items]
        entry = {
            "type": "submit", "id": str(uuid.uuid4()), "rev": n,
            "time": datetime.now().isoformat(timespec="seconds"),
            "author": author, "kind": kind, "note": note.strip(), "source": source,
            "media": [_pack_item(project_path, m) for m in media],
        }
        data.update({"task_id": task_id, "entity": task.get("name", ""), "task_type": task.get("type", "")})
        data["entries"].append(entry)
        _save(project_path, task_id, data)
    _log(project_path, "submit", author, task, rev=n, ref=entry["id"], dcc=source, note=note)

    was = task.get("status")
    if set_status:
        _set_task_fields(project_path, task_id, author, status=set_status)
        task["status"] = set_status
    # A transition into Waiting For Approval is announced by notifications.scan_project.
    # A resubmission while already waiting isn't a transition, so announce it here.
    if was == STATUS_WFA or not set_status:
        notifications.add_event(project_path, task, "revision", author, "reviewers", note, rev=n)
    # Mirror to Kitsu (if the project is linked): status + note + the media as preview.
    first = entry["media"][0] if entry["media"] else None
    kitsu_push(project_path, task, status=set_status,
               note=f"{vlabel(n)}" + (f" — {note.strip()}" if note.strip() else ""),
               preview=_unpack_item(project_path, first)["path"] if first else None, author=author)
    return entry


def comment(project_path, task_id, author, text="", status=None, rev=None, annotations=None):
    """Add a note to the thread, optionally changing status and attaching drawn frames:
    [{"frame": 1012, "image": png_path, "rev": 2, "media": "name.####.exr",
      "strokes": [["#ff3b3b", 6, [[x, y], ...]], ...]}]
    The strokes are kept so the drawing is redrawn on that frame when anyone reopens the
    version; the PNG is the burned-in copy (also attached on Kitsu). Returns the entry."""
    project_path = os.path.normpath(project_path)
    task = load_task(project_path, task_id)
    if task is None:
        raise ValueError("Task not found in registry.json")
    anns = []
    for a in annotations or []:
        a = dict(a)
        a["rel_image"] = _rel(project_path, a.get("image", ""))
        anns.append(a)
    entry = {
        "type": "comment", "id": str(uuid.uuid4()),
        "time": datetime.now().isoformat(timespec="seconds"),
        "author": author, "text": (text or "").strip(), "status": status or None,
        "rev": rev, "annotations": anns,
    }
    with _lock(project_path, task_id):
        data = _load(project_path, task_id)
        data.update({"task_id": task_id, "entity": task.get("name", ""), "task_type": task.get("type", "")})
        data["entries"].append(entry)
        _save(project_path, task_id, data)
    _log(project_path, "comment", author, task, ref=entry["id"], text=entry["text"], status=status, rev=rev)

    if status and status != task.get("status"):
        fields = {"status": status}
        if status == "Retake":   # older UI (cards, notifications text) reads these
            fields["review_note"] = entry["text"]
            fields["review_images"] = [a["image"] for a in anns]
        _set_task_fields(project_path, task_id, author, **fields)
        # the status transition itself is announced by notifications.scan_project
    elif entry["text"] or anns:
        artist = task.get("assigned_to", "")
        audience = "reviewers" if author == artist else "artist:" + artist
        notifications.add_event(project_path, task, "comment", author, audience,
                                entry["text"] or "(drawing)", rev=rev)
    on = f"{vlabel(rev)}: " if rev else ""
    kitsu_push(project_path, task, status=status if status != task.get("status") else None,
               note=on + (entry["text"] or ("(drawing)" if anns else "")),
               attachments=[a["image"] for a in anns if a.get("image")], author=author)
    return entry


# ---- drawings: one shared file per task, everyone sees everyone's -------------
#
#   <project>/.pipeline/reviews/<task_id>_drawings.json
#   {"frames": {ann_key: {user: {"strokes": [[color, width, [[x, y], ...]], ...],
#                                 "posted": false, "time": iso}}}}
#
# A drawing is saved the moment it's drawn (so another user opening the version sees
# it), owned by whoever drew it. "posted" flips when it's attached to a comment; until
# then the drawer's next comment carries it (burned-in PNG + strokes, also to Kitsu).

def ann_key(rev, media, frame):
    """Identifies one frame of one media item of one version, e.g. '2|shot.png|1'."""
    return f"{rev if rev is not None else '-'}|{media}|{frame}"


def _drawings_path(project_path, task_id):
    return os.path.join(project_path, ".pipeline", "reviews", f"{task_id}_drawings.json")


def load_drawings(project_path, task_id):
    """{ann_key: {user: {"strokes": [...], "posted": bool, "time": iso}}}, with any
    older per-user drafts and comment-only strokes folded in (read-only migration)."""
    try:
        with open(_drawings_path(project_path, task_id), "r", encoding="utf-8") as f:
            frames = json.load(f).get("frames", {})
    except (OSError, ValueError):
        frames = {}
    # older builds: strokes only inside comments, or in per-user draft files
    for e in history(project_path, task_id)["entries"]:
        for a in e.get("annotations", []) or []:
            if a.get("strokes") and not a.get("in_store"):
                k = ann_key(a.get("rev", e.get("rev")), a.get("media", ""), a.get("frame"))
                frames.setdefault(k, {}).setdefault(e.get("author", "?"),
                                                    {"strokes": a["strokes"], "posted": True})
    drafts = os.path.join(project_path, ".pipeline", "reviews", "drafts")
    if os.path.isdir(drafts):
        for fn in os.listdir(drafts):
            if fn.startswith(task_id + "_") and fn.endswith(".json"):
                user = fn[len(task_id) + 1:-5]
                try:
                    with open(os.path.join(drafts, fn), "r", encoding="utf-8") as f:
                        for k, strokes in json.load(f).get("strokes", {}).items():
                            frames.setdefault(k, {}).setdefault(user, {"strokes": strokes, "posted": False})
                except (OSError, ValueError):
                    pass
    return frames


def save_drawing(project_path, task_id, user, key, strokes):
    """Set (or clear, with empty strokes) this user's drawing on one frame. Shared file,
    locked, so several reviewers can draw on the same task."""
    path = _drawings_path(project_path, task_id)
    with notifications._FileLock(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            data = {"frames": {}}
        frame = data.setdefault("frames", {}).setdefault(key, {})
        if strokes:
            frame[user] = {"strokes": strokes, "posted": False,
                           "time": datetime.now().isoformat(timespec="seconds")}
        else:
            frame.pop(user, None)
            if not frame:
                data["frames"].pop(key, None)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.replace(tmp, path)
    # a legacy draft of this user is now superseded by the shared file
    old = _draft_path(project_path, task_id, user)
    if os.path.exists(old):
        try:
            os.remove(old)
        except OSError:
            pass


def mark_posted(project_path, task_id, user, keys):
    path = _drawings_path(project_path, task_id)
    with notifications._FileLock(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            return
        for k in keys:
            entry = data.get("frames", {}).get(k, {}).get(user)
            if entry:
                entry["posted"] = True
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f)


def _draft_path(project_path, task_id, user):
    safe = "".join(c if c.isalnum() or c in "-_." else "_" for c in (user or "unknown"))
    return os.path.join(project_path, ".pipeline", "reviews", "drafts", f"{task_id}_{safe}.json")


# ---- movies from playblast frames ---------------------------------------------

def encode_movie(frame_paths, out_path, fps=24.0, remove_frames=True, burnin=None):
    """Encode a playblast's JPG/PNG frames to an H.264 .mp4 with ffmpeg (if installed).
    Returns the movie path, or None (then the caller keeps the frames).

    burnin: optional dict for core.delivery.burnin_filter (project, shot, task, version,
    artist, date, start_frame ...); start/end frame default to the sequence's range."""
    import subprocess
    frames = sorted(frame_paths or [])
    ff = shutil.which("ffmpeg")
    if not frames or not ff:
        return None
    items = review.items_from_paths([frames[0]], group=True)
    it = items[0] if items else None
    if not it or it["kind"] != "sequence":
        return None
    pattern = os.path.join(it["dir"], f"{it['prefix']}%0{it['pad']}d{it['ext']}")
    vf = "scale=trunc(iw/2)*2:trunc(ih/2)*2,format=yuv420p"
    if isinstance(burnin, dict):
        from . import delivery
        info = dict(burnin)
        info.setdefault("start_frame", it["first"])
        info.setdefault("end_frame", it["last"])
        vf = delivery.burnin_filter(info, fps or 24) + "," + vf
    cmd = [ff, "-y", "-loglevel", "error", "-framerate", str(fps or 24), "-start_number", str(it["first"]),
           "-i", pattern, "-vf", vf,
           "-c:v", "libx264", "-crf", "18", out_path]
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, creationflags=flags)
    except OSError:
        return None
    if r.returncode != 0 or not os.path.exists(out_path):
        print("MuffinPipeline: playblast mp4 encode failed: " + (r.stderr or "")[-300:])
        return None
    if remove_frames:
        for p in frames:
            try:
                os.remove(p)
            except OSError:
                pass
    return out_path


# ---- Kitsu mirror -----------------------------------------------------------

def _kitsu_linked(project_path):
    """True when the project's hub entry carries a Kitsu id (same rule as kitsu_sync)."""
    index = os.path.join(os.path.dirname(os.path.normpath(project_path)), "project_index.json")
    try:
        with open(index, "r") as f:
            for p in json.load(f):
                if os.path.normpath(p.get("path", "")) == os.path.normpath(project_path):
                    return bool(p.get("kitsu_id") or (p.get("kitsu_unlinked") or {}).get("kitsu_id"))
    except (OSError, ValueError):
        pass
    return False


def _system_python():
    """A Python with gazu: this interpreter when it's a plain python, else the system one
    (inside Maya / Houdini / Blender sys.executable is the DCC itself)."""
    exe = os.path.basename(sys.executable or "").lower()
    if exe.startswith("python"):
        return sys.executable
    if os.name == "nt":
        return shutil.which("pythonw") or shutil.which("python") or "python"
    return shutil.which("python3") or shutil.which("python") or "python3"


def kitsu_push(project_path, task, status=None, note="", preview=None, attachments=(), author=""):
    """Fire-and-forget: mirror a review event to Kitsu via core/kitsu_sync.py (system
    Python, saved credentials). No-op when the project isn't Kitsu-linked or
    MUFFIN_NO_KITSU is set. Never raises."""
    if os.environ.get("MUFFIN_NO_KITSU") or not _kitsu_linked(project_path):
        return False
    try:
        import subprocess
        script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "kitsu_sync.py")
        cmd = [_system_python(), script, "--registry", os.path.join(project_path, "registry.json"),
               "--entity", task.get("name", ""), "--category", task.get("category") or "Assets",
               "--task-type", task.get("type", "")]
        if status:
            cmd += ["--status", status]
        if note:
            cmd += ["--comment", note]
        if author:
            cmd += ["--author", author]
        if preview:
            cmd += ["--preview", preview]
        for a in attachments or ():
            cmd += ["--attach", a]
        env = os.environ.copy()
        for var in ("PYTHONHOME", "PYTHONPATH", "PYTHONNOUSERSITE", "PYTHONSTARTUP",
                    "PYTHONEXECUTABLE", "QT_PLUGIN_PATH", "QT_QPA_PLATFORM_PLUGIN_PATH"):
            env.pop(var, None)
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        subprocess.Popen(cmd, env=env, creationflags=flags, close_fds=True)
        return True
    except Exception as e:
        print(f"MuffinPipeline: Kitsu sync not dispatched: {e}")
        return False


QUEUE_FILTERS = ("Waiting For Approval", "All with versions", "Retake", "Done")


def queue(project_paths, show="Waiting For Approval"):
    """Review queue across projects: [(project_path, task, latest_revision_or_None)].

    show: "Waiting For Approval" (default; oldest submission first), "All with versions"
    (every task that has at least one submitted version, newest first, any status), or a
    status name ("Retake", "Done" …) — tasks in that status that have versions."""
    out = []
    for p in project_paths:
        try:
            with open(_registry_path(p), "r") as f:
                tasks = json.load(f).get("tasks", [])
        except (OSError, ValueError):
            continue
        for t in tasks:
            st = t.get("status")
            if show == STATUS_WFA:
                if st == STATUS_WFA:
                    out.append((os.path.normpath(p), t, latest_revision(p, t["id"])))
                continue
            if show != "All with versions" and st != show:
                continue
            if not os.path.isfile(_store_path(p, t["id"])):
                continue
            rev = latest_revision(p, t["id"])
            if rev:
                out.append((os.path.normpath(p), t, rev))
    if show == STATUS_WFA:
        out.sort(key=lambda x: (x[2] or {}).get("time", "9999"))
    else:
        out.sort(key=lambda x: (x[2] or {}).get("time", ""), reverse=True)
    return out
