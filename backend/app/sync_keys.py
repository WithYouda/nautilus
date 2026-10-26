"""Device-local V3 payload encryption key, never part of sync business settings."""
from cryptography.fernet import Fernet

from .sync_storage import PayloadCipher, SyncStorageError

KEY_NAME = "sync-v3-payload-key"


def load_transport_device_id(credentials):
    """The offline host and the iroh child use the same permanent identity."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
    from .sync_sidecar import local_identity_secret
    return Ed25519PrivateKey.from_private_bytes(local_identity_secret(credentials)).public_key().public_bytes(
        Encoding.Raw, PublicFormat.Raw).hex()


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
