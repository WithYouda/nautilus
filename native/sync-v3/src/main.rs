//! Child-only sidecar. No paths are accepted from network peers, and the only
//! local path is the parent process's authenticated Unix IPC socket.
#[cfg(unix)]
mod unix {
    use base64::{engine::general_purpose::STANDARD, Engine};
    use nautilus_sync_protocol::{canonical, wire::Frame};
    use nautilus_sync_v3::{Event, Grant, Packet, Result, Transport, CHUNK_MAX, IPC_MAX};
    use nautilus_sync_v3::pairing;
    use iroh::EndpointAddr;
    use serde::Deserialize;
    use serde_json::{json, Value};
    use std::{path::PathBuf, sync::Arc, time::Duration};
    use tokio::{
        io::{AsyncReadExt, AsyncWriteExt},
        net::{
            unix::{OwnedReadHalf, OwnedWriteHalf},
            UnixStream,
        },
        sync::{mpsc, Mutex, Semaphore},
        task::JoinSet,
    };

    #[derive(Deserialize)]
    #[serde(tag = "op", rename_all = "snake_case", deny_unknown_fields)]
    enum Command {
        Configure {
            id: String,
            secret: [u8; 32],
            port: u16,
            peers: Vec<Grant>,
        },
        Peers {
            id: String,
            peers: Vec<Grant>,
        },
        PairListen { id: String, enabled: bool },
        PairExchange { id: String, address: EndpointAddr, request: pairing::Request },
        PairReply { request_id: String, reply: pairing::Reply },
        Connect {
            id: String,
            peer_id: String,
        },
        Disconnect {
            id: String,
            peer_id: String,
        },
        Exchange {
            id: String,
            peer_id: String,
            frames: Vec<Frame>,
            raw: Option<String>,
        },
        Reply {
            request_id: String,
            frames: Vec<Frame>,
            raw: Option<String>,
        },
    }
    fn valid_id(id: &str) -> bool {
        !id.is_empty() && id.len() <= 256
    }
    fn packet(frames: Vec<Frame>, raw: Option<String>) -> Result<Packet> {
        let raw = match raw {
            None => None,
            Some(text) => {
                if text.len() > CHUNK_MAX.div_ceil(3) * 4 {
                    return Err("limit");
                }
                Some(STANDARD.decode(text).map_err(|_| "invalid_raw")?)
            }
        };
        let packet = Packet { frames, raw };
        packet.validate()?;
        Ok(packet)
    }
    async fn read(reader: &mut OwnedReadHalf) -> Result<Command> {
        let mut prefix = [0u8; 4];
        reader
            .read_exact(&mut prefix)
            .await
            .map_err(|_| "ipc_closed")?;
        let length = u32::from_be_bytes(prefix) as usize;
        if length == 0 || length > IPC_MAX {
            return Err("ipc_limit");
        }
        let mut body = vec![0u8; length];
        tokio::time::timeout(Duration::from_secs(15), reader.read_exact(&mut body))
            .await
            .map_err(|_| "timeout")?
            .map_err(|_| "ipc_closed")?;
        let value = canonical::parse(&body).map_err(|_| "invalid_ipc")?;
        serde_json::from_value(value).map_err(|_| "invalid_ipc")
    }
    async fn write(writer: &Arc<Mutex<OwnedWriteHalf>>, value: Value) -> Result<()> {
        let bytes = serde_json::to_vec(&value).map_err(|_| "invalid_ipc")?;
        if bytes.len() > IPC_MAX {
            return Err("ipc_limit");
        }
        let mut writer = writer.lock().await;
        tokio::time::timeout(Duration::from_secs(15), async {
            writer
                .write_all(&(bytes.len() as u32).to_be_bytes())
                .await
                .map_err(|_| "ipc_closed")?;
            writer.write_all(&bytes).await.map_err(|_| "ipc_closed")
        })
        .await
        .map_err(|_| "timeout")?
    }
    fn failure(id: Option<&str>, code: &'static str) -> Value {
        json!({"id":id,"ok":false,"error":code})
    }
    fn raw(bytes: &Option<Vec<u8>>) -> Option<String> {
        bytes.as_ref().map(|b| STANDARD.encode(b))
    }

    pub async fn run() -> Result<()> {
        let mut args = std::env::args_os().skip(1);
        let mut path: Option<PathBuf> = None;
        let mut host_pid: Option<u32> = None;
        while let Some(flag) = args.next() {
            if flag == "--ipc" && path.is_none() {
                path = args.next().map(PathBuf::from);
            } else if flag == "--host-pid" && host_pid.is_none() {
                host_pid = args
                    .next()
                    .and_then(|s| s.to_str().and_then(|s| s.parse().ok()));
            } else {
                return Err("arguments");
            }
        }
        let host_pid = host_pid.filter(|p| *p > 1).ok_or("arguments")?;
        // SO_PEERCRED gives the actual socket process identity. Parent identity
        // is checked separately so a same-UID unrelated server is insufficient.
        if unsafe { libc::getppid() } as u32 != host_pid {
            return Err("ipc_peer");
        }
        let stream = UnixStream::connect(path.ok_or("arguments")?)
            .await
            .map_err(|_| "ipc_closed")?;
        let credentials = stream.peer_cred().map_err(|_| "ipc_peer")?;
        if credentials.uid() != unsafe { libc::getuid() }
            || credentials.pid().map(|p| p as u32) != Some(host_pid)
            || unsafe { libc::getppid() } as u32 != host_pid
        {
            return Err("ipc_peer");
        }
        let (mut reader, writer) = stream.into_split();
        let writer = Arc::new(Mutex::new(writer));
        let first = read(&mut reader).await?;
        let Command::Configure {
            id,
            secret,
            port,
            peers,
        } = first
        else {
            write(&writer, failure(None, "configure_required")).await?;
            return Err("configure_required");
        };
        if !valid_id(&id) {
            return Err("invalid_ipc");
        }
        let (transport, mut events) = match Transport::start(secret, port, peers).await {
            Ok(transport) => transport,
            Err(code) => {
                write(&writer, failure(Some(&id), code)).await?;
                return Err(code);
            }
        };
        if let Err(code) = write(&writer, json!({"id":id,"ok":true,"result":{"device_id":transport.device_id(),"address":transport.address()}})).await {
            transport.shutdown().await; return Err(code);
        }
        let (fatal, mut fatal_rx) = mpsc::channel::<()>(1);
        let event_writer = writer.clone();
        let event_fatal = fatal.clone();
        let event_task = tokio::spawn(async move {
            while let Some(event) = events.recv().await {
                let value = match &event {
                    Event::PairRequest { request_id, peer_id, request } =>
                        json!({"event":"pair_request","request_id":request_id,"peer_id":peer_id,"request":request}),
                    Event::Connected {
                        peer_id,
                        connection_id,
                    } => {
                        json!({"event":"connected","peer_id":peer_id,"connection_id":connection_id})
                    }
                    Event::Closed {
                        peer_id,
                        connection_id,
                    } => json!({"event":"closed","peer_id":peer_id,"connection_id":connection_id}),
                    Event::Request {
                        request_id,
                        peer_id,
                        connection_id,
                        frames,
                        raw: bytes,
                    } => {
                        json!({"event":"request","request_id":request_id,"peer_id":peer_id,"connection_id":connection_id,"frames":frames,"raw":raw(bytes)})
                    }
                };
                if write(&event_writer, value).await.is_err() {
                    let _ = event_fatal.try_send(());
                    break;
                }
            }
        });
        let operations = Arc::new(Semaphore::new(8));
        let mut tasks = JoinSet::new();
        loop {
            let command = tokio::select! {
                _ = fatal_rx.recv() => break,
                result = read(&mut reader) => match result {
                    Ok(command) => command,
                    Err(code) => { if code != "ipc_closed" { let _ = write(&writer, failure(None, code)).await; } break; }
                },
            };
            while tasks.try_join_next().is_some() {}
            let (id, peer) = match &command {
                Command::Configure { id, .. } | Command::Peers { id, .. }
                | Command::PairListen { id, .. } | Command::PairExchange { id, .. } => (id.as_str(), None),
                Command::Connect { id, peer_id }
                | Command::Disconnect { id, peer_id }
                | Command::Exchange { id, peer_id, .. } => (id.as_str(), Some(peer_id.as_str())),
                Command::Reply { request_id, .. } | Command::PairReply { request_id, .. } => (request_id.as_str(), None),
            };
            if !valid_id(id) || peer.is_some_and(|p| !valid_id(p)) {
                let _ = write(&writer, failure(None, "invalid_ipc")).await;
                continue;
            }
            let operation_id = id.to_owned();
            // Grant changes and replies are processed immediately, independent
            // of outgoing network operations and their response timeouts.
            match command {
                Command::PairListen { id, enabled } => {
                    let value = match transport.pairing_listen(enabled) {
                        Ok(()) => json!({"id":id,"ok":true,"result":{}}),
                        Err(code) => failure(Some(&id), code),
                    };
                    if write(&writer, value).await.is_err() { break; }
                }
                Command::PairReply { request_id, reply } => {
                    if let Err(code) = transport.pairing_reply(&request_id, reply) {
                        if write(&writer, json!({"event":"pair_reply_error","request_id":request_id,"error":code})).await.is_err() { break; }
                    }
                }
                Command::Disconnect { id, peer_id } => {
                    let value = match transport.disconnect(&peer_id) {
                        Ok(()) => json!({"id":id,"ok":true,"result":{}}),
                        Err(code) => failure(Some(&id), code),
                    };
                    if write(&writer, value).await.is_err() {
                        break;
                    }
                }
                Command::Peers { id, peers } => {
                    let value = match transport.set_peers(peers) {
                        Ok(()) => json!({"id":id,"ok":true,"result":{}}),
                        Err(code) => failure(Some(&id), code),
                    };
                    if write(&writer, value).await.is_err() {
                        break;
                    }
                }
                Command::Reply {
                    request_id,
                    frames,
                    raw,
                } => {
                    if let Err(code) =
                        packet(frames, raw).and_then(|packet| transport.reply(&request_id, packet))
                    {
                        if write(
                            &writer,
                            json!({"event":"reply_error","request_id":request_id,"error":code}),
                        )
                        .await
                        .is_err()
                        {
                            break;
                        }
                    }
                }
                Command::Configure { id, .. } => {
                    if write(&writer, failure(Some(&id), "already_configured"))
                        .await
                        .is_err()
                    {
                        break;
                    }
                }
                command => {
                    let Ok(permit) = operations.clone().try_acquire_owned() else {
                        let _ = write(&writer, failure(Some(&operation_id), "busy")).await;
                        continue;
                    };
                    let task = transport.clone();
                    let writer = writer.clone();
                    let fatal = fatal.clone();
                    tasks.spawn(async move {
                        let _operation = permit;
                        let result = match command {
                            Command::PairExchange { id, address, request } => {
                                let value = match task.pairing_exchange(address, request).await {
                                    Ok(reply) => json!({"id":id,"ok":true,"result":reply}),
                                    Err(code) => failure(Some(&id), code),
                                };
                                write(&writer, value).await
                            },
                            Command::Connect { id, peer_id } => {
                                let value = match task.connect(&peer_id).await { Ok(connection_id) => json!({"id":id,"ok":true,"result":{"connection_id":connection_id,"address":task.address()}}), Err(code) => failure(Some(&id), code) };
                                write(&writer, value).await
                            },
                            Command::Exchange { id, peer_id, frames, raw: bytes } => {
                                match packet(frames, bytes) {
                                    Err(code) => write(&writer, failure(Some(&id), code)).await,
                                    Ok(packet) => match task.exchange(&peer_id, packet).await {
                                        Err(code) => write(&writer, failure(Some(&id), code)).await,
                                        Ok(reply) => {
                                            let value = json!({"id":id,"ok":true,"result":{"connection_id":reply.connection_id,"frames":reply.packet.frames,"raw":raw(&reply.packet.raw)}});
                                            // Hold the exchange receive reservation through IPC delivery.
                                            let result = write(&writer, value).await;
                                            drop(reply);
                                            result
                                        },
                                    },
                                }
                            },
                            _ => unreachable!(),
                        };
                        if result.is_err() { let _ = fatal.try_send(()); }
                    });
                }
            }
        }
        tasks.abort_all();
        event_task.abort();
        transport.shutdown().await;
        Ok(())
    }

    #[cfg(test)]
    mod tests {
        use super::*;

        #[test]
        fn ipc_rejects_unknown_fields_missing_confirmation_and_bad_raw() {
            assert!(matches!(
                serde_json::from_str::<Command>(
                    r#"{"op":"disconnect","id":"cancel","peer_id":"peer"}"#
                ),
                Ok(Command::Disconnect { .. })
            ));
            assert!(serde_json::from_str::<Command>(
                r#"{"op":"disconnect","id":"cancel","peer_id":"peer","revoke":true}"#
            )
            .is_err());
            assert!(serde_json::from_str::<Command>(
                r#"{"op":"connect","id":"x","peer_id":"p","sql":"select 1"}"#
            )
            .is_err());
            assert!(serde_json::from_str::<Grant>(r#"{"id":"p","address":{},"pairing_id":"p","workspace_id":"w","local_confirmed":true}"#).is_err());
            assert!(packet(vec![], Some("!!!!".into())).is_err());
            assert!(packet(vec![], Some("A".repeat(CHUNK_MAX.div_ceil(3) * 4 + 1))).is_err());
            assert!(canonical::parse(br#"{"op":"peers","id":"x","id":"y","peers":[]}"#).is_err());
        }

        #[tokio::test]
        async fn ipc_rejects_oversize_prefix_before_body_and_truncation() {
            for prefix in [(IPC_MAX as u32 + 1), 0] {
                let (a, mut b) = UnixStream::pair().unwrap();
                let (mut reader, _) = a.into_split();
                b.write_all(&prefix.to_be_bytes()).await.unwrap();
                assert!(matches!(read(&mut reader).await, Err("ipc_limit")));
            }
            let (a, mut b) = UnixStream::pair().unwrap();
            let (mut reader, _) = a.into_split();
            b.write_all(&100u32.to_be_bytes()).await.unwrap();
            b.write_all(b"{").await.unwrap();
            drop(b);
            assert!(matches!(read(&mut reader).await, Err("ipc_closed")));
        }
    }
}

#[tokio::main]
async fn main() {
    #[cfg(unix)]
    if unix::run().await.is_err() {
        std::process::exit(1);
    }
    #[cfg(not(unix))]
    std::process::exit(1);
}
