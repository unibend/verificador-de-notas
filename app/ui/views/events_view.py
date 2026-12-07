"""Chronological Upcoming Assignments, Quizzes & Course Events view."""

from __future__ import annotations

import time
from typing import Dict, List, Optional

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QFont
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...core.models import (
    UpcomingEvent,
    classify_event_bucket,
    format_relative_countdown,
    format_unix_timestamp,
)
from ..sync_coordinator import SyncCoordinator
from ..theme import get_palette
from ..widgets import (
    FlowLayout,
    SearchLineEdit,
    SortableTreeWidgetItem,
    configure_interactive_header,
)

BUCKET_ORDER = (
    ("overdue", "Vencidas"),
    ("due_soon", "Próximas 48 horas"),
    ("this_week", "Esta semana"),
    ("upcoming", "Más adelante"),
    ("no_date", "Sin fecha límite"),
    ("submitted", "Completadas / Entregadas"),
)

BUCKET_RANKS = {key: idx for idx, (key, _) in enumerate(BUCKET_ORDER)}

TYPE_LABELS = {
    "assign": "Tarea",
    "quiz": "Cuestionario",
    "glossary": "Glosario",
    "forum": "Foro",
    "workshop": "Taller",
    "lesson": "Lección",
    "calendar": "Evento",
}


class EventsView(QWidget):
    """Displays all upcoming course deadlines & events organized chronologically."""

    def __init__(self, coordinator: SyncCoordinator, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.coordinator = coordinator
        self._events: List[UpcomingEvent] = []
        self._active_scope = "all"  # all | pending | overdue | due_soon
        self._theme = coordinator.preferences.theme

        self._build_ui()
        self.refresh()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(12)

        # Metric summary strip
        metrics_row = QHBoxLayout()
        metrics_row.setSpacing(10)
        self.total_val = self._make_metric_card(metrics_row, "Total entregas y eventos")
        self.soon_val = self._make_metric_card(metrics_row, "Próximas 48 horas")
        self.overdue_val = self._make_metric_card(metrics_row, "Vencidas")
        root.addLayout(metrics_row)

        # Responsive filter toolbar
        search_row = QHBoxLayout()
        search_row.setSpacing(10)

        self.search_input = SearchLineEdit(
            "Buscar entrega, evaluación o materia...",
            theme_name=self._theme,
        )
        self.search_input.textChanged.connect(self._render_tree)
        search_row.addWidget(self.search_input, stretch=2)

        self.course_combo = QComboBox()
        self.course_combo.addItem("Todos los cursos", userData=None)
        self.course_combo.setMinimumWidth(160)
        self.course_combo.currentIndexChanged.connect(self._render_tree)
        search_row.addWidget(self.course_combo, stretch=1)
        root.addLayout(search_row)

        scope_host = QWidget()
        scope_flow = FlowLayout(scope_host, margin=0, h_spacing=6, v_spacing=6)
        self._scope_buttons: Dict[str, QPushButton] = {}
        for key, label in (
            ("all", "Todas"),
            ("due_soon", "48 horas"),
            ("overdue", "Vencidas"),
            ("pending", "Pendientes"),
        ):
            btn = QPushButton(label)
            btn.setObjectName("SegmentBtn")
            btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            btn.setProperty("active", key == self._active_scope)
            btn.clicked.connect(lambda _checked=False, k=key: self._set_scope(k))
            self._scope_buttons[key] = btn
            scope_flow.addWidget(btn)
        root.addWidget(scope_host)

        self.hidden_submitted_note = QLabel("")
        self.hidden_submitted_note.setObjectName("MutedText")
        self.hidden_submitted_note.setWordWrap(True)
        self.hidden_submitted_note.hide()
        root.addWidget(self.hidden_submitted_note)

        # Chronological grouped tree (sortable + resizable columns)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Evento / Entrega", "Curso", "Tipo", "Fecha y hora", "Tiempo restante"])
        self.tree.setAlternatingRowColors(True)
        self.tree.setRootIsDecorated(True)
        self.tree.setWordWrap(False)
        self.tree.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.tree.setSortingEnabled(True)
        self.tree.itemClicked.connect(self._on_item_clicked)
        self.tree.itemDoubleClicked.connect(self._on_item_double_clicked)

        configure_interactive_header(
            self.tree.header(),
            [290, 210, 110, 155, 165],
            min_size=70,
            stretch_last=True,
        )
        self.coordinator.layout_manager.register_header(
            "events_tree",
            self.tree,
            default_sort_col=3,
            default_sort_order=Qt.SortOrder.AscendingOrder,
        )
        root.addWidget(self.tree, stretch=1)

        # Empty state panel
        self.empty_card = QFrame()
        self.empty_card.setObjectName("Card")
        empty_layout = QVBoxLayout(self.empty_card)
        empty_layout.setContentsMargins(24, 24, 24, 24)
        empty_layout.setSpacing(8)
        self.empty_title = QLabel("Sin entregas o eventos registrados")
        self.empty_title.setObjectName("SectionTitle")
        self.empty_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_desc = QLabel(
            "Inicie sesión en Configuración o active el Modo Mock para sincronizar sus próximas entregas de UNETI."
        )
        self.empty_desc.setObjectName("MutedText")
        self.empty_desc.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_desc.setWordWrap(True)
        empty_layout.addWidget(self.empty_title)
        empty_layout.addWidget(self.empty_desc)
        self.empty_card.hide()
        root.addWidget(self.empty_card)

        # Selected event detail footer
        self.detail_card = QFrame()
        self.detail_card.setObjectName("Card")
        detail_layout = QHBoxLayout(self.detail_card)
        detail_layout.setContentsMargins(14, 10, 14, 10)
        detail_layout.setSpacing(12)

        detail_text_col = QVBoxLayout()
        detail_text_col.setSpacing(2)
        self.detail_title = QLabel("Seleccione un evento para ver detalles")
        self.detail_title.setStyleSheet("font-weight: 600;")
        self.detail_title.setWordWrap(True)
        self.detail_meta = QLabel("")
        self.detail_meta.setObjectName("MutedText")
        self.detail_meta.setWordWrap(True)
        detail_text_col.addWidget(self.detail_title)
        detail_text_col.addWidget(self.detail_meta)
        detail_layout.addLayout(detail_text_col, stretch=1)

        self.open_url_btn = QPushButton("Abrir en UNETI")
        self.open_url_btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.open_url_btn.setEnabled(False)
        self.open_url_btn.clicked.connect(self._open_selected_url)
        detail_layout.addWidget(self.open_url_btn)
        self._selected_url = ""

        root.addWidget(self.detail_card)

    def _make_metric_card(self, parent_layout: QHBoxLayout, label_text: str) -> QLabel:
        card = QFrame()
        card.setObjectName("Card")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(14, 10, 14, 10)
        lay.setSpacing(2)
        title = QLabel(label_text)
        title.setObjectName("MutedText")
        val = QLabel("0")
        val.setObjectName("MetricValue")
        val.setProperty("mono", True)
        lay.addWidget(title)
        lay.addWidget(val)
        parent_layout.addWidget(card, stretch=1)
        return val

    def _set_scope(self, scope: str) -> None:
        self._active_scope = scope
        for key, btn in self._scope_buttons.items():
            btn.setProperty("active", key == scope)
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        self._render_tree()

    def apply_theme(self, theme_name: str) -> None:
        self._theme = theme_name
        self.search_input.apply_theme(theme_name)
        self._render_tree()

    def refresh(self) -> None:
        self._events = self.coordinator.repository.load_events()
        now_ts = int(time.time())
        show_submitted = self.coordinator.preferences.show_submitted_assignments

        visible_events = (
            self._events
            if show_submitted
            else [e for e in self._events if e.submission_status != "submitted"]
        )
        hidden_count = len(self._events) - len(visible_events)
        if hidden_count > 0:
            self.hidden_submitted_note.setText(
                f"{hidden_count} entrega(s) ya realizada(s) oculta(s) de la lista · "
                "las notificaciones de cambios siguen activas."
            )
            self.hidden_submitted_note.show()
        else:
            self.hidden_submitted_note.hide()

        # Refresh course dropdown cleanly preserving current selection
        prev_cid = self.course_combo.currentData()
        self.course_combo.blockSignals(True)
        self.course_combo.clear()
        self.course_combo.addItem("Todos los cursos", userData=None)
        courses = sorted({(e.course_id, e.course_name) for e in visible_events}, key=lambda x: x[1].lower())
        selected_idx = 0
        for idx, (cid, cname) in enumerate(courses, start=1):
            self.course_combo.addItem(cname, userData=cid)
            if cid == prev_cid:
                selected_idx = idx
        self.course_combo.setCurrentIndex(selected_idx)
        self.course_combo.blockSignals(False)

        overdue_count = sum(
            1 for e in visible_events if classify_event_bucket(e.due_at, e.submission_status, now_ts) == "overdue"
        )
        soon_count = sum(
            1 for e in visible_events if classify_event_bucket(e.due_at, e.submission_status, now_ts) == "due_soon"
        )
        self.total_val.setText(str(len(visible_events)))
        self.soon_val.setText(str(soon_count))
        self.overdue_val.setText(str(overdue_count))

        self._render_tree()

    def focus_course(self, course_id: int) -> None:
        self.refresh()
        for idx in range(self.course_combo.count()):
            if self.course_combo.itemData(idx) == course_id:
                self.course_combo.setCurrentIndex(idx)
                break

    def _render_tree(self) -> None:
        with self.coordinator.layout_manager.suppress():
            self.tree.setSortingEnabled(False)
            self.tree.clear()
        query = self.search_input.text().strip().lower()
        selected_cid = self.course_combo.currentData()
        now_ts = int(time.time())
        palette = get_palette(self._theme)
        show_submitted = self.coordinator.preferences.show_submitted_assignments

        visible_events = (
            self._events
            if show_submitted
            else [e for e in self._events if e.submission_status != "submitted"]
        )

        filtered: List[UpcomingEvent] = []
        for ev in visible_events:
            if selected_cid is not None and ev.course_id != selected_cid:
                continue
            if query and query not in ev.title.lower() and query not in ev.course_name.lower():
                continue
            bucket = classify_event_bucket(ev.due_at, ev.submission_status, now_ts)
            if self._active_scope == "overdue" and bucket != "overdue":
                continue
            if self._active_scope == "due_soon" and bucket != "due_soon":
                continue
            if self._active_scope == "pending" and bucket == "submitted":
                continue
            filtered.append(ev)

        if not filtered:
            self.tree.hide()
            self.empty_card.show()
            if visible_events:
                self.empty_title.setText("No hay coincidencias con los filtros")
                self.empty_desc.setText("Pruebe limpiando el texto de búsqueda o cambiando el filtro temporal.")
            elif self._events and not show_submitted:
                self.empty_title.setText("Todas sus entregas registradas ya fueron enviadas")
                self.empty_desc.setText(
                    "Puede activar 'Mostrar entregas ya realizadas' en Configuración → Sincronización para verlas."
                )
            else:
                self.empty_title.setText("Sin entregas o eventos registrados")
                self.empty_desc.setText(
                    "Inicie sesión en Configuración o active el Modo Mock para sincronizar sus próximas entregas de UNETI."
                )
            with self.coordinator.layout_manager.suppress():
                self.tree.setSortingEnabled(True)
            return

        self.empty_card.hide()
        self.tree.show()

        grouped: Dict[str, List[UpcomingEvent]] = {key: [] for key, _ in BUCKET_ORDER}
        for ev in filtered:
            bucket = classify_event_bucket(ev.due_at, ev.submission_status, now_ts)
            grouped.setdefault(bucket, []).append(ev)

        bold_font = QFont()
        bold_font.setBold(True)
        mono_font = QFont("JetBrains Mono")
        mono_font.setStyleHint(QFont.StyleHint.Monospace)

        for bucket_key, bucket_label in BUCKET_ORDER:
            items = grouped.get(bucket_key, [])
            if not items:
                continue

            group_item = SortableTreeWidgetItem(self.tree)
            group_item.setText(0, f"{bucket_label} ({len(items)})")
            group_item.setFont(0, bold_font)
            rank = BUCKET_RANKS.get(bucket_key, 99)
            for col in range(5):
                group_item.set_sort_key(col, rank)

            group_color = QColor(palette.text)
            if bucket_key == "overdue":
                group_color = QColor(palette.error)
            elif bucket_key == "due_soon":
                group_color = QColor(palette.warning)
            elif bucket_key == "submitted":
                group_color = QColor(palette.success)
            group_item.setForeground(0, group_color)

            for ev in items:
                row = SortableTreeWidgetItem(group_item)
                row.setData(0, Qt.ItemDataRole.UserRole, ev)
                type_label = TYPE_LABELS.get(ev.event_type, ev.event_type.capitalize())
                due_sort = ev.due_at if ev.due_at is not None else 9_999_999_999
                countdown_txt = format_relative_countdown(ev.due_at, now=now_ts)
                if ev.submission_status == "submitted":
                    countdown_txt = f"Entregada · {countdown_txt}"

                row.setText(0, ev.title)
                row.setToolTip(0, ev.title)
                row.set_sort_key(0, ev.title.lower())

                row.setText(1, ev.course_name)
                row.setToolTip(1, ev.course_name)
                row.set_sort_key(1, ev.course_name.lower())

                row.setText(2, type_label)
                row.set_sort_key(2, type_label.lower())

                row.setText(3, format_unix_timestamp(ev.due_at))
                row.set_sort_key(3, due_sort)

                row.setText(4, countdown_txt)
                row.set_sort_key(4, due_sort)

                row.setFont(3, mono_font)
                row.setFont(4, mono_font)

                if bucket_key == "overdue":
                    row.setForeground(4, QColor(palette.error))
                elif bucket_key == "due_soon":
                    row.setForeground(4, QColor(palette.warning))
                elif bucket_key == "submitted":
                    row.setForeground(4, QColor(palette.success))
                else:
                    row.setForeground(4, QColor(palette.muted))

            group_item.setExpanded(True)

        with self.coordinator.layout_manager.suppress():
            self.tree.setSortingEnabled(True)
        self.coordinator.layout_manager.apply_header_sort(
            "events_tree",
            self.tree,
            default_sort_col=3,
            default_sort_order=Qt.SortOrder.AscendingOrder,
        )

    def _on_item_clicked(self, item: QTreeWidgetItem, _col: int) -> None:
        ev = item.data(0, Qt.ItemDataRole.UserRole)
        if not isinstance(ev, UpcomingEvent):
            item.setExpanded(not item.isExpanded())
            return

        self.detail_title.setText(f"{ev.title} — {ev.course_name}")
        status_label = "Entregada" if ev.submission_status == "submitted" else "Pendiente"
        parts = [f"Estado: {status_label}", f"Entrega: {format_unix_timestamp(ev.due_at)}"]
        if ev.cutoff_at:
            parts.append(f"Cierre límite: {format_unix_timestamp(ev.cutoff_at)}")
        if ev.description:
            parts.append(ev.description[:220])
        self.detail_meta.setText("  ·  ".join(parts))

        self._selected_url = ev.url
        self.open_url_btn.setEnabled(bool(ev.url))

    def _on_item_double_clicked(self, item: QTreeWidgetItem, _col: int) -> None:
        ev = item.data(0, Qt.ItemDataRole.UserRole)
        if isinstance(ev, UpcomingEvent) and ev.url:
            QDesktopServices.openUrl(QUrl(ev.url))

    def _open_selected_url(self) -> None:
        if self._selected_url:
            QDesktopServices.openUrl(QUrl(self._selected_url))
