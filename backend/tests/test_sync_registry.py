"""The S1 registry is an inventory gate, not a working sync adapter."""
import ast
import copy
import json
from pathlib import Path

import pytest

from app.db import Database
from app.coach_reminders import ReminderSettings, StudyTime
from app.learning_storage import open_learning_database
from app.search_catalog import SEARCH_CATALOG
from app.sync_registry import (
    CLASSIFICATIONS, REGISTRY_PATH, SyncRegistryError, load_registry,
    prepare_export_record, prepare_setting_export, require_complete_support,
    setting_definition, validate_schema_coverage, validate_settings_coverage,
)


ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def registry():
    return load_registry()


@pytest.fixture
def databases(tmp_path):
    # No trial data, credential files or default data directory are opened.
    main = Database(tmp_path / "main.db", ROOT / "backend/app/migrations")
    learning = open_learning_database(tmp_path / "learning.db")
    try:
        yield {"main": main.connection, "learning": learning.connection}
    finally:
        main.close()
        learning.close()


def test_registry_covers_actual_migrated_schemas(databases, registry):
    main = validate_schema_coverage(databases["main"], "main", registry)
    learning = validate_schema_coverage(databases["learning"], "learning", registry)
    assert (main.tables, main.columns) == (19, 208)
    assert (learning.tables, learning.columns) == (112, 1000)
    assert registry["partitions"]["main"]["migration_ceiling"] == 10
    assert registry["partitions"]["learning"]["migration_ceiling"] == 50


@pytest.mark.parametrize("partition", ["main", "learning"])
def test_unknown_table_refuses_coverage(databases, registry, partition):
    databases[partition].execute("CREATE TABLE unclassified_business (id TEXT PRIMARY KEY)")
    with pytest.raises(SyncRegistryError, match="unclassified_table"):
        validate_schema_coverage(databases[partition], partition, registry)


@pytest.mark.parametrize("partition", ["main", "learning"])
def test_unknown_field_refuses_coverage(databases, registry, partition):
    databases[partition].execute("ALTER TABLE local_identity ADD COLUMN future_setting TEXT")
    with pytest.raises(SyncRegistryError, match="unclassified_column"):
        validate_schema_coverage(databases[partition], partition, registry)


def test_generated_column_is_not_hidden_from_coverage(databases, registry):
    databases["main"].execute(
        "ALTER TABLE local_identity ADD COLUMN secret_copy TEXT GENERATED ALWAYS AS (device_id)"
    )
    with pytest.raises(SyncRegistryError, match="unclassified_column"):
        validate_schema_coverage(databases["main"], "main", registry)


def test_existing_schema_and_migration_semantics_cannot_silently_drift(databases, registry):
    changed = copy.deepcopy(registry)
    changed["partitions"]["main"]["tables"]["message"]["columns"]["content"]["schema"]["type"] = "BLOB"
    with pytest.raises(SyncRegistryError, match="registered_column_schema_changed"):
        validate_schema_coverage(databases["main"], "main", changed)
    changed = copy.deepcopy(registry)
    changed["partitions"]["main"]["tables"]["message"]["schema_sql_sha256"] = "0" * 64
    with pytest.raises(SyncRegistryError, match="registered_schema_changed"):
        validate_schema_coverage(databases["main"], "main", changed)
    databases["main"].execute(
        "INSERT INTO schema_migrations VALUES ('011_unregistered', 'synthetic')"
    )
    with pytest.raises(SyncRegistryError, match="migration_coverage_changed"):
        validate_schema_coverage(databases["main"], "main", registry)


def test_removed_table_or_classification_refuses_coverage(databases, registry):
    changed = copy.deepcopy(registry)
    changed["partitions"]["main"]["tables"]["message"]["columns"]["content"].pop("classification")
    with pytest.raises(SyncRegistryError, match="unclassified_registry_field"):
        validate_schema_coverage(databases["main"], "main", changed)
    databases["main"].execute("DROP TABLE sessions")
    with pytest.raises(SyncRegistryError, match="missing_registered_table"):
        validate_schema_coverage(databases["main"], "main", registry)


def test_historical_private_content_is_not_misclassified_as_a_secret(registry):
    learning = registry["partitions"]["learning"]["tables"]
    for table, column in (
        ("learning_raw_artifact", "content"),
        ("learning_evidence_private_content", "content_json"),
        ("learning_graph_private", "content_json"),
        ("learning_plan_private", "content_json"),
        ("learning_path_private", "content_json"),
        ("learning_commitment_private", "content_json"),
        ("learning_coach_private", "content_json"),
        ("learning_conversation_current_state", "leaf_id"),
        ("learning_derived_state_history", "status"),
        ("learning_material_library", "removed_at"),
        ("learning_action_removal", "previous_status"),
    ):
        assert learning[table]["columns"][column]["classification"] == "sync"
    assert learning["learning_event"]["stable_id"]["columns"] == ["event_id"]
    assert learning["learning_event"]["columns"]["position"]["classification"] == "device_local"
    for partition, table in (("main", "ai_run"), ("main", "conversation_title_run"),
                             ("learning", "learning_analysis_run")):
        for column in ("provider_profile_id", "provider_model_id"):
            field = registry["partitions"][partition]["tables"][table]["columns"][column]
            assert field["classification"] == "sync"
            assert field["mapping"] == "historical_reference_only_no_execution_authority"


def test_local_execution_credentials_and_rebuildable_positions_are_explicit(registry):
    for partition in ("main", "learning"):
        tables = registry["partitions"][partition]["tables"]
        assert tables["sessions"]["classification"] == "device_local"
        assert tables["local_identity"]["columns"]["device_id"]["classification"] == "device_local"
    for table in ("provider_model", "provider_profile", "conversation_config"):
        assert registry["partitions"]["main"]["tables"][table]["classification"] == "device_local"
    learning = registry["partitions"]["learning"]["tables"]
    for table in ("learning_model_config", "learning_model_defaults", "learning_evidence_provider"):
        assert learning[table]["classification"] == "device_local"
    for table in ("learning_stream_head", "learning_projection_position", "learning_derived_state"):
        assert learning[table]["classification"] == "rebuildable"
    for table in ("study_clock_interval", "study_clock_period", "learning_session"):
        assert learning[table]["activity_policy"]["status"] == "unimplemented"
    assert learning["learning_coach_settings"]["decision_status"] == "confirmed_device_local_activation"


def test_coach_preferences_sync_but_activation_stays_on_each_device(registry):
    tables = registry["partitions"]["learning"]["tables"]
    settings = tables["learning_coach_settings"]["columns"]
    assert settings["enabled"]["classification"] == "device_local"
    assert settings["enabled_position"]["classification"] == "device_local"
    for name in ("timezone", "max_calls_per_session", "max_calls_per_day", "cooldown_minutes"):
        assert settings[name]["classification"] == "sync"
    reminder = tables["learning_coach_reminder_settings"]["columns"]["settings_json"]
    for name in ("enabled", "browser_enabled", "activated_at"):
        assert reminder["nested_fields"][name]["classification"] == "device_local"
    for name in ("timezone", "study_times", "study_times[].weekdays", "study_times[].time",
                 "followup_delay_minutes", "max_per_day", "quiet_start", "quiet_end"):
        assert reminder["nested_fields"][name]["classification"] == "sync"
    history = tables["learning_coach_reminder"]
    assert history["columns"]["dispatched_at"]["classification"] == "sync"
    assert history["activation_policy"]["history_effect"] == "never_redispatch"
    assert list(ReminderSettings.model_fields) == registry["source_inventory"]["reminder_settings_fields"]
    assert list(StudyTime.model_fields) == registry["source_inventory"]["reminder_study_time_fields"]


def test_classified_inventory_does_not_advertise_working_adapters(databases, registry):
    settings = {store: {} for store in registry["persistent_settings"]}
    with pytest.raises(SyncRegistryError, match="complete_sync_unimplemented"):
        require_complete_support(databases["main"], databases["learning"], settings, registry)
    with pytest.raises(SyncRegistryError, match="setting_store_coverage_missing"):
        require_complete_support(databases["main"], databases["learning"], {}, registry)
    changed = copy.deepcopy(registry)
    changed["complete_sync_supported"] = True
    with pytest.raises(SyncRegistryError, match="unimplemented_support_claim"):
        require_complete_support(databases["main"], databases["learning"], settings, changed)


@pytest.mark.parametrize("partition,table,record,reason", [
    ("main", "message", {"id": "synthetic", "future_api_key": "SYNTHETIC-SECRET"}, "unclassified_column"),
    ("main", "local_identity", {"device_id": "SYNTHETIC-PRIVATE-DEVICE"}, "excluded_export_field"),
    ("main", "provider_profile", {"credential_key": "SYNTHETIC-SECRET"}, "excluded_export_field"),
    ("main", "ai_run", {"config_snapshot_json": '{"provider":{"api_key":"SYNTHETIC-SECRET"}}'}, "export_allowlist_adapter_unimplemented"),
    ("learning", "learning_task_material", {"provenance_json": '{"root_path":"/synthetic/private"}'}, "export_allowlist_adapter_unimplemented"),
    ("learning", "learning_material_original", {"content": b"synthetic-original"}, "export_allowlist_adapter_unimplemented"),
    ("main", "message", {"content": {"cookie": "SYNTHETIC-SECRET"}}, "untyped_export_value"),
    ("main", "message", {"id": "synthetic", "content": "synthetic reply"}, "export_adapter_unimplemented"),
])
def test_no_raw_unknown_or_credential_bearing_record_is_exported(registry, partition, table, record, reason):
    with pytest.raises(SyncRegistryError, match=reason) as error:
        prepare_export_record(partition, table, record, registry)
    assert "SYNTHETIC-SECRET" not in str(error.value)
    assert "/synthetic/private" not in str(error.value)


def test_setting_patterns_classify_known_families_and_refuse_unknowns(registry):
    keys = {
        "credential_store": ["provider:p", "learning-preferences:o", "search-settings:o", "adaptive-learning:o",
                             "persona-profiles:o", "material-ocr:o", "python-plugin:o", "obsidian-local:o"],
        "local_storage": ["nautilus.reply-selection.v1:q", "nautilus.reply-selection.v1:discussion:q:paths",
                          "nautilus.material-selection:o:conversation:q", "nautilus.search-selection:o:conversation:q",
                          "nautilus.diagnostics.floating", "nautilus.v6.timer-position"],
        "session_storage": ["nautilus.ai.learning-room", "nautilus.ai.coach-room", "nautilus.plan-workspace.last-tab",
                            "nautilus.plan-structure.expansion", "nautilus.fact.outcome"],
    }
    for store, names in keys.items():
        for key in names:
            assert setting_definition(store, key, registry)["classification"] in CLASSIFICATIONS
    assert setting_definition("local_storage", "nautilus.reply-selection.v1:q:paths", registry)["key_pattern"].endswith(":paths")
    with pytest.raises(SyncRegistryError, match="unclassified_setting"):
        validate_settings_coverage("credential_store", {"future-business-setting:o": ["enabled"]}, registry)
    with pytest.raises(SyncRegistryError, match="unclassified_setting_field"):
        validate_settings_coverage("credential_store", {"learning-preferences:o": ["future_preference"]}, registry)
    with pytest.raises(SyncRegistryError, match="unclassified_setting"):
        setting_definition("local_storage", "nautilus.reply-selection.v1:q:future_setting", registry)
    with pytest.raises(SyncRegistryError, match="unknown_setting_store"):
        validate_settings_coverage("unknown_store", {}, registry)


def test_mixed_setting_fields_and_unknown_nested_keys_never_escape(registry):
    synthetic = {"revision": 1, "result_size": 10, "services": [
        {"id": "s", "kind": "tavily", "name": "synthetic", "options": {"depth": "basic"},
         "secrets": {"api_key": "SYNTHETIC-SECRET"}},
    ]}
    coverage = validate_settings_coverage("credential_store", {"search-settings:o": [
        "revision", "result_size", "services", "services[]", "services[].secrets", "services[].secrets.api_key",
    ]}, registry)
    assert coverage.setting_keys == 1
    with pytest.raises(SyncRegistryError, match="excluded_export_field") as error:
        prepare_setting_export("credential_store", "search-settings:o", synthetic, registry)
    assert "SYNTHETIC-SECRET" not in str(error.value)
    for value in (
        {"search": {"mode": "off", "cookie": "SYNTHETIC-SECRET"}},
        {"search": {"mode": "external", "parameters": {"api_key": "SYNTHETIC-SECRET"}}},
        {"teaching_mode": "stepwise", "future": {"token": "SYNTHETIC-SECRET"}},
    ):
        with pytest.raises(SyncRegistryError, match="unclassified_setting_field"):
            prepare_setting_export("credential_store", "learning-preferences:o", value, registry)
    with pytest.raises(SyncRegistryError, match="unclassified_setting_field"):
        prepare_setting_export("local_storage", "nautilus.reply-selection.v1:q:paths", {"q": {"cookie": "SYNTHETIC-SECRET"}}, registry)


@pytest.mark.parametrize("key", ["provider:p", "material-ocr:o", "python-plugin:o", "obsidian-local:o"])
def test_device_local_setting_is_rejected_without_inspecting_its_contents(registry, key):
    with pytest.raises(SyncRegistryError, match="excluded_export_setting"):
        prepare_setting_export("credential_store", key, {"secret": "SYNTHETIC-SECRET"}, registry)


def test_even_clean_business_preferences_need_an_implemented_adapter(registry):
    with pytest.raises(SyncRegistryError, match="export_allowlist_adapter_unimplemented"):
        prepare_setting_export("credential_store", "learning-preferences:o", {"teaching_mode": "stepwise"}, registry)


def test_registry_loader_rejects_duplicate_or_unclassified_declarations(tmp_path, registry):
    invalid = tmp_path / "registry.json"
    invalid.write_text('{"registry_version":1,"registry_version":1}', encoding="utf-8")
    with pytest.raises(SyncRegistryError, match="duplicate_registry_key"):
        load_registry(invalid)
    registry["partitions"]["main"]["tables"]["message"]["columns"]["content"]["classification"] = "unknown"
    invalid.write_text(json.dumps(registry), encoding="utf-8")
    with pytest.raises(SyncRegistryError, match="unclassified_registry_field"):
        load_registry(invalid)


def test_current_credential_access_sites_and_search_catalog_need_explicit_review(registry):
    """New source access expressions cannot bypass the checked-in inventory.

    Runtime inventory gates still check actual setting names and nested fields;
    this source check never reads the encrypted credential store.
    """
    actual = {}
    for path in sorted((ROOT / "backend/app").rglob("*.py")):
        expressions = set()
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr in {"get", "set", "delete", "has", "masked"}
                    and isinstance(node.func.value, ast.Attribute)
                    and node.func.value.attr == "credentials" and node.args):
                expressions.add(ast.unparse(node.args[0]))
        if expressions:
            actual[str(path.relative_to(ROOT))] = sorted(expressions)
    assert actual == registry["source_inventory"]["credential_access_expressions"]
    catalog = {service["kind"]: {field["key"]: "device_local" for field in service["fields"]}
               for service in SEARCH_CATALOG}
    assert catalog == registry["source_inventory"]["search_catalog_kinds"]
    assert REGISTRY_PATH == ROOT / "contracts/sync-v3/registry.json"


def _credential_key_builders(root):
    result = {}
    for path in sorted((root / "backend/app").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        # Only files that actually use CredentialStore are in this inventory.
        if not any(isinstance(node, ast.Attribute) and node.attr == "credentials"
                   for node in ast.walk(tree)):
            continue
        constants = {target.id: node.value for node in tree.body
                     if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant)
                     for target in node.targets if isinstance(target, ast.Name)}
        expressions = set()
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "_key":
                for item in ast.walk(node):
                    if isinstance(item, ast.Return) and item.value is not None:
                        expressions.add(ast.unparse(item.value))
                        for reference in ast.walk(item.value):
                            if isinstance(reference, ast.Name) and reference.id in constants:
                                expressions.add(reference.id + "=" + ast.unparse(constants[reference.id]))
            if (isinstance(node, ast.Assign) and isinstance(node.value, (ast.JoinedStr, ast.BinOp))
                    and any(isinstance(target, ast.Name) and target.id == "credential_key"
                            for target in node.targets)):
                expressions.add(ast.unparse(node.value))
        if expressions:
            result[str(path.relative_to(root))] = sorted(expressions)
    return result


def test_credential_helper_prefix_changes_need_classification_review(registry):
    assert _credential_key_builders(ROOT) == registry["source_inventory"]["credential_key_builders"]


def test_all_json_columns_require_allowlist_adapters(registry):
    for definition in registry["partitions"].values():
        for entry in definition["tables"].values():
            for name, field in entry["columns"].items():
                if field["classification"] == "sync" and name.endswith("_json"):
                    assert field["export_policy"] == "typed_allowlist_required"
                    assert field["adapter_status"] == "unimplemented"
