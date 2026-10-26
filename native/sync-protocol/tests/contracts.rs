use nautilus_sync_protocol::{canonical, merge::*, wire::*, *};
use serde_json::Value;
use std::{
    collections::{BTreeMap, BTreeSet},
    io::{self, Read},
};

fn revision(object: &str, body: &str, parents: Vec<String>) -> Revision {
    Revision {
        workspace_id: "w".into(),
        kind: "material".into(),
        object_id: object.into(),
        schema_version: 1,
        parents,
        operation: Operation::Put,
        payload: Payload {
            sha256: canonical::sha256(body.as_bytes()),
            byte_length: body.len() as u64,
            codec: Codec::Raw,
        },
        refs: vec![],
        lineage: vec![],
        origin_device_id: "a".into(),
        created_at: None,
    }
}
fn graph() -> RevisionGraph {
    RevisionGraph::new(
        "w",
        BTreeMap::from([(
            "material".into(),
            KindPolicy {
                schema: 1,
                merge: MergePolicy::MultiVersion,
            },
        )]),
    )
}
fn insert(g: &mut RevisionGraph, r: Revision, p: &Purges) -> Result<MergeResult> {
    g.insert(r, p, LineageCheck::Complete)
}
fn change(seq: u64, r: Revision) -> Change {
    Change {
        actor_id: "actor-a".into(),
        partition: Partition::Main,
        seq,
        group_id: "group".into(),
        revision_id: r.id().unwrap(),
        revision: r,
    }
}
fn fence(object: &str) -> PurgeFence {
    PurgeFence {
        legacy_origin: None,
        purge_id: "purge-1".into(),
        workspace_id: "w".into(),
        initiator_device_id: "a".into(),
        target_roots: vec![revision(object, "", vec![]).object()],
        closure_rule_version: 1,
        confirmed_scope_digest: canonical::sha256(b"scope"),
        target_devices: vec!["a".into(), "b".into(), "c".into()],
        created_at: "now".into(),
    }
}
fn hello() -> Hello {
    Hello {
        workspace_id: "w".into(),
        device_id: "b".into(),
        pairing_id: "paired".into(),
        min_major: 3,
        max_major: 3,
        minor: 0,
        registry_version: 1,
        registry_digest: canonical::sha256(b"registry"),
        capabilities: BTreeSet::from(["material".into()]),
        limits: Limits::default(),
    }
}
fn gate() -> SessionGate {
    let h = hello();
    SessionGate::new(
        "w".into(),
        "b".into(),
        "paired".into(),
        (h.registry_version, h.registry_digest),
        h.capabilities,
    )
}

#[test]
fn shared_canonical_vectors() {
    let vectors: Value = serde_json::from_str(include_str!(
        "../../../contracts/sync-v3/canonical-vectors.json"
    ))
    .unwrap();
    for v in vectors["valid"].as_array().unwrap() {
        let bytes = canonical::json(v["input"].as_str().unwrap().as_bytes()).unwrap();
        assert_eq!(bytes, v["canonical"].as_str().unwrap().as_bytes());
        assert_eq!(canonical::sha256(&bytes), v["sha256"]);
    }
    for v in vectors["invalid"].as_array().unwrap() {
        assert!(
            canonical::json(v.as_str().unwrap().as_bytes()).is_err(),
            "{v}"
        );
    }
    let r: Revision = serde_json::from_value(vectors["revision"].clone()).unwrap();
    assert_eq!(r.id().unwrap(), vectors["revision_id"]);
    assert_ne!(
        canonical::json(br#""e\u0301""#).unwrap(),
        canonical::json("\"é\"".as_bytes()).unwrap()
    );
}
#[test]
fn out_of_order_versions_wait_and_duplicate_is_idempotent() {
    let p = Purges::new("w");
    let mut g = graph();
    let root = revision("x", "root", vec![]);
    let child = revision("x", "child", vec![root.id().unwrap()]);
    assert_eq!(insert(&mut g, child.clone(), &p), Ok(MergeResult::Pending));
    assert!(g.heads(&root.object()).is_empty());
    insert(&mut g, root.clone(), &p).unwrap();
    assert_eq!(
        g.heads(&root.object()),
        BTreeSet::from([child.id().unwrap()])
    );
    assert_eq!(insert(&mut g, child, &p), Ok(MergeResult::Duplicate));
}
#[test]
fn concurrent_edits_ignore_clocks_and_require_all_heads_to_resolve() {
    let p = Purges::new("w");
    let mut g = graph();
    let root = revision("x", "root", vec![]);
    insert(&mut g, root.clone(), &p).unwrap();
    let mut a = revision("x", "a", vec![root.id().unwrap()]);
    a.created_at = Some("tomorrow".into());
    let mut b = revision("x", "b", a.parents.clone());
    b.created_at = Some("yesterday".into());
    insert(&mut g, a.clone(), &p).unwrap();
    insert(&mut g, b.clone(), &p).unwrap();
    let heads = g.heads(&root.object());
    assert_eq!(heads.len(), 2);
    assert_eq!(g.selected(&root.object(), None), None);
    assert_eq!(
        g.selected(&root.object(), Some(&a.id().unwrap())),
        Some(a.id().unwrap())
    );
    let mut resolution = revision("x", "chosen", heads.iter().cloned().collect());
    resolution.operation = Operation::Resolve;
    g.check_local_decision(&resolution, &heads).unwrap();
    let c = revision("x", "third", vec![root.id().unwrap()]);
    insert(&mut g, c, &p).unwrap();
    assert_eq!(
        g.check_local_decision(&resolution, &heads),
        Err(Error::StaleHeads)
    );
    resolution.parents = g.heads(&root.object()).into_iter().collect();
    g.check_local_decision(&resolution, &g.heads(&root.object()))
        .unwrap();
    insert(&mut g, resolution, &p).unwrap();
    assert_eq!(g.heads(&root.object()).len(), 1);
}
#[test]
fn delete_hides_concurrent_edit_restore_references_both() {
    let p = Purges::new("w");
    let mut g = graph();
    let root = revision("x", "root", vec![]);
    insert(&mut g, root.clone(), &p).unwrap();
    let mut delete = revision("x", "", vec![root.id().unwrap()]);
    delete.operation = Operation::SoftDelete;
    insert(&mut g, delete, &p).unwrap();
    insert(&mut g, revision("x", "edit", vec![root.id().unwrap()]), &p).unwrap();
    assert!(g.hidden(&root.object()));
    let heads = g.heads(&root.object());
    let mut restore = revision("x", "restored", heads.iter().cloned().collect());
    restore.operation = Operation::Restore;
    g.check_local_decision(&restore, &heads).unwrap();
    insert(&mut g, restore, &p).unwrap();
    assert!(!g.hidden(&root.object()));
}
#[test]
fn cross_object_parents_and_mismatched_refs_are_rejected_even_out_of_order() {
    let p = Purges::new("w");
    let mut g = graph();
    let root = revision("x", "root", vec![]);
    insert(
        &mut g,
        revision("other", "bad", vec![root.id().unwrap()]),
        &p,
    )
    .unwrap();
    assert!(matches!(insert(&mut g, root, &p), Err(Error::Invalid(_))));
    let mut g = graph();
    let root = revision("x", "root", vec![]);
    insert(&mut g, root.clone(), &p).unwrap();
    let mut r = revision("answer", "text", vec![]);
    r.refs.push(Reference {
        kind: "material".into(),
        object_id: "wrong".into(),
        revision_id: root.id().unwrap(),
        role: ReferenceRole::Content,
    });
    assert!(insert(&mut g, r, &p).is_err());
}
#[test]
fn immutable_facts_union_by_identity_without_overwrite() {
    let p = Purges::new("w");
    let mut g = RevisionGraph::new(
        "w",
        BTreeMap::from([(
            "material".into(),
            KindPolicy {
                schema: 1,
                merge: MergePolicy::ImmutableFact,
            },
        )]),
    );
    let a = revision("a", "one", vec![]);
    insert(&mut g, a.clone(), &p).unwrap();
    insert(&mut g, revision("b", "two", vec![]), &p).unwrap();
    assert_eq!(insert(&mut g, a, &p), Ok(MergeResult::Duplicate));
    assert_eq!(
        insert(&mut g, revision("a", "overwrite", vec![]), &p),
        Err(Error::Collision)
    );
}
#[test]
fn unknown_kind_schema_or_workspace_and_incomplete_lineage_cannot_apply() {
    let p = Purges::new("w");
    let mut g = graph();
    let mut r = revision("x", "", vec![]);
    r.schema_version = 2;
    assert_eq!(insert(&mut g, r.clone(), &p), Err(Error::Version));
    r.schema_version = 1;
    r.kind = "unknown".into();
    assert_eq!(insert(&mut g, r.clone(), &p), Err(Error::Version));
    r.kind = "material".into();
    r.workspace_id = "other".into();
    assert_eq!(insert(&mut g, r.clone(), &p), Err(Error::Unauthorized));
    r.workspace_id = "w".into();
    assert_eq!(
        g.insert(r, &p, LineageCheck::Incomplete),
        Err(Error::MissingDependency)
    );
}
#[test]
fn sparse_receipt_and_application_never_skip_holes() {
    let mut cursors = Cursors::new("w");
    let c = change(47, revision("x", "late", vec![]));
    let stream = c.position().stream.clone();
    assert!(cursors.record_received(&c).unwrap());
    assert!(!cursors.record_received(&c).unwrap());
    cursors.record_applied(&[c.position()]).unwrap();
    let (received, applied) = cursors.ranges(&stream);
    assert_eq!(received.high_water(), 0);
    assert_eq!(applied.high_water(), 0);
    assert_eq!(
        received.missing(47).unwrap(),
        vec![SeqRange { first: 1, last: 46 }]
    );
    for i in 1..47 {
        let c = change(i, revision(&format!("{i}"), "x", vec![]));
        cursors.record_received(&c).unwrap();
        if i != 2 {
            cursors.record_applied(&[c.position()]).unwrap();
        }
    }
    let (received, applied) = cursors.ranges(&stream);
    assert_eq!(received.high_water(), 47);
    assert_eq!(applied.high_water(), 1);
    assert!(applied.contains(47));
}
#[test]
fn collision_stops_stream_without_replacing_history_and_forwarding_preserves_identity() {
    let c = change(1, revision("x", "original", vec![]));
    let mut a = Cursors::new("w");
    let mut b = Cursors::new("w");
    let mut forwarded = Cursors::new("w");
    for peer in [&mut a, &mut b, &mut forwarded] {
        peer.record_received(&c).unwrap();
        assert!(!peer.record_received(&c).unwrap());
    }
    assert_eq!(
        a.record_received(&change(1, revision("x", "different", vec![]))),
        Err(Error::Collision)
    );
    assert_eq!(a.record_received(&c), Err(Error::Collision));
    assert_eq!(a.record_applied(&[c.position()]), Err(Error::Collision));
}
#[test]
fn ranges_merge_without_expanding_large_intervals() {
    let mut r = RangeSet::default();
    r.insert(SeqRange {
        first: 3,
        last: crate::MAX_SAFE_INTEGER,
    })
    .unwrap();
    r.insert(SeqRange { first: 1, last: 2 }).unwrap();
    assert_eq!(r.ranges().len(), 1);
    assert_eq!(r.high_water(), MAX_SAFE_INTEGER);
    assert!(r.missing(MAX_SAFE_INTEGER).unwrap().is_empty());
}
#[test]
fn complete_group_requires_both_partitions_and_verified_payloads() {
    let a = change(1, revision("material", "bytes", vec![]));
    let mut b = change(1, revision("answer", "answer", vec![]));
    b.partition = Partition::Learning;
    let manifest = GroupManifest {
        workspace_id: "w".into(),
        group_id: "group".into(),
        members: vec![&a, &b]
            .iter()
            .map(|c| GroupMember {
                position: c.position(),
                revision_id: c.revision_id.clone(),
                change_digest: c.digest().unwrap(),
            })
            .collect(),
        required_payloads: vec![a.revision.payload.clone(), b.revision.payload.clone()],
    };
    let mut changes = BTreeMap::from([(a.position(), a.clone())]);
    let mut verified = BTreeSet::new();
    assert_eq!(
        manifest.ready(&changes, &verified),
        Err(Error::MissingDependency)
    );
    changes.insert(b.position(), b.clone());
    assert_eq!(
        manifest.ready(&changes, &verified),
        Err(Error::MissingDependency)
    );
    verified.extend(manifest.required_payloads.clone());
    manifest.ready(&changes, &verified).unwrap();
    let mut omitted = manifest.clone();
    omitted.required_payloads.pop();
    assert!(omitted.ready(&changes, &verified).is_err());
    changes.get_mut(&b.position()).unwrap().group_id = "different".into();
    assert_eq!(manifest.ready(&changes, &verified), Err(Error::Collision));
}
#[test]
fn purge_dominates_late_edit_restore_and_derived_new_id() {
    let mut p = Purges::new("w");
    let mut g = graph();
    let root = revision("x", "private", vec![]);
    insert(&mut g, root.clone(), &p).unwrap();
    let mut derived = revision("derived", "private derived", vec![]);
    derived.lineage.push(root.object());
    insert(&mut g, derived.clone(), &p).unwrap();
    p.restrict(fence("x")).unwrap();
    g.restrict(&p);
    assert!(g.heads(&root.object()).is_empty());
    assert!(g.heads(&derived.object()).is_empty());
    for op in [Operation::Put, Operation::Restore, Operation::Resolve] {
        let mut r = derived.clone();
        r.operation = op;
        r.object_id = format!("new-{op:?}");
        assert_eq!(insert(&mut g, r, &p), Err(Error::Purged));
    }
    insert(
        &mut g,
        revision("unrelated", "same permitted bytes", vec![]),
        &p,
    )
    .unwrap();
}
#[test]
fn redaction_needs_existing_fence_and_domain_verified_typed_path() {
    let mut p = Purges::new("w");
    let root = revision("x", "", vec![]).object();
    let derived = revision("derived", "", vec![]).object();
    let r = RedactedEntry {
        workspace_id: "w".into(),
        position: change(1, revision("x", "", vec![])).position(),
        group_id: "group".into(),
        revision_id: canonical::sha256(b"revision"),
        object: derived.clone(),
        purge_id: "purge-1".into(),
        lineage_path: vec![root.clone(), derived.clone()],
        group_member_index: 0,
        proof_version: None,
        replacement: None,
    };
    assert_eq!(
        p.validate_redaction(&r, |_, _| true),
        Err(Error::MissingDependency)
    );
    p.restrict(fence("x")).unwrap();
    assert!(p.validate_redaction(&r, |_, _| false).is_err());
    p.validate_redaction(&r, |a, b| a == &root && b == &derived)
        .unwrap();
}
#[test]
fn safe_history_proof_binds_original_causal_metadata_without_original_body() {
    let mut purges = Purges::new("w");
    purges.restrict(fence("root")).unwrap();
    let mut source = revision("history", "original private body", vec![canonical::sha256(b"parent")]);
    source.kind = "learning_stream".into();
    source.schema_version = 2;
    let source_id = source.id().unwrap();
    let mut safe = source.clone();
    safe.schema_version = 3;
    safe.parents = vec![source_id.clone()];
    safe.payload = revision("unused", "safe facts only", vec![]).payload;
    let mut proof = RedactedEntry {
        workspace_id: "w".into(), position: change(1, source.clone()).position(),
        group_id: "group".into(), revision_id: source_id.clone(), object: source.object(),
        purge_id: "purge-1".into(), lineage_path: vec![fence("root").target_roots[0].clone(), source.object()],
        group_member_index: 0, proof_version: Some(2),
        replacement: Some(HistoryReplacement { source_revision_id: source_id, revision: safe, source_revision: Some(source) }),
    };
    purges.validate_redaction(&proof, |_, _| true).unwrap();
    let encoded = serde_json::to_vec(&proof).unwrap();
    assert!(!String::from_utf8_lossy(&encoded).contains("original private body"));
    assert_eq!(serde_json::from_slice::<RedactedEntry>(&encoded).unwrap(), proof);
    proof.replacement.as_mut().unwrap().source_revision.as_mut().unwrap().parents.clear();
    assert!(purges.validate_redaction(&proof, |_, _| true).is_err());
}
#[test]
fn authenticated_pairing_registry_and_fence_restriction_precede_content() {
    let mut g = gate();
    assert_eq!(
        g.hello(&hello(), "impostor", true),
        Err(Error::Unauthorized)
    );
    let mut missing = hello();
    missing.capabilities.clear();
    assert_eq!(g.hello(&missing, "b", true), Err(Error::Version));
    g.hello(&hello(), "b", true).unwrap();
    assert_eq!(g.permit(&Frame::Idle), Err(Error::Unauthorized));
    g.fences_restricted().unwrap();
    g.permit(&Frame::Idle).unwrap();
    g.observe_new_fence();
    assert_eq!(g.permit(&Frame::Idle), Err(Error::Unauthorized));
    g.fences_restricted().unwrap();
    g.revoke();
    assert_eq!(g.permit(&Frame::Idle), Err(Error::Unauthorized));
}
struct PrefixOnly {
    bytes: io::Cursor<Vec<u8>>,
    body_read: bool,
}
impl Read for PrefixOnly {
    fn read(&mut self, buf: &mut [u8]) -> io::Result<usize> {
        if self.bytes.position() >= 4 {
            self.body_read = true;
            panic!("oversized body must not be read");
        }
        self.bytes.read(buf)
    }
}
#[test]
fn frame_length_is_checked_before_body_allocation_or_read() {
    let limits = Limits::default();
    let mut r = PrefixOnly {
        bytes: io::Cursor::new((limits.frame_bytes + 1).to_be_bytes().to_vec()),
        body_read: false,
    };
    assert_eq!(read_frame(&mut r, &limits), Err(Error::Limit));
    assert!(!r.body_read);
    let mut truncated = io::Cursor::new(vec![0, 0, 0, 20, 123]);
    assert_eq!(read_frame(&mut truncated, &limits), Err(Error::Io));
}
fn decode_json(s: &str) -> Result<Frame> {
    let mut data = (s.len() as u32).to_be_bytes().to_vec();
    data.extend(s.as_bytes());
    read_frame(&mut io::Cursor::new(data), &Limits::default())
}
#[test]
fn old_protocol_unknown_fields_duplicate_keys_and_deep_nesting_are_rejected() {
    for s in [
        r#"{"protocol":2,"turns":[]}"#,
        r#"{"major":3,"minor":0,"frame":{"type":"idle"},"secret":"bad"}"#,
        r#"{"major":3,"major":3,"minor":0,"frame":{"type":"idle"}}"#,
    ] {
        assert!(decode_json(s).is_err());
    }
    assert_eq!(
        decode_json(r#"{"major":2,"minor":0,"frame":{"type":"idle"}}"#),
        Err(Error::Version)
    );
    assert!(canonical::parse(format!("{}0{}", "[".repeat(66), "]".repeat(66)).as_bytes()).is_err());
    let encoded = encode(&Frame::Hello(hello()), &Limits::default()).unwrap();
    assert_eq!(
        read_frame(&mut io::Cursor::new(encoded), &Limits::default()).unwrap(),
        Frame::Hello(hello())
    );
}
#[test]
fn multi_frame_batch_budget_is_cumulative() {
    let limits = Limits {
        batch_changes: 2,
        batch_bytes: 1000,
        ..Limits::default()
    };
    let mut budget = BatchBudget::default();
    let frame = |part, last| Frame::ChangeBatch {
        batch_id: "b".into(),
        part,
        last,
        changes: vec![change(1, revision("x", "y", vec![]))],
    };
    budget.accept(&frame(0, false), 600, &limits).unwrap();
    assert_eq!(
        budget.accept(&frame(1, true), 600, &limits),
        Err(Error::Limit)
    );
    budget.accept(&frame(1, true), 400, &limits).unwrap();
}
#[test]
fn blob_chunk_hash_length_and_boundaries_and_payload_total_hash() {
    let bytes = b"abcdef";
    let m = BlobManifest {
        sha256: canonical::sha256(bytes),
        byte_length: 6,
        chunk_bytes: 4,
        chunk_hashes: vec![
            canonical::sha256(&bytes[..4]),
            canonical::sha256(&bytes[4..]),
        ],
    };
    let limits = Limits::default();
    m.verify_chunk(0, &bytes[..4], &limits).unwrap();
    m.verify_chunk(1, &bytes[4..], &limits).unwrap();
    assert!(m.verify_chunk(2, b"", &limits).is_err());
    assert!(m.verify_chunk(0, b"abcdX", &limits).is_err());
    assert!(m.verify_chunk(0, b"abce", &limits).is_err());
    let payload = Payload {
        sha256: m.sha256,
        byte_length: 6,
        codec: Codec::Raw,
    };
    payload.verify(bytes).unwrap();
    assert!(payload.verify(b"abcdeg").is_err());
}

#[test]
fn all_known_holders_remain_pending_until_their_own_erase_receipt() {
    let f = fence("x");
    let mut tracker = PurgeTracker::new(&f).unwrap();
    for device in ["a", "b"] {
        tracker
            .record(
                &PurgeReceipt {
                    purge_id: f.purge_id.clone(),
                    device_id: device.into(),
                    status: PurgeStatus::Erased,
                },
                device,
            )
            .unwrap();
    }
    assert!(!tracker.known_targets_erased());
    tracker
        .record(
            &PurgeReceipt {
                purge_id: f.purge_id.clone(),
                device_id: "c".into(),
                status: PurgeStatus::Unreachable,
            },
            "c",
        )
        .unwrap();
    assert!(!tracker.known_targets_erased());
    let receipt = PurgeReceipt {
        purge_id: f.purge_id.clone(),
        device_id: "c".into(),
        status: PurgeStatus::Erased,
    };
    assert_eq!(tracker.record(&receipt, "b"), Err(Error::Unauthorized));
    tracker.record(&receipt, "c").unwrap();
    assert!(tracker.known_targets_erased());
    tracker.discover_holder("later-offline-holder").unwrap();
    assert!(!tracker.known_targets_erased());
}
#[test]
fn zero_based_chunk_ranges_and_local_decode_limits_are_checked() {
    let f = Frame::WantBlob {
        sha256: canonical::sha256(b"blob"),
        missing_chunks: vec![ChunkRange {
            first_index: 0,
            last_index: 0,
        }],
    };
    encode(&f, &Limits::default()).unwrap();
    let f = Frame::WantBlob {
        sha256: canonical::sha256(b"blob"),
        missing_chunks: vec![ChunkRange {
            first_index: 2,
            last_index: 1,
        }],
    };
    assert!(encode(&f, &Limits::default()).is_err());
    let unbounded = Limits {
        frame_bytes: u32::MAX,
        ..Limits::default()
    };
    assert_eq!(
        read_frame(&mut io::Cursor::new(vec![]), &unbounded),
        Err(Error::Limit)
    );
}

#[test]
fn registry_identity_advertises_complete_build_after_s4_coverage() {
    let id = nautilus_sync_protocol::registry::identity().unwrap();
    assert_eq!(id.version, 1);
    assert!(canonical::hash_valid(&id.digest));
    assert!(!id.required_capabilities.is_empty());
    assert_eq!(
        nautilus_sync_protocol::registry::require_complete_support(),
        Ok(())
    );
}
#[test]
fn nonfinite_locally_constructed_values_cannot_turn_into_null() {
    assert!(canonical::encode(&f64::NAN).is_err());
    assert!(canonical::encode(&f64::INFINITY).is_err());
    assert!(canonical::encode(&u64::MAX).is_err());
}

#[test]
fn frontier_sparse_application_requires_receipt_and_cannot_disguise_a_gap() {
    let mut e = FrontierEntry {
        stream: StreamId {
            actor_id: "a".into(),
            partition: Partition::Main,
        },
        durable_received: 1,
        applied: 1,
        received_ranges: vec![SeqRange {
            first: 47,
            last: 47,
        }],
        applied_ranges: vec![SeqRange {
            first: 47,
            last: 47,
        }],
    };
    let frame = |e| Frame::Frontier {
        entries: vec![e],
        next_page: None,
    };
    encode(&frame(e.clone()), &Limits::default()).unwrap();
    e.applied_ranges = vec![SeqRange {
        first: 46,
        last: 47,
    }];
    assert!(encode(&frame(e.clone()), &Limits::default()).is_err());
    e.applied_ranges.clear();
    e.received_ranges = vec![SeqRange { first: 2, last: 47 }];
    assert!(encode(&frame(e), &Limits::default()).is_err());
}

#[test]
fn s3_metadata_requests_roundtrip_and_reject_unbounded_identity() {
    let limits = Limits::default();
    for frame in [
        Frame::WantGroup {
            group_id: "group".into(),
        },
        Frame::WantBlobManifest {
            sha256: "a".repeat(64),
            after_index: None,
        },
    ] {
        let bytes = encode(&frame, &limits).unwrap();
        assert_eq!(read_frame(&mut bytes.as_slice(), &limits).unwrap(), frame);
    }
    assert!(encode(
        &Frame::WantGroup {
            group_id: String::new()
        },
        &limits
    )
    .is_err());
    assert!(encode(
        &Frame::WantBlobManifest {
            sha256: "not-a-digest".into(),
            after_index: None
        },
        &limits
    )
    .is_err());
    assert!(encode(
        &Frame::WantGroup {
            group_id: "g".repeat(limits.frame_bytes as usize)
        },
        &limits
    )
    .is_err());
}

#[test]
fn s3_blob_manifest_pages_are_bounded_and_contiguous() {
    let limits = Limits::default();
    let page = Frame::BlobManifestPage {
        sha256: "a".repeat(64),
        byte_length: 300,
        chunk_bytes: 100,
        first_index: 0,
        chunk_hashes: vec!["b".repeat(64)],
        next_index: Some(1),
    };
    let bytes = encode(&page, &limits).unwrap();
    assert_eq!(read_frame(&mut bytes.as_slice(), &limits).unwrap(), page);
    let wrong = Frame::BlobManifestPage {
        sha256: "a".repeat(64),
        byte_length: 300,
        chunk_bytes: 100,
        first_index: 0,
        chunk_hashes: vec!["b".repeat(64)],
        next_index: Some(2),
    };
    assert!(encode(&wrong, &limits).is_err());
}
