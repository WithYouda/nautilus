"""Sync V3 canonical bytes shared with the isolated Rust protocol crate.

No database writes or transport. Exact decimals and large integers are strings;
ordinary floating point numbers use RFC 8785's ECMAScript representation.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from copy import deepcopy

import rfc8785

MAX_SAFE_INTEGER = 9007199254740991
MAX_DEPTH = 64


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _integer(value):
    result = int(value)
    if abs(result) > MAX_SAFE_INTEGER:
        raise ValueError("large integer requires a decimal string")
    return result


def _constant(value):
    raise ValueError("nonfinite JSON number")


def _validate(value, depth=0):
    if depth > MAX_DEPTH:
        raise ValueError("JSON nesting limit")
    if isinstance(value, str):
        value.encode("utf-8", errors="strict")
    elif isinstance(value, bool) or value is None:
        pass
    elif isinstance(value, int):
        if abs(value) > MAX_SAFE_INTEGER:
            raise ValueError("large integer requires a decimal string")
    elif isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("nonfinite JSON number")
    elif isinstance(value, list):
        for item in value:
            _validate(item, depth + 1)
    elif isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise ValueError("JSON key must be a string")
            _validate(key, depth + 1)
            _validate(item, depth + 1)
    else:
        raise ValueError("unsupported JSON value")


def parse(data: bytes):
    # Strict UTF-8; no BOM or alternate encodings guessed by json.loads(bytes).
    value = json.loads(data.decode("utf-8"), object_pairs_hook=_pairs,
                       parse_int=_integer, parse_constant=_constant)
    _validate(value)
    return value


def encode(value) -> bytes:
    _validate(value)
    return rfc8785.dumps(value)


def canonicalize(data: bytes) -> bytes:
    return encode(parse(data))


def normalize_revision(revision: dict) -> dict:
    """Validate the shared envelope and normalize only protocol sets."""
    fields = {"workspace_id", "kind", "object_id", "schema_version", "parents",
              "operation", "payload", "refs", "lineage", "origin_device_id", "created_at"}
    if not isinstance(revision, dict) or set(revision) != fields:
        raise ValueError("revision fields")
    for field in ("workspace_id", "kind", "object_id", "origin_device_id"):
        if not isinstance(revision[field], str) or not revision[field]:
            raise ValueError("revision identity")
    if type(revision["schema_version"]) is not int or not 1 <= revision["schema_version"] <= 0xffffffff:
        raise ValueError("revision schema")
    if revision["operation"] not in {"put", "soft_delete", "restore", "resolve"}:
        raise ValueError("revision operation")
    if revision["created_at"] is not None and not isinstance(revision["created_at"], str):
        raise ValueError("revision time")
    payload = revision["payload"]
    is_hash = lambda value: isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value)
    if (not isinstance(payload, dict) or set(payload) != {"sha256", "byte_length", "codec"}
            or not is_hash(payload["sha256"]) or type(payload["byte_length"]) is not int
            or not 0 <= payload["byte_length"] <= MAX_SAFE_INTEGER
            or payload["codec"] not in {"json", "raw"}):
        raise ValueError("revision payload")
    if not isinstance(revision["parents"], list) or not all(is_hash(p) for p in revision["parents"]):
        raise ValueError("revision parents")
    for field, keys in (("refs", {"kind", "object_id", "revision_id", "role"}),
                        ("lineage", {"kind", "object_id"})):
        if not isinstance(revision[field], list):
            raise ValueError("revision references")
        for item in revision[field]:
            if (not isinstance(item, dict) or set(item) != keys
                    or any(not isinstance(item[k], str) or not item[k] for k in keys)):
                raise ValueError("revision reference")
            if field == "refs" and (not is_hash(item["revision_id"]) or item["role"] not in {"content", "organization"}):
                raise ValueError("revision reference role")
    value = deepcopy(revision)
    value["parents"] = sorted(set(value["parents"]))
    for field, keys in (("refs", ("kind", "object_id", "revision_id", "role")),
                        ("lineage", ("kind", "object_id"))):
        unique = {tuple(item[key] for key in keys): item for item in value[field]}
        value[field] = [unique[key] for key in sorted(unique)]
    return value


def revision_id(revision: dict) -> str:
    return hashlib.sha256(b"nautilus/revision/3\0" + encode(normalize_revision(revision))).hexdigest()
