"""Credential and token management via OS keyring with safe test fallback."""

from __future__ import annotations

from typing import Dict, Optional

from .logger import get_logger
from .models import validate_credentials

logger = get_logger("auth")

SERVICE_NAME = "verificador-notas"


class AuthManager:
    """Stores and retrieves Moodle API tokens securely using OS keyring."""

    def __init__(self, use_keyring: bool = True):
        self.use_keyring = use_keyring
        self._memory_tokens: Dict[str, str] = {}
        self._keyring = None
        if use_keyring:
            try:
                import keyring
                from keyring.backends import fail

                backend = keyring.get_keyring()
                if isinstance(backend, fail.Keyring):
                    logger.warning("No secure OS keyring backend available; using session memory fallback.")
                else:
                    self._keyring = keyring
                    logger.info(f"Using keyring backend: {backend.__class__.__name__}")
            except Exception as exc:
                logger.warning(f"Keyring unavailable ({exc}); using session memory fallback.")

    @staticmethod
    def validate_login_inputs(username: str, password: str) -> tuple[str, str]:
        return validate_credentials(username, password)

    def store_token(self, username: str, token: str) -> bool:
        self._memory_tokens[username] = token
        if self._keyring is not None:
            try:
                self._keyring.set_password(SERVICE_NAME, username, token)
                return True
            except Exception as exc:
                logger.error(f"Failed storing token in keyring: {exc}")
                return False
        return True

    def get_token(self, username: str) -> Optional[str]:
        if not username:
            return None
        if username in self._memory_tokens:
            return self._memory_tokens[username]
        if self._keyring is not None:
            try:
                token = self._keyring.get_password(SERVICE_NAME, username)
                if token:
                    self._memory_tokens[username] = token
                return token
            except Exception as exc:
                logger.error(f"Failed reading token from keyring: {exc}")
        return None

    def clear_token(self, username: str) -> None:
        self._memory_tokens.pop(username, None)
        if self._keyring is not None and username:
            try:
                self._keyring.delete_password(SERVICE_NAME, username)
            except Exception:
                pass
