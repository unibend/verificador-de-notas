"""Decluttered sub-tabbed Settings view (Cuenta, Sincronización, Avanzado) with ToggleSwitches."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ... import __version__
from ...core.desktop_integration import (
    get_install_status,
    install_desktop_app,
    set_autostart,
    uninstall_desktop_app,
)
from ...core.models import AppPreferences, grades_to_csv_string
from ...core.sound_engine import (
    PRESET_MELODIES,
    import_custom_melody,
    sample_json_melody_text,
)
from ...core.updater import UpdateCheckResult
from ..sync_coordinator import SyncCoordinator
from ..widgets import FlowLayout, ToggleSwitch


class SettingsView(QWidget):
    """Organized settings split into Cuenta, Sincronización, and Avanzado sub-tabs."""

    def __init__(self, coordinator: SyncCoordinator, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.coordinator = coordinator
        self._loading = False
        self._build_ui()
        self.refresh()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(12)

        self.tabs = QTabWidget()
        self.tabs.setUsesScrollButtons(True)
        self._tab_indices = {
            "account": self.tabs.addTab(self._build_account_tab(), "Cuenta"),
            "sync": self.tabs.addTab(self._build_sync_tab(), "Sincronización"),
            "app": self.tabs.addTab(self._build_app_tab(), "Aplicación"),
            "advanced": self.tabs.addTab(self._build_advanced_tab(), "Avanzado"),
        }
        root.addWidget(self.tabs)

        self.coordinator.update_check_started.connect(self._on_update_check_started)
        self.coordinator.update_check_finished.connect(self._on_update_check_finished)
        self.coordinator.ota_download_progress.connect(self._on_ota_progress)
        self.coordinator.ota_finished.connect(self._on_ota_finished)

    def open_subtab(self, key: str) -> None:
        idx = self._tab_indices.get(key)
        if idx is not None:
            self.tabs.setCurrentIndex(idx)

    def _wrap_scroll(self, inner: QWidget) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(inner)
        return scroll

    def _build_account_tab(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(16, 16, 16, 16)
        lay.setSpacing(14)

        account_card = QFrame()
        account_card.setObjectName("Card")
        acc_lay = QVBoxLayout(account_card)
        acc_lay.setContentsMargins(20, 18, 20, 18)
        acc_lay.setSpacing(12)

        title = QLabel("Cuenta Campus Virtual UNETI")
        title.setObjectName("SectionTitle")
        acc_lay.addWidget(title)

        self.account_status_label = QLabel("")
        self.account_status_label.setObjectName("MutedText")
        self.account_status_label.setWordWrap(True)
        acc_lay.addWidget(self.account_status_label)

        self.login_form = QWidget()
        form_lay = QVBoxLayout(self.login_form)
        form_lay.setContentsMargins(0, 4, 0, 0)
        form_lay.setSpacing(8)

        self.username_input = QLineEdit()
        self.username_input.setPlaceholderText("Usuario de Moodle UNETI")
        self.password_input = QLineEdit()
        self.password_input.setPlaceholderText("Contraseña")
        self.password_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.password_input.returnPressed.connect(self._handle_login)

        form_lay.addWidget(QLabel("Usuario"))
        form_lay.addWidget(self.username_input)
        form_lay.addWidget(QLabel("Contraseña"))
        form_lay.addWidget(self.password_input)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        self.login_btn = QPushButton("Iniciar Sesión")
        self.login_btn.setObjectName("PrimaryBtn")
        self.login_btn.clicked.connect(self._handle_login)
        btn_row.addWidget(self.login_btn)

        self.demo_btn = QPushButton("Probar con Datos Mock")
        self.demo_btn.clicked.connect(self.coordinator.login_mock_demo)
        btn_row.addWidget(self.demo_btn)
        btn_row.addStretch()
        form_lay.addLayout(btn_row)
        acc_lay.addWidget(self.login_form)

        self.logout_row = QWidget()
        out_lay = QHBoxLayout(self.logout_row)
        out_lay.setContentsMargins(0, 4, 0, 0)
        self.logout_btn = QPushButton("Cerrar Sesión")
        self.logout_btn.setObjectName("DangerBtn")
        self.logout_btn.clicked.connect(self._confirm_logout)
        out_lay.addWidget(self.logout_btn)
        out_lay.addStretch()
        acc_lay.addWidget(self.logout_row)

        lay.addWidget(account_card)
        lay.addStretch()
        return self._wrap_scroll(page)

    def _build_sync_tab(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(16, 16, 16, 16)
        lay.setSpacing(16)

        # Card 1: Automatic Sync & Interval
        sync_card = QFrame()
        sync_card.setObjectName("Card")
        sync_lay = QVBoxLayout(sync_card)
        sync_lay.setContentsMargins(20, 18, 20, 18)
        sync_lay.setSpacing(14)

        sync_title = QLabel("Verificación Automática")
        sync_title.setObjectName("SectionTitle")
        sync_lay.addWidget(sync_title)

        auto_row = QHBoxLayout()
        auto_text = QVBoxLayout()
        auto_text.setSpacing(2)
        auto_lbl = QLabel("Monitoreo periódico en segundo plano")
        auto_lbl.setStyleSheet("font-weight: 600;")
        auto_desc = QLabel("Consulta automáticamente UNETI en el intervalo configurado y avisa si hay cambios.")
        auto_desc.setObjectName("MutedText")
        auto_desc.setWordWrap(True)
        auto_text.addWidget(auto_lbl)
        auto_text.addWidget(auto_desc)
        auto_row.addLayout(auto_text, stretch=1)

        self.auto_sync_switch = ToggleSwitch(self.coordinator.preferences.theme)
        self.auto_sync_switch.toggled.connect(self._save_preferences)
        auto_row.addWidget(self.auto_sync_switch)
        sync_lay.addLayout(auto_row)

        interval_row = QHBoxLayout()
        interval_row.addWidget(QLabel("Intervalo de verificación (minutos):"))
        self.interval_spin = QSpinBox()
        self.interval_spin.setRange(1, 1440)
        self.interval_spin.setFixedWidth(110)
        self.interval_spin.valueChanged.connect(self._save_preferences)
        interval_row.addWidget(self.interval_spin)
        interval_row.addStretch()
        sync_lay.addLayout(interval_row)

        lay.addWidget(sync_card)

        # Card 2: Submitted Assignments Visibility & Notifications
        prefs_card = QFrame()
        prefs_card.setObjectName("Card")
        prefs_lay = QVBoxLayout(prefs_card)
        prefs_lay.setContentsMargins(20, 18, 20, 18)
        prefs_lay.setSpacing(14)

        prefs_title = QLabel("Lista de Entregas y Notificaciones")
        prefs_title.setObjectName("SectionTitle")
        prefs_lay.addWidget(prefs_title)

        sub_row = QHBoxLayout()
        sub_text = QVBoxLayout()
        sub_text.setSpacing(2)
        sub_lbl = QLabel("Mostrar entregas ya realizadas en la lista")
        sub_lbl.setStyleSheet("font-weight: 600;")
        sub_desc = QLabel(
            "Si se desactiva, las tareas con envío registrado se ocultan de la lista de Entregas y Eventos, "
            "pero seguirás recibiendo notificaciones si cambia su fecha o estado."
        )
        sub_desc.setObjectName("MutedText")
        sub_desc.setWordWrap(True)
        sub_text.addWidget(sub_lbl)
        sub_text.addWidget(sub_desc)
        sub_row.addLayout(sub_text, stretch=1)

        self.show_submitted_switch = ToggleSwitch(self.coordinator.preferences.theme)
        self.show_submitted_switch.toggled.connect(self._save_preferences)
        sub_row.addWidget(self.show_submitted_switch)
        prefs_lay.addLayout(sub_row)

        grade_row = QHBoxLayout()
        grade_text = QVBoxLayout()
        grade_text.setSpacing(2)
        grade_lbl = QLabel("Notificar calificaciones y cambios en cursos")
        grade_lbl.setStyleSheet("font-weight: 600;")
        grade_desc = QLabel(
            "Avisa cuando se publique una nota nueva, cambie una calificación o se actualice un enlace de grupo."
        )
        grade_desc.setObjectName("MutedText")
        grade_desc.setWordWrap(True)
        grade_text.addWidget(grade_lbl)
        grade_text.addWidget(grade_desc)
        grade_row.addLayout(grade_text, stretch=1)

        self.notify_grades_switch = ToggleSwitch(self.coordinator.preferences.theme)
        self.notify_grades_switch.toggled.connect(self._save_preferences)
        grade_row.addWidget(self.notify_grades_switch)
        prefs_lay.addLayout(grade_row)

        ev_row = QHBoxLayout()
        ev_text = QVBoxLayout()
        ev_text.setSpacing(2)
        ev_lbl = QLabel("Notificar entregas, eventos y cambios de fecha")
        ev_lbl.setStyleSheet("font-weight: 600;")
        ev_desc = QLabel(
            "Emite alertas cuando aparezca una actividad nueva o cambie la fecha de cierre de cualquier entrega."
        )
        ev_desc.setObjectName("MutedText")
        ev_desc.setWordWrap(True)
        ev_text.addWidget(ev_lbl)
        ev_text.addWidget(ev_desc)
        ev_row.addLayout(ev_text, stretch=1)

        self.notify_events_switch = ToggleSwitch(self.coordinator.preferences.theme)
        self.notify_events_switch.toggled.connect(self._save_preferences)
        ev_row.addWidget(self.notify_events_switch)
        prefs_lay.addLayout(ev_row)

        lay.addWidget(prefs_card)

        # Card 3: Sound & Chime Synthesizer
        sound_card = QFrame()
        sound_card.setObjectName("Card")
        sound_lay = QVBoxLayout(sound_card)
        sound_lay.setContentsMargins(20, 18, 20, 18)
        sound_lay.setSpacing(14)

        sound_title = QLabel("Sonido y Melodía de Alerta")
        sound_title.setObjectName("SectionTitle")
        sound_lay.addWidget(sound_title)

        snd_toggle_row = QHBoxLayout()
        snd_text = QVBoxLayout()
        snd_text.setSpacing(2)
        snd_lbl = QLabel("Reproducir timbre al detectar cambios")
        snd_lbl.setStyleSheet("font-weight: 600;")
        snd_desc = QLabel(
            "Emite una campanilla sintetizada estilo electrodoméstico o su propia melodía importada (.wav, .mid, .json)."
        )
        snd_desc.setObjectName("MutedText")
        snd_desc.setWordWrap(True)
        snd_text.addWidget(snd_lbl)
        snd_text.addWidget(snd_desc)
        snd_toggle_row.addLayout(snd_text, stretch=1)

        self.sound_enabled_switch = ToggleSwitch(self.coordinator.preferences.theme)
        self.sound_enabled_switch.toggled.connect(self._save_preferences)
        snd_toggle_row.addWidget(self.sound_enabled_switch)
        sound_lay.addLayout(snd_toggle_row)

        preset_host = QWidget()
        preset_flow = FlowLayout(preset_host, margin=0, h_spacing=10, v_spacing=8)
        preset_flow.addWidget(QLabel("Melodía:"))
        self.sound_preset_combo = QComboBox()
        self.sound_preset_combo.setMinimumWidth(220)
        for pid, meta in PRESET_MELODIES.items():
            self.sound_preset_combo.addItem(meta["label"], userData=pid)
        self.sound_preset_combo.currentIndexChanged.connect(self._save_preferences)
        preset_flow.addWidget(self.sound_preset_combo)

        vol_wrap = QWidget()
        vol_lay = QHBoxLayout(vol_wrap)
        vol_lay.setContentsMargins(0, 0, 0, 0)
        vol_lay.setSpacing(8)
        vol_lay.addWidget(QLabel("Volumen:"))
        self.volume_slider = QSlider(Qt.Orientation.Horizontal)
        self.volume_slider.setRange(0, 100)
        self.volume_slider.setFixedWidth(120)
        self.volume_slider.valueChanged.connect(self._on_volume_changed)
        self.volume_slider.sliderReleased.connect(self._save_preferences)
        vol_lay.addWidget(self.volume_slider)
        self.volume_label = QLabel("80%")
        self.volume_label.setProperty("mono", True)
        self.volume_label.setFixedWidth(40)
        vol_lay.addWidget(self.volume_label)
        preset_flow.addWidget(vol_wrap)
        sound_lay.addWidget(preset_host)

        self.custom_sound_label = QLabel("")
        self.custom_sound_label.setObjectName("MutedText")
        self.custom_sound_label.setWordWrap(True)
        self.custom_sound_label.hide()
        sound_lay.addWidget(self.custom_sound_label)

        snd_btn_host = QWidget()
        snd_btn_flow = FlowLayout(snd_btn_host, margin=0, h_spacing=10, v_spacing=8)
        test_snd_btn = QPushButton("Probar Alerta y Sonido")
        test_snd_btn.setObjectName("PrimaryBtn")
        test_snd_btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        test_snd_btn.clicked.connect(self.coordinator.test_notification_and_sound)
        snd_btn_flow.addWidget(test_snd_btn)

        import_snd_btn = QPushButton("Importar Melodía (.wav / .mid / .json)")
        import_snd_btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        import_snd_btn.clicked.connect(self._import_custom_sound)
        snd_btn_flow.addWidget(import_snd_btn)

        template_btn = QPushButton("Plantilla JSON")
        template_btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        template_btn.clicked.connect(self._save_json_template)
        snd_btn_flow.addWidget(template_btn)
        sound_lay.addWidget(snd_btn_host)

        lay.addWidget(sound_card)
        lay.addStretch()
        return self._wrap_scroll(page)

    def _build_app_tab(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(16, 16, 16, 16)
        lay.setSpacing(16)

        # Card 1: Per-User Desktop Installation
        install_card = QFrame()
        install_card.setObjectName("Card")
        inst_lay = QVBoxLayout(install_card)
        inst_lay.setContentsMargins(20, 18, 20, 18)
        inst_lay.setSpacing(12)

        inst_title = QLabel("Instalación en el Equipo")
        inst_title.setObjectName("SectionTitle")
        inst_lay.addWidget(inst_title)

        self.install_status_label = QLabel("")
        self.install_status_label.setObjectName("MutedText")
        self.install_status_label.setWordWrap(True)
        inst_lay.addWidget(self.install_status_label)

        inst_btn_host = QWidget()
        inst_btn_flow = FlowLayout(inst_btn_host, margin=0, h_spacing=10, v_spacing=8)
        self.install_btn = QPushButton("Instalar en el equipo")
        self.install_btn.setObjectName("PrimaryBtn")
        self.install_btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.install_btn.clicked.connect(self._handle_install_app)
        inst_btn_flow.addWidget(self.install_btn)

        self.uninstall_btn = QPushButton("Desinstalar del equipo")
        self.uninstall_btn.setObjectName("DangerBtn")
        self.uninstall_btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.uninstall_btn.clicked.connect(self._handle_uninstall_app)
        inst_btn_flow.addWidget(self.uninstall_btn)
        inst_lay.addWidget(inst_btn_host)
        lay.addWidget(install_card)

        # Card 2: Auto-Start & System Tray
        startup_card = QFrame()
        startup_card.setObjectName("Card")
        st_lay = QVBoxLayout(startup_card)
        st_lay.setContentsMargins(20, 18, 20, 18)
        st_lay.setSpacing(14)

        st_title = QLabel("Inicio Automático y Bandeja")
        st_title.setObjectName("SectionTitle")
        st_lay.addWidget(st_title)

        autostart_row = QHBoxLayout()
        autostart_text = QVBoxLayout()
        autostart_text.setSpacing(2)
        autostart_lbl = QLabel("Iniciar automáticamente con el sistema")
        autostart_lbl.setStyleSheet("font-weight: 600;")
        self.autostart_desc_label = QLabel(
            "Requiere instalar la aplicación primero. Espera 60 segundos tras iniciar sesión antes de verificar."
        )
        self.autostart_desc_label.setObjectName("MutedText")
        self.autostart_desc_label.setWordWrap(True)
        autostart_text.addWidget(autostart_lbl)
        autostart_text.addWidget(self.autostart_desc_label)
        autostart_row.addLayout(autostart_text, stretch=1)

        self.autostart_switch = ToggleSwitch(self.coordinator.preferences.theme)
        self.autostart_switch.toggled.connect(self._on_autostart_toggled)
        autostart_row.addWidget(self.autostart_switch)
        st_lay.addLayout(autostart_row)

        min_row = QHBoxLayout()
        min_text = QVBoxLayout()
        min_text.setSpacing(2)
        min_lbl = QLabel("Iniciar minimizado en la bandeja al arrancar")
        min_lbl.setStyleSheet("font-weight: 600;")
        min_desc = QLabel(
            "Al encender el equipo se inicia oculto en la bandeja del sistema. "
            "Al abrirlo desde el menú de aplicaciones se mostrará la ventana normalmente."
        )
        min_desc.setObjectName("MutedText")
        min_desc.setWordWrap(True)
        min_text.addWidget(min_lbl)
        min_text.addWidget(min_desc)
        min_row.addLayout(min_text, stretch=1)

        self.start_minimized_switch = ToggleSwitch(self.coordinator.preferences.theme)
        self.start_minimized_switch.toggled.connect(self._on_start_minimized_toggled)
        min_row.addWidget(self.start_minimized_switch)
        st_lay.addLayout(min_row)
        lay.addWidget(startup_card)

        # Card 3: GitHub Releases OTA Updates
        upd_card = QFrame()
        upd_card.setObjectName("Card")
        upd_lay = QVBoxLayout(upd_card)
        upd_lay.setContentsMargins(20, 18, 20, 18)
        upd_lay.setSpacing(12)

        upd_title = QLabel("Actualizaciones (GitHub Releases)")
        upd_title.setObjectName("SectionTitle")
        upd_lay.addWidget(upd_title)

        self.update_status_label = QLabel(f"Versión actual: v{__version__}")
        self.update_status_label.setObjectName("MutedText")
        self.update_status_label.setWordWrap(True)
        upd_lay.addWidget(self.update_status_label)

        auto_upd_row = QHBoxLayout()
        auto_upd_text = QVBoxLayout()
        auto_upd_text.setSpacing(2)
        auto_upd_lbl = QLabel("Buscar actualizaciones al iniciar")
        auto_upd_lbl.setStyleSheet("font-weight: 600;")
        auto_upd_desc = QLabel(
            "Comprueba en segundo plano si existe una nueva versión oficial en GitHub."
        )
        auto_upd_desc.setObjectName("MutedText")
        auto_upd_desc.setWordWrap(True)
        auto_upd_text.addWidget(auto_upd_lbl)
        auto_upd_text.addWidget(auto_upd_desc)
        auto_upd_row.addLayout(auto_upd_text, stretch=1)

        self.auto_check_updates_switch = ToggleSwitch(self.coordinator.preferences.theme)
        self.auto_check_updates_switch.toggled.connect(self._save_preferences)
        auto_upd_row.addWidget(self.auto_check_updates_switch)
        upd_lay.addLayout(auto_upd_row)

        self.ota_progress_bar = QProgressBar()
        self.ota_progress_bar.setRange(0, 100)
        self.ota_progress_bar.hide()
        upd_lay.addWidget(self.ota_progress_bar)

        upd_btn_host = QWidget()
        upd_btn_flow = FlowLayout(upd_btn_host, margin=0, h_spacing=10, v_spacing=8)
        self.check_updates_btn = QPushButton("Buscar actualizaciones")
        self.check_updates_btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.check_updates_btn.clicked.connect(lambda: self.coordinator.check_for_updates(manual=True))
        upd_btn_flow.addWidget(self.check_updates_btn)

        self.apply_ota_btn = QPushButton("Actualizar ahora")
        self.apply_ota_btn.setObjectName("PrimaryBtn")
        self.apply_ota_btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.apply_ota_btn.clicked.connect(lambda: self.coordinator.start_ota_update())
        self.apply_ota_btn.hide()
        upd_btn_flow.addWidget(self.apply_ota_btn)
        upd_lay.addWidget(upd_btn_host)

        lay.addWidget(upd_card)
        lay.addStretch()
        return self._wrap_scroll(page)

    def _build_advanced_tab(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(16, 16, 16, 16)
        lay.setSpacing(16)

        # Appearance Card
        theme_card = QFrame()
        theme_card.setObjectName("Card")
        theme_lay = QVBoxLayout(theme_card)
        theme_lay.setContentsMargins(20, 18, 20, 18)
        theme_lay.setSpacing(12)

        theme_title = QLabel("Apariencia")
        theme_title.setObjectName("SectionTitle")
        theme_lay.addWidget(theme_title)

        theme_row = QHBoxLayout()
        theme_text = QVBoxLayout()
        theme_text.setSpacing(2)
        theme_lbl = QLabel("Tema de interfaz")
        theme_lbl.setStyleSheet("font-weight: 600;")
        self.theme_desc_label = QLabel("Tema actual: Oscuro moderno")
        self.theme_desc_label.setObjectName("MutedText")
        self.theme_desc_label.setWordWrap(True)
        theme_text.addWidget(theme_lbl)
        theme_text.addWidget(self.theme_desc_label)
        theme_row.addLayout(theme_text, stretch=1)

        self.theme_btn = QPushButton("Cambiar a Tema Claro")
        self.theme_btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.theme_btn.clicked.connect(self.coordinator.toggle_theme)
        theme_row.addWidget(self.theme_btn)
        theme_lay.addLayout(theme_row)
        lay.addWidget(theme_card)

        # Isolated Developer Mode Card
        dev_card = QFrame()
        dev_card.setObjectName("Card")
        dev_lay = QVBoxLayout(dev_card)
        dev_lay.setContentsMargins(20, 18, 20, 18)
        dev_lay.setSpacing(10)

        dev_title = QLabel("Modo Desarrollador")
        dev_title.setObjectName("SectionTitle")
        dev_lay.addWidget(dev_title)

        dev_row = QHBoxLayout()
        dev_text = QVBoxLayout()
        dev_text.setSpacing(2)
        dev_lbl = QLabel("Habilitar pestaña de diagnóstico y API")
        dev_lbl.setStyleSheet("font-weight: 600;")
        dev_desc = QLabel(
            "Muestra el inspector de respuestas JSON crudas, simulador Mock API aislado y registros del sistema."
        )
        dev_desc.setObjectName("MutedText")
        dev_desc.setWordWrap(True)
        dev_text.addWidget(dev_lbl)
        dev_text.addWidget(dev_desc)
        dev_row.addLayout(dev_text, stretch=1)

        self.dev_mode_switch = ToggleSwitch(self.coordinator.preferences.theme)
        self.dev_mode_switch.toggled.connect(self._save_preferences)
        dev_row.addWidget(self.dev_mode_switch)
        dev_lay.addLayout(dev_row)

        lay.addWidget(dev_card)

        # Data & Export Card (moved from Grades view)
        export_card = QFrame()
        export_card.setObjectName("Card")
        export_lay = QVBoxLayout(export_card)
        export_lay.setContentsMargins(20, 18, 20, 18)
        export_lay.setSpacing(10)

        export_title = QLabel("Datos y Exportación")
        export_title.setObjectName("SectionTitle")
        export_lay.addWidget(export_title)

        export_desc = QLabel(
            "Exporte todas las calificaciones sincronizadas actualmente a un archivo CSV compatible con hojas de cálculo."
        )
        export_desc.setObjectName("MutedText")
        export_desc.setWordWrap(True)
        export_lay.addWidget(export_desc)

        export_btn_row = QHBoxLayout()
        self.export_grades_btn = QPushButton("Exportar Calificaciones (CSV)")
        self.export_grades_btn.clicked.connect(self._export_grades_csv)
        export_btn_row.addWidget(self.export_grades_btn)
        export_btn_row.addStretch()
        export_lay.addLayout(export_btn_row)

        lay.addWidget(export_card)
        lay.addStretch()
        return self._wrap_scroll(page)

    def apply_theme(self, theme_name: str) -> None:
        self.auto_sync_switch.apply_theme(theme_name)
        self.show_submitted_switch.apply_theme(theme_name)
        self.notify_grades_switch.apply_theme(theme_name)
        self.notify_events_switch.apply_theme(theme_name)
        self.sound_enabled_switch.apply_theme(theme_name)
        self.autostart_switch.apply_theme(theme_name)
        self.start_minimized_switch.apply_theme(theme_name)
        self.auto_check_updates_switch.apply_theme(theme_name)
        self.dev_mode_switch.apply_theme(theme_name)
        if theme_name == "light":
            self.theme_desc_label.setText("Tema actual: Claro")
            self.theme_btn.setText("Cambiar a Tema Oscuro")
        else:
            self.theme_desc_label.setText("Tema actual: Oscuro moderno")
            self.theme_btn.setText("Cambiar a Tema Claro")

    def _sync_sound_combo(self, prefs: AppPreferences) -> None:
        self.sound_preset_combo.blockSignals(True)
        self.sound_preset_combo.clear()
        for pid, meta in PRESET_MELODIES.items():
            self.sound_preset_combo.addItem(meta["label"], userData=pid)
        has_custom = bool(prefs.custom_sound_path and Path(prefs.custom_sound_path).exists())
        if has_custom:
            custom_name = Path(prefs.custom_sound_path).name
            self.sound_preset_combo.addItem(f"Personalizada ({custom_name})", userData="custom")
            self.custom_sound_label.setText(f"Melodía importada activa: {prefs.custom_sound_path}")
            self.custom_sound_label.show()
        else:
            self.custom_sound_label.hide()

        idx = self.sound_preset_combo.findData(prefs.sound_preset_id)
        self.sound_preset_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.sound_preset_combo.blockSignals(False)

    def _refresh_desktop_integration_ui(self) -> None:
        status = get_install_status()
        pkg = status.package_info

        if not pkg.is_portable:
            self.install_status_label.setText(
                "Ejecutándose desde código fuente. Empaquete la aplicación o use una versión descargada para instalarla."
            )
            self.install_btn.setEnabled(False)
            self.install_btn.setText("Instalar en el equipo")
            self.uninstall_btn.setVisible(status.is_installed)
        elif status.running_from_installed:
            self.install_status_label.setText(
                f"Instalada correctamente en el sistema:\n{status.paths.installed_binary}"
            )
            self.install_btn.setEnabled(True)
            self.install_btn.setText("Reparar acceso directo")
            self.uninstall_btn.setVisible(True)
        elif status.is_installed and status.needs_install_update:
            self.install_status_label.setText(
                f"Hay una copia instalada diferente en:\n{status.paths.installed_binary}\n"
                "Puede actualizarla usando este archivo sin borrar su descarga original."
            )
            self.install_btn.setEnabled(True)
            self.install_btn.setText("Actualizar copia instalada")
            self.uninstall_btn.setVisible(True)
        elif status.is_installed:
            self.install_status_label.setText(
                f"Ya existe una instalación idéntica en:\n{status.paths.installed_binary}"
            )
            self.install_btn.setEnabled(True)
            self.install_btn.setText("Reinstalar acceso directo")
            self.uninstall_btn.setVisible(True)
        else:
            self.install_status_label.setText(
                "Modo portátil: al instalar, se copiará la aplicación al sistema sin eliminar el archivo descargado "
                "y se agregará el acceso directo al menú de aplicaciones."
            )
            self.install_btn.setEnabled(True)
            self.install_btn.setText("Instalar en el equipo")
            self.uninstall_btn.setVisible(False)

        self.autostart_switch.blockSignals(True)
        self.autostart_switch.setEnabled(status.is_installed)
        self.autostart_switch.setChecked(status.autostart_enabled)
        self.autostart_switch.blockSignals(False)

        self.start_minimized_switch.blockSignals(True)
        self.start_minimized_switch.setEnabled(status.is_installed)
        self.start_minimized_switch.setChecked(self.coordinator.preferences.start_minimized_to_tray)
        self.start_minimized_switch.blockSignals(False)

        if status.is_installed:
            self.autostart_desc_label.setText(
                "Inicia Verificador de Notas al encender el equipo y espera 60s antes de la primera verificación "
                "(o de inmediato si abres la ventana)."
            )
        else:
            self.autostart_desc_label.setText(
                "Instala la aplicación en el equipo primero para habilitar el inicio automático."
            )

        latest = self.coordinator.latest_update_result
        if latest and latest.success and latest.update_available:
            self.update_status_label.setText(
                f"Versión actual: v{__version__}  ·  Nueva versión disponible: v{latest.latest_version}"
            )
            self.apply_ota_btn.setText(
                f"Actualizar ahora (v{latest.latest_version})"
                if latest.can_apply_ota
                else f"Abrir descarga (v{latest.latest_version})"
            )
            self.apply_ota_btn.show()
        elif latest and latest.success:
            self.update_status_label.setText(f"Versión actual: v{__version__}  ·  Al día")
            self.apply_ota_btn.hide()
        else:
            self.update_status_label.setText(f"Versión actual: v{__version__}")
            self.apply_ota_btn.hide()

    def refresh(self) -> None:
        self._loading = True
        try:
            prefs = self.coordinator.preferences
            is_auth = self.coordinator.is_authenticated()

            if is_auth:
                if prefs.use_mock_transport:
                    self.account_status_label.setText(
                        "Sesión activa en Modo Mock (base de datos aislada; sus datos reales no se modifican)."
                    )
                else:
                    self.account_status_label.setText(
                        f"Sesión activa: {prefs.active_username or 'Usuario'}  ·  Transporte: Servidor UNETI"
                    )
                self.login_form.hide()
                self.logout_row.show()
            else:
                self.account_status_label.setText(
                    "No hay sesión iniciada. Ingrese sus credenciales de UNETI o pruebe en Modo Mock."
                )
                self.login_form.show()
                self.logout_row.hide()

            self.auto_sync_switch.setChecked(prefs.auto_sync_enabled)
            self.interval_spin.setValue(prefs.sync_interval_minutes)
            self.show_submitted_switch.setChecked(prefs.show_submitted_assignments)
            self.notify_grades_switch.setChecked(prefs.notify_grades)
            self.notify_events_switch.setChecked(prefs.notify_events)
            self.sound_enabled_switch.setChecked(prefs.sound_enabled)
            self.volume_slider.setValue(prefs.sound_volume)
            self.volume_label.setText(f"{prefs.sound_volume}%")
            self._sync_sound_combo(prefs)
            self.auto_check_updates_switch.setChecked(prefs.auto_check_updates)
            self.dev_mode_switch.setChecked(prefs.developer_mode)
            self.apply_theme(prefs.theme)
            self._refresh_desktop_integration_ui()
        finally:
            self._loading = False

    def _on_volume_changed(self, value: int) -> None:
        self.volume_label.setText(f"{value}%")
        if not self._loading and not self.volume_slider.isSliderDown():
            self._save_preferences()

    def _import_custom_sound(self) -> None:
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "Importar Melodía de Notificación",
            "",
            "Audio o Melodías (*.wav *.ogg *.mp3 *.flac *.mid *.midi *.json)",
        )
        if not file_path:
            return
        try:
            dest = import_custom_melody(file_path, volume=self.volume_slider.value())
        except ValueError as exc:
            self.coordinator.toast_requested.emit("error", str(exc))
            return

        current = AppPreferences.from_dict(self.coordinator.preferences.to_dict())
        current.sound_enabled = True
        current.sound_preset_id = "custom"
        current.custom_sound_path = str(dest)
        self.coordinator.update_preferences(current)
        self.coordinator.notifications.play_chime(current)
        self.coordinator.toast_requested.emit("success", f"Melodía importada: {Path(file_path).name}")

    def _save_json_template(self) -> None:
        out_path, _ = QFileDialog.getSaveFileName(
            self,
            "Guardar Plantilla de Melodía JSON",
            "melodia_uneti.json",
            "JSON (*.json)",
        )
        if out_path:
            Path(out_path).write_text(sample_json_melody_text(), encoding="utf-8")
            self.coordinator.toast_requested.emit("success", f"Plantilla guardada en {out_path}")

    def _handle_login(self) -> None:
        ok, message = self.coordinator.login(self.username_input.text(), self.password_input.text())
        if ok:
            self.password_input.clear()
            self.refresh()
            self.coordinator.trigger_sync(is_background=False)
        else:
            self.coordinator.toast_requested.emit("error", message)

    def _confirm_logout(self) -> None:
        reply = QMessageBox.question(
            self,
            "Confirmar cierre de sesión",
            "¿Está seguro de que desea cerrar sesión? Se eliminará el token guardado y los datos locales en caché.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self.coordinator.logout()

    def _export_grades_csv(self) -> None:
        grades = self.coordinator.repository.load_grades()
        if not grades:
            self.coordinator.toast_requested.emit("warning", "No hay calificaciones para exportar.")
            return

        default_name = f"calificaciones_uneti_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
        file_path, _ = QFileDialog.getSaveFileName(
            self, "Exportar calificaciones a CSV", default_name, "Archivos CSV (*.csv)"
        )
        if not file_path:
            return
        try:
            Path(file_path).write_text(grades_to_csv_string(grades), encoding="utf-8")
            self.coordinator.toast_requested.emit("success", f"CSV guardado en {file_path}")
        except OSError as exc:
            self.coordinator.toast_requested.emit("error", f"No se pudo guardar el CSV: {exc}")

    def _handle_install_app(self) -> None:
        import sys

        root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[3]))
        try:
            status = install_desktop_app(root)
            self._refresh_desktop_integration_ui()
            self.coordinator.toast_requested.emit(
                "success",
                f"Aplicación instalada en {status.paths.installed_binary}. Acceso directo creado en el menú.",
            )
        except Exception as exc:
            self.coordinator.toast_requested.emit("error", f"No se pudo completar la instalación: {exc}")

    def _handle_uninstall_app(self) -> None:
        reply = QMessageBox.question(
            self,
            "Confirmar desinstalación",
            "¿Desea quitar el acceso directo, el inicio automático y la copia instalada del sistema? "
            "Sus credenciales y base de datos local se conservarán.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        try:
            uninstall_desktop_app()
            current = AppPreferences.from_dict(self.coordinator.preferences.to_dict())
            current.auto_start_enabled = False
            self.coordinator.update_preferences(current)
            self._refresh_desktop_integration_ui()
            self.coordinator.toast_requested.emit("info", "Aplicación desinstalada del equipo.")
        except Exception as exc:
            self.coordinator.toast_requested.emit("error", f"No se pudo desinstalar: {exc}")

    def _on_autostart_toggled(self, checked: bool) -> None:
        if self._loading:
            return
        try:
            set_autostart(checked, minimized=self.start_minimized_switch.isChecked())
            self._save_preferences()
            msg = "Inicio automático activado." if checked else "Inicio automático desactivado."
            self.coordinator.toast_requested.emit("success", msg)
        except Exception as exc:
            self.coordinator.toast_requested.emit("error", str(exc))
            self._refresh_desktop_integration_ui()

    def _on_start_minimized_toggled(self, checked: bool) -> None:
        if self._loading:
            return
        self._save_preferences()
        if self.autostart_switch.isChecked():
            try:
                set_autostart(True, minimized=checked)
            except Exception as exc:
                self.coordinator.toast_requested.emit("error", str(exc))

    def _on_update_check_started(self, manual: bool) -> None:
        if manual:
            self.check_updates_btn.setEnabled(False)
            self.check_updates_btn.setText("Buscando...")

    def _on_update_check_finished(self, result: UpdateCheckResult, _manual: bool) -> None:
        self.check_updates_btn.setEnabled(True)
        self.check_updates_btn.setText("Buscar actualizaciones")
        self._refresh_desktop_integration_ui()
        if not result.success and _manual:
            self.update_status_label.setText(f"Versión actual: v{__version__}  ·  {result.error_message}")

    def _on_ota_progress(self, downloaded: int, total: int) -> None:
        self.apply_ota_btn.setEnabled(False)
        self.apply_ota_btn.setText("Descargando...")
        self.ota_progress_bar.show()
        if total > 0:
            pct = max(0, min(100, int(downloaded * 100 / total)))
            self.ota_progress_bar.setRange(0, 100)
            self.ota_progress_bar.setValue(pct)
        else:
            self.ota_progress_bar.setRange(0, 0)

    def _on_ota_finished(self, success: bool, _message: str) -> None:
        self.apply_ota_btn.setEnabled(True)
        if not success:
            self.ota_progress_bar.hide()
            self._refresh_desktop_integration_ui()
        else:
            self.ota_progress_bar.setRange(0, 100)
            self.ota_progress_bar.setValue(100)

    def _save_preferences(self) -> None:
        if self._loading:
            return
        current = self.coordinator.preferences
        selected_preset = self.sound_preset_combo.currentData() or current.sound_preset_id
        updated = AppPreferences(
            theme=current.theme,
            auto_sync_enabled=self.auto_sync_switch.isChecked(),
            sync_interval_minutes=self.interval_spin.value(),
            notify_grades=self.notify_grades_switch.isChecked(),
            notify_events=self.notify_events_switch.isChecked(),
            show_submitted_assignments=self.show_submitted_switch.isChecked(),
            sound_enabled=self.sound_enabled_switch.isChecked(),
            sound_preset_id=str(selected_preset),
            custom_sound_path=current.custom_sound_path,
            sound_volume=self.volume_slider.value(),
            developer_mode=self.dev_mode_switch.isChecked(),
            use_mock_transport=current.use_mock_transport,
            active_username=current.active_username,
            dashboard_view_mode=current.dashboard_view_mode,
            auto_start_enabled=self.autostart_switch.isChecked(),
            start_minimized_to_tray=self.start_minimized_switch.isChecked(),
            auto_check_updates=self.auto_check_updates_switch.isChecked(),
            last_update_check_ts=current.last_update_check_ts,
        )
        self.coordinator.update_preferences(updated)
