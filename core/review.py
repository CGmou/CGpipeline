"""Review: find a task's playable media for the built-in player (ui/review_player.py).

Media search looks under the task's entity: Render/ (where the Maya render
writes <entity>/Render/<task>/v###), Comp/, Playblast(s)/, Review/ and the
task's own folder. Frame sequences are grouped, so a render folder shows up as
one item, not 100 frames.

Pure stdlib (no Qt).
"""

import os
import re


MOVIE_EXT = {".mov", ".mp4", ".mxf", ".avi", ".mkv", ".webm"}
IMAGE_EXT = {".exr", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".dpx", ".tga"}
SEARCH_DIRS = ("Render", "Comp", "Playblast", "Playblasts", "Review")
MAX_DEPTH = 4
_FRAME_RE = re.compile(r"^(.*?)(\d+)(\.[^.]+)$")


# ---- media search -----------------------------------------------------------

def project_of(path):
    """Walk up from a task folder to the project root (the folder with registry.json)."""
    cur = os.path.normpath(path)
    while True:
        if os.path.isfile(os.path.join(cur, "registry.json")):
            return cur
        parent = os.path.dirname(cur)
        if parent == cur:
            return os.path.normpath(path)
        cur = parent


def entity_root(project_path, task):
    """The entity folder a task belongs to (same rule as TaskRegistry.add_task)."""
    clean = (task.get("name") or "").replace(" ", "_")
    if task.get("category") == "Assets":
        return os.path.normpath(os.path.join(project_path, "Assets", task.get("sub_category", ""), clean))
    return os.path.normpath(os.path.join(project_path, "Shots", clean))


def _walk(top, depth=MAX_DEPTH):
    top = os.path.normpath(top)
    base = top.count(os.sep)
    for dirpath, dirs, files in os.walk(top):
        if dirpath.count(os.sep) - base >= depth:
            dirs[:] = []
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        yield dirpath, files


def _scan_dir(dirpath, files, group=True):
    """Sort one folder's files into movie / sequence / image items.

    group=False: every image is its own item (what an artist picks to submit — a still
    must never turn into a "sequence"). group=True: numbered images are grouped, but only
    when the numbers are really a frame range (contiguous-ish). Names that merely end in
    digits — e.g. Windows "Screenshot 2026-11-22 145132.png" — stay single images."""
    items, seqs = [], {}
    for f in files:
        ext = os.path.splitext(f)[1].lower()
        full = os.path.join(dirpath, f)
        if ext in MOVIE_EXT:
            items.append({"kind": "movie", "path": full})
        elif ext in IMAGE_EXT:
            m = _FRAME_RE.match(f) if group else None
            if m:
                key = (m.group(1), len(m.group(2)), m.group(3))
                seqs.setdefault(key, []).append((int(m.group(2)), full))
            else:
                items.append({"kind": "image", "path": full})
    for (prefix, pad, ext), frames in seqs.items():
        frames.sort()
        span = frames[-1][0] - frames[0][0] + 1
        if len(frames) == 1 or span > max(4, 2 * len(frames)):
            items.extend({"kind": "image", "path": fp} for _, fp in frames)
            continue
        items.append({"kind": "sequence", "path": frames[0][1], "dir": dirpath,
                      "prefix": prefix, "pad": pad, "ext": ext,
                      "first": frames[0][0], "last": frames[-1][0],
                      "count": len(frames), "newest": max(os.path.getmtime(p) for _, p in frames)})
    for it in items:
        it.setdefault("newest", os.path.getmtime(it["path"]))
    return items


def label(item, root=""):
    if item["kind"] == "sequence":
        name = f"{item['prefix']}{'#' * item['pad']}{item['ext']}  [{item['first']}-{item['last']}]"
        where = item["dir"]
    else:
        name = os.path.basename(item["path"])
        where = os.path.dirname(item["path"])
    if root:
        try:
            where = os.path.relpath(where, root)
        except ValueError:
            pass
    return f"{name}   —   {where}"


def find_media(project_path, task, include_stills=True, group=True):
    """Reviewable media for a task, newest first. Movies and sequences rank ahead of
    single stills (thumbnails); pass include_stills=False to drop stills entirely,
    group=False to list every image file on its own."""
    root = entity_root(project_path, task)
    tops = [os.path.join(root, d) for d in SEARCH_DIRS]
    if task.get("path"):
        tops.append(task["path"])
    seen_dirs, items = set(), []
    for top in tops:
        if not os.path.isdir(top):
            continue
        for dirpath, files in _walk(top):
            key = os.path.normcase(os.path.normpath(dirpath))
            if key in seen_dirs:
                continue
            seen_dirs.add(key)
            items.extend(_scan_dir(dirpath, files, group))
    if not include_stills:
        items = [i for i in items if i["kind"] != "image"]
    # Prefer shots/renders for the task type in question: a Lighting task's render
    # folder is named after the task, so boost items whose path mentions it.
    tt = (task.get("type") or "").lower()
    def rank(i):
        moving = i["kind"] != "image"
        mentions = bool(tt) and tt in i["path"].lower()
        return (moving, mentions, i["newest"])
    items.sort(key=rank, reverse=True)
    return items


def items_from_paths(paths, group=False):
    """Media items from files or folders.

    group=False (default — what the artist picked): each picked image is exactly that one
    image; movies are movies. group=True: a picked frame of a real frame range returns the
    whole sequence (used for the frames a playblast writes)."""
    items = []
    for p in paths:
        p = os.path.normpath(p)
        if os.path.isdir(p):
            for dirpath, files in _walk(p, depth=2):
                items.extend(_scan_dir(dirpath, files, group))
            continue
        if not os.path.isfile(p):
            continue
        if not group:
            ext = os.path.splitext(p)[1].lower()
            if ext in MOVIE_EXT or ext in IMAGE_EXT:
                items.append({"kind": "movie" if ext in MOVIE_EXT else "image", "path": p,
                              "newest": os.path.getmtime(p)})
            continue
        d, f = os.path.split(p)
        m = _FRAME_RE.match(f)
        hit = None
        for it in _scan_dir(d, os.listdir(d)):
            if it["path"] == p:
                hit = it
            elif it["kind"] == "sequence" and m and it["prefix"] == m.group(1) and it["ext"] == m.group(3):
                hit = it
        if hit:
            items.append(hit)
    return items
