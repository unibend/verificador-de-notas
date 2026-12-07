"""Default Dashboard (Inicio) view displaying course KPI cards, grades, assignment counts, and group links."""

from __future__ import annotations

import time
from typing import Dict, List, Optional

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QFont
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTableWidget,
    QVBoxLayout,
    QWidget,
)

from ...core.models import (
    AppPreferences,
    Course,
    CourseGradeSummary,
    UpcomingEvent,
    build_course_summaries,
    classify_event_bucket,
    format_relative_countdown,
)
from ..sync_coordinator import SyncCoordinator
from ..theme import get_palette
from ..widgets import FlowLayout, SortableTableWidgetItem, configure_interactive_header


class DashboardView(QWidget):
    """Course-centric overview landing tab with card/list toggle, grades, deliverables, and group links."""

    open_course_events = Signal(int)
    open_course_grades = Signal(int)
    open_settings = Signal()

    def __init__(self, coordinator: SyncCoordinator, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.coordinator = coordinator
        self._theme = coordinator.preferences.theme
        self._view_mode = coordinator.preferences.dashboard_view_mode
        self._kpi_cards: List[QFrame] = []
        self._course_cards: List[QFrame] = []
        self._last_kpi_cols: Optional[int] = None
        self._last_grid_cols: Optional[int] = None
        self._build_ui()
        self.refresh()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(12)

        # Top KPI Summary Strip (4 cols wide, 2x2 narrow)
        self.kpi_grid = QGridLayout()
        self.kpi_grid.setSpacing(10)
        self.courses_kpi = self._make_kpi_card("Cursos activos")
        self.avg_kpi = self._make_kpi_card("Promedio acumulado")
        self.pending_kpi = self._make_kpi_card("Entregas pendientes")
        self.next_due_kpi = self._make_kpi_card("Próximo vencimiento")
        root.addLayout(self.kpi_grid)

        # Section header + Card / List view mode toggle
        header_row = QHBoxLayout()
        header_row.setSpacing(10)
        section_lbl = QLabel("Resumen por Curso")
        section_lbl.setObjectName("SectionTitle")
        header_row.addWidget(section_lbl)
        header_row.addStretch()

        self._mode_buttons: Dict[str, QPushButton] = {}
        for mode_key, mode_label in (("cards", "Tarjetas"), ("list", "Lista")):
            btn = QPushButton(mode_label)
            btn.setObjectName("SegmentBtn")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            btn.setProperty("active", mode_key == self._view_mode)
            btn.clicked.connect(lambda _c=False, m=mode_key: self._set_view_mode(m))
            self._mode_buttons[mode_key] = btn
            header_row.addWidget(btn)
        root.addLayout(header_row)

        # Scrollable adaptive Course KPI Grid (Card view)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.grid_host = QWidget()
        self.grid_layout = QGridLayout(self.grid_host)
        self.grid_layout.setContentsMargins(0, 0, 4, 0)
        self.grid_layout.setSpacing(12)
        self.scroll.setWidget(self.grid_host)
        root.addWidget(self.scroll, stretch=1)

        # Sortable & Resizable Course Table (List view)
        self.list_table = QTableWidget(0, 6)
        self.list_table.setHorizontalHeaderLabels(
            ["Curso", "Calificación", "Actividades", "Próxima entrega", "Grupo / Canal", "Acciones"]
        )
        self.list_table.setAlternatingRowColors(True)
        self.list_table.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        self.list_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.list_table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.list_table.setWordWrap(False)
        self.list_table.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.list_table.setSortingEnabled(True)
        self.list_table.verticalHeader().setVisible(False)
        self.list_table.verticalHeader().setDefaultSectionSize(48)

        configure_interactive_header(
            self.list_table.horizontalHeader(),
            [240, 145, 145, 210, 145, 175],
            min_size=75,
            stretch_last=True,
        )
        self.coordinator.layout_manager.register_header("dashboard_list", self.list_table)
        self.list_table.hide()
        root.addWidget(self.list_table, stretch=1)

        # Empty state card
        self.empty_card = QFrame()
        self.empty_card.setObjectName("Card")
        empty_lay = QVBoxLayout(self.empty_card)
        empty_lay.setContentsMargins(28, 28, 28, 28)
        empty_lay.setSpacing(10)

        empty_title = QLabel("Bienvenido a Verificador de Notas UNETI")
        empty_title.setObjectName("SectionTitle")
        empty_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_desc = QLabel(
            "Inicie sesión en Configuración o active el Modo Mock para cargar sus cursos, "
            "calificaciones, entregas pendientes y enlaces de grupo."
        )
        empty_desc.setObjectName("MutedText")
        empty_desc.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_desc.setWordWrap(True)

        empty_actions = QHBoxLayout()
        empty_actions.setSpacing(10)
        empty_actions.addStretch()
        go_cfg_btn = QPushButton("Ir a Configuración")
        go_cfg_btn.setObjectName("PrimaryBtn")
        go_cfg_btn.clicked.connect(self.open_settings.emit)
        empty_actions.addWidget(go_cfg_btn)
        demo_btn = QPushButton("Probar con Datos Mock")
        demo_btn.clicked.connect(self.coordinator.login_mock_demo)
        empty_actions.addWidget(demo_btn)
        empty_actions.addStretch()

        empty_lay.addWidget(empty_title)
        empty_lay.addWidget(empty_desc)
        empty_lay.addLayout(empty_actions)
        self.empty_card.hide()
        root.addWidget(self.empty_card)

        self._relayout_kpis(force=True)

    def _make_kpi_card(self, label_text: str) -> QLabel:
        card = QFrame()
        card.setObjectName("Card")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(14, 10, 14, 10)
        lay.setSpacing(2)
        title = QLabel(label_text)
        title.setObjectName("MutedText")
        val = QLabel("—")
        val.setObjectName("MetricValue")
        val.setProperty("mono", True)
        lay.addWidget(title)
        lay.addWidget(val)
        self._kpi_cards.append(card)
        return val

    def _relayout_kpis(self, force: bool = False) -> None:
        cols = 4 if self.width() >= 820 else 2
        if not force and cols == self._last_kpi_cols:
            return
        self._last_kpi_cols = cols
        while self.kpi_grid.count():
            self.kpi_grid.takeAt(0)
        for col in range(4):
            self.kpi_grid.setColumnStretch(col, 1 if col < cols else 0)
        for idx, card in enumerate(self._kpi_cards):
            self.kpi_grid.addWidget(card, idx // cols, idx % cols)

    def _relayout_cards(self, force: bool = False) -> None:
        cols = 2 if self.width() >= 860 else 1
        if not force and cols == self._last_grid_cols:
            return
        self._last_grid_cols = cols
        while self.grid_layout.count():
            self.grid_layout.takeAt(0)
        for col in range(2):
            self.grid_layout.setColumnStretch(col, 1 if col < cols else 0)
        for idx, card in enumerate(self._course_cards):
            self.grid_layout.addWidget(card, idx // cols, idx % cols)
        rows = (len(self._course_cards) + cols - 1) // cols if self._course_cards else 0
        self.grid_layout.setRowStretch(rows, 1)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._relayout_kpis()
        if self._course_cards and self._view_mode == "cards":
            self._relayout_cards()

    def _sync_mode_buttons(self) -> None:
        for key, btn in self._mode_buttons.items():
            btn.setProperty("active", key == self._view_mode)
            btn.style().unpolish(btn)
            btn.style().polish(btn)

    def _set_view_mode(self, mode: str) -> None:
        if mode not in ("cards", "list") or mode == self._view_mode:
            return
        self._view_mode = mode
        self._sync_mode_buttons()
        updated = AppPreferences.from_dict(self.coordinator.preferences.to_dict())
        updated.dashboard_view_mode = mode
        self.coordinator.update_preferences(updated)

    def apply_theme(self, theme_name: str) -> None:
        self._theme = theme_name
        self.refresh()

    def _clear_grid(self) -> None:
        self._course_cards.clear()
        while self.grid_layout.count():
            item = self.grid_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

    def refresh(self) -> None:
        self._view_mode = self.coordinator.preferences.dashboard_view_mode
        self._sync_mode_buttons()

        repo = self.coordinator.repository
        courses: List[Course] = repo.load_courses()
        grades = repo.load_grades()
        events = repo.load_events()
        now_ts = int(time.time())
        palette = get_palette(self._theme)

        summaries = build_course_summaries(grades)
        summary_by_cid: Dict[int, CourseGradeSummary] = {
            s.course_id: s for s in summaries if s.course_id is not None
        }
        summary_by_name: Dict[str, CourseGradeSummary] = {
            s.course_name.lower(): s for s in summaries
        }

        events_by_cid: Dict[int, List[UpcomingEvent]] = {}
        for ev in events:
            events_by_cid.setdefault(ev.course_id, []).append(ev)

        pending_events = [
            ev
            for ev in events
            if classify_event_bucket(ev.due_at, ev.submission_status, now=now_ts) != "submitted"
        ]
        future_due = [
            ev for ev in pending_events if ev.due_at and ev.due_at >= now_ts
        ]
        future_due.sort(key=lambda e: e.due_at or 0)

        self.courses_kpi.setText(str(len(courses)))
        graded_summaries = [s for s in summaries if s.graded_count > 0]
        if graded_summaries:
            avg_pct = sum(s.percentage for s in graded_summaries) / len(graded_summaries)
            self.avg_kpi.setText(f"{avg_pct:.1f}%")
        else:
            self.avg_kpi.setText("—")

        self.pending_kpi.setText(str(len(pending_events)))
        if future_due:
            self.next_due_kpi.setText(format_relative_countdown(future_due[0].due_at, now=now_ts))
        elif pending_events:
            self.next_due_kpi.setText("Con vencidas")
        else:
            self.next_due_kpi.setText("Al día")

        self._clear_grid()
        self.list_table.setRowCount(0)

        if not courses:
            self.scroll.hide()
            self.list_table.hide()
            self.empty_card.show()
            return

        self.empty_card.hide()

        if self._view_mode == "list":
            self.scroll.hide()
            self.list_table.show()
            self._render_list_view(
                courses, summary_by_cid, summary_by_name, events_by_cid, now_ts, palette
            )
            return

        self.list_table.hide()
        self.scroll.show()
        for course in courses:
            summary = summary_by_cid.get(course.course_id) or summary_by_name.get(
                course.fullname.lower()
            )
            course_events = events_by_cid.get(course.course_id, [])
            card = self._build_course_card(course, summary, course_events, now_ts, palette)
            self._course_cards.append(card)
        self._relayout_cards(force=True)

    def _render_list_view(
        self,
        courses: List[Course],
        summary_by_cid: Dict[int, CourseGradeSummary],
        summary_by_name: Dict[str, CourseGradeSummary],
        events_by_cid: Dict[int, List[UpcomingEvent]],
        now_ts: int,
        palette,
    ) -> None:
        with self.coordinator.layout_manager.suppress():
            self.list_table.setSortingEnabled(False)
            self.list_table.setRowCount(len(courses))
        bold_font = QFont()
        bold_font.setBold(True)
        mono_font = QFont("JetBrains Mono")
        mono_font.setStyleHint(QFont.StyleHint.Monospace)

        for row_idx, course in enumerate(courses):
            self.list_table.setRowHeight(row_idx, 48)
            summary = summary_by_cid.get(course.course_id) or summary_by_name.get(
                course.fullname.lower()
            )
            course_events = events_by_cid.get(course.course_id, [])

            course_item = SortableTableWidgetItem(course.fullname, course.fullname.lower())
            course_item.setFont(bold_font)
            if course.shortname:
                course_item.setToolTip(course.shortname)
            self.list_table.setItem(row_idx, 0, course_item)

            if summary and summary.graded_count > 0:
                grade_text = f"{summary.total_achieved:.2f}/{summary.total_possible:.0f} ({summary.percentage:.1f}%)"
                grade_sort = summary.percentage
                grade_color = (
                    palette.success
                    if summary.percentage >= 80
                    else (palette.warning if summary.percentage >= 60 else palette.error)
                )
            else:
                grade_text = "Sin calificar"
                grade_sort = -1.0
                grade_color = palette.muted
            grade_item = SortableTableWidgetItem(grade_text, grade_sort)
            grade_item.setFont(mono_font)
            grade_item.setForeground(QColor(grade_color))
            self.list_table.setItem(row_idx, 1, grade_item)

            pending_cnt = sum(
                1
                for e in course_events
                if classify_event_bucket(e.due_at, e.submission_status, now=now_ts) != "submitted"
            )
            submitted_cnt = len(course_events) - pending_cnt
            act_item = SortableTableWidgetItem(f"{pending_cnt} pend. · {submitted_cnt} comp.", pending_cnt)
            act_item.setFont(mono_font)
            self.list_table.setItem(row_idx, 2, act_item)

            next_items = [
                e
                for e in course_events
                if classify_event_bucket(e.due_at, e.submission_status, now=now_ts) != "submitted"
                and e.due_at
            ]
            next_items.sort(key=lambda e: e.due_at or 0)
            if next_items:
                nxt = next_items[0]
                nxt_txt = f"{nxt.title} · {format_relative_countdown(nxt.due_at, now=now_ts)}"
                nxt_sort = nxt.due_at or 9_999_999_999
            else:
                nxt_txt = "Sin pendientes"
                nxt_sort = 9_999_999_999
            nxt_item = SortableTableWidgetItem(nxt_txt, nxt_sort)
            nxt_item.setForeground(QColor(palette.muted))
            nxt_item.setToolTip(nxt_txt)
            self.list_table.setItem(row_idx, 3, nxt_item)

            if course.channel_url:
                self.list_table.setItem(
                    row_idx,
                    4,
                    SortableTableWidgetItem("", (course.channel_platform or "grupo").lower()),
                )
                link_wrap = QWidget()
                link_lay = QHBoxLayout(link_wrap)
                link_lay.setContentsMargins(6, 4, 6, 4)
                link_btn = QPushButton(f"Abrir {course.channel_platform or 'Grupo'}")
                link_btn.setObjectName("PrimaryBtn")
                link_btn.setStyleSheet("padding: 4px 10px;")
                link_btn.setToolTip(f"{course.channel_title or course.channel_url}\n{course.channel_url}")
                link_btn.clicked.connect(
                    lambda _c=False, u=course.channel_url: QDesktopServices.openUrl(QUrl(u))
                )
                link_lay.addWidget(link_btn)
                self.list_table.setCellWidget(row_idx, 4, link_wrap)
            else:
                no_link_item = SortableTableWidgetItem("Sin enlace", "zzz")
                no_link_item.setForeground(QColor(palette.muted))
                self.list_table.setItem(row_idx, 4, no_link_item)

            self.list_table.setItem(row_idx, 5, SortableTableWidgetItem("", ""))
            actions_wrap = QWidget()
            actions_lay = QHBoxLayout(actions_wrap)
            actions_lay.setContentsMargins(6, 4, 6, 4)
            actions_lay.setSpacing(6)

            grades_btn = QPushButton("Notas")
            grades_btn.setStyleSheet("padding: 4px 10px;")
            grades_btn.clicked.connect(
                lambda _c=False, cid=course.course_id: self.open_course_grades.emit(cid)
            )
            actions_lay.addWidget(grades_btn)

            events_btn = QPushButton("Entregas")
            events_btn.setStyleSheet("padding: 4px 10px;")
            events_btn.clicked.connect(
                lambda _c=False, cid=course.course_id: self.open_course_events.emit(cid)
            )
            actions_lay.addWidget(events_btn)
            self.list_table.setCellWidget(row_idx, 5, actions_wrap)

        with self.coordinator.layout_manager.suppress():
            self.list_table.setSortingEnabled(True)
        self.coordinator.layout_manager.apply_header_sort("dashboard_list", self.list_table)

    def _build_course_card(
        self,
        course: Course,
        summary: Optional[CourseGradeSummary],
        course_events: List[UpcomingEvent],
        now_ts: int,
        palette,
    ) -> QFrame:
        card = QFrame()
        card.setObjectName("Card")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)

        # Title + Shortname
        title_lbl = QLabel(course.fullname)
        title_lbl.setObjectName("SectionTitle")
        title_lbl.setWordWrap(True)
        lay.addWidget(title_lbl)

        if course.shortname:
            code_lbl = QLabel(course.shortname)
            code_lbl.setObjectName("MutedText")
            lay.addWidget(code_lbl)

        # KPI Row: Grade + Deliverable Counts
        metrics_row = QHBoxLayout()
        metrics_row.setSpacing(14)

        grade_col = QVBoxLayout()
        grade_col.setSpacing(2)
        g_head = QLabel("Calificación actual")
        g_head.setObjectName("MutedText")
        if summary and summary.graded_count > 0:
            grade_text = f"{summary.total_achieved:.2f} / {summary.total_possible:.0f} ({summary.percentage:.1f}%)"
            grade_color = (
                palette.success
                if summary.percentage >= 80
                else (palette.warning if summary.percentage >= 60 else palette.error)
            )
        else:
            grade_text = "Sin calificaciones"
            grade_color = palette.muted
        g_val = QLabel(grade_text)
        g_val.setProperty("mono", True)
        g_val.setStyleSheet(f"font-size: 14px; font-weight: 700; color: {grade_color};")
        grade_col.addWidget(g_head)
        grade_col.addWidget(g_val)
        metrics_row.addLayout(grade_col, stretch=1)

        pending_cnt = sum(
            1
            for e in course_events
            if classify_event_bucket(e.due_at, e.submission_status, now=now_ts) != "submitted"
        )
        submitted_cnt = len(course_events) - pending_cnt

        assign_col = QVBoxLayout()
        assign_col.setSpacing(2)
        a_head = QLabel("Actividades y entregas")
        a_head.setObjectName("MutedText")
        a_val = QLabel(f"{pending_cnt} pend. · {submitted_cnt} comp.")
        a_val.setProperty("mono", True)
        a_val.setStyleSheet("font-size: 13px; font-weight: 600;")
        assign_col.addWidget(a_head)
        assign_col.addWidget(a_val)
        metrics_row.addLayout(assign_col, stretch=1)

        lay.addLayout(metrics_row)

        # Next upcoming item for this course
        next_items = [
            e
            for e in course_events
            if classify_event_bucket(e.due_at, e.submission_status, now=now_ts) != "submitted"
            and e.due_at
        ]
        next_items.sort(key=lambda e: e.due_at or 0)
        if next_items:
            nxt = next_items[0]
            nxt_txt = f"Próxima entrega: {nxt.title} · {format_relative_countdown(nxt.due_at, now=now_ts)}"
        else:
            nxt_txt = "Próxima entrega: Sin fechas pendientes"
        nxt_lbl = QLabel(nxt_txt)
        nxt_lbl.setObjectName("MutedText")
        nxt_lbl.setWordWrap(True)
        lay.addWidget(nxt_lbl)

        # Action & Communication Link Row (wraps cleanly on narrow screens)
        actions_host = QWidget()
        actions_flow = FlowLayout(actions_host, margin=0, h_spacing=8, v_spacing=6)

        if course.channel_url:
            btn_label = f"Abrir {course.channel_platform or 'Grupo'}"
            link_btn = QPushButton(btn_label)
            link_btn.setObjectName("PrimaryBtn")
            link_btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            tooltip = course.channel_title or course.channel_url
            link_btn.setToolTip(f"{tooltip}\n{course.channel_url}")
            link_btn.clicked.connect(
                lambda _c=False, u=course.channel_url: QDesktopServices.openUrl(QUrl(u))
            )
            actions_flow.addWidget(link_btn)
        else:
            no_link_lbl = QLabel("Sin enlace configurado")
            no_link_lbl.setObjectName("MutedText")
            actions_flow.addWidget(no_link_lbl)

        grades_btn = QPushButton("Notas")
        grades_btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        grades_btn.clicked.connect(
            lambda _c=False, cid=course.course_id: self.open_course_grades.emit(cid)
        )
        actions_flow.addWidget(grades_btn)

        events_btn = QPushButton("Entregas")
        events_btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        events_btn.clicked.connect(
            lambda _c=False, cid=course.course_id: self.open_course_events.emit(cid)
        )
        actions_flow.addWidget(events_btn)

        lay.addWidget(actions_host)
        return card

