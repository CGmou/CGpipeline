"""MuffinPipeline for Nuke.

Loaded by core/dcc/nuke/menu.py, which Nuke runs because the hub launcher puts this
folder on NUKE_PATH (or install_nuke.py adds it to ~/.nuke/init.py).

  - Task context from the hub's CGP_* environment, or derived from the open script's
    path (a folder above it holding registry.json).
  - "MuffinPipeline" menu + a dockable panel: Save, Version Up, Create Write, Render,
    Publish (+ status), Submit for Review (render or a viewer "playblast" -> mp4),
    Thumbnail, Open Dashboard.
  - New task scripts get the task's frame range and the project fps, and are saved as
    <task>/<entity>_<abbr>_wip_v001.nk.
  - Heartbeat (nuke_session.json) + command file so the hub opens tasks in this Nuke.

Never put core/dcc on sys.path: core/dcc/nuke would shadow Foundry's `nuke` module.
Only this folder itself is on NUKE_PATH, and the repo ROOT is appended for `core`.
"""

import json
import os
import shutil
import subprocess
import sys
import time

import nuke

try:
    from PySide6 import QtCore, QtWidgets
except ImportError:        # Nuke 13-15
    from PySide2 import QtCore, QtWidgets


# ---------------------------------------------------------------------------- paths
def _system_root():
    docs = os.path.join(os.path.expanduser("~"), "Documents")
    root = os.path.join(docs, "muffinpipeline_system")
    if not os.path.isdir(root) and os.path.isdir(os.path.join(docs, "cgpipeline_system")):
        return os.path.join(docs, "cgpipeline_system")
    return root


SYSTEM_ROOT = _system_root()
SESSION_FILE = os.path.join(SYSTEM_ROOT, "nuke_session.json")
COMMAND_FILE = os.path.join(SYSTEM_ROOT, "nuke_command.json")


def _repo_root():
    env = os.environ.get("CGP_APP_MAIN", "")
    if env and os.path.exists(env):
        return os.path.dirname(env)
    try:
        with open(os.path.join(SYSTEM_ROOT, "settings.json"), "r") as f:
            ap = json.load(f).get("app_main_path", "")
        if ap and os.path.exists(ap):
            return os.path.dirname(ap)
    except Exception:
        pass
    return os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".."))


def _pkg(name):
    """Import a pipeline module (e.g. "reviews", "dcc.review_submit_qt") from the repo's
    core/ folder. Nuke already owns a module called `core`, so `import core` can't work
    here: the folder is loaded as the package `muffin_core` instead (its modules use
    relative imports, so they work under either name)."""
    import importlib
    import types
    pkg = sys.modules.get("muffin_core")
    if pkg is None:
        pkg = types.ModuleType("muffin_core")
        pkg.__path__ = [os.path.join(_repo_root(), "core")]
        pkg.__package__ = "muffin_core"
        sys.modules["muffin_core"] = pkg
    return importlib.import_module("muffin_core." + name)


def _core():
    return _pkg("utils"), _pkg("reviews"), _pkg("review")


def _log(msg):
    print("MuffinPipeline: " + str(msg))


# ---------------------------------------------------------------------------- context
class State:
    task_id = ""
    entity = ""
    task_path = ""
    task_type = ""
    category = ""
    sub_cat = ""
    reg_path = ""


STATE = State()


def _read_env():
    STATE.task_id = os.environ.get("CGP_TASK_ID", "").strip()
    STATE.entity = os.environ.get("CGP_ENTITY_NAME", "").strip()
    STATE.task_path = os.environ.get("CGP_TASK_PATH", "").strip()
    STATE.task_type = os.environ.get("CGP_TASK_TYPE", "").strip()
    STATE.category = os.environ.get("CGP_CATEGORY", "").strip()
    STATE.sub_cat = os.environ.get("CGP_SUB_CAT", "").strip()
    STATE.reg_path = os.environ.get("CGP_REGISTRY_PATH", "").strip()


def _script_path():
    try:
        name = nuke.root().name()
    except Exception:
        return ""
    return "" if not name or name == "Root" else name


def _context_from_script():
    """Fill the task context from the open .nk when the hub didn't provide it."""
    scr = _script_path()
    if not scr:
        return
    task_dir = os.path.dirname(os.path.normpath(scr))
    cur = task_dir
    for _ in range(12):
        reg = os.path.join(cur, "registry.json")
        if os.path.exists(reg):
            break
        parent = os.path.dirname(cur)
        if parent == cur:
            return
        cur = parent
    else:
        return
    try:
        with open(reg, "r") as f:
            tasks = json.load(f).get("tasks", [])
    except Exception:
        return
    norm = os.path.normcase(os.path.normpath(task_dir))
    t = next((t for t in tasks if os.path.normcase(os.path.normpath(t.get("path", ""))) == norm), None)
    if not t:
        return
    STATE.task_id, STATE.entity, STATE.task_path = t["id"], t.get("name", ""), t.get("path", "")
    STATE.task_type, STATE.category = t.get("type", ""), t.get("category", "")
    STATE.sub_cat, STATE.reg_path = t.get("sub_category", ""), reg


def has_context():
    return bool(STATE.task_id and STATE.reg_path and os.path.exists(STATE.reg_path))


def project_root():
    return os.path.dirname(STATE.reg_path) if STATE.reg_path else ""


def _task():
    try:
        with open(STATE.reg_path, "r") as f:
            return next((t for t in json.load(f).get("tasks", []) if t.get("id") == STATE.task_id), None)
    except Exception:
        return None


def _project_entry():
    """The project's hub entry (fps, color management, name) from project_index.json."""
    proj = os.path.normpath(project_root())
    try:
        with open(os.path.join(os.path.dirname(proj), "project_index.json"), "r") as f:
            return next((p for p in json.load(f) if os.path.normpath(p.get("path", "")) == proj), {})
    except Exception:
        return {}


def _project_name():
    return _project_entry().get("name") or os.path.basename(project_root()) or "-"


# ---------------------------------------------------------------------------- script setup
def apply_project_settings():
    """Frame range from the task, fps from the project, OCIO/ACES when the project uses it."""
    t = _task() or {}
    root = nuke.root()
    try:
        if t.get("frame_start") is not None and t.get("frame_end") is not None:
            root["first_frame"].setValue(int(t["frame_start"]))
            root["last_frame"].setValue(int(t["frame_end"]))
            root["lock_range"].setValue(True)
    except Exception as e:
        _log(f"frame range not set: {e}")
    entry = _project_entry()
    try:
        if entry.get("fps"):
            root["fps"].setValue(float(entry["fps"]))
    except Exception as e:
        _log(f"fps not set: {e}")
    cm = (entry.get("color_management") or "").lower()
    project_ocio = os.environ.get("CGP_OCIO", "")
    if project_ocio:   # the project names an OCIO config: use exactly that one
        try:
            root["colorManagement"].setValue("OCIO")
            root["OCIO_config"].setValue("custom")
            if not project_ocio.startswith("ocio://"):
                root["customOCIOConfigPath"].setValue(project_ocio.replace("\\", "/"))
            else:
                root["customOCIOConfigPath"].setValue(project_ocio)
        except Exception as e:
            _log(f"project OCIO config not set ({e})")
    elif "aces" in cm:
        try:
            root["colorManagement"].setValue("OCIO")
            want = "2.0" if "2.0" in cm else "1.3"
            values = root["OCIO_config"].values()
            pick = next((v for v in values if "aces" in v.lower() and want in v), None) or \
                next((v for v in values if "aces" in v.lower()), None)
            if pick:
                root["OCIO_config"].setValue(pick)
        except Exception as e:
            _log(f"OCIO not set ({e}) — set it in Project Settings if needed.")


def _work_path(version):
    utils, _r, _rv = _core()
    return os.path.normpath(os.path.join(
        STATE.task_path, utils.build_work_filename(STATE.entity, STATE.sub_cat, STATE.task_type, version, ".nk")))


def _current_version():
    import re
    m = re.search(r"_v(\d+)\.nk$", _script_path() or "", re.I)
    return int(m.group(1)) if m else 0


_last_error = ""


def _save_new_if_requested(attempt=0):
    """New task: give the empty script the task's settings and save it as v001. Nuke can
    refuse to save while it's still starting up, so retry a few times."""
    global _last_error
    target = os.environ.get("CGP_NEW_FILE_TARGET", "")
    if not target or _script_path():
        _last_error = "skipped: " + ("no CGP_NEW_FILE_TARGET" if not target else f"script is {_script_path()}")
        os.environ.pop("CGP_NEW_FILE_TARGET", None)
        return
    try:
        os.makedirs(os.path.dirname(target), exist_ok=True)
        apply_project_settings()
        nuke.scriptSaveAs(target, overwrite=1)   # our own new-task file: never prompt
        _log(f"New task script saved: {target}")
        _refresh_panels()
        # Nuke may start a fresh untitled script at the very end of its startup, after
        # menu.py — check the name stuck, else save again.
        QtCore.QTimer.singleShot(2000, lambda: _verify_new_saved(target, attempt))
    except Exception as e:
        _last_error = f"attempt {attempt}: {e}"
        if attempt < 5:
            QtCore.QTimer.singleShot(1500, lambda: _save_new_if_requested(attempt + 1))
        else:
            _log(f"new task script not saved: {e}")


def _verify_new_saved(target, attempt):
    if os.path.normcase(os.path.normpath(_script_path() or "")) == os.path.normcase(os.path.normpath(target)):
        os.environ.pop("CGP_NEW_FILE_TARGET", None)
        return
    if attempt < 5 and not _script_path():
        _save_new_if_requested(attempt + 1)
    else:
        os.environ.pop("CGP_NEW_FILE_TARGET", None)


# ---------------------------------------------------------------------------- operations
def _need_context():
    if not has_context():
        _context_from_script()
    if not has_context():
        nuke.message("MuffinPipeline: no task context.\nOpen the task from the dashboard, or open a "
                     "script saved inside a MuffinPipeline project.")
        return False
    return True


def op_save():
    if not _need_context():
        return
    if not _script_path():
        os.makedirs(STATE.task_path, exist_ok=True)
        nuke.scriptSaveAs(_work_path(1))
    else:
        nuke.scriptSave()
    _log("Saved " + _script_path())


def op_version_up():
    if not _need_context():
        return
    utils, _r, _rv = _core()
    latest, _f = utils.get_latest_version(STATE.task_path)
    path = _work_path(max(latest, _current_version()) + 1)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    nuke.scriptSaveAs(path)
    _log("Versioned up -> " + path)


def _render_dir():
    """<entity>/Render/<entity>_<abbr>/v### — next free version folder."""
    utils, _r, review = _core()
    abbr = utils.TASK_ABBR.get(STATE.task_type, STATE.task_type[:3].lower())
    base = os.path.join(review.entity_root(project_root(), _task() or {"name": STATE.entity,
                                            "category": STATE.category, "sub_category": STATE.sub_cat}),
                        "Render", f"{STATE.entity.replace(' ', '_')}_{abbr}")
    n = 1
    while os.path.exists(os.path.join(base, f"v{n:03d}")):
        n += 1
    return os.path.join(base, f"v{n:03d}"), f"{STATE.entity.replace(' ', '_')}_{abbr}"


def _source_node():
    """The node to render: the selected node, else what the active viewer shows."""
    sel = nuke.selectedNodes()
    if sel:
        return sel[0]
    v = nuke.activeViewer()
    if v:
        n = v.node().input(v.activeInput() or 0)
        if n:
            return n
    return None


def op_create_write():
    """A Write node ('MUFFIN_OUT') to the task's next versioned Render folder, as EXR."""
    if not _need_context():
        return None
    src = _source_node()
    out_dir, name = _render_dir()
    w = nuke.toNode("MUFFIN_OUT") or nuke.nodes.Write(name="MUFFIN_OUT")
    if src is not None and src is not w:
        w.setInput(0, src)
    w["file"].setValue(os.path.join(out_dir, f"{name}.####.exr").replace("\\", "/"))
    w["file_type"].setValue("exr")
    try:
        w["create_directories"].setValue(True)
    except Exception:
        os.makedirs(out_dir, exist_ok=True)
    w["tile_color"].setValue(0x0078D4FF)
    _log("MUFFIN_OUT -> " + w["file"].value())
    return w


def op_render():
    if not _need_context():
        return
    w = nuke.toNode("MUFFIN_OUT") or next((n for n in nuke.selectedNodes() if n.Class() == "Write"), None)
    if w is None:
        w = op_create_write()
    if w is None:
        return
    root = nuke.root()
    first, last = int(root["first_frame"].value()), int(root["last_frame"].value())
    os.makedirs(os.path.dirname(w["file"].evaluate(first) or w["file"].value()), exist_ok=True)
    nuke.execute(w, first, last)
    nuke.message(f"Rendered {first}-{last}\n{os.path.dirname(w['file'].value())}")


def _render_preview(out_dir):
    """'Playblast' for Nuke: render the viewer's node over the frame range to JPGs in
    out_dir, then one mp4 (ffmpeg) if possible. Used by Submit for Review."""
    _u, reviews, _rv = _core()
    src = _source_node()
    if src is None:
        raise RuntimeError("Select a node (or view one) to render the review from.")
    root = nuke.root()
    first, last = int(root["first_frame"].value()), int(root["last_frame"].value())
    name = f"{STATE.entity.replace(' ', '_')}_{STATE.task_type}_playblast"
    w = nuke.nodes.Write(file=os.path.join(out_dir, name + ".####.jpg").replace("\\", "/"), file_type="jpeg")
    w.setInput(0, src)
    try:
        w["_jpeg_quality"].setValue(0.9)
    except Exception:
        pass
    try:
        nuke.execute(w, first, last)
    finally:
        nuke.delete(w)
    import glob
    frames = sorted(glob.glob(os.path.join(out_dir, name + ".*.jpg")))
    fps = float(root["fps"].value() or 24)
    mov = reviews.encode_movie(frames, os.path.join(out_dir, name + ".mp4"), fps)
    return [mov] if mov else frames


def op_submit_review(note=""):
    if not _need_context():
        return None
    review_submit_qt = _pkg("dcc.review_submit_qt")
    return review_submit_qt.open_submit_dialog(project_root(), STATE.task_id, _render_preview,
                                               parent=QtWidgets.QApplication.activeWindow(),
                                               note=note, source="Nuke")


def op_thumbnail():
    """Snapshot the viewer's node (current frame) as the entity's thumbnail."""
    if not _need_context():
        return None
    src = _source_node()
    if src is None:
        nuke.message("Select or view a node to snapshot.")
        return None
    thumbs = os.path.join(project_root(), ".thumbnails")
    os.makedirs(thumbs, exist_ok=True)
    path = os.path.join(thumbs, f"{STATE.entity.replace(' ', '_')}.png")
    rf = nuke.nodes.Reformat(type="to box", box_width=640, box_height=360, box_fixed=True, resize="fit")
    rf.setInput(0, src)
    w = nuke.nodes.Write(file=path.replace("\\", "/"), file_type="png")
    w.setInput(0, rf)
    frame = int(nuke.frame())
    try:
        nuke.execute(w, frame, frame)
    finally:
        nuke.delete(w)
        nuke.delete(rf)
    rendered = path if os.path.exists(path) else path.replace(".png", f".{frame:04d}.png")
    if rendered != path and os.path.exists(rendered):
        shutil.move(rendered, path)
    try:
        with open(STATE.reg_path, "r") as f:
            data = json.load(f)
        for t in data.get("tasks", []):
            if t.get("name") == STATE.entity:
                t["thumbnail"] = path
        with open(STATE.reg_path + '.tmp', 'w') as f:   # atomic: readers never see half a file
            json.dump(data, f, indent=4)
        os.replace(STATE.reg_path + '.tmp', STATE.reg_path)
    except Exception as e:
        _log(f"thumbnail registry update failed: {e}")
    return path


def op_publish(status="NO CHANGE", review_after=True, note=""):
    """Save, copy the script into <task>/Publish (versioned), set the status (recorded in
    the review history + Kitsu), snapshot a thumbnail, then optionally Submit for Review."""
    if not _need_context():
        return
    try:
        validate, validate_qt = _pkg("validate"), _pkg("dcc.validate_qt")
        ctx = validate.context_for_task(STATE.task_id, project_root() and os.path.join(project_root(), "registry.json"))
        if not validate_qt.check_before_publish("Nuke", ctx):
            return
    except Exception as e:
        _log(f"publish checks unavailable ({e})")
    op_save()
    ver = _current_version() or 1
    pub_dir = os.path.join(STATE.task_path, "Publish")
    os.makedirs(pub_dir, exist_ok=True)
    utils, reviews, _rv = _core()
    abbr = utils.TASK_ABBR.get(STATE.task_type, STATE.task_type[:3].lower())
    pub = os.path.join(pub_dir, f"{STATE.entity.replace(' ', '_')}_{abbr}_v{ver:03d}.nk")
    shutil.copy2(_script_path(), pub)
    try:   # ledger, asset usage, activity log (core/publish_hooks.py)
        _pkg("publish_hooks").after_publish("Nuke", pub_dir, files=[pub], scene_file=_script_path())
    except Exception as e:
        _log(f"after-publish hooks failed: {e}")
    try:
        op_thumbnail()
    except Exception as e:
        _log(f"thumbnail skipped: {e}")
    entry = None
    if review_after:
        entry = op_submit_review(note)
    user = reviews.current_user() or (_task() or {}).get("assigned_to", "")
    if status and status != "NO CHANGE" and not (entry and status == reviews.STATUS_WFA):
        latest = reviews.latest_revision(project_root(), STATE.task_id)
        reviews.comment(project_root(), STATE.task_id, user, text=note, status=status,
                        rev=latest["rev"] if latest else None)
    nuke.message(f"Published -> {pub}" + (f"\nSubmitted {reviews.vlabel(entry['rev'])} for review" if entry else ""))


def op_open_dashboard():
    main_py = os.path.join(_repo_root(), "main.py")
    py = shutil.which("pythonw") or shutil.which("python") or "python"
    env = os.environ.copy()
    for v in ("PYTHONHOME", "PYTHONPATH", "QT_PLUGIN_PATH", "QT_QPA_PLATFORM_PLUGIN_PATH"):
        env.pop(v, None)
    env["CGP_IN_DCC"] = "Nuke"
    env["CGP_COMMAND_FILE"] = COMMAND_FILE
    if STATE.task_id:
        env["CGP_TASK_ID"] = STATE.task_id
    if STATE.reg_path:
        env["CGP_REGISTRY_PATH"] = STATE.reg_path
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    subprocess.Popen([py, main_py], env=env, cwd=os.path.dirname(main_py), creationflags=flags)


# ---------------------------------------------------------------------------- hub link
def _touch_session():
    try:
        os.makedirs(SYSTEM_ROOT, exist_ok=True)
        with open(SESSION_FILE, "w") as f:
            json.dump({"pid": os.getpid(), "ts": time.time(), "command_file": COMMAND_FILE}, f)
    except Exception:
        pass


def _poll():
    _touch_session()
    if not os.path.exists(COMMAND_FILE):
        return
    try:
        with open(COMMAND_FILE, "r") as f:
            cmd = json.load(f)
        os.remove(COMMAND_FILE)
    except Exception:
        return
    if cmd.get("action") != "open_task":
        return
    for k, env in (("task_id", "CGP_TASK_ID"), ("entity", "CGP_ENTITY_NAME"), ("task_path", "CGP_TASK_PATH"),
                   ("task_type", "CGP_TASK_TYPE"), ("category", "CGP_CATEGORY"), ("sub_cat", "CGP_SUB_CAT"),
                   ("registry_path", "CGP_REGISTRY_PATH")):
        if cmd.get(k) is not None:
            os.environ[env] = str(cmd.get(k))
    _read_env()
    fp = cmd.get("filepath", "")
    try:
        if fp and os.path.exists(fp):
            if _script_path():
                _open_replacing(fp)
            else:
                nuke.scriptOpen(fp)
        elif fp:
            nuke.scriptClear()
            os.makedirs(os.path.dirname(fp), exist_ok=True)
            apply_project_settings()
            nuke.scriptSaveAs(fp, overwrite=1)
        _refresh_panels()
    except Exception as e:
        _log(f"could not open task: {e}")


def _open_replacing(fp):
    """Close the current script (Nuke asks to save if modified) and open fp."""
    try:
        nuke.scriptClose()
    except Exception:
        return
    nuke.scriptOpen(fp)


_timer = None


def _start_link():
    global _timer
    if _timer is not None:
        return
    _timer = QtCore.QTimer()
    _timer.timeout.connect(_poll)
    _timer.start(1000)
    _touch_session()
    import atexit
    atexit.register(lambda: os.path.exists(SESSION_FILE) and os.remove(SESSION_FILE))


# ---------------------------------------------------------------------------- panel
_panels = []


def _refresh_panels():
    for p in list(_panels):
        try:
            p.refresh_state()
        except Exception:
            _panels.remove(p)


class MuffinPanel(QtWidgets.QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        _panels.append(self)
        lay = QtWidgets.QVBoxLayout(self)
        self.lbl_project = QtWidgets.QLabel()
        self.lbl_task = QtWidgets.QLabel()
        self.lbl_task.setStyleSheet("font-weight: bold;")
        lay.addWidget(self.lbl_project)
        lay.addWidget(self.lbl_task)

        def btn(text, fn, tip=""):
            b = QtWidgets.QPushButton(text)
            b.clicked.connect(fn)
            b.setToolTip(tip)
            return b

        row = QtWidgets.QHBoxLayout()
        row.addWidget(btn("Save", op_save))
        row.addWidget(btn("Version Up", op_version_up))
        row.addWidget(btn("Dashboard", op_open_dashboard))
        lay.addLayout(row)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(btn("Create Write", op_create_write, "MUFFIN_OUT Write to the task's next Render/v### folder"))
        row.addWidget(btn("Render", op_render, "Render MUFFIN_OUT over the script frame range"))
        row.addWidget(btn("Thumbnail", op_thumbnail, "Snapshot the viewer's node as the card thumbnail"))
        lay.addLayout(row)

        lay.addWidget(QtWidgets.QLabel("Status on Publish"))
        self.status = QtWidgets.QComboBox()
        self.status.addItems(["NO CHANGE", "Todo", "Work In Progress", "Waiting For Approval", "Retake", "Done"])
        lay.addWidget(self.status)
        lay.addWidget(QtWidgets.QLabel("Note"))
        self.note = QtWidgets.QPlainTextEdit()
        self.note.setMaximumHeight(60)
        lay.addWidget(self.note)
        self.review_chk = QtWidgets.QCheckBox("Submit for review after Publish")
        self.review_chk.setChecked(True)
        lay.addWidget(self.review_chk)
        pub = btn("PUBLISH", lambda: op_publish(self.status.currentText(), self.review_chk.isChecked(),
                                                 self.note.toPlainText()))
        pub.setStyleSheet("font-weight: bold; padding: 6px;")
        lay.addWidget(pub)
        rev = btn("SUBMIT FOR REVIEW…", lambda: op_submit_review(self.note.toPlainText()),
                  "Send a render or a preview of the viewer's node to the supervisor")
        rev.setStyleSheet("font-weight: bold; padding: 6px; background-color: #0078D4; color: white;")
        lay.addWidget(rev)
        inv = btn("SCENE INVENTORY…", lambda: _pkg("dcc.inventory_qt").show("Nuke"),
                  "Published caches / cameras read by this script: which version, what's outdated, update.")
        lay.addWidget(inv)
        lay.addStretch()
        self.refresh_state()

    def refresh_state(self):
        if not has_context():
            _context_from_script()
        self.lbl_project.setText(f"Project: {_project_name() if has_context() else '-'}")
        self.lbl_task.setText(f"Task: {STATE.entity or '-'}  ({STATE.task_type or '-'})")


def show_panel():
    import nukescripts
    pane = nuke.getPaneFor("Properties.1")
    panel = nukescripts.panels.restorePanel("uk.co.muffinpipeline.panel")
    if panel is not None:
        panel.addToPane(pane)


# ---------------------------------------------------------------------------- boot
_booted = False


def _on_script_load():
    if not has_context() or _script_path():
        _context_from_script()
    # A new task's v001 (written by the hub): add the project's colour settings, save once.
    new = os.environ.get("CGP_NEW_NUKE_SCRIPT", "")
    if new and os.path.normcase(os.path.normpath(new)) == os.path.normcase(os.path.normpath(_script_path() or "")):
        os.environ.pop("CGP_NEW_NUKE_SCRIPT", None)
        try:
            apply_project_settings()
            nuke.scriptSave()
            _log("New task script set up: " + new)
        except Exception as e:
            _log(f"new task script settings not applied: {e}")
    _refresh_panels()


def boot():
    """Called from menu.py (GUI sessions)."""
    global _booted
    if _booted:
        return
    _booted = True
    _read_env()
    if not has_context():
        _context_from_script()
    m = nuke.menu("Nuke").addMenu("MuffinPipeline")
    m.addCommand("Save", op_save, "ctrl+alt+s")
    m.addCommand("Version Up", op_version_up, "ctrl+alt+shift+s")
    m.addSeparator()
    m.addCommand("Create Write (MUFFIN_OUT)", op_create_write)
    m.addCommand("Render MUFFIN_OUT", op_render)
    m.addCommand("Snapshot Thumbnail", op_thumbnail)
    m.addSeparator()
    m.addCommand("Submit for Review…", lambda: op_submit_review())
    m.addCommand("Publish…", show_panel)
    m.addSeparator()
    m.addCommand("Show Panel", show_panel)
    m.addCommand("Open Dashboard", op_open_dashboard)
    try:
        import nukescripts
        nukescripts.panels.registerWidgetAsPanel("muffinpipeline_nuke.MuffinPanel", "MuffinPipeline",
                                                 "uk.co.muffinpipeline.panel")
    except Exception as e:
        _log(f"panel not registered: {e}")
    nuke.addOnScriptLoad(_on_script_load)
    nuke.addOnScriptSave(_on_script_load)
    _start_link()
    QtCore.QTimer.singleShot(0, _after_ui)
    _log("Nuke integration ready.")


def _after_ui():
    try:
        _save_new_if_requested()
    except Exception as e:
        _log(f"new task script not saved: {e}")
    if has_context():
        try:
            show_panel()
        except Exception as e:
            _log(f"panel not shown: {e}")
