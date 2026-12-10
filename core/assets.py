"""Published-asset versions, scene inventory and "where is this asset used".

Publishing still writes the live file the pipeline has always used
(<entity>/Publish/crate_mdl.abc, Shots/<shot>/Anim/cache/…), so existing loaders keep
working. On top of that every publish now:

  * keeps a numbered copy:   <Publish>/.versions/<stem>_v003<ext>
  * appends to a ledger:     <Publish>/publishes.json
        {"files": {"crate_mdl.abc": [{"version": 3, "path": ".versions/...", "time",
                                      "user", "task_id", "task_type", "source", "md5"}, …]}}

A scene can load either the live file ("always latest") or a numbered copy (pinned).
`inventory_*()` lists what the open scene loaded from Publish folders and whether a newer
version exists; `update_*()` re-points a reference / file parameter to the newest copy.
`record_usage()` remembers which shot tasks use which asset, so the hub can answer
"which shots use this model?".

Pure stdlib; DCC modules imported lazily. Relative imports only (Nuke).
"""

import hashlib
import json
import os
import re
import shutil
import threading
from datetime import datetime

LEDGER = "publishes.json"
VERSIONS = ".versions"
_lock = threading.Lock()
_VER_RX = re.compile(r"^(?P<stem>.+)_v(?P<ver>\d{3,})(?P<ext>\.[^.]+)$")


def _now():
    return datetime.now().isoformat(timespec="seconds")


def _md5(path, chunk=1 << 20):
    h = hashlib.md5()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(chunk), b""):
            h.update(b)
    return h.hexdigest()


def _load(pub_dir):
    try:
        with open(os.path.join(pub_dir, LEDGER), "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {"files": {}}
    except (OSError, ValueError):
        return {"files": {}}


def _save(pub_dir, data):
    path = os.path.join(pub_dir, LEDGER)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1)
    os.replace(tmp, path)


def _file_lock(pub_dir):
    try:
        from .notifications import _FileLock
        return _FileLock(os.path.join(pub_dir, LEDGER))
    except Exception:
        return _lock


# ----------------------------------------------------------------------------- publishing
def record_publish(files, user="", task=None, source=""):
    """Call right after a publish wrote `files` (live paths). Snapshots each into
    .versions/ and adds a ledger row. Returns {live_path: version}. Never raises."""
    out = {}
    for live in files or []:
        try:
            if not os.path.isfile(live):
                continue
            pub_dir, name = os.path.split(os.path.normpath(live))
            stem, ext = os.path.splitext(name)
            with _file_lock(pub_dir):
                data = _load(pub_dir)
                rows = data.setdefault("files", {}).setdefault(name, [])
                digest = _md5(live)
                if rows and rows[-1].get("md5") == digest:
                    out[live] = rows[-1]["version"]   # republished identical file: same version
                    continue
                ver = (rows[-1]["version"] if rows else 0) + 1
                # flat (.versions/<stem>_v003.ext): a sub-folder per file repeated long names
                # (texture exports) and could pass Windows' 260-character path limit
                rel = os.path.join(VERSIONS, f"{stem}_v{ver:03d}{ext}")
                dest = os.path.join(pub_dir, rel)
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                shutil.copy2(live, dest)
                rows.append({"version": ver, "path": rel.replace("\\", "/"), "time": _now(), "user": user,
                             "task_id": (task or {}).get("id"), "task_type": (task or {}).get("type"),
                             "entity": (task or {}).get("name"), "source": source, "md5": digest})
                _save(pub_dir, data)
                out[live] = ver
        except Exception as e:   # versioning must never break a publish
            print(f"MuffinPipeline: could not version {live}: {e}")
    return out


def record_folder(pub_dir, since, **kw):
    """Version every file in pub_dir modified at/after `since` (a time.time())."""
    files = []
    if os.path.isdir(pub_dir):
        for f in os.listdir(pub_dir):
            p = os.path.join(pub_dir, f)
            if os.path.isfile(p) and f != LEDGER and not f.endswith(".tmp") and os.path.getmtime(p) >= since - 1:
                files.append(p)
    return record_publish(files, **kw)


def versions(live_path):
    """Ledger rows of a published file, oldest first (each with an absolute "abs" path)."""
    pub_dir, name = os.path.split(os.path.normpath(live_path))
    rows = _load(pub_dir).get("files", {}).get(name, [])
    for r in rows:
        r["abs"] = os.path.normpath(os.path.join(pub_dir, r["path"]))
    return rows


def resolve(path):
    """(live_path, version_or_None) for a loaded path: a .versions copy maps back to its
    live file and number; a live file returns version None ("always latest")."""
    p = os.path.normpath(path)
    parts = p.replace("\\", "/").split("/")
    if VERSIONS in parts:
        i = parts.index(VERSIONS)
        pub_dir = os.path.normpath("/".join(parts[:i]))
        m = _VER_RX.match(parts[-1])
        if m:
            return os.path.join(pub_dir, m.group("stem") + m.group("ext")), int(m.group("ver"))
    return p, None


def latest(live_path):
    rows = versions(live_path)
    return rows[-1] if rows else None


def status(path):
    """{"live", "loaded_version", "latest_version", "state": latest|outdated|live|untracked}"""
    live, ver = resolve(path)
    last = latest(live)
    st = {"path": os.path.normpath(path), "live": live, "loaded_version": ver,
          "latest_version": last["version"] if last else None, "latest_path": last["abs"] if last else None}
    if not last:
        st["state"] = "untracked"
    elif ver is None:
        st["state"] = "live"           # follows the live file, so always the newest publish
    else:
        st["state"] = "latest" if ver >= last["version"] else "outdated"
    return st


def is_published_path(path):
    p = os.path.normpath(path or "").replace("\\", "/").lower()
    return "/publish/" in p or "/cache/" in p


# ----------------------------------------------------------------------------- usage index
def _usage_path(project_path):
    return os.path.join(project_path, ".pipeline", "asset_usage.json")


def record_usage(project_path, task, paths):
    """Remember that `task` (a shot/asset task dict) uses these published files."""
    if not project_path or not task:
        return
    try:
        path = _usage_path(project_path)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with _file_lock(os.path.dirname(path)):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except (OSError, ValueError):
                data = {}
            key = task.get("id")
            data[key] = {"entity": task.get("name"), "type": task.get("type"), "category": task.get("category"),
                         "time": _now(),
                         "uses": sorted({os.path.relpath(resolve(p)[0], project_path).replace("\\", "/")
                                         for p in paths if p})}
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=1)
            os.replace(tmp, path)
    except Exception as e:
        print(f"MuffinPipeline: could not record asset usage: {e}")


def used_by(project_path, live_path):
    """Tasks whose last publish loaded this published file."""
    try:
        with open(_usage_path(project_path), "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return []
    rel = os.path.relpath(os.path.normpath(live_path), project_path).replace("\\", "/")
    return [dict(v, task_id=k) for k, v in data.items() if rel in v.get("uses", [])]


PAINTER_MESH_EXT = (".fbx", ".usd", ".usda", ".usdc", ".obj", ".gltf", ".glb", ".dae", ".ply")


def find_model_publish(project_path, task, exts=PAINTER_MESH_EXT):
    """Newest published model file of a task's asset (Assets/<cat>/<asset>/Publish), in one of
    `exts`, preferring model publishes (…_mdl…) and FBX/USD. None if there's none."""
    pub = os.path.join(project_path, "Assets", task.get("sub_category") or "", task.get("name") or "", "Publish")
    if not os.path.isdir(pub):
        return None
    rank = {e: i for i, e in enumerate(exts)}
    files = [f for f in os.listdir(pub) if os.path.splitext(f)[1].lower() in rank and os.path.isfile(os.path.join(pub, f))]
    if not files:
        return None
    files.sort(key=lambda f: ("_mdl" not in f.lower() and "_model" not in f.lower(),
                              rank[os.path.splitext(f)[1].lower()],
                              -os.path.getmtime(os.path.join(pub, f))))
    return os.path.join(pub, files[0])


def library(project_path):
    """Every published file under Assets/*/*/Publish: [{asset, category, file, live, versions}]."""
    out = []
    root = os.path.join(project_path, "Assets")
    if not os.path.isdir(root):
        return out
    for cat in sorted(os.listdir(root)):
        cdir = os.path.join(root, cat)
        if not os.path.isdir(cdir):
            continue
        for asset in sorted(os.listdir(cdir)):
            pub = os.path.join(cdir, asset, "Publish")
            if not os.path.isdir(pub):
                continue
            ledger = _load(pub).get("files", {})
            for f in sorted(os.listdir(pub)):
                p = os.path.join(pub, f)
                if not os.path.isfile(p) or f == LEDGER or f.endswith(".tmp"):
                    continue
                rows = ledger.get(f, [])
                out.append({"asset": asset, "category": cat, "file": f, "live": p, "versions": rows,
                            "latest": rows[-1]["version"] if rows else None,
                            "modified": os.path.getmtime(p)})
    return out


# ----------------------------------------------------------------------------- inventory
def inventory(dcc):
    """[{"node", "path", "kind", **status}] for published files loaded in the open scene."""
    fn = {"Maya": _inv_maya, "Houdini": _inv_houdini, "Blender": _inv_blender, "Nuke": _inv_nuke}.get(dcc)
    rows = []
    for node, path, kind in (fn() if fn else []):
        if not path or not is_published_path(path):
            continue
        st = status(path)
        st.update(node=node, kind=kind)
        rows.append(st)
    return rows


def update(dcc, row, version=None):
    """Re-point one inventory row to `version` (default newest) — a numbered copy."""
    live = row["live"]
    rows = versions(live)
    if not rows:
        return False
    target = rows[-1] if version is None else next((r for r in rows if r["version"] == version), None)
    if not target:
        return False
    new = target["abs"]
    {"Maya": _set_maya, "Houdini": _set_houdini, "Blender": _set_blender, "Nuke": _set_nuke}[dcc](row, new)
    return True


def _inv_maya():
    from maya import cmds
    out = []
    for ref in cmds.file(q=True, reference=True) or []:
        try:
            node = cmds.referenceQuery(ref, referenceNode=True)
        except RuntimeError:
            continue
        out.append((node, ref.split("{")[0], "reference"))
    for n in cmds.ls(type="AlembicNode") or []:
        out.append((n, cmds.getAttr(n + ".abc_File") or "", "alembic"))
    for n in cmds.ls(type="aiStandIn") or []:
        out.append((n, cmds.getAttr(n + ".dso") or "", "standin"))
    return out


def _set_maya(row, new):
    from maya import cmds
    if row["kind"] == "reference":
        cmds.file(new, loadReference=row["node"])
    elif row["kind"] == "alembic":
        cmds.setAttr(row["node"] + ".abc_File", new, type="string")
    elif row["kind"] == "standin":
        cmds.setAttr(row["node"] + ".dso", new, type="string")


_HOU_PARMS = ("file", "fileName", "filename", "filepath1", "abcfilename", "filepath", "sopoutput")


def _inside_locked_hda(node):
    try:
        return node.isInsideLockedHDA()
    except Exception:
        return False


def _inv_houdini():
    import hou
    out, seen = [], set()
    for parm, path in hou.fileReferences():
        if parm is None or not path:
            continue
        n = parm.node()
        if n.type().category().name() in ("Driver",):
            continue   # ROP outputs are written, not loaded
        if _inside_locked_hda(n):
            continue   # e.g. the Reference LOP inside an Asset Reference: its own parm is listed
        seen.add(parm.path())
        out.append((parm.path(), parm.evalAsString(), "parm"))
    # Solaris: Reference / Sublayer LOP file paths aren't in hou.fileReferences()
    lops = [n for n in hou.node("/").allSubChildren() if n.type().category().name() == "Lop"]
    for n in lops:
        if _inside_locked_hda(n):
            continue
        for parm in n.parms():
            if parm.name().startswith("filepath") and parm.path() not in seen:
                try:
                    if parm.parmTemplate().type() != hou.parmTemplateType.String:
                        continue
                    value = parm.evalAsString()
                except Exception:
                    continue
                if value:
                    seen.add(parm.path())
                    out.append((parm.path(), value, "parm"))
    return out


def _set_houdini(row, new):
    import hou
    p = hou.parm(row["node"])
    if p:
        p.set(new.replace("\\", "/"))


def _inv_blender():
    import bpy
    out = []
    for lib in bpy.data.libraries:
        out.append((lib.name, bpy.path.abspath(lib.filepath), "library"))
    for cf in bpy.data.cache_files:
        out.append((cf.name, bpy.path.abspath(cf.filepath), "cache"))
    return out


def _set_blender(row, new):
    import bpy
    if row["kind"] == "library":
        lib = bpy.data.libraries.get(row["node"])
        if lib:
            lib.filepath = new
            lib.reload()
    else:
        cf = bpy.data.cache_files.get(row["node"])
        if cf:
            cf.filepath = new


def _inv_nuke():
    import nuke
    out = []
    for n in nuke.allNodes(recurseGroups=True):
        if n.Class() in ("ReadGeo2", "Camera2", "Camera3", "Read") and n.knob("file"):
            out.append((n.fullName(), n["file"].evaluate() or "", n.Class()))
    return out


def _set_nuke(row, new):
    import nuke
    n = nuke.toNode(row["node"])
    if n:
        n["file"].setValue(new.replace("\\", "/"))
