from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QListWidget, QListWidgetItem,
                             QPushButton, QLineEdit, QComboBox, QLabel, QFormLayout, QTreeWidget,
                             QTreeWidgetItem, QInputDialog, QMessageBox)
from PySide6.QtCore import Qt

from core.constants import ROLES, ROLE_HELP

NO_TEAM = "(no team)"


class UserManagementDialog(QDialog):
    """Studio users: role (what they may do — core/constants.py) and teams (who they work
    with: Lighting, Animation, CFX …). The list can be grouped by team or by role."""

    def __init__(self, auth_manager, parent=None):
        super().__init__(parent)
        self.auth = auth_manager
        self.setWindowTitle("Studio User Management")
        self.setMinimumSize(760, 520)
        self.setup_ui()

    # ------------------------------------------------------------------ UI
    def setup_ui(self):
        main_layout = QHBoxLayout(self)

        # Left: users grouped by team or role
        left = QVBoxLayout()
        top = QHBoxLayout()
        title = QLabel("Users")
        title.setStyleSheet("font-size: 16px; font-weight: 700;")
        top.addWidget(title)
        self.count_lbl = QLabel("")
        self.count_lbl.setProperty("role", "muted")
        top.addWidget(self.count_lbl)
        top.addStretch()
        where = QLabel(("Shared by every PC · " + self.auth.users_file) if self.auth.users_are_shared()
                       else "This PC only: set Settings > Project Root to the NAS folder to share users")
        where.setProperty("role", "muted")
        where.setToolTip(self.auth.users_file)
        where.setStyleSheet("font-size: 11px;")
        top.addWidget(where)
        left.addLayout(top)
        tools = QHBoxLayout()
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Search name, role, team or Kitsu email…")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(lambda _t: self.refresh_list())
        tools.addWidget(self.search_edit, 1)
        tools.addWidget(QLabel("Group:"))
        self.group_combo = QComboBox()
        self.group_combo.addItems(["Team", "Role", "None"])
        self.group_combo.currentTextChanged.connect(lambda _t: self.refresh_list())
        tools.addWidget(self.group_combo)
        left.addLayout(tools)
        self.user_tree = QTreeWidget()
        self.user_tree.setHeaderLabels(["User", "Role", "Teams"])
        # click a column header to sort by it (A → Z; click again for Z → A)
        self.user_tree.setSortingEnabled(True)
        self.user_tree.sortByColumn(0, Qt.AscendingOrder)
        self.user_tree.header().setSortIndicatorShown(True)
        self.user_tree.header().setSectionsClickable(True)
        self.user_tree.header().setToolTip("Click a column to sort A → Z, click again for Z → A")
        self.user_tree.setColumnWidth(0, 150)
        self.user_tree.setColumnWidth(1, 120)
        self.user_tree.itemClicked.connect(self.on_user_selected)
        left.addWidget(self.user_tree)
        main_layout.addLayout(left, 3)

        # Right: details
        right = QVBoxLayout()
        form = QFormLayout()
        self.name_edit = QLineEdit()
        form.addRow("Username:", self.name_edit)
        self.pass_edit = QLineEdit()
        self.pass_edit.setPlaceholderText("New Password")
        form.addRow("Password:", self.pass_edit)
        self.role_combo = QComboBox()
        for r in ROLES:
            self.role_combo.addItem(r)
            self.role_combo.setItemData(self.role_combo.count() - 1, ROLE_HELP.get(r, ""), Qt.ToolTipRole)
        self.role_combo.setCurrentText("artist")
        self.role_combo.currentTextChanged.connect(self._show_role_help)
        form.addRow("Role:", self.role_combo)
        self.role_help = QLabel("")
        self.role_help.setWordWrap(True)
        self.role_help.setStyleSheet("color: #8A909B; font-size: 11px;")
        form.addRow("", self.role_help)
        self.kitsu_edit = QLineEdit()
        self.kitsu_edit.setPlaceholderText("Kitsu email (links this user to Kitsu)")
        form.addRow("Kitsu Email:", self.kitsu_edit)
        right.addLayout(form)

        trow = QHBoxLayout()
        trow.addWidget(QLabel("Teams:"))
        trow.addStretch()
        add_team = QPushButton("+ Team")
        add_team.setObjectName("SmallBtn")
        add_team.clicked.connect(self.on_add_team)
        trow.addWidget(add_team)
        rm_team = QPushButton("− Team")
        rm_team.setObjectName("SmallBtn")
        rm_team.setToolTip("Remove the highlighted team from the studio list")
        rm_team.clicked.connect(self.on_remove_team)
        trow.addWidget(rm_team)
        right.addLayout(trow)
        self.team_list = QListWidget()
        self.team_list.setMaximumHeight(150)
        right.addWidget(self.team_list)

        right.addWidget(QLabel("Assign Projects:"))
        self.proj_list = QListWidget()
        self.proj_list.setSelectionMode(QListWidget.NoSelection)
        right.addWidget(self.proj_list)
        self.assign_btn = QPushButton("ASSIGN PROJECTS")
        self.assign_btn.setProperty("variant", "secondary")
        self.assign_btn.clicked.connect(self.on_assign_projects)
        right.addWidget(self.assign_btn)

        btn_row = QHBoxLayout()
        self.add_btn = QPushButton("ADD USER")
        self.add_btn.setObjectName("AddBtn")
        self.add_btn.clicked.connect(self.on_add_user)
        btn_row.addWidget(self.add_btn)
        self.update_btn = QPushButton("UPDATE USER")
        self.update_btn.setObjectName("UpdateBtn")
        self.update_btn.setEnabled(False)
        self.update_btn.clicked.connect(self.on_update_user)
        btn_row.addWidget(self.update_btn)
        right.addLayout(btn_row)
        clear_btn = QPushButton("NEW / CLEAR")
        clear_btn.clicked.connect(self.clear_inputs)
        right.addWidget(clear_btn)
        self.delete_btn = QPushButton("DELETE USER")
        self.delete_btn.setObjectName("DeleteBtn")
        self.delete_btn.clicked.connect(self.on_delete_user)
        right.addWidget(self.delete_btn)
        main_layout.addLayout(right, 2)

        self._fill_teams([])
        self._show_role_help(self.role_combo.currentText())
        self.refresh_list()

    def _show_role_help(self, role):
        self.role_help.setText(ROLE_HELP.get(role, ""))

    # ------------------------------------------------------------------ teams
    def _fill_teams(self, checked):
        self.team_list.clear()
        for t in self.auth.teams():
            it = QListWidgetItem(t)
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked if t in (checked or []) else Qt.Unchecked)
            self.team_list.addItem(it)

    def _checked_teams(self):
        return [self.team_list.item(i).text() for i in range(self.team_list.count())
                if self.team_list.item(i).checkState() == Qt.Checked]

    def on_add_team(self):
        name, ok = QInputDialog.getText(self, "New Team", "Team name (e.g. Lighting, CFX):")
        if ok and self.auth.add_team(name):
            keep = self._checked_teams()
            self._fill_teams(keep)
            self.refresh_list()

    def on_remove_team(self):
        it = self.team_list.currentItem()
        if not it:
            QMessageBox.information(self, "Remove Team", "Click a team in the Teams list first.")
            return
        name = it.text()
        if QMessageBox.question(self, "Remove Team",
                                f"Remove team '{name}'? Users in it keep their accounts; "
                                f"they're just no longer in that team.") != QMessageBox.Yes:
            return
        keep = [t for t in self._checked_teams() if t != name]
        self.auth.remove_team(name)
        self._fill_teams(keep)
        self.refresh_list()

    # ------------------------------------------------------------------ list
    def _matches(self, u, words):
        hay = " ".join([u.get("username", ""), u.get("role", ""), " ".join(u.get("teams") or []),
                        u.get("kitsu_email", ""), u.get("kitsu_name", "")]).lower()
        return all(w in hay for w in words)

    def _sorted(self, users):
        return sorted(users, key=lambda u: u["username"].lower())   # the header sort re-orders on top

    def _row(self, u):
        row = QTreeWidgetItem([u["username"], u.get("role", "artist"), ", ".join(u.get("teams") or [])])
        row.setData(0, Qt.UserRole, u["username"])
        return row

    def refresh_list(self):
        self.user_tree.setSortingEnabled(False)   # fill unsorted, then let the header sort
        try:
            self._fill_list()
        finally:
            self.user_tree.setSortingEnabled(True)

    def _fill_list(self):
        self.user_tree.clear()
        words = self.search_edit.text().lower().split()
        users = [u for u in self.auth.users if self._matches(u, words)]
        total = len(self.auth.users)
        self.count_lbl.setText(f"{len(users)} of {total}" if words else f"{total}")
        group = self.group_combo.currentText()
        if group == "None":
            self.user_tree.setRootIsDecorated(False)
            for u in self._sorted(users):
                self.user_tree.addTopLevelItem(self._row(u))
            return
        self.user_tree.setRootIsDecorated(True)
        by_team = group == "Team"
        groups = {}
        for u in users:
            keys = (u.get("teams") or [NO_TEAM]) if by_team else [u.get("role", "artist")]
            for k in keys:
                groups.setdefault(k, []).append(u)
        order = (self.auth.teams() + [NO_TEAM]) if by_team else ROLES
        order = [g for g in order if g in groups] + sorted(g for g in groups if g not in order)
        for g in order:
            head = QTreeWidgetItem([f"{g}  ({len(groups[g])})", "", ""])
            head.setFlags(Qt.ItemIsEnabled)
            f = head.font(0)
            f.setBold(True)
            head.setFont(0, f)
            self.user_tree.addTopLevelItem(head)
            for u in self._sorted(groups[g]):
                head.addChild(self._row(u))
            head.setExpanded(True)

    def on_user_selected(self, item, _col=0):
        username = item.data(0, Qt.UserRole)
        if not username:
            return
        user = next((u for u in self.auth.users if u["username"] == username), None)
        if user:
            self.name_edit.setText(user["username"])
            self.pass_edit.setText(user.get("password", ""))
            self.role_combo.setCurrentText(user.get("role", "artist"))
            self.kitsu_edit.setText(user.get("kitsu_email", ""))
            self._fill_teams(user.get("teams") or [])
            self.update_btn.setEnabled(True)
            self.add_btn.setEnabled(False)
            self.load_user_projects(user)

    # ------------------------------------------------------------------ projects
    def load_user_projects(self, user):
        self.proj_list.clear()
        hub = self.parent().hub
        user_projs = user.get("projects", [])
        for p in hub.projects:
            item = QListWidgetItem(p["name"])
            item.setData(Qt.UserRole, p["id"])
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if p["id"] in user_projs else Qt.Unchecked)
            self.proj_list.addItem(item)

    def on_assign_projects(self):
        name = self.name_edit.text().strip()
        if not name:
            return
        selected = [self.proj_list.item(i).data(Qt.UserRole) for i in range(self.proj_list.count())
                    if self.proj_list.item(i).checkState() == Qt.Checked]
        if self.auth.update_user(name, projects=selected):
            QMessageBox.information(self, "Success", f"Projects assigned to {name}")

    # ------------------------------------------------------------------ add / update / delete
    def on_add_user(self):
        name = self.name_edit.text().strip()
        pwd = self.pass_edit.text()
        role = self.role_combo.currentText()
        kitsu_email = self.kitsu_edit.text().strip()
        if not name or not pwd:
            QMessageBox.information(self, "Add User", "Enter a username and a password.")
            return
        if self.auth.add_user(name, role, pwd):
            self.auth.update_user(name, teams=self._checked_teams(),
                                  **({"kitsu_email": kitsu_email} if kitsu_email else {}))
            self.refresh_list()
            self.clear_inputs()
        else:
            QMessageBox.warning(self, "Add User", f"A user named '{name}' already exists.")

    def on_update_user(self):
        name = self.name_edit.text().strip()
        if self.auth.update_user(name, password=self.pass_edit.text(), role=self.role_combo.currentText(),
                                 kitsu_email=self.kitsu_edit.text().strip(), teams=self._checked_teams()):
            self.refresh_list()
            self.clear_inputs()

    def on_delete_user(self):
        name = self.name_edit.text()
        if not name:
            return
        if QMessageBox.question(self, "Delete User", f"Delete user '{name}'?") != QMessageBox.Yes:
            return
        if self.auth.delete_user(name):
            self.refresh_list()
            self.clear_inputs()

    def clear_inputs(self):
        self.name_edit.clear()
        self.pass_edit.clear()
        self.kitsu_edit.clear()
        self.role_combo.setCurrentText("artist")
        self._fill_teams([])
        self.proj_list.clear()
        self.user_tree.clearSelection()
        self.update_btn.setEnabled(False)
        self.add_btn.setEnabled(True)
