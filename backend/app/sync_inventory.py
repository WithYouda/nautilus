"""Names and field paths from actual attached stores, never their contents.

The native host supplies a fresh browser snapshot and reads its own draft
preferences. A missing snapshot is an error, not evidence of an empty store.
"""
from __future__ import annotations

import json
from collections.abc import Mapping

from .sync_registry import SyncRegistryError, _setting_paths, load_registry, validate_settings_coverage


def inventory_from_values(values):
    if not isinstance(values,Mapping):raise SyncRegistryError('invalid_setting_inventory')
    result={}
    for key,raw in values.items():
        if type(key) is not str or type(raw) is not str:raise SyncRegistryError('invalid_setting_inventory')
        try:value=json.loads(raw)
        except ValueError:value=raw
        result[key]=sorted(set(_setting_paths(value)))
    return result


def collect_inventory(credentials,*,browser,android_drafts,registry=None):
    registry=load_registry() if registry is None else registry
    if type(browser) is not dict or set(browser)!={'local_storage','session_storage'}:
        raise SyncRegistryError('client_inventory_required')
    result={}
    for store,items in browser.items():
        if type(items) is not dict:raise SyncRegistryError('invalid_setting_inventory')
        result[store]={}
        for key,paths in items.items():
            if type(key) is not str or type(paths) is not list or any(type(path) is not str for path in paths):
                raise SyncRegistryError('invalid_setting_inventory')
            result[store][key]=sorted(set(paths))
    with credentials._lock:
        result['credential_store']=inventory_from_values(credentials._load())
    # Android passes the actual getAll() snapshot, including null tombstones
    # and unknown keys. A non-Android host explicitly supplies an empty map.
    result['android_device_drafts']=inventory_from_values(android_drafts)
    # A preserved old-origin value is still checked against its original typed
    # browser contract. Archiving must not hide an unknown nested setting field.
    for key, raw in android_drafts.items():
        if key.startswith('nautilus.legacy-browser-entry:'):
            try:
                entry = json.loads(raw)
                original = inventory_from_values({entry['key']: entry['value']})
            except (ValueError, TypeError, KeyError):
                raise SyncRegistryError('invalid_legacy_browser_entry') from None
            validate_settings_coverage('local_storage', original, registry)
    if set(result)!=set(registry['persistent_settings']):raise SyncRegistryError('setting_store_coverage_missing')
    for store,items in result.items():validate_settings_coverage(store,items,registry)
    return result
