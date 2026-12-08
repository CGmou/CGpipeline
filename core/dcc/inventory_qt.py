"""Scene inventory (Maya / Houdini / Nuke): every published file the open scene loads,
which version it is on, and whether a newer publish exists — with Update / Update all and
a per-row version picker. Data comes from core/assets.py.

    inventory_qt.show("Maya", parent)
"""

import os

try:
    from PySide6 import QtCore, QtGui, QtWidgets
except ImportError:
    from PySide2 import QtCore, QtGui, QtWidgets

try:
    from .. import assets
except ImportError:
    from core import assets

STATE_TEXT = {"latest": ("UP TO DATE", "#15321F", "#7FE0A6"), "live": ("LIVE (always latest)", "#1E2B47", "#A9C2FF"),
              "outdated": ("OUTDATED", "#3D1D16", "#FF9A80"), "untracked": ("NOT VERSIONED", "#26292F", "#B4B9C2")}

_open = []


class InventoryDialog(QtWidgets.QDialog):
    def __init__(self, dcc, parent=None):
        super().__init__(parent)
        self.dcc = dcc
        self.setWindowTitle("MuffinPipeline — Scene inventory")
        self.resize(900, 440)
        self.setStyleSheet("QDialog { background: #17191D; } QLabel { color: #ECEEF2; }"
                           "QTreeWidget { background: #1B1E23; color: #ECEEF2; border: 1px solid #23262C; }"
                           "QHeaderView::section { background: #1F2227; color: #8A909B; border: none; padding: 6px; }"
                           "QPushButton { background: #1F2227; color: #ECEEF2; border: 1px solid #2A2E35; border-radius: 6px; "
                           "padding: 5px 12px; } QPushButton:hover { background: #262A31; }"
                           "QPushButton#Go { background: #F2A33A; color: #1A1206; border: none; font-weight: 600; }"
                           "QComboBox { background: #1F2227; color: #ECEEF2; border: 1px solid #2A2E35; padding: 2px 6px; }")
        lay = QtWidgets.QVBoxLayout(self)
        self.head = QtWidgets.QLabel()
        self.head.setStyleSheet("font-size: 15px; font-weight: 700;")
        lay.addWidget(self.head)
        self.tree = QtWidgets.QTreeWidget()
        self.tree.setHeaderLabels(["Loaded in scene", "Published file", "Loaded", "Newest", "State", "Switch to"])
        self.tree.setRootIsDecorated(False)
        self.tree.setColumnWidth(0, 200)
        self.tree.setColumnWidth(1, 230)
        self.tree.setColumnWidth(2, 70)
        self.tree.setColumnWidth(3, 70)
        self.tree.setColumnWidth(4, 150)
        lay.addWidget(self.tree, 1)
        row = QtWidgets.QHBoxLayout()
        hint = QtWidgets.QLabel("LIVE = follows the published file (always newest). Pick a version to pin it.")
        hint.setStyleSheet("color: #8A909B;")
        row.addWidget(hint)
        row.addStretch()
        refresh = QtWidgets.QPushButton("Refresh")
        refresh.clicked.connect(self.refresh)
        row.addWidget(refresh)
        self.all_btn = QtWidgets.QPushButton("Update all outdated")
        self.all_btn.setObjectName("Go")
        self.all_btn.clicked.connect(self.update_all)
        row.addWidget(self.all_btn)
        lay.addLayout(row)
        self.refresh()

    def refresh(self):
        self.tree.clear()
        self.rows = assets.inventory(self.dcc)
        outdated = [r for r in self.rows if r["state"] == "outdated"]
        self.head.setText(f"{len(self.rows)} published file(s) loaded · {len(outdated)} outdated"
                          if self.rows else "Nothing loaded from a Publish or cache folder.")
        self.all_btn.setEnabled(bool(outdated))
        for r in self.rows:
            it = QtWidgets.QTreeWidgetItem([r["node"], os.path.basename(r["live"]),
                                            f"v{r['loaded_version']:03d}" if r["loaded_version"] else "live",
                                            f"v{r['latest_version']:03d}" if r["latest_version"] else "-", "", ""])
            it.setToolTip(1, r["path"])
            text, bg, fg = STATE_TEXT[r["state"]]
            self.tree.addTopLevelItem(it)
            lab = QtWidgets.QLabel(text)
            lab.setAlignment(QtCore.Qt.AlignCenter)
            lab.setStyleSheet(f"background: {bg}; color: {fg}; border-radius: 8px; padding: 2px 6px; "
                              f"font-size: 10px; font-weight: 700; margin: 3px;")
            self.tree.setItemWidget(it, 4, lab)
            vers = assets.versions(r["live"])
            if vers:
                cb = QtWidgets.QComboBox()
                cb.addItem("—", None)
                for v in reversed(vers):
                    cb.addItem(f"v{v['version']:03d}  {v.get('user', '')}  {v.get('time', '')[:10]}", v["version"])
                cb.activated.connect(lambda _i, r=r, cb=cb: self._switch(r, cb.currentData()))
                self.tree.setItemWidget(it, 5, cb)

    def _switch(self, row, version):
        if version is None:
            return
        try:
            assets.update(self.dcc, row, version)
        except Exception as e:
            QtWidgets.QMessageBox.warning(self, "Update failed", str(e))
        self.refresh()

    def update_all(self):
        fails = []
        for r in self.rows:
            if r["state"] == "outdated":
                try:
                    assets.update(self.dcc, r)
                except Exception as e:
                    fails.append(f"{r['node']}: {e}")
        if fails:
            QtWidgets.QMessageBox.warning(self, "Some updates failed", "\n".join(fails))
        self.refresh()


def show(dcc, parent=None):
    dlg = InventoryDialog(dcc, parent)
    _open.append(dlg)
    dlg.finished.connect(lambda *_: _open.remove(dlg) if dlg in _open else None)
    dlg.show()
    return dlg
