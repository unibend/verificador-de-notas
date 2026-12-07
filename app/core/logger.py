"""Pure-Python sanitized logging backed by rotating files and SQLite."""

from __future__ import annotations

import logging
import logging.handlers
import re
from datetime import datetime
from typing import Optional

from .paths import get_logs_dir

_CONFIGURED = False


class SecureFormatter(logging.Formatter):
    """Formatter that redacts tokens, passwords, and credentials from log messages."""

    SENSITIVE_PATTERNS = (
        (r'(wstoken|token)["\']?\s*[:=]\s*["\']?([a-zA-Z0-9_-]{8,})["\']?', r"\1: [REDACTED]"),
        (r'(password|passwd)["\']?\s*[:=]\s*["\']?([^"\'\s]{3,})["\']?', r"\1: [REDACTED]"),
        (r'(Authorization)["\']?\s*[:=]\s*["\']?([^"\']+)["\']?', r"\1: [REDACTED]"),
        (r'(api[_-]?key)["\']?\s*[:=]\s*["\']?([a-zA-Z0-9_-]{8,})["\']?', r"\1: [REDACTED]"),
        (r'(username)["\']?\s*[:=]\s*["\']?([^"\'\s]+)["\']?', r"\1: [REDACTED]"),
        (r'(session[_-]?id)["\']?\s*[:=]\s*["\']?([a-zA-Z0-9_-]{8,})["\']?', r"\1: [REDACTED]"),
    )

    def __init__(self, fmt: Optional[str] = None, datefmt: Optional[str] = None, sanitize: bool = True):
        super().__init__(fmt, datefmt)
        self.sanitize = sanitize

    def format(self, record: logging.LogRecord) -> str:
        if not self.sanitize:
            return super().format(record)

        original_msg = record.msg
        original_args = record.args
        try:
            rendered = record.getMessage()
            record.msg = self.sanitize_text(rendered)
            record.args = ()
            return super().format(record)
        finally:
            record.msg = original_msg
            record.args = original_args

    @classmethod
    def sanitize_text(cls, message: str) -> str:
        if not message:
            return message
        sanitized = message
        for pattern, replacement in cls.SENSITIVE_PATTERNS:
            sanitized = re.sub(pattern, replacement, sanitized, flags=re.IGNORECASE)
        return sanitized


class RepositoryLogHandler(logging.Handler):
    """Writes sanitized log records into StorageRepository without circular imports."""

    def __init__(self, repository):
        super().__init__()
        self.repository = repository

    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = self.format(record)
            exc_text = None
            if record.exc_info and self.formatter:
                exc_text = SecureFormatter.sanitize_text(self.formatter.formatException(record.exc_info))
            self.repository.add_log(
                timestamp=datetime.fromtimestamp(record.created).strftime("%Y-%m-%d %H:%M:%S"),
                level=record.levelname,
                logger_name=record.name,
                module=record.module,
                func_name=record.funcName,
                line_no=record.lineno,
                message=msg,
                exception=exc_text,
            )
        except Exception:
            self.handleError(record)


def setup_logging(repository=None, level: int = logging.INFO, enable_file: bool = True) -> logging.Logger:
    """Configure the root application logger."""
    global _CONFIGURED
    root_logger = logging.getLogger("verificador_notas")
    root_logger.setLevel(logging.DEBUG)

    for h in root_logger.handlers[:]:
        root_logger.removeHandler(h)

    console_fmt = SecureFormatter("%(levelname)s - %(name)s - %(message)s")
    console_handler = logging.StreamHandler()
    console_handler.setLevel(level)
    console_handler.setFormatter(console_fmt)
    root_logger.addHandler(console_handler)

    if enable_file:
        try:
            log_file = get_logs_dir() / f"verificador_{datetime.now().strftime('%Y%m%d')}.log"
            file_handler = logging.handlers.RotatingFileHandler(
                log_file, maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8"
            )
            file_handler.setLevel(logging.DEBUG)
            file_handler.setFormatter(
                SecureFormatter("%(asctime)s - %(name)s - %(levelname)s - %(funcName)s:%(lineno)d - %(message)s")
            )
            root_logger.addHandler(file_handler)
        except OSError:
            pass

    if repository is not None:
        db_handler = RepositoryLogHandler(repository)
        db_handler.setLevel(logging.DEBUG)
        db_handler.setFormatter(SecureFormatter("%(message)s"))
        root_logger.addHandler(db_handler)

    _CONFIGURED = True
    return root_logger


def get_logger(name: Optional[str] = None) -> logging.Logger:
    """Retrieve a namespaced logger."""
    if not _CONFIGURED:
        setup_logging(enable_file=False)
    if name:
        return logging.getLogger(f"verificador_notas.{name}")
    return logging.getLogger("verificador_notas")
