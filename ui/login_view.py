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
        root.addWidget(self.container)
        ver = theme.label("v0.0.1", "mono")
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

    def on_login(self):
        u = self.user_edit.text()
        p = self.pass_edit.text()
        rem = self.remember_check.isChecked()
        user = self.auth.login(u, p, remember=rem)
        if user: self.login_success.emit(user)
        else: QMessageBox.warning(self, "Error", "Invalid username or password.")

