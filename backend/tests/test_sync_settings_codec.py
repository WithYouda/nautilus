"""Isolated service-produced settings, migration round trips and export boundaries."""
import asyncio
import copy
import json
from types import SimpleNamespace

import pytest

from app.adaptive_preferences import AdaptivePreferencesService
from app.credentials import CredentialStore
from app.personas import PersonaService
from app.preferences import PreferencesService
from app.search_service import SearchService
from app.sync_settings_codec import (
    FAMILIES, SyncSettingsCodecError, family_of, merge_settings, split_settings, validate_business,
)


OWNER = "synthetic-owner"
CANARY = "synthetic-device-secret-canary"
LOCAL_PATH = "/home/synthetic/local-path-canary"
CONFIGURATION = {"scenario": "concepts", "method": "socratic", "start": "try_first", "help": "one_hint"}


@pytest.fixture
def settings_samples(tmp_path):
    credentials = CredentialStore(tmp_path / "credentials")
    search = SearchService(credentials)
    services = []
    for entry in search.catalog():
        secrets = {field["key"]: CANARY for field in entry["fields"] if field["type"] == "secret"}
        options = {}
        if entry["kind"] == "custom_js":
            options = {"search_script": "async function search() { return '" + LOCAL_PATH + "'; }"}
        if entry["kind"] == "searxng":
            options = {"url": "https://example.test/" + CANARY, "username": CANARY}
        services.append({"id": entry["kind"], "kind": entry["kind"], "name": entry["label"],
                         "options": options, "secret_updates": secrets})
    search.save(OWNER, {"revision": 0, "services": services, "selected_service_id": "exa",
                       "result_size": 17, "max_requests": 5, "knowledge_max_requests": 6})
    preferences = PreferencesService(credentials, search)
    preferences.save(OWNER, {
        "conflict_policy": "materials", "teaching_mode": "adaptive", "teacher_display_name": "合成老师",
        "statistics_timezone": "Asia/Shanghai", "show_answer_metrics": True,
        "suggestion_model": {"provider_profile_id": CANARY, "provider_model_id": "device-model"},
        "title_model": None,
        "search": {"mode": "external", "service_id": "exa", "parameters": {
            "query": LOCAL_PATH, "includeDomains": ["example.test"], "maxAgeHours": 12,
        }},
    })

    # Exercise real accept/dismiss writes without querying answers or invoking
    # a model. Candidate discovery is outside this codec's setting boundary.
    adaptive = AdaptivePreferencesService(SimpleNamespace(database=None), None, credentials)
    candidates = {}
    for identifier, scenario in (("legacy-opaque-candidate", "concepts"), ("other-candidate", "coding")):
        configuration = {**CONFIGURATION, "scenario": scenario}
        candidates[identifier] = {"id": identifier, "configuration": configuration, "reason": "合成依据",
            "source": {"kind": "conversation", "scope_id": "chat", "answer_id": identifier, "start": 0, "end": 2},
            "original_text": "偏好", "_user_text": "偏好"}
    adaptive._candidates = lambda owner: candidates
    adaptive.change(OWNER, {"action": "accept", "candidate_id": "legacy-opaque-candidate",
                           "expected_revision": 0, "request_key": LOCAL_PATH})
    adaptive.change(OWNER, {"action": "dismiss", "candidate_id": "other-candidate",
                           "expected_revision": 1, "request_key": CANARY})

    parents = lambda owner, kind, scope_id: (scope_id, None) if kind == "plan" else ("plan", "task")
    persona = PersonaService(SimpleNamespace(credentials=credentials, model_control=SimpleNamespace(_parent_scope=parents)))
    preview = asyncio.run(persona.preview(OWNER, {
        "request_key": "preview", "package": {
            "format": "nautilus.persona", "schema_version": 1, "name": "合成导师", "description": "温和简明",
            "style": {"address": "同学", "traits": ["先做一小步"]},
        },
    }))
    state = persona.change(OWNER, {"action": "confirm", "preview_id": preview["preview_id"],
                                  "expected_revision": 0, "request_key": CANARY})
    identifier = state["active_id"]
    for kind in ("plan", "task", "conversation", "discussion"):
        persona.set_scope(OWNER, kind, "scope-" + kind, {"selection": identifier, "expected_revision": state["revision"]})
        state = persona.get(OWNER)

    return {family: json.loads(credentials.get(family + ":" + OWNER)) for family in FAMILIES}


def test_real_service_samples_roundtrip_and_exclude_device_material(settings_samples):
    for family, original in settings_samples.items():
        key = family + ":" + OWNER
        business, local = split_settings(key, original)
        validate_business(family, business)
        exported = json.dumps(business, ensure_ascii=False)
        assert CANARY not in exported and LOCAL_PATH not in exported
        assert merge_settings(key, business, local) == original
        # Caller edits to either result cannot mutate the original legacy value.
        before = copy.deepcopy(original)
        merged = merge_settings(key, business, local)
        merged.clear()
        business.clear()
        local.clear()
        assert original == before


def test_field_classification_is_explicit(settings_samples):
    learning, local = split_settings("learning-preferences:" + OWNER, settings_samples["learning-preferences"])
    assert learning == {"conflict_policy": "materials", "search": {"mode": "external"},
                        "teaching_mode": "adaptive", "teacher_display_name": "合成老师", "statistics_timezone": "Asia/Shanghai"}
    assert set(local) == {"context_compaction", "prompts", "show_answer_metrics", "suggestion_model", "title_model", "search"}
    assert local["context_compaction"] == settings_samples["learning-preferences"]["context_compaction"]
    search, local = split_settings("search-settings:" + OWNER, settings_samples["search-settings"])
    assert search == {"result_size": 17, "max_requests": 5, "knowledge_max_requests": 6}
    assert set(local) == {"revision", "services", "selected_service_id", "timeout_seconds"}
    for family in ("adaptive-learning", "persona-profiles"):
        business, local = split_settings(family + ":" + OWNER, settings_samples[family])
        assert "requests" not in business
        assert local == {"requests": settings_samples[family]["requests"]}


def test_known_legacy_dictionaries_are_not_rewritten(settings_samples):
    samples = {
        "learning-preferences": {"conflict_policy": "ask", "search": {"mode": "off"}},
        "search-settings": {"revision": 1, "services": [{"id": "bing", "kind": "bing", "name": "Bing", "options": {}, "secrets": {}}],
                            "selected_service_id": "bing", "result_size": 10, "timeout_seconds": 30, "max_requests": 3},
        "adaptive-learning": copy.deepcopy(settings_samples["adaptive-learning"]),
        "persona-profiles": copy.deepcopy(settings_samples["persona-profiles"]),
    }
    samples["persona-profiles"].pop("assignments")
    style = samples["persona-profiles"]["profiles"][0]["versions"][0]["style"]
    for field in ("character_name", "identity", "scenario_rules"):
        style.pop(field)
    for family, value in samples.items():
        business, local = split_settings(family + ":" + OWNER, value)
        assert merge_settings(family + ":" + OWNER, business, local) == value


def test_external_mode_does_not_configure_a_local_service_or_erase_existing_choices(settings_samples):
    business, local = split_settings("learning-preferences:" + OWNER, settings_samples["learning-preferences"])
    assert merge_settings("learning-preferences:" + OWNER, business, {})["search"] == {"mode": "external"}
    for mode in ("off", "native"):
        business["search"]["mode"] = mode
        merged = merge_settings("learning-preferences:" + OWNER, business, local)
        assert merged["search"] == {"mode": mode, **local["search"]}
        assert split_settings("learning-preferences:" + OWNER, merged) == (business, local)


def historical_model(identifier):
    return {"provider_profile_id": "historical-provider", "provider_model_id": "historical-model",
            "model_id": "synthetic-model", "provider_display_name": "历史模型", "timeout_seconds": 600,
            "reasoning": {"mode": "auto", "effort": "medium", "budget_tokens": 1024},
            "captured_at": "2026-10-25T00:00:00Z", "layers": [
                {"kind": "global", "id": identifier, "revision": "synthetic", "override": {
                    "model": {"provider_profile_id": CANARY, "provider_model_id": "local-model"},
                    "timeout_seconds": 30, "reasoning": None,
                }},
            ]}


def test_persona_model_history_uses_existing_allowlist_and_matches_local_layers_by_id_version(settings_samples):
    original = copy.deepcopy(settings_samples["persona-profiles"])
    first = original["profiles"][0]
    first["versions"][0]["model"] = historical_model(LOCAL_PATH)
    second = copy.deepcopy(first)
    second["id"] = "other-profile"
    second["versions"][0]["model"] = historical_model("another-device-layer")
    original["profiles"].append(second)
    key = "persona-profiles:" + OWNER
    business, local = split_settings(key, original)
    assert CANARY not in json.dumps(business) and LOCAL_PATH not in json.dumps(business)
    assert "historical-provider" not in json.dumps(business) and "timeout_seconds" not in json.dumps(business)
    assert business["profiles"][0]["versions"][0]["model"]["model_id"] == "synthetic-model"
    assert merge_settings(key, business, local) == original
    business["profiles"].reverse()
    merged = merge_settings(key, business, local)
    assert merged["profiles"][0]["versions"][0]["model"]["layers"][0]["id"] == "another-device-layer"
    assert merged["profiles"][1]["versions"][0]["model"]["layers"][0]["id"] == LOCAL_PATH
    # A local overlay for another revision is retained in storage but cannot
    # attach itself to a different remote profile/version.
    retained = copy.deepcopy(local)
    business["profiles"][0]["versions"][0]["version"] = 2
    assert "layers" not in merge_settings(key, business, local)["profiles"][0]["versions"][0]["model"]
    assert local == retained


def mutate(value, path, replacement):
    for key in path[:-1]:
        value = value[key]
    value[path[-1]] = replacement


@pytest.mark.parametrize("family,path", [
    ("learning-preferences", ("api_key",)),
    ("learning-preferences", ("search", "cookie")),
    ("learning-preferences", ("search", "parameters", "api_key")),
    ("learning-preferences", ("suggestion_model", "endpoint")),
    ("search-settings", ("services", 0, "activation")),
    ("search-settings", ("services", 0, "options", "script_path")),
    ("search-settings", ("services", 0, "secrets", "cookie")),
    ("adaptive-learning", ("rules", 0, "api_key")),
    ("adaptive-learning", ("rules", 0, "configuration", "endpoint")),
    ("adaptive-learning", ("rules", 0, "source", "path")),
    ("adaptive-learning", ("history", 0, "permission")),
    ("adaptive-learning", ("dismissed", "other-candidate", "activation")),
    ("persona-profiles", ("profiles", 0, "versions", 0, "style", "tools")),
    ("persona-profiles", ("profiles", 0, "versions", 0, "endpoint")),
])
def test_unknown_fields_fail_closed_at_every_mixed_depth(settings_samples, family, path):
    value = copy.deepcopy(settings_samples[family])
    mutate(value, path, CANARY)
    with pytest.raises(SyncSettingsCodecError) as caught:
        split_settings(family + ":" + OWNER, value)
    assert CANARY not in str(caught.value) and path[-1] not in str(caught.value)


@pytest.mark.parametrize("family,path,replacement", [
    ("learning-preferences", ("show_answer_metrics",), "true"),
    ("learning-preferences", ("statistics_timezone",), ["UTC"]),
    ("learning-preferences", ("search", "mode"), {}),
    ("learning-preferences", ("search", "parameters", "maxAgeHours"), True),
    ("learning-preferences", ("search", "parameters", "includeDomains"), [1]),
    ("search-settings", ("result_size",), True),
    ("search-settings", ("services", 0, "options", "language"), {"api_key": CANARY}),
    ("search-settings", ("services", 1, "secrets", "api_key"), None),
    ("adaptive-learning", ("schema_version",), True),
    ("adaptive-learning", ("rules", 0, "enabled"), 1),
    ("adaptive-learning", ("rules", 0, "source", "end"), False),
    ("adaptive-learning", ("dismissed", "other-candidate"), CANARY),
    ("persona-profiles", ("revision",), True),
    ("persona-profiles", ("profiles", 0, "versions", 0, "schema_version"), True),
    ("persona-profiles", ("profiles", 0, "versions", 0, "style", "traits"), [1]),
])
def test_wrong_types_are_not_coerced(settings_samples, family, path, replacement):
    value = copy.deepcopy(settings_samples[family])
    mutate(value, path, replacement)
    with pytest.raises(SyncSettingsCodecError):
        split_settings(family + ":" + OWNER, value)


@pytest.mark.parametrize("family,path,replacement", [
    ("adaptive-learning", ("dismissed",), {"": CONFIGURATION}),
    ("adaptive-learning", ("dismissed",), {7: CONFIGURATION}),
    ("adaptive-learning", ("dismissed",), {"candidate": {**CONFIGURATION, "api_key": CANARY}}),
    ("adaptive-learning", ("requests",), {"request": {"secret": CANARY}}),
    ("persona-profiles", ("requests",), {"request": {"secret": CANARY}}),
    ("persona-profiles", ("assignments",), {"goal:goal": None}),
    ("persona-profiles", ("assignments",), {"global:default": None}),
    ("persona-profiles", ("assignments",), {"plan:": None}),
    ("persona-profiles", ("assignments",), {"conversation:chat": {"activation": True}}),
])
def test_dynamic_maps_have_typed_key_and_value_domains(settings_samples, family, path, replacement):
    value = copy.deepcopy(settings_samples[family])
    mutate(value, path, replacement)
    with pytest.raises(SyncSettingsCodecError):
        split_settings(family + ":" + OWNER, value)


@pytest.mark.parametrize("family,path,replacement", [
    ("search-settings", ("services", 0, "options", "language"), "invalid language!"),
    ("search-settings", ("services", 0, "options", "depth"), "advanced"),
    ("search-settings", ("services", 0, "secrets", "api_key"), CANARY),
    ("search-settings", ("services", 0, "id"), "invalid/id"),
    ("adaptive-learning", ("rules", 0, "configuration", "method"), "practice_first"),
    ("persona-profiles", ("profiles", 0, "versions", 0, "style", "traits"), [""]),
])
def test_existing_validator_semantics_remain_enforced(settings_samples, family, path, replacement):
    value = copy.deepcopy(settings_samples[family])
    mutate(value, path, replacement)
    # The fixture's try_first remains valid for practice_first; use an
    # explicitly incompatible configuration to exercise the existing validator.
    if family == "adaptive-learning":
        value["rules"][0]["configuration"]["start"] = "explain_first"
    with pytest.raises(SyncSettingsCodecError):
        split_settings(family + ":" + OWNER, value)


@pytest.mark.parametrize("family,local_field", [
    ("learning-preferences", "show_answer_metrics"),
    ("search-settings", "services"),
    ("adaptive-learning", "requests"),
    ("persona-profiles", "requests"),
])
def test_business_validation_rejects_local_sections_and_missing_aggregates(settings_samples, family, local_field):
    business, local = split_settings(family + ":" + OWNER, settings_samples[family])
    business[local_field] = local[local_field]
    with pytest.raises(SyncSettingsCodecError):
        validate_business(family, business)
    with pytest.raises(SyncSettingsCodecError):
        validate_business(family, {})


def test_model_history_cannot_hide_unclassified_fields_or_import_device_layers(settings_samples):
    original = copy.deepcopy(settings_samples["persona-profiles"])
    version = original["profiles"][0]["versions"][0]
    version["model"] = historical_model("local")
    business, local = split_settings("persona-profiles:" + OWNER, original)
    business["profiles"][0]["versions"][0]["model"]["layers"] = []
    with pytest.raises(SyncSettingsCodecError):
        validate_business("persona-profiles", business)
    version["model"]["api_key"] = CANARY
    with pytest.raises(SyncSettingsCodecError):
        split_settings("persona-profiles:" + OWNER, original)
    clean_business, _ = split_settings("persona-profiles:" + OWNER, settings_samples["persona-profiles"])
    for binding in ({"api_key": CANARY}, {"model_id": "overwrite-portable-history"}, {"layers": []}):
        with pytest.raises(SyncSettingsCodecError):
            merge_settings("persona-profiles:" + OWNER, clean_business, {"persona_model_bindings": {"p": {"1": binding}}})
    for overlay in ({"p": {"01": []}}, {"p": {"1": [{"api_key": CANARY}]}}, {"p": {"1": {}}}):
        with pytest.raises(SyncSettingsCodecError):
            merge_settings("persona-profiles:" + OWNER, clean_business, {"persona_model_layers": overlay})


@pytest.mark.parametrize("key", ["learning-preferences", "search-settings:", "adaptive-learning: ",
                                "persona-profiles:owner:other", " learning-preferences:owner", "search-settings:owner\n"])
def test_malformed_business_keys_are_rejected(key):
    with pytest.raises(SyncSettingsCodecError):
        family_of(key)


def test_unrelated_keys_are_left_to_the_credential_store():
    assert family_of("provider:synthetic") is None
    assert family_of("sync-v3-payload-key") is None
    for family in FAMILIES:
        assert family_of(family + ":" + OWNER) == family
    with pytest.raises(SyncSettingsCodecError):
        split_settings("provider:synthetic", {})
