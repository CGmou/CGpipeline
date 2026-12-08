"""Pre-publish checks (validation) for every DCC.

Before a publish, the DCC panel calls `run(dcc, context)`. Each check looks at the open
scene and returns problems as `Result`s:

    error    blocks the publish (missing textures, wrong frame range on a shot, nodes
             with errors, an unsaved scene)
    warning  shown, the artist may publish anyway (unfrozen transforms, absolute paths
             outside the project, unknown nodes …)

A Result can carry `fix` (a callable that repairs it, e.g. "freeze transforms",
"set the timeline to the task range") and `nodes` (to select them in the scene).
The report dialog is core/dcc/validate_qt.py (Maya / Houdini / Nuke); Blender shows it
in its own popup.

`context` (all optional): task_type, category ("Shots"/"Assets"), entity, frame_start,
frame_end, project_path, items (the nodes/objects being published).

DCC modules are imported lazily inside each check, so this file imports anywhere.
Relative imports only (Nuke loads the core package under another name).
"""

import os

ERROR, WARNING, INFO = "error", "warning", "info"

SHOT_RANGE_TYPES = {"Layout", "Animation", "Blocking", "CFX", "FX", "Lighting", "Comp"}
MODEL_TYPES = {"Model", "Rig", "Texture", "Lookdev"}


class Result:
    def __init__(self, level, check, message, nodes=None, fix=None, fix_label="Fix"):
        self.level, self.check, self.message = level, check, message
        self.nodes = list(nodes or [])
        self.fix, self.fix_label = fix, fix_label

    def __repr__(self):
        return f"<{self.level} {self.check}: {self.message}>"


def blocking(results):
    return [r for r in results if r.level == ERROR]


def summary(results):
    e = sum(r.level == ERROR for r in results)
    w = sum(r.level == WARNING for r in results)
    if not results:
        return "All checks passed."
    return f"{e} error{'s' if e != 1 else ''}, {w} warning{'s' if w != 1 else ''}"


def _norm(p):
    return os.path.normcase(os.path.normpath(p or ""))


def _outside_project(path, project_path):
    if not project_path or not path or not os.path.isabs(path):
        return False
    return not _norm(path).startswith(_norm(project_path) + os.sep)


def _range_expected(ctx):
    if ctx.get("category") != "Shots" or ctx.get("task_type") not in SHOT_RANGE_TYPES:
        return None
    s, e = ctx.get("frame_start"), ctx.get("frame_end")
    if s is None or e is None:
        return None
    return int(s), int(e)


def _short(items, n=6):
    items = list(items)
    return ", ".join(items[:n]) + (f" … (+{len(items) - n})" if len(items) > n else "")


# ===================================================================================== Maya
def _maya(ctx):
    from maya import cmds
    out = []
    proj = ctx.get("project_path")
    scene = cmds.file(q=True, sceneName=True)
    if not scene:
        out.append(Result(ERROR, "Scene saved", "The scene has never been saved — Save it in the pipeline first."))
    # frame range on shots
    rng = _range_expected(ctx)
    if rng:
        cur = (int(cmds.playbackOptions(q=True, min=True)), int(cmds.playbackOptions(q=True, max=True)))
        if cur != rng:
            def fix(r=rng):
                cmds.playbackOptions(min=r[0], max=r[1], animationStartTime=r[0], animationEndTime=r[1])
            out.append(Result(ERROR, "Frame range", f"Timeline is {cur[0]}-{cur[1]}, the shot is {rng[0]}-{rng[1]}.",
                              fix=fix, fix_label="Set timeline"))
    # missing / outside-project textures
    missing, outside = [], []
    for node in cmds.ls(type="file") or []:
        path = cmds.getAttr(node + ".fileTextureName") or ""
        if not path:
            continue
        if "<udim>" in path.lower() or "<UDIM>" in path:
            import glob
            ok = bool(glob.glob(path.replace("<UDIM>", "1???").replace("<udim>", "1???")))
        else:
            ok = os.path.exists(path)
        if not ok:
            missing.append(node)
        elif _outside_project(path, proj):
            outside.append(node)
    if missing:
        out.append(Result(ERROR, "Missing textures", f"{len(missing)} file node(s) point at files that don't exist: "
                          f"{_short(missing)}", nodes=missing))
    if outside:
        out.append(Result(WARNING, "Textures outside the project", f"{len(outside)} texture(s) live outside the "
                          f"project folder (other machines / the farm may not see them): {_short(outside)}", nodes=outside))
    # references outside the project
    for ref in cmds.file(q=True, reference=True) or []:
        if _outside_project(ref.split("{")[0], proj):
            out.append(Result(WARNING, "References outside the project", f"Reference outside the project: {ref}"))
    # unknown nodes / plugins
    unknown = cmds.ls(type=["unknown", "unknownDag", "unknownTransform"]) or []
    if unknown:
        def fix_unknown(n=unknown):
            for x in n:
                if cmds.objExists(x):
                    cmds.lockNode(x, lock=False)
                    cmds.delete(x)
        out.append(Result(WARNING, "Unknown nodes", f"{len(unknown)} unknown node(s) from missing plug-ins: "
                          f"{_short(unknown)}", nodes=unknown, fix=fix_unknown, fix_label="Delete them"))
    # model-ish publishes: frozen transforms, history, namespaces, duplicate names
    items = [x for x in (ctx.get("items") or []) if cmds.objExists(x)]
    if ctx.get("task_type") in MODEL_TYPES and items:
        meshes = cmds.listRelatives(items, allDescendents=True, type="mesh", fullPath=True) or []
        xforms = sorted(set(cmds.listRelatives(meshes, parent=True, fullPath=True) or []))
        unfrozen = []
        for x in xforms:
            t = cmds.getAttr(x + ".translate")[0]
            r = cmds.getAttr(x + ".rotate")[0]
            sc = cmds.getAttr(x + ".scale")[0]
            if any(abs(v) > 1e-5 for v in t + r) or any(abs(v - 1) > 1e-5 for v in sc):
                unfrozen.append(x)
        if unfrozen and ctx.get("task_type") == "Model":
            def fix_freeze(n=unfrozen):
                cmds.makeIdentity(n, apply=True, t=True, r=True, s=True, n=False)
            out.append(Result(WARNING, "Unfrozen transforms", f"{len(unfrozen)} mesh transform(s) not frozen: "
                              f"{_short(x.split('|')[-1] for x in unfrozen)}", nodes=unfrozen, fix=fix_freeze,
                              fix_label="Freeze"))
        hist = [m for m in meshes if len(cmds.listHistory(m, pruneDagObjects=True) or []) > 0]
        if hist and ctx.get("task_type") == "Model":
            def fix_hist(n=hist):
                cmds.delete(n, constructionHistory=True)
            out.append(Result(WARNING, "Construction history", f"{len(hist)} mesh(es) still have history.",
                              nodes=hist, fix=fix_hist, fix_label="Delete history"))
        ns = sorted({x.split("|")[-1].rsplit(":", 1)[0] for x in xforms if ":" in x.split("|")[-1]})
        if ns:
            out.append(Result(WARNING, "Namespaces", f"Published objects carry namespaces: {_short(ns)}"))
        shorts = {}
        for x in xforms:
            shorts.setdefault(x.split("|")[-1], []).append(x)
        dup = [k for k, v in shorts.items() if len(v) > 1]
        if dup:
            out.append(Result(WARNING, "Duplicate names", f"Objects share a name (breaks caches / lookdev "
                              f"assignment): {_short(dup)}", nodes=[x for k in dup for x in shorts[k]]))
    # shots: a camera
    if ctx.get("category") == "Shots" and ctx.get("task_type") in {"Layout", "Animation", "Blocking", "Lighting"}:
        cams = [c for c in cmds.ls(type="camera") or [] if not cmds.camera(c, q=True, startupCamera=True)]
        if not cams:
            out.append(Result(WARNING, "Shot camera", "No shot camera in the scene (only the default persp/top/front/side)."))
    return out


# ================================================================================== Houdini
def _houdini(ctx):
    import hou
    out = []
    proj = ctx.get("project_path")
    if hou.hipFile.isNewFile():
        out.append(Result(ERROR, "Scene saved", "The hip file has never been saved — Save it in the pipeline first."))
    rng = _range_expected(ctx)
    if rng:
        s, e = hou.playbar.frameRange()
        cur = (int(round(s)), int(round(e)))
        if cur != rng:
            def fix(r=rng):
                hou.playbar.setFrameRange(r[0], r[1])
                hou.playbar.setPlaybackRange(r[0], r[1])
                hou.hscript(f"tset `({r[0]}-1)/$FPS` `{r[1]}/$FPS`")
            out.append(Result(ERROR, "Frame range", f"Playbar is {cur[0]}-{cur[1]}, the shot is {rng[0]}-{rng[1]}.",
                              fix=fix, fix_label="Set playbar"))
    missing, outside = [], []
    for parm, path in hou.fileReferences():
        if parm is None or not path or path.startswith("op:") or "$" in path or "`" in path:
            continue
        node = parm.node()
        # output parms (caches/renders being written) aren't inputs
        if parm.name() in ("sopoutput", "picture", "vm_picture", "outputimage", "file") and \
                node.type().name() in ("rop_geometry", "filecache", "rop_alembic", "usdrender_rop", "karma", "ifd"):
            continue
        expanded = hou.text.expandString(path) if hasattr(hou, "text") else path
        if "$F" in path or "<UDIM>" in path or "%(" in path:
            continue
        if not os.path.exists(expanded):
            missing.append(f"{node.path()}/{parm.name()}")
        elif _outside_project(expanded, proj):
            outside.append(f"{node.path()}/{parm.name()}")
    if missing:
        out.append(Result(ERROR, "Missing files", f"{len(missing)} file parameter(s) point at files that don't "
                          f"exist: {_short(missing)}", nodes=[m.rsplit('/', 1)[0] for m in missing]))
    if outside:
        out.append(Result(WARNING, "Files outside the project", f"{len(outside)} file(s) outside the project folder: "
                          f"{_short(outside)}", nodes=[m.rsplit('/', 1)[0] for m in outside]))
    errs = []
    for path in ctx.get("items") or []:
        n = hou.node(path) if isinstance(path, str) else path
        if n is None:
            continue
        try:
            n.cook(force=False)
        except hou.OperationFailed:
            pass
        if n.errors():
            errs.append(n.path())
    if errs:
        out.append(Result(ERROR, "Nodes with errors", f"These nodes have errors: {_short(errs)}", nodes=errs))
    return out


# ================================================================================== Blender
def _blender(ctx):
    import bpy
    out = []
    proj = ctx.get("project_path")
    if not bpy.data.filepath:
        out.append(Result(ERROR, "Scene saved", "The .blend has never been saved — Save it in the pipeline first."))
    rng = _range_expected(ctx)
    sc = bpy.context.scene
    if rng and (sc.frame_start, sc.frame_end) != rng:
        def fix(r=rng):
            bpy.context.scene.frame_start, bpy.context.scene.frame_end = r
        out.append(Result(ERROR, "Frame range", f"Scene is {sc.frame_start}-{sc.frame_end}, the shot is {rng[0]}-{rng[1]}.",
                          fix=fix, fix_label="Set range"))
    missing, outside = [], []
    for img in bpy.data.images:
        if img.packed_file or img.source not in ("FILE", "SEQUENCE", "TILED") or not img.filepath:
            continue
        path = bpy.path.abspath(img.filepath)
        if img.source == "TILED":
            import glob
            ok = bool(glob.glob(path.replace("<UDIM>", "1???")))
        else:
            ok = os.path.exists(path)
        if not ok:
            missing.append(img.name)
        elif _outside_project(path, proj):
            outside.append(img.name)
    if missing:
        out.append(Result(ERROR, "Missing images", f"{len(missing)} image(s) not found: {_short(missing)}", nodes=missing))
    if outside:
        out.append(Result(WARNING, "Images outside the project", f"{len(outside)} image(s) outside the project folder: "
                          f"{_short(outside)}", nodes=outside))
    if ctx.get("task_type") == "Model":
        objs = [bpy.data.objects.get(n) for n in (ctx.get("items") or [])] or \
            [o for o in sc.objects if o.type == "MESH"]
        bad = [o.name for o in objs if o and o.type == "MESH" and
               (any(abs(v - 1) > 1e-5 for v in o.scale) or any(abs(v) > 1e-5 for v in o.rotation_euler))]
        if bad:
            def fix_apply(names=bad):
                for n in names:
                    o = bpy.data.objects.get(n)
                    if o:
                        mesh = o.data
                        mat = o.matrix_basis.copy()
                        mat.translation = (0, 0, 0)
                        mesh.transform(mat)
                        o.rotation_euler = (0, 0, 0)
                        o.scale = (1, 1, 1)
            out.append(Result(WARNING, "Unapplied rotation / scale", f"{len(bad)} mesh(es) have unapplied rotation or "
                              f"scale: {_short(bad)}", nodes=bad, fix=fix_apply, fix_label="Apply"))
    if ctx.get("category") == "Shots" and not sc.camera and ctx.get("task_type") in {"Layout", "Animation", "Lighting"}:
        out.append(Result(WARNING, "Shot camera", "The scene has no active camera."))
    return out


# ===================================================================================== Nuke
def _nuke(ctx):
    import nuke
    out = []
    proj = ctx.get("project_path")
    if not nuke.root().name() or nuke.root().name() == "Root":
        out.append(Result(ERROR, "Script saved", "The script has never been saved — Save it in the pipeline first."))
    rng = _range_expected(ctx)
    if rng:
        cur = (int(nuke.root()["first_frame"].value()), int(nuke.root()["last_frame"].value()))
        if cur != rng:
            def fix(r=rng):
                nuke.root()["first_frame"].setValue(r[0])
                nuke.root()["last_frame"].setValue(r[1])
            out.append(Result(ERROR, "Frame range", f"Script range is {cur[0]}-{cur[1]}, the shot is {rng[0]}-{rng[1]}.",
                              fix=fix, fix_label="Set range"))
    missing, outside, errs = [], [], []
    for n in nuke.allNodes(recurseGroups=True):
        if n.Class() in ("Read", "ReadGeo2", "Camera2", "Camera3", "DeepRead"):
            k = n.knob("file")
            path = k.evaluate() if k else ""
            if not path or n["disable"].value():
                continue
            if "%" in path or "#" in path:
                folder = os.path.dirname(path)
                ok = os.path.isdir(folder) and bool(os.listdir(folder))
            else:
                ok = os.path.exists(path)
            if not ok:
                missing.append(n.fullName())
            elif _outside_project(path, proj):
                outside.append(n.fullName())
        if n.Class() == "Write" and not n["disable"].value():
            path = n["file"].evaluate() if n.knob("file") else ""
            if path and _outside_project(path, proj):
                outside.append(n.fullName())
        if n.hasError():
            errs.append(n.fullName())
    if missing:
        out.append(Result(ERROR, "Missing reads", f"{len(missing)} Read node(s) point at missing files: {_short(missing)}",
                          nodes=missing))
    if errs:
        out.append(Result(ERROR, "Nodes with errors", f"These nodes have errors: {_short(errs)}", nodes=errs))
    if outside:
        out.append(Result(WARNING, "Files outside the project", f"{len(outside)} Read/Write path(s) outside the "
                          f"project folder: {_short(outside)}", nodes=outside))
    return out


CHECKS = {"Maya": _maya, "Houdini": _houdini, "Blender": _blender, "Nuke": _nuke}


def run(dcc, context=None):
    """All checks for `dcc` on the open scene. A crashing check becomes a warning instead
    of stopping the publish."""
    fn = CHECKS.get(dcc)
    if fn is None:
        return []
    try:
        return fn(dict(context or {}))
    except Exception as e:   # never let validation itself block work
        import traceback
        traceback.print_exc()
        return [Result(WARNING, "Validation", f"The {dcc} checks failed to run: {e}")]


def select_nodes(dcc, nodes):
    """Select a result's nodes in the DCC."""
    try:
        if dcc == "Maya":
            from maya import cmds
            cmds.select([n for n in nodes if cmds.objExists(n)], replace=True)
        elif dcc == "Houdini":
            import hou
            ns = [hou.node(n) for n in nodes]
            ns = [n for n in ns if n]
            if ns:
                ns[0].setSelected(True, clear_all_selected=True)
                for n in ns[1:]:
                    n.setSelected(True)
        elif dcc == "Nuke":
            import nuke
            for n in nuke.selectedNodes():
                n.setSelected(False)
            for name in nodes:
                n = nuke.toNode(name)
                if n:
                    n.setSelected(True)
        elif dcc == "Blender":
            import bpy
            for o in bpy.context.selected_objects:
                o.select_set(False)
            for name in nodes:
                o = bpy.data.objects.get(name)
                if o:
                    o.select_set(True)
    except Exception as e:
        print(f"MuffinPipeline: could not select {nodes}: {e}")


def context_for_task(task_id=None, registry_path=None, items=None):
    """Context for run() from the task the DCC was opened on (CGP_TASK_ID /
    CGP_REGISTRY_PATH, set by the hub at launch) plus the items being published."""
    import json
    task_id = task_id or os.environ.get("CGP_TASK_ID", "")
    registry_path = registry_path or os.environ.get("CGP_REGISTRY_PATH", "")
    ctx = {"items": list(items or []), "project_path": os.path.dirname(registry_path) if registry_path else ""}
    try:
        with open(registry_path, "r", encoding="utf-8") as f:
            task = next((t for t in json.load(f).get("tasks", []) if t.get("id") == task_id), None)
    except (OSError, ValueError):
        task = None
    if task:
        ctx.update(task_type=task.get("type"), category=task.get("category"), entity=task.get("name"),
                   frame_start=task.get("frame_start"), frame_end=task.get("frame_end"))
    return ctx
