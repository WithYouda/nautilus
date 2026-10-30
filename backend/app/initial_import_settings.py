"""Explicit one-time configuration transfer, separate from Sync V3 portability."""
from __future__ import annotations

import json

from .sync_settings_codec import FAMILIES, split_settings, merge_settings


class InitialImportSettingsError(ValueError):
    pass


def _clean(key, value, owner):
    prefix, separator, saved_owner = key.partition(':')
    if not separator or saved_owner != owner:
        raise InitialImportSettingsError('initial_import_settings_owner')
    if prefix in FAMILIES:
        business, local = split_settings(key, value)
        if prefix == 'search-settings':
            for service in local.get('services', []):
                service['secrets'] = {}
        return merge_settings(key, business, local)
    if prefix == 'material-ocr':
        if type(value) is not dict or set(value) != {'provider_profile_id', 'provider_model_id'}:
            raise InitialImportSettingsError('initial_import_settings_fields')
        values = list(value.values())
        if not (all(v is None for v in values) or all(type(v) is str and v.strip() for v in values)):
            raise InitialImportSettingsError('initial_import_settings_model')
        return dict(value)
    if prefix == 'python-plugin':
        from .routers.python_execution import Config
        parsed = Config.model_validate(value)
        return {**parsed.model_dump(), 'enabled': False}
    raise InitialImportSettingsError('initial_import_settings_family')


def export_initial_import_settings(credentials, owner: str) -> dict:
    """Read only named application settings; never copy the credential store."""
    result = {}
    with credentials._lock:
        if not credentials.store_path.exists() and not credentials._cache:
            return {'format': 'nautilus-initial-settings/1', 'owner_id': owner, 'entries': result}
        for family in (*FAMILIES, 'material-ocr', 'python-plugin'):
            key = family + ':' + owner
            raw = credentials.get(key)
            if raw is not None:
                result[key] = _clean(key, json.loads(raw), owner)
    return {'format': 'nautilus-initial-settings/1', 'owner_id': owner, 'entries': result}


def validate_initial_import_settings(document: dict, owner: str) -> dict:
    if (type(document) is not dict or set(document) != {'format', 'owner_id', 'entries'}
            or document['format'] != 'nautilus-initial-settings/1' or document['owner_id'] != owner
            or type(document['entries']) is not dict):
        raise InitialImportSettingsError('initial_import_settings_document')
    for key, value in document['entries'].items():
        if type(key) is not str or _clean(key, value, owner) != value:
            raise InitialImportSettingsError('initial_import_settings_authority')
    return document['entries']


def install_initial_import_settings(document: dict, owner: str, credentials) -> int:
    entries = validate_initial_import_settings(document, owner)
    if credentials.names():
        raise InitialImportSettingsError('initial_import_settings_target_not_empty')
    for key, value in entries.items():
        credentials.set(key, json.dumps(value, ensure_ascii=False))
    return len(entries)
