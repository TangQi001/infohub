"""Encrypted database values, with legacy plaintext reads for rolling upgrades."""
from sqlalchemy import Text
from sqlalchemy.types import TypeDecorator
from . import vault

PREFIX = "vault:v1:"

def protect(value, *, force=False):
    if not value or (value.startswith(PREFIX) and not force):
        return value or ""
    return PREFIX + vault.encrypt_json(value)

def reveal(value):
    if not value:
        return ""
    if value.startswith(PREFIX):
        result = vault.decrypt_json(value[len(PREFIX):])
        if not isinstance(result, str):
            raise vault.VaultError("Encrypted value is not a string")
        return result
    return value

class EncryptedText(TypeDecorator):
    impl = Text
    cache_ok = True

    def process_bind_param(self, value, dialect):
        return protect(value, force=True)

    def process_result_value(self, value, dialect):
        return reveal(value)
