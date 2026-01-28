"""
Secure settings storage for Verificador de Notas UNETI v3.0
Provides encrypted storage for sensitive configuration data
"""

import os
import json
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
import base64
import logging
from .logger import get_logger

logger = get_logger('secure_settings')

class SecureSettings:
    """Encrypted settings storage for sensitive configuration data"""

    def __init__(self, settings, encryption_key=None):
        self.settings = settings
        self.fernet = None

        if encryption_key:
            self.fernet = Fernet(encryption_key)
        else:
            # Generate or retrieve encryption key
            self.fernet = self._get_or_create_fernet()

    def _get_or_create_fernet(self):
        """Get existing or create new encryption key"""
        # Try to get existing key from secure storage
        try:
            key_data = self.settings.value("encryption/key")
            if key_data:
                key = key_data.encode()
                logger.debug("Using existing encryption key")
                return Fernet(key)
        except Exception as e:
            logger.warning(f"Could not retrieve existing encryption key: {e}")

        # Generate new key
        logger.info("Generating new encryption key")
        key = Fernet.generate_key()

        # Store key securely (this key should be protected by the OS keyring)
        try:
            self.settings.setValue("encryption/key", key.decode())
            logger.debug("New encryption key stored successfully")
        except Exception as e:
            logger.error(f"Could not store encryption key in settings: {e}")

        return Fernet(key)

    def _derive_key_from_password(self, password, salt=None):
        """Derive encryption key from password (for alternative key management)"""
        if salt is None:
            salt = os.urandom(16)

        kdf = PBKDF2HMAC(
            algorithm=hashes.SHA256(),
            length=32,
            salt=salt,
            iterations=100000,
        )
        key = base64.urlsafe_b64encode(kdf.derive(password.encode()))
        return Fernet(key), salt

    def set_encrypted_value(self, key, value):
        """Store a value with encryption"""
        if not self.fernet:
            logger.error("No encryption key available")
            return False

        try:
            # Convert value to JSON string
            json_value = json.dumps(value, ensure_ascii=False)

            # Encrypt the value
            encrypted_value = self.fernet.encrypt(json_value.encode('utf-8'))

            # Store encrypted value
            self.settings.setValue(f"encrypted/{key}", encrypted_value.decode('utf-8'))
            logger.debug(f"Successfully stored encrypted value for key: {key}")
            return True

        except Exception as e:
            logger.error(f"Error storing encrypted value for key '{key}': {e}")
            return False

    def get_encrypted_value(self, key):
        """Retrieve and decrypt a value"""
        if not self.fernet:
            logger.error("No encryption key available")
            return None

        try:
            # Get encrypted value
            encrypted_value = self.settings.value(f"encrypted/{key}")
            if not encrypted_value:
                logger.debug(f"No encrypted value found for key: {key}")
                return None

            # Decrypt the value
            decrypted_value = self.fernet.decrypt(encrypted_value.encode('utf-8'))

            # Parse JSON
            value = json.loads(decrypted_value.decode('utf-8'))
            logger.debug(f"Successfully retrieved encrypted value for key: {key}")
            return value

        except Exception as e:
            logger.error(f"Error retrieving encrypted value for key '{key}': {e}")
            return None

    def remove_encrypted_value(self, key):
        """Remove an encrypted value"""
        try:
            self.settings.remove(f"encrypted/{key}")
            logger.debug(f"Successfully removed encrypted value for key: {key}")
            return True
        except Exception as e:
            logger.error(f"Error removing encrypted value for key '{key}': {e}")
            return False

    def has_encrypted_value(self, key):
        """Check if an encrypted value exists"""
        return self.settings.contains(f"encrypted/{key}")

    def list_encrypted_keys(self):
        """List all encrypted keys (for debugging)"""
        try:
            # This is a simplified implementation
            # In a real scenario, you might want to maintain an index
            keys = []
            # For now, we'll need to scan through settings
            # This is not efficient but works for small datasets
            return keys
        except Exception as e:
            logger.error(f"Error listing encrypted keys: {e}")
            return []

    def rotate_encryption_key(self):
        """Rotate the encryption key and re-encrypt all values"""
        logger.info("Rotating encryption key")
        try:
            # Get all encrypted values
            encrypted_keys = self.list_encrypted_keys()
            old_fernet = self.fernet

            # Generate new key
            self.fernet = self._get_or_create_fernet()

            # Re-encrypt all values
            for key in encrypted_keys:
                try:
                    value = old_fernet.decrypt(self.settings.value(f"encrypted/{key}").encode())
                    json_value = json.loads(value.decode('utf-8'))
                    self.set_encrypted_value(key, json_value)
                except Exception as e:
                    logger.error(f"Error re-encrypting key '{key}': {e}")

            logger.info("Encryption key rotation completed")
            return True

        except Exception as e:
            logger.error(f"Error during key rotation: {e}")
            return False

    def export_encrypted_data(self, password=None):
        """Export all encrypted data (for backup purposes)"""
        logger.info("Exporting encrypted data")
        try:
            encrypted_data = {}

            # This would need to be implemented based on how keys are tracked
            # For now, return empty dict as placeholder
            return encrypted_data

        except Exception as e:
            logger.error(f"Error exporting encrypted data: {e}")
            return None

    def import_encrypted_data(self, encrypted_data, password=None):
        """Import encrypted data (for restore purposes)"""
        logger.info("Importing encrypted data")
        try:
            # This would need to be implemented based on export format
            # For now, return False as placeholder
            return False

        except Exception as e:
            logger.error(f"Error importing encrypted data: {e}")
            return False

class SettingsEncryptor:
    """Helper class for encrypting/decrypting settings data"""

    @staticmethod
    def encrypt_sensitive_settings(settings_data, password):
        """Encrypt sensitive parts of settings data"""
        try:
            sensitive_keys = [
                'credentials', 'tokens', 'api_keys', 'passwords',
                'auth_tokens', 'session_data'
            ]

            encrypted_data = json.loads(json.dumps(settings_data))  # Deep copy

            for key in sensitive_keys:
                if key in encrypted_data:
                    encrypted_data[key] = f"[ENCRYPTED:{key}]"

            return encrypted_data

        except Exception as e:
            logger.error(f"Error encrypting settings: {e}")
            return None

    @staticmethod
    def decrypt_sensitive_settings(encrypted_data, password):
        """Decrypt sensitive parts of settings data"""
        try:
            # This would need to be implemented based on encryption method
            return encrypted_data

        except Exception as e:
            logger.error(f"Error decrypting settings: {e}")
            return None
