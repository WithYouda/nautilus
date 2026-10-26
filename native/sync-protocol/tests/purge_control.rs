use nautilus_sync_protocol::{canonical, wire::*, *};
use std::collections::BTreeSet;

fn state() -> PurgeState {
    PurgeState {
        workspace_id: "workspace".into(),
        state_digest: canonical::sha256(b"control"),
        devices: vec!["A".into(), "B".into()],
        edges: vec![MemberEdge {
            left: "A".into(),
            right: "B".into(),
            pairing_id: "pair-ab".into(),
            active: false,
            reporter: "B".into(),
        }],
        fences: vec![PurgeFence {
            legacy_origin: None,
            purge_id: "purge-1".into(),
            workspace_id: "workspace".into(),
            initiator_device_id: "A".into(),
            target_roots: vec![ObjectId {
                kind: "material".into(),
                object_id: "synthetic-root".into(),
            }],
            closure_rule_version: 1,
            confirmed_scope_digest: canonical::sha256(b"scope"),
            target_devices: vec!["A".into(), "B".into()],
            created_at: "synthetic-time".into(),
        }],
        receipts: vec![PurgeReceipt {
            purge_id: "purge-1".into(),
            device_id: "B".into(),
            status: PurgeStatus::Erased,
        }],
        next_page: Some("opaque-page-token".into()),
    }
}

fn frames() -> Vec<Frame> {
    vec![
        Frame::WantPurgeState { after: None },
        Frame::WantPurgeState {
            after: Some("opaque-page-token".into()),
        },
        Frame::PurgeState(state()),
        Frame::PurgeInventory {
            state_digest: state().state_digest,
        },
        Frame::PurgeFrontier {
            known_ids: vec!["purge-1".into()],
            next_page: None,
        },
        Frame::PurgeRange {
            fences: state().fences,
            next_page: None,
        },
        Frame::PurgeAck {
            receipts: state().receipts,
        },
    ]
}

#[test]
fn new_and_legacy_purge_frames_roundtrip_within_limits() {
    let limits = Limits::default();
    for frame in frames() {
        let bytes = encode(&frame, &limits).unwrap();
        assert_eq!(read_frame(&mut bytes.as_slice(), &limits).unwrap(), frame);
    }
    let mut large = state();
    large.fences[0].target_roots[0].object_id = "x".repeat(limits.frame_bytes as usize);
    assert_eq!(
        encode(&Frame::PurgeState(large), &limits),
        Err(Error::Limit)
    );
    let small = Limits {
        frame_bytes: 64,
        ..limits
    };
    let bytes = encode(&Frame::PurgeState(state()), &Limits::default()).unwrap();
    assert_eq!(read_frame(&mut bytes.as_slice(), &small), Err(Error::Limit));
}

#[test]
fn purge_state_requires_valid_edges_scope_digest_and_durable_receipts() {
    let limits = Limits::default();
    let mut invalid = vec![];
    let mut page = state();
    page.edges[0].reporter = "C".into();
    invalid.push(page);
    let mut page = state();
    page.edges[0].right = "A".into();
    invalid.push(page);
    let mut page = state();
    page.fences[0].workspace_id = "other".into();
    invalid.push(page);
    let mut page = state();
    page.fences[0].created_at.clear();
    invalid.push(page);
    let mut page = state();
    page.state_digest = "invalid".into();
    invalid.push(page);
    let mut page = state();
    page.receipts[0].status = PurgeStatus::Unreachable;
    invalid.push(page);
    let mut page = state();
    page.receipts[0].device_id.clear();
    invalid.push(page);
    let mut page = state();
    page.next_page = Some(String::new());
    invalid.push(page);
    for page in invalid {
        assert!(encode(&Frame::PurgeState(page), &limits).is_err());
    }
    assert!(encode(
        &Frame::WantPurgeState {
            after: Some(String::new())
        },
        &limits
    )
    .is_err());
    assert!(encode(
        &Frame::PurgeInventory {
            state_digest: "invalid".into()
        },
        &limits
    )
    .is_err());
}

#[test]
fn membership_and_page_fields_do_not_admit_unknown_payloads() {
    let frame = Frame::PurgeState(state());
    for path in ["page", "edge", "receipt"] {
        let mut value = serde_json::json!({"major":3,"minor":0,"frame":frame});
        let target = match path {
            "edge" => &mut value["frame"]["data"]["edges"][0],
            "receipt" => &mut value["frame"]["data"]["receipts"][0],
            _ => &mut value["frame"]["data"],
        };
        target["body"] = serde_json::json!("forbidden");
        let raw = canonical::encode(&value).unwrap();
        let mut bytes = (raw.len() as u32).to_be_bytes().to_vec();
        bytes.extend(raw);
        assert_eq!(
            read_frame(&mut bytes.as_slice(), &Limits::default()),
            Err(Error::Json)
        );
    }
}

#[test]
fn purge_phase_admits_control_pages_without_admitting_content() {
    let digest = canonical::sha256(b"registry");
    let mut gate = SessionGate::new(
        "workspace".into(),
        "B".into(),
        "pair-ab".into(),
        (1, digest.clone()),
        BTreeSet::new(),
    );
    for frame in frames() {
        assert_eq!(gate.permit(&frame), Err(Error::Unauthorized));
    }
    gate.hello(
        &Hello {
            workspace_id: "workspace".into(),
            device_id: "B".into(),
            pairing_id: "pair-ab".into(),
            min_major: 3,
            max_major: 3,
            minor: 0,
            registry_version: 1,
            registry_digest: digest,
            capabilities: BTreeSet::new(),
            limits: Limits::default(),
        },
        "B",
        true,
    )
    .unwrap();
    for frame in frames() {
        gate.permit(&frame).unwrap();
    }
    assert_eq!(gate.permit(&Frame::Idle), Err(Error::Unauthorized));
    gate.fences_restricted().unwrap();
    gate.permit(&Frame::Idle).unwrap();
    gate.revoke();
    for frame in frames() {
        assert_eq!(gate.permit(&frame), Err(Error::Unauthorized));
    }
}

#[test]
fn imported_sql_origin_is_explicit_and_roundtrips_without_becoming_a_member() {
    let mut value = state();
    value.fences[0].legacy_origin = Some(true);
    value.fences[0].initiator_device_id = "old-sql-device".into();
    let frame = Frame::PurgeState(value.clone());
    let limits = Limits::default();
    let bytes = encode(&frame, &limits).unwrap();
    assert_eq!(read_frame(&mut bytes.as_slice(), &limits).unwrap(), frame);
    assert!(!value.devices.contains(&"old-sql-device".into()));
    value.fences[0].legacy_origin = Some(false);
    assert!(encode(&Frame::PurgeState(value), &limits).is_err());
}
