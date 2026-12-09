//! The split-invariant streaming adjudication kernel.
//!
//! A [`Ledger`] consumes arbitrary byte chunks through [`Ledger::feed`]
//! (collecting decisions) or [`Ledger::feed_each`] (streaming sink, used by
//! the CLI so a single very large chunk never accumulates all decisions in
//! memory).  Record framing is driven solely by LF bytes and an internal
//! pending-line buffer, so a record cut at any byte position -- including
//! inside a multi-byte UTF-8 name or the weight token -- is reassembled
//! before the verdict is made.  Feeding the same bytes under any chunk plan
//! yields the same ordered decisions and cumulative account.

use crate::decimal::Decimal;
use crate::keytable::{KeyTable, Owner};
use crate::model::{Category, Decision, Verdict};
use crate::policy::Policy;
use std::collections::BTreeMap;

pub struct Ledger {
    pub policy: Policy,
    bytes_seen: u64,
    seq_counter: u64,
    complete_records: u64,
    tail_incomplete: u64,
    accepted: u64,
    rejected: u64,
    accepted_by_layer: BTreeMap<i64, u64>,
    accepted_by_sampling_layer: BTreeMap<String, u64>,
    rejected_by_category: BTreeMap<&'static str, u64>,
    observed_layer_text: BTreeMap<String, u64>,
    keys: KeyTable,

    line_buf: Vec<u8>,
    line_start: u64,
    line_first_chunk: u64,
    line_last_chunk: u64,
}

impl Ledger {
    pub fn new(policy: Policy) -> Self {
        let mut rejected_by_category = BTreeMap::new();
        for c in Category::all() {
            rejected_by_category.insert(c.code(), 0u64);
        }
        Ledger {
            policy,
            bytes_seen: 0,
            seq_counter: 0,
            complete_records: 0,
            tail_incomplete: 0,
            accepted: 0,
            rejected: 0,
            accepted_by_layer: BTreeMap::new(),
            accepted_by_sampling_layer: BTreeMap::new(),
            rejected_by_category,
            observed_layer_text: BTreeMap::new(),
            keys: KeyTable::new(),
            line_buf: Vec::with_capacity(256),
            line_start: 0,
            line_first_chunk: 0,
            line_last_chunk: 0,
        }
    }

    pub fn bytes_seen(&self) -> u64 {
        self.bytes_seen
    }
    pub fn complete_records(&self) -> u64 {
        self.complete_records
    }
    pub fn tail_incomplete(&self) -> u64 {
        self.tail_incomplete
    }
    pub fn accepted_count(&self) -> u64 {
        self.accepted
    }
    pub fn rejected_count(&self) -> u64 {
        self.rejected
    }
    pub fn accepted_by_layer(&self) -> &BTreeMap<i64, u64> {
        &self.accepted_by_layer
    }
    pub fn accepted_by_sampling_layer(&self) -> &BTreeMap<String, u64> {
        &self.accepted_by_sampling_layer
    }
    pub fn rejected_by_category(&self) -> &BTreeMap<&'static str, u64> {
        &self.rejected_by_category
    }
    pub fn observed_layer_text(&self) -> &BTreeMap<String, u64> {
        &self.observed_layer_text
    }
    pub fn key_table(&self) -> &KeyTable {
        &self.keys
    }

    /// Feed one arbitrary chunk and collect its decisions.  Prefer
    /// [`Ledger::feed_each`] for long-running streaming consumers.
    pub fn feed(&mut self, chunk: &[u8], chunk_index: u64) -> Vec<Decision> {
        let mut decisions = Vec::new();
        self.feed_each(chunk, chunk_index, &mut |decision| decisions.push(decision));
        decisions
    }

    /// Feed one chunk and deliver every adjudicated record to `emit` as soon
    /// as its framing completes.
    pub fn feed_each<F>(&mut self, chunk: &[u8], chunk_index: u64, emit: &mut F)
    where
        F: FnMut(Decision),
    {
        if chunk.is_empty() {
            return;
        }
        let chunk_base = self.bytes_seen;
        let mut scan = 0usize;

        while scan < chunk.len() {
            match find_lf(&chunk[scan..]) {
                Some(rel) => {
                    let lf_in_chunk = scan + rel;
                    let lf_abs = chunk_base + lf_in_chunk as u64;
                    let (record_start, first_chunk) = if self.line_buf.is_empty() {
                        (chunk_base + scan as u64, chunk_index)
                    } else {
                        (self.line_start, self.line_first_chunk)
                    };

                    let decision = if self.line_buf.is_empty() {
                        let content = &chunk[scan..lf_in_chunk];
                        self.adjudicate(
                            content,
                            record_start,
                            Some(lf_abs),
                            true,
                            first_chunk,
                            chunk_index,
                        )
                    } else {
                        self.line_buf.extend_from_slice(&chunk[scan..lf_in_chunk]);
                        let content = std::mem::take(&mut self.line_buf);
                        self.adjudicate(
                            &content,
                            record_start,
                            Some(lf_abs),
                            true,
                            first_chunk,
                            chunk_index,
                        )
                    };
                    emit(decision);

                    self.line_start = lf_abs + 1;
                    self.line_first_chunk = chunk_index;
                    self.line_last_chunk = chunk_index;
                    scan = lf_in_chunk + 1;
                }
                None => {
                    let remainder = &chunk[scan..];
                    if self.line_buf.is_empty() {
                        self.line_start = chunk_base + scan as u64;
                        self.line_first_chunk = chunk_index;
                    }
                    self.line_buf.extend_from_slice(remainder);
                    self.line_last_chunk = chunk_index;
                    scan = chunk.len();
                }
            }
        }

        self.bytes_seen = self.bytes_seen.saturating_add(chunk.len() as u64);
    }

    /// Flush an unterminated trailing fragment at end of stream and collect
    /// the tail decision.
    pub fn finish(&mut self) -> Vec<Decision> {
        let mut decisions = Vec::new();
        self.finish_each(&mut |decision| decisions.push(decision));
        decisions
    }

    /// Streaming variant of [`Ledger::finish`].
    pub fn finish_each<F>(&mut self, emit: &mut F)
    where
        F: FnMut(Decision),
    {
        if !self.line_buf.is_empty() {
            let start = self.line_start;
            let first = self.line_first_chunk;
            let last = self.line_last_chunk;
            let content = std::mem::take(&mut self.line_buf);
            let decision = self.adjudicate(&content, start, None, false, first, last);
            emit(decision);
        }
    }

    #[allow(clippy::too_many_arguments)]
    fn adjudicate(
        &mut self,
        line: &[u8],
        byte_start: u64,
        newline_offset: Option<u64>,
        terminated: bool,
        chunk_first: u64,
        chunk_last: u64,
    ) -> Decision {
        self.seq_counter += 1;
        let seq = self.seq_counter;
        if terminated {
            self.complete_records += 1;
        }

        let empty: &[u8] = &[];
        let fields = first_five_fields(line);
        let layer_bytes = fields[0].unwrap_or(empty);
        let sample_bytes = fields[1].unwrap_or(empty);
        let repeat_bytes = fields[2].unwrap_or(empty);
        let weight_bytes = fields[3].unwrap_or(empty);
        let flag_bytes = fields[4].unwrap_or(empty);

        let layer_text = String::from_utf8_lossy(layer_bytes).into_owned();
        let sample = String::from_utf8_lossy(sample_bytes).into_owned();
        let weight_text = String::from_utf8_lossy(weight_bytes).into_owned();
        let flag_text = String::from_utf8_lossy(flag_bytes).into_owned();
        let repeat = parse_i64_ascii(repeat_bytes);
        let layer = parse_i64_ascii(layer_bytes);

        *self.observed_layer_text.entry(layer_text.clone()).or_insert(0) += 1;

        let layer_valid = layer
            .map(|v| self.policy.layer_min <= v && v <= self.policy.layer_max)
            .unwrap_or(false);
        let weight_decimal = Decimal::parse(weight_bytes);
        let weight_valid = weight_decimal
            .as_ref()
            .map(|d| d.is_positive() && d.cmp_decimal(&self.policy.weight_max) != std::cmp::Ordering::Greater)
            .unwrap_or(false);
        let flag_ok = !self.policy.require_valid_flag || flag_bytes == b"1";

        let mut category: Option<Category> = None;
        let mut verdict = Verdict::Accepted;
        let mut owner: Option<Owner> = None;
        let mut sampling_layer: Option<String> = None;

        if !terminated {
            category = Some(Category::CrossBlockIncomplete);
            verdict = Verdict::Rejected;
            self.tail_incomplete += 1;
        } else if !layer_valid {
            category = Some(Category::LayerOutOfRange);
            verdict = Verdict::Rejected;
        } else if !weight_valid {
            category = Some(Category::InvalidWeight);
            verdict = Verdict::Rejected;
        } else if !flag_ok {
            category = Some(Category::InvalidFlag);
            verdict = Verdict::Rejected;
        } else if let Some(existing) = self.keys.find_owner(layer_bytes, sample_bytes) {
            category = Some(Category::DuplicateNumber);
            verdict = Verdict::Rejected;
            owner = Some(existing);
        } else {
            let layer_value = layer.unwrap_or(self.policy.layer_min);
            let sl = self.policy.sampling_layer(repeat.unwrap_or(0));
            sampling_layer = Some(sl.clone());
            self.keys.insert(
                layer_bytes,
                sample_bytes,
                Owner {
                    seq,
                    byte_start,
                },
            );
            self.accepted += 1;
            *self.accepted_by_layer.entry(layer_value).or_insert(0) += 1;
            *self.accepted_by_sampling_layer.entry(sl).or_insert(0) += 1;
        }

        if verdict == Verdict::Rejected {
            self.rejected += 1;
            if let Some(cat) = category {
                *self
                    .rejected_by_category
                    .entry(cat.code())
                    .or_insert(0) += 1;
            }
        }

        let byte_end = newline_offset.unwrap_or_else(|| byte_start + line.len() as u64);
        Decision {
            seq,
            terminated,
            verdict,
            category,
            byte_start,
            byte_end,
            newline_offset,
            layer_text,
            layer,
            sample,
            repeat,
            weight_text,
            flag_text,
            sampling_layer,
            owner_seq: owner.map(|o| o.seq),
            owner_byte_start: owner.map(|o| o.byte_start),
            chunk_first,
            chunk_last,
        }
    }
}

fn find_lf(haystack: &[u8]) -> Option<usize> {
    haystack.iter().position(|&b| b == b'\n')
}

/// Return references to the first five tab-separated fields.
fn first_five_fields(line: &[u8]) -> [Option<&[u8]>; 5] {
    let mut result: [Option<&[u8]>; 5] = [None; 5];
    for (idx, field) in line.split(|b| *b == b'\t').enumerate().take(5) {
        result[idx] = Some(field);
    }
    result
}

/// Strict ASCII signed integer (`[+-]?[0-9]+`); no whitespace/underscores.
pub fn parse_i64_ascii(bytes: &[u8]) -> Option<i64> {
    if bytes.is_empty() {
        return None;
    }
    let (negative, digits) = match bytes[0] {
        b'+' => (false, &bytes[1..]),
        b'-' => (true, &bytes[1..]),
        b'0'..=b'9' => (false, bytes),
        _ => return None,
    };
    if digits.is_empty() || digits.iter().any(|b| !b.is_ascii_digit()) {
        return None;
    }
    let mut value: i64 = 0;
    for &b in digits {
        value = value.checked_mul(10)?.checked_add(i64::from(b - b'0'))?;
    }
    if negative {
        value.checked_neg()
    } else {
        Some(value)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn policy() -> Policy {
        Policy::parse(
            "layer_min = 1\nlayer_max = 12\nweight_max = 10.000\n\
             require_valid_flag = 1\nduplicate_key = layer_sample\nsampling_group_size = 3\n",
        )
        .unwrap()
    }

    fn run_chunks(data: &[u8], chunks: &[&[u8]]) -> (Vec<Decision>, Ledger) {
        let mut ledger = Ledger::new(policy());
        let mut all = Vec::new();
        for (i, chunk) in chunks.iter().enumerate() {
            all.extend(ledger.feed(chunk, i as u64));
        }
        all.extend(ledger.finish());
        assert_eq!(ledger.bytes_seen(), data.len() as u64);
        (all, ledger)
    }

    #[test]
    fn byte_wise_matches_whole() {
        let data = b"3\tZK03-\xe9\x92\xbb\xe5\xad\x94-00007-\xe5\x9c\x9f\xe6\xa0\xb7\t1\t0.800\t1\t0.100\t-1.200\n\
                     3\tZK03-\xe9\x92\xbb\xe5\xad\x94-00007-\xe5\x9c\x9f\xe6\xa0\xb7\t2\t0.800\t1\t1.100\n\
                     0\tZK00-x\t1\t1.000\t1\t1.0\n\
                     4\tZK04-w\t1\t0\t1\t1.0\n";
        let whole_chunks: Vec<&[u8]> = vec![data];
        let byte_chunks: Vec<&[u8]> = data.iter().map(std::slice::from_ref).collect();
        let (d_whole, l_whole) = run_chunks(data, &whole_chunks);
        let (d_byte, l_byte) = run_chunks(data, &byte_chunks);
        assert_eq!(d_whole.len(), d_byte.len());
        for (a, b) in d_whole.iter().zip(d_byte.iter()) {
            assert_eq!(a.category, b.category);
            assert_eq!(a.verdict.code(), b.verdict.code());
            assert_eq!(a.byte_start, b.byte_start);
            assert_eq!(a.byte_end, b.byte_end);
            assert_eq!(a.owner_seq, b.owner_seq);
        }
        assert_eq!(l_whole.accepted_count(), l_byte.accepted_count());
        assert_eq!(l_whole.rejected_count(), l_byte.rejected_count());
        assert_eq!(l_whole.rejected_by_category(), l_byte.rejected_by_category());
        let cats: Vec<Option<Category>> = d_whole.iter().map(|d| d.category).collect();
        assert_eq!(
            cats,
            vec![None, Some(Category::DuplicateNumber), Some(Category::LayerOutOfRange), Some(Category::InvalidWeight)]
        );
    }

    #[test]
    fn trailing_fragment_is_cross_block_with_start() {
        let data = b"1\tZK01-a\t1\t1.000\t1\t1.0\n11\tZK11-\xe9\x9d\x99\xe6\x8e\xa2\t8\t0.228\t1\t9406";
        let mut ledger = Ledger::new(policy());
        let mut decisions = ledger.feed(data, 0);
        decisions.extend(ledger.finish());
        assert_eq!(decisions.len(), 2);
        let tail = &decisions[1];
        assert_eq!(tail.category, Some(Category::CrossBlockIncomplete));
        assert!(!tail.terminated);
        assert_eq!(tail.byte_start, (b"1\tZK01-a\t1\t1.000\t1\t1.0\n".len()) as u64);
        assert_eq!(tail.byte_end, data.len() as u64);
        assert_eq!(ledger.tail_incomplete(), 1);
        assert_eq!(ledger.complete_records(), 1);
    }

    #[test]
    fn split_inside_multibyte_name_is_reassembled() {
        let line = "8\tZK08-钻孔-00008-多字节名称中间切分测试-岩土勘察剖面\t1\t0.375\t1\t8.888\n";
        let data = line.as_bytes();
        for cut in 1..data.len() {
            let mut ledger = Ledger::new(policy());
            let mut d = ledger.feed(&data[..cut], 0);
            d.extend(ledger.feed(&data[cut..], 1));
            d.extend(ledger.finish());
            assert_eq!(d.len(), 1, "cut {cut}");
            assert!(d[0].is_accepted(), "cut {cut} -> {:?}", d[0].category);
            assert_eq!(d[0].sample, "ZK08-钻孔-00008-多字节名称中间切分测试-岩土勘察剖面");
        }
    }

    #[test]
    fn flag_zero_is_rejected_with_category() {
        let data = b"9\tZK09-flag\t1\t1.000\t0\t1.0\n";
        let mut ledger = Ledger::new(policy());
        let mut decisions = ledger.feed(data, 0);
        decisions.extend(ledger.finish());
        assert_eq!(decisions.len(), 1);
        assert_eq!(decisions[0].category, Some(Category::InvalidFlag));
        assert_eq!(decisions[0].verdict, Verdict::Rejected);
    }

    #[test]
    fn sink_emits_same_decisions_as_collect() {
        let data = b"1\tZK01-a\t1\t1.0\t1\t1.0\n1\tZK01-a\t2\t1.0\t1\t2.0\n";
        let mut collected = Ledger::new(policy());
        let mut got = collected.feed(data, 0);
        got.extend(collected.finish());

        let mut streamed = Ledger::new(policy());
        let mut emitted = Vec::new();
        streamed.feed_each(data, 0, &mut |d| emitted.push(d));
        streamed.finish_each(&mut |d| emitted.push(d));
        assert_eq!(emitted.len(), got.len());
        for (a, b) in got.iter().zip(emitted.iter()) {
            assert_eq!(a.category, b.category);
            assert_eq!(a.byte_start, b.byte_start);
        }
    }
}
