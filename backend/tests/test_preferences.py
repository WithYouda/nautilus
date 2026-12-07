import json

import pytest

from app.credentials import CredentialStore
from app.preferences import DEFAULT_COMPACTION, DEFAULT_PROMPTS, PreferencesError, PreferencesService
from app.search_adapters import SearchError
from app.search_service import SearchService


def service(tmp_path):
    store = CredentialStore(tmp_path / "credentials")
    search = SearchService(store)
    return PreferencesService(store, search), store, search


def test_owner_defaults_are_private_and_persist(tmp_path):
    preferences, store, search = service(tmp_path)
    assert preferences.get("owner-a") == {"context_compaction": DEFAULT_COMPACTION, "conflict_policy": "ask", "search": {"mode": "off"}, "teaching_mode": "stepwise", "teacher_display_name": "老师", "statistics_timezone": None, "show_answer_metrics": False, "suggestion_model": None, "title_model": None, "prompts": dict.fromkeys(DEFAULT_PROMPTS), "default_prompts": DEFAULT_PROMPTS}
    service_id = search.get("owner-a")["selected_service_id"]
    saved = preferences.save("owner-a", {"conflict_policy": "materials", "search": {"mode": "external", "service_id": service_id}})
    assert saved == preferences.get("owner-a")
    assert preferences.get("owner-b")["search"] == {"mode": "off"}
    assert b"learning-preferences:" not in store.store_path.read_bytes()
    assert PreferencesService(store, search).get("owner-a") == saved


def test_unknown_service_and_unexpected_fields_are_rejected(tmp_path):
    preferences, _, search = service(tmp_path)
    with pytest.raises(PreferencesError):
        preferences.save("owner-a", {"conflict_policy": "ask", "search": {"mode": "external", "service_id": "missing"}})
    with pytest.raises(PreferencesError):
        preferences.save("owner-a", {"conflict_policy": "ask", "search": {"mode": "off"}, "secret": "x"})
    with pytest.raises(PreferencesError):
        preferences.save("owner-a", {"conflict_policy": "invalid", "search": {"mode": "off"}})
    service_id = search.get("owner-a")["selected_service_id"]
    with pytest.raises(SearchError):
        preferences.save("owner-a", {"conflict_policy": "ask", "search": {"mode": "external", "service_id": service_id, "parameters": {"unrecognized": "x"}}})


def test_preferences_route_requires_identity_and_saves_owner_defaults(client):
    assert client.get("/api/preferences").status_code == 401
    token = client.app.state.settings.runtime_token_path.read_text(encoding="utf-8")
    assert client.post("/api/auth/authorize", json={"access_token": token}).status_code == 200
    assert client.get("/api/preferences").json() == {"context_compaction": DEFAULT_COMPACTION, "conflict_policy": "ask", "search": {"mode": "off"}, "teaching_mode": "stepwise", "teacher_display_name": "老师", "statistics_timezone": None, "show_answer_metrics": False, "suggestion_model": None, "title_model": None, "prompts": dict.fromkeys(DEFAULT_PROMPTS), "default_prompts": DEFAULT_PROMPTS}
    updated = {"context_compaction": DEFAULT_COMPACTION, "conflict_policy": "balanced", "search": {"mode": "native"}, "teaching_mode": "stepwise", "teacher_display_name": "老师", "statistics_timezone": None, "show_answer_metrics": False, "suggestion_model": None, "title_model": None, "prompts": dict.fromkeys(DEFAULT_PROMPTS), "default_prompts": DEFAULT_PROMPTS}
    assert client.put("/api/preferences", json=updated).json() == updated
    assert client.get("/api/preferences").json() == updated
    assert client.put("/api/preferences", json={**updated, "unknown": True}).status_code == 422


def test_teacher_display_name_is_independent_and_legacy_saves_preserve_it(tmp_path):
    preferences, store, search = service(tmp_path)
    defaults = preferences.get('owner-a')
    saved = preferences.save('owner-a', {**defaults, 'teacher_display_name': '  阿澜  '})
    assert saved['teacher_display_name'] == '阿澜'
    assert preferences.get('owner-b')['teacher_display_name'] == '老师'
    saved.pop('teacher_display_name')
    assert preferences.save('owner-a', saved)['teacher_display_name'] == '阿澜'
    assert preferences.save('owner-a', {**saved, 'teacher_display_name': '  '})['teacher_display_name'] == '老师'
    with pytest.raises(PreferencesError):
        preferences.save('owner-a', {**saved, 'teacher_display_name': '名'*41})


def test_statistics_timezone_persists_without_changing_other_owner_or_legacy_saves(tmp_path):
    preferences, store, search = service(tmp_path)
    defaults = preferences.get('owner-a')
    saved = preferences.save('owner-a', {**defaults, 'statistics_timezone': '  America/New_York  '})
    assert saved['statistics_timezone'] == 'America/New_York'
    assert PreferencesService(store, search).get('owner-a') == saved
    assert preferences.get('owner-b')['statistics_timezone'] is None
    saved.pop('statistics_timezone')
    assert preferences.save('owner-a', saved)['statistics_timezone'] == 'America/New_York'
    for invalid in ('Unknown/Zone', '', 8):
        with pytest.raises(PreferencesError):
            preferences.save('owner-a', {**saved, 'statistics_timezone': invalid})
        assert preferences.get('owner-a')['statistics_timezone'] == 'America/New_York'
    assert preferences.save('owner-a', {**saved, 'statistics_timezone': None})['statistics_timezone'] is None


def test_answer_metrics_setting_is_private_persistent_and_preserved_by_older_clients(tmp_path):
    preferences, store, search = service(tmp_path)
    saved = preferences.save('one', {**preferences.get('one'), 'show_answer_metrics': True})
    assert PreferencesService(store, search).get('one')['show_answer_metrics'] is True
    assert preferences.get('two')['show_answer_metrics'] is False
    saved.pop('show_answer_metrics')
    assert preferences.save('one', saved)['show_answer_metrics'] is True
    with pytest.raises(PreferencesError):
        preferences.save('one', {**saved, 'show_answer_metrics': 'true'})


def test_prompt_overrides_are_private_normalized_and_local(tmp_path):
    from app.sync_settings_codec import split_settings, merge_settings, SyncSettingsCodecError
    prefs, store, _ = service(tmp_path)
    legacy = {'conflict_policy': 'ask', 'search': {'mode': 'off'}}
    store.set('learning-preferences:a', json.dumps(legacy))
    assert prefs.get('a')['prompts'] == dict.fromkeys(DEFAULT_PROMPTS)
    custom = {key: f'自定义 {key}' for key in DEFAULT_PROMPTS}
    updated = prefs.save('a', {**legacy, 'prompts': custom, 'default_prompts': {'ignored': True}})
    assert updated['default_prompts'] == DEFAULT_PROMPTS
    updated['default_prompts'].clear()
    assert prefs.get('a')['default_prompts'] == DEFAULT_PROMPTS
    assert prefs.save('a', legacy)['prompts'] == custom
    assert prefs.get('b')['prompts'] == dict.fromkeys(DEFAULT_PROMPTS)
    key = 'learning-preferences:a'
    raw = json.loads(store.get(key))
    business, local = split_settings(key, raw)
    assert 'default_prompts' not in raw and 'prompts' not in business and local['prompts'] == custom
    assert merge_settings(key, business, local) == raw
    for reset in (None, '', '   ', DEFAULT_PROMPTS):
        overrides = {k: reset[k] if isinstance(reset, dict) else reset for k in DEFAULT_PROMPTS}
        assert prefs.save('a', {**legacy, 'prompts': overrides})['prompts'] == dict.fromkeys(DEFAULT_PROMPTS)
    for invalid in ([], {'other': None}, {'title': 23}, {'ocr': '字' * 8001}):
        with pytest.raises(PreferencesError):
            prefs.save('a', {**legacy, 'prompts': invalid})
        with pytest.raises(SyncSettingsCodecError):
            split_settings(key, {**raw, 'prompts': invalid})


def test_preferences_accept_all_four_full_length_prompts(client):
    token = client.app.state.settings.runtime_token_path.read_text()
    assert client.post('/api/auth/authorize', json={'access_token': token}).is_success
    prefs = client.get('/api/preferences').json()
    prefs['prompts'] = dict.fromkeys(DEFAULT_PROMPTS, '图' * 8000)
    assert client.put('/api/preferences', json=prefs).json() == prefs
