use crate::{
    canonical,
    merge::{RangeSet, SeqRange},
    model::*,
    Error, Result,
};
use serde::{Deserialize, Serialize};
use std::{
    collections::BTreeSet,
    io::{Read, Write},
};

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct Limits {
    pub frame_bytes: u32,
    pub batch_changes: u32,
    pub batch_bytes: u32,
    pub chunk_bytes: u32,
    pub attachment_streams: u32,
    pub window_bytes: u32,
}
impl Default for Limits {
    fn default() -> Self {
        Self {
            frame_bytes: 256 * 1024,
            batch_changes: 128,
            batch_bytes: 2 * 1024 * 1024,
            chunk_bytes: 256 * 1024,
            attachment_streams: 2,
            window_bytes: 8 * 1024 * 1024,
        }
    }
}
impl Limits {
    pub fn validate(&self) -> Result<()> {
        let maximum = Self::default();
        let values = [
            self.frame_bytes,
            self.batch_changes,
            self.batch_bytes,
            self.chunk_bytes,
            self.attachment_streams,
            self.window_bytes,
        ];
        let maxima = [
            maximum.frame_bytes,
            maximum.batch_changes,
            maximum.batch_bytes,
            maximum.chunk_bytes,
            maximum.attachment_streams,
            maximum.window_bytes,
        ];
        if values.iter().zip(maxima).any(|(&v, max)| v == 0 || v > max) {
            return Err(Error::Limit);
        }
        Ok(())
    }
    pub fn negotiate(&self, peer: &Self) -> Result<Self> {
        let limit = Self {
            frame_bytes: self.frame_bytes.min(peer.frame_bytes),
            batch_changes: self.batch_changes.min(peer.batch_changes),
            batch_bytes: self.batch_bytes.min(peer.batch_bytes),
            chunk_bytes: self.chunk_bytes.min(peer.chunk_bytes),
            attachment_streams: self.attachment_streams.min(peer.attachment_streams),
            window_bytes: self.window_bytes.min(peer.window_bytes),
        };
        if [
            limit.frame_bytes,
            limit.batch_changes,
            limit.batch_bytes,
            limit.chunk_bytes,
            limit.attachment_streams,
            limit.window_bytes,
        ]
        .contains(&0)
        {
            return Err(Error::Limit);
        }
        Ok(limit)
    }
}
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct Hello {
    pub workspace_id: String,
    pub device_id: String,
    pub pairing_id: String,
    pub min_major: u32,
    pub max_major: u32,
    pub minor: u32,
    pub registry_version: u32,
    pub registry_digest: String,
    pub capabilities: BTreeSet<String>,
    pub limits: Limits,
}
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct FrontierEntry {
    pub stream: StreamId,
    pub durable_received: u64,
    pub applied: u64,
    pub received_ranges: Vec<SeqRange>,
    pub applied_ranges: Vec<SeqRange>,
}
impl FrontierEntry {
    fn validate(&self) -> Result<()> {
        nonempty(&self.stream.actor_id)?;
        if self.applied > self.durable_received || self.durable_received > crate::MAX_SAFE_INTEGER {
            return Err(Error::Invalid("frontier"));
        }
        let ranges = |water: u64, sparse: &[SeqRange]| -> Result<RangeSet> {
            let mut set = RangeSet::default();
            if water != 0 {
                set.insert(SeqRange {
                    first: 1,
                    last: water,
                })?;
            }
            let mut previous = water;
            for r in sparse {
                r.validate()?;
                if r.first <= previous + 1 {
                    return Err(Error::Invalid("noncanonical frontier ranges"));
                }
                set.insert(*r)?;
                previous = r.last;
            }
            Ok(set)
        };
        let received = ranges(self.durable_received, &self.received_ranges)?;
        let applied = ranges(self.applied, &self.applied_ranges)?;
        if applied.ranges().iter().any(|r| !received.covers(*r)) {
            return Err(Error::Invalid("applied without receipt"));
        }
        Ok(())
    }
}
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct BlobManifest {
    pub sha256: String,
    pub byte_length: u64,
    pub chunk_bytes: u32,
    pub chunk_hashes: Vec<String>,
}
impl BlobManifest {
    pub fn validate(&self, limits: &Limits) -> Result<()> {
        if !canonical::hash_valid(&self.sha256)
            || self.byte_length > crate::MAX_SAFE_INTEGER
            || self.chunk_bytes == 0
            || self.chunk_bytes > limits.chunk_bytes
        {
            return Err(Error::Invalid("blob manifest"));
        }
        let count = self.byte_length.div_ceil(u64::from(self.chunk_bytes));
        if count != self.chunk_hashes.len() as u64
            || self.chunk_hashes.iter().any(|h| !canonical::hash_valid(h))
        {
            return Err(Error::Invalid("blob chunks"));
        }
        Ok(())
    }
    pub fn verify_chunk(&self, index: u64, bytes: &[u8], limits: &Limits) -> Result<()> {
        self.validate(limits)?;
        let hash = self
            .chunk_hashes
            .get(usize::try_from(index).map_err(|_| Error::Limit)?)
            .ok_or(Error::Invalid("chunk index"))?;
        let expected = (self.byte_length - index * u64::from(self.chunk_bytes))
            .min(u64::from(self.chunk_bytes));
        if bytes.len() as u64 != expected || &canonical::sha256(bytes) != hash {
            return Err(Error::Invalid("chunk hash/length"));
        }
        Ok(())
    }
}
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(
    tag = "type",
    content = "data",
    rename_all = "snake_case",
    deny_unknown_fields
)]
pub enum Frame {
    Hello(Hello),
    PurgeFrontier {
        known_ids: Vec<String>,
        next_page: Option<String>,
    },
    PurgeRange {
        fences: Vec<PurgeFence>,
        next_page: Option<String>,
    },
    PurgeAck {
        receipts: Vec<PurgeReceipt>,
    },
    WantPurgeState {
        after: Option<String>,
    },
    PurgeState(PurgeState),
    PurgeInventory {
        state_digest: String,
    },
    Frontier {
        entries: Vec<FrontierEntry>,
        next_page: Option<String>,
    },
    WantRange {
        stream: StreamId,
        ranges: Vec<SeqRange>,
    },
    ChangeBatch {
        batch_id: String,
        part: u32,
        last: bool,
        changes: Vec<Change>,
    },
    WantGroup {
        group_id: String,
    },
    GroupManifest(GroupManifest),
    GroupManifestBlob {
        group_id: String,
        payload: Payload,
    },
    RedactedRange {
        entries: Vec<RedactedEntry>,
    },
    WantBlob {
        sha256: String,
        missing_chunks: Vec<ChunkRange>,
    },
    WantBlobManifest {
        sha256: String,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        after_index: Option<u64>,
    },
    BlobManifestPage {
        sha256: String,
        byte_length: u64,
        chunk_bytes: u32,
        first_index: u64,
        chunk_hashes: Vec<String>,
        next_index: Option<u64>,
    },
    BlobManifest(BlobManifest),
    /// Followed on the dedicated attachment stream by exactly byte_length raw
    /// bytes. The chunk itself is not encoded as a giant JSON array/base64 field.
    BlobChunk {
        sha256: String,
        index: u64,
        byte_length: u32,
        chunk_sha256: String,
    },
    BlobVerified {
        sha256: String,
    },
    AppliedAck {
        entries: Vec<FrontierEntry>,
    },
    Changed {
        streams: Vec<StreamId>,
    },
    Idle,
    Error {
        code: String,
    },
}
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct ChunkRange {
    pub first_index: u64,
    pub last_index: u64,
}
impl ChunkRange {
    fn validate(&self) -> Result<()> {
        if self.first_index > self.last_index || self.last_index > crate::MAX_SAFE_INTEGER {
            return Err(Error::Invalid("chunk range"));
        }
        Ok(())
    }
}
#[derive(Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Envelope {
    major: u32,
    minor: u32,
    frame: Frame,
}
impl Frame {
    pub fn validate(&self, limits: &Limits) -> Result<()> {
        limits.validate()?;
        match self {
            Self::Hello(h) => {
                nonempty(&h.workspace_id)?;
                nonempty(&h.device_id)?;
                nonempty(&h.pairing_id)?;
                if h.min_major > h.max_major
                    || h.registry_version == 0
                    || !canonical::hash_valid(&h.registry_digest)
                {
                    return Err(Error::Invalid("hello"));
                }
                limits.negotiate(&h.limits)?;
            }
            Self::ChangeBatch {
                batch_id, changes, ..
            } => {
                nonempty(batch_id)?;
                if changes.is_empty() || changes.len() > limits.batch_changes as usize {
                    return Err(Error::Limit);
                }
                for c in changes {
                    c.validate()?;
                }
            }
            Self::WantGroup { group_id } => nonempty(group_id)?,
            Self::WantBlobManifest {
                sha256,
                after_index,
            } => {
                if !canonical::hash_valid(sha256)
                    || after_index.is_some_and(|i| i > crate::MAX_SAFE_INTEGER)
                {
                    return Err(Error::Invalid("blob hash/index"));
                }
            }
            Self::BlobManifestPage {
                sha256,
                byte_length,
                chunk_bytes,
                first_index,
                chunk_hashes,
                next_index,
            } => {
                if !canonical::hash_valid(sha256)
                    || *byte_length > crate::MAX_SAFE_INTEGER
                    || *chunk_bytes == 0
                    || *chunk_bytes > limits.chunk_bytes
                {
                    return Err(Error::Invalid("blob manifest page"));
                }
                let count = byte_length.div_ceil(u64::from(*chunk_bytes));
                let end = first_index
                    .checked_add(chunk_hashes.len() as u64)
                    .ok_or(Error::Limit)?;
                if end > count
                    || (*first_index >= count && count != 0)
                    || (chunk_hashes.is_empty() && count != 0)
                    || chunk_hashes.iter().any(|h| !canonical::hash_valid(h))
                    || *next_index != if end < count { Some(end) } else { None }
                {
                    return Err(Error::Invalid("blob manifest page range"));
                }
            }
            Self::GroupManifest(m) => m.validate()?,
            Self::GroupManifestBlob { group_id, payload } => {
                nonempty(group_id)?;
                payload.validate()?;
                if payload.codec != Codec::Json {
                    return Err(Error::Invalid("manifest codec"));
                }
            }
            Self::WantRange { stream, ranges } => {
                nonempty(&stream.actor_id)?;
                for r in ranges {
                    r.validate()?;
                }
            }
            Self::PurgeRange { fences, .. } => {
                for f in fences {
                    f.validate()?;
                }
            }
            Self::WantPurgeState { after } => {
                if let Some(cursor) = after {
                    nonempty(cursor)?;
                }
            }
            Self::PurgeState(state) => state.validate()?,
            Self::PurgeInventory { state_digest } => {
                if !canonical::hash_valid(state_digest) {
                    return Err(Error::Invalid("purge inventory digest"));
                }
            }
            Self::BlobManifest(m) => m.validate(limits)?,
            Self::BlobChunk {
                sha256,
                chunk_sha256,
                byte_length,
                index,
            } => {
                if !canonical::hash_valid(sha256)
                    || !canonical::hash_valid(chunk_sha256)
                    || *byte_length == 0
                    || *byte_length > limits.chunk_bytes
                    || *index > crate::MAX_SAFE_INTEGER
                {
                    return Err(Error::Invalid("chunk"));
                }
            }
            Self::BlobVerified { sha256 } => {
                if !canonical::hash_valid(sha256) {
                    return Err(Error::Invalid("blob hash"));
                }
            }
            Self::WantBlob {
                sha256,
                missing_chunks,
            } => {
                if !canonical::hash_valid(sha256) || missing_chunks.is_empty() {
                    return Err(Error::Invalid("blob request"));
                }
                for range in missing_chunks {
                    range.validate()?;
                }
            }
            Self::Frontier { entries, .. } | Self::AppliedAck { entries } => {
                for e in entries {
                    e.validate()?;
                }
            }
            _ => (),
        }
        Ok(())
    }
}
pub fn encode(frame: &Frame, limits: &Limits) -> Result<Vec<u8>> {
    frame.validate(limits)?;
    let payload = canonical::encode(&Envelope {
        major: 3,
        minor: 0,
        frame: frame.clone(),
    })?;
    if payload.is_empty() || payload.len() > limits.frame_bytes as usize {
        return Err(Error::Limit);
    }
    let mut bytes = Vec::with_capacity(payload.len() + 4);
    bytes.extend_from_slice(&(payload.len() as u32).to_be_bytes());
    bytes.extend(payload);
    Ok(bytes)
}
pub fn write_frame(writer: &mut impl Write, frame: &Frame, limits: &Limits) -> Result<()> {
    writer
        .write_all(&encode(frame, limits)?)
        .map_err(|_| Error::Io)
}
pub fn read_frame(reader: &mut impl Read, limits: &Limits) -> Result<Frame> {
    limits.validate()?;
    let mut prefix = [0; 4];
    reader.read_exact(&mut prefix).map_err(|_| Error::Io)?;
    let length = u32::from_be_bytes(prefix);
    // Check the advertised length BEFORE allocating or attempting to read body.
    if length == 0 || length > limits.frame_bytes {
        return Err(Error::Limit);
    }
    let mut body = vec![0; length as usize];
    reader.read_exact(&mut body).map_err(|_| Error::Io)?;
    let value = canonical::parse(&body)?;
    let envelope: Envelope = serde_json::from_value(value).map_err(|_| Error::Json)?;
    if envelope.major != 3 || envelope.minor != 0 {
        return Err(Error::Version);
    }
    envelope.frame.validate(limits)?;
    Ok(envelope.frame)
}
#[derive(Debug, Default)]
pub struct BatchBudget {
    batch: Option<(String, u32, u32, u32)>,
}
impl BatchBudget {
    pub fn accept(&mut self, frame: &Frame, encoded_bytes: u32, limits: &Limits) -> Result<()> {
        let Frame::ChangeBatch {
            batch_id,
            part,
            last,
            changes,
        } = frame
        else {
            return Err(Error::Invalid("batch frame"));
        };
        frame.validate(limits)?;
        if encoded_bytes > limits.frame_bytes + 4 {
            return Err(Error::Limit);
        }
        let (next, count, bytes) = match &self.batch {
            None => (0, 0u32, 0u32),
            Some((id, next, count, bytes)) if id == batch_id => (*next, *count, *bytes),
            _ => return Err(Error::Invalid("interleaved batch")),
        };
        if *part != next {
            return Err(Error::Invalid("batch part"));
        }
        let count = count
            .checked_add(changes.len() as u32)
            .ok_or(Error::Limit)?;
        let bytes = bytes.checked_add(encoded_bytes).ok_or(Error::Limit)?;
        if count > limits.batch_changes || bytes > limits.batch_bytes {
            return Err(Error::Limit);
        }
        self.batch = if *last {
            None
        } else {
            Some((
                batch_id.clone(),
                next.checked_add(1).ok_or(Error::Limit)?,
                count,
                bytes,
            ))
        };
        Ok(())
    }
}
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Phase {
    Hello,
    Purges,
    Content,
    Revoked,
}
/// Pairing authority is supplied by the transport from the authenticated public
/// key, never inferred from peer-provided membership or Hello fields.
pub struct SessionGate {
    phase: Phase,
    workspace: String,
    peer: String,
    pairing: String,
    registry: (u32, String),
    required: BTreeSet<String>,
}
impl SessionGate {
    pub fn new(
        workspace: String,
        peer: String,
        pairing: String,
        registry: (u32, String),
        required: BTreeSet<String>,
    ) -> Self {
        Self {
            phase: Phase::Hello,
            workspace,
            peer,
            pairing,
            registry,
            required,
        }
    }
    pub fn hello(
        &mut self,
        hello: &Hello,
        authenticated_device: &str,
        pairing_authorized: bool,
    ) -> Result<Limits> {
        if self.phase != Phase::Hello
            || !pairing_authorized
            || authenticated_device != self.peer
            || hello.device_id != self.peer
            || hello.workspace_id != self.workspace
            || hello.pairing_id != self.pairing
        {
            return Err(Error::Unauthorized);
        }
        Frame::Hello(hello.clone()).validate(&Limits::default())?;
        if hello.min_major > 3
            || hello.max_major < 3
            || hello.minor != 0
            || (hello.registry_version, hello.registry_digest.clone()) != self.registry
            || !self.required.is_subset(&hello.capabilities)
        {
            return Err(Error::Version);
        }
        let limits = Limits::default().negotiate(&hello.limits)?;
        self.phase = Phase::Purges;
        Ok(limits)
    }
    /// Called by storage after the entire advertised fence frontier is durable
    /// AND access restricted. Not by a remote ack or receipt of the last frame.
    pub fn fences_restricted(&mut self) -> Result<()> {
        if self.phase != Phase::Purges {
            return Err(Error::Unauthorized);
        }
        self.phase = Phase::Content;
        Ok(())
    }
    pub fn observe_new_fence(&mut self) {
        if self.phase == Phase::Content {
            self.phase = Phase::Purges;
        }
    }
    pub fn revoke(&mut self) {
        self.phase = Phase::Revoked;
    }
    pub fn permit(&self, frame: &Frame) -> Result<()> {
        match self.phase {
            Phase::Content if !matches!(frame, Frame::Hello(_)) => Ok(()),
            Phase::Purges
                if matches!(
                    frame,
                    Frame::PurgeFrontier { .. }
                        | Frame::PurgeRange { .. }
                        | Frame::PurgeAck { .. }
                        | Frame::WantPurgeState { .. }
                        | Frame::PurgeState(_)
                        | Frame::PurgeInventory { .. }
                        | Frame::Error { .. }
                ) =>
            {
                Ok(())
            }
            _ => Err(Error::Unauthorized),
        }
    }
}
