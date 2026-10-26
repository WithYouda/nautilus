"""Resolve metadata selects actual captured forks without rewriting a fact."""
from copy import deepcopy
import hashlib
import threading
from types import MethodType

import pytest

from app.core.commands import EndSession, SaveTextArtifact, StartSession
from app.core.learning import LearningCore
from app.learning_domain import Principal
from app.sync_canonical import encode, parse, revision_id
from app.sync_capture import CaptureRuntime
from app.sync_learning_resolution import chain as archive_chain, validate_payload, validate_selection
from app.sync_storage import SyncStorageError
from test_sync_history_redaction import configure, erased_view
from test_sync_learning_stream import SOURCE, TARGET, capture, chain, worlds  # noqa: F401
from test_sync_learning_stream_ext import receive


@pytest.fixture(autouse=True)
def runtime_state(worlds):
    # The current host recorder also consults per-operation baseline context.
    for _, runtime in worlds:
        runtime.local = threading.local()
        runtime.source_device = MethodType(CaptureRuntime.source_device, runtime)


def packets(runtime):
    store = runtime.stores["learning"]
    result = {}
    for row in store.db.fetchall("SELECT revision_id,revision_cipher FROM sync_revision"):
        revision = parse(store.cipher.open(row[1]))
        payload = store.db.fetchone("SELECT content_cipher FROM sync_payload WHERE sha256=?", (revision["payload"]["sha256"],))
        if payload:
            result[row[0]] = revision, parse(store.cipher.open(payload[0]))
    return result


def rehash(packet, body, **changes):
    raw = encode(body)
    return packet[0] | changes | dict(payload=dict(codec="json", byte_length=len(raw), sha256=hashlib.sha256(raw).hexdigest())), body


def resolution(parents, selected, *, device="selection-device"):
    revision, value = selected
    if revision["schema_version"] == 6:
        event_id, version = value["selected_event_id"], value["through_version"]
    else:
        event = value["events"][-1].get("event", value["events"][-1])
        event_id, version = event["event_id"], event["aggregate_version"]
    body = dict(history_schema=6, id=value["id"], owner_id=value["owner_id"], aggregate_type=value["aggregate_type"],
                aggregate_id=value["aggregate_id"], selected_revision_id=revision_id(revision), selected_event_id=event_id, through_version=version)
    return rehash(selected, body, schema_version=6, operation="resolve", parents=sorted(revision_id(parent[0]) for parent in parents),
                  refs=[], lineage=[], origin_device_id=device, created_at=None)


def fork(worlds, version=2):
    (source, sr), (target, tr) = worlds
    configure(source, sr, version=version)
    configure(target, tr, version=version)
    created = chain(source, SOURCE, "resolution-shared")
    for kind, identifier in (("outcome", created["outcome"]), ("action", created["action"])):
        receive(target, tr, capture(source, sr, kind, identifier))
    branches = []
    for db, runtime, owner, suffix in ((source, sr, SOURCE, "source"), (target, tr, TARGET, "target")):
        core, principal = LearningCore(db), Principal.user(owner)
        session = core.execute(principal, StartSession(delegation_id=created["delegation"], expected_version=2), suffix + "-start")
        core.execute(principal, SaveTextArtifact(session_id=session["id"], content="PRIVATE " + suffix, expected_version=3), suffix + "-artifact")
        if version == 1:
            core.execute(principal, EndSession(session_id=session["id"], disposition="ended", expected_version=4), suffix + "-end")
        branches.append(capture(db, runtime, "action", created["action"], suffix + "-group"))
    archives = packets(sr) | packets(tr)
    return branches[0], branches[1], archives


@pytest.mark.parametrize("version", [1, 2])
def test_real_offline_capture_forks_select_one_path_and_keep_original_facts(worlds, version):
    left, right, archives = fork(worlds, version)
    selected = resolution([left, right], right)
    original = deepcopy(archives)
    validate_payload(*selected)
    result = validate_selection(*selected, archives.__getitem__)
    assert result["selected_revision_id"] == revision_id(right[0])
    assert result["tip_revision_id"] == revision_id(right[0])
    assert result["through_version"] == (5 if version == 1 else 4)
    assert result["selected_event_id"] == right[1]["events"][-1].get("event", right[1]["events"][-1])["event_id"]
    assert result["path"][-1] == right
    assert left not in result["path"]
    assert len(result["path"]) == 2
    assert archives == original
    assert set(selected[1]) == {"history_schema", "id", "owner_id", "aggregate_type", "aggregate_id", "selected_revision_id", "selected_event_id", "through_version"}


def test_nested_selection_and_causal_suffix_read_only_the_fixed_selected_branch(worlds):
    left, right, archives = fork(worlds)
    first = resolution([left, right], left)
    archives[revision_id(first[0])] = first
    second = resolution([first, right], first)
    archives[revision_id(second[0])] = second
    result = validate_selection(*second, archives.__getitem__)
    assert result["path"][-1] == left
    assert all(revision["schema_version"] != 6 for revision, _ in result["path"])
    assert archive_chain(revision_id(second[0]), archives.__getitem__) == result["path"]
    source, sr = worlds[0]
    session = source.fetchone("SELECT id FROM learning_session WHERE owner_id=?", (SOURCE,))[0]
    LearningCore(source).execute(Principal.user(SOURCE), SaveTextArtifact(session_id=session, content="PRIVATE suffix", expected_version=4), "source-suffix")
    suffix = capture(source, sr, "action", left[1]["aggregate_id"], "source-suffix-group")
    suffix = (suffix[0] | dict(parents=[revision_id(second[0])]), suffix[1])
    archives[revision_id(suffix[0])] = suffix
    path = archive_chain(revision_id(suffix[0]), archives.__getitem__)
    assert path[-1] == suffix and path[-2] == left and right not in path
    assert path[-1][1]["base"]["event_id"] == result["selected_event_id"]


def test_receiver_additional_unseen_head_does_not_change_authorized_parent_set(worlds):
    left, right, archives = fork(worlds)
    selected = resolution([left, right], left)
    third = resolution([left, right], right, device="third-device")
    archives[revision_id(third[0])] = third
    looked_up = []
    def lookup(rid):
        looked_up.append(rid)
        return archives[rid]
    assert validate_selection(*selected, lookup)["path"][-1] == left
    assert revision_id(third[0]) not in looked_up
    assert selected[0]["parents"] == sorted([revision_id(left[0]), revision_id(right[0])])


@pytest.mark.parametrize("change", [
    {"unknown": "PRIVATE"}, {"selected_event_id": "invented-event"}, {"through_version": 999},
    {"selected_revision_id": "f" * 64}, {"owner_id": "foreign-owner"},
])
def test_bad_resolution_fields_tip_owner_or_pointer_are_rejected(worlds, change):
    left, right, archives = fork(worlds)
    selected = resolution([left, right], left)
    malformed = rehash(selected, selected[1] | change)
    with pytest.raises(SyncStorageError):
        validate_selection(*malformed, archives.__getitem__)


def test_payload_hash_missing_parent_wrong_pin_and_source_base_hash_are_rejected(worlds):
    left, right, archives = fork(worlds)
    selected = resolution([left, right], left)
    with pytest.raises(SyncStorageError, match="payload_digest"):
        validate_payload(selected[0], selected[1] | dict(selected_event_id="tampered"))
    missing = dict(archives)
    del missing[revision_id(right[0])]
    with pytest.raises(SyncStorageError, match="history_unavailable"):
        validate_selection(*selected, missing.__getitem__)
    wrong = dict(archives)
    wrong[revision_id(left[0])] = right
    with pytest.raises(SyncStorageError, match="pin"):
        validate_selection(*selected, wrong.__getitem__)
    bad_body = deepcopy(left[1])
    bad_body["base"]["source_event_hash"] = "e" * 64
    bad = rehash(left, bad_body)
    malformed = resolution([bad, right], bad)
    wrong = dict(archives) | {revision_id(bad[0]): bad}
    with pytest.raises(SyncStorageError, match="base_relationship"):
        validate_selection(*malformed, wrong.__getitem__)


def test_safe_alias_uses_original_metadata_parent_without_reintroducing_cleared_body(worlds):
    _, original, safe, _, _, _ = erased_view(worlds)
    archives = packets(worlds[0][1])
    source_id, safe_id, alias = revision_id(original[0]), revision_id(safe[0]), "a" * 64
    value = (*safe, None, original[0])
    archives[source_id] = archives[safe_id] = value
    archives[alias] = (*safe, source_id, original[0])
    path = archive_chain(alias, archives.__getitem__)
    assert len(path) == 2 and path[-1] == safe
    assert b"private-canary-3" not in encode(path[-1][1])
    assert all(revision_id(revision) != source_id for revision, _ in path)
    missing_original = dict(archives) | {source_id: (*safe, None)}
    with pytest.raises(SyncStorageError, match="original_metadata_required"):
        archive_chain(source_id, missing_original.__getitem__)
    forged = original[0] | dict(created_at="forged-original-metadata")
    wrong = dict(archives) | {source_id: (*safe, None, forged)}
    with pytest.raises(SyncStorageError, match="original_metadata"):
        archive_chain(source_id, wrong.__getitem__)
    wrong = dict(archives) | {alias: (*safe, "b" * 64, original[0])}
    with pytest.raises(SyncStorageError, match="pin"):
        archive_chain(alias, wrong.__getitem__)
    # A broken trusted alias must fail as a cycle, rather than following the
    # safe view's original-member parent back into the same safe view forever.
    parent = original[0]["parents"][0]
    cyclic = dict(archives) | {parent: (*safe, source_id, original[0])}
    with pytest.raises(SyncStorageError, match="cycle"):
        archive_chain(source_id, cyclic.__getitem__)
