"""Editorial import dialog — a supervisor picks the cut (EDL, or OTIO / FCP XML when
opentimelineio is installed), previews what will happen per shot, and imports it as
SHOT tasks with frame ranges, handles and cut order (core/editorial.py does the work).

    EditorialDialog(project_path, user, parent).exec()
"""

import os

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush
from PySide6.QtWidgets import (QCheckBox, QDialog, QFileDialog, QFormLayout, QFrame, QHBoxLayout,
                               QHeaderView, QLineEdit, QMessageBox, QSpinBox, QDoubleSpinBox,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget, QAbstractItemView)

from core import editorial
from core.registry import TaskRegistry
from ui import theme

SHOT_TASK_TYPES = ["Layout", "Blocking", "Animation", "CFX", "FX", "Lighting", "Comp"]

ACTION_COLORS = {   # dark-look colours; theme.qc() translates them for light mode
    "new": theme.GREEN,
    "update": theme.AMBER,
    "unchanged": theme.MUTED,
}

COLS = ["Shot", "Order", "Duration", "Frames", "Rec In", "Rec Out", "Action", "Changes"]


class EditorialDialog(QDialog):
    def __init__(self, project_path, user="", parent=None):
        super().__init__(parent)
        self.project_path = project_path
        self.user = user or ""
        self.cuts = []
        self.plan = []
        self.setWindowTitle("Import Edit")
        self.setMinimumSize(900, 620)
        self.resize(1000, 760)
        self._build()
        self._refresh_buttons()

    # ---- ui ---------------------------------------------------------------------
    def _build(self):
        reg = TaskRegistry(self.project_path)
        fps_default = float(reg.data.get("fps") or 24)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 22, 24, 20)
        lay.setSpacing(14)

        lay.addWidget(theme.label("Import Edit", "title"))
        lay.addWidget(theme.label("Create or update shot tasks from the cut: frame ranges, handles "
                                  "and cut order. Nothing is written until you press Import.", "subtitle"))

        # file row
        file_row = QHBoxLayout()
        self.file_edit = QLineEdit()
        self.file_edit.setPlaceholderText("Pick an EDL" + (", OTIO or FCP XML" if editorial.otio_available()
                                                            else " (CMX3600)"))
        self.file_edit.editingFinished.connect(self._load_file)
        browse = theme.button("Browse...", "secondary")
        browse.clicked.connect(self._browse)
        file_row.addWidget(self.file_edit, 1)
        file_row.addWidget(browse)
        lay.addLayout(file_row)

        # settings panel
        panel = QFrame()
        panel.setObjectName("Panel")
        prow = QHBoxLayout(panel)
        prow.setContentsMargins(16, 14, 16, 14)
        prow.setSpacing(28)

        left = QFormLayout()
        left.setSpacing(10)
        left.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.fps_spin = QDoubleSpinBox()
        self.fps_spin.setRange(1.0, 120.0)
        self.fps_spin.setDecimals(3)
        self.fps_spin.setValue(fps_default)
        self.start_spin = QSpinBox()
        self.start_spin.setRange(0, 999999)
        self.start_spin.setValue(1001)
        self.handles_spin = QSpinBox()
        self.handles_spin.setRange(0, 1000)
        self.handles_spin.setValue(8)
        self.regex_edit = QLineEdit()
        self.regex_edit.setPlaceholderText(r"optional, e.g. (?P<shot>sq\d+_sh\d+)")
        for w in (self.fps_spin, self.start_spin, self.handles_spin):
            w.setFixedWidth(110)
        left.addRow("FPS", self.fps_spin)
        left.addRow("Start frame", self.start_spin)
        left.addRow("Handles", self.handles_spin)
        left.addRow("Shot-name regex", self.regex_edit)
        prow.addLayout(left, 3)

        right = QVBoxLayout()
        right.setSpacing(8)
        right.addWidget(theme.label("TASKS TO CREATE PER SHOT", "section"))
        grid = QWidget()
        gl = QHBoxLayout(grid)
        gl.setContentsMargins(0, 0, 0, 0)
        gl.setSpacing(12)
        self.type_checks = {}
        cols = [QVBoxLayout() for _ in range(2)]
        for i, tt in enumerate(SHOT_TASK_TYPES):
            cb = QCheckBox(tt)
            cb.setChecked(tt in editorial.DEFAULT_TASK_TYPES)
            cb.toggled.connect(self._replan)
            self.type_checks[tt] = cb
            cols[i % 2].addWidget(cb)
        for c in cols:
            c.addStretch()
            gl.addLayout(c)
        gl.addStretch()
        right.addWidget(grid)
        self.playlist_check = QCheckBox("Create a playlist in cut order")
        self.playlist_check.setChecked(True)
        self.playlist_check.toggled.connect(self._refresh_buttons)
        right.addWidget(self.playlist_check)
        right.addStretch()
        prow.addLayout(right, 2)
        lay.addWidget(panel)

        for w in (self.fps_spin, self.start_spin, self.handles_spin):
            w.valueChanged.connect(self._on_setting_changed)
        self.regex_edit.editingFinished.connect(self._replan)

        # preview
        head = QHBoxLayout()
        head.addWidget(theme.label("PREVIEW", "section"))
        head.addStretch()
        self.counts_label = theme.label("", "muted")
        head.addWidget(self.counts_label)
        lay.addLayout(head)

        self.table = QTableWidget(0, len(COLS))
        self.table.setHorizontalHeaderLabels(COLS)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        hh = self.table.horizontalHeader()
        for i in range(len(COLS) - 1):
            hh.setSectionResizeMode(i, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(len(COLS) - 1, QHeaderView.Stretch)
        self.table.setMinimumHeight(240)
        lay.addWidget(self.table, 1)

        self.status_label = theme.label("", "muted")
        self.status_label.setWordWrap(True)
        lay.addWidget(self.status_label)

        # buttons
        btns = QHBoxLayout()
        btns.addStretch()
        self.close_btn = theme.button("Close", "quiet")
        self.close_btn.clicked.connect(self.reject)
        self.import_btn = theme.button("Import", "primary")
        self.import_btn.clicked.connect(self._import)
        btns.addWidget(self.close_btn)
        btns.addWidget(self.import_btn)
        lay.addLayout(btns)

    # ---- actions ----------------------------------------------------------------
    def _browse(self):
        start = os.path.dirname(self.file_edit.text()) or self.project_path
        p, _ = QFileDialog.getOpenFileName(self, "Pick the edit", start, editorial.supported_filter())
        if p:
            self.set_file(p)

    def set_file(self, path):
        self.file_edit.setText(path)
        self._load_file()

    def _load_file(self):
        path = self.file_edit.text().strip()
        self.cuts = []
        if not path:
            self._replan()
            return
        try:
            self.cuts = editorial.parse_timeline(path, self.fps_spin.value())
            self._status("Read %d video event(s) from %s." % (len(self.cuts), os.path.basename(path)))
        except editorial.EditorialError as e:
            self._status(str(e), error=True)
        self._replan()

    def _on_setting_changed(self, *_):
        if self.sender() is self.fps_spin and self.file_edit.text().strip():
            self._load_file()      # timecode -> frames depends on fps
        else:
            self._replan()

    def selected_types(self):
        return [tt for tt, cb in self.type_checks.items() if cb.isChecked()]

    def _replan(self, *_):
        self.plan = []
        if self.cuts:
            regex = self.regex_edit.text().strip() or None
            try:
                self.plan = editorial.plan_import(
                    self.project_path, self.cuts, start_frame=self.start_spin.value(),
                    handles=self.handles_spin.value(), task_types=self.selected_types(),
                    shot_regex=regex, edl_source=os.path.basename(self.file_edit.text().strip()))
            except Exception as e:   # noqa: BLE001 - bad regex etc.
                self._status("Could not build the preview: %s" % e, error=True)
        self._fill_table()
        self._refresh_buttons()

    def _fill_table(self):
        self.table.setRowCount(len(self.plan))
        counts = {"new": 0, "update": 0, "unchanged": 0}
        for r, row in enumerate(self.plan):
            counts[row["action"]] = counts.get(row["action"], 0) + 1
            vals = [row["shot"], str(row["cut_order"]), str(row["duration"]),
                    "%d-%d" % (row["frame_start"], row["frame_end"]), row["rec_in_tc"], row["rec_out_tc"],
                    row["action"].upper(), "; ".join(row["changes"])]
            col = theme.qc(ACTION_COLORS.get(row["action"], theme.TEXT2))
            for c, v in enumerate(vals):
                it = QTableWidgetItem(v)
                if c in (1, 2):
                    it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                if c == 6:
                    it.setForeground(QBrush(col))
                    f = it.font()
                    f.setBold(True)
                    it.setFont(f)
                elif c == 0:
                    f = it.font()
                    f.setBold(True)
                    it.setFont(f)
                elif c in (4, 5):
                    it.setFont(theme.mono_font(12))
                elif c == 7:
                    it.setForeground(QBrush(theme.qc(theme.MUTED)))
                if row.get("uses", 1) > 1 and c == 0:
                    it.setToolTip("Used %d times in the cut (events %s)" %
                                  (row["uses"], ", ".join(str(e) for e in row["events"])))
                self.table.setItem(r, c, it)
        if self.plan:
            self.counts_label.setText("%d shots  ·  %d new  ·  %d update  ·  %d unchanged" % (
                len(self.plan), counts["new"], counts["update"], counts["unchanged"]))
        else:
            self.counts_label.setText("")

    def _refresh_buttons(self, *_):
        todo = any(r["action"] != "unchanged" for r in self.plan)
        self.import_btn.setEnabled(bool(todo or (self.plan and self.playlist_check.isChecked())))

    def _status(self, text, error=False):
        self.status_label.setText(text)
        # errors in the theme's retake red; plain notes use the label's muted role colour
        self.status_label.setStyleSheet("color: #FF9A80;" if error else "")

    def _import(self):
        if not self.plan:
            return
        if not self.selected_types() and any(r["action"] == "new" for r in self.plan):
            QMessageBox.warning(self, "Import Edit", "Tick at least one task type to create.")
            return
        try:
            summary = editorial.apply_import(self.project_path, self.plan, user=self.user)
        except Exception as e:   # noqa: BLE001
            QMessageBox.critical(self, "Import Edit", "Import failed:\n%s" % e)
            return
        lines = ["%d new shot(s), %d updated, %d unchanged." % (
                     summary["shots_new"], summary["shots_updated"], summary["shots_unchanged"]),
                 "%d task(s) created, %d task(s) updated." % (summary["tasks_created"], summary["tasks_updated"])]
        if self.playlist_check.isChecked():
            try:
                from core import playlists
                entries = editorial.cut_ordered_entries(self.project_path)
                name = "Cut - " + os.path.splitext(os.path.basename(self.file_edit.text().strip()))[0]
                playlists.create(self.project_path, name, self.user, entries)
                lines.append('Playlist "%s" created (%d shots).' % (name, len(entries)))
            except Exception as e:   # noqa: BLE001
                lines.append("Playlist could not be created: %s" % e)
        if summary["errors"]:
            lines.append("Errors:\n  " + "\n  ".join(summary["errors"]))
        self.last_summary = summary
        self._status(" ".join(lines[:2]))
        self._replan()   # everything imported now reads "unchanged"
        QMessageBox.information(self, "Import Edit", "\n".join(lines))
