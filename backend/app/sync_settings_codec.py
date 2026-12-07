"""Typed portable/local boundaries for the four legacy business setting keys.

This codec does not grant owner authority, choose conflict heads, configure a
local service, or activate any execution. The host maps the key's owner. Local
parts are an internal storage encoding and must never become a sync payload.
Unknown fields, including fields inside excluded local objects, fail closed.
"""
from __future__ import annotations

import copy
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


FAMILIES = ("learning-preferences", "search-settings", "adaptive-learning", "persona-profiles")


class SyncSettingsCodecError(ValueError):
    """Stable category without a setting value, secret, path, or unknown name."""


def _fail(code="invalid_settings_value"):
    raise SyncSettingsCodecError(code)


def family_of(key: str) -> str | None:
    if type(key) is not str:
        _fail("invalid_settings_key")
    for family in FAMILIES:
        if key.strip().startswith(family):
            prefix = family + ":"
            if (not key.startswith(prefix) or key != key.strip()
                    or key.count(":") != 1 or not key[len(prefix):].strip()
                    or key[len(prefix):] != key[len(prefix):].strip()
                    or any(char in key for char in "\x00\r\n")):
                _fail("invalid_settings_key")
            return family
    return None


def _family(key):
    family = family_of(key)
    if family is None:
        _fail("unsupported_settings_family")
    return family


def _object(value, fields, *, required=()):
    if type(value) is not dict:
        _fail()
    if value.keys() - set(fields):
        _fail("unknown_settings_field")
    if not set(required) <= value.keys():
        _fail("missing_settings_field")


def _string(value, *, nonempty=False):
    if type(value) is not str or nonempty and not value.strip():
        _fail()


def _integer(value, low=0, high=2**53 - 1):
    if type(value) is not int or not low <= value <= high:
        _fail()


def _boolean(value):
    if type(value) is not bool:
        _fail()


def _enum(value, choices):
    _string(value)
    if value not in choices:
        _fail()


def _array(value, check):
    if type(value) is not list:
        _fail()
    for item in value:
        check(item)


def _identifier(value):
    _string(value, nonempty=True)


def _request_map(value):
    if type(value) is not dict:
        _fail()
    for key, item in value.items():
        _identifier(key)
        _string(item)


_LEARNING_BUSINESS = {"conflict_policy", "teaching_mode", "teacher_display_name", "statistics_timezone", "search"}
_LEARNING_LOCAL = {"context_compaction", "prompts", "show_answer_metrics", "suggestion_model", "title_model", "search"}
_SEARCH_BUSINESS = {"result_size", "max_requests", "knowledge_max_requests"}
_SEARCH_LOCAL = {"revision", "selected_service_id", "timeout_seconds", "services"}
_SEARCH_PARAMETER_FIELDS = {
    "query", "topic", "type", "startPublishedDate", "endPublishedDate", "includeDomains",
    "excludeDomains", "maxAgeHours", "sources", "categories", "need_content",
}
_SERVICE_KINDS = {
    "bing", "deepseek", "rikkahub", "zhipu", "doubao", "tavily", "exa", "searxng", "linkup", "brave",
    "metaso", "ollama", "perplexity", "firecrawl", "jina", "bocha", "grok", "tinyfish", "serper", "custom_js",
}
_SERVICE_OPTIONS = {
    "language", "depth", "mode", "url", "engines", "username", "max_tokens", "max_tokens_per_page",
    "search_url", "scrape_url", "summary", "model", "custom_url", "system_prompt", "name", "search_script", "scrape_script",
}
_SERVICE_SECRETS = {"api_key", "password"}
_CONFIGURATION_FIELDS = {"scenario", "method", "start", "help"}
_ADAPTIVE_BUSINESS = {
    "schema_version", "revision", "created_at", "rules", "history", "suppressed", "handled", "dismissed", "reconsidered",
}
_PERSONA_BUSINESS = {"revision", "active_id", "profiles", "assignments"}
_PERSONA_STYLE = {
    "character_name", "identity", "scenario_rules", "address", "tone", "phrasing", "detail", "reminders", "traits",
}
_PERSONA_PACKAGE = {"format", "schema_version", "name", "description", "style"}
_PERSONA_VERSION = _PERSONA_PACKAGE | {"version", "created_at", "model"}


def _learning_business(value):
    _object(value, _LEARNING_BUSINESS, required={"conflict_policy", "search"})
    _enum(value["conflict_policy"], {"ask", "balanced", "materials"})
    if "teaching_mode" in value:
        _enum(value["teaching_mode"], {"stepwise", "socratic", "feynman", "practice_first", "project", "adaptive"})
    if "teacher_display_name" in value:
        _string(value["teacher_display_name"])
        if len(value["teacher_display_name"].strip()) > 40:
            _fail()
    if value.get("statistics_timezone") is not None:
        _string(value["statistics_timezone"])
        try:
            ZoneInfo(value["statistics_timezone"].strip())
        except (ValueError, ZoneInfoNotFoundError):
            _fail()
    _object(value["search"], {"mode"}, required={"mode"})
    _enum(value["search"]["mode"], {"off", "native", "external"})


def _model_choice(value):
    if value is None:
        return
    _object(value, {"provider_profile_id", "provider_model_id"}, required={"provider_profile_id", "provider_model_id"})
    for item in value.values():
        _identifier(item)


def _search_parameters(value):
    from .search_adapters import SearchError
    from .search_catalog import SEARCH_CATALOG
    from .search_service import SearchService

    _object(value, _SEARCH_PARAMETER_FIELDS)
    # The catalog's existing enum/range/array validators apply even when the
    # selected local service has since been removed. No arbitrary JSON escape.
    properties = {}
    for entry in SEARCH_CATALOG:
        for name, rule in entry["search_parameters"]["properties"].items():
            if name in _SEARCH_PARAMETER_FIELDS:
                properties[name] = rule
    try:
        SearchService._validate_parameters({"properties": properties}, value)
    except SearchError:
        raise SyncSettingsCodecError("invalid_settings_value") from None


def _learning_local(value):
    _object(value, _LEARNING_LOCAL)
    if "context_compaction" in value:
        from .preferences import PreferencesError, validate_compaction
        try:
            validate_compaction(value["context_compaction"])
        except PreferencesError:
            _fail()
    if "prompts" in value:
        from .preferences import DEFAULT_PROMPTS
        _object(value["prompts"], DEFAULT_PROMPTS)
        for prompt in value["prompts"].values():
            if prompt is not None:
                _string(prompt)
                if len(prompt) > 8000:
                    _fail()
    if "show_answer_metrics" in value:
        _boolean(value["show_answer_metrics"])
    for name in ("suggestion_model", "title_model"):
        if name in value:
            _model_choice(value[name])
    if "search" in value:
        _object(value["search"], {"service_id", "parameters"})
        if value["search"].get("service_id") is not None:
            _identifier(value["search"]["service_id"])
        if "parameters" in value["search"]:
            _search_parameters(value["search"]["parameters"])


def _search_business(value):
    _object(value, _SEARCH_BUSINESS, required={"result_size", "max_requests"})
    for name, item in value.items():
        _integer(item, 1, 50 if name == "result_size" else 2**53 - 1)


def _service(value):
    from .search_adapters import SearchError
    from .search_service import SearchService

    _object(value, {"id", "kind", "name", "options", "secrets"}, required={"id", "kind", "name", "options", "secrets"})
    _enum(value["kind"], _SERVICE_KINDS)
    _identifier(value["id"])
    _string(value["name"])
    _object(value["options"], _SERVICE_OPTIONS)
    _object(value["secrets"], _SERVICE_SECRETS)
    fields = {field["key"]: field for field in SearchService._catalog(value["kind"])["fields"]}
    for name, item in value["options"].items():
        if name not in fields or fields[name]["type"] == "secret":
            _fail("unknown_settings_field")
        field = fields[name]
        if field["type"] == "number":
            if item is not None:
                _integer(item, field.get("min", 1), field.get("max", 1_000_000))
        elif field["type"] == "boolean":
            _boolean(item)
        else:
            _string(item)
    for item in value["secrets"].values():
        _string(item)
    # _service checks the kind-specific key domain, scalar types, enum/ranges,
    # scripts and secret lengths. Preserve the stored form rather than adding
    # newer catalog defaults to legacy dictionaries (e.g. Bing options={}).
    service = object.__new__(SearchService)
    try:
        service._service({"id": value["id"], "kind": value["kind"], "name": value["name"],
                          "options": value["options"], "secret_updates": value["secrets"]})
    except SearchError:
        raise SyncSettingsCodecError("invalid_settings_value") from None


def _search_local(value):
    _object(value, _SEARCH_LOCAL)
    if "revision" in value:
        _integer(value["revision"])
    if value.get("selected_service_id") is not None:
        _identifier(value["selected_service_id"])
    if "timeout_seconds" in value:
        _integer(value["timeout_seconds"], 5, 120)
    if "services" in value:
        _array(value["services"], _service)
        ids = [item["id"] for item in value["services"]]
        if len(ids) > 50 or len(set(ids)) != len(ids):
            _fail()
        if value.get("selected_service_id") is not None and value["selected_service_id"] not in ids:
            _fail()


def _configuration(value):
    from .adaptive_preferences import validate_configuration

    _object(value, _CONFIGURATION_FIELDS, required=_CONFIGURATION_FIELDS)
    for item in value.values():
        _string(item)
    validate_configuration(value)


def _rules(value):
    from .adaptive_preferences import AdaptivePreferencesService

    def rule(item):
        _object(item, {"id", "configuration", "enabled", "source"}, required={"id", "configuration", "enabled", "source"})
        _identifier(item["id"])
        _configuration(item["configuration"])
        _boolean(item["enabled"])
        source = item["source"]
        _object(source, {"candidate_id", "start", "end"}, required={"candidate_id", "start", "end"})
        _identifier(source["candidate_id"])
        _integer(source["start"])
        _integer(source["end"])

    _array(value, rule)
    AdaptivePreferencesService._validate_saved_rules(value)


def _adaptive_business(value):
    _object(value, _ADAPTIVE_BUSINESS, required=_ADAPTIVE_BUSINESS)
    _integer(value["schema_version"], 1, 1)
    _integer(value["revision"])
    _string(value["created_at"])
    _rules(value["rules"])
    if type(value["history"]) is not list:
        _fail()
    revisions = set()
    for item in value["history"]:
        _object(item, {"revision", "created_at", "rules"}, required={"revision", "created_at", "rules"})
        _integer(item["revision"], 0, value["revision"])
        _string(item["created_at"])
        _rules(item["rules"])
        if item["revision"] in revisions:
            _fail()
        revisions.add(item["revision"])
    if 0 not in revisions:
        _fail()
    _array(value["suppressed"], _configuration)
    _array(value["handled"], _identifier)
    _array(value["reconsidered"], _identifier)
    if type(value["dismissed"]) is not dict:
        _fail()
    for key, configuration in value["dismissed"].items():
        _identifier(key)
        _configuration(configuration)


def _snapshot_model(value, *, business=False):
    from .sync_snapshot import export_run_snapshot

    if value is None:
        return None
    result = export_run_snapshot({"model_control": value})["model_control"]
    if business and result != value:
        _fail("local_settings_in_business")
    return result


def _persona_business(value):
    from .personas import Package, check_style

    _object(value, _PERSONA_BUSINESS, required={"revision", "active_id", "profiles"})
    _integer(value["revision"])
    if value["active_id"] is not None:
        _identifier(value["active_id"])
    if type(value["profiles"]) is not list:
        _fail()
    ids = set()
    for profile in value["profiles"]:
        _object(profile, {"id", "versions"}, required={"id", "versions"})
        _identifier(profile["id"])
        if profile["id"] in ids or type(profile["versions"]) is not list or not profile["versions"]:
            _fail()
        ids.add(profile["id"])
        versions = set()
        for version in profile["versions"]:
            _object(version, _PERSONA_VERSION, required=_PERSONA_VERSION - {"model"})
            _integer(version["version"], 1)
            _integer(version["schema_version"], 1, 1)
            _string(version["created_at"])
            _object(version["style"], _PERSONA_STYLE)
            package = {key: version[key] for key in _PERSONA_PACKAGE}
            Package.model_validate(package, strict=True)
            check_style(version["style"])
            if version["version"] in versions:
                _fail()
            versions.add(version["version"])
            if "model" in version:
                _snapshot_model(version["model"], business=True)
    if value["active_id"] is not None and value["active_id"] not in ids:
        _fail()
    if "assignments" in value:
        if type(value["assignments"]) is not dict:
            _fail()
        for scope, profile_id in value["assignments"].items():
            _identifier(scope)
            kind, separator, identifier = scope.partition(":")
            if kind not in {"plan", "task", "conversation", "discussion"} or not separator:
                _fail("invalid_settings_map_key")
            _identifier(identifier)
            if profile_id is not None:
                _identifier(profile_id)
                if profile_id not in ids:
                    _fail()


def _persona_local(value):
    _object(value, {"requests", "persona_model_layers", "persona_model_bindings"})
    if "requests" in value:
        _request_map(value["requests"])
    for section in ("persona_model_layers", "persona_model_bindings"):
        overlays = value.get(section, {})
        if type(overlays) is not dict:
            _fail()
        for profile, versions in overlays.items():
            _identifier(profile)
            if type(versions) is not dict:
                _fail()
            for version, item in versions.items():
                if type(version) is not str or not re.fullmatch(r"[1-9][0-9]*", version):
                    _fail("invalid_settings_map_key")
                _integer(int(version), 1)
                if section == "persona_model_layers":
                    _snapshot_model({"layers": item})
                elif type(item) is not dict or "layers" in item or _snapshot_model(item) != {}:
                    _fail()


def _local(family, value):
    if family == "learning-preferences":
        _learning_local(value)
    elif family == "search-settings":
        _search_local(value)
    elif family == "adaptive-learning":
        _object(value, {"requests"})
        if "requests" in value:
            _request_map(value["requests"])
    else:
        _persona_local(value)


def validate_business(family: str, business: dict) -> None:
    """Validate an entire portable aggregate, including all dynamic map values."""
    if family not in FAMILIES:
        _fail("unsupported_settings_family")
    validators = (_learning_business, _search_business, _adaptive_business, _persona_business)
    try:
        validators[FAMILIES.index(family)](business)
    except SyncSettingsCodecError:
        raise
    except (ValueError, TypeError, KeyError, AttributeError):
        raise SyncSettingsCodecError("invalid_settings_value") from None


def split_settings(key: str, value: dict) -> tuple[dict, dict]:
    """Split a known legacy value without normalization or shared mutable data."""
    family = _family(key)
    if type(value) is not dict:
        _fail()
    saved = copy.deepcopy(value)
    if family == "learning-preferences":
        _object(saved, _LEARNING_BUSINESS | _LEARNING_LOCAL)
        business = {name: item for name, item in saved.items() if name in _LEARNING_BUSINESS}
        local = {name: item for name, item in saved.items() if name in _LEARNING_LOCAL - {"search"}}
        if "search" in saved:
            _object(saved["search"], {"mode", "service_id", "parameters"}, required={"mode"})
            business["search"] = {"mode": saved["search"]["mode"]}
            selection = {name: item for name, item in saved["search"].items() if name != "mode"}
            if selection:
                local["search"] = selection
    elif family == "search-settings":
        _object(saved, _SEARCH_BUSINESS | _SEARCH_LOCAL)
        business = {name: item for name, item in saved.items() if name in _SEARCH_BUSINESS}
        local = {name: item for name, item in saved.items() if name in _SEARCH_LOCAL}
    else:
        allowed = _ADAPTIVE_BUSINESS if family == "adaptive-learning" else _PERSONA_BUSINESS
        _object(saved, allowed | {"requests"})
        business = {name: item for name, item in saved.items() if name != "requests"}
        local = {"requests": saved["requests"]} if "requests" in saved else {}
        if family == "persona-profiles":
            try:
                overlays = {}
                bindings = {}
                for profile in business.get("profiles", []):
                    for version in profile.get("versions", []):
                        if version.get("model") is not None:
                            original = version["model"]
                            version["model"] = _snapshot_model(original)
                            binding = {field: original[field] for field in original.keys() - version["model"].keys() - {"layers"}}
                            if binding:
                                bindings.setdefault(profile["id"], {})[str(version["version"])] = binding
                            if "layers" in original:
                                overlays.setdefault(profile["id"], {})[str(version["version"])] = original["layers"]
                if bindings:
                    local["persona_model_bindings"] = bindings
                if overlays:
                    local["persona_model_layers"] = overlays
            except (ValueError, TypeError, KeyError, AttributeError):
                raise SyncSettingsCodecError("invalid_settings_value") from None
    validate_business(family, business)
    try:
        _local(family, local)
    except SyncSettingsCodecError:
        raise
    except (ValueError, TypeError, KeyError, AttributeError):
        raise SyncSettingsCodecError("invalid_settings_value") from None
    return business, local


def merge_settings(key: str, business: dict, local: dict) -> dict:
    """Restore the service shape; absent local execution choices stay absent.

    In particular, external search remains external until the device configures
    a service. Unmatched persona overlays remain in the caller's local storage;
    only matching profile/version history receives its own device layer.
    """
    family = _family(key)
    validate_business(family, business)
    try:
        _local(family, local)
    except SyncSettingsCodecError:
        raise
    except (ValueError, TypeError, KeyError, AttributeError):
        raise SyncSettingsCodecError("invalid_settings_value") from None
    result = copy.deepcopy(business)
    if family == "learning-preferences":
        result.update(copy.deepcopy({name: value for name, value in local.items() if name != "search"}))
        result["search"].update(copy.deepcopy(local.get("search", {})))
    elif family == "persona-profiles":
        if "requests" in local:
            result["requests"] = copy.deepcopy(local["requests"])
        overlays = local.get("persona_model_layers", {})
        for profile in result["profiles"]:
            versions = overlays.get(profile["id"], {})
            bindings = local.get("persona_model_bindings", {}).get(profile["id"], {})
            for version in profile["versions"]:
                if version.get("model") is not None:
                    version["model"].update(copy.deepcopy(bindings.get(str(version["version"]), {})))
                layers = versions.get(str(version["version"]))
                if layers is not None and version.get("model") is not None:
                    version["model"]["layers"] = copy.deepcopy(layers)
    else:
        result.update(copy.deepcopy(local))
    return result
