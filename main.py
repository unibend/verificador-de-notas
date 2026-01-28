# main.py - Verificador de Notas UNETI v3.0
# Cross-platform grade monitoring application for UNETI students

import sys
import os
from PySide6.QtWidgets import QApplication, QMessageBox, QSystemTrayIcon
from PySide6.QtGui import QIcon
from app.main_window import MainWindow
from app.grade_checker import MoodleGradeChecker
from app.tray_icon import SystemTrayIcon
from app.logger import setup_logging, logger

# Application version
VERSION = "4.0.0"

# Initialize logging system
try:
    logger = setup_logging()
    logger.info("Starting Verificador de Notas UNETI v4.0")
except Exception as e:
    print(f"Warning: Could not initialize logging system: {e}")
    # Continue without enhanced logging

def main():
    """Main application entry point"""
    try:
        # Check if QApplication already exists
        app = QApplication.instance()
        if app is None:
            # Create new QApplication if none exists
            app = QApplication(sys.argv)
        else:
            # Use existing QApplication and update its attributes
            print("Using existing QApplication instance")

        app.setQuitOnLastWindowClosed(False)
        app.setApplicationName("Verificador de Notas UNETI")
        app.setApplicationVersion(VERSION)

        # Set application icon
        icon_path = os.path.join(os.path.dirname(__file__), 'icon.ico')
        if os.path.exists(icon_path):
            app.setWindowIcon(QIcon(icon_path))

        # Check if system tray is available
        if not QSystemTrayIcon.isSystemTrayAvailable():
            QMessageBox.critical(None, "Verificador de Notas v4.0",
                               "No se detectó la bandeja del sistema.\n"
                               "Esta aplicación requiere la bandeja del sistema para funcionar.\n\n"
                               "En Linux, asegúrese de que su entorno de escritorio soporte la bandeja del sistema.")
            return 1

        # Create application components
        try:
            checker = MoodleGradeChecker()
            window = MainWindow(checker)
            tray = SystemTrayIcon(checker, window)
            
            # Set up component references
            window.set_tray_icon(tray)
            
            # Show UI
            tray.show()
            window.show()
            
            return app.exec()
            
        except Exception as e:
            QMessageBox.critical(None, "Error de Inicialización", 
                               f"Error al inicializar la aplicación:\n{str(e)}\n\n"
                               "Por favor, verifique que todas las dependencias estén instaladas correctamente.")
            return 1
            
    except Exception as e:
        print(f"Error crítico en main(): {e}")
        return 1


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception as e:
        # This is a fallback to catch any unexpected top-level errors.
        print(f"An unexpected error occurred: {e}")
        # Optionally, write this to a log file.
        sys.exit(1)
