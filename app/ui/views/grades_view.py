"""Grades view with course summaries, dark/light contrast-safe rows, and CSV export."""

from __future__ import annotations

from typing import List, Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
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

from ...core.models import GradeItem, build_course_summaries
from ..sync_coordinator import SyncCoordinator
from ..theme import get_palette
from ..widgets import SearchLineEdit, SortableTreeWidgetItem, configure_interactive_header


def _parse_pct(raw: str) -> float:
    cleaned = raw.replace("%", "").replace(",", ".").strip()
    try:
        return float(cleaned)
    except ValueError:
        return -1.0


class GradesView(QWidget):
    """Displays enrolled courses and expandable, sortable grade items."""

    def __init__(self, coordinator: SyncCoordinator, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.coordinator = coordinator
        self._grades: List[GradeItem] = []
        self._theme = coordinator.preferences.theme

        self._build_ui()
        self.refresh()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(12)

        # Summary strip
        metrics_row = QHBoxLayout()
        metrics_row.setSpacing(10)
        self.courses_val = self._make_metric_card(metrics_row, "Cursos activos")
        self.graded_val = self._make_metric_card(metrics_row, "Evaluaciones calificadas")
        self.avg_val = self._make_metric_card(metrics_row, "Promedio acumulado")
        root.addLayout(metrics_row)

        # Toolbar
        toolbar = QHBoxLayout()
        toolbar.setSpacing(10)

        self.search_input = SearchLineEdit(
            "Buscar materia o evaluación...",
            theme_name=self._theme,
        )
        self.search_input.textChanged.connect(self._render_tree)
        toolbar.addWidget(self.search_input, stretch=1)

        self.expand_all_btn = QPushButton("Expandir todo")
        self.expand_all_btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.expand_all_btn.clicked.connect(self._toggle_expand_all)
        self._all_expanded = False
        toolbar.addWidget(self.expand_all_btn)

        root.addLayout(toolbar)

        # Course & grade tree (sortable & resizable columns)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Curso / Evaluación", "Calificación", "Máximo", "Porcentaje", "Fecha"])
        self.tree.setAlternatingRowColors(True)
        self.tree.setWordWrap(False)
        self.tree.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.tree.setSortingEnabled(True)
        self.tree.itemClicked.connect(self._on_item_clicked)

        configure_interactive_header(
            self.tree.header(),
            [300, 120, 95, 110, 165],
            min_size=65,
            stretch_last=True,
        )
        self.coordinator.layout_manager.register_header("grades_tree", self.tree)
        root.addWidget(self.tree, stretch=1)

        # Empty state
        self.empty_card = QFrame()
        self.empty_card.setObjectName("Card")
        empty_layout = QVBoxLayout(self.empty_card)
        empty_layout.setContentsMargins(24, 24, 24, 24)
        empty_layout.setSpacing(8)
        self.empty_title = QLabel("Sin calificaciones cargadas")
        self.empty_title.setObjectName("SectionTitle")
        self.empty_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_desc = QLabel(
            "Inicie sesión en Configuración o active el Modo Mock y presione 'Verificar Ahora'."
        )
        self.empty_desc.setObjectName("MutedText")
        self.empty_desc.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_desc.setWordWrap(True)
        empty_layout.addWidget(self.empty_title)
        empty_layout.addWidget(self.empty_desc)
        self.empty_card.hide()
        root.addWidget(self.empty_card)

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

    def apply_theme(self, theme_name: str) -> None:
        self._theme = theme_name
        self.search_input.apply_theme(theme_name)
        self._render_tree()

    def refresh(self) -> None:
        self._grades = self.coordinator.repository.load_grades()
        summaries = build_course_summaries(self._grades)
        graded_total = sum(s.graded_count for s in summaries)
        items_total = sum(s.total_count for s in summaries)

        self.courses_val.setText(str(len(summaries)))
        self.graded_val.setText(f"{graded_total}/{items_total}")
        if summaries:
            avg_pct = sum(s.percentage for s in summaries) / len(summaries)
            self.avg_val.setText(f"{avg_pct:.1f}%")
        else:
            self.avg_val.setText("—")

        self._render_tree()

    def focus_course(self, course_id: int) -> None:
        self.refresh()
        target_name = ""
        for g in self._grades:
            if g.course_id == course_id:
                target_name = g.course_name
                break
        if target_name:
            self.search_input.setText(target_name)
        else:
            self.search_input.clear()

    def _render_tree(self) -> None:
        with self.coordinator.layout_manager.suppress():
            self.tree.setSortingEnabled(False)
            self.tree.clear()
        query = self.search_input.text().strip().lower()
        palette = get_palette(self._theme)

        filtered = [
            g
            for g in self._grades
            if not query
            or query in g.course_name.lower()
            or query in g.assignment_name.lower()
        ]
        summaries = build_course_summaries(filtered)

        if not summaries:
            self.tree.hide()
            self.empty_card.show()
            with self.coordinator.layout_manager.suppress():
                self.tree.setSortingEnabled(True)
            return

        self.empty_card.hide()
        self.tree.show()

        bold_font = QFont()
        bold_font.setBold(True)
        mono_font = QFont("JetBrains Mono")
        mono_font.setStyleHint(QFont.StyleHint.Monospace)

        for summary in summaries:
            course_row = SortableTreeWidgetItem(self.tree)
            course_row.setText(0, summary.course_name)
            course_row.setToolTip(0, summary.course_name)
            course_row.set_sort_key(0, summary.course_name.lower())

            course_row.setText(
                1,
                f"{summary.total_achieved:.2f}" if summary.graded_count > 0 else "—",
            )
            course_row.set_sort_key(1, summary.total_achieved if summary.graded_count > 0 else -1.0)

            course_row.setText(
                2,
                f"{summary.total_possible:.0f}" if summary.total_possible > 0 else "",
            )
            course_row.set_sort_key(2, summary.total_possible if summary.total_possible > 0 else -1.0)

            course_row.setText(
                3,
                f"{summary.percentage:.1f}%" if summary.graded_count > 0 else "—",
            )
            course_row.set_sort_key(3, summary.percentage if summary.graded_count > 0 else -1.0)

            course_row.setText(4, f"{summary.graded_count}/{summary.total_count} calificadas")
            course_row.set_sort_key(4, summary.graded_count)

            course_row.setFont(0, bold_font)
            for col in (1, 2, 3):
                course_row.setFont(col, mono_font)

            for item in summary.items:
                child = SortableTreeWidgetItem(course_row)
                child.setText(0, item.assignment_name)
                child.setToolTip(0, item.assignment_name)
                child.set_sort_key(0, item.assignment_name.lower())

                if item.grade is not None:
                    child.setText(1, f"{item.grade:g}")
                    child.set_sort_key(1, float(item.grade))
                    if item.grade >= 16:
                        child.setForeground(1, QColor(palette.success))
                    elif item.grade >= 12:
                        child.setForeground(1, QColor(palette.warning))
                    else:
                        child.setForeground(1, QColor(palette.error))
                else:
                    child.setText(1, "Sin calificar")
                    child.set_sort_key(1, -1.0)
                    child.setForeground(1, QColor(palette.muted))

                child.setText(2, f"{item.max_grade:g}" if item.max_grade is not None else "")
                child.set_sort_key(2, float(item.max_grade) if item.max_grade is not None else -1.0)

                child.setText(3, item.percentage)
                child.set_sort_key(3, _parse_pct(item.percentage))

                child.setText(4, item.grade_date or "—")
                child.set_sort_key(4, item.grade_date or "")

                for col in (1, 2, 3, 4):
                    child.setFont(col, mono_font)

            course_row.setExpanded(self._all_expanded or bool(query))

        with self.coordinator.layout_manager.suppress():
            self.tree.setSortingEnabled(True)
        self.coordinator.layout_manager.apply_header_sort("grades_tree", self.tree)

    def _on_item_clicked(self, item: QTreeWidgetItem, _col: int) -> None:
        if item.parent() is None:
            item.setExpanded(not item.isExpanded())

    def _toggle_expand_all(self) -> None:
        self._all_expanded = not self._all_expanded
        self.expand_all_btn.setText("Colapsar todo" if self._all_expanded else "Expandir todo")
        for idx in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(idx)
            if top is not None:
                top.setExpanded(self._all_expanded)
