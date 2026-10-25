//! Sync V3 pure protocol rules. No business database, pairing or network access.
//! Durable receipt, projection and erase acknowledgments belong to storage adapters;
//! none of the in-memory checks here are evidence that those operations completed.
pub mod canonical;
pub mod merge;
pub mod model;
pub mod registry;
pub mod wire;
pub use model::*;

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Error {
    Invalid(&'static str),
    Json,
    Limit,
    Io,
    Version,
    Unauthorized,
    MissingDependency,
    Collision,
    Purged,
    StaleHeads,
}
pub type Result<T> = std::result::Result<T, Error>;
pub const ALPN: &[u8] = b"nautilus-sync/3";
pub const MAX_SAFE_INTEGER: u64 = 9_007_199_254_740_991;
