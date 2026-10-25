use crate::{Error, Result, MAX_SAFE_INTEGER};
use serde::{
    de::{self, MapAccess, SeqAccess, Visitor},
    Deserialize, Deserializer, Serialize,
};
use serde_json::Value;
use sha2::{Digest, Sha256};
use std::fmt;

// serde_json::Value alone silently accepts duplicate keys. Validate recursively
// before any typed decoding; retain serde_json's default recursion limit.
struct Strict(Value);
impl<'de> Deserialize<'de> for Strict {
    fn deserialize<D: Deserializer<'de>>(d: D) -> std::result::Result<Self, D::Error> {
        struct V;
        impl<'de> Visitor<'de> for V {
            type Value = Strict;
            fn expecting(&self, f: &mut fmt::Formatter) -> fmt::Result {
                f.write_str("I-JSON value")
            }
            fn visit_unit<E: de::Error>(self) -> std::result::Result<Strict, E> {
                Ok(Strict(Value::Null))
            }
            fn visit_bool<E: de::Error>(self, v: bool) -> std::result::Result<Strict, E> {
                Ok(Strict(v.into()))
            }
            fn visit_str<E: de::Error>(self, v: &str) -> std::result::Result<Strict, E> {
                Ok(Strict(v.into()))
            }
            fn visit_string<E: de::Error>(self, v: String) -> std::result::Result<Strict, E> {
                Ok(Strict(v.into()))
            }
            fn visit_i64<E: de::Error>(self, v: i64) -> std::result::Result<Strict, E> {
                if v.unsigned_abs() > MAX_SAFE_INTEGER {
                    return Err(E::custom("integer must be a decimal string"));
                }
                Ok(Strict(v.into()))
            }
            fn visit_u64<E: de::Error>(self, v: u64) -> std::result::Result<Strict, E> {
                if v > MAX_SAFE_INTEGER {
                    return Err(E::custom("integer must be a decimal string"));
                }
                Ok(Strict(v.into()))
            }
            fn visit_f64<E: de::Error>(self, v: f64) -> std::result::Result<Strict, E> {
                serde_json::Number::from_f64(v)
                    .map(|n| Strict(Value::Number(n)))
                    .ok_or_else(|| E::custom("nonfinite number"))
            }
            fn visit_seq<A: SeqAccess<'de>>(
                self,
                mut a: A,
            ) -> std::result::Result<Strict, A::Error> {
                let mut out = Vec::new();
                while let Some(Strict(v)) = a.next_element()? {
                    out.push(v);
                }
                Ok(Strict(Value::Array(out)))
            }
            fn visit_map<A: MapAccess<'de>>(
                self,
                mut a: A,
            ) -> std::result::Result<Strict, A::Error> {
                let mut out = serde_json::Map::new();
                while let Some(k) = a.next_key::<String>()? {
                    if out.contains_key(&k) {
                        return Err(de::Error::custom("duplicate key"));
                    }
                    let Strict(v) = a.next_value()?;
                    out.insert(k, v);
                }
                Ok(Strict(Value::Object(out)))
            }
        }
        d.deserialize_any(V)
    }
}
pub fn parse(bytes: &[u8]) -> Result<Value> {
    // Reject oversized integer literals even when serde_json would fall back
    // to f64 on u64 overflow; do not mistake digits inside strings for numbers.
    let mut quoted = false;
    let mut escaped = false;
    let mut depth = 0u32;
    let mut i = 0;
    while i < bytes.len() {
        let b = bytes[i];
        if quoted {
            if escaped {
                escaped = false;
            } else if b == b'\\' {
                escaped = true;
            } else if b == b'"' {
                quoted = false;
            }
        } else if b == b'"' {
            quoted = true;
        } else if b == b'[' || b == b'{' {
            depth += 1;
            if depth > 64 {
                return Err(Error::Limit);
            }
        } else if b == b']' || b == b'}' {
            depth = depth.saturating_sub(1);
        } else if b == b'-' || b.is_ascii_digit() {
            let start = i;
            while i < bytes.len()
                && matches!(bytes[i], b'0'..=b'9' | b'-' | b'+' | b'.' | b'e' | b'E')
            {
                i += 1;
            }
            let token = &bytes[start..i];
            if !token.iter().any(|b| matches!(b, b'.' | b'e' | b'E')) {
                let n = std::str::from_utf8(token)
                    .map_err(|_| Error::Json)?
                    .parse::<i64>()
                    .map_err(|_| Error::Json)?;
                if n.unsigned_abs() > MAX_SAFE_INTEGER {
                    return Err(Error::Json);
                }
            }
            continue;
        }
        i += 1;
    }
    serde_json::from_slice::<Strict>(bytes)
        .map(|v| v.0)
        .map_err(|_| Error::Json)
}
pub fn json(bytes: &[u8]) -> Result<Vec<u8>> {
    serde_jcs::to_vec(&parse(bytes)?).map_err(|_| Error::Json)
}
pub fn encode<T: Serialize>(value: &T) -> Result<Vec<u8>> {
    // Also applies numeric constraints to locally constructed typed objects.
    parse(&serde_json::to_vec(value).map_err(|_| Error::Json)?)?;
    // Serialize the original value: serde_json turns nonfinite floats into null,
    // whereas the JCS serializer must reject them, even in local typed values.
    serde_jcs::to_vec(value).map_err(|_| Error::Json)
}
pub fn sha256(bytes: &[u8]) -> String {
    format!("{:x}", Sha256::digest(bytes))
}
pub fn digest<T: Serialize>(domain: &[u8], value: &T) -> Result<String> {
    let mut h = Sha256::new();
    h.update(domain);
    h.update(encode(value)?);
    Ok(format!("{:x}", h.finalize()))
}
pub fn hash_valid(value: &str) -> bool {
    value.len() == 64
        && value
            .bytes()
            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
}
