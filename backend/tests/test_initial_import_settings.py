import copy
import json

import pytest

from app.credentials import CredentialStore
from app.search_service import SearchService
from app.initial_import_settings import export_initial_import_settings, validate_initial_import_settings, InitialImportSettingsError
from app.initial_import_snapshot import create_initial_import_snapshot, inspect_initial_import_snapshot
from app.initial_import_stage import prepare_initial_import
from test_initial_import_snapshot import source_pair

SECRET = 'synthetic-do-not-transfer-api-key'
SCRIPT = 'async function search(query) { return [{title: query, url: "https://example.test/", content: "合成"}]; }'


def settings(root):
    credentials = CredentialStore(root)
    SearchService(credentials).save('owner', {'revision': 0, 'result_size': 5, 'max_requests': 3,
        'selected_service_id': 'custom', 'services': [
            {'id': 'custom', 'kind': 'custom_js', 'name': '合成搜索', 'options': {'search_script': SCRIPT}, 'secret_updates': {}},
            {'id': 'exa', 'kind': 'exa', 'name': 'Exa', 'options': {}, 'secret_updates': {'api_key': SECRET}}]})
    credentials.set('learning-preferences:owner', json.dumps({'conflict_policy': 'ask', 'search': {'mode': 'external', 'service_id': 'custom'}, 'teacher_display_name': '合成老师'}))
    credentials.set('material-ocr:owner', json.dumps({'provider_profile_id': 'profile', 'provider_model_id': 'model'}))
    credentials.set('python-plugin:owner', json.dumps({'enabled': True, 'timeout_seconds': 45, 'memory_mb': 512, 'revision': 2}))
    credentials.set('provider:synthetic', SECRET)
    credentials.set('obsidian-local:owner', json.dumps({'root_path': '/private/computer/vault', 'enabled': True}))
    credentials.set('sync-v3-pairings', 'must not copy pairing authority')
    return credentials


def test_confirmed_configuration_export_keeps_scripts_and_choices_but_not_authority(tmp_path):
    source = settings(tmp_path / 'credentials')
    before = source.store_path.read_bytes()
    document = export_initial_import_settings(source, 'owner')
    entries = validate_initial_import_settings(document, 'owner')
    raw = json.dumps(document, ensure_ascii=False)
    assert SECRET not in raw and '/private/computer/vault' not in raw and 'pairing authority' not in raw
    search = entries['search-settings:owner']
    assert search['selected_service_id'] == 'custom'
    assert search['services'][0]['options']['search_script'] == SCRIPT
    assert all(service['secrets'] == {} for service in search['services'])
    assert entries['material-ocr:owner'] == {'provider_profile_id': 'profile', 'provider_model_id': 'model'}
    assert entries['python-plugin:owner']['enabled'] is False
    assert entries['python-plugin:owner']['timeout_seconds'] == 45
    assert entries['learning-preferences:owner']['teacher_display_name'] == '合成老师'
    assert source.store_path.read_bytes() == before


@pytest.mark.parametrize('injection', ['secret', 'execution', 'pairing', 'owner'])
def test_import_document_cannot_reintroduce_excluded_authority(tmp_path, injection):
    document = export_initial_import_settings(settings(tmp_path / 'credentials'), 'owner')
    document = copy.deepcopy(document)
    if injection == 'secret': document['entries']['search-settings:owner']['services'][1]['secrets']['api_key'] = SECRET
    if injection == 'execution': document['entries']['python-plugin:owner']['enabled'] = True
    if injection == 'pairing': document['entries']['sync-v3-pairings'] = {'peers': []}
    if injection == 'owner': document['owner_id'] = 'other'
    with pytest.raises(InitialImportSettingsError):
        validate_initial_import_settings(document, 'owner')


def test_snapshot_and_stage_reencrypt_only_confirmed_settings_with_new_local_key(tmp_path):
    credentials = settings(tmp_path / 'old-credentials')
    with source_pair(tmp_path) as (main, learning):
        snapshot = tmp_path / 'snapshot'
        result = create_initial_import_snapshot(main.database_path, learning.database_path, snapshot, credentials=credentials)
    assert result == inspect_initial_import_snapshot(snapshot)
    assert (snapshot / 'settings.json').exists()
    assert not list(snapshot.rglob('master.key')) and not list(snapshot.rglob('secrets.enc'))
    stage = tmp_path / 'stage'
    report = prepare_initial_import(snapshot, stage, device_id='new-android-device')
    assert report['settings_included'] and report['settings_count'] == 4
    target = CredentialStore(stage / 'runtime' / 'credentials')
    assert set(target.names()) == set(export_initial_import_settings(credentials, 'owner')['entries'])
    assert not target.has('provider:synthetic') and not target.has('sync-v3-pairings')
    assert target.key_path.read_bytes() != credentials.key_path.read_bytes()
    assert json.loads(target.get('search-settings:owner'))['services'][0]['options']['search_script'] == SCRIPT
    assert SECRET.encode() not in target.store_path.read_bytes()
