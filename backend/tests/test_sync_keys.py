import pytest
from app.credentials import CredentialStore
from app.sync_keys import KEY_NAME,load_payload_cipher
from app.sync_registry import prepare_setting_export,SyncRegistryError
from app.sync_storage import SyncStorageError


def test_device_key_reopens_existing_ciphertext_and_is_never_exported(tmp_path):
    store=CredentialStore(tmp_path/'credentials')
    cipher=load_payload_cipher(store)
    encrypted=cipher.seal(b'synthetic payload')
    assert load_payload_cipher(CredentialStore(tmp_path/'credentials')).open(encrypted)==b'synthetic payload'
    key=store.get(KEY_NAME)
    assert key.encode() not in store.store_path.read_bytes()
    with pytest.raises(SyncRegistryError,match='excluded_export_setting'):
        prepare_setting_export('credential_store',KEY_NAME,key)
    other=load_payload_cipher(CredentialStore(tmp_path/'other'))
    with pytest.raises(SyncStorageError,match='cipher_invalid'):
        other.open(encrypted)


def test_corrupt_saved_key_is_not_silently_rotated(tmp_path):
    store=CredentialStore(tmp_path/'credentials');store.set(KEY_NAME,'invalid-synthetic-key')
    with pytest.raises(SyncStorageError,match='key_invalid'):
        load_payload_cipher(store)
    assert store.get(KEY_NAME)=='invalid-synthetic-key'
