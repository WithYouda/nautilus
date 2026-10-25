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
