"""MuffinPipeline integration for Houdini 20.5+ / 21.

Mirrors core/dcc/maya/muffinpipeline_maya.py and core/dcc/blender/muffinpipeline_blender.py:
  - Reads CGP_* env vars on startup, sets $JOB, applies color management.
  - Polls houdini_command.json so the dashboard can open tasks in this Houdini
    session, and writes a houdini_session.json heartbeat so the launcher can route
    a task into a live Houdini instead of launching a new one.
  - Registers a MuffinPipeline Python Panel (header + Publish / Assembly / Render tabs)
    and a MuffinPipeline shelf.
  - Operations: Save / Version Up / Status / Publish (ABC/USD/FBX, applies status +
    thumbnail) / Publish to Kitsu / Thumbnail (flipbook) / Assembly scan + import /
    Render (batch render to Shots/<shot>/Render/<task>_v###).

Houdini specifics vs Maya:
  - Bootstrap is via scripts/123.py (empty session) and scripts/456.py (on hip load),
    found because the launcher puts this folder on HOUDINI_PATH; the same folder is on
    PYTHONPATH so `import muffinpipeline_houdini` works.
  - The same-session watcher + heartbeat run off hou.ui.addEventLoopCallback (throttled
    to ~1s), the Houdini analogue of Maya's QTimer / Blender's app timer.
  - "Selection" means selected nodes (hou.selectedNodes()); a publish resolves each to a
    SOP and exports its cooked geometry via an /out ROP.
"""

import os
import re
import sys
import json
import time
import shutil
import subprocess

import hou

# SideFX ships a Qt.py shim (hutil.Qt) that abstracts PySide2 (H20.0/20.5) vs
# PySide6 (H21). Prefer it; fall back to PySide6 then PySide2 directly.
try:
    from hutil.Qt import QtCore, QtGui, QtWidgets
except Exception:  # pragma: no cover - depends on Houdini build
    try:
        from PySide6 import QtCore, QtGui, QtWidgets
    except Exception:
        from PySide2 import QtCore, QtGui, QtWidgets


def _system_root():
    """MuffinPipeline's state folder, tolerating a pre-rename machine.

    Prefers ~/Documents/muffinpipeline_system, but falls back to the old
    cgpipeline_system when only that exists — so a DCC opened before the desktop
    app has run (and done the migration in core/paths.py) still finds the
    settings and session files instead of silently starting empty."""
    documents = os.path.join(os.path.expanduser("~"), "Documents")
    root = os.path.join(documents, "muffinpipeline_system")
    if not os.path.isdir(root):
        legacy = os.path.join(documents, "cgpipeline_system")
        if os.path.isdir(legacy):
            return legacy
    return root


SYSTEM_ROOT = _system_root()
COMMAND_FILE = os.path.join(SYSTEM_ROOT, "houdini_command.json")
SESSION_FILE = os.path.join(SYSTEM_ROOT, "houdini_session.json")
PANEL_INTERFACE = "muffinpipeline"

# Houdini scene extensions, in license-preference order. Education / Indie / Apprentice
# can only save non-commercial (.hipnc); we always preserve the open file's extension so
# we never try to write a .hip the license can't produce.
HIP_EXTS = (".hip", ".hipnc", ".hiplc")

TASK_ABBR = {
    "Model": "mdl", "Texture": "txt", "Lookdev": "lkdev", "Rig": "rig",
    "Animation": "anim", "Layout": "lo", "Blocking": "blk", "Lighting": "lgt",
    "Comp": "comp", "FX": "fx", "CFX": "cfx", "Assembly": "asb", "Setdress": "sd",
}

# Task status vocabulary, Kitsu-aligned (see core/constants.py). "NO CHANGE" is a
# UI-only sentinel that leaves the status untouched.
STATUS_CHOICES = [
    "NO CHANGE", "Todo", "Work In Progress", "Waiting For Approval", "Retake", "Done",
]

_DEFAULT_CAMERAS = {"persp", "top", "front", "side", "back", "bottom", "left", "ipr_camera"}


class PipelineState:
    """Session-level pipeline context. Populated from env vars; mutated by the UI."""
    task_id = ""
    entity = ""
    task_path = ""
    task_type = ""
    category = ""
    reg_path = ""

    # Publish
    publish_format = ".abc"
    range_mode = "STILL"           # STILL / SLIDER / CUSTOM
    start_frame = 1001
    end_frame = 1100
    publish_separate = False
    include_materials = True
    publish_whole_scene = False
    update_master = True
    publish_use_render_thumb = False
    publish_notes = ""
    publish_status = "NO CHANGE"
    publish_review = True          # after Publish, open "Submit for Review"

    # Render
    render_range_mode = "Frame Range"   # Single Frame / Frame Range
    render_start = 1001
    render_end = 1100
    render_rop = ""                # explicit /out ROP path, or "" to auto/create
    render_res_w = 1920
    render_res_h = 1080
    render_format = "exr"
    render_as_thumbnail = True


STATE = PipelineState()


def _log(msg):
    print("MuffinPipeline: " + str(msg))


def _status_bar(msg, severity=None):
    try:
        sev = severity or hou.severityType.Message
        hou.ui.setStatusMessage(msg, severity=sev)
    except Exception:
        pass


# --------------------------------------------------------------------------------------
# Utilities
# --------------------------------------------------------------------------------------
def get_latest_version(folder_path):
    """Highest _v### among Houdini scene files in folder_path (0 if none)."""
    if not folder_path or not os.path.isdir(folder_path):
        return 0
    pat = re.compile(r"_v(\d+)\.")
    latest = 0
    for f in os.listdir(folder_path):
        if not f.lower().endswith(HIP_EXTS):
            continue
        m = pat.search(f)
        if m:
            latest = max(latest, int(m.group(1)))
    return latest


def build_work_filename(entity_name, task_type, version, ext=".hipnc"):
    abbr = TASK_ABBR.get(task_type, (task_type or "task")[:3].lower())
    clean = (entity_name or "entity").replace(" ", "_")
    return f"{clean}_{abbr}_wip_v{version:03d}{ext}"


def _scene_ext():
    """Extension to save new versions with: the open file's, else default .hipnc."""
    try:
        cur = hou.hipFile.path() or ""
    except Exception:
        cur = ""
    ext = os.path.splitext(cur)[1].lower()
    if ext in HIP_EXTS:
        return ext
    # Pick the most restrictive extension the license can write.
    try:
        lic = hou.licenseCategory()
        if lic in (hou.licenseCategoryType.Apprentice, hou.licenseCategoryType.Education):
            return ".hipnc"
        if lic == hou.licenseCategoryType.Indie:
            return ".hiplc"
    except Exception:
        pass
    return ".hip"


def _is_untitled():
    try:
        base = hou.hipFile.basename() or ""
    except Exception:
        return True
    return (not base) or base.lower().startswith("untitled")


def _read_env_into_state():
    STATE.task_id = os.environ.get("CGP_TASK_ID", "").strip()
    STATE.entity = os.environ.get("CGP_ENTITY_NAME", "").strip()
    STATE.task_path = os.environ.get("CGP_TASK_PATH", "").strip()
    STATE.task_type = os.environ.get("CGP_TASK_TYPE", "").strip()
    STATE.category = os.environ.get("CGP_CATEGORY", "").strip()
    STATE.reg_path = os.environ.get("CGP_REGISTRY_PATH", "").strip()


def _standalone_root():
    """Locate the dashboard's main.py — env var first, then settings.json, then relative."""
    env_path = os.environ.get("CGP_APP_MAIN", "")
    if env_path and os.path.exists(env_path):
        return os.path.dirname(env_path)
    settings = os.path.join(SYSTEM_ROOT, "settings.json")
    if os.path.exists(settings):
        try:
            with open(settings, "r") as f:
                ap = json.load(f).get("app_main_path", "")
            if ap and os.path.exists(ap):
                return os.path.dirname(ap)
        except Exception:
            pass
    # Fallback: this file lives at <root>/core/dcc/houdini/muffinpipeline_houdini.py
    here = os.path.dirname(os.path.abspath(__file__))
    return os.path.abspath(os.path.join(here, "..", "..", ".."))


def _project_root():
    return os.path.dirname(STATE.reg_path) if STATE.reg_path else ""


def _set_job_var():
    """Point Houdini's $JOB at the project root so relative paths resolve against it."""
    root = _project_root()
    if root and os.path.isdir(root):
        try:
            hou.putenv("JOB", root.replace("\\", "/"))
            _log(f"$JOB -> {root}")
        except Exception as e:
            _log(f"Could not set $JOB: {e}")


def _save_new_scene_if_requested():
    """The launcher passes CGP_NEW_FILE_TARGET when there's no existing version. Save the
    empty scene there so subsequent Version Ups increment correctly. Never clobbers an
    already-open named scene (Continue Work opens the file via the command line first)."""
    target = os.environ.get("CGP_NEW_FILE_TARGET", "").strip()
    if not target or not _is_untitled():
        return
    try:
        os.makedirs(os.path.dirname(target), exist_ok=True)
        hou.hipFile.clear(suppress_save_prompt=True)
        hou.hipFile.save(file_name=target)
        _log(f"Initialized new scene at {target}")
    except Exception as e:
        _log(f"Could not initialize new scene: {e}")


def _apply_color_management():
    """Houdini 21 is OCIO/ACES-native; the registry's color_management is informational
    here (the OCIO config is selected at launch via $OCIO). Log the intent so the artist
    knows the project's target, and warn if it diverges from the active config."""
    if not STATE.reg_path or not os.path.exists(STATE.reg_path):
        return
    try:
        with open(STATE.reg_path, "r") as f:
            cm = json.load(f).get("color_management", "")
    except Exception:
        return
    if cm in ("ACES 1.3", "ACES 2.0"):
        active = hou.expandString("$OCIO") if hou.expandString("$OCIO") else "(Houdini default)"
        _log(f"Project color management: {cm}. Active OCIO config: {active}")


# --------------------------------------------------------------------------------------
# Same-session command listener + heartbeat (event-loop driven, throttled to ~1s)
# --------------------------------------------------------------------------------------
_poll_registered = False
_last_poll = 0.0


def _touch_session():
    """Heartbeat so a standalone dashboard can detect this live Houdini and route tasks
    here instead of launching a new instance."""
    try:
        os.makedirs(SYSTEM_ROOT, exist_ok=True)
        with open(SESSION_FILE, "w") as f:
            json.dump({"pid": os.getpid(), "ts": time.time(),
                       "command_file": COMMAND_FILE}, f)
    except Exception:
        pass


def _remove_session():
    try:
        if os.path.exists(SESSION_FILE):
            os.remove(SESSION_FILE)
    except Exception:
        pass


def _open_task_from_command(cmd):
    fp = cmd.get("filepath", "")
    if not fp:
        return
    os.environ["CGP_TASK_ID"] = cmd.get("task_id", "")
    os.environ["CGP_ENTITY_NAME"] = cmd.get("entity_name", "")
    os.environ["CGP_TASK_PATH"] = os.path.dirname(fp)
    os.environ["CGP_TASK_TYPE"] = cmd.get("task_type", "")
    os.environ["CGP_CATEGORY"] = cmd.get("category", "")
    os.environ["CGP_REGISTRY_PATH"] = cmd.get("registry_path", "")
    _read_env_into_state()
    _set_job_var()
    try:
        if os.path.exists(fp):
            hou.hipFile.load(fp, suppress_save_prompt=True, ignore_load_warnings=True)
        else:
            # New task: start an empty scene and save it to the target path.
            os.makedirs(os.path.dirname(fp), exist_ok=True)
            hou.hipFile.clear(suppress_save_prompt=True)
            hou.hipFile.save(file_name=fp)
        _apply_color_management()
        _refresh_panels()
        _log(f"Opened task {cmd.get('task_id')}")
    except Exception as e:
        _status_bar(f"MuffinPipeline: failed to open task: {e}", hou.severityType.Error)


def _poll_command_file():
    """Called from the event loop (throttled). Heartbeat every tick; act on a command
    file when one appears."""
    global _last_poll
    now = time.time()
    if (now - _last_poll) < 1.0:
        return
    _last_poll = now

    _touch_session()
    if not os.path.exists(COMMAND_FILE):
        return
    try:
        with open(COMMAND_FILE, "r") as f:
            cmd = json.load(f)
        os.remove(COMMAND_FILE)
    except Exception as e:
        _log(f"Command error: {e}")
        try:
            if os.path.exists(COMMAND_FILE):
                os.remove(COMMAND_FILE)
        except Exception:
            pass
        return
    if cmd.get("action") == "open_task":
        _open_task_from_command(cmd)


def _start_command_watcher():
    global _poll_registered
    if _poll_registered:
        return
    try:
        hou.ui.addEventLoopCallback(_poll_command_file)
        _poll_registered = True
    except Exception as e:
        _log(f"Could not register event-loop watcher: {e}")


# --------------------------------------------------------------------------------------
# Scene-open context derivation
# --------------------------------------------------------------------------------------
def _ensure_task_context_from_scene(force=False):
    """Populate task context from the open .hip when env vars didn't provide it (e.g. the
    file was opened directly). Only updates when the scene lives under a MuffinPipeline project
    (a folder containing registry.json)."""
    if not force and STATE.task_path and os.path.isdir(STATE.task_path):
        return
    try:
        scene = hou.hipFile.path()
    except Exception:
        scene = ""
    if not scene or _is_untitled():
        return
    task_dir = os.path.dirname(os.path.normpath(scene))
    cur, reg = task_dir, None
    for _ in range(12):
        cand = os.path.join(cur, "registry.json")
        if os.path.exists(cand):
            reg = cand
            break
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent
    if not reg:
        return
    STATE.task_path = task_dir
    STATE.reg_path = reg
    parts = task_dir.replace("\\", "/").split("/")
    if "Assets" in parts:
        idx = parts.index("Assets")
        STATE.category = "Assets"
        if len(parts) > idx + 2:
            STATE.entity = parts[idx + 2]
    elif "Shots" in parts:
        idx = parts.index("Shots")
        STATE.category = "Shots"
        if len(parts) > idx + 1:
            STATE.entity = parts[idx + 1]
    _set_job_var()


_hip_cb_registered = False


def _on_hip_event(event_type):
    try:
        if event_type == hou.hipFileEventType.AfterLoad:
            _ensure_task_context_from_scene(force=True)
            _refresh_panels()
    except Exception:
        pass


def _register_hip_callback():
    global _hip_cb_registered
    if _hip_cb_registered:
        return
    try:
        hou.hipFile.addEventCallback(_on_hip_event)
        _hip_cb_registered = True
    except Exception:
        pass


# --------------------------------------------------------------------------------------
# Dashboard launch
# --------------------------------------------------------------------------------------
def _hfs_dir():
    """Houdini's install dir ($HFS), lowercased with forward slashes, or ""."""
    return (os.environ.get("HFS") or "").replace("\\", "/").lower()


def _find_system_python():
    """Locate a real *system* Python, NOT Houdini's bundled interpreter. Houdini prepends
    its own bin to PATH, so a naive which('python') resolves to $HFS/bin/python and the
    dashboard would launch under Houdini's Python (wrong deps + Qt). Skip anything under
    $HFS, scanning PATH directly."""
    hfs = _hfs_dir()
    names = ["pythonw.exe", "python.exe"] if os.name == "nt" else ["python3", "python"]
    for d in (os.environ.get("PATH", "") or "").split(os.pathsep):
        if not d:
            continue
        if hfs and d.replace("\\", "/").lower().startswith(hfs):
            continue
        for n in names:
            cand = os.path.join(d, n)
            if os.path.isfile(cand):
                return cand
    # Fallback to which(), still rejecting Houdini's bin.
    for n in (["pythonw", "python"] if os.name == "nt" else ["python3", "python"]):
        p = shutil.which(n)
        if p and not (hfs and p.replace("\\", "/").lower().startswith(hfs)):
            return p
    return "pythonw" if os.name == "nt" else "python3"


def _clean_system_env():
    """A copy of the environment with Houdini's Python/Qt/loader vars stripped, so the
    dashboard subprocess uses the system Python (where gazu + the dashboard's deps live)
    rather than Houdini's bundled interpreter and Qt. Also drops Houdini's bin from PATH so
    the system Python's PySide6 doesn't load Houdini's Qt DLLs (which crashes it on launch
    — silently, under pythonw)."""
    env = os.environ.copy()
    for var in (
        "PYTHONHOME", "PYTHONPATH", "PYTHONNOUSERSITE", "PYTHONSTARTUP", "PYTHONEXECUTABLE",
        "LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH", "DYLD_FRAMEWORK_PATH",
        "QT_PLUGIN_PATH", "QT_QPA_PLATFORM_PLUGIN_PATH",
        "HOUDINI_PATH", "HOUDINI_OTLSCAN_PATH", "HOUDINI_SCRIPT_PATH",
    ):
        env.pop(var, None)
    hfs = _hfs_dir()
    if hfs:
        kept = [p for p in (env.get("PATH", "") or "").split(os.pathsep)
                if p and not p.replace("\\", "/").lower().startswith(hfs)]
        env["PATH"] = os.pathsep.join(kept)
    env.pop("HFS", None)
    return env


def fire_kitsu_sync(reg, entity, category, task_type, status=None, thumbnail=None, comment=None):
    """Fire-and-forget push of a task's status / thumbnail / comment to Kitsu via the
    system Python (which has gazu). Never blocks or raises."""
    if not reg or not entity or not task_type:
        return
    script = os.path.normpath(os.path.join(_standalone_root(), "core", "kitsu_sync.py"))
    if not os.path.exists(script):
        _log(f"kitsu_sync.py not found at {script}; skipping Kitsu sync.")
        return
    try:
        cmd = [_find_system_python(), script,
               "--registry", reg, "--entity", str(entity),
               "--category", category or "Assets", "--task-type", task_type]
        if status and status != "NO CHANGE":
            cmd += ["--status", status]
        if thumbnail:
            cmd += ["--thumbnail", thumbnail]
        if comment:
            cmd += ["--comment", comment]
        creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        subprocess.Popen(cmd, env=_clean_system_env(), creationflags=creationflags)
        _log("Kitsu sync dispatched.")
    except Exception as e:
        _log(f"Could not dispatch Kitsu sync: {e}")


def op_open_dashboard():
    root = _standalone_root()
    main_py = os.path.normpath(os.path.join(root, "main.py"))
    if not os.path.exists(main_py):
        _status_bar(f"MuffinPipeline: main.py not found at {main_py}", hou.severityType.Error)
        return
    env = _clean_system_env()
    env["CGP_IN_DCC"] = "Houdini"
    env["CGP_COMMAND_FILE"] = COMMAND_FILE
    if STATE.task_id:
        env["CGP_TASK_ID"] = STATE.task_id
    if STATE.reg_path:
        env["CGP_REGISTRY_PATH"] = STATE.reg_path
    py_exe = _find_system_python()
    try:
        creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        subprocess.Popen([py_exe, main_py], env=env, cwd=root, creationflags=creationflags)
        _log(f"Dashboard launched with {py_exe} (linked to this Houdini).")
    except Exception as e:
        _status_bar(f"MuffinPipeline: Dashboard launch failed: {e}", hou.severityType.Error)


# --------------------------------------------------------------------------------------
# Operations: Core (save / version / status)
# --------------------------------------------------------------------------------------
def _safe_name(n):
    return n.split("/")[-1].replace(" ", "_")


def _master_dir():
    """Folder for the *_master file. Assets keep it in the department folder (one level
    above _wip); shots keep it inside the task (department) folder itself."""
    tp = os.path.normpath(STATE.task_path)
    if os.path.basename(tp).lower() == "_wip":
        return os.path.dirname(tp)
    return tp


def _copy_to_master(fp):
    if not (STATE.update_master and fp and STATE.entity and STATE.task_path):
        return
    ext = os.path.splitext(fp)[1] or _scene_ext()
    master = f"{STATE.entity}_{TASK_ABBR.get(STATE.task_type, 'task')}_master{ext}"
    master_path = os.path.normpath(os.path.join(_master_dir(), master))
    try:
        shutil.copy2(fp, master_path)
        _log(f"Master updated -> {master_path}")
    except Exception as e:
        _log(f"Master copy failed: {e}")


def op_save():
    if _is_untitled():
        _status_bar("MuffinPipeline: Scene has no name yet — use Version Up.", hou.severityType.Warning)
        return
    try:
        hou.hipFile.save()
        _copy_to_master(hou.hipFile.path())
        _log("Saved.")
    except Exception as e:
        _status_bar(f"MuffinPipeline: Save failed: {e}", hou.severityType.Error)


def op_save_version():
    if not STATE.task_path:
        _status_bar("MuffinPipeline: No task context — open via dashboard.", hou.severityType.Warning)
        return
    v = get_latest_version(STATE.task_path) + 1
    fn = build_work_filename(STATE.entity, STATE.task_type, v, _scene_ext())
    fp = os.path.normpath(os.path.join(STATE.task_path, fn))
    try:
        os.makedirs(STATE.task_path, exist_ok=True)
        hou.hipFile.save(file_name=fp)
        _copy_to_master(fp)
        _log(f"Saved v{v:03d}")
        _refresh_panels()
    except Exception as e:
        _status_bar(f"MuffinPipeline: Version save failed: {e}", hou.severityType.Error)


def _set_task_status(new_status):
    """Write the chosen status onto the current task in the registry. Returns True if it
    was written. 'NO CHANGE' is a no-op. Kitsu is handled by the caller."""
    if not new_status or new_status == "NO CHANGE":
        return False
    if not STATE.reg_path or not os.path.exists(STATE.reg_path) or not STATE.task_id:
        return False
    try:
        with open(STATE.reg_path, "r") as f:
            data = json.load(f)
        for t in data.get("tasks", []):
            if t.get("id") == STATE.task_id:
                t["status"] = new_status
                break
        with open(STATE.reg_path + '.tmp', 'w') as f:   # atomic: readers never see half a file
            json.dump(data, f, indent=4)
        os.replace(STATE.reg_path + '.tmp', STATE.reg_path)
        _log(f"Status -> {new_status}")
        return True
    except Exception as e:
        _log(f"Status update failed: {e}")
        return False


def _project_name():
    if not STATE.reg_path:
        return "-"
    proj_root = _project_root()
    name = ""
    if os.path.exists(STATE.reg_path):
        try:
            with open(STATE.reg_path, "r") as f:
                name = (json.load(f).get("project_name") or "").strip()
        except Exception:
            name = ""
    if name and name not in ("New Project", "Unknown Project"):
        return name
    index = os.path.join(os.path.dirname(proj_root), "project_index.json")
    try:
        with open(index, "r") as f:
            for p in json.load(f):
                if os.path.normpath(p.get("path", "")) == os.path.normpath(proj_root) and p.get("name"):
                    return p["name"]
    except Exception:
        pass
    return name or os.path.basename(proj_root) or "-"


# --------------------------------------------------------------------------------------
# Operations: Thumbnail (viewport flipbook)
# --------------------------------------------------------------------------------------
_THUMBABLE_RENDER_EXTS = (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".tga", ".bmp")


def _entity_root():
    """The asset/shot folder for the current entity (parent that contains the dept folder)."""
    if not STATE.task_path:
        return None
    tp = os.path.normpath(STATE.task_path)
    if os.path.basename(tp).lower() == "_wip":
        tp = os.path.dirname(tp)
    return os.path.dirname(tp)


def _latest_render_image():
    root = _entity_root()
    if not root:
        return None
    render_root = os.path.join(root, "Render")
    if not os.path.isdir(render_root):
        return None
    best, best_mtime = None, -1.0
    for dirpath, _dirs, files in os.walk(render_root):
        for f in files:
            if f.lower().endswith(_THUMBABLE_RENDER_EXTS):
                full = os.path.join(dirpath, f)
                try:
                    m = os.path.getmtime(full)
                except Exception:
                    m = 0.0
                if m > best_mtime:
                    best, best_mtime = full, m
    return best


def _write_thumb_to_registry(path):
    try:
        with open(STATE.reg_path, "r") as f:
            data = json.load(f)
        for tk in data.get("tasks", []):
            if tk.get("name") == STATE.entity:
                tk["thumbnail"] = path
        with open(STATE.reg_path + '.tmp', 'w') as f:   # atomic: readers never see half a file
            json.dump(data, f, indent=4)
        os.replace(STATE.reg_path + '.tmp', STATE.reg_path)
        return ""
    except Exception as e:
        return str(e)


def _scene_viewer():
    try:
        return hou.ui.paneTabOfType(hou.paneTabType.SceneViewer)
    except Exception:
        return None


def capture_task_thumbnail(prefer_render=False):
    """Set the entity's thumbnail. When prefer_render is True and a rendered frame exists,
    use the latest render; otherwise flipbook the active Scene Viewer. Writes to
    <project>/.thumbnails/<entity>.png and updates the registry. Returns (path, message)."""
    if not STATE.reg_path or not os.path.exists(STATE.reg_path) or not STATE.entity:
        return None, ("No task context — open the task via the dashboard, or save inside "
                      "a MuffinPipeline project.")
    thumbs_dir = os.path.join(_project_root(), ".thumbnails")
    try:
        os.makedirs(thumbs_dir, exist_ok=True)
    except Exception as e:
        return None, f"Could not create thumbnails folder: {e}"
    clean = str(STATE.entity).replace(" ", "_")
    final_path = os.path.normpath(os.path.join(thumbs_dir, f"{clean}.png"))

    if prefer_render:
        render_img = _latest_render_image()
        if render_img:
            try:
                shutil.copy2(render_img, final_path)
                err = _write_thumb_to_registry(final_path)
                _log(f"Thumbnail from render -> {render_img}")
                return final_path, ("Thumbnail set from latest render." if not err
                                    else f"Thumbnail set from render, registry update failed: {err}")
            except Exception as ex:
                _log(f"Could not use render as thumbnail ({ex}); flipbooking instead.")

    sv = _scene_viewer()
    if sv is None:
        return None, "No Scene Viewer available to capture."
    cur = int(hou.frame())
    try:
        settings = sv.flipbookSettings().stash()
        settings.frameRange((cur, cur))
        settings.outputToMPlay(False)
        try:
            settings.useResolution(True)
            settings.resolution((640, 360))
        except Exception:
            pass
        settings.output(final_path.replace("\\", "/"))
        sv.flipbook(sv.curViewport(), settings)
    except Exception as e:
        return None, f"Flipbook failed: {e}"

    if not os.path.exists(final_path):
        # Houdini may append the frame number; reconcile to the expected name.
        alt = f"{os.path.splitext(final_path)[0]}.{cur:04d}.png"
        if os.path.exists(alt):
            try:
                if os.path.exists(final_path):
                    os.remove(final_path)
                shutil.move(alt, final_path)
            except Exception:
                final_path = alt
        else:
            return None, "Flipbook produced no image."

    err = _write_thumb_to_registry(final_path)
    if err:
        return final_path, f"Thumbnail saved but registry update failed: {err}"
    _log(f"Thumbnail updated -> {final_path}")
    return final_path, "Thumbnail updated."


# --------------------------------------------------------------------------------------
# Publish helpers
# --------------------------------------------------------------------------------------
def _resolve_publish_folder():
    if not STATE.task_path:
        return None
    check = os.path.dirname(STATE.task_path)
    for _ in range(4):
        pot = os.path.join(check, "Publish")
        if os.path.isdir(pot):
            return pot
        if os.path.basename(check).lower() == "wip":
            sib = os.path.join(os.path.dirname(check), "Publish")
            if os.path.isdir(sib):
                return sib
        check = os.path.dirname(check)
        if os.path.basename(check) in ("Assets", "Shots", ""):
            break
    return os.path.normpath(os.path.join(
        os.path.dirname(os.path.dirname(STATE.task_path)), "Publish"))


def _frame_range():
    if STATE.range_mode == "STILL":
        s = e = hou.frame()
    elif STATE.range_mode == "SLIDER":
        try:
            s, e = hou.playbar.frameRange()
        except Exception:
            s, e = hou.playbar.playbackRange()
    else:
        s, e = STATE.start_frame, STATE.end_frame
    return int(s), int(e), STATE.range_mode != "STILL"


def _sop_path_for(node):
    """Resolve a node to a SOP whose cooked geometry can be exported. SOPs return
    themselves; OBJ geos return their display SOP."""
    try:
        cat = node.type().category().name()
    except Exception:
        return None
    if cat == "Sop":
        return node.path()
    if cat == "Object":
        try:
            disp = node.displayNode() or node.renderNode()
            if disp:
                return disp.path()
        except Exception:
            pass
    return None


def _publish_nodes():
    """Nodes to publish: the selection, or (for Whole Scene) every OBJ geo except the
    default cameras."""
    if STATE.publish_whole_scene:
        out = []
        obj = hou.node("/obj")
        if obj:
            for child in obj.children():
                try:
                    if child.type().name() == "geo" and child.name() not in _DEFAULT_CAMERAS:
                        out.append(child)
                except Exception:
                    continue
        return out
    return list(hou.selectedNodes())


def _new_out_node(node_type, name):
    out = hou.node("/out")
    if out is None:
        out = hou.node("/").createNode("ropnet", "out")
    # Avoid name collisions across repeated publishes.
    existing = out.node(name)
    if existing:
        try:
            existing.destroy()
        except Exception:
            pass
    return out.createNode(node_type, name)


def _set_rop_frames(rop, s, e, inc=1):
    """Set a ROP's Start/End/Inc. The f1/f2/f3 components usually carry $FSTART/$FEND/$FINC
    channel expressions, so a parmTuple set is silently overridden — clear each component
    and set it individually."""
    for nm, val in (("f1", s), ("f2", e), ("f3", inc)):
        p = rop.parm(nm)
        if p is None:
            continue
        try:
            p.deleteAllKeyframes()
        except Exception:
            pass
        try:
            p.set(val)
        except Exception:
            pass


def _export_abc(sop_paths, filepath, is_anim, s, e):
    rop = _new_out_node("alembic", "cgp_abc_tmp")
    try:
        rop.parm("filename").set(filepath.replace("\\", "/"))
        rop.parm("trange").set(1 if is_anim else 0)   # 0=off (current frame), 1=normal (range)
        if is_anim:
            _set_rop_frames(rop, s, e)
        rop.parm("format").set("ogawa")
        rop.parm("mkpath").set(True)
        rop.parm("facesets").set("nonempty")
        if len(sop_paths) == 1:
            rop.parm("use_sop_path").set(True)
            rop.parm("sop_path").set(sop_paths[0])
        else:
            # Multiple SOPs: export their parent OBJs by name under /obj.
            rop.parm("use_sop_path").set(False)
            rop.parm("root").set("/obj")
            objs = []
            for sp in sop_paths:
                n = hou.node(sp)
                obj = n.parent() if n else None
                if obj:
                    objs.append(obj.name())
            rop.parm("objects").set(" ".join(sorted(set(objs))) or "*")
        rop.render()
        return os.path.exists(filepath)
    except Exception as ex:
        _log(f"ABC export failed: {ex}")
        return False
    finally:
        try:
            rop.destroy()
        except Exception:
            pass


def _export_fbx(sop_paths, filepath, is_anim, s, e):
    rop = _new_out_node("filmboxfbx", "cgp_fbx_tmp")
    try:
        rop.parm("sopoutput").set(filepath.replace("\\", "/"))
        rop.parm("trange").set(1 if is_anim else 0)
        if is_anim:
            _set_rop_frames(rop, s, e)
        rop.parm("mkpath").set(True)
        # Export the parent OBJ subtree of the resolved SOPs.
        objs = []
        for sp in sop_paths:
            n = hou.node(sp)
            obj = n.parent() if n else None
            if obj:
                objs.append(obj.path())
        rop.parm("startnode").set(objs[0] if len(objs) == 1 else "/obj")
        rop.render()
        return os.path.exists(filepath)
    except Exception as ex:
        _log(f"FBX export failed: {ex}")
        return False
    finally:
        try:
            rop.destroy()
        except Exception:
            pass


def _export_usd(sop_paths, filepath, is_anim, s, e):
    """Export SOP geometry to USD by importing it into a temporary LOP stage and writing
    it with a USD ROP LOP. SOP -> LOP -> USD is the supported path in Houdini for geometry.
    Multiple SOPs are chained through successive sopimport LOPs (each composes its input);
    the usd_rop LOP writes whatever is wired into its input."""
    stage = hou.node("/stage")
    if stage is None:
        _log("USD export: /stage (Solaris) context unavailable.")
        return False
    imports = []
    rop = None
    try:
        prev = None
        for i, sp in enumerate(sop_paths):
            imp = stage.createNode("sopimport", f"cgp_usdimport_{i}")
            imp.parm("soppath").set(sp)
            if prev is not None:
                imp.setInput(0, prev)
            prev = imp
            imports.append(imp)
        rop = stage.createNode("usd_rop", "cgp_usd_tmp")
        rop.setInput(0, prev)
        rop.parm("lopoutput").set(filepath.replace("\\", "/"))
        # Flatten the composed stage into one self-contained layer so the export is a
        # single file — the default style writes node-path-derived sidecar .usd files.
        try:
            rop.parm("savestyle").set("flattenstage")
        except Exception:
            pass
        try:
            if rop.parm("trange"):
                rop.parm("trange").set(1 if is_anim else 0)
                if is_anim:
                    _set_rop_frames(rop, s, e)
        except Exception:
            pass
        rop.render()
        return os.path.exists(filepath)
    except Exception as ex:
        _log(f"USD export failed: {ex}")
        return False
    finally:
        for n in (rop, *imports):
            if n:
                try:
                    n.destroy()
                except Exception:
                    pass


def _export(sop_paths, filepath, is_anim, s, e):
    fmt = STATE.publish_format
    if not sop_paths:
        return False
    os.makedirs(os.path.dirname(filepath), exist_ok=True)
    if fmt == ".abc":
        return _export_abc(sop_paths, filepath, is_anim, s, e)
    if fmt == ".fbx":
        return _export_fbx(sop_paths, filepath, is_anim, s, e)
    if fmt == ".usd":
        return _export_usd(sop_paths, filepath, is_anim, s, e)
    _log(f"Unknown publish format {fmt}")
    return False


def _run_publish():
    """Export the selection (or whole scene) to disk. Returns (ok, publish_folder)."""
    nodes = _publish_nodes()
    if not nodes:
        if STATE.publish_whole_scene:
            _status_bar("MuffinPipeline: Whole Scene is on but /obj has no geometry to export.",
                        hou.severityType.Warning)
        else:
            _status_bar("MuffinPipeline: Nothing selected — select nodes or tick Whole Scene.",
                        hou.severityType.Warning)
        return False, None

    # Resolve nodes -> SOP paths, keeping a label per node for separate-file naming.
    resolved = []
    for n in nodes:
        sp = _sop_path_for(n)
        if sp:
            resolved.append((n, sp))
    if not resolved:
        _status_bar("MuffinPipeline: Selected nodes have no exportable geometry.",
                    hou.severityType.Warning)
        return False, None

    is_shot = STATE.category == "Shots"
    pub = os.path.join(STATE.task_path, "cache") if is_shot else _resolve_publish_folder()
    if not pub:
        _status_bar("MuffinPipeline: Could not resolve publish folder.", hou.severityType.Warning)
        return False, None
    os.makedirs(pub, exist_ok=True)

    abbr = TASK_ABBR.get(STATE.task_type, "task")
    fmt = STATE.publish_format
    s, e, is_anim = _frame_range()
    rng = f"_f{s:04d}_f{e:04d}"
    separate = STATE.publish_separate and not STATE.publish_whole_scene

    if is_shot:
        # Shot caches are ALWAYS one file per object so the assembly can assign each one.
        for node, sp in resolved:
            on = _safe_name(node.name())
            if "cam" in node.name().lower():
                fn = f"{STATE.entity}_{on}_cam{rng}{fmt}"
            else:
                fn = f"{STATE.entity}_{on}_{abbr}{rng}{fmt}"
            _export([sp], os.path.join(pub, fn), is_anim, s, e)
    elif separate:
        for node, sp in resolved:
            on = _safe_name(node.name())
            if STATE.task_type == "Lookdev" and fmt in (".usd",):
                fn = f"{STATE.entity}_lkdev_{on}{fmt}"
            else:
                fn = f"{STATE.entity}_{on}_{abbr}{fmt}"
            _export([sp], os.path.join(pub, fn), is_anim, s, e)
    else:
        if STATE.task_type == "Lookdev" and fmt in (".usd",):
            fn = f"{STATE.entity}_lkdev{fmt}"
        else:
            fn = f"{STATE.entity}_{abbr}{fmt}"
        _export([sp for _n, sp in resolved], os.path.join(pub, fn), is_anim, s, e)

    return True, pub


def _review_submit_module():
    """core.dcc.review_submit_qt with the repo ROOT appended to sys.path."""
    root = _standalone_root()
    if root not in sys.path:
        sys.path.append(root)
    from core.dcc import review_submit_qt
    return review_submit_qt


def _playblast_for_review(out_dir):
    """Flipbook the playbar range of the Scene Viewer to a JPG sequence in out_dir."""
    viewer = hou.ui.paneTabOfType(hou.paneTabType.SceneViewer)
    if viewer is None:
        raise RuntimeError("No Scene Viewer to flipbook from.")
    start, end = hou.playbar.playbackRange()
    name = f"{str(STATE.entity).replace(' ', '_')}_{STATE.task_type}_playblast"
    out = os.path.join(out_dir, name + ".$F4.jpg").replace("\\", "/")
    settings = viewer.flipbookSettings().stash()
    settings.output(out)
    settings.frameRange((int(start), int(end)))
    settings.outputToMPlay(False)
    try:
        settings.useResolution(True)
        settings.resolution((int(STATE.render_res_w or 1920), int(STATE.render_res_h or 1080)))
    except Exception:
        pass
    viewer.flipbook(viewer.curViewport(), settings)
    import glob as _glob
    frames = sorted(_glob.glob(os.path.join(out_dir, name + ".*.jpg")))
    # One movie for review (ffmpeg); keeps the JPG frames if ffmpeg isn't available.
    try:
        from core import reviews as _rv
        mov = _rv.encode_movie(frames, os.path.join(out_dir, name + ".mp4"), hou.fps())
        if mov:
            return [mov]
    except Exception as e:
        _log(f"playblast movie encode skipped: {e}")
    return frames


def op_submit_review(note="", default_status=True):
    """Open 'Submit for Review' for the current task. Returns the revision entry or None."""
    if not STATE.reg_path or not os.path.exists(STATE.reg_path) or not STATE.task_id:
        _status_bar("MuffinPipeline: No task context — open the task from the dashboard.",
                    hou.severityType.Warning)
        return None
    try:
        mod = _review_submit_module()
        return mod.open_submit_dialog(
            os.path.dirname(STATE.reg_path), STATE.task_id, _playblast_for_review,
            parent=hou.qt.mainWindow(), note=note, source="Houdini",
            default_status="Waiting For Approval" if default_status else None)
    except Exception as e:
        _status_bar(f"MuffinPipeline: Submit for Review failed: {e}", hou.severityType.Error)
        return None


# --------------------------------------------------------------------------------------
# Operations: Load published asset (e.g. a Blender model -> Solaris for lookdev)
# --------------------------------------------------------------------------------------
# Referenced as USD. Alembic goes through a SOP Import instead: Blender writes each object as
# its own root in an .abc, and a USD reference can only bring in one root prim.
_USD_LIKE = (".usd", ".usda", ".usdc", ".usdz")


def _safe_prim_name(name):
    out = "".join(c if (c.isalnum() or c == "_") else "_" for c in (name or "asset"))
    return ("_" + out) if out[:1].isdigit() else out


def load_asset_lop(path, asset, stage_path="/stage"):
    """Bring a published asset into Solaris at /assets/<asset>: USD through an Asset Reference
    LOP, Alembic / FBX / OBJ / bgeo through a SOP Import (all objects kept). The node is named
    after the asset. Wires after the selected LOP if there is one. Returns the new node's path."""
    stage = hou.node(stage_path) or hou.node("/").createNode("lopnet", stage_path.strip("/") or "stage")
    fwd = path.replace("\\", "/")
    name = _safe_prim_name(asset)
    prim = "/assets/" + name
    ext = os.path.splitext(path)[1].lower()
    selected = [n for n in hou.selectedNodes() if n.parent() == stage]
    upstream = selected[0] if selected else stage.displayNode()
    if ext in _USD_LIKE:
        node = stage.createNode("assetreference", name)
        for pn, val in (("primpath", prim),
                        ("inputsrc", "0"),              # File (not the second input)
                        ("filepath", fwd),
                        ("filerefprim", "automaticPrim"),   # default prim, or first root (Blender exports)
                        ("primkind", "__automatic__")):  # Kind: Automatic (the node's own default)
            p = node.parm(pn)
            if p is not None:
                try:
                    p.set(val)
                except Exception:
                    pass
    else:
        geo = _load_asset_geo(path, asset)
        node = stage.createNode("sopimport", name)
        node.parm("soppath").set(geo.displayNode().path() if geo.displayNode() else geo.path())
        node.parm("primpath").set(prim)
        for pn, val in (("enable_pathprefix", True), ("pathprefix", prim),
                        # Alembic paths are absolute (/Crate/Cube): prefix those too
                        ("enable_prefixabsolutepaths", True), ("prefixabsolutepaths", True)):
            p = node.parm(pn)
            if p is not None:
                p.set(val)
    if upstream is not None and upstream != node:
        try:
            node.setInput(0, upstream)
        except Exception:
            pass
    node.moveToGoodPosition()
    node.setDisplayFlag(True)
    node.setSelected(True, clear_all_selected=True)
    _log(f"Loaded {os.path.basename(path)} into {stage.path()} at {prim}")
    return node.path()


def _load_asset_geo(path, asset):
    """Classic /obj geometry node reading the published file."""
    fwd = path.replace("\\", "/")
    ext = os.path.splitext(path)[1].lower()
    geo = hou.node("/obj").createNode("geo", _safe_prim_name(asset))
    if ext in (".usd", ".usda", ".usdc", ".usdz"):
        n = geo.createNode("usdimport")
        n.parm("filepath1").set(fwd)
    elif ext == ".abc":
        n = geo.createNode("alembic")
        n.parm("fileName").set(fwd)
    else:
        n = geo.createNode("file")
        n.parm("file").set(fwd)
    n.setDisplayFlag(True)
    n.setRenderFlag(True)
    geo.moveToGoodPosition()
    return geo


def load_asset_obj(path, asset):
    geo = _load_asset_geo(path, asset)
    _log(f"Loaded {os.path.basename(path)} into {geo.path()}")
    return geo.path()


def op_load_asset():
    """Pick a published asset (any DCC's publish) and load it: Solaris Asset Reference, or OBJ."""
    project = _project_root()
    if not project:
        _status_bar("MuffinPipeline: open a task from the hub first (no project).", hou.severityType.Warning)
        return None
    root = _standalone_root()
    if root not in sys.path:
        sys.path.append(root)
    from core.dcc import asset_loader_qt

    def on_load(path, asset, mode):
        return load_asset_lop(path, asset) if mode == "lop" else load_asset_obj(path, asset)
    return asset_loader_qt.show(
        project,
        [("lop", "Solaris: Asset Reference in /stage at /assets/<asset> (for lookdev / layout)"),
         ("obj", "OBJ: geometry node in /obj")],
        on_load,
        formats=(".usd", ".usda", ".usdc", ".usdz", ".abc", ".fbx", ".obj", ".bgeo", ".sc", ".gz"),
        parent=hou.qt.mainWindow())


def op_scene_inventory():
    """Published files loaded in this scene, their versions, and Update buttons."""
    root = _standalone_root()
    if root not in sys.path:
        sys.path.append(root)
    from core.dcc import inventory_qt
    return inventory_qt.show("Houdini", hou.qt.mainWindow())


def op_submit_farm():
    """Send this scene to the render farm (Deadline, or this machine's local queue)."""
    root = _standalone_root()
    if root not in sys.path:
        sys.path.append(root)
    from ui.farm_dialog import FarmSubmitDialog
    FarmSubmitDialog.from_env(hou.hipFile.path(), "Houdini", hou.qt.mainWindow()).exec()


def _validate_before_publish():
    """Pre-publish checks (core/validate.py). False = errors remain or the artist cancelled."""
    try:
        root = _standalone_root()
        if root not in sys.path:
            sys.path.append(root)
        from core import validate
        from core.dcc import validate_qt
    except Exception as e:
        print(f"MuffinPipeline: publish checks unavailable ({e})")
        return True
    items = [n.path() for n in (_publish_nodes() or [])]
    ctx = validate.context_for_task(STATE.task_id, items=items)
    return validate_qt.check_before_publish("Houdini", ctx, hou.qt.mainWindow())


def op_publish(to_kitsu=False):
    """Publish the selection (or whole scene). Applies the chosen status, snaps a
    thumbnail, saves the working file (refreshing *_master when 'Update Master' is on).
    When to_kitsu is True, also pushes status / thumbnail / comment."""
    if not _validate_before_publish():
        return
    t0 = time.time()
    ok, pub = _run_publish()
    if not ok:
        return
    try:   # numbered copy + ledger, asset usage, activity log (core/publish_hooks.py)
        from core import publish_hooks
        publish_hooks.after_publish("Houdini", pub, t0, hou.hipFile.path())
    except Exception as e:
        print(f"MuffinPipeline: after-publish hooks failed: {e}")

    if not _is_untitled():
        try:
            hou.hipFile.save()
        except Exception as e:
            _log(f"Could not save working file on publish: {e}")
        _copy_to_master(hou.hipFile.path())

    # Submit for Review (pick a render / flipbook). When the chosen status is Waiting For
    # Approval, the submission sets it, so the supervisor gets one notification.
    new_status = STATE.publish_status
    review_entry = None
    if STATE.publish_review:
        review_entry = op_submit_review(
            note=STATE.publish_notes,
            default_status=(new_status in ("Waiting For Approval", "NO CHANGE")))
    if review_entry and new_status == "Waiting For Approval":
        new_status = "NO CHANGE"
    status_changed = _set_task_status(new_status)
    if review_entry:
        try:
            with open(STATE.reg_path, "r") as f:
                cur = next((t.get("status") for t in json.load(f).get("tasks", [])
                            if t.get("id") == STATE.task_id), None)
        except Exception:
            cur = None
        if cur and (status_changed or cur == "Waiting For Approval"):
            status_changed, new_status = True, cur
    thumb, tmsg = capture_task_thumbnail(prefer_render=STATE.publish_use_render_thumb)
    _log(f"Auto thumbnail: {tmsg}")
    status_line = f"\nStatus -> {new_status}" if status_changed else ""

    if to_kitsu and review_entry:
        # The review submission already posted status + note + preview to Kitsu.
        to_kitsu = False
        status_line += "\nKitsu: updated by the review submission."
    if to_kitsu:
        note = STATE.publish_notes.strip() or None
        if status_changed or thumb or note:
            fire_kitsu_sync(STATE.reg_path, STATE.entity, STATE.category, STATE.task_type,
                            status=(new_status if status_changed else None),
                            thumbnail=thumb, comment=note)
            kmsg = "Kitsu update dispatched (status / thumbnail / comment)."
        else:
            kmsg = "Nothing to send to Kitsu — pick a status or add a note."
        _info_dialog("Publish to Kitsu", f"Published -> {pub}{status_line}\n\n{kmsg}")
    else:
        _info_dialog("Publish", f"Published -> {pub}{status_line}")
    _refresh_panels()


# --------------------------------------------------------------------------------------
# Operations: Assembly
# --------------------------------------------------------------------------------------
_CAM_CACHE_RE = re.compile(r"_cam_f\d+_f\d+\.(abc|usd|usda|usdc|fbx)$", re.IGNORECASE)
_CACHE_EXTS = (".abc", ".usd", ".usda", ".usdc", ".fbx", ".bgeo", ".bgeo.sc")


def _shot_root_from_task_path():
    if not STATE.task_path:
        return None
    parts = os.path.normpath(STATE.task_path).replace("\\", "/").split("/")
    if "Shots" in parts:
        idx = parts.index("Shots")
        if len(parts) > idx + 1:
            return os.path.normpath("/".join(parts[:idx + 2]))
    return None


def scan_lookdev():
    """Published lookdev files: Assets/<cat>/<asset>/Publish/*_lkdev.(usd|abc)."""
    root = _project_root()
    out = []
    if not root:
        return out
    assets_dir = os.path.join(root, "Assets")
    if not os.path.isdir(assets_dir):
        return out
    for cat in os.listdir(assets_dir):
        cat_p = os.path.join(assets_dir, cat)
        if not os.path.isdir(cat_p):
            continue
        for asset in os.listdir(cat_p):
            pub = os.path.join(cat_p, asset, "Publish")
            if not os.path.isdir(pub):
                continue
            for f in os.listdir(pub):
                if "_lkdev" in f.lower() and f.lower().endswith((".usd", ".usda", ".usdc", ".abc")):
                    out.append({"name": f, "path": os.path.join(pub, f), "asset": asset})
    return out


def scan_caches(anim_only=False):
    """Published caches across all departments of the current shot."""
    shot_root = _shot_root_from_task_path()
    out = []
    if not shot_root or not os.path.isdir(shot_root):
        return out
    seen = set()
    for dept in os.listdir(shot_root):
        for sub in ("cache", "Publish"):
            scan = os.path.join(shot_root, dept, sub)
            if not os.path.isdir(scan):
                continue
            for f in os.listdir(scan):
                low = f.lower()
                if not low.endswith(_CACHE_EXTS):
                    continue
                if anim_only and "_anim_" not in low:
                    continue
                if f in seen:
                    continue
                seen.add(f)
                out.append({"name": f, "path": os.path.join(scan, f)})
    return out


def _find_camera_caches():
    shot_root = _shot_root_from_task_path()
    if not shot_root or not os.path.isdir(shot_root):
        return []
    found = []
    for dept in os.listdir(shot_root):
        for sub in ("cache", "Publish", ""):
            scan = os.path.join(shot_root, dept, sub) if sub else os.path.join(shot_root, dept)
            if not os.path.isdir(scan):
                continue
            for f in os.listdir(scan):
                if _CAM_CACHE_RE.search(f):
                    full = os.path.join(scan, f)
                    try:
                        found.append((full, os.path.getmtime(full)))
                    except Exception:
                        found.append((full, 0))
    found.sort(key=lambda x: x[1], reverse=True)
    seen, out = set(), []
    for p, _ in found:
        b = os.path.basename(p)
        if b not in seen:
            seen.add(b)
            out.append(p)
    return out


def op_import_camera():
    cams = _find_camera_caches()
    if not cams:
        _status_bar("MuffinPipeline: No camera cache found in this shot (*_cam_f####_f####).",
                    hou.severityType.Warning)
        return
    chosen = cams[0]
    ext = os.path.splitext(chosen)[1].lower()
    obj = hou.node("/obj")
    try:
        if ext == ".abc":
            # Alembic Archive builds the OBJ hierarchy, including the camera, at /obj.
            arc = obj.createNode("alembicarchive", "cgp_cam")
            arc.parm("fileName").set(chosen.replace("\\", "/"))
            try:
                arc.parm("buildHierarchy").pressButton()
            except Exception:
                pass
            arc.moveToGoodPosition()
        else:
            # Non-Alembic camera cache: bring it in for review; the camera transform may
            # need wiring up manually depending on the file's contents.
            op_import_cache(chosen)
            return
        _log(f"Imported camera cache: {os.path.basename(chosen)}")
        _status_bar(f"MuffinPipeline: Imported camera {os.path.basename(chosen)}")
    except Exception as e:
        _status_bar(f"MuffinPipeline: Camera import failed: {e}", hou.severityType.Error)


def op_import_cache(cache_path):
    """Import a published cache as a geo/SOP for assembly review."""
    if not cache_path or not os.path.exists(cache_path):
        _status_bar("MuffinPipeline: Cache file not found.", hou.severityType.Warning)
        return
    ext = os.path.splitext(cache_path)[1].lower()
    name = "cgp_" + os.path.splitext(os.path.basename(cache_path))[0]
    obj = hou.node("/obj")
    try:
        geo = obj.createNode("geo", name[:60])
        fwd = cache_path.replace("\\", "/")
        if ext in (".usd", ".usda", ".usdc"):
            n = geo.createNode("usdimport")
            n.parm("filepath1").set(fwd)
        elif ext == ".fbx":
            n = geo.createNode("file")
            n.parm("file").set(fwd)
        else:
            n = geo.createNode("alembic")
            n.parm("fileName").set(fwd)
        try:
            n.setDisplayFlag(True)
            n.setRenderFlag(True)
        except Exception:
            pass
        geo.moveToGoodPosition()
        _log(f"Imported cache: {os.path.basename(cache_path)}")
        _status_bar(f"MuffinPipeline: Imported {os.path.basename(cache_path)}")
    except Exception as e:
        _status_bar(f"MuffinPipeline: Cache import failed: {e}", hou.severityType.Error)


def op_import_lookdev(lookdev_path):
    if not lookdev_path or not os.path.exists(lookdev_path):
        _status_bar("MuffinPipeline: Lookdev file not found.", hou.severityType.Warning)
        return
    op_import_cache(lookdev_path)


# --------------------------------------------------------------------------------------
# Operations: Render (batch to Shots/<shot>/Render/<task>_v###)
# --------------------------------------------------------------------------------------
def _render_rop_candidates():
    """Existing render ROPs (Karma/Mantra/USD Render) under /out."""
    out = hou.node("/out")
    rops = []
    if out:
        for n in out.children():
            try:
                if n.type().name() in ("karma", "ifd", "usdrender", "usdrender_rop"):
                    rops.append(n.path())
            except Exception:
                continue
    return rops


def _render_output_dir():
    root = _entity_root()
    if not root:
        return None
    base = os.path.join(root, "Render")
    abbr = TASK_ABBR.get(STATE.task_type, "task")
    v = get_latest_version(STATE.task_path) if STATE.task_path else 0
    folder = os.path.join(base, f"{abbr}_v{max(v, 1):03d}")
    os.makedirs(folder, exist_ok=True)
    return folder


def _picture_parm(rop):
    for pn in ("picture", "vm_picture", "outputimage", "lopoutput"):
        if rop.parm(pn):
            return rop.parm(pn)
    return None


def op_render():
    """Batch render the chosen/auto ROP to the entity's Render folder."""
    out_dir = _render_output_dir()
    if not out_dir:
        _status_bar("MuffinPipeline: No task context for render output.", hou.severityType.Warning)
        return

    rop = None
    if STATE.render_rop and hou.node(STATE.render_rop):
        rop = hou.node(STATE.render_rop)
    else:
        cands = _render_rop_candidates()
        if cands:
            rop = hou.node(cands[0])
        else:
            out = hou.node("/out") or hou.node("/").createNode("ropnet", "out")
            rop = out.createNode("karma", "cgp_render")
            rop.moveToGoodPosition()

    pp = _picture_parm(rop)
    if pp is None:
        _status_bar(f"MuffinPipeline: Render ROP {rop.path()} has no output parameter.",
                    hou.severityType.Error)
        return
    out_path = os.path.join(out_dir, f"{STATE.entity}.$F4.{STATE.render_format}")
    pp.set(out_path.replace("\\", "/"))

    is_range = STATE.render_range_mode != "Single Frame"
    try:
        if rop.parm("trange"):
            rop.parm("trange").set(1 if is_range else 0)
        if is_range:
            _set_rop_frames(rop, STATE.render_start, STATE.render_end)
    except Exception:
        pass

    try:
        _status_bar(f"MuffinPipeline: Rendering {rop.path()} -> {out_dir}")
        rop.render()
        _log(f"Render complete -> {out_dir}")
        if STATE.render_as_thumbnail:
            _, tmsg = capture_task_thumbnail(prefer_render=True)
            _log(f"Render thumbnail: {tmsg}")
        _info_dialog("Render", f"Done Render -> {out_dir}")
    except Exception as e:
        _status_bar(f"MuffinPipeline: Render failed: {e}", hou.severityType.Error)


# --------------------------------------------------------------------------------------
# Dialog helpers
# --------------------------------------------------------------------------------------
def _info_dialog(title, message):
    try:
        hou.ui.displayMessage(message, title=title)
    except Exception:
        _log(f"{title}: {message}")


# --------------------------------------------------------------------------------------
# UI: Python Panel
# --------------------------------------------------------------------------------------
_PANELS = []


def _refresh_panels():
    for p in list(_PANELS):
        try:
            p.refresh_state()
        except Exception:
            try:
                _PANELS.remove(p)
            except Exception:
                pass


def create_panel_widget():
    """Entry point called by python_panels/muffinpipeline.pypanel's createInterface()."""
    # Ensure background services are running even if the panel is opened before/without
    # a dashboard launch (e.g. a persistent install).
    boot()
    return CGPHoudiniPanel()


class CGPHoudiniPanel(QtWidgets.QWidget):
    """MuffinPipeline panel: header (Dashboard / Save / Version Up / Project + Task labels)
    plus Publish / Assembly / Render tabs."""

    def __init__(self, parent=None):
        super(CGPHoudiniPanel, self).__init__(parent)
        self._build_ui()
        _PANELS.append(self)
        self.refresh_state()
        self.destroyed.connect(self._on_destroyed)

    def _on_destroyed(self, *args):
        try:
            _PANELS.remove(self)
        except Exception:
            pass

    # --- construction --------------------------------------------------------------
    def _build_ui(self):
        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(6)

        # Header
        self.lbl_project = QtWidgets.QLabel("Project: -")
        self.lbl_task = QtWidgets.QLabel("Task: -")
        self.lbl_project.setStyleSheet("font-weight: bold;")
        self.lbl_task.setStyleSheet("color: #6cc;")
        root.addWidget(self.lbl_project)
        root.addWidget(self.lbl_task)

        btn_row = QtWidgets.QHBoxLayout()
        b_dash = QtWidgets.QPushButton("Open Dashboard")
        b_save = QtWidgets.QPushButton("Save")
        b_ver = QtWidgets.QPushButton("Version Up")
        b_dash.clicked.connect(lambda: op_open_dashboard())
        b_save.clicked.connect(lambda: op_save())
        b_ver.clicked.connect(lambda: op_save_version())
        b_inv = QtWidgets.QPushButton("Inventory")
        b_inv.setToolTip("Published assets / caches in this scene: which version, what's outdated, update.")
        b_inv.clicked.connect(lambda: op_scene_inventory())
        b_farm = QtWidgets.QPushButton("Farm…")
        b_farm.setToolTip("Render on Deadline (or this machine's queue); the result comes back to Review.")
        b_farm.clicked.connect(lambda: op_submit_farm())
        for b in (b_dash, b_save, b_ver, b_inv, b_farm):
            btn_row.addWidget(b)
        root.addLayout(btn_row)

        tabs = QtWidgets.QTabWidget()
        tabs.addTab(self._build_publish_tab(), "Publish")
        tabs.addTab(self._build_assembly_tab(), "Assembly")
        tabs.addTab(self._build_render_tab(), "Render")
        root.addWidget(tabs, 1)

    def _build_publish_tab(self):
        w = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(w)

        form = QtWidgets.QFormLayout()
        self.cmb_format = QtWidgets.QComboBox()
        self.cmb_format.addItems([".abc", ".usd", ".fbx"])
        self.cmb_format.currentTextChanged.connect(
            lambda t: setattr(STATE, "publish_format", t))
        form.addRow("Format", self.cmb_format)

        self.cmb_range = QtWidgets.QComboBox()
        self.cmb_range.addItems(["STILL", "SLIDER", "CUSTOM"])
        self.cmb_range.currentTextChanged.connect(self._on_range_changed)
        form.addRow("Range", self.cmb_range)

        rng_row = QtWidgets.QHBoxLayout()
        self.spn_start = QtWidgets.QSpinBox()
        self.spn_end = QtWidgets.QSpinBox()
        for sp, val in ((self.spn_start, STATE.start_frame), (self.spn_end, STATE.end_frame)):
            sp.setRange(-100000, 100000)
            sp.setValue(val)
        self.spn_start.valueChanged.connect(lambda v: setattr(STATE, "start_frame", v))
        self.spn_end.valueChanged.connect(lambda v: setattr(STATE, "end_frame", v))
        rng_row.addWidget(QtWidgets.QLabel("Start"))
        rng_row.addWidget(self.spn_start)
        rng_row.addWidget(QtWidgets.QLabel("End"))
        rng_row.addWidget(self.spn_end)
        self.rng_widget = QtWidgets.QWidget()
        self.rng_widget.setLayout(rng_row)
        self.rng_widget.setEnabled(STATE.range_mode == "CUSTOM")   # only CUSTOM uses these
        form.addRow("Frames", self.rng_widget)
        lay.addLayout(form)

        self.chk_separate = QtWidgets.QCheckBox("Separate file per node")
        self.chk_whole = QtWidgets.QCheckBox("Whole Scene (ignore selection)")
        self.chk_master = QtWidgets.QCheckBox("Update Master File")
        self.chk_master.setChecked(True)
        self.chk_render_thumb = QtWidgets.QCheckBox("Render as Thumbnail")
        self.chk_separate.toggled.connect(lambda v: setattr(STATE, "publish_separate", v))
        self.chk_whole.toggled.connect(lambda v: setattr(STATE, "publish_whole_scene", v))
        self.chk_master.toggled.connect(lambda v: setattr(STATE, "update_master", v))
        self.chk_render_thumb.toggled.connect(lambda v: setattr(STATE, "publish_use_render_thumb", v))
        for c in (self.chk_separate, self.chk_whole, self.chk_master, self.chk_render_thumb):
            lay.addWidget(c)

        self.cmb_status = QtWidgets.QComboBox()
        self.cmb_status.addItems(STATUS_CHOICES)
        self.cmb_status.currentTextChanged.connect(lambda t: setattr(STATE, "publish_status", t))
        lay.addWidget(QtWidgets.QLabel("Status on Publish"))
        lay.addWidget(self.cmb_status)

        lay.addWidget(QtWidgets.QLabel("Kitsu note (for Publish to Kitsu)"))
        self.txt_notes = QtWidgets.QPlainTextEdit()
        self.txt_notes.setMaximumHeight(56)
        self.txt_notes.textChanged.connect(
            lambda: setattr(STATE, "publish_notes", self.txt_notes.toPlainText()))
        lay.addWidget(self.txt_notes)

        self.chk_review = QtWidgets.QCheckBox("Submit for review after Publish (pick render / flipbook)")
        self.chk_review.setChecked(STATE.publish_review)
        self.chk_review.toggled.connect(lambda v: setattr(STATE, "publish_review", v))
        lay.addWidget(self.chk_review)
        b_review = QtWidgets.QPushButton("Submit for Review…")
        b_review.setToolTip("Send a render or flipbook to the supervisor without publishing.")
        b_review.clicked.connect(lambda: op_submit_review(STATE.publish_notes))
        lay.addWidget(b_review)

        b_thumb = QtWidgets.QPushButton("Snapshot Thumbnail")
        b_pub = QtWidgets.QPushButton("PUBLISH")
        b_pub_k = QtWidgets.QPushButton("Publish to Kitsu")
        b_thumb.clicked.connect(self._snapshot_thumb)
        b_pub.clicked.connect(lambda: op_publish(to_kitsu=False))
        b_pub_k.clicked.connect(lambda: op_publish(to_kitsu=True))
        lay.addWidget(b_thumb)
        lay.addWidget(b_pub)
        lay.addWidget(b_pub_k)
        lay.addStretch(1)
        return w

    def _build_assembly_tab(self):
        w = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(w)
        b_load = QtWidgets.QPushButton("Load Asset…")
        b_load.setToolTip("Bring a published asset into this scene: Solaris Asset Reference (lookdev / layout) "
                          "or /obj geometry.")
        b_load.clicked.connect(lambda: op_load_asset())
        lay.addWidget(b_load)
        b_refresh = QtWidgets.QPushButton("Refresh")
        b_refresh.clicked.connect(self._assembly_refresh)
        lay.addWidget(b_refresh)

        lay.addWidget(QtWidgets.QLabel("Lookdev (Assets):"))
        self.lst_lookdev = QtWidgets.QListWidget()
        lay.addWidget(self.lst_lookdev, 1)
        b_imp_lk = QtWidgets.QPushButton("Import Selected Lookdev")
        b_imp_lk.clicked.connect(self._import_selected_lookdev)
        lay.addWidget(b_imp_lk)

        lay.addWidget(QtWidgets.QLabel("Caches (Shot):"))
        self.chk_anim_only = QtWidgets.QCheckBox("Anim Only")
        self.chk_anim_only.toggled.connect(lambda _v: self._assembly_refresh())
        lay.addWidget(self.chk_anim_only)
        self.lst_caches = QtWidgets.QListWidget()
        lay.addWidget(self.lst_caches, 1)
        b_imp_cache = QtWidgets.QPushButton("Import Selected Cache")
        b_imp_cam = QtWidgets.QPushButton("Import Camera")
        b_imp_cache.clicked.connect(self._import_selected_cache)
        b_imp_cam.clicked.connect(lambda: op_import_camera())
        lay.addWidget(b_imp_cache)
        lay.addWidget(b_imp_cam)
        return w

    def _build_render_tab(self):
        w = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(w)
        form = QtWidgets.QFormLayout()

        self.cmb_rop = QtWidgets.QComboBox()
        self.cmb_rop.currentTextChanged.connect(
            lambda t: setattr(STATE, "render_rop", "" if t == "(auto / create Karma)" else t))
        form.addRow("ROP", self.cmb_rop)

        self.cmb_render_range = QtWidgets.QComboBox()
        self.cmb_render_range.addItems(["Frame Range", "Single Frame"])
        self.cmb_render_range.currentTextChanged.connect(
            lambda t: setattr(STATE, "render_range_mode", t))
        form.addRow("Range", self.cmb_render_range)

        r_row = QtWidgets.QHBoxLayout()
        self.spn_rstart = QtWidgets.QSpinBox()
        self.spn_rend = QtWidgets.QSpinBox()
        for sp, val in ((self.spn_rstart, STATE.render_start), (self.spn_rend, STATE.render_end)):
            sp.setRange(-100000, 100000)
            sp.setValue(val)
        self.spn_rstart.valueChanged.connect(lambda v: setattr(STATE, "render_start", v))
        self.spn_rend.valueChanged.connect(lambda v: setattr(STATE, "render_end", v))
        r_row.addWidget(QtWidgets.QLabel("Start"))
        r_row.addWidget(self.spn_rstart)
        r_row.addWidget(QtWidgets.QLabel("End"))
        r_row.addWidget(self.spn_rend)
        rw = QtWidgets.QWidget()
        rw.setLayout(r_row)
        form.addRow("Frames", rw)

        self.cmb_rformat = QtWidgets.QComboBox()
        self.cmb_rformat.addItems(["exr", "png", "jpg"])
        self.cmb_rformat.currentTextChanged.connect(lambda t: setattr(STATE, "render_format", t))
        form.addRow("Format", self.cmb_rformat)
        lay.addLayout(form)

        self.chk_render_thumb2 = QtWidgets.QCheckBox("Set render as task thumbnail")
        self.chk_render_thumb2.setChecked(True)
        self.chk_render_thumb2.toggled.connect(lambda v: setattr(STATE, "render_as_thumbnail", v))
        lay.addWidget(self.chk_render_thumb2)

        b_render = QtWidgets.QPushButton("RENDER")
        b_render.clicked.connect(lambda: op_render())
        lay.addWidget(b_render)
        lay.addStretch(1)
        return w

    # --- behaviour -----------------------------------------------------------------
    def _on_range_changed(self, text):
        STATE.range_mode = text
        self.rng_widget.setEnabled(text == "CUSTOM")

    def _snapshot_thumb(self):
        path, msg = capture_task_thumbnail(prefer_render=False)
        _info_dialog("Thumbnail", msg)

    def _assembly_refresh(self):
        self.lst_lookdev.clear()
        for item in scan_lookdev():
            li = QtWidgets.QListWidgetItem(f"{item['asset']}  —  {item['name']}")
            li.setData(QtCore.Qt.UserRole, item["path"])
            self.lst_lookdev.addItem(li)
        self.lst_caches.clear()
        for item in scan_caches(anim_only=self.chk_anim_only.isChecked()):
            li = QtWidgets.QListWidgetItem(item["name"])
            li.setData(QtCore.Qt.UserRole, item["path"])
            self.lst_caches.addItem(li)

    def _import_selected_lookdev(self):
        it = self.lst_lookdev.currentItem()
        if it:
            op_import_lookdev(it.data(QtCore.Qt.UserRole))

    def _import_selected_cache(self):
        it = self.lst_caches.currentItem()
        if it:
            op_import_cache(it.data(QtCore.Qt.UserRole))

    def _populate_rops(self):
        self.cmb_rop.blockSignals(True)
        self.cmb_rop.clear()
        self.cmb_rop.addItem("(auto / create Karma)")
        for p in _render_rop_candidates():
            self.cmb_rop.addItem(p)
        self.cmb_rop.blockSignals(False)

    def refresh_state(self):
        self.lbl_project.setText(f"Project: {_project_name()}")
        ent = STATE.entity or "-"
        ttype = STATE.task_type or "-"
        self.lbl_task.setText(f"Task: {ent}  ({ttype})")
        try:
            self._populate_rops()
        except Exception:
            pass


# --------------------------------------------------------------------------------------
# Bootstrap
# --------------------------------------------------------------------------------------
_booted = False


def boot():
    """Idempotent background init: read env, set $JOB, register watcher + hip callback,
    apply color management. Safe to call from 123.py, 456.py, and the panel."""
    global _booted
    _read_env_into_state()
    _save_new_scene_if_requested()
    _ensure_task_context_from_scene(force=False)
    _set_job_var()
    _register_hip_callback()
    _start_command_watcher()
    if not _booted:
        _apply_color_management()
        _booted = True
        _schedule_dock_shelf()
        _log("MuffinPipeline Houdini initialized.")


def _dock_shelf():
    """Make sure the MuffinPipeline shelf tab is visible. A shelf defined in a .shelf file
    on HOUDINI_PATH only shows if it's in a shelf set, and a fresh Houdini version (new
    prefs folder) has none. Skips when some docked shelf already carries our Panel tool
    (e.g. a user-made shelf that bundles it with other tools)."""
    try:
        shelf = hou.shelves.shelves().get("muffinpipeline")
        if shelf is None:
            _log("Shelf 'muffinpipeline' not found on HOUDINI_PATH; not docking.")
            return
        dock = hou.ui.curDesktop().shelfDock()
        sets = dock.shelfSets() if dock else ()
        for ss in sets:
            for sh in ss.shelves():
                if any(t.name() == "cgp_panel" for t in sh.tools()):
                    return  # already reachable
        if sets:
            sets[0].setShelves(tuple(sets[0].shelves()) + (shelf,))
            _log("Docked the MuffinPipeline shelf into '%s'." % sets[0].name())
    except Exception as e:
        _log(f"Could not dock the MuffinPipeline shelf: {e}")


def _schedule_dock_shelf():
    # The desktop/shelf dock isn't ready while 123.py/456.py run; defer to the event loop.
    try:
        import hdefereval
        hdefereval.executeDeferred(_dock_shelf)
    except Exception:
        _dock_shelf()


def initialize():
    """Public entry (mirrors Maya's initialize)."""
    boot()
