from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QSystemTrayIcon
import platform
import subprocess

class UnifiedNotificationManager(QObject):
    """Unified notification system that works across main window and tray"""
    
    # Signals
    notification_requested = Signal(str, str, dict)  # title, message, details
    
    def __init__(self, parent=None):
        super().__init__(parent)
        self.tray_icon = None
        self.main_window = None
    
    def set_tray_icon(self, tray_icon):
        """Set the system tray icon for notifications"""
        self.tray_icon = tray_icon
    
    def set_main_window(self, main_window):
        """Set the main window for notifications"""
        self.main_window = main_window
    
    def show_notification(self, title, message, details=None, notification_type="info"):
        """Show a unified notification"""
        try:
            # Always show system notification
            self._show_system_notification(title, message)
            
            # If main window is visible, also show in the window
            if self.main_window and self.main_window.isVisible():
                self._show_window_notification(title, message, details)
            
        except Exception as e:
            print(f"Error showing notification: {e}")
    
    def _show_system_notification(self, title, message):
        """Show cross-platform system notification"""
        try:
            # Sanitize inputs to prevent injection
            safe_title = self._sanitize_input(title)
            safe_message = self._sanitize_input(message)
            
            if platform.system() == "Windows":
                # Windows toast notification - use shell=False for security
                subprocess.run([
                    "powershell", "-Command",
                    f"[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime]::CreateToastNotifier('Verificador de Notas').Show((New-Object Windows.UI.Notifications.ToastNotification -ArgumentList (New-Object Windows.Data.Xml.Dom.XmlDocument).LoadXml('<toast><visual><binding template=\"ToastText02\"><text id=\"1\">{safe_title}</text><text id=\"2\">{safe_message}</text></binding></visual></toast>')))"
                ], check=False, shell=False)
            elif platform.system() == "Linux":
                # Linux desktop notification
                subprocess.run(["notify-send", safe_title, safe_message], check=False, shell=False)
            elif platform.system() == "Darwin":  # macOS
                # macOS notification - escape quotes properly
                escaped_message = safe_message.replace('"', '\\"')
                escaped_title = safe_title.replace('"', '\\"')
                subprocess.run(["osascript", "-e", f'display notification "{escaped_message}" with title "{escaped_title}"'], check=False, shell=False)
        except Exception as e:
            print(f"Error showing system notification: {e}")
    
    def _sanitize_input(self, text):
        """Sanitize input to prevent command injection"""
        if not text:
            return ""
        # Remove potentially dangerous characters
        dangerous_chars = [';', '&', '|', '`', '$', '(', ')', '<', '>', '\n', '\r']
        sanitized = text
        for char in dangerous_chars:
            sanitized = sanitized.replace(char, '')
        # Limit length to prevent buffer overflow
        return sanitized[:500]
    
    def _show_window_notification(self, title, message, details):
        """Show notification in the main window"""
        try:
            if self.main_window and hasattr(self.main_window, 'show_notification'):
                self.main_window.show_notification(title, message, details)
        except Exception as e:
            print(f"Error showing window notification: {e}")
    
    def show_grade_change_notification(self, course_name, assignment_name, old_grade, new_grade):
        """Show a specific grade change notification"""
        if old_grade is not None:
            title = "🎓 Calificación Actualizada"
            message = f"En '{course_name}': {assignment_name}\nDe {old_grade} a {new_grade}"
        else:
            title = "🎓 Nueva Calificación"
            message = f"En '{course_name}': {assignment_name}\nCalificación: {new_grade}"
        
        details = {
            'course': course_name,
            'assignment': assignment_name,
            'old_grade': old_grade,
            'new_grade': new_grade,
            'type': 'grade_change'
        }
        
        self.show_notification(title, message, details)

    def show_course_added_notification(self, course_name):
        """Show notification for a new course"""
        title = "📚 Nuevo Curso"
        message = f"Se ha detectado un nuevo curso: {course_name}"
        self.show_notification(title, message, {'course': course_name, 'type': 'course_added'})

    def show_course_removed_notification(self, course_name):
        """Show notification for a removed course"""
        title = "🗑️ Curso Removido"
        message = f"El curso '{course_name}' ya no está en tu lista."
        self.show_notification(title, message, {'course': course_name, 'type': 'course_removed'})

    def show_deadline_updated_notification(self, course_name, assignment_name, new_date):
        """Show notification for a deadline update"""
        title = "⏰ Plazo Actualizado"
        message = f"Fecha actualizada para '{assignment_name}' en '{course_name}': {new_date}"
        self.show_notification(title, message, {'course': course_name, 'assignment': assignment_name, 'date': new_date, 'type': 'deadline_updated'})

    def show_failure_notification(self, error_message):
        """Show notification for program failure"""
        title = "❌ Error de Ejecución"
        message = f"El programa ha fallado: {error_message}"
        self.show_notification(title, message, {'error': error_message, 'type': 'failure'}, notification_type="error")

    def show_error_notification(self, error_message):
        """Show an error notification"""
        self.show_notification("❌ Error", error_message, notification_type="error")
    
    def show_info_notification(self, title, message):
        """Show an info notification"""
        self.show_notification(title, message, notification_type="info")
