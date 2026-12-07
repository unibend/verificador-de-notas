"""Developer diagnostics view: Mock/Live switcher, raw API JSON dumps, and SQLite logs."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import List, Optional

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QFont, QGuiApplication
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QTableWidget,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ...core.models import AppPreferences, RawApiDump
from ...core.paths import get_dumps_dir
from ..sync_coordinator import SyncCoordinator
from ..theme import get_palette
from ..widgets import (
    FlowLayout,
    SearchLineEdit,
    SortableTableWidgetItem,
    ToggleSwitch,
    configure_interactive_header,
)

_OBJ_ROLE = int(Qt.ItemDataRole.UserRole) + 2


class DeveloperView(QWidget):
    """Advanced diagnostics hidden behind Developer Mode."""

    def __init__(self, coordinator: SyncCoordinator, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.coordinator = coordinator
        self._dumps: List[RawApiDump] = []
        self._theme = coordinator.preferences.theme

        self._build_ui()
        self.refresh()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(12)

        # Top Developer Action Strip (wraps cleanly when window narrows)
        bar = QFrame()
        bar.setObjectName("Card")
        bar_flow = FlowLayout(bar, margin=12, h_spacing=10, v_spacing=8)

        transport_lbl = QLabel("Transporte API:")
        bar_flow.addWidget(transport_lbl)

        self.transport_combo = QComboBox()
        self.transport_combo.addItem("Live UNETI (Moodle)", userData=False)
        self.transport_combo.addItem("Mock API Local", userData=True)
        self.transport_combo.currentIndexChanged.connect(self._on_transport_changed)
        bar_flow.addWidget(self.transport_combo)

        self.simulate_btn = QPushButton("Simular Cambio y Notificar")
        self.simulate_btn.setObjectName("PrimaryBtn")
        self.simulate_btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.simulate_btn.clicked.connect(self.coordinator.simulate_mock_change)
        bar_flow.addWidget(self.simulate_btn)

        open_dumps_btn = QPushButton("Abrir Carpeta de Dumps")
        open_dumps_btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        open_dumps_btn.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(get_dumps_dir())))
        )
        bar_flow.addWidget(open_dumps_btn)
        root.addWidget(bar)

        # Inner sub-tabs: Raw API Inspector + Logs
        tabs = QTabWidget()
        tabs.setUsesScrollButtons(True)
        tabs.addTab(self._build_raw_inspector_tab(), "Raw API Responses")
        tabs.addTab(self._build_logs_tab(), "Logs del Sistema")
        root.addWidget(tabs, stretch=1)

    def _build_raw_inspector_tab(self) -> QWidget:
        tab = QWidget()
        lay = QVBoxLayout(tab)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(8)

        controls_host = QWidget()
        controls = FlowLayout(controls_host, margin=0, h_spacing=8, v_spacing=6)

        err_lbl = QLabel("Solo errores:")
        controls.addWidget(err_lbl)
        self.errors_only_switch = ToggleSwitch(self._theme, checked=False)
        self.errors_only_switch.toggled.connect(self.refresh_dumps)
        controls.addWidget(self.errors_only_switch)

        refresh_btn = QPushButton("Actualizar")
        refresh_btn.clicked.connect(self.refresh_dumps)
        controls.addWidget(refresh_btn)

        copy_btn = QPushButton("Copiar JSON")
        copy_btn.clicked.connect(self._copy_selected_dump)
        controls.addWidget(copy_btn)

        export_btn = QPushButton("Exportar JSON")
        export_btn.clicked.connect(self._export_selected_dump)
        controls.addWidget(export_btn)

        export_all_btn = QPushButton("Exportar Todo (JSON)")
        export_all_btn.clicked.connect(self._export_all_dumps)
        controls.addWidget(export_all_btn)

        clear_btn = QPushButton("Limpiar Dumps")
        clear_btn.setObjectName("DangerBtn")
        clear_btn.clicked.connect(self._clear_dumps)
        controls.addWidget(clear_btn)
        lay.addWidget(controls_host)

        self.dev_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.dev_splitter.setChildrenCollapsible(False)

        self.dumps_table = QTableWidget(0, 5)
        self.dumps_table.setHorizontalHeaderLabels(["Hora", "wsfunction", "Modo", "Estado", "ms"])
        self.dumps_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.dumps_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.dumps_table.setWordWrap(False)
        self.dumps_table.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.dumps_table.setSortingEnabled(True)
        configure_interactive_header(
            self.dumps_table.horizontalHeader(),
            [85, 220, 75, 110, 70],
            min_size=55,
            stretch_last=True,
        )
        self.coordinator.layout_manager.register_header("dev_dumps", self.dumps_table)
        self.dumps_table.itemSelectionChanged.connect(self._on_dump_selected)
        self.dev_splitter.addWidget(self.dumps_table)

        self.json_viewer = QPlainTextEdit()
        self.json_viewer.setObjectName("CodeView")
        self.json_viewer.setReadOnly(True)
        self.json_viewer.setPlaceholderText("Seleccione una llamada API para inspeccionar la respuesta JSON cruda...")
        self.dev_splitter.addWidget(self.json_viewer)
        self.dev_splitter.setSizes([450, 550])
        self.coordinator.layout_manager.register_splitter("dev_splitter", self.dev_splitter)

        lay.addWidget(self.dev_splitter, stretch=1)
        return tab

    def _build_logs_tab(self) -> QWidget:
        tab = QWidget()
        lay = QVBoxLayout(tab)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(8)

        filters = QHBoxLayout()
        self.log_search = SearchLineEdit(
            "Filtrar por módulo o mensaje...",
            theme_name=self._theme,
        )
        self.log_search.textChanged.connect(self.refresh_logs)
        filters.addWidget(self.log_search, stretch=1)

        self.log_level = QComboBox()
        self.log_level.addItems(["TODOS", "DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"])
        self.log_level.currentTextChanged.connect(self.refresh_logs)
        filters.addWidget(self.log_level)

        refresh_btn = QPushButton("Actualizar")
        refresh_btn.clicked.connect(self.refresh_logs)
        filters.addWidget(refresh_btn)
        lay.addLayout(filters)

        self.logs_table = QTableWidget(0, 4)
        self.logs_table.setHorizontalHeaderLabels(["Timestamp", "Nivel", "Módulo", "Mensaje"])
        self.logs_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.logs_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.logs_table.setWordWrap(False)
        self.logs_table.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.logs_table.setSortingEnabled(True)
        configure_interactive_header(
            self.logs_table.horizontalHeader(),
            [155, 85, 130, 320],
            min_size=65,
            stretch_last=True,
        )
        self.coordinator.layout_manager.register_header("dev_logs", self.logs_table)
        self.logs_table.itemSelectionChanged.connect(self._on_log_selected)
        lay.addWidget(self.logs_table, stretch=2)

        self.log_detail = QPlainTextEdit()
        self.log_detail.setObjectName("CodeView")
        self.log_detail.setReadOnly(True)
        self.log_detail.setMaximumHeight(140)
        lay.addWidget(self.log_detail)
        self._logs = []
        return tab

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        target = Qt.Orientation.Vertical if self.width() < 800 else Qt.Orientation.Horizontal
        if self.dev_splitter.orientation() != target:
            self.dev_splitter.setOrientation(target)

    def apply_theme(self, theme_name: str) -> None:
        self._theme = theme_name
        self.log_search.apply_theme(theme_name)
        self.errors_only_switch.apply_theme(theme_name)
        self.refresh_logs()

    def refresh(self) -> None:
        self.transport_combo.blockSignals(True)
        self.transport_combo.setCurrentIndex(1 if self.coordinator.preferences.use_mock_transport else 0)
        self.transport_combo.blockSignals(False)
        self.refresh_dumps()
        self.refresh_logs()

    def refresh_dumps(self) -> None:
        self._dumps = self.coordinator.repository.load_raw_dumps(
            limit=120, errors_only=self.errors_only_switch.isChecked()
        )
        palette = get_palette(self._theme)
        with self.coordinator.layout_manager.suppress():
            self.dumps_table.setSortingEnabled(False)
            self.dumps_table.setRowCount(len(self._dumps))
            mono = QFont("JetBrains Mono")
            mono.setStyleHint(QFont.StyleHint.Monospace)

            for idx, dump in enumerate(self._dumps):
                time_text = dump.captured_at.split(" ")[-1] if dump.captured_at else ""
                time_item = SortableTableWidgetItem(time_text, dump.captured_at or time_text)
                time_item.setFont(mono)
                time_item.setData(_OBJ_ROLE, dump)

                ws_item = SortableTableWidgetItem(dump.wsfunction, dump.wsfunction.lower())
                ws_item.setToolTip(dump.wsfunction)

                mode_item = SortableTableWidgetItem(dump.transport_mode, dump.transport_mode.lower())

                status_item = SortableTableWidgetItem(dump.status, dump.status.lower())
                status_item.setForeground(QColor(palette.error if dump.is_error else palette.success))
                status_item.setToolTip(dump.status)

                lat_item = SortableTableWidgetItem(f"{dump.latency_ms:.1f}", float(dump.latency_ms))
                lat_item.setFont(mono)

                self.dumps_table.setItem(idx, 0, time_item)
                self.dumps_table.setItem(idx, 1, ws_item)
                self.dumps_table.setItem(idx, 2, mode_item)
                self.dumps_table.setItem(idx, 3, status_item)
                self.dumps_table.setItem(idx, 4, lat_item)

            self.dumps_table.setSortingEnabled(True)
        self.coordinator.layout_manager.apply_header_sort("dev_dumps", self.dumps_table)

    def refresh_logs(self) -> None:
        self._logs = self.coordinator.live_repository.load_logs(
            limit=200,
            level=self.log_level.currentText(),
            search=self.log_search.text().strip() or None,
        )
        palette = get_palette(self._theme)
        with self.coordinator.layout_manager.suppress():
            self.logs_table.setSortingEnabled(False)
            self.logs_table.setRowCount(len(self._logs))
            for idx, row in enumerate(self._logs):
                ts_str = str(row.get("timestamp", ""))
                ts_item = SortableTableWidgetItem(ts_str, ts_str)
                ts_item.setData(_OBJ_ROLE, row)

                lvl = str(row.get("level", ""))
                lvl_item = SortableTableWidgetItem(lvl, lvl.lower())
                if lvl in ("ERROR", "CRITICAL"):
                    lvl_item.setForeground(QColor(palette.error))
                elif lvl == "WARNING":
                    lvl_item.setForeground(QColor(palette.warning))
                elif lvl == "DEBUG":
                    lvl_item.setForeground(QColor(palette.muted))

                mod_str = str(row.get("module", ""))
                msg_str = str(row.get("message", ""))
                mod_item = SortableTableWidgetItem(mod_str, mod_str.lower())
                msg_item = SortableTableWidgetItem(msg_str, msg_str.lower())
                msg_item.setToolTip(msg_str)

                self.logs_table.setItem(idx, 0, ts_item)
                self.logs_table.setItem(idx, 1, lvl_item)
                self.logs_table.setItem(idx, 2, mod_item)
                self.logs_table.setItem(idx, 3, msg_item)

            self.logs_table.setSortingEnabled(True)
        self.coordinator.layout_manager.apply_header_sort("dev_logs", self.logs_table)

    def _on_transport_changed(self) -> None:
        use_mock = bool(self.transport_combo.currentData())
        prefs = AppPreferences.from_dict(self.coordinator.preferences.to_dict())
        prefs.use_mock_transport = use_mock
        self.coordinator.update_preferences(prefs)
        mode_name = "Mock API" if use_mock else "Live UNETI"
        self.coordinator.toast_requested.emit("info", f"Transporte cambiado a {mode_name}.")

    def _on_dump_selected(self) -> None:
        row = self.dumps_table.currentRow()
        if row < 0:
            return
        item = self.dumps_table.item(row, 0)
        dump = item.data(_OBJ_ROLE) if item is not None else None
        if isinstance(dump, RawApiDump):
            self.json_viewer.setPlainText(dump.payload_json)

    def _on_log_selected(self) -> None:
        row = self.logs_table.currentRow()
        if row < 0:
            return
        item = self.logs_table.item(row, 0)
        entry = item.data(_OBJ_ROLE) if item is not None else None
        if isinstance(entry, dict):
            detail = (
                f"Logger: {entry.get('logger_name')} · {entry.get('func_name')}:L{entry.get('line_no')}\n"
                f"{entry.get('message')}"
            )
            if entry.get("exception"):
                detail += f"\n\nException:\n{entry['exception']}"
            self.log_detail.setPlainText(detail)

    def _copy_selected_dump(self) -> None:
        text = self.json_viewer.toPlainText()
        if text:
            QGuiApplication.clipboard().setText(text)
            self.coordinator.toast_requested.emit("success", "JSON copiado al portapapeles.")

    def _export_selected_dump(self) -> None:
        text = self.json_viewer.toPlainText()
        if not text:
            self.coordinator.toast_requested.emit("warning", "Seleccione un registro antes de exportar.")
            return
        file_path, _ = QFileDialog.getSaveFileName(
            self, "Exportar Respuesta JSON", "moodle_dump.json", "JSON (*.json)"
        )
        if file_path:
            Path(file_path).write_text(text, encoding="utf-8")
            self.coordinator.toast_requested.emit("success", f"Dump guardado en {file_path}")

    def _export_all_dumps(self) -> None:
        if not self._dumps:
            self.coordinator.toast_requested.emit("warning", "No hay respuestas API capturadas para exportar.")
            return
        default_name = f"moodle_dumps_bundle_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
        file_path, _ = QFileDialog.getSaveFileName(
            self, "Exportar Todas las Respuestas JSON", default_name, "JSON (*.json)"
        )
        if not file_path:
            return
        entries = []
        for dump in self._dumps:
            try:
                parsed_payload = json.loads(dump.payload_json)
            except json.JSONDecodeError:
                parsed_payload = dump.payload_json
            entries.append(
                {
                    "id": dump.id,
                    "captured_at": dump.captured_at,
                    "wsfunction": dump.wsfunction,
                    "transport_mode": dump.transport_mode,
                    "status": dump.status,
                    "latency_ms": dump.latency_ms,
                    "is_error": dump.is_error,
                    "payload": parsed_payload,
                }
            )
        bundle = {
            "exported_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "transport_mode": "mock" if self.coordinator.preferences.use_mock_transport else "live",
            "total": len(entries),
            "responses": entries,
        }
        Path(file_path).write_text(json.dumps(bundle, indent=2, ensure_ascii=False), encoding="utf-8")
        self.coordinator.toast_requested.emit(
            "success", f"{len(entries)} respuesta(s) exportadas en {file_path}"
        )

    def _clear_dumps(self) -> None:
        if not self._dumps:
            self.coordinator.toast_requested.emit("info", "No hay dumps registrados para limpiar.")
            return
        reply = QMessageBox.question(
            self,
            "Confirmar limpieza",
            "¿Está seguro de que desea eliminar los dumps de API mostrados?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        self.coordinator.claim_leadership()
        target_repo = self.coordinator.active_repository
        backup = list(self._dumps)
        target_repo.clear_raw_dumps()
        self.json_viewer.clear()
        self.refresh_dumps()
        self.coordinator.request_undo_toast(
            "Dumps de API eliminados.",
            lambda b=backup, r=target_repo: self._undo_clear_dumps(b, r),
        )

    def _undo_clear_dumps(self, backup: List[RawApiDump], target_repo) -> None:
        self.coordinator.claim_leadership()
        target_repo.restore_raw_dumps(backup)
        self.refresh_dumps()
        self.coordinator.toast_requested.emit("success", "Dumps de API restaurados.")
