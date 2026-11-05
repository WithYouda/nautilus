"""Typed adapter inventory and fail-closed gates for sync V3.

This module does not export, import, project or erase business data. A classified
field is a scope declaration, not proof that its domain adapter is implemented.
Callers supply schema/setting inventories; this module never opens credential
files, user databases or browser storage on its own.
"""
from __future__ import annotations

import hashlib
from importlib import import_module
import json
import re
import sqlite3
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any


_PACKAGED_REGISTRY = Path(__file__).with_name("sync-registry.json")
REGISTRY_PATH = (_PACKAGED_REGISTRY if _PACKAGED_REGISTRY.is_file()
                 else Path(__file__).resolve().parents[2] / "contracts/sync-v3/registry.json")
CLASSIFICATIONS = frozenset({"sync", "device_local", "rebuildable"})
OPERATIONS = ("capture", "export", "import", "project", "purge")

# These are business adapters actually reached by Receiver.adapter. A new
# capability/kind must be reviewed here as well as in the shared manifest.
DOMAIN_ADAPTERS = {
    "conversation": ("conversation", "conversation_identity", "ordinary_answer", "conversation_title_run", "question_discussion", "coach_conversation_role"),
    "learning_organization": ("legacy_plan", "learning_stream"),
    "evidence_outcomes": ("learning_stream", "standard_package", "criterion_availability", "learning_analysis_run", "learning_evidence_stream"),
    "verification_practice": ("verification", "verification_identity", "verification_submission_source", "targeted_practice", "learning_completion", "learning_delayed_follow_up", "learning_evidence_stream", "learning_return_review", "learning_usage_event"),
    "materials": ("material_version", "material_membership", "material_ocr"),
    "personalization": ("display_profile", "dashboard_layout", "business_setting", "reminder_preferences", "learning_stream", "reading_state"),
    "reading_selection": ("reading_state", "learning_room_link"),
    "timing": ("study_clock_period", "legacy_study_session"),
    "coach_history": ("learning_stream", "coach_reminder", "coach_conversation_role"),
    "device_execution": (),
    "local_infrastructure": (),
    "device_activity": ("learning_stream", "study_clock_period", "legacy_study_session", "coach_reminder"),
}

HOST_BINDINGS = {
    "capture": "app.sync_capture:CaptureRuntime.capture",
    "export": "app.sync_receive:Receiver.export_group",
    "import": "app.sync_receive:Receiver.receive_change",
    "purge": "app.sync_purge:PurgeCoordinator.accept",
    "source_recovery": "app.sync_source_unit:SourceUnits.recover",
}

PRIVATE_PIN_FIELDS = {
    "learning_graph_private": ("source_refs[].fact_event_id",),
    "learning_coach_private": ("inputs.authorization.artifacts[].fact_event_id",),
}


def _callable_binding(path: str) -> None:
    try:
        module, attribute = path.split(":", 1)
        value = import_module(module)
        for name in attribute.split("."):
            value = getattr(value, name)
        if not callable(value):
            raise AttributeError
    except (ValueError, ImportError, AttributeError):
        raise SyncRegistryError("adapter_entrypoint_unavailable") from None


def runtime_adapters() -> dict[str, dict[str, Any]]:
    """Resolve declarations against the real host dispatcher, without data IO."""
    from .sync_receive import adapter, partition_for
    from .sync_native_history import KINDS as native_kinds, component
    from .sync_history_store import TABLES as history_tables

    result = {}
    for kind in sorted({kind for kinds in DOMAIN_ADAPTERS.values() for kind in kinds}):
        module = adapter(kind)
        for operation in ("validate_payload", "required_blobs", "project"):
            _callable_binding(module.__name__ + ":" + operation)
        schemas = {1}
        if kind in {"conversation", "ordinary_answer", "conversation_identity", "conversation_title_run", "coach_conversation_role", "study_clock_period", "legacy_study_session"}:
            schemas.add(2)
        if kind in {"conversation_identity", "conversation_title_run", "coach_conversation_role"}:
            schemas.discard(1)
        variants = {}
        if kind in history_tables:
            from .sync_history_store import module as history_module
            variants["3"] = history_module(kind).__name__
            schemas.add(3)
        if kind in native_kinds:
            variants["5"] = component(kind).__name__
            schemas.add(5)
        if kind == "learning_stream":
            schemas.update({2, 5, 6})
            variants.update({"5": "app.sync_baseline_history", "6": "app.sync_core_branches"})
        if kind == "learning_evidence_stream":
            schemas.add(4)
            variants["4"] = "app.sync_evidence_redaction"
        from .sync_snapshot_selection import supported
        if supported(kind):
            schemas.add(6)
            variants["6"] = "app.sync_snapshot_selection"
        for schema, name in variants.items():
            operations = {"3": ("validate_body", "validate_replacement", "project"),
                          "4": ("validate_body", "validate_continuation", "project_continuation"),
                          "5": ("validate_payload", "required_blobs", "project"),
                          "6": (("portable", "project") if kind == "learning_stream"
                                else ("validate_payload", "selected_archive", "project"))}[schema]
            for operation in operations:
                _callable_binding(name + ":" + operation)
        result[kind] = dict(module=module.__name__, partition=partition_for(kind),
                            schemas=sorted(schemas), variants=variants,
                            history_only_schemas=[3] if kind in history_tables else [],
                            operations=HOST_BINDINGS | {"project": module.__name__ + ":project"})
        if kind in native_kinds and kind in history_tables:
            result[kind]["native_history_replacement"] = "app.sync_native_redaction"
            for operation in ("validate_payload", "validate_replacement", "project"):
                _callable_binding("app.sync_native_redaction:" + operation)
    return result


class SyncRegistryError(ValueError):
    """A public error contains a reason/location, never a persisted value."""

    def __init__(self, code: str, location: str = "") -> None:
        self.code = code
        self.location = location
        super().__init__(code + (": " + location if location else ""))


@dataclass(frozen=True)
class Coverage:
    """Inventory coverage only; never a declaration of operational support."""

    tables: int = 0
    columns: int = 0
    setting_keys: int = 0
    setting_fields: int = 0


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise SyncRegistryError("duplicate_registry_key")
        result[key] = value
    return result


def load_registry(path: Path = REGISTRY_PATH) -> dict[str, Any]:
    """Load the versioned, shared manifest and reject malformed declarations."""
    try:
        registry = json.loads(
            path.read_text(encoding="utf-8"), object_pairs_hook=_unique_object,
            parse_constant=lambda _: _invalid_number(),
        )
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise SyncRegistryError("registry_unreadable") from error
    _validate_registry(registry)
    return registry


def _invalid_number() -> None:
    raise SyncRegistryError("invalid_registry_number")


def _validate_registry(registry: Any) -> None:
    if (not isinstance(registry, dict)
            or type(registry.get("registry_version")) is not int
            or registry["registry_version"] != 1
            or type(registry.get("wire_major")) is not int
            or registry["wire_major"] != 3):
        raise SyncRegistryError("unsupported_registry_version")
    if (type(registry.get("complete_sync_supported")) is not bool
            or registry.get("support_level") not in {"classification_only", "adapter_registered", "complete"}
            or registry["complete_sync_supported"] != (registry["support_level"] == "complete")):
        raise SyncRegistryError("invalid_support_claim")
    adapters = registry.get("adapters", {})
    if not isinstance(adapters, dict):
        raise SyncRegistryError("invalid_adapter_inventory")
    capabilities = registry.get("capabilities")
    if (not isinstance(capabilities, dict) or not capabilities
            or any(not isinstance(value, dict) or value.get("status") not in {"unimplemented", "partial", "registered", "local_only"}
                   for value in capabilities.values())):
        raise SyncRegistryError("unimplemented_support_claim")
    partitions = registry.get("partitions")
    if not isinstance(partitions, dict) or set(partitions) != {"main", "learning"}:
        raise SyncRegistryError("invalid_registry_partitions")
    for partition, definition in partitions.items():
        tables = definition.get("tables")
        if not isinstance(tables, dict) or not tables:
            raise SyncRegistryError("missing_registry_tables", partition)
        for table, entry in tables.items():
            location = f"{partition}.{table}"
            _validate_entry(entry, location, "columns", adapters)
            names = set(entry["columns"])
            ids = entry.get("stable_id", {}).get("columns", [])
            owner = entry.get("owner", {}).get("columns", [])
            if not ids or not set(ids) <= names or not set(owner) <= names:
                raise SyncRegistryError("invalid_registry_identity", location)
            if not re.fullmatch(r"[0-9a-f]{64}", entry.get("schema_sql_sha256", "")):
                raise SyncRegistryError("missing_registry_schema_digest", location)
    settings = registry.get("persistent_settings")
    if not isinstance(settings, dict) or not settings:
        raise SyncRegistryError("missing_registry_settings")
    for store, entries in settings.items():
        patterns: set[str] = set()
        for entry in entries:
            pattern = entry.get("key_pattern")
            if not isinstance(pattern, str) or not pattern or pattern in patterns:
                raise SyncRegistryError("invalid_registry_setting_pattern", store)
            patterns.add(pattern)
            _validate_entry(entry, f"{store}.{pattern}", "fields", adapters)


def _validate_entry(entry: Any, location: str, fields_key: str, adapters: Mapping[str, Any]) -> None:
    required = {"domain", "stable_id", "owner", "workspace", "aggregate",
                "merge_policy", "references", "lineage", "purge", "redaction",
                "required_capabilities", "implementation", fields_key}
    if (not isinstance(entry, dict) or not required <= set(entry)
            or entry.get("classification") not in CLASSIFICATIONS
            or not isinstance(entry[fields_key], dict) or not entry[fields_key]):
        raise SyncRegistryError("incomplete_registry_entry", location)
    if set(entry["implementation"]) != set(OPERATIONS):
        raise SyncRegistryError("incomplete_registry_operations", location)
    if any(status not in {"unimplemented", "partial", "registered", "not_applicable"}
           for status in entry["implementation"].values()):
        raise SyncRegistryError("invalid_adapter_status", location)
    for name, field in entry[fields_key].items():
        _validate_field(field, f"{location}.{name}", adapters)


def _validate_field(field: Any, location: str, adapters: Mapping[str, Any]) -> None:
    if not isinstance(field, dict) or field.get("classification") not in CLASSIFICATIONS:
        raise SyncRegistryError("unclassified_registry_field", location)
    policy = field.get("export_policy")
    if field["classification"] != "sync":
        if policy != "never":
            raise SyncRegistryError("unsafe_registry_export_policy", location)
    elif policy not in {"scalar_only", "typed_allowlist_required"}:
        raise SyncRegistryError("unsafe_registry_export_policy", location)
    elif policy == "typed_allowlist_required":
        registered = (field.get("adapter_status") == "registered"
                      and isinstance(field.get("adapter"), str) and field["adapter"] in adapters)
        pending = field.get("adapter_status") == "unimplemented" and field.get("adapter") is None
        if not registered and not pending:
            raise SyncRegistryError("unregistered_field_adapter", location)
    nested = field.get("nested_fields", {})
    if not isinstance(nested, dict):
        raise SyncRegistryError("unclassified_registry_field", location)
    for name, child in nested.items():
        _validate_field(child, f"{location}.{name}", adapters)


def _quote_identifier(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def validate_schema_coverage(
    connection: sqlite3.Connection, partition: str,
    registry: Mapping[str, Any] | None = None,
    *, with_sync_metadata: bool = False,
) -> Coverage:
    """Check an already-open connection, including columns hidden by table_info.

    Only SQLite's own internal tables are excluded. This reads schema and
    migration metadata, never rows of business content.
    """
    registry = load_registry() if registry is None else registry
    try:
        definition = registry["partitions"][partition]
    except KeyError:
        raise SyncRegistryError("unknown_partition") from None
    expected = definition["tables"]
    metadata = frozenset()
    if with_sync_metadata:
        from .sync_storage import validate_sync_schema
        metadata = validate_sync_schema(connection)
    actual = {
        row[0]: row[1] for row in connection.execute(
            "SELECT name, sql FROM sqlite_master WHERE type = 'table'"
        ) if not row[0].startswith("sqlite_") and row[0] not in metadata
    }
    if set(actual) - set(expected):
        raise SyncRegistryError("unclassified_table", partition)
    if set(expected) - set(actual):
        raise SyncRegistryError("missing_registered_table", partition)
    total_columns = 0
    for name, sql in actual.items():
        location = f"{partition}.{name}"
        column_rows = list(connection.execute(
                "PRAGMA table_xinfo(" + _quote_identifier(name) + ")"
        ))
        columns = {row[1] for row in column_rows}
        fields = expected[name]["columns"]
        if columns - set(fields):
            raise SyncRegistryError("unclassified_column", location)
        if set(fields) - columns:
            raise SyncRegistryError("missing_registered_column", location)
        if any(field.get("classification") not in CLASSIFICATIONS for field in fields.values()):
            raise SyncRegistryError("unclassified_registry_field", location)
        for row in column_rows:
            actual_schema = {"type": row[2], "notnull": row[3], "default": row[4],
                             "pk": row[5], "hidden": row[6]}
            if fields[row[1]].get("schema") != actual_schema:
                raise SyncRegistryError("registered_column_schema_changed", location)
        if hashlib.sha256(sql.encode("utf-8")).hexdigest() != expected[name]["schema_sql_sha256"]:
            raise SyncRegistryError("registered_schema_changed", location)
        total_columns += len(columns)
    migrations = [
        row[0] for row in connection.execute("SELECT version FROM schema_migrations ORDER BY version")
    ]
    if migrations != definition["migrations"]:
        raise SyncRegistryError("migration_coverage_changed", partition)
    return Coverage(tables=len(actual), columns=total_columns)


def _setting_pattern(pattern: str) -> tuple[re.Pattern[str], int]:
    pieces = re.split(r"(\{[a-z_]+\})", pattern)
    # Current reply scopes are conversation IDs or discussion:<ID>. Do not let
    # an arbitrary future ':setting' suffix masquerade as a known scope.
    scope_expression = (r"(?:discussion:)?[^:]+" if pattern.startswith("nautilus.reply-selection.v1:")
                        else r"[^:]+")
    expression = "".join(
        r".+" if piece == "{draft}" and pattern == "nautilus.device-draft:{draft}"
        else scope_expression if piece == "{scope}" else "[^:]+" if piece.startswith("{")
        else re.escape(piece) for piece in pieces
    )
    specificity = sum(len(piece) for piece in pieces if not piece.startswith("{"))
    return re.compile(expression), specificity


def setting_definition(
    store: str, key: str, registry: Mapping[str, Any] | None = None,
) -> Mapping[str, Any]:
    registry = load_registry() if registry is None else registry
    entries = registry["persistent_settings"].get(store)
    if entries is None:
        raise SyncRegistryError("unknown_setting_store")
    if key.startswith('nautilus.device-draft:'):
        # JSON-array keys are produced by device-drafts.ts/AiLearningRoom. Do
        # not let the variable owner/id portion classify a future draft kind.
        try:
            parts=json.loads(key[len('nautilus.device-draft:'):])
            valid=(type(parts) is list and len(parts)>=3 and type(parts[0]) is str and bool(parts[0]))
            if valid and parts[1]=='entry':
                valid=(len(parts)==6 and type(parts[2]) is bool and parts[3] in {'independent','global','plan','task'}
                       and all(value is None or type(value) is str and bool(value) for value in parts[4:]))
            elif valid:
                valid=(len(parts)==3 and parts[1] in {'conversation','discussion','edit-conversation','edit-discussion',
                                                    'attachments-conversation','attachments-discussion','interactive-conversation','interactive-discussion','interactive-index'}
                       and type(parts[2]) is str and bool(parts[2]))
            if not valid:raise ValueError()
        except (ValueError,TypeError):
            raise SyncRegistryError('unclassified_setting',store) from None
    matches = []
    for entry in entries:
        pattern, specificity = _setting_pattern(entry["key_pattern"])
        if pattern.fullmatch(key):
            matches.append((specificity, entry))
    if not matches:
        raise SyncRegistryError("unclassified_setting", store)
    matches.sort(key=lambda item: item[0], reverse=True)
    if len(matches) > 1 and matches[0][0] == matches[1][0]:
        raise SyncRegistryError("ambiguous_setting", store)
    return matches[0][1]


def _path_matches(pattern: str, path: str) -> bool:
    # '*' is one map-key segment, never arbitrary nested JSON. Array members
    # have an explicit [] segment; typed adapters must also validate values.
    expression = re.escape(pattern).replace(r"\*", r"[^.\[\]]+")
    return re.fullmatch(expression, path) is not None


def _setting_field(entry: Mapping[str, Any], path: str) -> Mapping[str, Any]:
    fields = entry["fields"]
    if path in fields:
        return fields[path]
    matches = [field for pattern, field in fields.items() if _path_matches(pattern, path)]
    if len(matches) != 1:
        raise SyncRegistryError("unclassified_setting_field")
    return matches[0]


def validate_settings_coverage(
    store: str, inventory: Mapping[str, Iterable[str]],
    registry: Mapping[str, Any] | None = None,
) -> Coverage:
    """Validate supplied names/field paths without reading their values.

    An inventory is ``{actual_key: ["path", "list[]", "list[].field"]}``.
    '$' denotes a scalar setting value. Use all present paths, including
    containers, rather than just known/selected paths.
    """
    registry = load_registry() if registry is None else registry
    if store not in registry["persistent_settings"]:
        raise SyncRegistryError("unknown_setting_store")
    total = 0
    for key, paths in inventory.items():
        entry = setting_definition(store, key, registry)
        for path in paths:
            field = _setting_field(entry, path)
            if field.get("classification") not in CLASSIFICATIONS:
                raise SyncRegistryError("unclassified_registry_field")
            total += 1
    return Coverage(setting_keys=len(inventory), setting_fields=total)


def _table_entry(registry: Mapping[str, Any], partition: str, table: str) -> Mapping[str, Any]:
    try:
        return registry["partitions"][partition]["tables"][table]
    except KeyError:
        raise SyncRegistryError("unclassified_table") from None


def prepare_export_record(
    partition: str, table: str, record: Mapping[str, Any],
    registry: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Refuse raw rows; callers must use their registered typed adapter.

    The legacy adapter-required errors remain fail-closed. Registration never
    turns this generic SQL-row boundary into a serializer.
    """
    registry = load_registry() if registry is None else registry
    entry = _table_entry(registry, partition, table)
    fields = entry["columns"]
    if set(record) - set(fields):
        raise SyncRegistryError("unclassified_column", f"{partition}.{table}")
    for name, value in record.items():
        field = fields[name]
        if field["classification"] != "sync":
            raise SyncRegistryError("excluded_export_field", f"{partition}.{table}")
        if value is not None and field["export_policy"] == "typed_allowlist_required":
            raise SyncRegistryError("export_allowlist_adapter_unimplemented", f"{partition}.{table}")
        if isinstance(value, (dict, list, tuple, bytes, bytearray, memoryview)):
            raise SyncRegistryError("untyped_export_value", f"{partition}.{table}")
    raise SyncRegistryError("export_adapter_unimplemented", f"{partition}.{table}")


def _setting_paths(value: Any, prefix: str = "") -> Iterable[str]:
    if prefix:
        yield prefix
    if isinstance(value, dict):
        for key, child in value.items():
            # A dotted field name would make flattened paths ambiguous.
            if not isinstance(key, str) or not key or any(c in key for c in ".[]"):
                raise SyncRegistryError("untyped_setting_map_key")
            yield from _setting_paths(child, f"{prefix}.{key}" if prefix else key)
    elif isinstance(value, list):
        for child in value:
            yield from _setting_paths(child, prefix + "[]")
    elif not prefix:
        yield "$"


def prepare_setting_export(
    store: str, key: str, value: Any, registry: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Never export an encrypted settings envelope or a device-local setting."""
    registry = load_registry() if registry is None else registry
    entry = setting_definition(store, key, registry)
    if entry["classification"] != "sync":
        raise SyncRegistryError("excluded_export_setting", store)
    paths = list(_setting_paths(value))
    validate_settings_coverage(store, {key: paths}, registry)
    if any(_setting_field(entry, path)["classification"] != "sync" for path in paths):
        raise SyncRegistryError("excluded_export_field", store)
    raise SyncRegistryError("export_allowlist_adapter_unimplemented", store)


def validate_adapter_coverage(registry: Mapping[str, Any]) -> None:
    """Check real dispatch bindings, not a collection of positive flags."""
    expected = runtime_adapters()
    if registry.get("adapters") != expected:
        raise SyncRegistryError("adapter_coverage_changed")
    if set(registry["capabilities"]) != set(DOMAIN_ADAPTERS):
        raise SyncRegistryError("domain_coverage_missing")
    for domain, kinds in DOMAIN_ADAPTERS.items():
        entry = registry["capabilities"][domain]
        status = "local_only" if domain == "device_execution" else "registered"
        capability = "device_activity.v1" if domain == "device_activity" else f"domain.{domain}.v1"
        if (entry.get("status") != status or entry.get("adapter_kinds") != list(kinds)
                or entry.get("required") != capability):
            raise SyncRegistryError("domain_adapter_incomplete", domain)
    for path in HOST_BINDINGS.values():
        _callable_binding(path)
    for definition in registry["partitions"].values():
        for table, entry in definition["tables"].items():
            _require_entry_adapter(entry, table, "columns", expected)
    for entries in registry["persistent_settings"].values():
        for entry in entries:
            _require_entry_adapter(entry, entry["key_pattern"], "fields", expected)
    from .sync_event_ext import PRIVATE_SOURCES
    if registry.get("private_sources") != json.loads(json.dumps(PRIVATE_SOURCES)):
        raise SyncRegistryError("private_source_coverage_changed")
    tables = registry["partitions"]["learning"]["tables"]
    for table, paths in PRIVATE_PIN_FIELDS.items():
        fields = tables[table]["columns"]["content_json"].get("nested_fields", {})
        for path in paths:
            if fields.get(path) != {"classification": "sync", "export_policy": "scalar_only"}:
                raise SyncRegistryError("unclassified_nested_field", table)


def _require_entry_adapter(entry, location, fields_key, adapters):
    kinds = entry.get("adapter_kinds", [])
    if entry["classification"] != "sync":
        if kinds or any(value != "not_applicable" for value in entry["implementation"].values()):
            raise SyncRegistryError("excluded_adapter_binding", location)
        return
    if (not isinstance(kinds, list) or not kinds or any(not isinstance(kind, str) for kind in kinds)
            or len(set(kinds)) != len(kinds)
            or any(kind not in adapters or kind not in DOMAIN_ADAPTERS.get(entry["domain"], ()) for kind in kinds)
            or any(value != "registered" for value in entry["implementation"].values())):
        raise SyncRegistryError("entry_adapter_incomplete", location)
    for field in entry[fields_key].values():
        if field["classification"] == "sync" and field["export_policy"] == "typed_allowlist_required":
            if field.get("adapter_status") != "registered" or field.get("adapter") not in kinds:
                raise SyncRegistryError("field_adapter_incomplete", location)


def validate_private_body(table: str, kind: str, value: Any,
                          registry: Mapping[str, Any] | None = None) -> None:
    """Use the registered closed body validator; never serialize arbitrary JSON."""
    registry = load_registry() if registry is None else registry
    from .sync_event_ext import PRIVATE_SOURCES, validate_private
    from .sync_storage import SyncStorageError
    source = PRIVATE_SOURCES.get(table)
    if source is None or registry.get("private_sources", {}).get(table) != json.loads(json.dumps(source)):
        raise SyncRegistryError("private_source_coverage_changed")
    validator = source["validator"]
    if isinstance(validator, dict):
        validator = validator.get(kind)
    if validator is None:
        raise SyncRegistryError("private_source_variant_unknown")
    try:
        validate_private(validator, value)
    except SyncStorageError:
        raise SyncRegistryError("unclassified_nested_field", table) from None


def require_complete_support(
    main: sqlite3.Connection, learning: sqlite3.Connection,
    settings_inventory: Mapping[str, Mapping[str, Iterable[str]]],
    registry: Mapping[str, Any] | None = None,
) -> None:
    """Validate adapter readiness; the host separately controls advertising it."""
    registry = load_registry() if registry is None else registry
    _validate_registry(registry)
    for partition, connection in (("main", main), ("learning", learning)):
        enrolled = connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='sync_identity'").fetchone() is not None
        validate_schema_coverage(connection, partition, registry, with_sync_metadata=enrolled)
    if set(settings_inventory) != set(registry["persistent_settings"]):
        raise SyncRegistryError("setting_store_coverage_missing")
    for store, inventory in settings_inventory.items():
        validate_settings_coverage(store, inventory, registry)
    validate_adapter_coverage(registry)
