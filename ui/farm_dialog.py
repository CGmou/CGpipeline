"""Farm submission UI: FarmSubmitDialog (send a task's scene to Deadline or this machine's
local queue) and FarmJobsWidget (the project's farm jobs, with a Refresh that polls them
and sends finished renders to Review).

Hub:   FarmSubmitDialog(project_data, task, scene_file, "Houdini", self).exec()
DCC:   FarmSubmitDialog.from_env(scene_file, "Houdini").exec()    # task from CGP_* env

Works under PySide6 (hub, Maya 2025+, Houdini 21+) and PySide2 (older DCCs). The Graphite
look comes from the app stylesheet (ui.theme.apply); inside a DCC the widgets just carry
the same variant/role properties.
"""

import os

try:
    from hutil.Qt import QtCore, QtGui, QtWidgets      # Houdini's shim
except Exception:
    try:
        from PySide6 import QtCore, QtGui, QtWidgets
    except Exception:
        from PySide2 import QtCore, QtGui, QtWidgets

try:
    from core import farm, reviews
    farm.build_job
except Exception:   # Nuke owns a module called `core`; the repo package is muffin_core there
    from muffin_core import farm, reviews

try:
    from ui import theme as _theme
    _button, _label = _theme.button, _theme.label
except Exception:   # PySide2 DCC: same properties, the host's own style
    _theme = None

    def _button(text, variant="quiet", parent=None):
        b = QtWidgets.QPushButton(text, parent)
        b.setProperty("variant", variant)
        return b

    def _label(text="", role=None, parent=None):
        l = QtWidgets.QLabel(text, parent)
        if role:
            l.setProperty("role", role)
        return l


TARGET_DEADLINE = "Deadline"
TARGET_DRY = "Deadline (dry run - write job files only)"
TARGET_LOCAL = "This machine (local queue)"

_STATUS_COLORS = {"completed": "#7FE0A6", "failed": "#FF9A80", "rendering": "#FFC06B",
                  "queued": "#B4B9C2", "submitted": "#A9C2FF", "dry-run": "#8A909B"}


def _mono():
    f = QtGui.QFont("Consolas")
    f.setStyleHint(QtGui.QFont.Monospace)
    f.setPixelSize(12)
    return f


class FarmSubmitDialog(QtWidgets.QDialog):
    """Pick frames / chunk / priority / pool / renderer / output and a target, check the
    job info preview, Submit. After exec(): self.result (farm.submit result or the local
    record) is set when something was submitted."""

    def __init__(self, project, task, scene_file, dcc, parent=None):
        super().__init__(parent)
        self.project = dict(project or {})
        self.task = dict(task or {})
        self.dcc = dcc
        self.result = None
        self.deadline = farm.find_deadline()
        self.setWindowTitle("Submit to Farm")
        self.setMinimumSize(760, 640)

        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(10)
        pin = farm.pinned_version(self.project, dcc)
        lay.addWidget(_label("Submit to Farm", "cardtitle"))
        lay.addWidget(_label(f"{self.project.get('name', '')}  ·  {self.task.get('name', '?')} "
                             f"{self.task.get('type', '')}  ·  {dcc} {pin or '(version not pinned)'}",
                             "muted"))

        form = QtWidgets.QFormLayout()
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(8)
        form.setLabelAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)

        self.scene = QtWidgets.QLineEdit(os.path.normpath(scene_file) if scene_file else "")
        browse_scene = _button("Browse", "quiet")
        browse_scene.clicked.connect(self._pick_scene)
        form.addRow("Scene", self._row(self.scene, browse_scene))

        s, e = farm.frame_range_of(self.task)
        self.start, self.end = self._spin(-100000, 1000000, s), self._spin(-100000, 1000000, e)
        self.chunk = self._spin(1, 100000, 10)
        self.priority = self._spin(0, 100, 50)
        frames = QtWidgets.QHBoxLayout()
        for w, txt in ((self.start, None), (self.end, "to"), (self.chunk, "Chunk"), (self.priority, "Priority")):
            if txt:
                frames.addWidget(_label(txt, "muted"))
            frames.addWidget(w)
        frames.addStretch(1)
        form.addRow("Frames", self._wrap(frames))

        self.pool, self.group = QtWidgets.QLineEdit(), QtWidgets.QLineEdit()
        self.pool.setPlaceholderText("none")
        self.group.setPlaceholderText("none")
        pg = QtWidgets.QHBoxLayout()
        pg.addWidget(self.pool)
        pg.addWidget(_label("Group", "muted"))
        pg.addWidget(self.group)
        form.addRow("Pool", self._wrap(pg))

        self.renderer = QtWidgets.QComboBox()
        self.renderer.addItems(farm.RENDERERS.get(dcc, []))
        self.node = QtWidgets.QComboBox()
        self.node.setEditable(True)
        self.node_label = _label("", "muted")
        rn = QtWidgets.QHBoxLayout()
        rn.addWidget(self.renderer)
        rn.addWidget(self.node_label)
        rn.addWidget(self.node, 1)
        form.addRow("Renderer", self._wrap(rn))

        self.output = QtWidgets.QLineEdit(farm.default_output_dir(self.task, scene_file))
        browse_out = _button("Browse", "quiet")
        browse_out.clicked.connect(self._pick_output)
        form.addRow("Output", self._row(self.output, browse_out))

        self.target = QtWidgets.QComboBox()
        self.target.addItems([TARGET_DEADLINE, TARGET_DRY, TARGET_LOCAL])
        if not self.deadline:
            self.target.model().item(0).setEnabled(False)
            self.target.setCurrentIndex(2)
        form.addRow("Target", self.target)
        self.note = _label("", "muted")
        self.note.setWordWrap(True)
        form.addRow("", self.note)
        lay.addLayout(form)

        lay.addWidget(_label("JOB PREVIEW", "section"))
        self.preview = QtWidgets.QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setFont(_mono())
        self.preview.setLineWrapMode(QtWidgets.QPlainTextEdit.NoWrap)
        lay.addWidget(self.preview, 1)

        buttons = QtWidgets.QHBoxLayout()
        buttons.addStretch(1)
        cancel = _button("Cancel", "quiet")
        cancel.clicked.connect(self.reject)
        self.submit_btn = _button("Submit", "primary")
        self.submit_btn.clicked.connect(self._submit)
        buttons.addWidget(cancel)
        buttons.addWidget(self.submit_btn)
        lay.addLayout(buttons)

        self._fill_node_choices()
        for w in (self.scene, self.pool, self.group, self.output):
            w.textChanged.connect(self._refresh)
        for w in (self.start, self.end, self.chunk, self.priority):
            w.valueChanged.connect(self._refresh)
        for w in (self.renderer, self.target):
            w.currentIndexChanged.connect(self._refresh)
        self.node.editTextChanged.connect(self._refresh)
        self.scene.editingFinished.connect(self._fill_node_choices)
        self._refresh()

    # ---- construction helpers ----
    @classmethod
    def from_env(cls, scene_file, dcc, parent=None):
        """For a DCC panel: project + task from the hub's CGP_REGISTRY_PATH / CGP_TASK_ID."""
        project, task = farm.context_from_env()
        if task is None:
            raise RuntimeError("No pipeline task in this session (open the scene from the hub).")
        return cls(project, task, scene_file, dcc, parent)

    def _spin(self, lo, hi, val):
        s = QtWidgets.QSpinBox()
        s.setRange(lo, hi)
        s.setValue(int(val))
        s.setMinimumWidth(84)
        return s

    def _wrap(self, layout):
        w = QtWidgets.QWidget()
        layout.setContentsMargins(0, 0, 0, 0)
        w.setLayout(layout)
        return w

    def _row(self, field, btn):
        h = QtWidgets.QHBoxLayout()
        h.addWidget(field, 1)
        h.addWidget(btn)
        return self._wrap(h)

    def _fill_node_choices(self):
        cur = self.node.currentText()
        self.node.blockSignals(True)
        self.node.clear()
        scene = self.scene.text().strip()
        if self.dcc == "Nuke":
            self.node_label.setText("Write node")
            names = [n for n, _f in farm.nuke_write_nodes(scene)]
            self.node.addItems(names or ["Write1"])
        elif self.dcc == "Houdini":
            usd = scene.lower().endswith(farm.USD_EXT)
            self.node_label.setText("Camera" if usd else "ROP")
            if not usd:
                self.node.addItems(["/out/karma1", "/stage/usdrender_rop1"])
        elif self.dcc == "Maya":
            self.node_label.setText("Camera")
        else:
            self.node_label.setText("")
        self.node.setVisible(bool(self.node_label.text()))
        if cur and self.node.isVisible():
            self.node.setEditText(cur)
        self.node.blockSignals(False)
        self._refresh()

    # ---- state ----
    def _extra(self):
        val = self.node.currentText().strip()
        if not val:
            return {}
        if self.dcc == "Nuke":
            return {"write_node": val}
        if self.dcc == "Houdini" and not self.scene.text().lower().endswith(farm.USD_EXT):
            return {"rop": val}
        return {"camera": val}

    def build(self):
        """(job_info, plugin_info) for the current fields."""
        return farm.build_job(self.project, self.task, self.dcc, self.scene.text().strip(),
                              (self.start.value(), self.end.value()), self.chunk.value(),
                              self.priority.value(), self.pool.text().strip(), self.group.text().strip(),
                              self.output.text().strip(), self.renderer.currentText(), self._extra())

    def _refresh(self, *_):
        t = self.target.currentText()
        if not self.deadline:
            note = "Deadline not found on this PC (no deadlinecommand) - pick the dry run to write " \
                   "the job files and see the command, or render on this machine."
        elif t == TARGET_DEADLINE:
            note = f"Submits with {self.deadline}"
        else:
            note = ""
        if t == TARGET_LOCAL:
            busy = " A local render is running now; this one waits its turn." if farm.local_worker_busy() else ""
            note = "Renders here, one job at a time, in the background (logs in .pipeline/farm)." + busy
        if self.dcc == "Houdini" and self.scene.text().lower().endswith(farm.USD_EXT) and t != TARGET_LOCAL:
            note += "  USD renders with husk one frame per task (chunk 1)."
        self.note.setText(note)
        try:
            job, plugin = self.build()
        except Exception as e:
            self.preview.setPlainText(f"Can't build the job yet: {e}")
            self.submit_btn.setEnabled(False)
            return
        self.submit_btn.setEnabled(bool(self.scene.text().strip()))
        lines = ["# job_info.job"] + [f"{k}={v}" for k, v in job.items()]
        lines += ["", "# plugin_info.job"] + [f"{k}={v}" for k, v in plugin.items()]
        if t == TARGET_LOCAL:
            try:
                cmd = farm.command_line(farm.local_command(job, plugin))
            except Exception as e:
                cmd = f"(no local renderer: {e})"
            lines += ["", "# local command", cmd]
        else:
            lines += ["", "# command", farm.command_line(
                [self.deadline or "deadlinecommand", "<job_info.job>", "<plugin_info.job>"])]
        self.preview.setPlainText("\n".join(lines))

    def _pick_scene(self):
        p, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Scene to render", os.path.dirname(self.scene.text()))
        if p:
            self.scene.setText(os.path.normpath(p))
            self._fill_node_choices()

    def _pick_output(self):
        p = QtWidgets.QFileDialog.getExistingDirectory(self, "Render output folder", self.output.text())
        if p:
            self.output.setText(os.path.normpath(p))

    # ---- submit ----
    def _submit(self):
        scene = self.scene.text().strip()
        if not os.path.isfile(scene):
            QtWidgets.QMessageBox.warning(self, "Submit to Farm", f"Scene file not found:\n{scene}")
            return
        try:
            job, plugin = self.build()
            t = self.target.currentText()
            if t == TARGET_LOCAL:
                q = farm.LocalQueue(self.project.get("path", ""))
                self.result = q.submit(job, plugin)
                q.start()
                msg = f"Queued on this machine: {job['Name']}\nLog: {self.result.get('log')}"
            else:
                res = farm.submit(job, plugin, dry_run=(t == TARGET_DRY) or not self.deadline)
                self.result = res
                if not res["ok"]:
                    QtWidgets.QMessageBox.warning(self, "Submit to Farm",
                                                  "Deadline refused the job:\n\n" + res["output"][-1500:])
                    return
                if res["dry_run"]:
                    msg = ("Dry run - nothing was sent. Job files:\n" + res["job_file"] + "\n" +
                           res["plugin_file"] + "\n\nCommand:\n" + res["command_line"])
                else:
                    msg = f"Submitted to Deadline as job {res['job_id']}."
        except Exception as e:
            QtWidgets.QMessageBox.warning(self, "Submit to Farm", f"Submit failed:\n{e}")
            return
        QtWidgets.QMessageBox.information(self, "Submit to Farm", msg +
                                          "\n\nFinished frames come back to Review as a new version.")
        self.accept()


class FarmJobsWidget(QtWidgets.QWidget):
    """The project's farm jobs (farm_jobs.json). Refresh polls Deadline / the local queue and
    puts finished renders into Review (once per job)."""

    COLS = ["Job", "Target", "Frames", "Status", "Review", "Submitted by", "Time"]

    def __init__(self, project_path, parent=None):
        super().__init__(parent)
        self.project_path = os.path.normpath(project_path)
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        top = QtWidgets.QHBoxLayout()
        top.addWidget(_label("FARM JOBS", "section"))
        top.addStretch(1)
        self.info = _label("", "muted")
        top.addWidget(self.info)
        self.open_btn = _button("Open Output", "quiet")
        self.open_btn.clicked.connect(self._open_output)
        self.local_btn = _button("Start Local Queue", "quiet")
        self.local_btn.clicked.connect(self._start_local)
        self.refresh_btn = _button("Refresh", "secondary")
        self.refresh_btn.clicked.connect(self.refresh)
        for b in (self.open_btn, self.local_btn, self.refresh_btn):
            top.addWidget(b)
        lay.addLayout(top)
        self.tree = QtWidgets.QTreeWidget()
        self.tree.setHeaderLabels(self.COLS)
        self.tree.setRootIsDecorated(False)
        self.tree.setAlternatingRowColors(True)
        self.tree.header().setStretchLastSection(False)
        self.tree.header().setSectionResizeMode(0, QtWidgets.QHeaderView.Stretch)
        self.tree.itemDoubleClicked.connect(lambda *_: self._open_output())
        lay.addWidget(self.tree, 1)
        self.populate(farm.load_jobs(self.project_path))

    def refresh(self):
        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
        try:
            jobs = farm.poll_jobs(self.project_path)
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()
        self.populate(jobs)

    def populate(self, jobs):
        self.tree.clear()
        for j in jobs:
            rev = reviews.vlabel(j["review_rev"]) if j.get("review_rev") else ""
            target = "Deadline" + (" (dry run)" if j.get("dry_run") else "") if j.get("target") == "deadline" \
                else "Local" + (" (dry run)" if j.get("dry_run") else "")
            row = [j.get("name", ""), target, j.get("frames", ""), j.get("status", ""), rev,
                   j.get("submitted_by", ""), (j.get("time", "") or "").replace("T", " ")[:16]]
            it = QtWidgets.QTreeWidgetItem(row)
            it.setData(0, QtCore.Qt.UserRole, j)
            tip = "\n".join(x for x in (j.get("job_id") and f"Deadline job {j['job_id']}",
                                        j.get("command"), j.get("message")) if x)
            for c in range(len(row)):
                it.setToolTip(c, tip)
            col = _STATUS_COLORS.get(j.get("status"))
            if col:
                it.setForeground(3, QtGui.QBrush(_theme.qc(col) if _theme else QtGui.QColor(col)))
            self.tree.addTopLevelItem(it)
        for c in range(1, len(self.COLS)):
            self.tree.resizeColumnToContents(c)
        queued = sum(1 for j in jobs if j.get("target") == "local" and j.get("status") == "queued")
        self.local_btn.setVisible(queued > 0)
        self.info.setText(f"{len(jobs)} job(s)" + (f", {queued} waiting locally" if queued else ""))

    def _current(self):
        it = self.tree.currentItem()
        return it.data(0, QtCore.Qt.UserRole) if it else None

    def _open_output(self):
        j = self._current()
        d = (j or {}).get("output_dir")
        if d and os.path.isdir(d):
            QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(d))

    def _start_local(self):
        farm.LocalQueue(self.project_path).start()
        self.info.setText("Local queue started")


def open_jobs_window(project_path, parent=None):
    """A non-modal window with FarmJobsWidget (for a menu entry / sidebar button)."""
    dlg = QtWidgets.QDialog(parent)
    dlg.setWindowTitle("Farm Jobs")
    dlg.resize(980, 460)
    lay = QtWidgets.QVBoxLayout(dlg)
    lay.setContentsMargins(16, 16, 16, 16)
    lay.addWidget(FarmJobsWidget(project_path, dlg))
    dlg.show()
    return dlg
