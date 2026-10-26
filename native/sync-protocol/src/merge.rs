use crate::{canonical, model::*, Error, Result, MAX_SAFE_INTEGER};
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, BTreeSet};

#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct SeqRange {
    pub first: u64,
    pub last: u64,
}
impl SeqRange {
    pub fn validate(&self) -> Result<()> {
        if self.first == 0 || self.first > self.last || self.last > MAX_SAFE_INTEGER {
            return Err(Error::Invalid("range"));
        }
        Ok(())
    }
}
#[derive(Debug, Default, Clone)]
pub struct RangeSet {
    ranges: BTreeMap<u64, u64>,
}
impl RangeSet {
    pub fn insert(&mut self, range: SeqRange) -> Result<()> {
        range.validate()?;
        let (mut first, mut last) = (range.first, range.last);
        if let Some((&a, &b)) = self.ranges.range(..=first).next_back() {
            if b + 1 >= first {
                first = a;
                last = last.max(b);
                self.ranges.remove(&a);
            }
        }
        loop {
            let next = self.ranges.range(first..).next().map(|(&a, &b)| (a, b));
            match next {
                Some((a, b)) if a <= last + 1 => {
                    last = last.max(b);
                    self.ranges.remove(&a);
                }
                _ => break,
            }
        }
        self.ranges.insert(first, last);
        Ok(())
    }
    pub fn contains(&self, seq: u64) -> bool {
        self.ranges
            .range(..=seq)
            .next_back()
            .is_some_and(|(_, &b)| b >= seq)
    }
    pub fn covers(&self, range: SeqRange) -> bool {
        self.ranges
            .range(..=range.first)
            .next_back()
            .is_some_and(|(_, &last)| last >= range.last)
    }
    pub fn high_water(&self) -> u64 {
        self.ranges.get(&1).copied().unwrap_or(0)
    }
    pub fn ranges(&self) -> Vec<SeqRange> {
        self.ranges
            .iter()
            .map(|(&first, &last)| SeqRange { first, last })
            .collect()
    }
    pub fn missing(&self, through: u64) -> Result<Vec<SeqRange>> {
        if through > MAX_SAFE_INTEGER {
            return Err(Error::Invalid("sequence"));
        }
        let mut out = vec![];
        let mut next = 1;
        for (&a, &b) in &self.ranges {
            if a > through {
                break;
            }
            if next < a {
                out.push(SeqRange {
                    first: next,
                    last: a - 1,
                });
            }
            next = b + 1;
        }
        if next <= through {
            out.push(SeqRange {
                first: next,
                last: through,
            });
        }
        Ok(out)
    }
}
#[derive(Debug, Default)]
struct StreamState {
    digests: BTreeMap<u64, String>,
    received: RangeSet,
    applied: RangeSet,
    quarantined: bool,
}
#[derive(Debug)]
pub struct Cursors {
    workspace: String,
    streams: BTreeMap<StreamId, StreamState>,
}
impl Cursors {
    pub fn new(workspace: &str) -> Self {
        Self {
            workspace: workspace.into(),
            streams: BTreeMap::new(),
        }
    }
    /// Call only AFTER the corresponding inbox transaction has committed.
    /// A collision is sticky: restoration must use a new actor, not overwrite it.
    pub fn record_received(&mut self, change: &Change) -> Result<bool> {
        change.validate()?;
        if change.revision.workspace_id != self.workspace {
            return Err(Error::Unauthorized);
        }
        let pos = change.position();
        let digest = change.digest()?;
        let state = self.streams.entry(pos.stream).or_default();
        if state.quarantined {
            return Err(Error::Collision);
        }
        if let Some(old) = state.digests.get(&pos.seq) {
            if old == &digest {
                return Ok(false);
            }
            state.quarantined = true;
            return Err(Error::Collision);
        }
        state.digests.insert(pos.seq, digest);
        state.received.insert(SeqRange {
            first: pos.seq,
            last: pos.seq,
        })?;
        Ok(true)
    }
    /// Call only after the whole group has been durably projected. This API
    /// checks receipt; the adapter must enforce manifests and transaction gates.
    pub fn record_applied(&mut self, positions: &[Position]) -> Result<()> {
        for p in positions {
            p.validate()?;
            let s = self
                .streams
                .get(&p.stream)
                .ok_or(Error::MissingDependency)?;
            if s.quarantined {
                return Err(Error::Collision);
            }
            if !s.received.contains(p.seq) {
                return Err(Error::MissingDependency);
            }
        }
        for p in positions {
            self.streams
                .get_mut(&p.stream)
                .unwrap()
                .applied
                .insert(SeqRange {
                    first: p.seq,
                    last: p.seq,
                })?;
        }
        Ok(())
    }
    pub fn ranges(&self, stream: &StreamId) -> (RangeSet, RangeSet) {
        self.streams
            .get(stream)
            .map(|s| (s.received.clone(), s.applied.clone()))
            .unwrap_or_default()
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum LineageCheck {
    Complete,
    Incomplete,
}
#[derive(Debug, Default)]
pub struct Purges {
    workspace: String,
    fences: BTreeMap<String, PurgeFence>,
}
impl Purges {
    pub fn new(workspace: &str) -> Self {
        Self {
            workspace: workspace.into(),
            fences: BTreeMap::new(),
        }
    }
    /// Adapter calls only after the independent fence store is durable. This
    /// does not report erased: all copies/payloads/backups still need cleanup.
    pub fn restrict(&mut self, mut fence: PurgeFence) -> Result<()> {
        fence.validate()?;
        if fence.workspace_id != self.workspace {
            return Err(Error::Unauthorized);
        }
        sort_set(&mut fence.target_roots);
        sort_set(&mut fence.target_devices);
        if let Some(old) = self.fences.get(&fence.purge_id) {
            if old != &fence {
                return Err(Error::Collision);
            }
            return Ok(());
        }
        self.fences.insert(fence.purge_id.clone(), fence);
        Ok(())
    }
    pub fn check(&self, revision: &Revision, lineage: LineageCheck) -> Result<()> {
        if revision.workspace_id != self.workspace {
            return Err(Error::Unauthorized);
        }
        let object = revision.object();
        for f in self.fences.values() {
            if f.target_roots.iter().any(|root| {
                root == &object
                    || revision.lineage.contains(root)
                    || revision.refs.iter().any(|r| {
                        r.role == ReferenceRole::Content
                            && r.kind == root.kind
                            && r.object_id == root.object_id
                    })
            }) {
                return Err(Error::Purged);
            }
        }
        if lineage == LineageCheck::Incomplete {
            return Err(Error::MissingDependency);
        }
        Ok(())
    }
    /// No raw boolean supplied by the peer can prove a closure edge. The adapter
    /// checks every typed edge against its registered, versioned closure rule.
    pub fn validate_redaction(
        &self,
        r: &RedactedEntry,
        edge_valid: impl Fn(&ObjectId, &ObjectId) -> bool,
    ) -> Result<()> {
        if r.workspace_id != self.workspace {
            return Err(Error::Unauthorized);
        }
        r.position.validate()?;
        nonempty(&r.group_id)?;
        r.object.validate()?;
        if !canonical::hash_valid(&r.revision_id) || r.group_member_index > MAX_SAFE_INTEGER {
            return Err(Error::Invalid("redaction"));
        }
        match (r.proof_version, &r.replacement) {
            (None, None) => (),
            (Some(2), Some(view)) => {
                let revision = view.revision.normalized()?;
                if view.source_revision_id != r.revision_id
                    || revision.workspace_id != r.workspace_id
                    || revision.object() != r.object
                    || !matches!(revision.kind.as_str(), "learning_stream" | "learning_evidence_stream" |
                        "verification" | "verification_submission_source" | "question_discussion" | "targeted_practice" |
                        "conversation" | "ordinary_answer" | "conversation_title_run" | "reading_state" |
                        "learning_completion" | "learning_delayed_follow_up")
                    || revision.schema_version != 3
                    || revision.parents != vec![r.revision_id.clone()]
                    || revision.operation != Operation::Put
                {
                    return Err(Error::Invalid("history replacement"));
                }
                if let Some(source) = &view.source_revision {
                    if source.id()? != r.revision_id || source.workspace_id != r.workspace_id || source.object() != r.object {
                        return Err(Error::Invalid("history source revision"));
                    }
                }
            }
            _ => return Err(Error::Invalid("redaction version")),
        }
        let fence = self
            .fences
            .get(&r.purge_id)
            .ok_or(Error::MissingDependency)?;
        let first = r
            .lineage_path
            .first()
            .ok_or(Error::Invalid("redaction path"))?;
        if !fence.target_roots.contains(first)
            || r.lineage_path.last() != Some(&r.object)
            || r.lineage_path.windows(2).any(|p| !edge_valid(&p[0], &p[1]))
        {
            return Err(Error::Invalid("redaction proof"));
        }
        Ok(())
    }
}
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum MergeResult {
    Duplicate,
    Pending,
    Ready,
}
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum MergePolicy {
    MultiVersion,
    ImmutableFact,
}
#[derive(Debug, Clone, Copy)]
pub struct KindPolicy {
    pub schema: u32,
    pub merge: MergePolicy,
}
#[derive(Debug)]
pub struct RevisionGraph {
    workspace: String,
    schemas: BTreeMap<String, KindPolicy>,
    revisions: BTreeMap<String, Revision>,
    ready: BTreeSet<String>,
    dependents: BTreeMap<String, BTreeSet<String>>,
    object_versions: BTreeMap<ObjectId, BTreeSet<String>>,
    object_heads: BTreeMap<ObjectId, BTreeSet<String>>,
}
impl RevisionGraph {
    pub fn new(workspace: &str, schemas: BTreeMap<String, KindPolicy>) -> Self {
        Self {
            workspace: workspace.into(),
            schemas,
            revisions: BTreeMap::new(),
            ready: BTreeSet::new(),
            dependents: BTreeMap::new(),
            object_versions: BTreeMap::new(),
            object_heads: BTreeMap::new(),
        }
    }
    fn relations_match(child: &Revision, parent_id: &str, parent: &Revision) -> bool {
        (!child.parents.iter().any(|p| p == parent_id) || child.object() == parent.object())
            && child
                .refs
                .iter()
                .filter(|r| r.revision_id == parent_id)
                .all(|r| r.kind == parent.kind && r.object_id == parent.object_id)
    }
    fn dependencies(r: &Revision) -> impl Iterator<Item = &String> {
        r.parents
            .iter()
            .chain(r.refs.iter().map(|r| &r.revision_id))
    }
    /// Metadata graph only; missing parents/refs remain pending, never heads.
    /// Callers separately gate payload verification and business projection.
    pub fn insert(
        &mut self,
        r: Revision,
        purges: &Purges,
        lineage: LineageCheck,
    ) -> Result<MergeResult> {
        let r = r.normalized()?;
        if r.workspace_id != self.workspace {
            return Err(Error::Unauthorized);
        }
        let policy = self.schemas.get(&r.kind).ok_or(Error::Version)?;
        if policy.schema != r.schema_version {
            return Err(Error::Version);
        }
        purges.check(&r, lineage)?;
        let id = r.id()?;
        if self.revisions.contains_key(&id) {
            return Ok(MergeResult::Duplicate);
        }
        let object = r.object();
        if policy.merge == MergePolicy::ImmutableFact
            && (r.operation != Operation::Put
                || !r.parents.is_empty()
                || self
                    .object_versions
                    .get(&object)
                    .is_some_and(|v| !v.is_empty()))
        {
            return Err(Error::Collision);
        }
        for dependency in Self::dependencies(&r) {
            if self
                .revisions
                .get(dependency)
                .is_some_and(|p| !Self::relations_match(&r, dependency, p))
            {
                return Err(Error::Invalid("dependency target"));
            }
        }
        if let Some(children) = self.dependents.get(&id) {
            if children
                .iter()
                .any(|c| !Self::relations_match(&self.revisions[c], &id, &r))
            {
                return Err(Error::Invalid("dependency target"));
            }
        }
        for dependency in Self::dependencies(&r) {
            self.dependents
                .entry(dependency.clone())
                .or_default()
                .insert(id.clone());
        }
        self.object_versions
            .entry(object)
            .or_default()
            .insert(id.clone());
        self.revisions.insert(id.clone(), r);
        let mut candidates = vec![id.clone()];
        while let Some(key) = candidates.pop() {
            if self.ready.contains(&key) {
                continue;
            }
            let revision = &self.revisions[&key];
            if !Self::dependencies(revision).all(|d| self.ready.contains(d)) {
                continue;
            }
            self.ready.insert(key.clone());
            let heads = self.object_heads.entry(revision.object()).or_default();
            for p in &revision.parents {
                heads.remove(p);
            }
            heads.insert(key.clone());
            if let Some(children) = self.dependents.get(&key) {
                candidates.extend(children.iter().cloned());
            }
        }
        Ok(if self.ready.contains(&id) {
            MergeResult::Ready
        } else {
            MergeResult::Pending
        })
    }
    pub fn heads(&self, object: &ObjectId) -> BTreeSet<String> {
        self.object_heads.get(object).cloned().unwrap_or_default()
    }
    pub fn hidden(&self, object: &ObjectId) -> bool {
        self.heads(object)
            .iter()
            .any(|id| self.revisions[id].operation == Operation::SoftDelete)
    }
    pub fn selected(&self, object: &ObjectId, local: Option<&str>) -> Option<String> {
        let heads = self.heads(object);
        if heads.len() == 1 {
            return heads.into_iter().next();
        }
        local
            .filter(|id| self.ready.contains(*id) && self.revisions[*id].object() == *object)
            .map(str::to_owned)
    }
    pub fn check_local_decision(
        &self,
        revision: &Revision,
        expected: &BTreeSet<String>,
    ) -> Result<()> {
        let current = self.heads(&revision.object());
        if &current != expected
            || revision.parents.iter().cloned().collect::<BTreeSet<_>>() != current
        {
            return Err(Error::StaleHeads);
        }
        if !matches!(revision.operation, Operation::Resolve | Operation::Restore)
            || current.is_empty()
        {
            return Err(Error::Invalid("decision"));
        }
        if revision.operation == Operation::Restore && !self.hidden(&revision.object()) {
            return Err(Error::Invalid("restore without deletion"));
        }
        Ok(())
    }
    pub fn restrict(&mut self, purges: &Purges) {
        // S1 only stores metadata; S4 adapters erase bytes, logs and backups.
        let doomed: Vec<_> = self
            .revisions
            .iter()
            .filter(|(_, r)| purges.check(r, LineageCheck::Complete).is_err())
            .map(|(id, _)| id.clone())
            .collect();
        let mut pending = doomed.clone();
        while let Some(id) = pending.pop() {
            if self.ready.remove(&id) {
                if let Some(children) = self.dependents.get(&id) {
                    pending.extend(children.iter().cloned());
                }
            }
        }
        for id in doomed {
            if let Some(r) = self.revisions.remove(&id) {
                if let Some(v) = self.object_versions.get_mut(&r.object()) {
                    v.remove(&id);
                }
                for dep in Self::dependencies(&r) {
                    if let Some(children) = self.dependents.get_mut(dep) {
                        children.remove(&id);
                    }
                }
            }
        }
        self.object_heads.clear();
        for id in &self.ready {
            self.object_heads
                .entry(self.revisions[id].object())
                .or_default()
                .insert(id.clone());
        }
        for id in &self.ready {
            let r = &self.revisions[id];
            for parent in &r.parents {
                self.object_heads
                    .get_mut(&r.object())
                    .unwrap()
                    .remove(parent);
            }
        }
    }
}

/// Known holders are monotonic, including revoked/offline devices. Membership
/// adds a cleanup target; it never authorizes opening a transport connection.
pub struct PurgeTracker {
    purge_id: String,
    states: BTreeMap<String, PurgeStatus>,
}
impl PurgeTracker {
    pub fn new(fence: &PurgeFence) -> Result<Self> {
        fence.validate()?;
        Ok(Self {
            purge_id: fence.purge_id.clone(),
            states: fence
                .target_devices
                .iter()
                .map(|d| (d.clone(), PurgeStatus::Pending))
                .collect(),
        })
    }
    pub fn discover_holder(&mut self, device: &str) -> Result<()> {
        nonempty(device)?;
        self.states
            .entry(device.into())
            .or_insert(PurgeStatus::Pending);
        Ok(())
    }
    /// Receipts must be authenticated by the device transport, or forwarded
    /// through the authorized receipt adapter. A forged device field is not proof.
    pub fn record(&mut self, receipt: &PurgeReceipt, authenticated_device: &str) -> Result<()> {
        if receipt.purge_id != self.purge_id || receipt.device_id != authenticated_device {
            return Err(Error::Unauthorized);
        }
        let state = self
            .states
            .get_mut(&receipt.device_id)
            .ok_or(Error::Unauthorized)?;
        // Delayed restricted/failed notifications cannot undo a verified erase.
        if *state != PurgeStatus::Erased {
            *state = receipt.status;
        }
        Ok(())
    }
    pub fn states(&self) -> &BTreeMap<String, PurgeStatus> {
        &self.states
    }
    pub fn known_targets_erased(&self) -> bool {
        self.states.values().all(|s| *s == PurgeStatus::Erased)
    }
}
