"""S1 inventory and fail-closed gates for sync V3.

This module does not export, import, project or erase business data. A classified
field is a scope declaration, not proof that its domain adapter is implemented.
Callers supply schema/setting inventories; this module never opens credential
files, user databases or browser storage on its own.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any


REGISTRY_PATH = Path(__file__).resolve().parents[2] / "contracts/sync-v3/registry.json"
CLASSIFICATIONS = frozenset({"sync", "device_local", "rebuildable"})
OPERATIONS = ("capture", "export", "import", "project", "purge")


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
    if (registry.get("complete_sync_supported") is not False
            or registry.get("support_level") != "classification_only"):
        raise SyncRegistryError("unimplemented_support_claim")
    capabilities = registry.get("capabilities")
    if (not isinstance(capabilities, dict) or not capabilities
            or any(not isinstance(value, dict) or value.get("status") != "unimplemented"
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
            _validate_entry(entry, location, "columns")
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
            _validate_entry(entry, f"{store}.{pattern}", "fields")


def _validate_entry(entry: Any, location: str, fields_key: str) -> None:
    required = {"domain", "stable_id", "owner", "workspace", "aggregate",
                "merge_policy", "references", "lineage", "purge", "redaction",
                "required_capabilities", "implementation", fields_key}
    if (not isinstance(entry, dict) or not required <= set(entry)
            or entry.get("classification") not in CLASSIFICATIONS
            or not isinstance(entry[fields_key], dict) or not entry[fields_key]):
        raise SyncRegistryError("incomplete_registry_entry", location)
    if set(entry["implementation"]) != set(OPERATIONS):
        raise SyncRegistryError("incomplete_registry_operations", location)
    # S1 intentionally has no business adapters. A manifest edit alone must
    # never advertise code that does not exist.
    if any(status not in {"unimplemented", "not_applicable"}
           for status in entry["implementation"].values()):
        raise SyncRegistryError("unimplemented_support_claim", location)
    for name, field in entry[fields_key].items():
        _validate_field(field, f"{location}.{name}")


def _validate_field(field: Any, location: str) -> None:
    if not isinstance(field, dict) or field.get("classification") not in CLASSIFICATIONS:
        raise SyncRegistryError("unclassified_registry_field", location)
    policy = field.get("export_policy")
    if field["classification"] != "sync":
        if policy != "never":
            raise SyncRegistryError("unsafe_registry_export_policy", location)
    elif policy not in {"scalar_only", "typed_allowlist_required"}:
        raise SyncRegistryError("unsafe_registry_export_policy", location)
    elif policy == "typed_allowlist_required" and (
            field.get("adapter") is not None
            or field.get("adapter_status") != "unimplemented"):
        raise SyncRegistryError("unimplemented_support_claim", location)
    nested = field.get("nested_fields", {})
    if not isinstance(nested, dict):
        raise SyncRegistryError("unclassified_registry_field", location)
    for name, child in nested.items():
        _validate_field(child, f"{location}.{name}")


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
        scope_expression if piece == "{scope}" else "[^:]+" if piece.startswith("{")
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
    """Refuse raw rows and unavailable adapters; never returns a partial export.

    Early checks deliberately precede the unimplemented-adapter error so a
    future exporter cannot silently drop unknown/local fields or copy a mixed
    JSON snapshot by changing a capability flag.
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


def require_complete_support(
    main: sqlite3.Connection, learning: sqlite3.Connection,
    settings_inventory: Mapping[str, Mapping[str, Iterable[str]]],
    registry: Mapping[str, Any] | None = None,
) -> None:
    """Full coverage is necessary but S1 never advertises operational sync."""
    registry = load_registry() if registry is None else registry
    _validate_registry(registry)
    validate_schema_coverage(main, "main", registry)
    validate_schema_coverage(learning, "learning", registry)
    if set(settings_inventory) != set(registry["persistent_settings"]):
        raise SyncRegistryError("setting_store_coverage_missing")
    for store, inventory in settings_inventory.items():
        validate_settings_coverage(store, inventory, registry)
    raise SyncRegistryError("complete_sync_unimplemented")
