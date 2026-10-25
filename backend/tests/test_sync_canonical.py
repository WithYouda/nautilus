import hashlib
import json
from pathlib import Path

import pytest

from app.sync_canonical import canonicalize, encode, revision_id

VECTORS = json.loads((Path(__file__).parents[2] / "contracts/sync-v3/canonical-vectors.json").read_text())


@pytest.mark.parametrize("vector", VECTORS["valid"], ids=lambda v: v["name"])
def test_shared_canonical_bytes_and_hash(vector):
    value = canonicalize(vector["input"].encode())
    assert value == vector["canonical"].encode()
    assert hashlib.sha256(value).hexdigest() == vector["sha256"]


@pytest.mark.parametrize("value", VECTORS["invalid"])
def test_reject_ambiguous_or_unsupported_json(value):
    with pytest.raises((ValueError, UnicodeError)):
        canonicalize(value.encode())


def test_shared_revision_with_parent_sets_unicode_and_cross_partition_refs():
    assert revision_id(VECTORS["revision"]) == VECTORS["revision_id"]
    changed = {**VECTORS["revision"], "parents": list(reversed(VECTORS["revision"]["parents"]))}
    assert revision_id(changed) == VECTORS["revision_id"]
    changed["origin_device_id"] = "different-device"
    assert revision_id(changed) != VECTORS["revision_id"]


def test_unicode_is_not_normalized_and_ordered_lists_are_not_sets():
    assert encode("é") != encode("e\u0301")
    assert encode([1, 2]) != encode([2, 1])


def test_nested_objects_are_bounded():
    with pytest.raises(ValueError):
        canonicalize(("[" * 66 + "0" + "]" * 66).encode())


@pytest.mark.parametrize("change", [
    {"schema_version": True}, {"operation": "execute"}, {"origin_device_id": ""},
    {"parents": ["unhashed-parent"]}, {"unknown_field": "private"},
])
def test_revision_envelope_is_typed_and_unknown_semantics_are_rejected(change):
    with pytest.raises(ValueError):
        revision_id({**VECTORS["revision"], **change})
