"""Pre-publish check report (Maya / Houdini / Nuke — any DCC with PySide).

    ok = validate_qt.check_before_publish("Maya", context, parent)

Runs core.validate.run(); if everything passes it returns True without showing anything.
Otherwise it shows the results — errors (block), warnings (publish anyway allowed) — with
Fix and Select buttons per problem and a Re-check button. Returns True when the publish
may go ahead. Relative imports only (Nuke loads the core package as muffin_core).
"""

try:
    from PySide6 import QtCore, QtWidgets
except ImportError:   # Maya 2024 and older
    from PySide2 import QtCore, QtWidgets

try:
    from .. import validate
except ImportError:
    from core import validate

COLORS = {"error": ("#3D1D16", "#FF9A80", "ERROR"), "warning": ("#3A2A12", "#FFC06B", "WARNING"),
          "info": ("#1E2B47", "#A9C2FF", "INFO")}


class ValidationDialog(QtWidgets.QDialog):
    def __init__(self, dcc, context, results, parent=None):
        super().__init__(parent)
        self.dcc, self.context, self.results = dcc, context, results
        self.setWindowTitle("MuffinPipeline — Publish checks")
        self.resize(680, 460)
        self.setStyleSheet("QDialog { background: #17191D; } QLabel { color: #ECEEF2; }"
                           "QPushButton { background: #1F2227; color: #ECEEF2; border: 1px solid #2A2E35; "
                           "border-radius: 6px; padding: 5px 12px; } QPushButton:hover { background: #262A31; }"
                           "QPushButton:disabled { color: #555A63; }"
                           "QPushButton#Go { background: #F2A33A; color: #1A1206; border: none; font-weight: 600; }"
                           "QPushButton#Go:disabled { background: #3A3022; color: #7A6A50; }"
                           "QScrollArea { border: none; background: transparent; }")
        lay = QtWidgets.QVBoxLayout(self)
        self.head = QtWidgets.QLabel()
        self.head.setStyleSheet("font-size: 16px; font-weight: 700;")
        lay.addWidget(self.head)
        self.sub = QtWidgets.QLabel()
        self.sub.setStyleSheet("color: #8A909B;")
        self.sub.setWordWrap(True)
        lay.addWidget(self.sub)
        self.area = QtWidgets.QScrollArea()
        self.area.setWidgetResizable(True)
        lay.addWidget(self.area, 1)
        row = QtWidgets.QHBoxLayout()
        recheck = QtWidgets.QPushButton("Re-check")
        recheck.clicked.connect(self.recheck)
        row.addWidget(recheck)
        row.addStretch()
        cancel = QtWidgets.QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        row.addWidget(cancel)
        self.go = QtWidgets.QPushButton("Publish")
        self.go.setObjectName("Go")
        self.go.clicked.connect(self.accept)
        row.addWidget(self.go)
        lay.addLayout(row)
        self._fill()

    def _fill(self):
        errors = validate.blocking(self.results)
        self.head.setText("Fix these before publishing" if errors else
                          ("Publish with warnings?" if self.results else "All checks passed"))
        self.sub.setText(validate.summary(self.results) + (
            " — errors block the publish; use Fix, or correct them in the scene and Re-check."
            if errors else " — you can publish anyway, or fix them first."))
        self.go.setEnabled(not errors)
        self.go.setText("Publish anyway" if self.results and not errors else "Publish")
        box = QtWidgets.QWidget()
        v = QtWidgets.QVBoxLayout(box)
        v.setSpacing(8)
        order = {"error": 0, "warning": 1, "info": 2}
        for r in sorted(self.results, key=lambda r: order.get(r.level, 3)):
            bg, fg, tag = COLORS.get(r.level, COLORS["info"])
            card = QtWidgets.QFrame()
            card.setStyleSheet(f"QFrame {{ background: #1B1E23; border: 1px solid #23262C; border-left: 3px solid {fg}; "
                               f"border-radius: 6px; }} QLabel {{ border: none; background: transparent; }}")
            h = QtWidgets.QHBoxLayout(card)
            pill = QtWidgets.QLabel(tag)
            pill.setStyleSheet(f"background: {bg}; color: {fg}; border-radius: 8px; padding: 2px 8px; "
                               f"font-size: 10px; font-weight: 700;")
            h.addWidget(pill, 0, QtCore.Qt.AlignTop)
            col = QtWidgets.QVBoxLayout()
            t = QtWidgets.QLabel(r.check)
            t.setStyleSheet("font-weight: 700;")
            col.addWidget(t)
            m = QtWidgets.QLabel(r.message)
            m.setWordWrap(True)
            m.setStyleSheet("color: #B4B9C2;")
            col.addWidget(m)
            h.addLayout(col, 1)
            if r.nodes:
                b = QtWidgets.QPushButton("Select")
                b.clicked.connect(lambda _=False, r=r: validate.select_nodes(self.dcc, r.nodes))
                h.addWidget(b, 0, QtCore.Qt.AlignTop)
            if r.fix:
                b = QtWidgets.QPushButton(r.fix_label)
                b.clicked.connect(lambda _=False, r=r: self._fix(r))
                h.addWidget(b, 0, QtCore.Qt.AlignTop)
            v.addWidget(card)
        v.addStretch()
        self.area.setWidget(box)

    def _fix(self, r):
        try:
            r.fix()
        except Exception as e:
            QtWidgets.QMessageBox.warning(self, "Fix failed", f"{r.check}: {e}")
        self.recheck()

    def recheck(self):
        self.results = validate.run(self.dcc, self.context)
        self._fill()


def check_before_publish(dcc, context, parent=None):
    """True = go ahead with the publish."""
    results = validate.run(dcc, context)
    if not results:
        return True
    dlg = ValidationDialog(dcc, context, results, parent)
    return dlg.exec() == QtWidgets.QDialog.Accepted
