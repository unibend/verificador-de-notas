from PySide6.QtWidgets import QSystemTrayIcon, QMenu, QApplication, QMessageBox
from PySide6.QtGui import QIcon
from PySide6.QtCore import QTimer, QThread, Signal
from .unified_grade_thread import GradeCheckerManager
import os
import traceback

class SystemTrayIcon(QSystemTrayIcon):
    def __init__(self, checker, main_window, parent=None):
        super().__init__(parent)
        self.checker = checker
        self.main_window = main_window
        self.setToolTip("Verificador de Notas")
        
        # Set the tray icon
        self.setup_icon()
        
        # Initialize unified grade checker manager
        self.grade_checker_manager = GradeCheckerManager(checker)
        self.grade_checker_manager.check_finished.connect(self._on_auto_check_finished)
        self.grade_checker_manager.check_error.connect(self._on_auto_check_error)
        
        # Initialize variables
        self.timer = None
        
        # Create context menu
        self.setup_context_menu()
        
        # Connect activated signal
        self.activated.connect(self.tray_icon_activated_safe)
        
        # Connect message clicked signal
        self.messageClicked.connect(self.on_message_clicked_safe)
        
        # Connect to the unified notification manager
        if hasattr(self.checker, 'notification_manager'):
            self.checker.notification_manager.set_tray_icon(self)
        
        # Set up automation if enabled
        if self.checker.is_automation_enabled():
            self.setup_automation()

    def setup_icon(self):
        """Set up the tray icon"""
        try:
            icon_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'icon.ico')
            if os.path.exists(icon_path):
                self.setIcon(QIcon(icon_path))
            else:
                self.setIcon(QIcon.fromTheme('application-x-executable'))
        except Exception as e:
            print(f"Error setting up tray icon: {e}")

    def setup_context_menu(self):
        """Set up the context menu"""
        try:
            menu = QMenu()
            
            self.show_action = menu.addAction("Mostrar Ventana")
            self.show_action.triggered.connect(self.show_window_safe)
            
            self.check_action = menu.addAction("Verificar Notas")
            self.check_action.triggered.connect(self.check_grades_safe)
            
            menu.addSeparator()
            
            quit_action = menu.addAction("Salir")
            quit_action.triggered.connect(self.quit_app_safe)
            
            self.setContextMenu(menu)
        except Exception as e:
            print(f"Error setting up context menu: {e}")

    def tray_icon_activated_safe(self, reason):
        """Handle tray icon activation with error handling"""
        try:
            self.tray_icon_activated(reason)
        except Exception as e:
            print(f"Error in tray_icon_activated: {e}")

    def tray_icon_activated(self, reason):
        """Handle tray icon activation"""
        try:
            if reason == QSystemTrayIcon.ActivationReason.Trigger:
                if self.main_window.isVisible():
                    self.main_window.hide()
                else:
                    self.show_window()
            elif reason == QSystemTrayIcon.ActivationReason.MiddleClick:
                self.check_grades()
        except Exception as e:
            print(f"Error handling tray activation: {e}")

    def on_message_clicked_safe(self):
        """Handle message click with error handling"""
        try:
            self.show_window()
        except Exception as e:
            print(f"Error in on_message_clicked: {e}")
    
    def setup_automation(self):
        """Set up automated grade checking with error handling"""
        try:
            interval = self.checker.get_automation_interval()
            if interval and interval > 0:
                self.timer = QTimer()
                self.timer.timeout.connect(self.automated_check_safe)
                self.timer.start(interval * 60 * 1000)  # Convert minutes to milliseconds
                print(f"Automation set up with {interval} minute interval")
            else:
                print("Invalid automation interval")
        except Exception as e:
            print(f"Error setting up automation: {e}")

    def stop_automation(self):
        """Stop automated checking"""
        try:
            if self.timer:
                self.timer.stop()
                self.timer = None
                print("Automation stopped")
        except Exception as e:
            print(f"Error stopping automation: {e}")

    def restart_automation(self):
        """Restart automation with current settings"""
        try:
            self.stop_automation()
            if self.checker.is_automation_enabled():
                self.setup_automation()
        except Exception as e:
            print(f"Error restarting automation: {e}")

    def automated_check_safe(self):
        """Perform automated grade check with error handling"""
        try:
            self.automated_check()
        except Exception as e:
            print(f"Error in automated_check_safe: {e}")
    
    def automated_check(self):
        """Perform automated grade check"""
        try:
            # Don't start a new check if one is already running
            if self.grade_checker_manager.is_check_running():
                print("Automated check skipped - another check is already running")
                return
            
            # Check if checker is properly configured
            if not self.checker.is_configured():
                print("Automated check skipped - checker not configured")
                return
            
            print("Starting automated grade check...")
            # Start check without progress updates for automated checks
            self.grade_checker_manager.start_check(show_progress=False)
        except Exception as e:
            print(f"Error starting automated check: {e}")

    def _on_auto_check_finished(self, changes):
        """Handle completion of automated check with error handling"""
        try:
            print(f"Automated check completed with {len(changes)} changes")
            
            if changes:
                for change in changes:
                    # Show notifications that don't auto-close
                    self.show_notification_safe(
                        "Cambio en Calificaciones",
                        change,
                        QSystemTrayIcon.Information,
                        0  # 0 means the notification won't auto-close
                    )
                
                # Update main window display if visible
                if self.main_window and hasattr(self.main_window, 'update_grades_display'):
                    self.main_window.update_grades_display()
        except Exception as e:
            print(f"Error in _on_auto_check_finished: {e}")

    def _on_auto_check_error(self, error_msg):
        """Handle error during automated check"""
        try:
            print(f"Automated check error: {error_msg}")
            # Don't show error notifications for automated checks to avoid spam
            # Just log the error
        except Exception as e:
            print(f"Error in _on_auto_check_error: {e}")

    def show_notification_safe(self, title, message, icon_type=QSystemTrayIcon.Information, duration=5000):
        """Show notification with error handling"""
        try:
            if self.isVisible():
                self.showMessage(title, message, icon_type, duration)
        except Exception as e:
            print(f"Error showing notification: {e}")
    
    def show_window_safe(self):
        """Show the main window with error handling"""
        try:
            self.show_window()
        except Exception as e:
            print(f"Error in show_window_safe: {e}")
    
    def show_window(self):
        """Show the main window"""
        try:
            if self.main_window:
                self.main_window.show()
                self.main_window.activateWindow()
                self.main_window.raise_()
        except Exception as e:
            print(f"Error showing main window: {e}")
    
    def check_grades_safe(self):
        """Manual grade check from tray with error handling"""
        try:
            self.check_grades()
        except Exception as e:
            print(f"Error in check_grades_safe: {e}")

    def check_grades(self):
        """Manual grade check from tray"""
        try:
            self.show_window()
            if self.main_window and hasattr(self.main_window, 'check_grades'):
                self.main_window.check_grades()
        except Exception as e:
            print(f"Error in manual grade check: {e}")
            self.show_notification_safe(
                "Error",
                "Error al verificar calificaciones",
                QSystemTrayIcon.Critical
            )
    
    def quit_app_safe(self):
        """Quit the application with error handling"""
        try:
            self.quit_app()
        except Exception as e:
            print(f"Error in quit_app_safe: {e}")
            QApplication.instance().quit()

    def quit_app(self):
        """Quit the application"""
        try:
            # Stop automation timer
            self.stop_automation()
            
            # Clean up any running grade checks
            if self.grade_checker_manager.is_check_running():
                self.grade_checker_manager.cancel_check()
            
            QApplication.instance().quit()
        except Exception as e:
            print(f"Error quitting application: {e}")
            QApplication.instance().quit()

    def cleanup(self):
        """Clean up resources before destruction"""
        try:
            self.stop_automation()
            if self.grade_checker_manager.is_check_running():
                self.grade_checker_manager.cancel_check()
        except Exception as e:
            print(f"Error in cleanup: {e}")