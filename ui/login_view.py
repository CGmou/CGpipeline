from PySide6.QtWidgets import (QWidget, QVBoxLayout, QLineEdit, QPushButton, QLabel, QCheckBox, QMessageBox, QHBoxLayout,
                             QDialog, QFormLayout, QApplication)
from PySide6.QtCore import Signal, Qt

class LoginView(QWidget):
    login_success = Signal(dict)

    def __init__(self, auth_manager, kitsu=None):
        super().__init__()
        self.auth = auth_manager
        self.kitsu = kitsu
        self.setup_ui()

    def setup_ui(self):
        """Graphite sign-in: just the form, in a small card in the middle of the window."""
        from ui import theme
        from PySide6.QtWidgets import QFrame
        self._frame_cls = QFrame
        root = QVBoxLayout(self)
        root.setAlignment(Qt.AlignCenter)
        self.container = QFrame()
        self.container.setObjectName("Card")
        self.container.setFixedWidth(400)
        c_layout = QVBoxLayout(self.container)
        c_layout.setContentsMargins(32, 30, 32, 28)
        c_layout.setSpacing(14)
        logo = QHBoxLayout()
        logo.setSpacing(12)
        mark = QLabel()
        pm = theme.app_pixmap(52)
        if pm.isNull():
            mark.setText("M")
            mark.setFixedSize(40, 40)
            mark.setAlignment(Qt.AlignCenter)
            mark.setStyleSheet(f"background: {theme.AMBER}; color: {theme.AMBER_INK}; border-radius: 10px; font-weight: 700; font-size: 19px;")
        else:
            mark.setPixmap(pm)
        logo.addWidget(mark)
        names = QVBoxLayout()
        names.setSpacing(0)
        n1 = QLabel("Muffin Pipeline")
        n1.setStyleSheet("font-weight: 700; font-size: 20px; background: transparent;")
        names.addWidget(n1)
        sub = theme.label("Sign in with your studio account", "muted")
        sub.setStyleSheet("background: transparent;")
        names.addWidget(sub)
        logo.addLayout(names, 1)
        c_layout.addLayout(logo)

        # Studio folder (project root on the NAS): where the shared users live.
        self.studio_box = QFrame()
        self.studio_box.setObjectName("StudioBox")
        sb = QVBoxLayout(self.studio_box)
        sb.setContentsMargins(12, 10, 12, 10)
        sb.setSpacing(6)
        self.studio_lbl = QLabel()
        self.studio_lbl.setWordWrap(True)
        self.studio_lbl.setTextFormat(Qt.RichText)
        sb.addWidget(self.studio_lbl)
        srow = QHBoxLayout()
        srow.setSpacing(6)
        self.studio_pick = theme.button("Choose studio folder…", "secondary")
        self.studio_pick.clicked.connect(self.on_pick_studio)
        self.studio_retry = theme.button("Retry", "quiet")
        self.studio_retry.clicked.connect(self.refresh_studio)
        srow.addWidget(self.studio_pick)
        srow.addWidget(self.studio_retry)
        srow.addStretch()
        sb.addLayout(srow)
        c_layout.addWidget(self.studio_box)
        c_layout.addSpacing(6)

        def field(caption, w):
            box = QVBoxLayout()
            box.setSpacing(6)
            cap = QLabel(caption)
            cap.setStyleSheet(f"color: {theme.TEXT2}; font-size: 12px; font-weight: 500;")
            box.addWidget(cap)
            w.setMinimumHeight(30)
            box.addWidget(w)
            c_layout.addLayout(box)

        self.user_edit = QLineEdit()
        self.user_edit.setPlaceholderText("Username")
        self.user_edit.setText(self.auth.settings.get("last_user", ""))
        field("Username", self.user_edit)
        self.pass_edit = QLineEdit()
        self.pass_edit.setPlaceholderText("Password")
        self.pass_edit.setEchoMode(QLineEdit.Password)
        self.pass_edit.setText(self.auth.settings.get("last_pass", ""))
        self.pass_edit.returnPressed.connect(self.on_login)
        field("Password", self.pass_edit)
        self.remember_check = QCheckBox("Keep me signed in")
        self.remember_check.setChecked(self.auth.settings.get("remember", False))
        c_layout.addWidget(self.remember_check)
        self.login_btn = theme.button("Sign in", "primary")
        self.login_btn.setMinimumHeight(44)
        self.login_btn.clicked.connect(self.on_login)
        c_layout.addWidget(self.login_btn)
        orrow = QHBoxLayout()
        l1, l2 = QFrame(), QFrame()
        for ln in (l1, l2):
            ln.setFixedHeight(1)
            ln.setStyleSheet(f"background: {theme.LINE_SOFT};")
        orrow.addWidget(l1, 1)
        orrow.addWidget(theme.label("or", "muted"))
        orrow.addWidget(l2, 1)
        c_layout.addLayout(orrow)
        self.kitsu_btn = QPushButton("Sign in with Kitsu")
        self.kitsu_btn.setMinimumHeight(44)
        self.kitsu_btn.setStyleSheet(f"QPushButton {{ background: #102523; color: {theme.TEAL_FG}; border: 1px solid #1F5E56; "
                                     f"font-weight: 600; font-size: 14px; }} QPushButton:hover {{ background: #15302D; }}")
        self.kitsu_btn.clicked.connect(self.on_kitsu_login)
        c_layout.addWidget(self.kitsu_btn)
        self.refresh_studio()
        root.addWidget(self.container)
        from core.constants import APP_VERSION
        ver = theme.label(f"v{APP_VERSION}", "mono")
        ver.setAlignment(Qt.AlignCenter)
        ver.setStyleSheet(f"color: {theme.MUTED}; margin-top: 10px;")
        root.addWidget(ver)

    def on_kitsu_login(self):
        from core.kitsu import KitsuManager
        if not KitsuManager.available():
            QMessageBox.warning(self, "Kitsu", "The 'gazu' package is not installed.\nRun: pip install gazu")
            return

        dlg = QDialog(self)
        dlg.setWindowTitle("Login with Kitsu")
        dlg.setMinimumWidth(380)
        form = QFormLayout(dlg)
        s = self.auth.settings
        host_e = QLineEdit(s.get("kitsu_host", "")); host_e.setPlaceholderText("https://your-studio.cg-wire.com")
        email_e = QLineEdit(s.get("kitsu_email", ""))
        pass_e = QLineEdit(s.get("kitsu_pass", "") if s.get("kitsu_remember") else "")
        pass_e.setEchoMode(QLineEdit.Password)
        remember_c = QCheckBox("Remember credentials")
        remember_c.setChecked(bool(s.get("kitsu_remember", False)))
        form.addRow("Host:", host_e)
        form.addRow("Email:", email_e)
        form.addRow("Password:", pass_e)
        form.addRow("", remember_c)
        status = QLabel("")
        status.setStyleSheet("color: #888; font-size: 11px;")
        status.setWordWrap(True)
        form.addRow(status)
        connect_btn = QPushButton("Connect & sign in")
        connect_btn.setProperty("variant", "primary")
        form.addRow(connect_btn)

        def do_connect():
            host, email, pw = host_e.text().strip(), email_e.text().strip(), pass_e.text()
            if not (host and email and pw):
                status.setText("Enter host, email, and password.")
                return
            status.setText("Connecting…")
            QApplication.setOverrideCursor(Qt.WaitCursor)
            try:
                km = self.kitsu or KitsuManager()
                ok, msg = km.connect(host, email, pw)
            finally:
                QApplication.restoreOverrideCursor()
            if not ok:
                status.setText(msg)
                return
            # Persist connection so the Kitsu menu is also connected.
            self.auth.settings["kitsu_host"] = host
            self.auth.settings["kitsu_email"] = email
            self.auth.settings["kitsu_remember"] = remember_c.isChecked()
            self.auth.settings["kitsu_pass"] = pw if remember_c.isChecked() else ""
            self.auth.save()
            user = self.auth.login_with_kitsu(km.email, km.user_name, role=km.pipeline_role())
            dlg.accept()
            self.login_success.emit(user)

        connect_btn.clicked.connect(do_connect)
        pass_e.returnPressed.connect(do_connect)
        dlg.exec()

    def refresh_studio(self):
        """Show where users come from; offer to pick the studio folder on a new PC, or when the
        NAS can't be reached (artists can't repoint a working one: that's an admin setting)."""
        from ui import theme
        self.auth.reload()
        state = self.auth.studio_state()
        full = self.auth.project_root
        # long UNC / NAS paths don't wrap: shorten in the middle, full path on hover
        root = self.studio_lbl.fontMetrics().elidedText(full, Qt.ElideMiddle, 300)
        self.studio_lbl.setToolTip(full)
        if state == "shared":
            n = len(self.auth.users)
            self.studio_lbl.setText(f"<span style='color:{theme.GREEN}'>●</span> Studio folder "
                                    f"<b>{root}</b><br><span style='color:{theme.MUTED}'>{n} user{'s' if n != 1 else ''} "
                                    f"shared by every PC</span>")
            self.studio_box.setStyleSheet(f"QFrame#StudioBox {{ background: {theme.RAISED}; border-radius: 8px; }}")
            self.studio_pick.hide()
            self.studio_retry.hide()
            self.studio_box.setVisible(False)   # all good: nothing to show
        elif state == "unreachable":
            self.studio_lbl.setText(f"<span style='color:#FF9A80'>●</span> Can't reach the studio folder "
                                    f"<b>{root}</b>.<br><span style='color:{theme.TEXT2}'>Check the network or NAS, "
                                    f"then Retry. Users are kept there, so sign-in waits until it's back.</span>")
            self.studio_box.setStyleSheet("QFrame#StudioBox { background: #2A1611; border: 1px solid #5A2A1E; "
                                          "border-radius: 8px; }")
            self.studio_pick.show()
            self.studio_retry.show()
            self.studio_box.setVisible(True)
        else:
            self.studio_lbl.setText(f"<span style='color:{theme.AMBER}'>●</span> <b>No studio folder on this PC "
                                    f"yet.</b><br><span style='color:{theme.TEXT2}'>Pick the shared projects folder on "
                                    f"your NAS so you sign in with the studio's users. Until then this PC uses its own "
                                    f"local users.</span>")
            self.studio_box.setStyleSheet(f"QFrame#StudioBox {{ background: {theme.AMBER_SOFT_BG}; border: 1px solid "
                                          f"#5A4520; border-radius: 8px; }}")
            self.studio_pick.show()
            self.studio_retry.hide()
            self.studio_box.setVisible(True)
        blocked = state == "unreachable"
        for w in (self.login_btn, self.kitsu_btn, self.user_edit, self.pass_edit):
            w.setEnabled(not blocked)

    def on_pick_studio(self):
        from PySide6.QtWidgets import QFileDialog
        path = QFileDialog.getExistingDirectory(self, "Studio folder: the shared projects folder on the NAS",
                                                self.auth.project_root or "")
        if not path:
            return
        self.auth.set_project_root(path)
        self.refresh_studio()

    def on_login(self):
        u = self.user_edit.text()
        p = self.pass_edit.text()
        rem = self.remember_check.isChecked()
        user = self.auth.login(u, p, remember=rem)
        if user: self.login_success.emit(user)
        else: QMessageBox.warning(self, "Error", "Invalid username or password.")

