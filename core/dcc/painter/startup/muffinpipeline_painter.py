"""MuffinPipeline for Adobe Substance 3D Painter.

Loaded at startup (this folder is on SUBSTANCE_PAINTER_PLUGINS_PATH when the hub launches
Painter; install_painter.py adds a loader for Painter started from the Start menu).

* New texture task: creates the project from the asset's latest published model
  (CGP_PAINTER_MESH) and saves it as <task>/<asset>_txt_v001.spp. If $OCIO is set (the
  project's OCIO config, core/ocio.py), Painter sets the project up in that OCIO config.
* MuffinPipeline menu: Save, Version Up, Export Textures (Publish)…, Submit for Review…,
  Open Dashboard. Exported textures go to the asset's Publish/Textures folder and are versioned
  like every other publish (core/publish_hooks.py).
"""

import os
import subprocess
import sys
import time

import substance_painter.event as sp_event
import substance_painter.export as sp_export
import substance_painter.logging as sp_log
import substance_painter.project as sp_project
import substance_painter.textureset as sp_textureset
import substance_painter.ui as sp_ui
from PySide6 import QtCore, QtWidgets

REPO = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", ".."))
_menu = None
_pending_target = None      # v001 path to save to, when the project couldn't be created for us
_create_tries = 0


def _log(msg):
    sp_log.info("MuffinPipeline: " + str(msg))
    print("MuffinPipeline: " + str(msg))


def _core():
    if REPO not in sys.path:
        sys.path.append(REPO)
    from core import utils, reviews, publish_hooks
    return utils, reviews, publish_hooks


def _task():
    e = os.environ
    return {"id": e.get("CGP_TASK_ID", ""), "name": e.get("CGP_ENTITY_NAME", ""), "type": e.get("CGP_TASK_TYPE", ""),
            "sub_category": e.get("CGP_SUB_CAT", ""), "category": e.get("CGP_CATEGORY", ""),
            "path": e.get("CGP_TASK_PATH", ""), "registry": e.get("CGP_REGISTRY_PATH", "")}


def _project_root():
    reg = _task()["registry"]
    return os.path.dirname(reg) if reg else ""


def _main_window():
    try:
        return sp_ui.get_main_window()
    except Exception:
        return None


def _message(text, title="MuffinPipeline"):
    QtWidgets.QMessageBox.information(_main_window(), title, text)


# ------------------------------------------------------------------------- new project
def _create_new_project():
    """Called shortly after startup for a new texture task."""
    global _pending_target, _create_tries
    target = os.environ.pop("CGP_NEW_PAINTER_PROJECT", "")
    mesh = os.environ.get("CGP_PAINTER_MESH", "")
    if not target or sp_project.is_open():
        return
    t = _task()
    if not mesh or not os.path.isfile(mesh):
        _pending_target = target
        _message(f"No published model was found for {t['name']}.\n\n"
                 f"Publish the model first (as FBX / USD / OBJ), or use File > New with any mesh. "
                 f"MuffinPipeline > Save then saves the project as\n{os.path.basename(target)}.")
        return
    settings = sp_project.Settings(default_texture_resolution=2048,
                                   normal_map_format=sp_project.NormalMapFormat.OpenGL,
                                   export_path=_textures_dir())
    try:
        sp_project.create(mesh_file_path=mesh, settings=settings)
    except Exception as e:     # services not up yet: try again for a while
        if "Service" in type(e).__name__ and _create_tries < 60:
            _create_tries += 1
            os.environ["CGP_NEW_PAINTER_PROJECT"] = target
            QtCore.QTimer.singleShot(1000, _create_new_project)
            return
        _pending_target = target
        _message(f"Couldn't create the project from {os.path.basename(mesh)}:\n{e}")
        return
    _log(f"Created project from {mesh}")
    _save_when_ready(target)


def _save_when_ready(target, tries=[0]):
    """Save the new project as v001 once Painter has finished setting it up. Saving straight
    after create() can stall: Painter is still building shaders / its exporter settings."""
    try:
        ready = sp_project.is_open() and sp_project.is_in_edition_state() and not sp_project.is_busy()
    except Exception:
        ready = False
    tries[0] += 1
    if not ready and tries[0] < 240:            # up to ~2 minutes
        QtCore.QTimer.singleShot(500, lambda: _save_when_ready(target))
        return

    def save():
        os.makedirs(os.path.dirname(target), exist_ok=True)
        sp_project.save_as(target)
        _log(f"Saved {target}")
    QtCore.QTimer.singleShot(1000, lambda: sp_project.execute_when_not_busy(save))


# ------------------------------------------------------------------------- save / version
def _next_path(force_next=False):
    utils, _r, _p = _core()
    t = _task()
    if not t["path"]:
        return None
    ver, latest = utils.get_latest_version(t["path"])
    current = sp_project.file_path() if sp_project.is_open() else None
    if not force_next and current and os.path.normcase(os.path.dirname(current)) == os.path.normcase(os.path.normpath(t["path"])):
        return current
    return os.path.join(t["path"], utils.build_work_filename(t["name"], t["sub_category"], t["type"], (ver or 0) + 1, ".spp"))


def op_save():
    global _pending_target
    if not sp_project.is_open():
        _message("No project is open.")
        return
    if not _task()["path"]:
        sp_project.save()
        return
    target = _pending_target or _next_path()
    _pending_target = None
    if target and os.path.normcase(target) == os.path.normcase(sp_project.file_path() or ""):
        sp_project.save()
    elif target:
        sp_project.save_as(target)
    _log(f"Saved {sp_project.file_path()}")


def op_version_up():
    if not sp_project.is_open():
        _message("No project is open.")
        return
    target = _next_path(force_next=True)
    if target:
        sp_project.save_as(target)
        _log(f"Version up -> {target}")


# ------------------------------------------------------------------------- export (publish)
def _textures_dir():
    t = _task()
    root = _project_root()
    if root and t["category"] == "Assets" and t["name"]:
        return os.path.join(root, "Assets", t["sub_category"], t["name"], "Publish", "Textures")
    return os.path.join(t["path"] or os.path.expanduser("~"), "textures")


class ExportDialog(QtWidgets.QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("MuffinPipeline — Export textures (publish)")
        self.setMinimumWidth(520)
        form = QtWidgets.QFormLayout(self)
        self.preset = QtWidgets.QComboBox()
        presets = []
        try:
            presets += [(p.name, p.url) for p in sp_export.list_predefined_export_presets()]
        except Exception:
            pass
        try:
            presets += [(p.resource_id.name, p.resource_id.url()) for p in sp_export.list_resource_export_presets()]
        except Exception:
            pass
        for name, url in presets:
            self.preset.addItem(name, url)
        # sensible default: the shelf's PBR Metallic Roughness, else the built-in document channels
        # (the shelf presets may not be loaded yet right after start-up); never "2D View"
        names = [self.preset.itemText(i) for i in range(self.preset.count())]
        for want in ("PBR Metallic Roughness", "Document channels + Normal + AO (No Alpha)", "Document channels"):
            hit = next((i for i, n in enumerate(names) if n.lower().startswith(want.lower())), None)
            if hit is not None:
                self.preset.setCurrentIndex(hit)
                break
        form.addRow("Preset:", self.preset)
        self.fmt = QtWidgets.QComboBox()
        self.fmt.addItems(["png", "exr", "tif", "tga", "jpeg"])
        form.addRow("Format:", self.fmt)
        self.depth = QtWidgets.QComboBox()
        self.depth.addItems(["8", "16", "32f"])
        form.addRow("Bit depth:", self.depth)
        self.size = QtWidgets.QComboBox()
        self.size.addItem("Project resolution", None)
        for n in (9, 10, 11, 12, 13):
            self.size.addItem(f"{2 ** n}", n)
        form.addRow("Size:", self.size)
        row = QtWidgets.QHBoxLayout()
        self.out = QtWidgets.QLineEdit(_textures_dir())
        row.addWidget(self.out, 1)
        b = QtWidgets.QPushButton("…")
        b.clicked.connect(self._browse)
        row.addWidget(b)
        form.addRow("Folder:", row)
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        bb.button(QtWidgets.QDialogButtonBox.Ok).setText("Export")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        form.addRow(bb)

    def _browse(self):
        p = QtWidgets.QFileDialog.getExistingDirectory(self, "Export folder", self.out.text())
        if p:
            self.out.setText(os.path.normpath(p))

    def config(self):
        params = {"fileFormat": self.fmt.currentText(), "bitDepth": self.depth.currentText(),
                  "paddingAlgorithm": "infinite"}
        if self.size.currentData():
            params["sizeLog2"] = self.size.currentData()
        return {"exportShaderParams": False, "exportPath": self.out.text().replace("\\", "/"),
                "defaultExportPreset": self.preset.currentData(),
                "exportList": [{"rootPath": str(ts.name())} for ts in sp_textureset.all_texture_sets()],
                "exportParameters": [{"parameters": params}]}


def export_textures(config):
    """Run an export config; version the written files (ledger) and log it. Returns files."""
    os.makedirs(config["exportPath"], exist_ok=True)
    result = sp_export.export_project_textures(config)
    files = [f for lst in (result.textures or {}).values() for f in lst]
    try:
        _u, _r, publish_hooks = _core()
        publish_hooks.after_publish("Painter", config["exportPath"], files=files,
                                    scene_file=sp_project.file_path() or "")
    except Exception as e:
        _log(f"after-publish hooks failed: {e}")
    return result, files


def op_export():
    if not sp_project.is_open():
        _message("No project is open.")
        return
    dlg = ExportDialog(_main_window())
    if dlg.exec() != QtWidgets.QDialog.Accepted:
        return
    try:
        result, files = export_textures(dlg.config())
    except Exception as e:
        _message(f"Export failed:\n{e}")
        return
    _message(f"Exported {len(files)} texture{'s' if len(files) != 1 else ''} to\n{dlg.out.text()}\n\n{result.message or ''}")


# ------------------------------------------------------------------------- review
def _snapshot(out_dir):
    """The Painter window as a still for review (Painter has no playblast)."""
    win = _main_window()
    screen = QtWidgets.QApplication.primaryScreen()
    pm = screen.grabWindow(int(win.winId())) if win is not None else screen.grabWindow(0)
    t = _task()
    path = os.path.join(out_dir, f"{t['name'] or 'painter'}_{t['type'] or 'txt'}_{time.strftime('%Y%m%d_%H%M%S')}_snap.png")
    pm.save(path)
    return [path]


def op_submit_review():
    t = _task()
    if not (t["id"] and _project_root()):
        _message("Open this task from the MuffinPipeline hub to submit it for review.")
        return
    if REPO not in sys.path:
        sys.path.append(REPO)
    from core.dcc import review_submit_qt
    review_submit_qt.open_submit_dialog(_project_root(), t["id"], _snapshot, parent=_main_window(), source="Painter")


def op_open_dashboard():
    main_py = os.environ.get("CGP_APP_MAIN") or os.path.join(REPO, "main.py")
    import shutil
    py = shutil.which("pythonw") or shutil.which("python") or "python"
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    subprocess.Popen([py, main_py], cwd=os.path.dirname(main_py), creationflags=flags)


# ------------------------------------------------------------------------- plugin entry points
def start_plugin():
    global _menu
    _menu = QtWidgets.QMenu("MuffinPipeline")
    t = _task()
    head = _menu.addAction(f"{t['name']} · {t['type']}" if t["name"] else "No task (open it from the hub)")
    head.setEnabled(False)
    _menu.addSeparator()
    for text, fn, key in (("Save", op_save, "Ctrl+Alt+S"), ("Version Up", op_version_up, "Ctrl+Alt+Shift+S"),
                          (None, None, None), ("Export Textures (Publish)…", op_export, None),
                          ("Submit for Review…", op_submit_review, None), (None, None, None),
                          ("Open Dashboard", op_open_dashboard, None)):
        if text is None:
            _menu.addSeparator()
            continue
        a = _menu.addAction(text)
        a.triggered.connect(fn)
        if key:
            a.setShortcut(key)
    sp_ui.add_menu(_menu)
    if os.environ.get("CGP_NEW_PAINTER_PROJECT"):
        QtCore.QTimer.singleShot(1500, _create_new_project)
    _log(f"loaded (task: {t['name'] or '-'}, OCIO: {os.environ.get('OCIO') or 'Painter default'})")


def close_plugin():
    global _menu
    if _menu is not None:
        try:
            sp_ui.delete_ui_element(_menu)
        except Exception:
            pass
        _menu = None
