"""Activity feed displaying chronological grade, deadline, and course change history."""

from __future__ import annotations

from typing import Dict, List, Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QTableWidget,
    QVBoxLayout,
    QWidget,
)

from ...core.models import ChangeEvent
from ..sync_coordinator import SyncCoordinator
from ..theme import get_palette
from ..widgets import FlowLayout, SortableTableWidgetItem, configure_interactive_header

CATEGORY_LABELS = {
    "grade_new": "Nueva nota",
    "grade_updated": "Nota actualizada",
    "course_added": "Curso agregado",
    "course_removed": "Curso removido",
    "course_link_added": "Enlace de grupo agregado",
    "course_link_updated": "Enlace de grupo actualizado",
    "course_link_removed": "Enlace de grupo removido",
    "event_new": "Nueva entrega",
    "event_removed": "Entrega removida",
    "event_deadline_changed": "Fecha cambiada",
    "event_status_changed": "Estado cambiado",
    "event_updated": "Evento actualizado",
}


class ActivityView(QWidget):
    """Persistent activity log of every detected grade or event change."""

    def __init__(self, coordinator: SyncCoordinator, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.coordinator = coordinator
        self._changes: List[ChangeEvent] = []
        self._filter_group = "all"
        self._theme = coordinator.preferences.theme

        self._build_ui()
        self.refresh()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(12)

        header_row = QHBoxLayout()
        header_row.setSpacing(10)

        filters_host = QWidget()
        filters_flow = FlowLayout(filters_host, margin=0, h_spacing=6, v_spacing=6)
        self._filter_btns: Dict[str, QPushButton] = {}
        for key, label in (
            ("all", "Todos"),
            ("grades", "Calificaciones"),
            ("events", "Entregas y plazos"),
            ("courses", "Cursos"),
        ):
            btn = QPushButton(label)
            btn.setObjectName("SegmentBtn")
            btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            btn.setProperty("active", key == self._filter_group)
            btn.clicked.connect(lambda _c=False, k=key: self._set_filter(k))
            self._filter_btns[key] = btn
            filters_flow.addWidget(btn)

        header_row.addWidget(filters_host, stretch=1)

        clear_btn = QPushButton("Limpiar historial")
        clear_btn.setObjectName("DangerBtn")
        clear_btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        clear_btn.clicked.connect(self._clear_history)
        header_row.addWidget(clear_btn)
        root.addLayout(header_row)

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["Fecha", "Tipo", "Curso", "Elemento", "Detalle"])
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.table.setSortingEnabled(True)

        configure_interactive_header(
            self.table.horizontalHeader(),
            [155, 150, 185, 210, 230],
            min_size=70,
            stretch_last=True,
        )
        self.coordinator.layout_manager.register_header("activity_table", self.table)
        root.addWidget(self.table, stretch=1)

        self.empty_card = QFrame()
        self.empty_card.setObjectName("Card")
        empty_layout = QVBoxLayout(self.empty_card)
        empty_layout.setContentsMargins(24, 24, 24, 24)
        title = QLabel("Sin cambios registrados todavía")
        title.setObjectName("SectionTitle")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        desc = QLabel(
            "Cuando UNETI publique una nueva calificación, cambie una fecha límite o agregue una tarea, el cambio aparecerá aquí."
        )
        desc.setObjectName("MutedText")
        desc.setAlignment(Qt.AlignmentFlag.AlignCenter)
        desc.setWordWrap(True)
        empty_layout.addWidget(title)
        empty_layout.addWidget(desc)
        self.empty_card.hide()
        root.addWidget(self.empty_card)

    def _set_filter(self, group: str) -> None:
        self._filter_group = group
        for key, btn in self._filter_btns.items():
            btn.setProperty("active", key == group)
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        self._render_table()

    def apply_theme(self, theme_name: str) -> None:
        self._theme = theme_name
        self._render_table()

    def refresh(self) -> None:
        self._changes = self.coordinator.repository.load_changes(limit=250)
        self._render_table()

    def _render_table(self) -> None:
        palette = get_palette(self._theme)
        filtered: List[ChangeEvent] = []
        for c in self._changes:
            if self._filter_group == "grades" and not c.category.startswith("grade_"):
                continue
            if self._filter_group == "events" and not c.category.startswith("event_"):
                continue
            if self._filter_group == "courses" and not (
                c.category.startswith("course_")
            ):
                continue
            filtered.append(c)

        if not filtered:
            self.table.hide()
            self.empty_card.show()
            return

        self.empty_card.hide()
        self.table.show()
        with self.coordinator.layout_manager.suppress():
            self.table.setSortingEnabled(False)
            self.table.setRowCount(len(filtered))

        mono_font = QFont("JetBrains Mono")
        mono_font.setStyleHint(QFont.StyleHint.Monospace)

        for row_idx, c in enumerate(filtered):
            date_item = SortableTableWidgetItem(c.detected_at, c.detected_at)
            date_item.setFont(mono_font)
            type_label = CATEGORY_LABELS.get(c.category, c.category)
            type_item = SortableTableWidgetItem(type_label, type_label.lower())
            if "new" in c.category or "added" in c.category:
                type_item.setForeground(QColor(palette.success))
            elif "deadline" in c.category or "updated" in c.category:
                type_item.setForeground(QColor(palette.warning))
            elif "removed" in c.category:
                type_item.setForeground(QColor(palette.error))

            detail = (
                f"{c.previous_value} → {c.new_value}"
                if c.previous_value and c.new_value
                else (c.new_value or c.previous_value)
            )
            course_item = SortableTableWidgetItem(c.course_name, c.course_name.lower())
            course_item.setToolTip(c.course_name)
            title_item = SortableTableWidgetItem(c.title, c.title.lower())
            title_item.setToolTip(c.title)
            detail_item = SortableTableWidgetItem(detail, detail.lower())
            detail_item.setToolTip(detail)

            self.table.setItem(row_idx, 0, date_item)
            self.table.setItem(row_idx, 1, type_item)
            self.table.setItem(row_idx, 2, course_item)
            self.table.setItem(row_idx, 3, title_item)
            self.table.setItem(row_idx, 4, detail_item)

        with self.coordinator.layout_manager.suppress():
            self.table.setSortingEnabled(True)
        self.coordinator.layout_manager.apply_header_sort("activity_table", self.table)

    def _clear_history(self) -> None:
        if not self._changes:
            self.coordinator.toast_requested.emit("info", "No hay cambios en el historial para limpiar.")
            return
        reply = QMessageBox.question(
            self,
            "Confirmar limpieza",
            "¿Está seguro de que desea eliminar todo el historial de cambios?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        self.coordinator.claim_leadership()
        target_repo = self.coordinator.active_repository
        backup = list(self._changes)
        target_repo.clear_changes()
        self.refresh()
        self.coordinator.request_undo_toast(
            "Historial de cambios eliminado.",
            lambda b=backup, r=target_repo: self._undo_clear_history(b, r),
        )

    def _undo_clear_history(self, backup: List[ChangeEvent], target_repo) -> None:
        self.coordinator.claim_leadership()
        target_repo.restore_changes(backup)
        self.refresh()
        self.coordinator.toast_requested.emit("success", "Historial de cambios restaurado.")
