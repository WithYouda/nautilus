//! Pairing metadata only. The host validates invitations, collects both human
//! confirmations and persists authority. This channel can never add a grant.
use super::*;
use std::time::Instant;

pub const ALPN: &[u8] = b"nautilus-pair/3";
const MAX: usize = 64 * 1024;
const INVITATION_TIME: Duration = Duration::from_secs(600);

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(tag = "type", rename_all = "snake_case", deny_unknown_fields)]
pub enum Request {
    Hello {
        secret: String,
        name: String,
        address: EndpointAddr,
    },
    Confirm {
        pairing_id: String,
        workspace_id: String,
        owners: Vec<String>,
    },
    Reject {
        pairing_id: String,
    },
    Revoke {
        pairing_id: String,
    },
}

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(tag = "type", rename_all = "snake_case", deny_unknown_fields)]
pub enum Reply {
    Hello {
        name: String,
        address: EndpointAddr,
        pairing_id: String,
        workspace_id: String,
        owners: Vec<String>,
    },
    Confirm {
        pairing_id: String,
        workspace_id: String,
        owners: Vec<String>,
        confirmed: bool,
    },
    Ok,
    Error {
        code: String,
    },
}

fn id(value: &str) -> bool {
    !value.trim().is_empty() && value.len() <= 256
}
fn binding(workspace: &str, owners: &[String]) -> bool {
    id(workspace)
        && !owners.is_empty()
        && owners.iter().all(|s| id(s))
        && owners
            .iter()
            .collect::<std::collections::BTreeSet<_>>()
            .len()
            == owners.len()
}
fn address(value: &EndpointAddr) -> bool {
    value.addrs.len() <= 16 && value.addrs.iter().all(is_lan)
}
impl Request {
    fn validate(&self, peer: &str) -> Result<()> {
        let valid = match self {
            Self::Hello {
                secret,
                name,
                address: addr,
            } => {
                secret.len() == 64
                    && secret
                        .bytes()
                        .all(|b| b.is_ascii_hexdigit() && !b.is_ascii_uppercase())
                    && id(name)
                    && address(addr)
                    && addr.id.to_string() == peer
            }
            Self::Confirm {
                pairing_id,
                workspace_id,
                owners,
            } => id(pairing_id) && binding(workspace_id, owners),
            Self::Reject { pairing_id } | Self::Revoke { pairing_id } => id(pairing_id),
        };
        if valid {
            Ok(())
        } else {
            Err("invalid_pairing")
        }
    }
}
impl Reply {
    fn validate(&self) -> Result<()> {
        let valid = match self {
            Self::Hello {
                name,
                address: addr,
                pairing_id,
                workspace_id,
                owners,
            } => id(name) && address(addr) && id(pairing_id) && binding(workspace_id, owners),
            Self::Confirm {
                pairing_id,
                workspace_id,
                owners,
                ..
            } => id(pairing_id) && binding(workspace_id, owners),
            Self::Ok => true,
            Self::Error { code } => {
                id(code) && code.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_')
            }
        };
        if valid {
            Ok(())
        } else {
            Err("invalid_pairing")
        }
    }
}

fn encode<T: Serialize>(value: &T) -> Result<Vec<u8>> {
    let bytes = canonical::encode(&serde_json::to_value(value).map_err(|_| "invalid_pairing")?)
        .map_err(|_| "invalid_pairing")?;
    if bytes.is_empty() || bytes.len() > MAX {
        return Err("pairing_limit");
    }
    Ok(bytes)
}
async fn read<T: serde::de::DeserializeOwned>(recv: &mut iroh::endpoint::RecvStream) -> Result<T> {
    let mut prefix = [0u8; 4];
    recv.read_exact(&mut prefix)
        .await
        .map_err(|_| "pairing_closed")?;
    let length = u32::from_be_bytes(prefix) as usize;
    if length == 0 || length > MAX {
        return Err("pairing_limit");
    }
    let mut bytes = vec![0; length];
    recv.read_exact(&mut bytes)
        .await
        .map_err(|_| "pairing_closed")?;
    if !recv
        .read_to_end(0)
        .await
        .map_err(|_| "invalid_pairing")?
        .is_empty()
    {
        return Err("invalid_pairing");
    }
    serde_json::from_value(canonical::parse(&bytes).map_err(|_| "invalid_pairing")?)
        .map_err(|_| "invalid_pairing")
}
async fn write(send: &mut iroh::endpoint::SendStream, bytes: &[u8]) -> Result<()> {
    send.write_all(&(bytes.len() as u32).to_be_bytes())
        .await
        .map_err(|_| "pairing_closed")?;
    send.write_all(bytes).await.map_err(|_| "pairing_closed")?;
    send.finish().map_err(|_| "pairing_closed")
}

struct PendingPair<'a> {
    transport: &'a Transport,
    id: String,
}
impl Drop for PendingPair<'_> {
    fn drop(&mut self) {
        if let Ok(mut state) = self.transport.state.lock() {
            state.pair_pending.remove(&self.id);
        }
    }
}

impl Transport {
    /// An explicit local operation opens a ten-minute invitation window.
    /// Existing grants may still send revocation metadata outside the window.
    pub fn pairing_listen(&self, enabled: bool) -> Result<()> {
        let mut state = self.state.lock().map_err(|_| "state")?;
        if state.stopped {
            return Err("closed");
        }
        state.pair_until = enabled.then(|| Instant::now() + INVITATION_TIME);
        if !enabled {
            state.pair_pending.clear();
        }
        Ok(())
    }
    fn pairing_allowed(&self, peer: &str) -> bool {
        self.state.lock().is_ok_and(|state| {
            !state.stopped
                && (state.grants.contains_key(peer)
                    || state.pair_until.is_some_and(|until| until > Instant::now()))
        })
    }
    pub fn pairing_reply(&self, request_id: &str, reply: Reply) -> Result<()> {
        reply.validate()?;
        encode(&reply)?;
        self.state
            .lock()
            .map_err(|_| "state")?
            .pair_pending
            .remove(request_id)
            .ok_or("pairing_request_missing")?
            .send(reply)
            .map_err(|_| "pairing_closed")
    }
    pub async fn pairing_exchange(&self, remote: EndpointAddr, request: Request) -> Result<Reply> {
        if !address(&remote) || remote.id == self.endpoint.id() {
            return Err("invalid_pairing");
        }
        request.validate(&self.device_id())?;
        let bytes = encode(&request)?;
        let _permit = self.reserve()?;
        let connection =
            tokio::time::timeout(DEADLINE, self.endpoint.connect(remote.clone(), ALPN))
                .await
                .map_err(|_| "timeout")?
                .map_err(|_| "pairing_closed")?;
        let result = tokio::time::timeout(DEADLINE, async {
            let (mut send, mut recv) = connection.open_bi().await.map_err(|_| "pairing_closed")?;
            write(&mut send, &bytes).await?;
            let reply: Reply = read(&mut recv).await?;
            reply.validate()?;
            if matches!(&reply, Reply::Hello { address, .. } if address.id != remote.id) {
                return Err("invalid_pairing");
            }
            Ok(reply)
        })
        .await
        .map_err(|_| "timeout")
        .and_then(|value| value);
        connection.close(0u32.into(), b"pairing finished");
        result
    }
    pub(crate) async fn serve_pair(&self, connection: Connection) {
        let peer = connection.remote_id().to_string();
        if !self.pairing_allowed(&peer) {
            connection.close(0u32.into(), b"pairing disabled");
            return;
        }
        let Ok(_permit) = self.reserve() else {
            connection.close(0u32.into(), b"busy");
            return;
        };
        let _ = tokio::time::timeout(DEADLINE, async {
            let (mut send, mut recv) =
                connection.accept_bi().await.map_err(|_| "pairing_closed")?;
            let request: Request = read(&mut recv).await?;
            request.validate(&peer)?;
            let request_id = uuid::Uuid::new_v4().to_string();
            let (sender, response) = oneshot::channel();
            {
                let mut state = self.state.lock().map_err(|_| "state")?;
                if state.stopped
                    || !(state.grants.contains_key(&peer)
                        || state.pair_until.is_some_and(|until| until > Instant::now()))
                {
                    return Err("pairing_disabled");
                }
                state.pair_pending.insert(request_id.clone(), sender);
            }
            let _pending = PendingPair {
                transport: self,
                id: request_id.clone(),
            };
            self.events
                .try_send(Event::PairRequest {
                    request_id,
                    peer_id: peer,
                    request,
                })
                .map_err(|_| "busy")?;
            let reply = response.await.map_err(|_| "pairing_closed")?;
            write(&mut send, &encode(&reply)?).await?;
            let _ = send.stopped().await;
            Ok::<_, &'static str>(())
        })
        .await;
        connection.close(0u32.into(), b"pairing finished");
    }
}
