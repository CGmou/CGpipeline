"""Load published assets into a DCC scene (e.g. a Blender model into Houdini Solaris for
lookdev). Shared Qt dialog; each DCC passes the ways it can load (`modes`) and a callback.

    asset_loader_qt.show(project_path, modes=[("lop", "Solaris: Reference in /stage"), ...],
                         on_load=lambda path, asset, mode: ..., formats=(".usd", ".abc"), parent=w)

Lists every file under Assets/<category>/<asset>/Publish (core/assets.library), newest
publish first, with its version history. "Latest (live)" loads the published file itself,
so the scene follows new publishes; picking a version loads that numbered copy, and the
Scene Inventory then flags it when a newer one exists. Relative imports only (Nuke).
"""

import os
from datetime import datetime

try:
    from PySide6 import QtCore, QtWidgets
except ImportError:   # Maya 2024 and older
    from PySide2 import QtCore, QtWidgets

try:
    from .. import assets
except ImportError:
    from core import assets

DEPT = {"mdl": "Model", "model": "Model", "lkdev": "Lookdev", "lookdev": "Lookdev", "rig": "Rig", "tex": "Texture",
        "txt": "Texture", "anim": "Animation", "lay": "Layout", "fx": "FX", "cfx": "CFX"}
_open = []


def _dept(filename):
    stem = os.path.splitext(filename)[0].lower()
    for part in reversed(stem.replace("-", "_").split("_")):
        if part in DEPT:
            return DEPT[part]
    return ""


class AssetLoaderDialog(QtWidgets.QDialog):
    def __init__(self, project_path, modes, on_load, formats=None, parent=None):
        super().__init__(parent)
        self.project_path, self.modes, self.on_load = project_path, modes, on_load
        self.formats = tuple(f.lower() for f in formats) if formats else None
        self.setWindowTitle("MuffinPipeline — Load asset")
        self.resize(820, 520)
        self.setStyleSheet("QDialog { background: #17191D; } QLabel { color: #ECEEF2; }"
                           "QTreeWidget, QListWidget { background: #1B1E23; color: #ECEEF2; border: 1px solid #23262C; }"
                           "QTreeWidget::item:selected, QListWidget::item:selected { background: #2B2113; color: #FFC06B; }"
                           "QHeaderView::section { background: #1F2227; color: #8A909B; border: none; padding: 6px; }"
                           "QLineEdit, QComboBox { background: #1F2227; color: #ECEEF2; border: 1px solid #2A2E35; "
                           "border-radius: 6px; padding: 4px 8px; }"
                           "QRadioButton { color: #B4B9C2; }"
                           "QPushButton { background: #1F2227; color: #ECEEF2; border: 1px solid #2A2E35; border-radius: 6px; "
                           "padding: 6px 14px; } QPushButton:hover { background: #262A31; }"
                           "QPushButton#Go { background: #F2A33A; color: #1A1206; border: none; font-weight: 600; }"
                           "QPushButton#Go:disabled { background: #3A3022; color: #7A6A50; }")
        lay = QtWidgets.QVBoxLayout(self)
        top = QtWidgets.QHBoxLayout()
        title = QtWidgets.QLabel("Load a published asset")
        title.setStyleSheet("font-size: 15px; font-weight: 700;")
        top.addWidget(title)
        top.addStretch()
        self.search = QtWidgets.QLineEdit()
        self.search.setPlaceholderText("Filter assets")
        self.search.textChanged.connect(self._fill_assets)
        self.search.setFixedWidth(220)
        top.addWidget(self.search)
        lay.addLayout(top)

        split = QtWidgets.QSplitter(QtCore.Qt.Horizontal)
        self.asset_tree = QtWidgets.QTreeWidget()
        self.asset_tree.setHeaderLabels(["Asset", "Files"])
        self.asset_tree.setColumnWidth(0, 200)
        self.asset_tree.itemSelectionChanged.connect(self._fill_files)
        split.addWidget(self.asset_tree)
        right = QtWidgets.QWidget()
        rl = QtWidgets.QVBoxLayout(right)
        rl.setContentsMargins(6, 0, 0, 0)
        self.files = QtWidgets.QTreeWidget()
        self.files.setHeaderLabels(["Published file", "Dept", "Latest", "Updated"])
        self.files.setRootIsDecorated(False)
        self.files.setColumnWidth(0, 230)
        self.files.itemSelectionChanged.connect(self._fill_versions)
        self.files.itemDoubleClicked.connect(lambda *_: self._load())
        rl.addWidget(self.files, 1)
        vrow = QtWidgets.QHBoxLayout()
        vrow.addWidget(QtWidgets.QLabel("Version:"))
        self.version = QtWidgets.QComboBox()
        vrow.addWidget(self.version, 1)
        rl.addLayout(vrow)
        self.mode_group = QtWidgets.QButtonGroup(self)
        for i, (key, text) in enumerate(modes):
            rb = QtWidgets.QRadioButton(text)
            rb.setProperty("mode", key)
            rb.setChecked(i == 0)
            self.mode_group.addButton(rb)
            rl.addWidget(rb)
        split.addWidget(right)
        split.setSizes([280, 540])
        lay.addWidget(split, 1)

        bottom = QtWidgets.QHBoxLayout()
        self.status = QtWidgets.QLabel("")
        self.status.setStyleSheet("color: #8A909B;")
        bottom.addWidget(self.status, 1)
        close = QtWidgets.QPushButton("Close")
        close.clicked.connect(self.reject)
        bottom.addWidget(close)
        self.go = QtWidgets.QPushButton("Load")
        self.go.setObjectName("Go")
        self.go.clicked.connect(self._load)
        bottom.addWidget(self.go)
        lay.addLayout(bottom)

        self.rows = [r for r in assets.library(project_path)
                     if not self.formats or os.path.splitext(r["file"])[1].lower() in self.formats]
        self._fill_assets()

    # ------------------------------------------------------------------
    def _fill_assets(self, *_):
        words = self.search.text().lower().split()
        self.asset_tree.clear()
        groups = {}
        for r in self.rows:
            if all(w in f"{r['category']} {r['asset']}".lower() for w in words):
                groups.setdefault(r["category"], {}).setdefault(r["asset"], []).append(r)
        for cat in sorted(groups):
            head = QtWidgets.QTreeWidgetItem([cat, ""])
            head.setFlags(QtCore.Qt.ItemIsEnabled)
            self.asset_tree.addTopLevelItem(head)
            for asset in sorted(groups[cat]):
                it = QtWidgets.QTreeWidgetItem([asset, str(len(groups[cat][asset]))])
                it.setData(0, QtCore.Qt.UserRole, (cat, asset))
                head.addChild(it)
            head.setExpanded(True)
        if not groups:
            it = QtWidgets.QTreeWidgetItem(["No published assets" + (" in a format this app can load." if self.formats else "."), ""])
            it.setFlags(QtCore.Qt.NoItemFlags)
            self.asset_tree.addTopLevelItem(it)
        self._fill_files()

    def _current_asset(self):
        items = self.asset_tree.selectedItems()
        return items[0].data(0, QtCore.Qt.UserRole) if items else None

    def _fill_files(self):
        self.files.clear()
        key = self._current_asset()
        if not key:
            self._fill_versions()
            return
        rows = sorted((r for r in self.rows if (r["category"], r["asset"]) == key),
                      key=lambda r: r["modified"], reverse=True)
        for r in rows:
            it = QtWidgets.QTreeWidgetItem([r["file"], _dept(r["file"]),
                                            f"v{r['latest']:03d}" if r["latest"] else "—",
                                            datetime.fromtimestamp(r["modified"]).strftime("%Y-%m-%d %H:%M")])
            it.setData(0, QtCore.Qt.UserRole, r)
            self.files.addTopLevelItem(it)
        if rows:
            self.files.setCurrentItem(self.files.topLevelItem(0))
        self._fill_versions()

    def _current_file(self):
        items = self.files.selectedItems()
        return items[0].data(0, QtCore.Qt.UserRole) if items else None

    def _fill_versions(self):
        self.version.clear()
        r = self._current_file()
        self.go.setEnabled(bool(r))
        if not r:
            self.status.setText("Pick an asset and a published file.")
            return
        self.version.addItem("Latest (live) — follows new publishes", r["live"])
        for v in reversed(r["versions"]):
            p = os.path.normpath(os.path.join(os.path.dirname(r["live"]), v["path"]))
            self.version.addItem(f"v{v['version']:03d}  ·  {v.get('user', '')}  ·  {(v.get('time') or '')[:10]}  (pinned)", p)
        self.status.setText(r["live"])

    def _load(self):
        r = self._current_file()
        if not r:
            return
        path = self.version.currentData() or r["live"]
        btn = self.mode_group.checkedButton()
        mode = btn.property("mode") if btn else (self.modes[0][0] if self.modes else "")
        try:
            result = self.on_load(path, r["asset"], mode)
        except Exception as e:
            QtWidgets.QMessageBox.warning(self, "Load asset", f"Couldn't load {r['file']}:\n{e}")
            return
        self.status.setText(f"Loaded {os.path.basename(path)}" + (f"  →  {result}" if result else ""))


def show(project_path, modes, on_load, formats=None, parent=None):
    dlg = AssetLoaderDialog(project_path, modes, on_load, formats, parent)
    _open.append(dlg)
    dlg.finished.connect(lambda *_: _open.remove(dlg) if dlg in _open else None)
    dlg.show()
    return dlg
