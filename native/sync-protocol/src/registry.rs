//! Shared classification identity. Full support is an adapter coverage claim;
//! the S1 registry intentionally cannot advertise a working sync endpoint.
use crate::{canonical, Error, Result};
use serde_json::Value;
use std::collections::BTreeSet;

pub const REGISTRY_BYTES: &[u8] = include_bytes!("../../../contracts/sync-v3/registry.json");
#[derive(Debug)]
pub struct RegistryIdentity {
    pub version: u32,
    pub digest: String,
    pub required_capabilities: BTreeSet<String>,
}
pub fn identity() -> Result<RegistryIdentity> {
    let value = canonical::parse(REGISTRY_BYTES)?;
    if value["wire_major"] != 3 {
        return Err(Error::Version);
    }
    let version = u32::try_from(value["registry_version"].as_u64().ok_or(Error::Version)?)
        .map_err(|_| Error::Version)?;
    let capabilities = value["capabilities"].as_object().ok_or(Error::Version)?;
    let required_capabilities = capabilities
        .values()
        .map(|c| {
            c["required"]
                .as_str()
                .map(str::to_owned)
                .ok_or(Error::Version)
        })
        .collect::<Result<_>>()?;
    Ok(RegistryIdentity {
        version,
        digest: canonical::sha256(&canonical::encode(&value)?),
        required_capabilities,
    })
}
pub fn require_complete_support() -> Result<()> {
    let value: Value = canonical::parse(REGISTRY_BYTES)?;
    // Static build guard, in addition to the Python adapter's live schema,
    // field/settings, and projection/export/import/purge coverage checks.
    if value["complete_sync_supported"] != true || value["support_level"] != "complete" {
        return Err(Error::Version);
    }
    Ok(())
}
