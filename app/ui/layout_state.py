"""Debounced UI layout persistence for window geometry, splitters, headers, and sorting."""

from __future__ import annotations

import base64
from contextlib import contextmanager
from typing import Any, Dict, Iterator, Optional

from PySide6.QtCore import QByteArray, QObject, QTimer, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QHeaderView, QMainWindow, QSplitter, QTableWidget, QTreeWidget


def _encode_qbytearray(raw: QByteArray) -> str:
    return base64.b64encode(bytes(raw)).decode("ascii")


def _decode_qbytearray(encoded: str) -> Optional[QByteArray]:
    if not encoded:
        return None
    try:
        return QByteArray(base64.b64decode(encoded.encode("ascii")))
    except Exception:
        return None


class UiLayoutManager(QObject):
    """Persists and restores window geometry, splitters, column widths/order, and sorting."""

    def __init__(self, load_fn, save_fn, parent: Optional[QObject] = None):
        super().__init__(parent)
        self._load_fn = load_fn
        self._save_fn = save_fn
        self._state: Dict[str, Any] = dict(self._load_fn() or {})
        self._suppress_depth = 0

        self._window: Optional[QMainWindow] = None
        self._splitters: Dict[str, QSplitter] = {}
        self._headers: Dict[str, tuple[QHeaderView, Optional[QTableWidget | QTreeWidget]]] = {}

        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(350)
        self._save_timer.timeout.connect(self.save_now)

    @contextmanager
    def suppress(self) -> Iterator[None]:
        self._suppress_depth += 1
        try:
            yield
        finally:
            self._suppress_depth = max(0, self._suppress_depth - 1)

    def schedule_save(self) -> None:
        if self._suppress_depth > 0:
            return
        self._save_timer.start()

    def register_window(self, window: QMainWindow) -> None:
        self._window = window
        with self.suppress():
            geom_raw = _decode_qbytearray(str(self._state.get("window_geometry") or ""))
            if geom_raw is not None:
                window.restoreGeometry(geom_raw)
                self._ensure_on_screen(window)
            state_raw = _decode_qbytearray(str(self._state.get("window_state") or ""))
            if state_raw is not None:
                window.restoreState(state_raw)

    @staticmethod
    def _ensure_on_screen(window: QMainWindow) -> None:
        frame = window.frameGeometry()
        screens = QGuiApplication.screens()
        if not screens:
            return
        if any(s.availableGeometry().intersects(frame) for s in screens):
            return
        avail = screens[0].availableGeometry()
        w = min(frame.width(), avail.width())
        h = min(frame.height(), avail.height())
        window.resize(max(window.minimumWidth(), w), max(window.minimumHeight(), h))
        window.move(
            avail.x() + max(0, (avail.width() - window.width()) // 2),
            avail.y() + max(0, (avail.height() - window.height()) // 2),
        )

    def register_splitter(self, key: str, splitter: QSplitter) -> None:
        self._splitters[key] = splitter
        splitters_cfg = self._state.get("splitters")
        if isinstance(splitters_cfg, dict) and key in splitters_cfg:
            entry = splitters_cfg[key]
            with self.suppress():
                if isinstance(entry, dict):
                    raw_state = _decode_qbytearray(str(entry.get("state") or ""))
                    if raw_state is not None:
                        splitter.restoreState(raw_state)
                    sizes = entry.get("sizes")
                    if isinstance(sizes, list) and len(sizes) == splitter.count():
                        int_sizes = [int(s) for s in sizes if int(s) > 0]
                        if len(int_sizes) == splitter.count():
                            splitter.setSizes(int_sizes)
        splitter.splitterMoved.connect(lambda _pos, _idx: self.schedule_save())

    def register_header(
        self,
        key: str,
        owner: QTableWidget | QTreeWidget,
        default_sort_col: Optional[int] = None,
        default_sort_order: Qt.SortOrder = Qt.SortOrder.AscendingOrder,
    ) -> None:
        header = owner.horizontalHeader() if isinstance(owner, QTableWidget) else owner.header()
        self._headers[key] = (header, owner)

        headers_cfg = self._state.get("headers")
        entry = headers_cfg.get(key) if isinstance(headers_cfg, dict) else None

        with self.suppress():
            if isinstance(entry, dict):
                raw_state = _decode_qbytearray(str(entry.get("state") or ""))
                if raw_state is not None:
                    header.restoreState(raw_state)
                widths = entry.get("widths")
                if isinstance(widths, list):
                    for idx, width in enumerate(widths):
                        if idx < header.count() and int(width) >= header.minimumSectionSize():
                            header.resizeSection(idx, int(width))

            self.apply_header_sort(
                key,
                owner,
                default_sort_col=default_sort_col,
                default_sort_order=default_sort_order,
            )

        header.sectionResized.connect(lambda _idx, _old, _new: self.schedule_save())
        header.sectionMoved.connect(lambda _idx, _old, _new: self.schedule_save())
        header.sortIndicatorChanged.connect(lambda col, order, k=key: self._on_sort_changed(k, col, order))

    def _on_sort_changed(self, key: str, col: int, order: Qt.SortOrder) -> None:
        if self._suppress_depth > 0:
            return
        headers_cfg = self._state.setdefault("headers", {})
        entry = headers_cfg.setdefault(key, {})
        entry["sort_col"] = int(col)
        entry["sort_order"] = int(order.value)
        entry["has_user_sort"] = True
        self.schedule_save()

    def get_sort_spec(
        self,
        key: str,
        default_col: Optional[int] = None,
        default_order: Qt.SortOrder = Qt.SortOrder.AscendingOrder,
    ) -> Optional[tuple[int, Qt.SortOrder]]:
        """Return the active (column, order) to re-apply after repopulating a table/tree."""
        headers_cfg = self._state.get("headers")
        if isinstance(headers_cfg, dict) and isinstance(headers_cfg.get(key), dict):
            entry = headers_cfg[key]
            sort_col = entry.get("sort_col")
            if isinstance(sort_col, int) and sort_col >= 0:
                order = (
                    Qt.SortOrder.DescendingOrder
                    if entry.get("sort_order") == int(Qt.SortOrder.DescendingOrder.value)
                    else Qt.SortOrder.AscendingOrder
                )
                return sort_col, order
        if default_col is not None:
            return default_col, default_order
        return None

    def apply_header_sort(
        self,
        key: str,
        owner: QTableWidget | QTreeWidget,
        default_sort_col: Optional[int] = None,
        default_sort_order: Qt.SortOrder = Qt.SortOrder.AscendingOrder,
    ) -> None:
        """Re-apply the saved or default sort column and direction without marking layout dirty."""
        spec = self.get_sort_spec(key, default_col=default_sort_col, default_order=default_sort_order)
        if spec is None:
            return
        col, order = spec
        header = owner.horizontalHeader() if isinstance(owner, QTableWidget) else owner.header()
        if 0 <= col < header.count():
            with self.suppress():
                header.setSortIndicator(col, order)
                owner.sortItems(col, order)

    def capture_now(self) -> Dict[str, Any]:
        if self._window is not None:
            self._state["window_geometry"] = _encode_qbytearray(self._window.saveGeometry())
            self._state["window_state"] = _encode_qbytearray(self._window.saveState())

        splitters_cfg = self._state.setdefault("splitters", {})
        for key, splitter in self._splitters.items():
            splitters_cfg[key] = {
                "state": _encode_qbytearray(splitter.saveState()),
                "sizes": [int(s) for s in splitter.sizes()],
            }

        headers_cfg = self._state.setdefault("headers", {})
        for key, (header, _owner) in self._headers.items():
            prev = headers_cfg.get(key) if isinstance(headers_cfg.get(key), dict) else {}
            entry: Dict[str, Any] = dict(prev)
            entry["state"] = _encode_qbytearray(header.saveState())
            entry["widths"] = [int(header.sectionSize(i)) for i in range(header.count())]
            if entry.get("has_user_sort") or "sort_col" in entry:
                entry["sort_col"] = int(header.sortIndicatorSection())
                entry["sort_order"] = int(header.sortIndicatorOrder().value)
            headers_cfg[key] = entry

        return dict(self._state)

    def save_now(self) -> None:
        self._save_timer.stop()
        if self._suppress_depth > 0:
            return
        snapshot = self.capture_now()
        self._save_fn(snapshot)
