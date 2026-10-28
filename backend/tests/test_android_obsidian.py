"""SAF adaptation preserves existing snapshot/revocation behavior and rejects unsafe FDs."""
import importlib.util
import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.learning_domain import DomainError
from app.main import create_app
from conftest import build_settings
from test_ai_conversations import authorize, create_task, start_conversation
from test_obsidian_local import search
from test_knowledge_scope import run_for, invoke

source = Path(__file__).resolve().parents[2] / 'native/python-probe/app/src/main/python/android_vault.py'
spec = importlib.util.spec_from_file_location('android_vault_checks', source)
android_vault = importlib.util.module_from_spec(spec)
spec.loader.exec_module(android_vault)
TREE = 'content://com.android.externalstorage.documents/tree/primary%3ADocuments%2FVault'


class LocalProvider:
    """Emulate SAF returning an already-open FD, including following unsafe links."""
    def __init__(self, root):
        self.root = root
        self.allowed = True
        self.opens = []

    def expectedPath(self, tree):
        assert tree == TREE
        return str(self.root)

    def permitted(self, tree):
        return tree == TREE and self.allowed

    def open(self, tree, relative):
        assert self.permitted(tree)
        self.opens.append(relative)
        return os.open(self.root / relative, os.O_RDONLY | os.O_NONBLOCK)


def test_android_saf_snapshot_lifecycle_and_shared_knowledge_read(tmp_path):
    root = tmp_path / 'Vault'; root.mkdir()
    (root / 'note.md').write_text('Synthetic local vault note\nsecond line\n')
    (root / '.obsidian').mkdir()
    (root / '.obsidian' / 'private.md').write_text('not a note source')
    platform = LocalProvider(root)
    factory = lambda credentials, materials: android_vault.AndroidObsidianService(credentials, materials, platform)
    with TestClient(create_app(build_settings(tmp_path / 'app'), obsidian_service_factory=factory)) as client:
        authorize(client)
        scope = start_conversation(client, create_task(client))
        connected = client.put('/api/obsidian/connection', json={'root_path': TREE, 'expected_revision': None})
        assert connected.status_code == 200, connected.text
        connection = connected.json()['connection']
        assert connection['root_path'] == TREE and connection['vault_name'] == 'Vault'
        before = len(platform.opens)
        assert client.get('/api/obsidian/connection').json()['connection'] == connection
        assert len(platform.opens) == before  # viewing settings never scans the vault
        result = search(client, scope, connection).json()
        assert [item['relative_path'] for item in result['items']] == ['note.md']
        token = result['items'][0]['selection_token']
        endpoint = f'/api/obsidian/conversation/{scope}'
        saved = client.post(endpoint + '/capture', json={'selection_token': token})
        assert saved.status_code == 201, saved.text
        version = saved.json()
        assert version['content'] == 'Synthetic local vault note\nsecond line\n'
        assert TREE not in version['provenance_json'] and str(root) not in version['provenance_json']
        assert client.get(endpoint + f"/versions/{version['id']}/source-status").json()['status'] == 'same_as_snapshot'
        selection = {'mode': 'only', 'version_ids': [], 'knowledge_base': {
            'kind': 'obsidian_local', 'connection_id': connection['connection_id'], 'connection_revision': 1}}
        assert client.put(f'/api/conversation-state/conversation/{scope}', json={
            'expected_revision': 0, 'source_scope': selection}).status_code == 200
        identity = client.get('/api/auth/status').json()['identity']
        run, _ = run_for(client, scope, identity, selection)
        automatic = json.loads(invoke(run, params={'query': 'Synthetic'})['content'])
        assert automatic['items'][0]['text'] == 'Synthetic local vault note\nsecond line'
        (root / 'note.md').write_text('Changed external note\n')
        assert client.get(endpoint + f"/versions/{version['id']}/source-status").json()['status'] == 'changed'
        assert client.post(endpoint + '/capture', json={'selection_token': token}).status_code == 409
        assert client.post('/api/obsidian/connection/disconnect', json={'expected_revision': 1}).status_code == 200
        before = len(platform.opens)
        assert search(client, scope, connection).status_code == 409
        assert client.get(endpoint + f"/versions/{version['id']}/source-status").json()['status'] == 'disconnected'
        assert len(platform.opens) == before
        assert (root / 'note.md').read_text() == 'Changed external note\n'


def test_android_saf_refuses_symlinks_root_replacement_and_permission_loss(tmp_path):
    root = tmp_path / 'Vault'; root.mkdir()
    outside = tmp_path / 'private.md'; outside.write_text('outside secret')
    (root / 'note.md').write_text('inside')
    (root / 'link.md').symlink_to(outside)
    platform = LocalProvider(root)
    with android_vault.AndroidVault(TREE, platform) as vault:
        failures = []
        assert vault.notes(failures) == ['note.md']
        assert vault.read('link.md')['status'] == 'unsupported'
        assert vault.read('missing.md')['status'] == 'missing'
        os.mkfifo(root / 'pipe.md')
        before = len(platform.opens)
        assert vault.read('pipe.md')['status'] == 'unsupported'
        assert len(platform.opens) == before  # never ask the provider to open a FIFO
        before = len(platform.opens)
        platform.allowed = False
        with pytest.raises(DomainError, match='obsidian_vault_unavailable'):
            vault.read('note.md')
        assert len(platform.opens) == before
        platform.allowed = True
        root.rename(tmp_path / 'moved')
        root.mkdir()
        (root / 'note.md').write_text('replacement')
        with pytest.raises(DomainError, match='obsidian_vault_unavailable'):
            vault.read('note.md')


def test_android_saf_revocation_during_read_closes_descriptors(tmp_path, monkeypatch):
    root = tmp_path / 'Vault'; root.mkdir()
    (root / 'note.md').write_bytes(b'x' * (1024 * 1024 + 1))
    platform = LocalProvider(root)
    real_read = os.read
    def revoke_after_first_chunk(fd, size):
        data = real_read(fd, size)
        platform.allowed = False
        return data
    with android_vault.AndroidVault(TREE, platform) as vault:
        monkeypatch.setattr(os, 'read', revoke_after_first_chunk)
        with pytest.raises(DomainError, match='obsidian_vault_unavailable'):
            vault.read('note.md')
        assert list(vault._paths) == [vault.descriptor]


def test_android_saf_does_not_accept_other_providers_or_uri_escapes():
    assert android_vault.valid_tree(TREE)
    for invalid in ('/storage/emulated/0/Documents/Vault', TREE + '/document/other',
                    TREE + '?q=1', TREE.replace('externalstorage', 'cloud'),
                    TREE.replace('Vault', '..%2FPrivate'), 'content://[invalid/tree/x'):
        assert not android_vault.valid_tree(invalid)


def test_android_saf_pins_both_mount_views_instead_of_assuming_same_device(tmp_path, monkeypatch):
    root = tmp_path / 'Vault'; root.mkdir()
    (root / 'note.md').write_text('synthetic')
    platform = LocalProvider(root)
    original = os.lstat
    mount = [90001]
    def app_mount(path, *args, **kwargs):
        value = original(path, *args, **kwargs)
        fields = list(value)
        fields[2] = mount[0]
        return os.stat_result(fields)
    monkeypatch.setattr(os, 'lstat', app_mount)
    with android_vault.AndroidVault(TREE, platform) as vault:
        assert vault.read('note.md')['raw'] == b'synthetic'
        mount[0] += 1
        with pytest.raises(DomainError, match='obsidian_vault_unavailable'):
            vault.read('note.md')
