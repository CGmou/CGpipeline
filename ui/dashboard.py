from PySide6.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout, QScrollArea, QGridLayout, QLabel, QPushButton, QFrame
from PySide6.QtCore import Qt, Signal
from .task_card import TaskCard, CARD_W
from core.constants import DEFAULT_STATUS
from ui import theme


class Dashboard(QWidget):
    """My Tasks (design canvas: My Tasks): header, a "waiting for your review" strip for
    reviewers, All / Assets / Shots chips and task cards that reflow to the width."""
    modify_requested = Signal(str)
    start_work_requested = Signal(dict)
    continue_work_requested = Signal(dict)
    status_change_requested = Signal(dict, str)   # task, new status (from a card's Status menu)
    assign_requested = Signal(list, str)          # task ids, username (from a card's Assign to menu)
    review_queue_requested = Signal()
    current_role = ""

    def __init__(self, registry):
        super().__init__()
        self.registry = registry
        self.show_thumbs = True
        self.filter = "All"
        self._is_admin = False
        self._cards = {"Assets": [], "Shots": []}
        self.setup_ui()

    def setup_ui(self):
        from ui.shell import icon
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(36, 28, 36, 20)
        main_layout.setSpacing(18)

        header = QHBoxLayout()
        header.setSpacing(10)
        titles = QVBoxLayout()
        titles.setSpacing(4)
        self.meta_label = theme.label("", "subtitle")
        self.meta_label.setStyleSheet("font-size: 12px;")
        titles.addWidget(self.meta_label)
        titles.addWidget(theme.label("My Tasks", "title"))
        header.addLayout(titles, 1)
        self.refresh_btn = theme.button("", "quiet")
        self.refresh_btn.setIcon(icon("refresh", theme.TEXT2, 15))
        self.refresh_btn.setToolTip("Refresh")
        self.refresh_btn.setFixedWidth(40)
        self.refresh_btn.clicked.connect(lambda: self.refresh(is_admin=self._is_admin))
        header.addWidget(self.refresh_btn)
        self.add_btn = theme.button("  New task", "primary")
        self.add_btn.setIcon(icon("plus", theme.AMBER_INK, 14, 2.5))
        header.addWidget(self.add_btn)
        main_layout.addLayout(header)

        # waiting for your review (reviewers)
        self.strip = QFrame()
        self.strip.setObjectName("ReviewStrip")
        sl = QHBoxLayout(self.strip)
        sl.setContentsMargins(16, 10, 12, 10)
        sl.setSpacing(12)
        dot = QLabel()
        dot.setFixedSize(8, 8)
        dot.setStyleSheet(f"background: {theme.BLUE}; border-radius: 4px;")
        sl.addWidget(dot)
        self.strip_label = QLabel("")
        self.strip_label.setStyleSheet("font-weight: 600;")
        sl.addWidget(self.strip_label)
        self.strip_items = QHBoxLayout()
        self.strip_items.setSpacing(8)
        sl.addLayout(self.strip_items)
        sl.addStretch()
        open_q = theme.button("Open Review", "review")
        open_q.clicked.connect(self.review_queue_requested.emit)
        sl.addWidget(open_q)
        main_layout.addWidget(self.strip)

        chips = QHBoxLayout()
        chips.setSpacing(8)
        self.chips = {}
        for key in ("All", "Assets", "Shots"):
            c = theme.button(key, "chip")
            c.setChecked(key == "All")
            c.clicked.connect(lambda _=False, k=key: self._set_filter(k))
            self.chips[key] = c
            chips.addWidget(c)
        chips.addStretch()
        main_layout.addLayout(chips)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        container = QWidget()
        self.sections_layout = QVBoxLayout(container)
        self.sections_layout.setContentsMargins(0, 0, 0, 0)
        self.sections_layout.setSpacing(26)
        self.grids = {}
        for key, attr in (("Assets", "assets_section"), ("Shots", "shots_section")):
            sec = QWidget()
            lay = QVBoxLayout(sec)
            lay.setContentsMargins(0, 0, 0, 0)
            lay.setSpacing(12)
            lay.addWidget(theme.label(key.upper(), "section"))
            grid = QGridLayout()
            grid.setHorizontalSpacing(18)
            grid.setVerticalSpacing(18)
            grid.setAlignment(Qt.AlignTop | Qt.AlignLeft)
            lay.addLayout(grid)
            self.grids[key] = grid
            setattr(self, attr, sec)
            self.sections_layout.addWidget(sec)
        self.assets_grid, self.shots_grid = self.grids["Assets"], self.grids["Shots"]
        self.empty_label = theme.label("No tasks here yet.", "muted")
        self.empty_label.setStyleSheet("font-size: 14px;")
        self.sections_layout.addWidget(self.empty_label)
        self.sections_layout.addStretch()
        scroll.setWidget(container)
        self.scroll = scroll
        main_layout.addWidget(scroll)

    # ------------------------------------------------------------------ layout
    def _columns(self):
        w = self.width() - 72 - 14          # page margins + scrollbar
        return max(1, (w + 18) // (CARD_W + 18))

    def showEvent(self, e):
        super().showEvent(e)
        from PySide6.QtCore import QTimer
        QTimer.singleShot(0, self._place)   # real width is known once shown

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if getattr(self, "_cols", 0) != self._columns():
            self._place()

    def _place(self):
        self._cols = self._columns()
        for key, grid in self.grids.items():
            for i, card in enumerate(self._cards[key]):
                grid.addWidget(card, i // self._cols, i % self._cols, Qt.AlignTop)

    def _set_filter(self, key):
        self.filter = key
        for k, c in self.chips.items():
            c.setChecked(k == key)
        self._apply_visibility()

    def _apply_visibility(self):
        a, s = len(self._cards["Assets"]), len(self._cards["Shots"])
        show_a = self.filter in ("All", "Assets") and (self._is_admin or a > 0)
        show_s = self.filter in ("All", "Shots") and (self._is_admin or s > 0)
        # Artists only see the sections they have work in; managers always see both.
        self.assets_section.setVisible(show_a)
        self.shots_section.setVisible(show_s)
        self.empty_label.setVisible((show_a and a == 0 or not show_a) and (show_s and s == 0 or not show_s))

    # ------------------------------------------------------------------ data
    def refresh(self, is_admin=False, show_thumbs=None):
        from ui.review_player import SESSION
        from core.constants import can_review
        if show_thumbs is not None:
            self.show_thumbs = show_thumbs
        self._is_admin = is_admin
        self.registry.load()   # reload tasks from disk

        for grid in self.grids.values():
            for i in reversed(range(grid.count())):
                widget = grid.itemAt(i).widget()
                if widget:
                    widget.setParent(None)
        self._cards = {"Assets": [], "Shots": []}

        current_username = self.registry.current_user
        filtered = [t for t in self.registry.tasks if is_admin or t.get("assigned_to") == current_username]
        grouped = {}
        for task in filtered:
            grouped.setdefault(task.get("name", "Unknown"), []).append(task)

        for name, tasks in grouped.items():
            main_task = tasks[0]
            display_data = main_task.copy()
            display_data["combined_tasks"] = [{"type": t["type"], "status": t.get("status", DEFAULT_STATUS)} for t in tasks]
            display_data["all_task_objs"] = tasks
            display_data["current_user"] = current_username
            display_data["current_role"] = self.current_role
            card = TaskCard(display_data, is_admin=is_admin, show_thumbs=self.show_thumbs)
            card.clicked.connect(self.on_task_clicked)
            card.start_work_requested.connect(self.start_work_requested.emit)
            card.continue_work_requested.connect(self.continue_work_requested.emit)
            card.modify_requested.connect(self.modify_requested.emit)
            card.status_change_requested.connect(self.status_change_requested.emit)
            card.people = getattr(self, "people", [])
            card.assign_requested.connect(self.assign_requested.emit)
            self._cards["Assets" if main_task.get("category") == "Assets" else "Shots"].append(card)

        a, s = len(self._cards["Assets"]), len(self._cards["Shots"])
        self.chips["All"].setText(f"All · {a + s}")
        self.chips["Assets"].setText(f"Assets · {a}")
        self.chips["Shots"].setText(f"Shots · {s}")
        self._place()
        self._apply_visibility()

        d = self.registry.data
        self.meta_label.setText(theme.project_crumb(d.get("project_name", ""), d.get("color_management", "")))

        # Waiting for your review (reviewers only): this project's tasks in WFA.
        waiting = [t for t in self.registry.tasks if t.get("status") == "Waiting For Approval"]
        show = can_review(SESSION.get("role") or self.current_role) and bool(waiting)
        self.strip.setVisible(show)
        while self.strip_items.count():
            w = self.strip_items.takeAt(0).widget()
            if w:
                w.deleteLater()
        if show:
            self.strip_label.setText(f"{len(waiting)} waiting for your review")
            from core.utils import get_latest_version
            for t in waiting[:3]:
                chip = QLabel(f"{t['name']} · {t['type']}")
                chip.setStyleSheet(f"background: #1B2438; border: 1px solid {theme.BLUE_SOFT_LINE}; "
                                   f"border-radius: 8px; padding: 4px 10px; font-size: 12px;")
                self.strip_items.addWidget(chip)

    def on_task_clicked(self, task_id):
        pass
