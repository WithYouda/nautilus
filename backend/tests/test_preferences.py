import pytest

from app.credentials import CredentialStore
from app.preferences import PreferencesError, PreferencesService
from app.search_adapters import SearchError
from app.search_service import SearchService


def service(tmp_path):
    store = CredentialStore(tmp_path / "credentials")
    search = SearchService(store)
    return PreferencesService(store, search), store, search


def test_owner_defaults_are_private_and_persist(tmp_path):
    preferences, store, search = service(tmp_path)
    assert preferences.get("owner-a") == {"conflict_policy": "ask", "search": {"mode": "off"}, "teaching_mode": "stepwise", "teacher_display_name": "老师", "statistics_timezone": None, "show_answer_metrics": False, "suggestion_model": None, "title_model": None}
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
    assert client.get("/api/preferences").json() == {"conflict_policy": "ask", "search": {"mode": "off"}, "teaching_mode": "stepwise", "teacher_display_name": "老师", "statistics_timezone": None, "show_answer_metrics": False, "suggestion_model": None, "title_model": None}
    updated = {"conflict_policy": "balanced", "search": {"mode": "native"}, "teaching_mode": "stepwise", "teacher_display_name": "老师", "statistics_timezone": None, "show_answer_metrics": False, "suggestion_model": None, "title_model": None}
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
