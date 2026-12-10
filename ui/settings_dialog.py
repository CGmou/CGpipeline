from PySide6.QtWidgets import QDialog, QVBoxLayout, QFormLayout, QLineEdit, QPushButton, QHBoxLayout, QLabel, QFileDialog
import os

class ProjectRootDialog(QDialog):
    def __init__(self, auth_manager, parent=None):
        super().__init__(parent)
        self.auth = auth_manager
        self.setWindowTitle("Project Storage Settings")
        self.setMinimumWidth(400)
        self.setup_ui()

    def setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setSpacing(15)

        layout.addWidget(QLabel("PROJECT STORAGE"))
        root_form = QFormLayout()
        root_row = QHBoxLayout()
        self.root_edit = QLineEdit(self.auth.settings.get("project_root", ""))
        root_btn = QPushButton("Browse")
        root_btn.clicked.connect(self.browse_root)
        root_row.addWidget(self.root_edit)
        root_row.addWidget(root_btn)
        root_form.addRow("Default Root:", root_row)
        layout.addLayout(root_form)
        note = QLabel("This is the shared studio folder: every PC should point at the same folder on the "
                      "NAS. Users, teams and the project list live inside it (users in the hidden "
                      "'.muffin_studio' folder), so they're the same on every machine.")
        note.setWordWrap(True)
        note.setProperty("role", "muted")
        layout.addWidget(note)

        layout.addStretch()

        save_btn = QPushButton("SAVE STORAGE SETTINGS")
        save_btn.setObjectName("SaveBtn")
        save_btn.setFixedHeight(40)
        save_btn.clicked.connect(self.save)
        layout.addWidget(save_btn)

    def browse_root(self):
        p = QFileDialog.getExistingDirectory(self, "Select Default Project Root")
        if p: self.root_edit.setText(p)

    def save(self):
        self.auth.set_project_root(self.root_edit.text().strip())   # also switches to that folder's users
        self.accept()

class DCCPathsDialog(QDialog):
    def __init__(self, auth_manager, parent=None):
        super().__init__(parent)
        self.auth = auth_manager
        self.setWindowTitle("DCC Path Settings")
        self.setMinimumWidth(500)

        self.paths = self.auth.dcc_paths
        self.setup_ui()

    def setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setSpacing(15)

        layout.addWidget(QLabel("DCC EXECUTABLES"))
        dcc_form = QFormLayout()
        self.edits = {}
        for dcc in ["Maya", "Blender", "Houdini", "Nuke", "Painter"]:
            row = QHBoxLayout()
            edit = QLineEdit(self.paths.get(dcc, ""))
            self.edits[dcc] = edit
            btn = QPushButton("Browse")
            btn.clicked.connect(lambda _, d=dcc, e=edit: self.browse(d, e))
            row.addWidget(edit)
            row.addWidget(btn)
            dcc_form.addRow(f"{dcc} Path:", row)
        # Nuke's licence mode is a launch flag (same exe for Nuke / NukeX / Non-commercial).
        self.nuke_args = QLineEdit((self.auth.settings.get("dcc_args") or {}).get("Nuke", ""))
        self.nuke_args.setPlaceholderText("e.g. --nukex   or   --nc (non-commercial)   or   --indie")
        dcc_form.addRow("Nuke flags:", self.nuke_args)
        layout.addLayout(dcc_form)

        detect_btn = QPushButton("Auto-detect")
        detect_btn.setToolTip("Scan the standard install folders and fill these "
                              "paths in — review them before saving")
        detect_btn.clicked.connect(self.autodetect)
        layout.addWidget(detect_btn)

        layout.addStretch()

        save_btn = QPushButton("SAVE DCC PATHS")
        save_btn.setObjectName("SaveBtn")
        save_btn.setFixedHeight(40)
        save_btn.clicked.connect(self.save)
        layout.addWidget(save_btn)

    def autodetect(self):
        """Fill every path from the standard install folders in one click,
        asking which version to use when several are installed."""
        from PySide6.QtWidgets import QInputDialog, QMessageBox

        from core import autodetect

        found = autodetect.detect_all()
        filled = []
        for dcc, candidates in found.items():
            if not candidates or dcc not in self.edits:
                continue
            if len(candidates) == 1:
                path = candidates[0][1]
            else:
                versions = [v for v, _ in candidates]
                version, ok = QInputDialog.getItem(
                    self, f"{dcc} version",
                    f"Several {dcc} versions found — pick one:", versions, 0, False)
                if not ok:
                    continue
                path = dict(candidates)[version]
            self.edits[dcc].setText(path)
            filled.append(dcc)

        if filled:
            QMessageBox.information(
                self, "Auto-detect",
                "Filled in: " + ", ".join(filled) + ".\n\nReview the paths and "
                "click SAVE DCC PATHS.")
        else:
            QMessageBox.information(
                self, "Auto-detect",
                "No DCC installs were found in the standard locations.\n"
                "Use the Browse buttons to set them manually.")

    def browse(self, dcc, edit):
        import platform
        if platform.system() == "Windows":
            filter_str = "Executable (*.exe);;All Files (*)"
        elif platform.system() == "Darwin":
            filter_str = "Application (*.app);;All Files (*)"
        else:
            filter_str = "All Files (*)"

        path, _ = QFileDialog.getOpenFileName(self, f"Select {dcc} Executable", "", filter_str)       
        if path:
            edit.setText(path)

    def save(self):
        new_paths = {d: e.text() for d, e in self.edits.items()}
        self.auth.dcc_paths = new_paths
        args = dict(self.auth.settings.get("dcc_args") or {})
        args["Nuke"] = self.nuke_args.text().strip()
        self.auth.settings["dcc_args"] = args
        self.auth.save_settings(self.auth.settings.get("last_user", ""), self.auth.settings.get("last_pass", ""), self.auth.settings.get("remember", False))
        self.accept()
