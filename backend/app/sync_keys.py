"""Device-local V3 payload encryption key, never part of sync business settings."""
from cryptography.fernet import Fernet

from .sync_storage import PayloadCipher, SyncStorageError

KEY_NAME = "sync-v3-payload-key"


def load_payload_cipher(credentials):
    # CredentialStore already enforces protected files and authenticated
    # encryption. Serialize first-key creation with its existing local lock.
    with credentials._lock:
        key = credentials.get(KEY_NAME)
        if key is None:
            key = Fernet.generate_key().decode("ascii")
            credentials.set(KEY_NAME,key)
        try:
            return PayloadCipher(key.encode("ascii"))
        except (ValueError,UnicodeError) as error:
            # A damaged existing key must not be replaced, orphaning history.
            raise SyncStorageError("sync_payload_key_invalid") from error
