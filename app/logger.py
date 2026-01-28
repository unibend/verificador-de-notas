"""
Comprehensive logging system for Verificador de Notas UNETI v3.0
Provides secure logging with sensitive data sanitization
"""

import logging
import logging.handlers
import os
import sys
from datetime import datetime
import re
import sqlite3
import threading
from .database_manager import DatabaseManager

class SecureFormatter(logging.Formatter):
    """Custom formatter that sanitizes sensitive information"""

    def __init__(self, fmt=None, datefmt=None, sanitize=True):
        super().__init__(fmt, datefmt)
        self.sanitize = sanitize

    def format(self, record):
        if self.sanitize and hasattr(record, 'getMessage'):
            # Sanitize the message before formatting
            original_msg = record.getMessage()
            sanitized_msg = self._sanitize_message(original_msg)
            # Temporarily replace the message for formatting
            original_args = record.args
            record.msg = sanitized_msg
            record.args = ()

            result = super().format(record)

            # Restore original values
            record.msg = original_msg
            record.args = original_args

            return result

        return super().format(record)

    def _sanitize_message(self, message):
        """Remove or mask sensitive information from log messages"""
        if not message:
            return message

        # Patterns to look for and sanitize
        sensitive_patterns = [
            # API tokens
            (r'token["\']?\s*[:=]\s*["\']?([a-zA-Z0-9]{10,})["\']?', r'token: [REDACTED]'),
            # Passwords
            (r'password["\']?\s*[:=]\s*["\']?([^"\']{3,})["\']?', r'password: [REDACTED]'),
            # Authorization headers
            (r'Authorization["\']?\s*[:=]\s*["\']?([^"\']+)["\']?', r'Authorization: [REDACTED]'),
            # API keys
            (r'api[_-]?key["\']?\s*[:=]\s*["\']?([a-zA-Z0-9]{10,})["\']?', r'api_key: [REDACTED]'),
            # Moodle credentials
            (r'username["\']?\s*[:=]\s*["\']?([^"\']+)["\']?', r'username: [REDACTED]'),
            # Session IDs
            (r'session[_-]?id["\']?\s*[:=]\s*["\']?([a-zA-Z0-9]{10,})["\']?', r'session_id: [REDACTED]'),
            # Generic key-value patterns that might contain sensitive data
            (r'(["\'])([a-zA-Z_]+)(["\'])?\s*[:=]\s*["\']?([a-zA-Z0-9]{15,})["\']?', r'\1\2\3: [REDACTED]'),
        ]

        sanitized = message
        for pattern, replacement in sensitive_patterns:
            sanitized = re.sub(pattern, replacement, sanitized, flags=re.IGNORECASE)

        return sanitized

class SQLiteHandler(logging.Handler):
    """Logging handler that stores logs in a SQLite database"""
    
    def __init__(self):
        super().__init__()
        self.db_manager = DatabaseManager.get_instance()
        
    def emit(self, record):
        try:
            msg = self.format(record)
            exc_text = None
            if record.exc_info and self.formatter:
                exc_text = self.formatter.formatException(record.exc_info)
            # Explicitly use the logs database via DatabaseManager
            self.db_manager.add_log(record, msg, exc_text)
        except Exception:
            self.handleError(record)

def setup_logging(log_level=logging.INFO, log_to_file=True, max_log_size=10*1024*1024, sanitize_logs=True):
    """Set up comprehensive logging for the application"""

    # Create logger
    logger = logging.getLogger('verificador_notas')
    # Set root logger to DEBUG so it passes everything to handlers
    # Individual handlers will then filter based on their own levels
    logger.setLevel(logging.DEBUG)

    # Remove existing handlers to avoid duplicates
    for handler in logger.handlers[:]:
        logger.removeHandler(handler)

    # Create formatters
    file_formatter = SecureFormatter(
        '%(asctime)s - %(name)s - %(levelname)s - %(funcName)s:%(lineno)d - %(message)s',
        sanitize=sanitize_logs
    )
    console_formatter = SecureFormatter(
        '%(levelname)s - %(name)s - %(message)s',
        sanitize=sanitize_logs
    )

    # Console handler (for development and debugging)
    # Use sys.__stdout__ or sys.stdout depending on availability (important for executables)
    try:
        console_stream = sys.stdout if sys.stdout else sys.__stdout__
    except AttributeError:
        console_stream = sys.__stdout__

    if console_stream:
        console_handler = logging.StreamHandler(console_stream)
        console_handler.setLevel(log_level)  # Use requested log_level for console
        console_handler.setFormatter(console_formatter)
        logger.addHandler(console_handler)

    # File and Database handlers
    if log_to_file:
        try:
            # Use QStandardPaths for persistent platform-specific storage
            from PySide6.QtCore import QStandardPaths, QCoreApplication
            
            # Get the standard app data location for the current platform
            base_dir = QStandardPaths.writableLocation(QStandardPaths.AppLocalDataLocation)
            
            # If QStandardPaths returned a generic path (which happens if called before QApplication)
            # or if it doesn't contain our app name, let's make it explicit.
            if not base_dir or "VerificadorNotas" not in base_dir:
                # Get the generic data location
                generic_dir = QStandardPaths.writableLocation(QStandardPaths.GenericDataLocation)
                if not generic_dir:
                    base_dir = os.path.expanduser("~/.local/share/VerificadorNotas")
                else:
                    base_dir = os.path.join(generic_dir, "VerificadorNotas")
                
            log_dir = os.path.join(base_dir, 'logs')
            os.makedirs(log_dir, exist_ok=True)

            log_file = os.path.join(log_dir, f'verificador_notas_{datetime.now().strftime("%Y%m%d")}.log')

            # Rotating file handler
            file_handler = logging.handlers.RotatingFileHandler(
                log_file,
                maxBytes=max_log_size,
                backupCount=5
            )
            file_handler.setLevel(log_level)  # Use requested log_level for file
            file_handler.setFormatter(file_formatter)
            logger.addHandler(file_handler)

            # SQLite handler
            sqlite_handler = SQLiteHandler()
            sqlite_handler.setLevel(logging.DEBUG)  # Always capture EVERYTHING (DEBUG+) in DB
            sqlite_handler.setFormatter(file_formatter)
            logger.addHandler(sqlite_handler)

        except Exception as e:
            # Fallback to console if file logging fails
            console_handler.emit(
                logging.LogRecord(
                    'verificador_notas', logging.ERROR, '', 0,
                    f'Failed to set up file logging: {e}', (), None
                )
            )

    return logger

def get_logger(name=None):
    """Get a logger instance for a specific module"""
    if name:
        return logging.getLogger(f'verificador_notas.{name}')
    return logging.getLogger('verificador_notas')

def log_security_event(event_type, details=None, user=None):
    """Log a security-related event"""
    logger = get_logger('security')
    message = f"Security Event: {event_type}"
    if user:
        message += f" - User: {user}"
    if details:
        message += f" - Details: {details}"

    logger.warning(message)

def log_authentication_attempt(username, success, ip_address=None, user_agent=None):
    """Log authentication attempts for security monitoring"""
    logger = get_logger('auth')
    status = "SUCCESS" if success else "FAILED"

    message = f"Authentication attempt: {status} for user '{username}'"
    if ip_address:
        message += f" from IP {ip_address}"
    if user_agent:
        message += f" via {user_agent}"

    if success:
        logger.info(message)
    else:
        logger.warning(message)

def log_api_call(function_name, success=True, response_time=None, error_message=None):
    """Log API calls for monitoring and debugging"""
    logger = get_logger('api')
    status = "SUCCESS" if success else "FAILED"

    message = f"API Call: {function_name} - {status}"
    if response_time:
        message += f" - Response time: {response_time:.2f}s"
    if error_message:
        message += f" - Error: {error_message}"

    if success:
        logger.debug(message)
    else:
        logger.error(message)

def log_error_context(error, context=None, user=None):
    """Log errors with additional context for debugging"""
    logger = get_logger('errors')

    message = f"Error occurred: {str(error)}"
    if context:
        message += f" - Context: {context}"
    if user:
        message += f" - User: {user}"

    logger.error(message, exc_info=True)

def get_log_db_path():
    """Get the path to the centralized database"""
    return DatabaseManager.get_instance().db_path

def get_log_entries(limit=100, level=None, search=None):
    """Retrieve the latest log entries from the database"""
    return DatabaseManager.get_instance().get_logs(limit=limit, level=level, search=search)

# Global logger instance
logger = setup_logging()
