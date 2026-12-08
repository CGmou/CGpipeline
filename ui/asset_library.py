"""Asset library (hub): every published asset file, its version history (who, when, from
which scene) and which shot tasks use it — "if I change this model, which shots move?".
Data: core/assets.py (ledger next to each Publish folder + the project's usage index)."""

import os
from datetime import datetime

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QTreeWidget, QTreeWidgetItem, QLineEdit,
                               QSplitter, QWidget, QLabel)

from core import assets
from ui import theme


class AssetLibraryDialog(QDialog):
    def __init__(self, project_path, parent=None):
        super().__init__(parent)
        self.project_path = project_path
        self.setWindowTitle("Asset library")
        self.resize(1080, 620)
        lay = QVBoxLayout(self)
        head = QHBoxLayout()
        head.addWidget(theme.label("Asset library", "title"))
        head.addStretch()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Filter assets or files")
        self.search.setFixedWidth(260)
        self.search.textChanged.connect(self.refresh)
        head.addWidget(self.search)
        refresh = theme.button("Refresh", "quiet")
        refresh.clicked.connect(self.refresh)
        head.addWidget(refresh)
        lay.addLayout(head)
        sub = theme.label("Every publish keeps a numbered copy. Scenes that loaded the live file follow the newest; "
                          "pinned ones show up as outdated in the DCC's Scene Inventory.", "muted")
        sub.setWordWrap(True)
        lay.addWidget(sub)
        split = QSplitter(Qt.Horizontal)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Asset / file", "Latest", "Updated"])
        self.tree.setColumnWidth(0, 300)
        self.tree.itemSelectionChanged.connect(self._show)
        split.addWidget(self.tree)
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(8, 0, 0, 0)
        self.title = QLabel("Pick a published file")
        self.title.setStyleSheet("font-size: 16px; font-weight: 700;")
        rl.addWidget(self.title)
        rl.addWidget(theme.label("VERSIONS", "section"))
        self.vers = QTreeWidget()
        self.vers.setHeaderLabels(["Version", "By", "When", "From scene"])
        self.vers.setRootIsDecorated(False)
        self.vers.setColumnWidth(0, 70)
        self.vers.setColumnWidth(1, 80)
        self.vers.setColumnWidth(2, 140)
        rl.addWidget(self.vers, 2)
        rl.addWidget(theme.label("USED BY", "section"))
        self.used = QTreeWidget()
        self.used.setHeaderLabels(["Task", "Type", "Last publish"])
        self.used.setRootIsDecorated(False)
        rl.addWidget(self.used, 1)
        split.addWidget(right)
        split.setSizes([480, 600])
        lay.addWidget(split, 1)
        self.refresh()

    def refresh(self, *_):
        self.tree.clear()
        words = self.search.text().lower().split()
        groups = {}
        for row in assets.library(self.project_path):
            text = f"{row['category']} {row['asset']} {row['file']}".lower()
            if all(w in text for w in words):
                groups.setdefault((row["category"], row["asset"]), []).append(row)
        for (cat, asset), rows in sorted(groups.items()):
            head = QTreeWidgetItem([f"{asset}   ·   {cat}", "", ""])
            f = head.font(0)
            f.setBold(True)
            head.setFont(0, f)
            self.tree.addTopLevelItem(head)
            for r in rows:
                it = QTreeWidgetItem([r["file"], f"v{r['latest']:03d}" if r["latest"] else "not versioned",
                                      datetime.fromtimestamp(r["modified"]).strftime("%Y-%m-%d %H:%M")])
                it.setData(0, Qt.UserRole, r["live"])
                head.addChild(it)
            head.setExpanded(True)
        if not groups:
            it = QTreeWidgetItem(["No published asset files yet." if not words else "Nothing matches.", "", ""])
            it.setFlags(Qt.NoItemFlags)
            self.tree.addTopLevelItem(it)

    def _show(self):
        items = self.tree.selectedItems()
        live = items[0].data(0, Qt.UserRole) if items else None
        self.vers.clear()
        self.used.clear()
        if not live:
            return
        self.title.setText(os.path.basename(live))
        for v in reversed(assets.versions(live)):
            self.vers.addTopLevelItem(QTreeWidgetItem([f"v{v['version']:03d}", v.get("user", ""),
                                                       (v.get("time") or "").replace("T", "  "),
                                                       os.path.basename(v.get("source") or "")]))
        users = assets.used_by(self.project_path, live)
        for u in sorted(users, key=lambda u: (u.get("entity") or "")):
            self.used.addTopLevelItem(QTreeWidgetItem([u.get("entity", ""), u.get("type", ""),
                                                       (u.get("time") or "").replace("T", "  ")]))
        if not users:
            it = QTreeWidgetItem(["No published shot uses it yet.", "", ""])
            it.setFlags(Qt.NoItemFlags)
            self.used.addTopLevelItem(it)
