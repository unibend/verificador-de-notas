from PySide6.QtWidgets import (QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
                             QPushButton, QTextEdit, QLabel, QMessageBox,
                             QApplication, QMenu, QTableView, QHeaderView,
                             QTreeWidget, QTreeWidgetItem, QScrollArea, QFrame)
from PySide6.QtCore import QThread, Signal, Qt, QTimer, QSettings
from PySide6.QtGui import QIcon, QAction, QColor, QBrush
from .config_dialog import ConfigDialog
from .grade_model import GradeModel
from .unified_grade_thread import GradeCheckerManager
from .logger import get_logger, log_error_context
import os
import traceback

# Set up logger
logger = get_logger('main_window')

class ExportWorker(QThread):
    """Worker thread for exporting grades to CSV without blocking the UI"""
    finished = Signal(str)
    error = Signal(str)

    def __init__(self, file_path, grades):
        super().__init__()
        self.file_path = file_path
        self.grades = grades

    def run(self):
        try:
            import csv
            with open(self.file_path, 'w', newline='', encoding='utf-8-sig') as csvfile:
                writer = csv.writer(csvfile)
                writer.writerow(["Curso", "Tarea", "Calificación", "Máximo", "Porcentaje", "Fecha"])

                for grade in self.grades:
                    writer.writerow([
                        grade.course_name,
                        grade.assignment_name,
                        grade.grade if grade.grade is not None else "Sin calificar",
                        grade.max_grade if grade.max_grade is not None else "",
                        grade.percentage,
                        grade.grade_date
                    ])
            self.finished.emit(self.file_path)
        except Exception as e:
            self.error.emit(str(e))

class MainWindow(QMainWindow):
    def __init__(self, checker, parent=None):
        super().__init__(parent)
        self.tray = None
        self.checker = checker
        self.setWindowTitle("Verificador de Notas")
        self.setMinimumSize(600, 400)
        
        # Set window icon explicitly for taskbar
        icon_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'icon.ico')
        if os.path.exists(icon_path):
            self.setWindowIcon(QIcon(icon_path))
        
        # Enable resizing and set default size
        self.resize(800, 600)
        
        # Apply global stylesheet for rounded corners and dark theme consistency
        self.setStyleSheet("""
            QMainWindow {
                background-color: #1a1a1a;
            }
            QPushButton {
                background-color: #3d3d3d;
                color: white;
                border: 1px solid #555555;
                padding: 6px 15px;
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
            QLabel {
                color: #ffffff;
            }
        """)
        
        # Initialize unified grade checker manager
        self.grade_checker_manager = GradeCheckerManager(checker)
        self.grade_checker_manager.check_started.connect(self._on_check_started)
        self.grade_checker_manager.check_finished.connect(self._on_check_finished)
        self.grade_checker_manager.check_error.connect(self._on_check_error)
        self.grade_checker_manager.progress_update.connect(self._on_progress_update)
        
        # Connect token expiry signal
        self.checker.token_expired.connect(self._handle_token_expiry)
        
        # Create central widget and layout
        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        layout = QVBoxLayout(central_widget)
        
        # Create top button layout
        top_button_layout = QHBoxLayout()
        
        self.check_button = QPushButton("Verificar Notas")
        self.check_button.clicked.connect(self.check_grades_safe)
        top_button_layout.addWidget(self.check_button)
        
        config_button = QPushButton("Configuración")
        config_button.clicked.connect(self.show_config_safe)
        top_button_layout.addWidget(config_button)

        # Add export button beside configuration button
        self.export_button = QPushButton("Exportar datos")
        self.export_button.clicked.connect(self.export_to_csv)
        top_button_layout.addWidget(self.export_button)

        # Removed "Archivos" button as per v3.0 requirements
        
        # Add minimize and quit buttons to the right
        top_button_layout.addStretch()
        
        minimize_button = QPushButton("Minimizar")
        minimize_button.clicked.connect(self.hide)
        top_button_layout.addWidget(minimize_button)
        
        quit_button = QPushButton("Salir")
        quit_button.clicked.connect(self.quit_app_safe)
        top_button_layout.addWidget(quit_button)
        
        # Add top button layout to main layout
        layout.addLayout(top_button_layout)
        
        # Create collapsible grade display using tree widget
        self.grade_tree = QTreeWidget()
        self.grade_tree.setHeaderLabels(["Curso / Tarea", "Calificación", "Máximo", "Porcentaje", "Tareas Calificadas"])
        self.grade_tree.setStyleSheet("""
            QTreeWidget {
                background-color: #2d2d2d;
                border: 1px solid #404040;
                border-radius: 5px;
                color: #ffffff;
            }
            QTreeWidget::item {
                padding: 8px;
                border-bottom: 1px solid #404040;
            }
            QTreeWidget::item:selected {
                background-color: #404040;
            }
            QTreeWidget::header {
                background-color: #1a1a1a;
                color: #ffffff;
                border: none;
                padding: 8px;
            }
        """)
        self.grade_tree.itemClicked.connect(self.on_course_clicked)
        layout.addWidget(self.grade_tree)
        
        # Load column widths if saved
        self.load_column_widths()


        
        # Keep text display for change notifications
        self.grade_display = QTextEdit()
        self.grade_display.setReadOnly(True)
        self.grade_display.hide()  # Hide by default, show only when there are changes
        layout.addWidget(self.grade_display)
        
        # Create accept button layout (below grade display, aligned right)
        accept_layout = QHBoxLayout()
        accept_layout.addStretch()
        
        self.accept_button = QPushButton("Aceptar")
        self.accept_button.clicked.connect(self.restore_grade_display_safe)
        self.accept_button.setStyleSheet("background-color: #4CAF50; color: white;")
        self.accept_button.setFixedWidth(100)
        self.accept_button.hide()
        accept_layout.addWidget(self.accept_button)
        
        layout.addLayout(accept_layout)
        
        # Add app info at the bottom
        info_label = QLabel("Verificador de Notas UNETI v4.0")
        info_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        info_label.setStyleSheet("color: gray;")
        layout.addWidget(info_label)
        
        # Files menu removed as per v3.0 requirements
        
        # Connect to the unified notification manager
        if hasattr(self.checker, 'notification_manager'):
            self.checker.notification_manager.set_main_window(self)
        
        # Show initial grades with delay to allow proper initialization
        QTimer.singleShot(100, self.show_initial_display)

    def set_tray_icon(self, tray_icon):
        """Stores a reference to the system tray icon."""
        self.tray = tray_icon

    # Files menu methods removed as per v3.0 requirements

    def show_initial_display(self):
        """Show initial grades display with error handling"""
        try:
            if not self.checker.is_configured():
                self.show_config_safe()
            else:
                self.display_current_grades()
        except Exception as e:
            log_error_context(e, "Initial display showing")
            self.show_error_message("Error de inicialización", str(e))

    def display_current_grades(self):
        """Display current grades with error handling"""
        try:
            # Update the tree widget with current grades
            self.populate_grade_tree()
            # Ensure the tree is visible and text display is hidden
            self.grade_tree.show()
            self.grade_display.hide()
        except Exception as e:
            log_error_context(e, "Displaying current grades")
            self.show_error_message("Error al mostrar calificaciones", str(e))

    def check_grades_safe(self):
        """Run grade check with error handling"""
        try:
            self.check_grades()
        except Exception as e:
            log_error_context(e, "Grade check safe wrapper")
            self.show_error_message("Error al verificar calificaciones", str(e))
            self.check_button.setEnabled(True)

    def check_grades(self):
        """Run grade check and display results"""
        try:
            # Check if checker is configured
            if not self.checker.is_configured():
                self.show_error_message("Error", "Por favor, configure sus credenciales primero en Configuración.")
                return

            # Check if another check is already running
            if self.grade_checker_manager.is_check_running():
                return
            
            # Start the unified grade check
            self.grade_checker_manager.start_check(show_progress=True)
        except Exception as e:
            log_error_context(e, "Starting grade check")
            self.show_error_message("Error al iniciar verificación", str(e))
            self.check_button.setEnabled(True)

    def _on_check_started(self):
        """Handle start of grade checking"""
        try:
            self.check_button.setEnabled(False)
            self.grade_display.clear()
            self.grade_display.append("Verificando calificaciones...\n")
            self.grade_display.show()
            self.grade_tree.hide()
            logger.info("Grade check started")
        except Exception as e:
            log_error_context(e, "Check started signal handler")

    def _on_progress_update(self, message):
        """Handle progress updates during grade checking"""
        try:
            self.grade_display.append(f"{message}...\n")
            QApplication.processEvents()
        except Exception as e:
            log_error_context(e, "Progress update signal handler")

    def _on_check_finished(self, changes):
        """Handle completion of grade checking with error handling"""
        try:
            self.grade_display.clear()

            if changes:
                self.grade_display.append("Se encontraron cambios:\n")
                for change in changes:
                    self.grade_display.append(f"• {change}")
                self.grade_display.append("\nHaga clic en 'Aceptar' para ver las calificaciones actualizadas.")
                self.grade_display.show()
                self.grade_tree.hide()
                self.accept_button.show()
            else:
                self.grade_display.append("No se encontraron cambios en las calificaciones.")
                self.grade_display.show()
                self.grade_tree.hide()
                self.accept_button.show()
                logger.info("Grade check finished")
        except Exception as e:
            log_error_context(e, "_on_check_finished")
            self.show_error_message("Error al procesar resultados", str(e))
        finally:
            self.check_button.setEnabled(True)

    def _on_check_error(self, error_msg):
        """Handle error during grade checking"""
        try:
            self.grade_display.clear()
            self.grade_display.append(f"❌ Error durante la verificación:\n{error_msg}")
            self.grade_display.show()
            self.grade_tree.hide()
            self.accept_button.show()
            logger.warning(f"Grade check error: {error_msg}")
        except Exception as e:
            log_error_context(e, "Check error signal handler")
        finally:
            self.check_button.setEnabled(True)

    def restore_grade_display_safe(self):
        """Restore normal grade display with error handling"""
        try:
            self.restore_grade_display()
        except Exception as e:
            log_error_context(e, "Restore grade display safe wrapper")
            self.show_error_message("Error al restaurar vista", str(e))

    def restore_grade_display(self):
        """Restore normal grade display"""
        try:
            self.accept_button.hide()
            self.check_button.setEnabled(True)
            # Re-populate tree to show changes
            self.populate_grade_tree()
            # Switch back to tree view
            self.grade_tree.show()
            self.grade_display.hide()
        except Exception as e:
            log_error_context(e, "Restoring grade display")
            self.check_button.setEnabled(True)

    def _handle_token_expiry(self):
        """Handle token expiration by notifying user and opening config"""
        logger.warning("Handling token expiry signal in UI")
        QMessageBox.warning(self, "Sesión Expirada", 
                          "Su sesión en UNETI ha expirado o el token es inválido.\n"
                          "Por favor, ingrese sus credenciales nuevamente en la configuración.")
        self.show_config_safe()

    def show_config_safe(self):
        """Show configuration dialog with error handling"""
        try:
            self.show_config()
        except Exception as e:
            log_error_context(e, "Show config safe wrapper")
            self.show_error_message("Error al mostrar configuración", str(e))

    def show_config(self):
        """Show configuration dialog"""
        try:
            # Passing None as parent and setting Window flags makes it a separate top-level window
            dialog = ConfigDialog(self.checker, None)
            if dialog.exec():
                self.display_current_grades()
                if self.tray:
                    self.tray.restart_automation()
        except Exception as e:
            log_error_context(e, "Showing configuration dialog")
            self.show_error_message("Error en configuración", str(e))

    def handle_notification(self, title, message, grade_details):
        """Handle notification requests from the checker"""
        try:
            if grade_details:
                course_name = grade_details.get('course', 'Curso Desconocido')
                assignment_name = grade_details.get('assignment', 'Tarea Desconocida')
                new_grade = grade_details.get('new_grade', 'Desconocido')
                old_grade = grade_details.get('old_grade', None)
                
                if old_grade:
                    dialog_message = f"Tu calificación en '{course_name}' para la tarea '{assignment_name}' ha sido actualizada.\n\nCalificación anterior: {old_grade}\nNueva calificación: {new_grade}"
                else:
                    dialog_message = f"Has recibido una nueva calificación en '{course_name}' para la tarea '{assignment_name}'.\n\nTu calificación: {new_grade}"
                
                # Show message box in a non-blocking way
                msg_box = QMessageBox(self)
                msg_box.setWindowTitle("🎓 Actualización de Calificación")
                msg_box.setText(dialog_message)
                msg_box.setIcon(QMessageBox.Information)
                msg_box.show()
            else:
                # Show simple notification
                msg_box = QMessageBox(self)
                msg_box.setWindowTitle(title)
                msg_box.setText(message)
                msg_box.setIcon(QMessageBox.Information)
                msg_box.show()
        except Exception as e:
            log_error_context(e, "Handling notification")

    def show_error_message(self, title, message):
        """Show error message to user"""
        try:
            QMessageBox.critical(self, title, message)
        except Exception as e:
            log_error_context(e, "Showing error message")

    def logout_safe(self):
        """Logout with error handling"""
        try:
            reply = QMessageBox.question(self, 'Cerrar Sesión',
                                      '¿Estás seguro de que deseas cerrar la sesión? Se detendrá la automatización.',
                                      QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            
            if reply == QMessageBox.Yes:
                # Stop automation
                if self.tray:
                    self.tray.stop_automation()
                
                # Clear credentials
                self.checker.clear_credentials()
                
                # Clear grades
                self.checker.grade_model.clear_grades()
                
                # Update display
                self.populate_grade_tree()
                
                QMessageBox.information(self, "Sesión cerrada", "La sesión se ha cerrado exitosamente.")
                logger.info("User logged out")
        except Exception as e:
            log_error_context(e, "Logging out")
            self.show_error_message("Error al cerrar sesión", str(e))

    def closeEvent(self, event):
        """Handle window close event"""
        try:
            self.save_column_widths()
            event.ignore()
            self.hide()
        except Exception as e:
            log_error_context(e, "Window close event")
            event.accept()
        
    def quit_app_safe(self):
        """Quit the application with error handling"""
        try:
            self.quit_app()
        except Exception as e:
            log_error_context(e, "Quit app safe wrapper")
            QApplication.instance().quit()

    def quit_app(self):
        """Quit the application completely"""
        try:
            # Clean up any running grade checks
            if self.grade_checker_manager.is_check_running():
                self.grade_checker_manager.cancel_check()
            
            QApplication.instance().quit()
        except Exception as e:
            log_error_context(e, "Quitting app")
            QApplication.instance().quit()

    def update_grades_display(self):
        """Update the grades display if window is visible"""
        try:
            if self.isVisible():
                self.display_current_grades()
        except Exception as e:
            log_error_context(e, "Updating grades display")

    def populate_grade_tree(self):
        """Populate the tree widget with current grades"""
        try:
            # Store scroll position if possible, but tree.clear() makes it hard
            self.grade_tree.clear()

            # Group grades by course
            grades_by_course = {}
            for grade in self.checker.grade_model.grades:
                course_name = grade.course_name
                if course_name not in grades_by_course:
                    grades_by_course[course_name] = []
                grades_by_course[course_name].append(grade)

            if not grades_by_course:
                item = QTreeWidgetItem(self.grade_tree)
                item.setText(0, "No hay calificaciones disponibles")
                return

            # Create tree items for each course and their assignments
            for course_name, course_grades in grades_by_course.items():
                # Calculate course summary
                course_summary = self.calculate_course_summary(course_grades)

                # Create course item (top level)
                course_item = QTreeWidgetItem(self.grade_tree)
                course_item.setText(0, course_name)
                course_item.setText(1, f"{course_summary['course_total_grade']:.1f}" if course_summary['course_total_grade'] else "N/A")
                course_item.setText(2, "")  # Empty "Máximo" column for courses
                course_item.setText(3, f"{course_summary['overall_percentage']:.1f}%" if course_summary['overall_percentage'] else "N/A")
                course_item.setText(4, f"{course_summary['graded_count']}/{course_summary['total_count']} calificadas")

                # Set course item styling (using brushes instead of plain colors for better compatibility)
                course_item.setBackground(0, QBrush(QColor("#1a1a1a")))
                course_item.setForeground(0, QBrush(Qt.GlobalColor.white))
                for col in range(1, 5):
                    course_item.setBackground(col, QBrush(QColor("#1a1a1a")))
                    course_item.setForeground(col, QBrush(Qt.GlobalColor.white))

                # Create assignment items (collapsed by default)
                for grade in course_grades:
                    assignment_item = QTreeWidgetItem(course_item)
                    assignment_item.setText(0, grade.assignment_name)
                    assignment_item.setText(1, str(grade.grade) if grade.grade is not None else "Sin calificar")
                    assignment_item.setText(2, str(grade.max_grade) if grade.max_grade is not None else "")
                    assignment_item.setText(3, grade.percentage)
                    assignment_item.setText(4, "")

                    # Set assignment item styling
                    for col in range(5):
                        assignment_item.setBackground(col, QBrush(QColor("#333333")))
                        assignment_item.setForeground(col, QBrush(Qt.GlobalColor.white))

                # Expand if it was previously expanded (conceptually, for now just default)
                course_item.setExpanded(False)

            # Resize columns to contents periodically or after populate
            # self.grade_tree.header().setSectionResizeMode(QHeaderView.ResizeToContents)
            # Actually, let the user adjust it

        except Exception as e:
            log_error_context(e, "Populating grade tree")
            self.show_error_message("Error al mostrar calificaciones", str(e))

    def save_column_widths(self):
        """Save the widths of the tree widget columns"""
        try:
            settings = QSettings("VerificadorNotas", "Layout")
            for i in range(self.grade_tree.columnCount()):
                settings.setValue(f"column_width_{i}", self.grade_tree.columnWidth(i))
        except Exception as e:
            log_error_context(e, "Saving column widths")

    def load_column_widths(self):
        """Load the widths of the tree widget columns"""
        try:
            settings = QSettings("VerificadorNotas", "Layout")
            for i in range(self.grade_tree.columnCount()):
                width = settings.value(f"column_width_{i}", type=int)
                if width > 0:
                    self.grade_tree.setColumnWidth(i, width)
        except Exception as e:
            log_error_context(e, "Loading column widths")

    def on_course_clicked(self, item, column):
        """Handle clicks on course items to expand/collapse assignments"""
        try:
            # Only handle clicks on course items (top-level items)
            if item.parent() is None:  # This is a course item
                # Toggle expansion state
                item.setExpanded(not item.isExpanded())
        except Exception as e:
            log_error_context(e, "Handling course click")

    def calculate_course_summary(self, course_grades):
        """Calculate summary statistics for a course"""
        try:
            total_achieved = 0
            total_possible = 0
            graded_count = 0
            total_count = len(course_grades)

            for grade in course_grades:
                if grade.grade is not None and grade.max_grade is not None:
                    total_achieved += grade.grade
                    total_possible += grade.max_grade
                    graded_count += 1

            # Show total sum, not average
            course_total_grade = total_achieved
            overall_percentage = (total_achieved / total_possible * 100) if total_possible > 0 else 0

            return {
                'course_total_grade': course_total_grade,
                'total_possible': total_possible,
                'overall_percentage': overall_percentage,
                'graded_count': graded_count,
                'total_count': total_count
            }
        except Exception as e:
            log_error_context(e, "Calculating course summary")
            return {
                'course_total_grade': 0,
                'total_possible': 0,
                'overall_percentage': 0,
                'graded_count': 0,
                'total_count': len(course_grades)
            }

    def export_to_csv(self):
        """Export grade data to CSV file in a background thread"""
        try:
            from PySide6.QtWidgets import QFileDialog
            from datetime import datetime

            # Get all grades
            grades = self.checker.grade_model.get_grades()
            if not grades:
                QMessageBox.information(self, "Exportar datos", "No hay datos para exportar.")
                return

            # Ask user for file location
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            default_filename = f"calificaciones_uneti_{timestamp}.csv"

            file_path, _ = QFileDialog.getSaveFileName(
                self,
                "Exportar datos a CSV",
                default_filename,
                "Archivos CSV (*.csv)"
            )

            if not file_path:
                return

            # Start background thread
            self.export_thread = ExportWorker(file_path, grades)
            self.export_thread.finished.connect(self._on_export_finished)
            self.export_thread.error.connect(self._on_export_error)
            self.export_thread.start()
            
            # Show status hint if label exists
            if hasattr(self, 'status_label'):
                self.status_label.setText("Exportando datos...")

        except Exception as e:
            log_error_context(e, "Starting CSV export")
            self.show_error_message("Error", f"No se pudo iniciar la exportación: {str(e)}")

    def _on_export_finished(self, file_path):
        """Handle successful export"""
        if hasattr(self, 'status_label'):
            self.status_label.setText("Listo")
        QMessageBox.information(self, "Exportar datos",
                               f"Datos exportados exitosamente a:\n{file_path}")

    def _on_export_error(self, error_msg):
        """Handle export error"""
        if hasattr(self, 'status_label'):
            self.status_label.setText("Error en exportación")
        self.show_error_message("Error al exportar datos",
                               f"No se pudieron exportar los datos:\n{error_msg}")
