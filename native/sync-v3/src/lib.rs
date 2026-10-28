//! Bounded LAN transport only. The host owns authorization persistence, Hello,
//! purge ordering and domain semantics; this crate has no business store.
use iroh::{endpoint::Connection, Endpoint, EndpointAddr, SecretKey};
use nautilus_sync_protocol::{
    canonical,
    wire::{self, Frame, Limits},
};
use serde::{Deserialize, Serialize};
use std::{
    collections::{BTreeMap, HashMap},
    io::Cursor,
    sync::{Arc, Mutex},
    time::Duration,
};
use tokio::sync::{mpsc, oneshot, OwnedSemaphorePermit, Semaphore};

pub mod pairing;

pub const ALPN: &[u8] = b"nautilus-sync/3";
pub const IPC_MAX: usize = 8 * 1024 * 1024;
pub const MAX_FRAMES: usize = 128;
pub const JSON_MAX: usize = 2 * 1024 * 1024;
pub const CHUNK_MAX: usize = 256 * 1024;
// A reservation covers either the request or its response. Requests are moved
// to the host (or dropped after write) before response bytes are collected.
const STREAM_RESERVATION: usize = JSON_MAX + CHUNK_MAX;
const DEADLINE: Duration = Duration::from_secs(15);
pub type Result<T> = std::result::Result<T, &'static str>;

#[derive(Clone, Deserialize, Serialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct Grant {
    pub id: String,
    pub address: EndpointAddr,
    pub pairing_id: String,
    pub workspace_id: String,
    pub local_confirmed: bool,
    pub remote_confirmed: bool,
}

#[derive(Clone, Default, Debug, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Packet {
    pub frames: Vec<Frame>,
    pub raw: Option<Vec<u8>>,
}
impl Packet {
    pub fn validate(&self) -> Result<()> {
        if self.frames.len() > MAX_FRAMES {
            return Err("limit");
        }
        let mut total = 0usize;
        let mut chunk = None;
        for frame in &self.frames {
            if matches!(frame, Frame::Idle) {
                return Err("invalid_frame");
            }
            let encoded = wire::encode(frame, &Limits::default()).map_err(|_| "invalid_frame")?;
            total = total.checked_add(encoded.len()).ok_or("limit")?;
            if total > JSON_MAX {
                return Err("limit");
            }
            if let Frame::BlobChunk {
                byte_length,
                chunk_sha256,
                ..
            } = frame
            {
                if chunk.is_some() {
                    return Err("invalid_raw");
                }
                chunk = Some((*byte_length as usize, chunk_sha256));
            }
        }
        match (chunk, &self.raw) {
            (None, None) => Ok(()),
            (Some((length, hash)), Some(bytes))
                if self.frames.len() == 1
                    && bytes.len() == length
                    && length <= CHUNK_MAX
                    && canonical::sha256(bytes) == *hash =>
            {
                Ok(())
            }
            _ => Err("invalid_raw"),
        }
    }
    fn attachment(&self) -> bool {
        self.raw.is_some()
    }
}

#[derive(Serialize)]
#[serde(tag = "event", rename_all = "snake_case")]
pub enum Event {
    PairRequest {
        request_id: String,
        peer_id: String,
        request: pairing::Request,
    },
    Connected {
        peer_id: String,
        connection_id: String,
    },
    Closed {
        peer_id: String,
        connection_id: String,
    },
    Request {
        request_id: String,
        peer_id: String,
        connection_id: String,
        frames: Vec<Frame>,
        raw: Option<Vec<u8>>,
    },
}

#[derive(Clone)]
struct Live {
    id: String,
    peer: String,
    grant: Grant,
    connection: Connection,
}
struct Pending {
    live: Live,
    sender: oneshot::Sender<Packet>,
}
struct PendingGuard<'a> {
    state: &'a Mutex<State>,
    id: String,
}
impl Drop for PendingGuard<'_> {
    fn drop(&mut self) {
        if let Ok(mut state) = self.state.lock() {
            state.pending.remove(&self.id);
        }
    }
}
#[derive(Default)]
struct State {
    grants: BTreeMap<String, Grant>,
    live: HashMap<String, Live>,
    cache: HashMap<String, String>,
    pending: HashMap<String, Pending>,
    pair_until: Option<std::time::Instant>,
    pair_pending: HashMap<String, oneshot::Sender<pairing::Reply>>,
    stopped: bool,
}

pub struct Transport {
    endpoint: Endpoint,
    state: Mutex<State>,
    events: mpsc::Sender<Event>,
    connecting: tokio::sync::Mutex<()>,
    window: Arc<Semaphore>,
    attachments: Arc<Semaphore>,
}
/// Keeps the receive window reserved until the host consumes the result.
pub struct ExchangeResult {
    pub connection_id: String,
    pub packet: Packet,
    _window: OwnedSemaphorePermit,
}
impl Transport {
    pub async fn start(
        secret: [u8; 32],
        port: u16,
        peers: Vec<Grant>,
    ) -> Result<(Arc<Self>, mpsc::Receiver<Event>)> {
        let grants = validate_grants(peers)?;
        let endpoint = iroh::endpoint::Builder::empty()
            .preset(iroh::endpoint::presets::Minimal)
            .relay_mode(iroh::RelayMode::Disabled)
            .secret_key(SecretKey::from_bytes(&secret))
            .alpns(vec![ALPN.to_vec(), pairing::ALPN.to_vec()])
            .portmapper_config(iroh::endpoint::PortmapperConfig::Disabled)
            .net_report_config(iroh::endpoint::NetReportConfig::minimal())
            .address_lookup(
                iroh_mdns_address_lookup::MdnsAddressLookup::builder().addr_filter(
                    iroh::address_lookup::AddrFilter::new(|addrs| {
                        std::borrow::Cow::Owned(
                            addrs.iter().filter(|a| is_lan(a)).cloned().collect(),
                        )
                    }),
                ),
            )
            .bind_addr(std::net::SocketAddr::from(([0, 0, 0, 0], port)))
            .map_err(|_| "bind")?
            .bind()
            .await
            .map_err(|_| "bind")?;
        let (events, receiver) = mpsc::channel(16);
        let transport = Arc::new(Self {
            endpoint,
            state: Mutex::new(State {
                grants,
                ..State::default()
            }),
            events,
            connecting: tokio::sync::Mutex::new(()),
            window: Arc::new(Semaphore::new(IPC_MAX)),
            attachments: Arc::new(Semaphore::new(2)),
        });
        let task = transport.clone();
        tokio::spawn(async move {
            while let Some(incoming) = task.endpoint.accept().await {
                // Bound handshakes as well as streams; no unbounded task fan-out.
                let Ok(permit) = task.reserve() else {
                    incoming.refuse();
                    continue;
                };
                let task = task.clone();
                tokio::spawn(async move {
                    let accepted = tokio::time::timeout(DEADLINE, incoming).await;
                    drop(permit);
                    if let Ok(Ok(connection)) = accepted {
                        if connection.alpn() == pairing::ALPN {
                            task.serve_pair(connection).await;
                        } else if let Ok(live) = task.register(connection) {
                            task.serve(live).await;
                        }
                    }
                });
            }
        });
        Ok((transport, receiver))
    }
    pub fn device_id(&self) -> String {
        self.endpoint.id().to_string()
    }
    pub fn address(&self) -> EndpointAddr {
        let mut address = self.endpoint.addr();
        address.addrs.retain(is_lan);
        address
    }
    pub fn set_peers(&self, peers: Vec<Grant>) -> Result<()> {
        let grants = validate_grants(peers)?;
        let mut state = self.state.lock().map_err(|_| "state")?;
        for live in state.live.values() {
            if !grants
                .get(&live.peer)
                .is_some_and(|g| same_authority(g, &live.grant))
            {
                live.connection.close(0u32.into(), b"revoked");
            }
        }
        state.pending.retain(|_, p| {
            grants
                .get(&p.live.peer)
                .is_some_and(|g| same_authority(g, &p.live.grant))
        });
        state.grants = grants;
        Ok(())
    }
    /// Cancel this peer's current transport sessions without revoking its grant.
    pub fn disconnect(&self, peer: &str) -> Result<()> {
        let mut state = self.state.lock().map_err(|_| "state")?;
        for live in state.live.values().filter(|live| live.peer == peer) {
            live.connection.close(0u32.into(), b"cancelled");
        }
        state.live.retain(|_, live| live.peer != peer);
        state.cache.remove(peer);
        state.pending.retain(|_, pending| pending.live.peer != peer);
        Ok(())
    }
    fn authorized(&self, live: &Live) -> Result<()> {
        let state = self.state.lock().map_err(|_| "state")?;
        check_authority(&state, live)
    }
    fn reserve(&self) -> Result<OwnedSemaphorePermit> {
        self.window
            .clone()
            .try_acquire_many_owned(STREAM_RESERVATION as u32)
            .map_err(|_| "busy")
    }
    fn attach(&self) -> Result<OwnedSemaphorePermit> {
        self.attachments
            .clone()
            .try_acquire_owned()
            .map_err(|_| "busy")
    }
    fn register(self: &Arc<Self>, connection: Connection) -> Result<Live> {
        let peer = connection.remote_id().to_string();
        let mut state = self.state.lock().map_err(|_| "state")?;
        let Some(grant) = state.grants.get(&peer).cloned().filter(|_| !state.stopped) else {
            connection.close(0u32.into(), b"unauthorized");
            return Err("unauthorized");
        };
        // At most two connections per peer and a small global cap. Duplicate
        // simultaneous dials remain separately identified to the host.
        if state.live.len() >= 32 || state.live.values().filter(|c| c.peer == peer).count() >= 2 {
            connection.close(0u32.into(), b"busy");
            return Err("busy");
        }
        let live = Live {
            id: uuid::Uuid::new_v4().to_string(),
            peer,
            grant,
            connection,
        };
        // Reserve notification space before accepting a connection, so no host
        // session can exist without its connection identity.
        self.events
            .try_send(Event::Connected {
                peer_id: live.peer.clone(),
                connection_id: live.id.clone(),
            })
            .map_err(|_| {
                live.connection.close(0u32.into(), b"busy");
                "busy"
            })?;
        let cached_is_live = state
            .cache
            .get(&live.peer)
            .and_then(|id| state.live.get(id))
            .is_some_and(|cached| {
                cached.connection.close_reason().is_none()
                    && same_authority(&cached.grant, &live.grant)
            });
        if !cached_is_live {
            state.cache.insert(live.peer.clone(), live.id.clone());
        }
        state.live.insert(live.id.clone(), live.clone());
        drop(state);
        let task = self.clone();
        let watched = live.clone();
        tokio::spawn(async move {
            watched.connection.closed().await;
            if let Ok(mut state) = task.state.lock() {
                state.live.remove(&watched.id);
                if state.cache.get(&watched.peer) == Some(&watched.id) {
                    state.cache.remove(&watched.peer);
                }
                state.pending.retain(|_, p| p.live.id != watched.id);
            }
            let _ = task
                .events
                .send(Event::Closed {
                    peer_id: watched.peer,
                    connection_id: watched.id,
                })
                .await;
        });
        Ok(live)
    }
    async fn connection(self: &Arc<Self>, peer: &str) -> Result<Live> {
        let _connecting = self.connecting.lock().await;
        let grant = {
            let state = self.state.lock().map_err(|_| "state")?;
            if state.stopped {
                return Err("closed");
            }
            let grant = state.grants.get(peer).cloned().ok_or("unauthorized")?;
            if let Some(live) = state.cache.get(peer).and_then(|id| state.live.get(id)) {
                if live.connection.close_reason().is_none() && same_authority(&live.grant, &grant) {
                    return Ok(live.clone());
                }
            }
            grant
        };
        let connection =
            tokio::time::timeout(DEADLINE, self.endpoint.connect(grant.address.clone(), ALPN))
                .await
                .map_err(|_| "timeout")?
                .map_err(|_| "connect")?;
        if connection.remote_id().to_string() != peer {
            connection.close(0u32.into(), b"unauthorized");
            return Err("unauthorized");
        }
        // Recheck the original grant after the asynchronous handshake.
        {
            let state = self.state.lock().map_err(|_| "state")?;
            if !state
                .grants
                .get(peer)
                .is_some_and(|g| same_authority(g, &grant))
            {
                connection.close(0u32.into(), b"revoked");
                return Err("unauthorized");
            }
        }
        let live = self.register(connection)?;
        let task = self.clone();
        let served = live.clone();
        tokio::spawn(async move {
            task.serve(served).await;
        });
        Ok(live)
    }
    pub async fn connect(self: &Arc<Self>, peer: &str) -> Result<String> {
        Ok(self.connection(peer).await?.id)
    }
    fn cached_connection(&self, peer: &str) -> Result<Live> {
        let state = self.state.lock().map_err(|_| "state")?;
        if state.stopped {
            return Err("closed");
        }
        let grant = state.grants.get(peer).ok_or("unauthorized")?;
        let live = state
            .cache
            .get(peer)
            .and_then(|id| state.live.get(id))
            .ok_or("hello_required")?;
        if live.connection.close_reason().is_some() || !same_authority(&live.grant, grant) {
            return Err("hello_required");
        }
        Ok(live.clone())
    }
    pub async fn exchange(self: &Arc<Self>, peer: &str, packet: Packet) -> Result<ExchangeResult> {
        packet.validate()?;
        let window = self.reserve()?;
        let _attachment = if packet.attachment() {
            Some(self.attach()?)
        } else {
            None
        };
        // Reconnection must return to the host's Hello gate. Never silently
        // place business frames on a newly dialed connection after a disconnect.
        let live = if matches!(packet.frames.first(), Some(Frame::Hello(_))) {
            self.connection(peer).await?
        } else {
            self.cached_connection(peer)?
        };
        let result = tokio::time::timeout(DEADLINE, async {
            self.authorized(&live)?;
            let (mut send, mut recv) = live.connection.open_bi().await.map_err(|_| "closed")?;
            self.write_packet(&live, &mut send, &packet).await?;
            send.finish().map_err(|_| "closed")?;
            drop(packet);
            let reply = self
                .read_packet(&live, &mut recv, _attachment.is_some())
                .await?;
            self.authorized(&live)?;
            Ok(ExchangeResult {
                connection_id: live.id.clone(),
                packet: reply,
                _window: window,
            })
        })
        .await
        .map_err(|_| "timeout")?;
        result
    }
    pub fn reply(&self, request_id: &str, packet: Packet) -> Result<()> {
        packet.validate()?;
        let mut state = self.state.lock().map_err(|_| "state")?;
        let pending = state.pending.remove(request_id).ok_or("unknown_request")?;
        check_authority(&state, &pending.live)?;
        pending.sender.send(packet).map_err(|_| "closed")
    }
    async fn serve(self: Arc<Self>, live: Live) {
        while let Ok((send, recv)) = live.connection.accept_bi().await {
            if self.authorized(&live).is_err() {
                break;
            }
            let Ok(window) = self.reserve() else {
                drop(send);
                drop(recv);
                continue;
            };
            let task = self.clone();
            let live = live.clone();
            tokio::spawn(async move {
                let _window = window;
                let _ = tokio::time::timeout(DEADLINE, task.handle(&live, send, recv)).await;
            });
        }
    }
    async fn handle(
        &self,
        live: &Live,
        mut send: iroh::endpoint::SendStream,
        mut recv: iroh::endpoint::RecvStream,
    ) -> Result<()> {
        let packet = self.read_packet(live, &mut recv, false).await?;
        let request_id = uuid::Uuid::new_v4().to_string();
        let (sender, receiver) = oneshot::channel();
        {
            let mut state = self.state.lock().map_err(|_| "state")?;
            check_authority(&state, live)?;
            state.pending.insert(
                request_id.clone(),
                Pending {
                    live: live.clone(),
                    sender,
                },
            );
            // Holding the authority lock makes revoke and host delivery ordered.
            if self
                .events
                .try_send(Event::Request {
                    request_id: request_id.clone(),
                    peer_id: live.peer.clone(),
                    connection_id: live.id.clone(),
                    frames: packet.frames,
                    raw: packet.raw,
                })
                .is_err()
            {
                state.pending.remove(&request_id);
                return Err("busy");
            }
        }
        let _pending = PendingGuard {
            state: &self.state,
            id: request_id.clone(),
        };
        let reply = tokio::time::timeout(DEADLINE / 2, receiver).await;
        if let Ok(mut state) = self.state.lock() {
            state.pending.remove(&request_id);
        }
        let reply = reply.map_err(|_| "timeout")?.map_err(|_| "closed")?;
        let _attachment = if reply.attachment() {
            Some(self.attach()?)
        } else {
            None
        };
        self.write_packet(live, &mut send, &reply).await?;
        send.finish().map_err(|_| "closed")?;
        Ok(())
    }
    async fn write_packet(
        &self,
        live: &Live,
        send: &mut iroh::endpoint::SendStream,
        packet: &Packet,
    ) -> Result<()> {
        packet.validate()?;
        for frame in &packet.frames {
            self.authorized(live)?;
            let bytes = wire::encode(frame, &Limits::default()).map_err(|_| "invalid_frame")?;
            send.write_all(&bytes).await.map_err(|_| "closed")?;
            if matches!(frame, Frame::BlobChunk { .. }) {
                self.authorized(live)?;
                send.write_all(packet.raw.as_deref().ok_or("invalid_raw")?)
                    .await
                    .map_err(|_| "closed")?;
            }
        }
        self.authorized(live)?;
        send.write_all(
            &wire::encode(&Frame::Idle, &Limits::default()).map_err(|_| "invalid_frame")?,
        )
        .await
        .map_err(|_| "closed")?;
        Ok(())
    }
    async fn read_packet(
        &self,
        live: &Live,
        recv: &mut iroh::endpoint::RecvStream,
        attachment_held: bool,
    ) -> Result<Packet> {
        let mut packet = Packet::default();
        let limits = Limits::default();
        let mut total = 0usize;
        let mut _attachment = None;
        loop {
            self.authorized(live)?;
            let mut prefix = [0u8; 4];
            recv.read_exact(&mut prefix).await.map_err(|_| "closed")?;
            let length = u32::from_be_bytes(prefix) as usize;
            // Prefix and aggregate bounds are checked before allocating body.
            if length == 0
                || length > limits.frame_bytes as usize
                || total + length + 4 > JSON_MAX + 64
            {
                return Err("limit");
            }
            let mut encoded = vec![0u8; length + 4];
            encoded[..4].copy_from_slice(&prefix);
            recv.read_exact(&mut encoded[4..])
                .await
                .map_err(|_| "closed")?;
            let frame = wire::read_frame(&mut Cursor::new(&encoded), &limits)
                .map_err(|_| "invalid_frame")?;
            self.authorized(live)?;
            if matches!(frame, Frame::Idle) {
                // A finished exchange may not hide extra trailing frames/raw.
                let mut trailing = [0u8; 1];
                if recv
                    .read(&mut trailing)
                    .await
                    .map_err(|_| "closed")?
                    .is_some()
                {
                    return Err("invalid_frame");
                }
                packet.validate()?;
                return Ok(packet);
            }
            total += encoded.len();
            if total > JSON_MAX || packet.frames.len() == MAX_FRAMES {
                return Err("limit");
            }
            if let Frame::BlobChunk { byte_length, .. } = &frame {
                if packet.raw.is_some() {
                    return Err("invalid_raw");
                }
                if !attachment_held {
                    _attachment = Some(self.attach()?);
                }
                let mut bytes = vec![0u8; *byte_length as usize];
                recv.read_exact(&mut bytes).await.map_err(|_| "closed")?;
                packet.raw = Some(bytes);
            }
            packet.frames.push(frame);
        }
    }
    pub async fn shutdown(&self) {
        if let Ok(mut state) = self.state.lock() {
            state.stopped = true;
            state.grants.clear();
            state.pending.clear();
            state.pair_pending.clear();
            state.pair_until = None;
            for live in state.live.values() {
                live.connection.close(0u32.into(), b"shutdown");
            }
        }
        self.endpoint.close().await;
    }
}
fn check_authority(state: &State, live: &Live) -> Result<()> {
    if !state.stopped
        && state
            .grants
            .get(&live.peer)
            .is_some_and(|g| same_authority(g, &live.grant))
        && live.connection.close_reason().is_none()
    {
        Ok(())
    } else {
        Err("unauthorized")
    }
}
fn same_authority(a: &Grant, b: &Grant) -> bool {
    a.id == b.id
        && a.pairing_id == b.pairing_id
        && a.workspace_id == b.workspace_id
        && a.local_confirmed
        && a.remote_confirmed
}
fn validate_grants(peers: Vec<Grant>) -> Result<BTreeMap<String, Grant>> {
    if peers.len() > 128 {
        return Err("limit");
    }
    let mut grants = BTreeMap::new();
    for grant in peers {
        if !grant.local_confirmed
            || !grant.remote_confirmed
            || grant.pairing_id.is_empty()
            || grant.workspace_id.is_empty()
            || grant.pairing_id.len() > 256
            || grant.workspace_id.len() > 256
            || grant.address.id.to_string() != grant.id
            || grant.address.addrs.len() > 16
            || grant.address.addrs.iter().any(|a| !is_lan(a))
        {
            return Err("unauthorized");
        }
        if grants.insert(grant.id.clone(), grant).is_some() {
            return Err("invalid_peer");
        }
    }
    Ok(grants)
}
fn is_lan(address: &iroh::TransportAddr) -> bool {
    match address {
        iroh::TransportAddr::Ip(a) => match a.ip() {
            std::net::IpAddr::V4(ip) => ip.is_private() || ip.is_loopback() || ip.is_link_local(),
            std::net::IpAddr::V6(ip) => {
                ip.is_loopback() || ip.is_unique_local() || ip.is_unicast_link_local()
            }
        },
        _ => false,
    }
}

#[cfg(test)]
mod tests;
