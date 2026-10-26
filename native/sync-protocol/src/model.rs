use crate::{canonical, Error, Result, MAX_SAFE_INTEGER};
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, BTreeSet};

#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Eq, PartialOrd, Ord)]
#[serde(rename_all = "snake_case")]
pub enum Partition {
    Main,
    Learning,
    Control,
}
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq, PartialOrd, Ord)]
#[serde(deny_unknown_fields)]
pub struct StreamId {
    pub actor_id: String,
    pub partition: Partition,
}
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq, PartialOrd, Ord)]
#[serde(deny_unknown_fields)]
pub struct Position {
    pub stream: StreamId,
    pub seq: u64,
}
impl Position {
    pub fn validate(&self) -> Result<()> {
        nonempty(&self.stream.actor_id)?;
        if self.seq == 0 || self.seq > MAX_SAFE_INTEGER {
            return Err(Error::Invalid("sequence"));
        }
        Ok(())
    }
}
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq, PartialOrd, Ord)]
#[serde(deny_unknown_fields)]
pub struct ObjectId {
    pub kind: String,
    pub object_id: String,
}
impl ObjectId {
    pub fn validate(&self) -> Result<()> {
        nonempty(&self.kind)?;
        nonempty(&self.object_id)
    }
}
#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Eq, PartialOrd, Ord)]
#[serde(rename_all = "snake_case")]
pub enum ReferenceRole {
    Content,
    Organization,
}
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq, PartialOrd, Ord)]
#[serde(deny_unknown_fields)]
pub struct Reference {
    pub kind: String,
    pub object_id: String,
    pub revision_id: String,
    pub role: ReferenceRole,
}
#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum Operation {
    Put,
    SoftDelete,
    Restore,
    Resolve,
}
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq, PartialOrd, Ord)]
#[serde(rename_all = "snake_case")]
pub enum Codec {
    Json,
    Raw,
}
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq, PartialOrd, Ord)]
#[serde(deny_unknown_fields)]
pub struct Payload {
    pub sha256: String,
    pub byte_length: u64,
    pub codec: Codec,
}
impl Payload {
    pub fn validate(&self) -> Result<()> {
        if !canonical::hash_valid(&self.sha256) || self.byte_length > MAX_SAFE_INTEGER {
            return Err(Error::Invalid("payload"));
        }
        Ok(())
    }
    pub fn verify(&self, bytes: &[u8]) -> Result<()> {
        self.validate()?;
        if bytes.len() as u64 != self.byte_length || canonical::sha256(bytes) != self.sha256 {
            return Err(Error::Invalid("payload hash/length"));
        }
        if self.codec == Codec::Json {
            canonical::parse(bytes)?;
        }
        Ok(())
    }
}
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct Revision {
    pub workspace_id: String,
    pub kind: String,
    pub object_id: String,
    pub schema_version: u32,
    pub parents: Vec<String>,
    pub operation: Operation,
    pub payload: Payload,
    pub refs: Vec<Reference>,
    pub lineage: Vec<ObjectId>,
    pub origin_device_id: String,
    pub created_at: Option<String>,
}
impl Revision {
    pub fn object(&self) -> ObjectId {
        ObjectId {
            kind: self.kind.clone(),
            object_id: self.object_id.clone(),
        }
    }
    pub fn normalized(&self) -> Result<Self> {
        nonempty(&self.workspace_id)?;
        self.object().validate()?;
        nonempty(&self.origin_device_id)?;
        if self.schema_version == 0 {
            return Err(Error::Version);
        }
        self.payload.validate()?;
        if self.parents.iter().any(|p| !canonical::hash_valid(p)) {
            return Err(Error::Invalid("parent"));
        }
        for r in &self.refs {
            nonempty(&r.kind)?;
            nonempty(&r.object_id)?;
            if !canonical::hash_valid(&r.revision_id) {
                return Err(Error::Invalid("reference"));
            }
        }
        for r in &self.lineage {
            r.validate()?;
        }
        let mut r = self.clone();
        sort_set(&mut r.parents);
        sort_set(&mut r.refs);
        sort_set(&mut r.lineage);
        Ok(r)
    }
    pub fn id(&self) -> Result<String> {
        canonical::digest(b"nautilus/revision/3\0", &self.normalized()?)
    }
}
pub fn sort_set<T: Ord>(v: &mut Vec<T>) {
    v.sort();
    v.dedup();
}
pub fn nonempty(v: &str) -> Result<()> {
    if v.is_empty() {
        Err(Error::Invalid("empty identity"))
    } else {
        Ok(())
    }
}
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct Change {
    pub actor_id: String,
    pub partition: Partition,
    pub seq: u64,
    pub group_id: String,
    pub revision_id: String,
    pub revision: Revision,
}
impl Change {
    pub fn position(&self) -> Position {
        Position {
            stream: StreamId {
                actor_id: self.actor_id.clone(),
                partition: self.partition,
            },
            seq: self.seq,
        }
    }
    pub fn validate(&self) -> Result<()> {
        self.position().validate()?;
        nonempty(&self.group_id)?;
        if self.revision.id()? != self.revision_id {
            return Err(Error::Invalid("revision hash"));
        }
        Ok(())
    }
    pub fn digest(&self) -> Result<String> {
        self.validate()?;
        let mut normalized = self.clone();
        normalized.revision = self.revision.normalized()?;
        canonical::digest(b"nautilus/change/3\0", &normalized)
    }
}
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq, PartialOrd, Ord)]
#[serde(deny_unknown_fields)]
pub struct GroupMember {
    pub position: Position,
    pub revision_id: String,
    pub change_digest: String,
}
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct GroupManifest {
    pub workspace_id: String,
    pub group_id: String,
    pub members: Vec<GroupMember>,
    pub required_payloads: Vec<Payload>,
}
impl GroupManifest {
    pub fn validate(&self) -> Result<()> {
        nonempty(&self.workspace_id)?;
        nonempty(&self.group_id)?;
        if self.members.is_empty() {
            return Err(Error::Invalid("empty group"));
        }
        let mut positions = BTreeSet::new();
        for m in &self.members {
            m.position.validate()?;
            if !canonical::hash_valid(&m.revision_id)
                || !canonical::hash_valid(&m.change_digest)
                || !positions.insert(&m.position)
            {
                return Err(Error::Invalid("group member"));
            }
        }
        for p in &self.required_payloads {
            p.validate()?;
        }
        Ok(())
    }
    pub fn digest(&self) -> Result<String> {
        self.validate()?;
        let mut m = self.clone();
        sort_set(&mut m.members);
        sort_set(&mut m.required_payloads);
        canonical::digest(b"nautilus/group/3\0", &m)
    }
    /// `verified` comes only from the blob store after byte/hash verification.
    /// This is completeness validation, NOT a durable application acknowledgment.
    pub fn ready(
        &self,
        changes: &BTreeMap<Position, Change>,
        verified: &BTreeSet<Payload>,
    ) -> Result<()> {
        self.validate()?;
        for m in &self.members {
            let c = changes.get(&m.position).ok_or(Error::MissingDependency)?;
            if c.position() != m.position
                || c.revision.workspace_id != self.workspace_id
                || c.group_id != self.group_id
                || c.revision_id != m.revision_id
                || c.digest()? != m.change_digest
            {
                return Err(Error::Collision);
            }
            if !self.required_payloads.contains(&c.revision.payload) {
                return Err(Error::Invalid("payload omitted from manifest"));
            }
        }
        if self.required_payloads.iter().any(|p| !verified.contains(p)) {
            return Err(Error::MissingDependency);
        }
        Ok(())
    }
}
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct PurgeFence {
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub legacy_origin: Option<bool>,
    pub purge_id: String,
    pub workspace_id: String,
    pub initiator_device_id: String,
    pub target_roots: Vec<ObjectId>,
    pub closure_rule_version: u32,
    pub confirmed_scope_digest: String,
    pub target_devices: Vec<String>,
    pub created_at: String,
}
impl PurgeFence {
    pub fn validate(&self) -> Result<()> {
        if self.legacy_origin == Some(false) {
            return Err(Error::Invalid("legacy purge origin"));
        }
        nonempty(&self.purge_id)?;
        nonempty(&self.workspace_id)?;
        nonempty(&self.initiator_device_id)?;
        nonempty(&self.created_at)?;
        if self.closure_rule_version != 1 {
            return Err(Error::Version);
        }
        if self.target_roots.is_empty()
            || self.target_devices.is_empty()
            || !canonical::hash_valid(&self.confirmed_scope_digest)
        {
            return Err(Error::Invalid("purge scope"));
        }
        for o in &self.target_roots {
            o.validate()?;
        }
        for d in &self.target_devices {
            nonempty(d)?;
        }
        Ok(())
    }
}
#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum PurgeStatus {
    Pending,
    Restricted,
    Erased,
    Failed,
    Unreachable,
}
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct PurgeReceipt {
    pub purge_id: String,
    pub device_id: String,
    pub status: PurgeStatus,
}
impl PurgeReceipt {
    pub fn validate(&self) -> Result<()> {
        nonempty(&self.purge_id)?;
        nonempty(&self.device_id)
    }
}
/// Historical holder information, not authority to establish a connection.
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct MemberEdge {
    pub left: String,
    pub right: String,
    pub pairing_id: String,
    pub active: bool,
    pub reporter: String,
}
impl MemberEdge {
    pub fn validate(&self) -> Result<()> {
        nonempty(&self.left)?;
        nonempty(&self.right)?;
        nonempty(&self.pairing_id)?;
        if self.left == self.right || (self.reporter != self.left && self.reporter != self.right) {
            return Err(Error::Invalid("member edge"));
        }
        Ok(())
    }
}
/// A bounded page of purge control facts. Dependencies may be on earlier pages.
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct PurgeState {
    pub workspace_id: String,
    pub state_digest: String,
    pub devices: Vec<String>,
    pub edges: Vec<MemberEdge>,
    pub fences: Vec<PurgeFence>,
    pub receipts: Vec<PurgeReceipt>,
    pub next_page: Option<String>,
}
impl PurgeState {
    pub fn validate(&self) -> Result<()> {
        nonempty(&self.workspace_id)?;
        if !canonical::hash_valid(&self.state_digest) {
            return Err(Error::Invalid("purge state digest"));
        }
        if let Some(cursor) = &self.next_page {
            nonempty(cursor)?;
        }
        for device in &self.devices {
            nonempty(device)?;
        }
        for edge in &self.edges {
            edge.validate()?;
        }
        for fence in &self.fences {
            fence.validate()?;
            if fence.workspace_id != self.workspace_id {
                return Err(Error::Unauthorized);
            }
        }
        for receipt in &self.receipts {
            receipt.validate()?;
            // Reachability is a current host view, never a durable receipt.
            if receipt.status == PurgeStatus::Unreachable {
                return Err(Error::Invalid("purge receipt status"));
            }
        }
        Ok(())
    }
}
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct RedactedEntry {
    pub workspace_id: String,
    pub position: Position,
    pub group_id: String,
    pub revision_id: String,
    pub object: ObjectId,
    pub purge_id: String,
    /// Typed path, beginning at a fenced root and ending at object. Its edges
    /// must be checked by the registered domain closure adapter, never trusted.
    pub lineage_path: Vec<ObjectId>,
    pub group_member_index: u64,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub proof_version: Option<u32>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub replacement: Option<HistoryReplacement>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct HistoryReplacement {
    pub source_revision_id: String,
    pub revision: Revision,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub source_revision: Option<Revision>,
}
