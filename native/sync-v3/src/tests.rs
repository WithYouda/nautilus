use super::*;

fn loopback(t: &Transport) -> EndpointAddr {
    let port = t
        .endpoint
        .bound_sockets()
        .iter()
        .find(|a| a.is_ipv4())
        .unwrap()
        .port();
    EndpointAddr::new(t.endpoint.id()).with_ip_addr(([127, 0, 0, 1], port).into())
}
fn grant(t: &Transport) -> Grant {
    Grant {
        id: t.device_id(),
        address: loopback(t),
        pairing_id: "synthetic-pair".into(),
        workspace_id: "synthetic-workspace".into(),
        local_confirmed: true,
        remote_confirmed: true,
    }
}
async fn pair() -> (
    Arc<Transport>,
    mpsc::Receiver<Event>,
    Arc<Transport>,
    mpsc::Receiver<Event>,
) {
    let (a, ae) = Transport::start(SecretKey::generate().to_bytes(), 0, vec![])
        .await
        .unwrap();
    let (b, be) = Transport::start(SecretKey::generate().to_bytes(), 0, vec![])
        .await
        .unwrap();
    a.set_peers(vec![grant(&b)]).unwrap();
    b.set_peers(vec![grant(&a)]).unwrap();
    (a, ae, b, be)
}
async fn request(events: &mut mpsc::Receiver<Event>) -> (String, String, Packet) {
    tokio::time::timeout(Duration::from_secs(5), async {
        loop {
            if let Event::Request {
                request_id,
                connection_id,
                frames,
                raw,
                ..
            } = events.recv().await.unwrap()
            {
                return (request_id, connection_id, Packet { frames, raw });
            }
        }
    })
    .await
    .unwrap()
}
fn control() -> Packet {
    Packet {
        frames: vec![Frame::PurgeFrontier {
            known_ids: vec![],
            next_page: None,
        }],
        raw: None,
    }
}

#[tokio::test]
async fn pairing_metadata_needs_local_window_and_never_grants_content_access() {
    use pairing::{Request as P, Reply as R};
    let (a, _) = Transport::start(SecretKey::generate().to_bytes(), 0, vec![]).await.unwrap();
    let (b, mut events) = Transport::start(SecretKey::generate().to_bytes(), 0, vec![]).await.unwrap();
    let hello = P::Hello { secret: "a".repeat(64), name: "synthetic A".into(), address: loopback(&a) };
    assert!(a.pairing_exchange(loopback(&b), hello.clone()).await.is_err());
    assert!(events.try_recv().is_err());
    b.pairing_listen(true).unwrap();
    let task = { let a=a.clone(); let remote=loopback(&b); tokio::spawn(async move { a.pairing_exchange(remote, hello).await }) };
    let Event::PairRequest { request_id, peer_id, request } = tokio::time::timeout(Duration::from_secs(5), events.recv()).await.unwrap().unwrap() else { panic!("not pairing metadata") };
    assert_eq!(peer_id, a.device_id());
    assert!(matches!(request, P::Hello { name, .. } if name == "synthetic A"));
    assert!(b.pairing_reply("unrelated-request", R::Ok).is_err());
    b.pairing_reply(&request_id, R::Hello { name: "synthetic B".into(), address: loopback(&b),
        pairing_id: "pair".into(), workspace_id: "workspace".into(), owners: vec!["owner".into()] }).unwrap();
    assert!(matches!(task.await.unwrap().unwrap(), R::Hello { name, .. } if name == "synthetic B"));
    assert!(a.state.lock().unwrap().grants.is_empty());
    assert!(b.state.lock().unwrap().grants.is_empty());
    assert!(a.exchange(&b.device_id(), control()).await.is_err());
    assert!(b.state.lock().unwrap().pair_pending.is_empty());
    b.state.lock().unwrap().pair_until=Some(std::time::Instant::now()-Duration::from_secs(1));
    assert!(a.pairing_exchange(loopback(&b), P::Reject { pairing_id:"pair".into() }).await.is_err());
    a.shutdown().await; b.shutdown().await;
}

#[tokio::test]
async fn pairing_rejects_raw_business_fields_oversized_frames_and_wrong_identity() {
    let (a, _) = Transport::start(SecretKey::generate().to_bytes(), 0, vec![]).await.unwrap();
    let (b, mut events) = Transport::start(SecretKey::generate().to_bytes(), 0, vec![]).await.unwrap();
    b.pairing_listen(true).unwrap();
    let mut wrong=serde_json::to_value(pairing::Request::Hello { secret:"b".repeat(64),name:"synthetic".into(),address:loopback(&b) }).unwrap();
    let wrong_identity=serde_json::to_vec(&wrong).unwrap();
    wrong["address"]=serde_json::to_value(loopback(&a)).unwrap();
    wrong["learning_body"]=serde_json::json!("SYNTHETIC CONTENT");
    let unknown=serde_json::to_vec(&wrong).unwrap();
    for bytes in [wrong_identity,unknown,vec![]] {
        let connection=a.endpoint.connect(loopback(&b),pairing::ALPN).await.unwrap();
        let (mut send,mut recv)=connection.open_bi().await.unwrap();
        let length=if bytes.is_empty() { 65537 } else { bytes.len() as u32 };
        send.write_all(&length.to_be_bytes()).await.unwrap();
        send.write_all(&bytes).await.unwrap(); send.finish().unwrap();
        assert!(tokio::time::timeout(Duration::from_secs(5),recv.read_to_end(65536)).await.unwrap().is_err());
        connection.close(0u32.into(),b"test done");
    }
    assert!(events.try_recv().is_err());
    assert!(b.state.lock().unwrap().pair_pending.is_empty());
    a.shutdown().await; b.shutdown().await;
}

#[tokio::test]
async fn paired_revocation_metadata_works_without_invitation_and_shutdown_drops_pending() {
    let (a, _, b, mut events) = pair().await;
    let task={ let a=a.clone();let remote=loopback(&b);tokio::spawn(async move {
        a.pairing_exchange(remote,pairing::Request::Revoke { pairing_id:"synthetic-pair".into() }).await
    })};
    let Event::PairRequest { request_id:_,peer_id,request } = tokio::time::timeout(Duration::from_secs(5),events.recv()).await.unwrap().unwrap() else { panic!("not revocation metadata") };
    assert_eq!(peer_id,a.device_id());
    assert!(matches!(request,pairing::Request::Revoke { .. }));
    b.shutdown().await;
    assert!(task.await.unwrap().is_err());
    assert!(b.state.lock().unwrap().pair_pending.is_empty());
    a.shutdown().await;
}
fn blob() -> Packet {
    let bytes = vec![37u8; CHUNK_MAX];
    let hash = canonical::sha256(&bytes);
    Packet {
        frames: vec![Frame::BlobChunk {
            sha256: hash.clone(),
            index: 0,
            byte_length: bytes.len() as u32,
            chunk_sha256: hash,
        }],
        raw: Some(bytes),
    }
}

#[test]
fn packet_bounds_and_raw_integrity() {
    let mut packet = blob();
    packet.validate().unwrap();
    packet.raw.as_mut().unwrap()[0] ^= 1;
    assert_eq!(packet.validate(), Err("invalid_raw"));
    packet.raw = None;
    assert_eq!(packet.validate(), Err("invalid_raw"));
    let mut packet = blob();
    packet.frames.push(Frame::Error {
        code: "extra".into(),
    });
    assert_eq!(packet.validate(), Err("invalid_raw"));
    assert!(Packet {
        frames: vec![Frame::Idle],
        raw: None
    }
    .validate()
    .is_err());
    assert!(Packet {
        frames: vec![Frame::Error { code: "x".into() }; 129],
        raw: None
    }
    .validate()
    .is_err());
    assert!(Packet {
        frames: vec![
            Frame::Error {
                code: "x".repeat(250_000)
            };
            9
        ],
        raw: None
    }
    .validate()
    .is_err());
}

#[tokio::test]
async fn confirmed_grants_require_matching_identity_and_lan() {
    let (a, _ae) = Transport::start(SecretKey::generate().to_bytes(), 0, vec![])
        .await
        .unwrap();
    let mut g = grant(&a);
    g.remote_confirmed = false;
    assert_eq!(a.set_peers(vec![g]), Err("unauthorized"));
    let mut g = grant(&a);
    g.id = SecretKey::generate().public().to_string();
    assert_eq!(a.set_peers(vec![g]), Err("unauthorized"));
    let mut g = grant(&a);
    g.address = EndpointAddr::new(a.endpoint.id()).with_ip_addr(([8, 8, 8, 8], 1).into());
    assert_eq!(a.set_peers(vec![g]), Err("unauthorized"));
    a.shutdown().await;
}

#[tokio::test]
async fn two_isolated_endpoints_roundtrip_control_and_max_raw() {
    let (a, mut ae, b, mut be) = pair().await;
    a.connect(&b.device_id()).await.unwrap();
    let b_id = b.device_id();
    let a_task = a.clone();
    let first = tokio::spawn(async move { a_task.exchange(&b_id, control()).await.unwrap() });
    let (request_id, inbound_id, received) = request(&mut be).await;
    assert_eq!(received.frames, control().frames);
    b.reply(&request_id, Packet::default()).unwrap();
    let first = first.await.unwrap();
    let a_connection = first.connection_id.clone();
    assert!(first.packet.frames.is_empty());
    assert!(first.packet.raw.is_none());
    drop(first);
    // The opposite direction reuses its real authenticated connection.
    let a_id = a.device_id();
    let b_task = b.clone();
    let second = tokio::spawn(async move { b_task.exchange(&a_id, blob()).await.unwrap() });
    let (request_id, inbound_on_a, received) = request(&mut ae).await;
    assert_eq!(inbound_on_a, a_connection);
    assert_eq!(received.raw, blob().raw);
    a.reply(&request_id, received).unwrap();
    let second = second.await.unwrap();
    assert_eq!(second.connection_id, inbound_id);
    assert_eq!(second.packet.raw, blob().raw);
    drop(second);
    a.shutdown().await;
    b.shutdown().await;
}

#[tokio::test]
async fn revoked_pending_request_cannot_reply_and_reconnect_has_new_identity() {
    let (a, _ae, b, mut be) = pair().await;
    assert!(matches!(
        a.exchange(&b.device_id(), control()).await,
        Err("hello_required")
    ));
    a.connect(&b.device_id()).await.unwrap();
    let b_id = b.device_id();
    let task = a.clone();
    let exchange = tokio::spawn(async move { task.exchange(&b_id, control()).await });
    let (request_id, old_connection, _) = request(&mut be).await;
    b.set_peers(vec![]).unwrap();
    assert_eq!(b.reply(&request_id, control()), Err("unknown_request"));
    assert!(exchange.await.unwrap().is_err());
    assert!(matches!(
        a.exchange(&b.device_id(), control()).await,
        Err("hello_required")
    ));
    assert!(b.exchange(&a.device_id(), control()).await.is_err());
    b.set_peers(vec![grant(&a)]).unwrap();
    // The revoked connection is never selected as an authorized cached session.
    let connection = b.connect(&a.device_id()).await.unwrap();
    assert_ne!(connection, old_connection);
    a.shutdown().await;
    b.shutdown().await;
}

#[tokio::test]
async fn disconnect_cancels_pending_and_reconnects_without_changing_grant() {
    let (a, mut ae, b, mut be) = pair().await;
    a.connect(&b.device_id()).await.unwrap();
    let b_id = b.device_id();
    let task = a.clone();
    let exchange = tokio::spawn(async move { task.exchange(&b_id, control()).await });
    let (pending_id, old_connection, _) = request(&mut be).await;
    let before = b.state.lock().unwrap().grants.clone();
    b.disconnect(&a.device_id()).unwrap();
    assert!(b.state.lock().unwrap().grants == before);
    assert_eq!(b.reply(&pending_id, control()), Err("unknown_request"));
    assert!(exchange.await.unwrap().is_err());
    assert!(matches!(
        b.exchange(&a.device_id(), control()).await,
        Err("hello_required")
    ));
    let connection = b.connect(&a.device_id()).await.unwrap();
    assert_ne!(connection, old_connection);
    let a_id = a.device_id();
    let task = b.clone();
    let exchange = tokio::spawn(async move { task.exchange(&a_id, control()).await });
    let (id, _, _) = request(&mut ae).await;
    a.reply(&id, Packet::default()).unwrap();
    let result = exchange.await.unwrap().unwrap();
    assert_eq!(result.connection_id, connection);
    drop(result);
    a.shutdown().await;
    b.shutdown().await;
}

#[tokio::test]
async fn unknown_public_key_and_legacy_alpn_never_deliver_business() {
    let (a, _ae, b, mut be) = pair().await;
    let (stranger, _se) = Transport::start(SecretKey::generate().to_bytes(), 0, vec![])
        .await
        .unwrap();
    // Even an authenticated iroh public key is insufficient without its grant.
    if let Ok(connection) = stranger.endpoint.connect(loopback(&b), ALPN).await {
        let _ = tokio::time::timeout(Duration::from_secs(5), connection.closed())
            .await
            .unwrap();
    }
    assert!(tokio::time::timeout(Duration::from_millis(100), be.recv())
        .await
        .is_err());
    assert!(a
        .endpoint
        .connect(loopback(&b), b"nautilus-sync/1")
        .await
        .is_err());
    assert!(tokio::time::timeout(Duration::from_millis(100), be.recv())
        .await
        .is_err());
    stranger.shutdown().await;
    a.shutdown().await;
    b.shutdown().await;
}

#[tokio::test]
async fn malformed_oversize_old_version_and_truncated_raw_are_bounded() {
    let (a, _ae, b, mut be) = pair().await;
    let live = a.connection(&b.device_id()).await.unwrap();
    // Receive the connection event before checking malformed requests.
    assert!(matches!(be.recv().await, Some(Event::Connected { .. })));
    let mut cases = vec![
        (256u32 * 1024 + 1).to_be_bytes().to_vec(),
        0u32.to_be_bytes().to_vec(),
    ];
    for body in [
        br#"{"major":2,"minor":0,"frame":{"type":"idle"}}"#.as_slice(),
        br#"{"major":3,"minor":0,"frame":{"type":"idle"},"unexpected":true}"#.as_slice(),
        br#"{"major":3,"major":3,"minor":0,"frame":{"type":"idle"}}"#.as_slice(),
    ] {
        let mut encoded = (body.len() as u32).to_be_bytes().to_vec();
        encoded.extend_from_slice(body);
        cases.push(encoded);
    }
    let mut truncated = wire::encode(&blob().frames[0], &Limits::default()).unwrap();
    truncated.extend_from_slice(&[37; 5]);
    cases.push(truncated);
    for bad in cases {
        let (mut send, mut recv) = live.connection.open_bi().await.unwrap();
        send.write_all(&bad).await.unwrap();
        send.finish().unwrap();
        let mut prefix = [0u8; 4];
        assert!(
            tokio::time::timeout(Duration::from_secs(3), recv.read_exact(&mut prefix))
                .await
                .unwrap()
                .is_err()
        );
        assert!(tokio::time::timeout(Duration::from_millis(30), be.recv())
            .await
            .is_err());
    }
    // A healthy exchange still works on the bounded connection afterwards.
    let task = a.clone();
    let b_id = b.device_id();
    let good = tokio::spawn(async move { task.exchange(&b_id, control()).await });
    let (id, _, received) = request(&mut be).await;
    b.reply(&id, received).unwrap();
    assert!(good.await.unwrap().is_ok());
    a.shutdown().await;
    b.shutdown().await;
}

#[tokio::test]
async fn total_window_and_attachment_concurrency_are_bounded() {
    let (a, _ae) = Transport::start(SecretKey::generate().to_bytes(), 0, vec![])
        .await
        .unwrap();
    let p1 = a.reserve().unwrap();
    let p2 = a.reserve().unwrap();
    let p3 = a.reserve().unwrap();
    assert_eq!(a.reserve().err(), Some("busy"));
    assert!(3 * STREAM_RESERVATION < IPC_MAX);
    let a1 = a.attach().unwrap();
    let a2 = a.attach().unwrap();
    assert_eq!(a.attach().err(), Some("busy"));
    drop((p1, p2, p3, a1, a2));
    assert!(a.reserve().is_ok());
    a.shutdown().await;
}
