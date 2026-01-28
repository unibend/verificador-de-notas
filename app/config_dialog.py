from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout,
                             QPushButton, QLabel, QLineEdit,
                             QSpinBox, QTimeEdit, QMessageBox, QComboBox)
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
import re
import logging
from .logger import get_log_entries, log_error_context
from PySide6.QtWidgets import QTreeWidget, QTreeWidgetItem, QTextEdit, QHeaderView

# Set up logger
logger = logging.getLogger('verificador_notas.config_dialog')

class LogViewerDialog(QDialog):
    """Dialog to display application logs from the SQLite database"""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Logs de Depuración")
        self.setMinimumSize(800, 500)
        
        layout = QVBoxLayout(self)
        
        # Filter UI
        filter_layout = QHBoxLayout()
        
        filter_layout.addWidget(QLabel("Módulo/Mensaje:"))
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("Buscar...")
        self.search_input.textChanged.connect(self.load_logs)
        filter_layout.addWidget(self.search_input)
        
        filter_layout.addWidget(QLabel("Nivel:"))
        self.level_filter = QComboBox()
        self.level_filter.addItems(["TODOS", "DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"])
        self.level_filter.currentTextChanged.connect(self.load_logs)
        filter_layout.addWidget(self.level_filter)
        
        layout.addLayout(filter_layout)
        
        # Tree to show logs
        self.tree = QTreeWidget()
        self.tree.setColumnCount(4)
        self.tree.setHeaderLabels(["Timestamp", "Nivel", "Módulo", "Mensaje"])
        self.tree.header().setSectionResizeMode(3, QHeaderView.Stretch)
        self.tree.setAlternatingRowColors(True)
        self.tree.setSelectionBehavior(QTreeWidget.SelectRows)
        self.tree.itemDoubleClicked.connect(self.toggle_expansion)
        
        layout.addWidget(self.tree)
        
        # Controls at bottom
        controls_layout = QHBoxLayout()
        
        self.refresh_btn = QPushButton("Actualizar")
        self.refresh_btn.setMinimumHeight(40)
        self.refresh_btn.clicked.connect(self.load_logs)
        controls_layout.addWidget(self.refresh_btn)
        
        layout.addLayout(controls_layout)
        
        # Load initial logs
        self.load_logs()
        
        self.setStyleSheet("""
            QDialog { background-color: #1a1a1a; color: white; }
            QTableWidget { 
                background-color: #2d2d2d; 
                color: white; 
                gridline-color: #404040;
                selection-background-color: #0078d4;
                border: 1px solid #404040;
            }
            QHeaderView::section {
                background-color: #3d3d3d;
                color: white;
                padding: 6px;
                border: 1px solid #555555;
                font-weight: bold;
            }
            QPushButton {
                background-color: #3d3d3d;
                color: white;
                border: 1px solid #555555;
                padding: 10px;
                border-radius: 6px;
                font-weight: bold;
            }
            QPushButton:hover {
                background-color: #4d4d4d;
                border: 1px solid #666666;
            }
            QPushButton:pressed {
                background-color: #2d2d2d;
            }
        """)

    def load_logs(self):
        """Fetch and display latest logs with filtering"""
        try:
            search = self.search_input.text().strip()
            level = self.level_filter.currentText()
            if level == "TODOS":
                level = None
                
            logs = get_log_entries(200, level=level, search=search)
            
            # Save logs reference
            self.current_logs = logs
            
            # Reset tree
            self.tree.clear()
            
            if not logs:
                item = QTreeWidgetItem(["", "", "", "No se encontraron logs que coincidan con los filtros."])
                item.setTextAlignment(3, Qt.AlignCenter)
                self.tree.addTopLevelItem(item)
                return

            for log in logs:
                timestamp = str(log['timestamp'])
                level_str = str(log['level'])
                module = str(log['module'])
                message = str(log['message'])
                
                # Create top level item
                short_msg = message.replace('\n', ' ')
                if len(short_msg) > 100:
                    short_msg = short_msg[:97] + "..."
                
                item = QTreeWidgetItem([timestamp, level_str, module, short_msg])
                
                # Color coding by level
                text_color = QColor(Qt.GlobalColor.white)
                if level_str == 'ERROR' or level_str == 'CRITICAL': text_color = QColor(Qt.GlobalColor.red)
                elif level_str == 'WARNING': text_color = QColor(Qt.GlobalColor.yellow)
                elif level_str == 'DEBUG': text_color = QColor(Qt.GlobalColor.gray)
                
                for j in range(4):
                    item.setForeground(j, text_color)
                
                # Add child with full details
                detail_msg = f"Logger: {log['logger_name']}\n"
                detail_msg += f"Function: {log['func_name']} (L{log['line_no']})\n\n"
                detail_msg += f"Full Message:\n{log['message']}"
                if log['exception']:
                    detail_msg += f"\n\nException:\n{log['exception']}"
                
                detail_item = QTreeWidgetItem(["", "", "", ""])
                self.tree.addTopLevelItem(item)
                item.addChild(detail_item)
                
                # Use a QTextEdit for the detail item for better display
                detail_view = QTextEdit()
                detail_view.setReadOnly(True)
                detail_view.setPlainText(detail_msg)
                detail_view.setFrameStyle(0) # No frame
                detail_view.setStyleSheet(f"background-color: #2d2d2d; color: {text_color.name()}; font-family: monospace; padding: 10px;")
                detail_view.setMaximumHeight(200)
                
                self.tree.setItemWidget(detail_item, 3, detail_view)
                
            # Scroll to top
            self.tree.scrollToTop()
            
        except Exception as e:
            log_error_context(e, "Loading logs in UI")

    def toggle_expansion(self, item, column):
        """Toggle expansion of log entry"""
        if item.childCount() > 0:
            item.setExpanded(not item.isExpanded())

    def show_details(self, item):
        """Show full details in a dialog (preserved for compatibility or alternate view)"""
        if item.parent(): # Don't show details for the child detail item
            return
            
        # Implementation similar to before but adapted for QTreeWidgetItem
        pass

class ConfigDialog(QDialog):
    def __init__(self, checker, parent=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.WindowType.Window)
        self.checker = checker
        self.setWindowTitle("Configuración")
        self.setMinimumWidth(400)
        
        # Apply consistent stylesheet
        self.setStyleSheet("""
            QDialog {
                background-color: #1a1a1a;
                border: 1px solid #404040;
            }
            QPushButton {
                background-color: #3d3d3d;
                color: white;
                border: 1px solid #555555;
                padding: 6px 15px;
                border-radius: 6px;
                font-weight: bold;
                min-height: 30px;
            }
            QPushButton:hover {
                background-color: #4d4d4d;
                border: 1px solid #666666;
            }
            QPushButton:pressed {
                background-color: #2d2d2d;
            }
            QLabel {
                color: #ffffff;
                font-size: 13px;
            }
            QLineEdit, QSpinBox {
                background-color: #2d2d2d;
                color: white;
                border: 1px solid #404040;
                border-radius: 4px;
                padding: 5px;
            }
        """)
        
        layout = QVBoxLayout(self)
        
        # Login section
        login_group = QVBoxLayout()
        
        if self.checker.has_stored_credentials():
            logout_btn = QPushButton("Cerrar Sesión")
            logout_btn.clicked.connect(self.logout)
            login_group.addWidget(logout_btn)
        else:
            # Username field
            username_layout = QHBoxLayout()
            username_layout.addWidget(QLabel("Usuario:"))
            self.username_input = QLineEdit()
            username_layout.addWidget(self.username_input)
            login_group.addLayout(username_layout)
            
            # Password field
            password_layout = QHBoxLayout()
            password_layout.addWidget(QLabel("Contraseña:"))
            self.password_input = QLineEdit()
            self.password_input.setEchoMode(QLineEdit.Password)
            password_layout.addWidget(self.password_input)
            login_group.addLayout(password_layout)
            
            # Login button
            login_btn = QPushButton("Iniciar Sesión")
            login_btn.clicked.connect(self.login)
            login_group.addWidget(login_btn)
        
        layout.addLayout(login_group)
        
        # Automation section
        automation_group = QVBoxLayout()
        
        if self.checker.is_automation_enabled():
            stop_auto_btn = QPushButton("Detener Automatización")
            stop_auto_btn.clicked.connect(self.stop_automation)
            automation_group.addWidget(stop_auto_btn)
        else:
            # Interval selection
            interval_layout = QHBoxLayout()
            interval_layout.addWidget(QLabel("Intervalo (minutos):"))
            self.interval_input = QSpinBox()
            self.interval_input.setRange(1, 1440)  # 1 minute to 24 hours
            self.interval_input.setValue(30)  # Default 30 minutes
            interval_layout.addWidget(self.interval_input)
            automation_group.addLayout(interval_layout)
            
            # Start automation button
            auto_btn = QPushButton("Automatizar")
            auto_btn.clicked.connect(self.start_automation)
            automation_group.addWidget(auto_btn)
        
        layout.addLayout(automation_group)
        
        # Debug section
        debug_group = QVBoxLayout()
        debug_btn = QPushButton("Ver Logs de Depuración")
        debug_btn.clicked.connect(self.show_logs)
        debug_group.addWidget(debug_btn)
        layout.addLayout(debug_group)
        
        # Uninstall button removed as per v3.0 requirements
    
    def login(self):
        """Handle login attempt with enhanced security validation"""
        username = self.username_input.text().strip()
        password = self.password_input.text()

        try:
            # Enhanced input validation
            self._validate_credentials(username, password)

            logger.info("Attempting login for user")
            if self.checker.store_credentials(username, password):
                logger.info("Login successful")
                QMessageBox.information(self, "Éxito", "Sesión iniciada correctamente")
                self.accept()
            else:
                logger.warning("Login failed - invalid credentials")
                QMessageBox.critical(self, "Error", "Error al iniciar sesión. Verifique sus credenciales.")

        except ValueError as e:
            logger.warning(f"Login validation failed: {e}")
            QMessageBox.warning(self, "Error de Validación", str(e))
        except Exception as e:
            logger.error(f"Unexpected error during login: {e}")
            QMessageBox.critical(self, "Error", "Error inesperado durante el inicio de sesión.")

    def _validate_credentials(self, username, password):
        """Enhanced credential validation with comprehensive security checks"""
        # Required field validation
        if not username:
            raise ValueError("Por favor ingrese un nombre de usuario")

        if not password:
            raise ValueError("Por favor ingrese una contraseña")

        # Length validation
        if len(username) < 3 or len(username) > 100:
            raise ValueError("El nombre de usuario debe tener entre 3 y 100 caracteres")

        if len(password) < 6 or len(password) > 200:
            raise ValueError("La contraseña debe tener entre 6 y 200 caracteres")

        # Moodle-specific username pattern (alphanumeric, dots, hyphens, underscores, @)
        moodle_pattern = r'^[a-zA-Z0-9._@-]+$'
        if not re.match(moodle_pattern, username):
            raise ValueError("El nombre de usuario contiene caracteres no válidos para Moodle")

        # Check for potentially dangerous patterns
        dangerous_patterns = [
            r'[<>"\';&|`$()]',  # Basic injection characters
            r'(javascript|vbscript|onload|onerror)',  # Script injection
            r'(union|select|insert|delete|drop|create|alter)',  # SQL injection
            r'(\.\./|\.\.\\)',  # Path traversal
            r'[^\x20-\x7E]',  # Non-printable characters
        ]

        for pattern in dangerous_patterns:
            if re.search(pattern, username, re.IGNORECASE):
                raise ValueError("El nombre de usuario contiene caracteres potencialmente peligrosos")

        # Additional password validation
        if len(password) < 6:
            raise ValueError("La contraseña debe tener al menos 6 caracteres")

        # Check for common weak passwords (basic check)
        weak_passwords = ['123456', 'password', 'qwerty', 'abc123', 'admin']
        if password.lower() in weak_passwords:
            raise ValueError("La contraseña es demasiado común. Por favor use una contraseña más segura.")
    
    def logout(self):
        """Handle logout"""
        self.checker.clear_credentials()
        QMessageBox.information(self, "Éxito", "Sesión cerrada")
        self.accept()
    
    def start_automation(self):
        """Enable automated checking"""
        interval = self.interval_input.value()
        self.checker.enable_automation(interval)
        QMessageBox.information(self, "Éxito", 
                              "Automatización activada. La aplicación "
                              "se ejecutará en segundo plano.")
        self.accept()
    
    def stop_automation(self):
        """Disable automated checking"""
        self.checker.disable_automation()
        QMessageBox.information(self, "Éxito", "Automatización desactivada")
        self.accept()
    
    def show_logs(self):
        """Open the log viewer dialog"""
        viewer = LogViewerDialog(self)
        viewer.exec()
    
    # Uninstall method removed as per v3.0 requirements
