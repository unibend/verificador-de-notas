"""Reusable custom PySide6 widgets including an animated-style ToggleSwitch."""

from __future__ import annotations

from typing import Any, List, Optional

from PySide6.QtCore import QPoint, QRect, QRectF, QSize, Qt
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QAbstractButton,
    QHeaderView,
    QLayout,
    QLayoutItem,
    QLineEdit,
    QStyle,
    QTableWidgetItem,
    QTreeWidgetItem,
    QWidget,
)

from .theme import get_palette


class ToggleSwitch(QAbstractButton):
    """Clean pill-shaped binary switch control supporting light and dark themes."""

    def __init__(self, theme_name: str = "dark", checked: bool = False, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setChecked(checked)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._theme = theme_name
        self.setFixedSize(44, 24)

    def sizeHint(self) -> QSize:
        return QSize(44, 24)

    def apply_theme(self, theme_name: str) -> None:
        self._theme = theme_name
        self.update()

    def paintEvent(self, _event) -> None:
        palette = get_palette(self._theme)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        w, h = self.width(), self.height()
        radius = h / 2.0
        track_rect = QRectF(1.0, 1.0, w - 2.0, h - 2.0)

        if self.isChecked():
            track_color = QColor(palette.accent)
            border_color = QColor(palette.accent)
        else:
            track_color = QColor(palette.surface_alt)
            border_color = QColor(palette.border)

        if not self.isEnabled():
            track_color.setAlphaF(0.45)

        painter.setPen(border_color)
        painter.setBrush(track_color)
        painter.drawRoundedRect(track_rect, radius - 1.0, radius - 1.0)

        thumb_d = h - 6.0
        thumb_x = (w - thumb_d - 3.0) if self.isChecked() else 3.0
        thumb_rect = QRectF(thumb_x, 3.0, thumb_d, thumb_d)

        thumb_color = QColor("#FFFFFF") if self.isChecked() else QColor(palette.muted)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(thumb_color)
        painter.drawEllipse(thumb_rect)
        painter.end()


class SearchLineEdit(QLineEdit):
    """Search input with a crisp, theme-aware inline clear button."""

    def __init__(
        self,
        placeholder: str = "",
        theme_name: str = "dark",
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self._theme = theme_name
        if placeholder:
            self.setPlaceholderText(placeholder)

        self._clear_action = QAction("Limpiar", self)
        self._clear_action.setToolTip("Limpiar búsqueda")
        self._clear_action.triggered.connect(self.clear)
        self.addAction(self._clear_action, QLineEdit.ActionPosition.TrailingPosition)

        self._update_clear_icon()
        self._clear_action.setVisible(False)
        self.textChanged.connect(self._on_text_changed)

    def _on_text_changed(self, text: str) -> None:
        self._clear_action.setVisible(bool(text))

    def apply_theme(self, theme_name: str) -> None:
        self._theme = theme_name
        self._update_clear_icon()

    def _update_clear_icon(self) -> None:
        palette = get_palette(self._theme)
        pixmap = QPixmap(16, 16)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        pen = QPen(QColor(palette.muted), 1.8)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.drawLine(4, 4, 12, 12)
        painter.drawLine(12, 4, 4, 12)
        painter.end()

        self._clear_action.setIcon(QIcon(pixmap))


def _normalized_sort_tuple(value: Any, fallback_text: str) -> tuple[int, Any]:
    if value is None:
        return (1, fallback_text.lower())
    if isinstance(value, (int, float)):
        return (0, float(value))
    return (1, str(value).lower())


class SortableTableWidgetItem(QTableWidgetItem):
    """QTableWidgetItem supporting numeric/timestamp sort keys via Qt.UserRole."""

    def __init__(self, text: str = "", sort_key: Any = None):
        super().__init__(text)
        if sort_key is not None:
            self.setData(Qt.ItemDataRole.UserRole, sort_key)

    def __lt__(self, other: QTableWidgetItem) -> bool:
        a = _normalized_sort_tuple(self.data(Qt.ItemDataRole.UserRole), self.text())
        b = _normalized_sort_tuple(other.data(Qt.ItemDataRole.UserRole), other.text())
        return a < b


class SortableTreeWidgetItem(QTreeWidgetItem):
    """QTreeWidgetItem supporting per-column numeric/timestamp sort keys via UserRole+1."""

    SORT_ROLE = int(Qt.ItemDataRole.UserRole) + 1

    def set_sort_key(self, column: int, key: Any) -> None:
        self.setData(column, self.SORT_ROLE, key)

    def __lt__(self, other: QTreeWidgetItem) -> bool:
        tree = self.treeWidget()
        col = tree.sortColumn() if tree is not None else 0
        a = _normalized_sort_tuple(self.data(col, self.SORT_ROLE), self.text(col))
        b = _normalized_sort_tuple(other.data(col, self.SORT_ROLE), other.text(col))
        return a < b


class FlowLayout(QLayout):
    """Responsive wrapping layout for buttons, chips, and compact controls."""

    def __init__(self, parent: Optional[QWidget] = None, margin: int = 0, h_spacing: int = 8, v_spacing: int = 8):
        super().__init__(parent)
        self._items: List[QLayoutItem] = []
        self._h_space = h_spacing
        self._v_space = v_spacing
        self.setContentsMargins(margin, margin, margin, margin)

    def __del__(self) -> None:
        while self._items:
            item = self._items.pop()
            del item

    def addItem(self, item: QLayoutItem) -> None:
        self._items.append(item)

    def horizontalSpacing(self) -> int:
        if self._h_space >= 0:
            return self._h_space
        return self._smart_spacing(QStyle.PixelMetric.PM_LayoutHorizontalSpacing)

    def verticalSpacing(self) -> int:
        if self._v_space >= 0:
            return self._v_space
        return self._smart_spacing(QStyle.PixelMetric.PM_LayoutVerticalSpacing)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int) -> Optional[QLayoutItem]:
        if 0 <= index < len(self._items):
            return self._items[index]
        return None

    def takeAt(self, index: int) -> Optional[QLayoutItem]:
        if 0 <= index < len(self._items):
            return self._items.pop(index)
        return None

    def expandingDirections(self) -> Qt.Orientation:
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return self._do_layout(QRect(0, 0, width, 0), test_only=True)

    def setGeometry(self, rect: QRect) -> None:
        super().setGeometry(rect)
        self._do_layout(rect, test_only=False)

    def sizeHint(self) -> QSize:
        return self.minimumSize()

    def minimumSize(self) -> QSize:
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        margins = self.contentsMargins()
        size += QSize(margins.left() + margins.right(), margins.top() + margins.bottom())
        return size

    def _do_layout(self, rect: QRect, test_only: bool) -> int:
        left, top, right, bottom = self.getContentsMargins()
        effective = rect.adjusted(left, top, -right, -bottom)
        x = effective.x()
        y = effective.y()
        line_height = 0

        for item in self._items:
            wid = item.widget()
            if wid is not None and wid.isHidden():
                continue
            space_x = self.horizontalSpacing()
            space_y = self.verticalSpacing()
            hint = item.sizeHint()
            next_x = x + hint.width() + space_x
            if next_x - space_x > effective.right() + 1 and line_height > 0:
                x = effective.x()
                y = y + line_height + space_y
                next_x = x + hint.width() + space_x
                line_height = 0

            if not test_only:
                item.setGeometry(QRect(QPoint(x, y), hint))
            x = next_x
            line_height = max(line_height, hint.height())

        return y + line_height - rect.y() + bottom

    def _smart_spacing(self, pm: QStyle.PixelMetric) -> int:
        parent = self.parent()
        if parent is None:
            return -1
        if parent.isWidgetType():
            return parent.style().pixelMetric(pm, None, parent)
        return parent.spacing()


def configure_interactive_header(
    header: QHeaderView,
    initial_widths: List[int],
    min_size: int = 65,
    stretch_last: bool = True,
) -> None:
    """Configure a table/tree header so every column is user-resizable, reorderable, and sortable."""
    header.setMinimumSectionSize(min_size)
    header.setSectionsClickable(True)
    header.setSectionsMovable(True)
    header.setSortIndicatorShown(True)
    header.setStretchLastSection(stretch_last)
    for idx, width in enumerate(initial_widths):
        if idx >= header.count():
            break
        header.setSectionResizeMode(idx, QHeaderView.ResizeMode.Interactive)
        header.resizeSection(idx, width)


