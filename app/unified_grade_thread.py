from PySide6.QtCore import QThread, Signal, QObject
import traceback

class UnifiedGradeCheckerThread(QThread):
    """Unified threading system for grade checking that works in both main window and tray modes"""
    
    # Signals
    finished = Signal(list)  # Emitted when checking is done with list of changes
    error = Signal(str)  # Emitted when an error occurs
    progress = Signal(str)  # Emitted for progress updates
    
    def __init__(self, checker, parent=None):
        super().__init__(parent)
        self.checker = checker
        self._is_cancelled = False
    
    def run(self):
        """Main thread execution"""
        try:
            from .logger import get_logger
            logger = get_logger('grade_thread')
            logger.info("Starting grade check process")
            
            self.progress.emit("Verificando conexión a internet...")
            
            if not self.checker.check_internet_connectivity():
                logger.error("Network connectivity check failed")
                self.error.emit("No hay conexión a internet o el sitio de UNETI no está disponible")
                return
            
            if self._is_cancelled:
                logger.info("Grade check cancelled before token validation")
                return
            
            self.progress.emit("Validando credenciales...")
            
            if not self.checker.validate_token():
                logger.error("Token validation failed")
                self.error.emit("Token inválido o faltante")
                return
            
            if self._is_cancelled:
                logger.info("Grade check cancelled after validation")
                return
            
            self.progress.emit("Obteniendo calificaciones...")
            logger.debug("Requesting all grades from checker")
            
            current_grades_data = self.checker.get_all_grades()
            if not current_grades_data:
                logger.error("Failed to retrieve any grade data")
                self.error.emit("Error al recuperar calificaciones")
                return
            
            if self._is_cancelled:
                return
            
            self.progress.emit("Comparando con calificaciones anteriores...")
            
            # Get previous grades from model
            previous_grades = self.checker.load_previous_grades()
            logger.info(f"Comparing current state with {len(previous_grades)} previous grade items")
            changes, _ = self.checker.compare_grades(current_grades_data, previous_grades)
            
            if self._is_cancelled:
                return
            
            self.progress.emit("Guardando calificaciones...")
            
            # Save current grades to model
            logger.debug(f"Persistence: Saving {len(changes) if changes else 0} changes and new state")
            self.checker.save_current_grades(current_grades_data)
            
            if self._is_cancelled:
                return
            
            self.progress.emit("Completado")
            logger.info(f"Grade check finished successfully. {len(changes) if changes else 0} changes found.")
            self.finished.emit(changes if changes else [])
            
        except Exception as e:
            error_msg = f"Error durante la verificación: {str(e)}"
            logger.critical(error_msg, exc_info=True)
            self.error.emit(error_msg)
    
    def cancel(self):
        """Cancel the current operation"""
        self._is_cancelled = True
        if self.isRunning():
            self.terminate()
            self.wait(1000)  # Wait up to 1 second for graceful termination

class GradeCheckerManager(QObject):
    """Manager for unified grade checking that coordinates between main window and tray"""
    
    # Signals
    check_started = Signal()
    check_finished = Signal(list)  # List of changes
    check_error = Signal(str)
    progress_update = Signal(str)
    
    def __init__(self, checker, parent=None):
        super().__init__(parent)
        self.checker = checker
        self.current_thread = None
        self.is_running = False
    
    def start_check(self, show_progress=True):
        """Start a grade check operation"""
        if self.is_running:
            print("Grade check already running, skipping...")
            return
        
        self.is_running = True
        self.check_started.emit()
        
        self.current_thread = UnifiedGradeCheckerThread(self.checker)
        self.current_thread.finished.connect(self._on_check_finished)
        self.current_thread.error.connect(self._on_check_error)
        
        if show_progress:
            self.current_thread.progress.connect(self.progress_update)
        
        self.current_thread.start()
    
    def _on_check_finished(self, changes):
        """Handle successful completion of grade check"""
        self.is_running = False
        self.check_finished.emit(changes)
        self._cleanup_thread()
    
    def _on_check_error(self, error_msg):
        """Handle error during grade check"""
        self.is_running = False
        self.check_error.emit(error_msg)
        self._cleanup_thread()
    
    def _cleanup_thread(self):
        """Clean up the current thread"""
        if self.current_thread:
            self.current_thread.deleteLater()
            self.current_thread = None
    
    def cancel_check(self):
        """Cancel the current grade check if running"""
        if self.current_thread and self.current_thread.isRunning():
            self.current_thread.cancel()
            self.is_running = False
            self._cleanup_thread()
    
    def is_check_running(self):
        """Check if a grade check is currently running"""
        return self.is_running
