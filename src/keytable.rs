//! Memory-compact `(layer, sample)` accepted-key table.
//!
//! Key bytes are stored exactly once in a pooled arena as
//! `layer_text + 0x01 + sample_text`; an open-addressed slot table maps the
//! key to its first-accept owner.  This keeps peak RSS low even when the
//! number of distinct sample ids grows threefold.

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Owner {
    pub seq: u64,
    pub byte_start: u64,
}

#[derive(Clone, Copy, Debug, Default)]
struct Slot {
    hash: u64,
    key_off: u32,
    key_len: u32,
    owner_seq: u64,
    owner_byte_start: u64,
}

impl Slot {
    fn is_empty(self) -> bool {
        self.key_len == 0
    }
}

pub struct KeyTable {
    arena: Vec<u8>,
    slots: Vec<Slot>,
    mask: u64,
    len: usize,
    /// Slot indices in acceptance (insertion) order.
    order: Vec<u32>,
}

impl KeyTable {
    pub fn new() -> Self {
        Self::with_capacity(1024)
    }

    pub fn with_capacity(capacity: usize) -> Self {
        let cap = capacity.next_power_of_two().max(16);
        let mut slots = Vec::with_capacity(cap);
        slots.resize(cap, Slot::default());
        KeyTable {
            arena: Vec::new(),
            slots,
            mask: (cap - 1) as u64,
            len: 0,
            order: Vec::new(),
        }
    }

    pub fn len(&self) -> usize {
        self.len
    }

    pub fn is_empty(&self) -> bool {
        self.len == 0
    }

    pub fn order_slots(&self) -> &[u32] {
        &self.order
    }

    pub fn slot(&self, index: u32) -> SlotView<'_> {
        let s = self.slots[index as usize];
        SlotView {
            key: &self.arena[s.key_off as usize..(s.key_off + s.key_len) as usize],
            owner: Owner {
                seq: s.owner_seq,
                byte_start: s.owner_byte_start,
            },
        }
    }

    /// Look up a key given its two textual segments without allocating.
    pub fn find_owner(&self, layer: &[u8], sample: &[u8]) -> Option<Owner> {
        let hash = hash_parts(layer, sample);
        let mut pos = (hash & self.mask) as usize;
        loop {
            let slot = self.slots[pos];
            if slot.is_empty() {
                return None;
            }
            if slot.hash == hash {
                let stored =
                    &self.arena[slot.key_off as usize..(slot.key_off + slot.key_len) as usize];
                if key_matches(stored, layer, sample) {
                    return Some(Owner {
                        seq: slot.owner_seq,
                        byte_start: slot.owner_byte_start,
                    });
                }
            }
            pos = (pos + 1) & self.mask as usize;
        }
    }

    /// Insert a newly accepted key.  Caller must have verified absence.
    pub fn insert(&mut self, layer: &[u8], sample: &[u8], owner: Owner) {
        if (self.len + 1) * 10 >= self.slots.len() * 7 {
            self.rehash(self.slots.len() * 2);
        }
        let hash = hash_parts(layer, sample);
        let off = self.arena.len() as u32;
        self.arena.extend_from_slice(layer);
        self.arena.push(0x01);
        self.arena.extend_from_slice(sample);
        let key_len = (layer.len() + 1 + sample.len()) as u32;

        let mut pos = (hash & self.mask) as usize;
        loop {
            if self.slots[pos].is_empty() {
                self.slots[pos] = Slot {
                    hash,
                    key_off: off,
                    key_len,
                    owner_seq: owner.seq,
                    owner_byte_start: owner.byte_start,
                };
                self.len += 1;
                self.order.push(pos as u32);
                return;
            }
            pos = (pos + 1) & self.mask as usize;
        }
    }

    fn rehash(&mut self, new_cap: usize) {
        let mut new_slots = Vec::with_capacity(new_cap);
        new_slots.resize(new_cap, Slot::default());
        let new_mask = (new_cap - 1) as u64;
        let mut new_order = Vec::with_capacity(self.order.len());
        for &idx in self.order.iter() {
            let old = self.slots[idx as usize];
            let mut pos = (old.hash & new_mask) as usize;
            loop {
                if new_slots[pos].is_empty() {
                    new_slots[pos] = old;
                    new_order.push(pos as u32);
                    break;
                }
                pos = (pos + 1) & new_mask as usize;
            }
        }
        self.slots = new_slots;
        self.mask = new_mask;
        self.order = new_order;
    }
}

impl Default for KeyTable {
    fn default() -> Self {
        Self::new()
    }
}

pub struct SlotView<'a> {
    pub key: &'a [u8],
    pub owner: Owner,
}

fn key_matches(stored: &[u8], layer: &[u8], sample: &[u8]) -> bool {
    stored.len() == layer.len() + 1 + sample.len()
        && &stored[..layer.len()] == layer
        && stored[layer.len()] == 0x01
        && &stored[layer.len() + 1..] == sample
}

/// Deterministic streaming 64-bit hash (splitmix64 finalizer over bytes in
/// 8-byte little-endian chunks with a trailing partial block).
struct Hasher {
    state: u64,
    buf: [u8; 8],
    fill: usize,
}

impl Hasher {
    fn new() -> Self {
        Hasher {
            state: 0x9e37_79b9_7f4a_7c15,
            buf: [0; 8],
            fill: 0,
        }
    }

    fn write(&mut self, bytes: &[u8]) {
        let mut data = bytes;
        if self.fill > 0 {
            let need = 8 - self.fill;
            let take = need.min(data.len());
            self.buf[self.fill..self.fill + take].copy_from_slice(&data[..take]);
            self.fill += take;
            data = &data[take..];
            if self.fill == 8 {
                let word = u64::from_le_bytes(self.buf);
                self.state = mix(self.state ^ word);
                self.fill = 0;
            }
        }
        while data.len() >= 8 {
            let word = u64::from_le_bytes(data[..8].try_into().unwrap());
            self.state = mix(self.state ^ word);
            data = &data[8..];
        }
        if !data.is_empty() {
            self.buf[..data.len()].copy_from_slice(data);
            self.fill = data.len();
        }
    }

    fn finish(self) -> u64 {
        if self.fill > 0 {
            let mut word_bytes = [0u8; 8];
            word_bytes[..self.fill].copy_from_slice(&self.buf[..self.fill]);
            let word = u64::from_le_bytes(word_bytes);
            mix(self.state ^ word ^ (self.fill as u64))
        } else {
            mix(self.state ^ 0x517c_c1b7_2722_0a95)
        }
    }
}

fn mix(x: u64) -> u64 {
    let mut z = x.wrapping_add(0x9e37_79b9_7f4a_7c15);
    z = (z ^ (z >> 30)).wrapping_mul(0xbf58_476d_1ce4_e5b9);
    z = (z ^ (z >> 27)).wrapping_mul(0x94d0_49bb_1331_11eb);
    z ^ (z >> 31)
}

fn hash_parts(layer: &[u8], sample: &[u8]) -> u64 {
    let mut h = Hasher::new();
    h.write(layer);
    h.write(&[0x01]);
    h.write(sample);
    h.finish()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn table_dedups_and_owners() {
        let mut t = KeyTable::new();
        let o1 = Owner {
            seq: 1,
            byte_start: 0,
        };
        t.insert(b"3", "ZK03-钻孔-00007-土样".as_bytes(), o1);
        assert_eq!(t.len(), 1);
        assert_eq!(
            t.find_owner(b"3", "ZK03-钻孔-00007-土样".as_bytes()),
            Some(o1)
        );
        assert_eq!(
            t.find_owner(b"4", "ZK03-钻孔-00007-土样".as_bytes()),
            None
        );
        assert_eq!(t.find_owner(b"3", b"other"), None);
        for i in 0..5000u32 {
            let key = format!("ZK-{i}");
            t.insert(b"1", key.as_bytes(), Owner { seq: i as u64 + 2, byte_start: i as u64 });
        }
        assert_eq!(t.len(), 5001);
        assert!(t.find_owner(b"1", b"ZK-4999").is_some());
        let view = t.slot(t.order_slots()[0]);
        assert_eq!(view.key, format!("3\x01ZK03-钻孔-00007-土样").as_bytes());
    }
}
