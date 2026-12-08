"""Client delivery dialog: pick tasks, a preset and a naming template, deliver.

    from ui.delivery_dialog import DeliveryDialog
    DeliveryDialog(project_path, user, parent).exec()

The work itself is core/delivery.py (plan_delivery / run_delivery); this only collects
the choices, shows which version each task will send, and runs the delivery in a
QThread with a progress bar and Cancel.
"""

import os
import threading
from datetime import datetime

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QGridLayout, QLineEdit, QComboBox, QCheckBox,
    QTreeWidget, QTreeWidgetItem, QHeaderView, QProgressBar, QFileDialog, QMessageBox,
    QTextBrowser,
)

from core import delivery
from core.registry import TaskRegistry
from ui import theme

COL_NAME, COL_TASK, COL_STATUS, COL_VERSION, COL_ARTIST = range(5)


class _DeliveryThread(QThread):
    progress = Signal(int, int, str)
    done = Signal(dict)

    def __init__(self, jobs, parent=None):
        super().__init__(parent)
        self.jobs = jobs
        self.cancel = threading.Event()

    def run(self):
        try:
            res = delivery.run_delivery(self.jobs, lambda d, t, m: self.progress.emit(d, t, m), self.cancel)
        except Exception as e:   # surface, never crash the hub
            res = {"error": str(e), "delivered": 0, "failed": len(self.jobs), "skipped": 0,
                   "cancelled": False, "files": 0, "jobs": [], "manifest_csv": "", "manifest_json": ""}
        self.done.emit(res)


class DeliveryDialog(QDialog):
    """Deliver approved (or latest) versions of a project's tasks with a preset."""

    def __init__(self, project_path, user="", parent=None):
        super().__init__(parent)
        self.project_path = os.path.normpath(project_path)
        self.user = user or ""
        self.info = delivery.project_info(self.project_path)
        self.presets = delivery.load_presets(self.project_path)
        self.tasks = list(TaskRegistry(self.project_path).tasks)
        self._thread = None
        self._rev_cache = {}
        self.setWindowTitle(f"Client delivery  ·  {self.info['name']}")
        self.resize(940, 680)
        self._build()
        self._on_preset()
        self._fill_tasks()

    # ---- layout --------------------------------------------------------------------
    def _build(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(10)
        lay.addWidget(theme.label("Client delivery", "title"))
        lay.addWidget(theme.label(
            "Tick the tasks to send. Each sends its approved version (the last one submitted "
            "before it was set to Done) or the latest, renamed with the template below.", "muted"))

        # filters
        row = QHBoxLayout()
        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("Filter shots / tasks / artists…")
        self.filter_edit.textChanged.connect(self._apply_filter)
        row.addWidget(self.filter_edit, 1)
        self.done_only = QCheckBox("Only Done tasks")
        self.done_only.setChecked(True)
        self.done_only.toggled.connect(self._apply_filter)
        row.addWidget(self.done_only)
        self.version_combo = QComboBox()
        self.version_combo.addItem("Approved version", "approved")
        self.version_combo.addItem("Latest version", "latest")
        self.version_combo.currentIndexChanged.connect(self._refresh_versions)
        row.addWidget(self.version_combo)
        all_btn = theme.button("Tick shown", "quiet")
        all_btn.clicked.connect(lambda: self._tick_shown(True))
        none_btn = theme.button("Untick all", "quiet")
        none_btn.clicked.connect(lambda: self._tick_all(False))
        row.addWidget(all_btn)
        row.addWidget(none_btn)
        lay.addLayout(row)

        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Shot / Asset", "Task", "Status", "Version to send", "Artist"])
        self.tree.setRootIsDecorated(False)
        self.tree.setUniformRowHeights(True)
        self.tree.setSortingEnabled(True)
        hdr = self.tree.header()
        hdr.setSectionResizeMode(COL_NAME, QHeaderView.Stretch)
        for c in (COL_TASK, COL_STATUS, COL_VERSION, COL_ARTIST):
            hdr.setSectionResizeMode(c, QHeaderView.ResizeToContents)
        self.tree.itemChanged.connect(lambda *_: self._update_count())
        lay.addWidget(self.tree, 1)

        # preset + naming + output
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(8)
        grid.addWidget(theme.label("PRESET", "section"), 0, 0)
        self.preset_combo = QComboBox()
        for p in self.presets:
            self.preset_combo.addItem(p["name"])
        self.preset_combo.currentIndexChanged.connect(self._on_preset)
        grid.addWidget(self.preset_combo, 0, 1)
        self.preset_desc = theme.label("", "muted")
        grid.addWidget(self.preset_desc, 0, 2, 1, 2)

        grid.addWidget(theme.label("NAMING", "section"), 1, 0)
        self.template_edit = QLineEdit()
        self.template_edit.setFont(theme.mono_font(12))
        self.template_edit.textChanged.connect(self._update_example)
        grid.addWidget(self.template_edit, 1, 1, 1, 2)
        save_tpl = theme.button("Save to preset", "quiet")
        save_tpl.setToolTip("Store this template in the project's delivery_presets.json")
        save_tpl.clicked.connect(self._save_template)
        grid.addWidget(save_tpl, 1, 3)
        grid.addWidget(theme.label("", None), 2, 0)
        self.example = theme.label("", "mono")
        self.example.setTextInteractionFlags(Qt.TextSelectableByMouse)
        grid.addWidget(self.example, 2, 1, 1, 3)
        tokens = theme.label("Tokens: " + "  ".join("{%s}" % t for t in delivery.TOKENS)
                             + "   ·   use / for sub-folders", "muted")
        grid.addWidget(tokens, 3, 1, 1, 3)

        grid.addWidget(theme.label("OUTPUT", "section"), 4, 0)
        self.out_edit = QLineEdit(os.path.join(self.project_path, "Delivery",
                                               datetime.now().strftime("%Y%m%d")))
        grid.addWidget(self.out_edit, 4, 1, 1, 2)
        browse = theme.button("Browse…", "secondary")
        browse.clicked.connect(self._browse)
        grid.addWidget(browse, 4, 3)
        grid.setColumnStretch(1, 1)
        lay.addLayout(grid)

        # progress + buttons
        self.progress = QProgressBar()
        self.progress.setVisible(False)
        lay.addWidget(self.progress)
        self.status = theme.label("", "muted")
        lay.addWidget(self.status)

        btns = QHBoxLayout()
        self.count_lbl = theme.label("", "muted")
        btns.addWidget(self.count_lbl)
        btns.addStretch(1)
        self.close_btn = theme.button("Close", "quiet")
        self.close_btn.clicked.connect(self.reject)
        self.cancel_btn = theme.button("Cancel delivery", "danger")
        self.cancel_btn.setVisible(False)
        self.cancel_btn.clicked.connect(self._cancel)
        self.deliver_btn = theme.button("Deliver", "primary")
        self.deliver_btn.clicked.connect(self._deliver)
        btns.addWidget(self.close_btn)
        btns.addWidget(self.cancel_btn)
        btns.addWidget(self.deliver_btn)
        lay.addLayout(btns)

    # ---- tasks ---------------------------------------------------------------------
    def _version_text(self, task):
        mode = self.version_combo.currentData()
        key = (task["id"], mode)
        if key not in self._rev_cache:
            try:
                entry, approved, note = delivery.pick_revision(self.project_path, task, mode)
            except Exception as e:
                entry, approved, note = None, False, str(e)
            if not entry:
                self._rev_cache[key] = ("—  " + (note or "no version"), False, "")
            else:
                txt = f"v{int(entry.get('rev', 0)):03d}"
                if approved:
                    txt += "  ✓ approved"
                elif note:
                    txt += "  ·  " + note
                self._rev_cache[key] = (txt, True, entry.get("author", ""))
        return self._rev_cache[key]

    def _fill_tasks(self):
        self.tree.blockSignals(True)
        self.tree.setSortingEnabled(False)
        self.tree.clear()
        for t in sorted(self.tasks, key=lambda t: (t.get("category", ""), t.get("name", ""), t.get("type", ""))):
            txt, has, author = self._version_text(t)
            it = QTreeWidgetItem([t.get("name", ""), t.get("type", ""), t.get("status", ""), txt,
                                  author or t.get("assigned_to", "")])
            it.setData(COL_NAME, Qt.UserRole, t["id"])
            flags = it.flags() | Qt.ItemIsUserCheckable
            if not has:
                flags &= ~Qt.ItemIsEnabled
            it.setFlags(flags)
            it.setCheckState(COL_NAME, Qt.Unchecked)
            it.setToolTip(COL_VERSION, txt)
            self.tree.addTopLevelItem(it)
        self.tree.setSortingEnabled(True)
        self.tree.sortByColumn(COL_NAME, Qt.AscendingOrder)
        self.tree.blockSignals(False)
        self._apply_filter()

    def _refresh_versions(self):
        by_id = {t["id"]: t for t in self.tasks}
        self.tree.blockSignals(True)
        for i in range(self.tree.topLevelItemCount()):
            it = self.tree.topLevelItem(i)
            t = by_id.get(it.data(COL_NAME, Qt.UserRole))
            if not t:
                continue
            txt, has, author = self._version_text(t)
            it.setText(COL_VERSION, txt)
            it.setToolTip(COL_VERSION, txt)
            if author:
                it.setText(COL_ARTIST, author)
            fl = it.flags()
            it.setFlags(fl | Qt.ItemIsEnabled if has else fl & ~Qt.ItemIsEnabled)
            if not has:
                it.setCheckState(COL_NAME, Qt.Unchecked)
        self.tree.blockSignals(False)
        self._update_count()

    def _apply_filter(self):
        needle = self.filter_edit.text().strip().lower()
        done_only = self.done_only.isChecked()
        for i in range(self.tree.topLevelItemCount()):
            it = self.tree.topLevelItem(i)
            hay = " ".join(it.text(c) for c in range(5)).lower()
            hide = (needle and needle not in hay) or (done_only and it.text(COL_STATUS) != "Done")
            it.setHidden(bool(hide))
        self._update_count()

    def _tick_shown(self, on):
        for i in range(self.tree.topLevelItemCount()):
            it = self.tree.topLevelItem(i)
            if not it.isHidden() and it.flags() & Qt.ItemIsEnabled:
                it.setCheckState(COL_NAME, Qt.Checked if on else Qt.Unchecked)

    def _tick_all(self, on):
        for i in range(self.tree.topLevelItemCount()):
            self.tree.topLevelItem(i).setCheckState(COL_NAME, Qt.Checked if on else Qt.Unchecked)

    def checked_ids(self):
        out = []
        for i in range(self.tree.topLevelItemCount()):
            it = self.tree.topLevelItem(i)
            if not it.isHidden() and it.checkState(COL_NAME) == Qt.Checked:
                out.append(it.data(COL_NAME, Qt.UserRole))
        return out

    def _update_count(self):
        n = len(self.checked_ids())
        self.count_lbl.setText(f"{n} task{'s' if n != 1 else ''} selected")
        self.deliver_btn.setEnabled(n > 0 and self._thread is None)

    # ---- preset / naming ---------------------------------------------------------
    def preset(self):
        i = self.preset_combo.currentIndex()
        return dict(self.presets[i]) if 0 <= i < len(self.presets) else dict(delivery.DEFAULT_PRESETS[0])

    def _on_preset(self):
        p = self.preset()
        bits = [("one movie per task" if p.get("kind") == "movie" else "frame sequence") + f" · .{p['format']}"]
        if p.get("colour") == "linear_to_srgb":
            bits.append("linear EXR → sRGB")
        if p.get("burnins"):
            bits.append("burn-ins")
        self.preset_desc.setText("   ·   ".join(bits))
        self.template_edit.setText(p.get("template", ""))
        self._update_example()

    def _update_example(self):
        try:
            ex = delivery.example_name(self.template_edit.text(), self.preset(), self.info["name"])
        except Exception as e:
            ex = f"(invalid template: {e})"
        self.example.setText("e.g.  " + ex)

    def _save_template(self):
        p = self.preset()
        p["template"] = self.template_edit.text().strip() or p.get("template", "")
        try:
            delivery.save_preset(self.project_path, p)
        except OSError as e:
            QMessageBox.warning(self, "Delivery", f"Couldn't save the preset:\n{e}")
            return
        self.presets[self.preset_combo.currentIndex()] = p
        self.status.setText(f"Saved the naming template to preset '{p['name']}'.")

    def _browse(self):
        d = QFileDialog.getExistingDirectory(self, "Delivery folder", self.out_edit.text() or self.project_path)
        if d:
            self.out_edit.setText(os.path.normpath(d))

    # ---- run ----------------------------------------------------------------------
    def _deliver(self):
        ids = self.checked_ids()
        out_dir = self.out_edit.text().strip()
        if not ids or not out_dir:
            return
        preset = self.preset()
        template = self.template_edit.text().strip() or preset.get("template")
        try:
            jobs = delivery.plan_delivery(self.project_path, ids, preset, out_dir,
                                          self.version_combo.currentData(), template)
        except Exception as e:
            QMessageBox.warning(self, "Delivery", f"Couldn't plan the delivery:\n{e}")
            return
        warn = [f"{j['shot']} {j['task']}: {w}" for j in jobs for w in j["warnings"]]
        skip = [f"{j['shot']} {j['task']}: {j['skip']}" for j in jobs if j["skip"]]
        if warn or skip:
            msg = "\n".join((["Skipped:"] + skip if skip else []) + (["", "Warnings:"] + warn if warn else []))
            if QMessageBox.question(self, "Delivery", msg.strip() + "\n\nDeliver anyway?") != QMessageBox.Yes:
                return
        self._jobs = jobs
        self._thread = _DeliveryThread(jobs, self)
        self._thread.progress.connect(self._on_progress)
        self._thread.done.connect(self._on_done)
        self._set_running(True)
        self._thread.start()

    def _set_running(self, on):
        self.progress.setVisible(True)
        if on:
            self.progress.setValue(0)
        self.cancel_btn.setVisible(on)
        self.cancel_btn.setEnabled(on)
        self.deliver_btn.setEnabled(not on)
        self.close_btn.setEnabled(not on)
        for w in (self.tree, self.preset_combo, self.template_edit, self.out_edit, self.version_combo):
            w.setEnabled(not on)

    def _on_progress(self, done, total, msg):
        self.progress.setMaximum(max(1, total))
        self.progress.setValue(done)
        self.status.setText(msg)

    def _cancel(self):
        if self._thread:
            self._thread.cancel.set()
            self.cancel_btn.setEnabled(False)
            self.status.setText("Cancelling…")

    def _on_done(self, res):
        self._thread.wait()
        self._thread = None
        self._set_running(False)
        self._update_count()
        self.last_result = res
        self.status.setText(("Cancelled. " if res.get("cancelled") else "") +
                            f"{res.get('delivered', 0)} delivered, {res.get('failed', 0)} failed, "
                            f"{res.get('skipped', 0)} skipped · {res.get('files', 0)} files")
        self._show_summary(res)

    def _show_summary(self, res):
        dlg = QDialog(self)
        dlg.setWindowTitle("Delivery summary")
        dlg.resize(640, 420)
        v = QVBoxLayout(dlg)
        title = "Delivery cancelled" if res.get("cancelled") else "Delivery finished"
        v.addWidget(theme.label(title, "title"))
        v.addWidget(theme.label(f"{res.get('delivered', 0)} delivered · {res.get('failed', 0)} failed · "
                                f"{res.get('skipped', 0)} skipped · {res.get('files', 0)} files", "muted"))
        body = QTextBrowser()
        rows = []
        if res.get("error"):
            rows.append(f"<p><b>Error:</b> {res['error']}</p>")
        for j in res.get("jobs", []):
            line = f"<b>{j['shot']}</b> {j['task']} {j['version']} — {j['status']}"
            if j.get("error"):
                line += f": {j['error'][:300]}"
            for w in j.get("warnings", []):
                line += f"<br>&nbsp;&nbsp;⚠ {w}"
            rows.append(f"<p>{line}</p>")
        if res.get("manifest_csv"):
            rows.append(f"<p>Manifest:<br>{res['manifest_csv']}<br>{res['manifest_json']}</p>")
        body.setHtml("".join(rows))
        v.addWidget(body, 1)
        h = QHBoxLayout()
        h.addStretch(1)
        out = self.out_edit.text().strip()
        if os.name == "nt" and os.path.isdir(out):
            open_btn = theme.button("Open folder", "secondary")
            open_btn.clicked.connect(lambda: os.startfile(out))
            h.addWidget(open_btn)
        ok = theme.button("Done", "primary")
        ok.clicked.connect(dlg.accept)
        h.addWidget(ok)
        v.addLayout(h)
        dlg.exec()

    def reject(self):
        if self._thread is not None:   # don't close mid-delivery
            self._cancel()
            return
        super().reject()
