from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QTreeWidget, QTreeWidgetItem, QLabel, QHeaderView,
                               QPushButton, QInputDialog, QMessageBox, QLineEdit, QStyledItemDelegate, QStyle)
from PySide6.QtCore import Qt, QRectF
from PySide6.QtGui import QColor, QPainter, QFont, QBrush
from core.constants import TASK_STATUSES, DEFAULT_STATUS
from ui import theme

COL_STATUS, COL_PRIORITY, COL_ASSIGNED, COL_RANGE = 2, 3, 4, 5
PRIORITY_COLORS = {"Low": theme.MUTED, "Normal": theme.MUTED, "High": theme.AMBER_SOFT_FG, "Critical": "#FF9A80"}


class StatusPillDelegate(QStyledItemDelegate):
    """Draws the Status column as a coloured pill (Graphite status colours)."""

    def paint(self, painter, option, index):
        status = index.data(Qt.DisplayRole) or ""
        if status not in theme.STATUS:
            return super().paint(painter, option, index)
        if option.state & QStyle.State_Selected:
            painter.fillRect(option.rect, theme.qc(theme.RAISED))
        bg, fg, _short = theme.status_colors(status)
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        f = QFont(option.font)
        f.setPixelSize(11)
        f.setWeight(QFont.DemiBold)
        painter.setFont(f)
        w = painter.fontMetrics().horizontalAdvance(status) + 20
        r = QRectF(option.rect.x() + 6, option.rect.center().y() - 10, w, 20)
        painter.setPen(Qt.NoPen)
        painter.setBrush(theme.qc(bg))
        painter.drawRoundedRect(r, 10, 10)
        painter.setPen(theme.qc(fg))
        painter.drawText(r, Qt.AlignCenter, status)
        painter.restore()


class ProjectSheet(QWidget):
    def __init__(self, registry):
        super().__init__()
        self.registry = registry
        self.is_admin = False
        self.setup_ui()

    def setup_ui(self):
        from ui.shell import icon
        layout = QVBoxLayout(self)
        layout.setContentsMargins(36, 28, 36, 24)
        layout.setSpacing(16)

        header = QHBoxLayout()
        titles = QVBoxLayout()
        titles.setSpacing(4)
        self.meta_label = theme.label("", "subtitle")
        self.meta_label.setStyleSheet("font-size: 12px;")
        titles.addWidget(self.meta_label)
        titles.addWidget(theme.label("Project Sheet", "title"))
        header.addLayout(titles, 1)
        self.counts = {}
        for key, color in (("tasks", theme.TEXT), ("waiting", "#A9C2FF"), ("retakes", "#FF9A80"), ("done", "#7FE0A6")):
            box = QHBoxLayout()
            box.setSpacing(5)
            n = QLabel("0")
            n.setStyleSheet(f"color: {color}; font-size: 17px; font-weight: 600;")
            box.addWidget(n, 0, Qt.AlignBottom)
            cap = theme.label(key, "muted")
            cap.setStyleSheet("font-size: 12px; padding-bottom: 2px;")
            box.addWidget(cap, 0, Qt.AlignBottom)
            header.addSpacing(16)
            header.addLayout(box)
            self.counts[key] = n
        layout.addLayout(header)

        toolbar = QHBoxLayout()
        toolbar.setSpacing(8)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Filter by name, task, person")
        self.search.addAction(icon("search", theme.MUTED, 15), QLineEdit.LeadingPosition)
        self.search.setFixedWidth(300)
        self.search.textChanged.connect(self._apply_filter)
        toolbar.addWidget(self.search)
        toolbar.addStretch()
        self.refresh_btn = theme.button("", "quiet")
        self.refresh_btn.setIcon(icon("refresh", theme.TEXT2, 15))
        self.refresh_btn.setToolTip("Refresh")
        self.refresh_btn.setFixedWidth(40)
        self.expand_btn = theme.button("Expand all", "quiet")
        self.collapse_btn = theme.button("Collapse all", "quiet")
        for b in (self.refresh_btn, self.expand_btn, self.collapse_btn):
            toolbar.addWidget(b)
        layout.addLayout(toolbar)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(7)
        self.tree.setHeaderLabels(["ENTITY / TASK", "CATEGORY", "STATUS", "PRIORITY", "ASSIGNED", "FRAMES", "UPDATED"])
        self.tree.header().setSectionResizeMode(QHeaderView.Interactive)
        self.tree.header().setStretchLastSection(True)
        self.tree.setItemDelegateForColumn(COL_STATUS, StatusPillDelegate(self.tree))
        self.tree.setIndentation(18)
        self.tree.setUniformRowHeights(True)
        self.tree.itemDoubleClicked.connect(self.on_item_double_clicked)
        # select several tasks (Ctrl / Shift) and right-click > Assign to
        from PySide6.QtWidgets import QAbstractItemView
        self.tree.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._context_menu)
        self.refresh_btn.clicked.connect(lambda: self.refresh(is_admin=self.is_admin))
        self.expand_btn.clicked.connect(self.tree.expandAll)
        self.collapse_btn.clicked.connect(self.tree.collapseAll)
        layout.addWidget(self.tree)
        hint = theme.label("Double-click a status, priority, person or frame range to change it.", "muted")
        hint.setStyleSheet("font-size: 11px;")
        layout.addWidget(hint)

    def _apply_filter(self, text):
        q = (text or "").strip().lower()

        def visit(item):
            own = any(q in (item.text(c) or "").lower() for c in range(self.tree.columnCount()))
            child_hit = False
            for i in range(item.childCount()):
                child_hit = visit(item.child(i)) or child_hit
            show = not q or own or child_hit
            item.setHidden(not show)
            if q and child_hit:
                item.setExpanded(True)
            return show

        for i in range(self.tree.topLevelItemCount()):
            visit(self.tree.topLevelItem(i))

    def get_expanded_state(self):
        expanded_paths = []
        def traverse(item, path):
            if item.isExpanded():
                current_path = path + [item.text(0)]
                expanded_paths.append("/".join(current_path))
                for i in range(item.childCount()):
                    traverse(item.child(i), current_path)

        for i in range(self.tree.topLevelItemCount()):
            traverse(self.tree.topLevelItem(i), [])
        return expanded_paths

    def restore_expanded_state(self, expanded_paths):
        def traverse(item, path):
            current_path = path + [item.text(0)]
            if "/".join(current_path) in expanded_paths:
                item.setExpanded(True)
            for i in range(item.childCount()):
                traverse(item.child(i), current_path)

        for i in range(self.tree.topLevelItemCount()):
            traverse(self.tree.topLevelItem(i), [])

    def _team_of(self, username):
        try:
            u = next((u for u in self.parent().parent().auth.users if u["username"] == username), None)
            return ", ".join(u.get("teams") or []) if u else ""
        except Exception:
            return ""

    def _task_row(self, parent, t):
        fs, fe = t.get("frame_start"), t.get("frame_end")
        f_range = "-" if fs is None else (str(fs) if fs == fe else f"{fs}-{fe}")
        date_val = t.get("updated_at", "-") if t.get("status") != DEFAULT_STATUS else "-"
        who = t.get("assigned_to") or "-"
        item = QTreeWidgetItem(parent, [str(t.get("type")), "", t.get("status", DEFAULT_STATUS),
                                        t.get("priority", "Normal"), who, f_range, date_val])
        item.setData(0, Qt.UserRole, t.get("id"))
        item.setData(COL_ASSIGNED, Qt.UserRole, who)
        team = self._team_of(who)
        if team:   # just the name in the column; the team on hover
            item.setToolTip(COL_ASSIGNED, f"{who} · {team}")
        item.setForeground(COL_PRIORITY, QBrush(theme.qc(PRIORITY_COLORS.get(t.get("priority", "Normal"), theme.MUTED))))
        item.setFont(COL_RANGE, theme.mono_font(12))
        item.setForeground(COL_RANGE, QBrush(theme.qc(theme.TEXT2)))
        item.setForeground(6, QBrush(theme.qc(theme.MUTED)))
        return item

    def refresh(self, is_admin=False):
        self.is_admin = is_admin
        # Reload from disk so the sheet reflects status/assignment changes made
        # elsewhere (e.g. status updates pushed from Maya/Blender).
        self.registry.load()
        expanded_paths = self.get_expanded_state()
        self.tree.clear()

        tasks = self.registry.tasks
        self.meta_label.setText(theme.project_crumb(self.registry.data.get("project_name", "")))
        self.counts["tasks"].setText(str(len(tasks)))
        self.counts["waiting"].setText(str(sum(t.get("status") == "Waiting For Approval" for t in tasks)))
        self.counts["retakes"].setText(str(sum(t.get("status") == "Retake" for t in tasks)))
        self.counts["done"].setText(str(sum(t.get("status") == "Done" for t in tasks)))

        group_display = {"Char": "Characters", "Props": "Props", "Sets": "Sets", "Vehicles": "Vehicles"}
        entities = {}
        for task in tasks:
            name = task.get("name", "Unnamed")
            entities.setdefault(name, {"category": task.get("category"), "sub_category": task.get("sub_category"),
                                       "tasks": []})["tasks"].append(task)

        group_font = QFont(theme.UI_FONT)
        group_font.setPixelSize(11)
        group_font.setWeight(QFont.Bold)
        group_font.setLetterSpacing(QFont.AbsoluteSpacing, 1)
        entity_font = QFont(theme.UI_FONT)
        entity_font.setPixelSize(13)
        entity_font.setWeight(QFont.DemiBold)

        for cat in ("Assets", "Shots"):
            cat_entities = {k: v for k, v in entities.items() if v["category"] == cat}
            cat_item = QTreeWidgetItem(self.tree, [f"{cat.upper()}  ·  {len(cat_entities)}"])
            cat_item.setFont(0, group_font)
            cat_item.setForeground(0, QBrush(theme.qc(theme.MUTED)))
            cat_item.setFirstColumnSpanned(True)
            cat_item.setExpanded(True)

            if cat == "Shots":
                shot_groups = {}
                for name, data in cat_entities.items():
                    prefix = (name.split("_") or ["Unknown"])[0]
                    shot_groups.setdefault(prefix, {})[name] = data
                for prefix in sorted(shot_groups):
                    prefix_item = QTreeWidgetItem(cat_item, [prefix])
                    prefix_item.setFont(0, entity_font)
                    prefix_item.setForeground(0, QBrush(theme.qc(theme.TEXT2)))
                    for seq_name in sorted(shot_groups[prefix]):
                        seq_item = QTreeWidgetItem(prefix_item, [seq_name])
                        seq_item.setFont(0, entity_font)
                        for t in shot_groups[prefix][seq_name]["tasks"]:
                            self._task_row(seq_item, t)
            else:
                for name in sorted(cat_entities):
                    data = cat_entities[name]
                    entity_item = QTreeWidgetItem(cat_item, [name, group_display.get(data["sub_category"], data["sub_category"])])
                    entity_item.setFont(0, entity_font)
                    entity_item.setForeground(1, QBrush(theme.qc(theme.MUTED)))
                    for t in data["tasks"]:
                        self._task_row(entity_item, t)

        self.restore_expanded_state(expanded_paths)
        if not expanded_paths:
            self.tree.expandToDepth(2)
        self.tree.setColumnWidth(0, 260)
        self.tree.setColumnWidth(1, 110)
        self.tree.setColumnWidth(2, 190)
        self.tree.setColumnWidth(3, 100)
        self.tree.setColumnWidth(4, 190)
        self.tree.setColumnWidth(5, 110)
        if self.search.text():
            self._apply_filter(self.search.text())

    def _selected_task_ids(self):
        ids = []
        for it in self.tree.selectedItems():
            tid = it.data(0, Qt.UserRole)
            if tid and tid not in ids:
                ids.append(tid)
        return ids

    def _context_menu(self, pos):
        if not self.is_admin:
            return
        item = self.tree.itemAt(pos)
        if item is not None and item.data(0, Qt.UserRole) and not item.isSelected():
            self.tree.clearSelection()
            item.setSelected(True)
        ids = self._selected_task_ids()
        assign = getattr(self, "assign_callback", None)
        people = getattr(self, "people", None) or []
        if not ids or not assign or not people:
            return
        from PySide6.QtWidgets import QMenu
        from ui.assign_menu import fill_assign_menu
        tasks = [t for t in self.registry.tasks if t["id"] in ids]
        current = {t.get("assigned_to") or "" for t in tasks}
        menu = QMenu(self)
        sub = QMenu(f"Assign to  ({len(ids)} task{'s' if len(ids) != 1 else ''})", menu)
        menu.addMenu(sub)
        fill_assign_menu(sub, people, current.pop() if len(current) == 1 else None,
                         lambda name: assign(ids, name))
        menu.exec(self.tree.viewport().mapToGlobal(pos))

    def on_item_double_clicked(self, item, column):
        task_id = item.data(0, Qt.UserRole)
        if not task_id or not self.is_admin:
            return

        task = next((t for t in self.registry.tasks if t["id"] == task_id), None)
        if not task: return

        if column == 2: # Status
            options = TASK_STATUSES
            current = item.text(column)
            val, ok = QInputDialog.getItem(self, "Quick Edit Status", "Select Status:", options, options.index(current) if current in options else 0, False)
            if ok:
                self.registry.update_task(task_id, status=val)
                self.refresh(is_admin=True)
        elif column == 3: # Priority
            options = ["Low", "Normal", "High", "Critical"]
            current = item.text(column)
            val, ok = QInputDialog.getItem(self, "Quick Edit Priority", "Select Priority:", options, options.index(current) if current in options else 1, False)
            if ok:
                self.registry.update_task(task_id, priority=val)
                self.refresh(is_admin=True)
        elif column == 4: # Assigned To
            # "name   [Team, Team]" sorted by team, so you pick from the right team
            people = sorted(self.parent().parent().auth.users,
                            key=lambda u: ((u.get("teams") or ["~"])[0].lower(), u["username"].lower()))
            labels = [u["username"] + (f"   [{', '.join(u['teams'])}]" if u.get("teams") else "")
                      for u in people]
            names = [u["username"] for u in people]
            current = item.data(column, Qt.UserRole) or item.text(column)
            val, ok = QInputDialog.getItem(self, "Quick Edit Assignment", "Select User:", labels,
                                           names.index(current) if current in names else 0, False)
            val = names[labels.index(val)] if ok and val in labels else None
            if ok and val:
                assign = getattr(self, "assign_callback", None)
                if assign:   # workspace: notifies the artist and gives them the project
                    assign([task_id], val)
                else:
                    self.registry.update_task(task_id, assigned_to=val)
                    self.refresh(is_admin=True)
        elif column == 5 and task.get("category") == "Shots": # Range
            current = item.text(column)
            val, ok = QInputDialog.getText(self, "Quick Edit Range", "Enter Frame Range (e.g. 1001-1100):", text=current)
            if ok and "-" in val:
                try:
                    start, end = val.split("-")
                    self.registry.update_task(task_id, frame_start=int(start), frame_end=int(end))
                    self.refresh(is_admin=True)
                except:
                    QMessageBox.warning(self, "Invalid Format", "Please use START-END format (e.g. 1001-1100)")
        else:
            self.parent().parent().on_modify_task(task_id)

