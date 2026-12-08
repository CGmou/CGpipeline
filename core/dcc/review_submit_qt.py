"""'Submit for Review' dialog shared by the Maya and Houdini panels (both PySide).

Lists the task's renders newest-first (core.reviews.preview_candidates) so the artist
just picks one instead of digging through folders; can also make a playblast right now
(DCC-specific callback) or browse to any file. Submitting adds a numbered revision to the
task's review history and, by default, sets the task to Waiting For Approval — the
supervisor then gets the notification and the player opens straight on this revision.

Import it with the repo ROOT on sys.path (`from core.dcc import review_submit_qt`), never
by putting core/dcc itself on sys.path: core/dcc/maya would shadow Autodesk's `maya`.
"""

import os
import traceback
from datetime import datetime

try:
    from hutil.Qt import QtCore, QtGui, QtWidgets      # Houdini's shim
except Exception:
    try:
        from PySide6 import QtCore, QtGui, QtWidgets
    except Exception:
        from PySide2 import QtCore, QtGui, QtWidgets

try:   # relative: works as core.dcc.* (hub, Maya, Houdini) and muffin_core.dcc.* (Nuke)
    from .. import reviews, review
except ImportError:
    from core import reviews, review

_QT_STILL = (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".tga", ".bmp")


def _when(ts):
    try:
        return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")
    except Exception:
        return ""


class SubmitReviewDialog(QtWidgets.QDialog):
    def __init__(self, project_path, task_id, playblast_fn=None, parent=None,
                 note="", source="", default_status=reviews.STATUS_WFA):
        super().__init__(parent)
        self.project_path = os.path.normpath(project_path)
        self.task_id = task_id
        self.task = reviews.load_task(self.project_path, task_id) or {}
        self.playblast_fn = playblast_fn
        self.source = source
        self.reserved_rev = None       # set when a playblast was written into r###
        self.kinds = {}                # item path -> "render" | "playblast" | "file"
        self.result_entry = None

        rev = reviews.next_rev(self.project_path, task_id)
        self.setWindowTitle(f"Submit for Review — {self.task.get('name', '?')} · "
                            f"{self.task.get('type', '?')}  ({reviews.vlabel(rev)})")
        self.setMinimumSize(720, 520)

        lay = QtWidgets.QVBoxLayout(self)
        lay.addWidget(QtWidgets.QLabel(
            "1. Pick what to review (newest first, Ctrl+click for several) — or make a playblast / "
            "browse to a file.\n2. Write a note.   3. Press SUBMIT FOR REVIEW — nothing is sent before that."))

        body = QtWidgets.QHBoxLayout()
        self.list = QtWidgets.QListWidget()
        self.list.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        self.list.itemSelectionChanged.connect(self._on_select)
        body.addWidget(self.list, 3)
        self.preview = QtWidgets.QLabel("No preview")
        self.preview.setAlignment(QtCore.Qt.AlignCenter)
        self.preview.setMinimumSize(260, 160)
        self.preview.setStyleSheet("background: #17191D; color: #8A909B; border: 1px solid #23262C; border-radius: 10px;")
        self.preview.setWordWrap(True)
        body.addWidget(self.preview, 2)
        lay.addLayout(body, 1)

        row = QtWidgets.QHBoxLayout()
        if playblast_fn is not None:
            pb = QtWidgets.QPushButton("Playblast Now")
            pb.setToolTip("Playblast the timeline range into this revision's review folder")
            pb.clicked.connect(self._playblast)
            row.addWidget(pb)
        br = QtWidgets.QPushButton("Browse…")
        br.clicked.connect(self._browse)
        row.addWidget(br)
        rf = QtWidgets.QPushButton("Refresh")
        rf.clicked.connect(self._fill)
        row.addWidget(rf)
        row.addStretch()
        lay.addLayout(row)

        lay.addWidget(QtWidgets.QLabel("Note for the supervisor:"))
        self.note = QtWidgets.QPlainTextEdit(note)
        self.note.setMaximumHeight(80)
        lay.addWidget(self.note)

        self.status_chk = QtWidgets.QCheckBox(f"Set status to {reviews.STATUS_WFA}")
        self.status_chk.setChecked(bool(default_status))
        lay.addWidget(self.status_chk)

        btns = QtWidgets.QHBoxLayout()
        btns.addStretch()
        cancel = QtWidgets.QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        self.ok = QtWidgets.QPushButton("SUBMIT FOR REVIEW")
        self.ok.setProperty("variant", "primary")
        self.ok.clicked.connect(self._submit)
        btns.addWidget(cancel)
        btns.addWidget(self.ok)
        lay.addLayout(btns)

        self._fill()

    # ------------------------------------------------------------------ list
    def _add_row(self, item, kind, select=False):
        root = review.entity_root(self.project_path, self.task)
        name, _, where = review.label(item, root).partition("   —   ")
        tag = "playblast   ·  " if kind == "playblast" else ""
        lw = QtWidgets.QListWidgetItem(f"{name}\n    {tag}{where}   ·  {_when(item.get('newest', 0))}")
        lw.setData(QtCore.Qt.UserRole, item)
        lw.setToolTip(item["path"])
        self.kinds[item["path"]] = kind
        self.list.addItem(lw)
        if select:
            self.list.clearSelection()
            lw.setSelected(True)
            self.list.scrollToItem(lw)
        return lw

    def _fill(self):
        keep = [it.data(QtCore.Qt.UserRole) for it in self._all() if self.kinds.get(
            it.data(QtCore.Qt.UserRole)["path"]) in ("playblast", "file")]
        self.list.clear()
        for it in keep:
            self._add_row(it, self.kinds[it["path"]])
        for it in reviews.preview_candidates(self.project_path, self.task):
            self._add_row(it, "render")
        if self.list.count() and not self.list.selectedItems():
            self.list.item(0).setSelected(True)
        if not self.list.count():
            self.preview.setText("No renders found for this task yet.\nUse Playblast Now or Browse….")

    def _all(self):
        return [self.list.item(i) for i in range(self.list.count())]

    def _on_select(self):
        sel = self.list.selectedItems()
        if not sel:
            self.preview.setText("No preview")
            return
        it = sel[0].data(QtCore.Qt.UserRole)
        if os.path.splitext(it["path"])[1].lower() in _QT_STILL:
            pm = QtGui.QPixmap(it["path"])
            if not pm.isNull():
                self.preview.setPixmap(pm.scaled(self.preview.size(), QtCore.Qt.KeepAspectRatio,
                                                 QtCore.Qt.SmoothTransformation))
                return
        info = os.path.basename(it["path"])
        if it["kind"] == "sequence":
            info += f"\n{it['count']} frames  ({it['first']}-{it['last']})"
        self.preview.setText(info)

    # ------------------------------------------------------------------ sources
    def _playblast(self):
        if self.reserved_rev is None:
            self.reserved_rev = reviews.next_rev(self.project_path, self.task_id)
        out_dir = reviews.review_dir(self.project_path, self.task, self.reserved_rev)
        os.makedirs(out_dir, exist_ok=True)
        try:
            paths = self.playblast_fn(out_dir)
        except Exception as e:
            traceback.print_exc()
            QtWidgets.QMessageBox.warning(self, "Playblast", f"Playblast failed:\n{e}")
            return
        items = review.items_from_paths(paths or [], group=True)   # playblast frames = one sequence
        if not items:
            QtWidgets.QMessageBox.warning(self, "Playblast", "The playblast produced no files.")
            return
        for i, it in enumerate(items):
            self._add_row(it, "playblast", select=(i == 0))

    def _browse(self):
        files, _ = QtWidgets.QFileDialog.getOpenFileNames(
            self, "Pick media to submit", review.entity_root(self.project_path, self.task),
            "Media (*.exr *.png *.jpg *.jpeg *.tif *.tiff *.dpx *.tga *.mov *.mp4 *.mkv *.avi);;All files (*)")
        items = review.items_from_paths(files)
        for i, it in enumerate(items):
            self._add_row(it, "file", select=(i == 0))

    # ------------------------------------------------------------------ submit
    def _submit(self):
        chosen = [it.data(QtCore.Qt.UserRole) for it in self.list.selectedItems()]
        if not chosen:
            QtWidgets.QMessageBox.information(self, "Submit for Review", "Select at least one item.")
            return
        if not self.note.toPlainText().strip():
            ans = QtWidgets.QMessageBox.question(
                self, "Submit for Review", "Submit without a note for the supervisor?",
                QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No, QtWidgets.QMessageBox.No)
            if ans != QtWidgets.QMessageBox.Yes:
                self.note.setFocus()
                return
        kinds = {self.kinds.get(c["path"], "file") for c in chosen}
        kind = "playblast" if kinds == {"playblast"} else ("render" if kinds == {"render"} else "mixed")
        try:
            self.result_entry = reviews.submit(
                self.project_path, self.task_id, chosen, kind=kind,
                note=self.note.toPlainText(), source=self.source,
                set_status=reviews.STATUS_WFA if self.status_chk.isChecked() else None,
                rev=self.reserved_rev)
        except Exception as e:
            traceback.print_exc()
            QtWidgets.QMessageBox.warning(self, "Submit for Review", f"Could not submit:\n{e}")
            return
        QtWidgets.QMessageBox.information(
            self, "Submit for Review",
            f"Submitted {reviews.vlabel(self.result_entry['rev'])} ({len(chosen)} item(s))."
            + ("\nStatus → Waiting For Approval." if self.status_chk.isChecked() else ""))
        self.accept()


def open_submit_dialog(project_path, task_id, playblast_fn=None, parent=None, note="",
                       source="", default_status=reviews.STATUS_WFA):
    """Modal. Returns the new revision entry, or None if cancelled."""
    dlg = SubmitReviewDialog(project_path, task_id, playblast_fn, parent, note, source, default_status)
    dlg.exec() if hasattr(dlg, "exec") else dlg.exec_()
    return dlg.result_entry
