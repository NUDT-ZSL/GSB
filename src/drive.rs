//! Chunking schemes and per-block timing helpers.
//!
//! The kernel is agnostic to how bytes are split; this module provides the
//! deterministic splitting plans used by the CLI and the verification
//! matrix: byte-at-a-time, whole-file, half-record, adversarial record
//! middle / weight-field cuts, and burst-large blocks.

use std::time::Instant;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Scheme {
    Whole,
    Byte,
    HalfRecord,
    MiddleCuts,
    WeightCuts,
    BurstLarge,
    FixedBlock,
    CustomCuts,
}

impl Scheme {
    pub fn parse(name: &str) -> Option<Scheme> {
        match name {
            "whole" | "block-whole" => Some(Scheme::Whole),
            "byte" | "bytewise" | "逐字节" => Some(Scheme::Byte),
            "half" | "half-record" | "半条" => Some(Scheme::HalfRecord),
            "middle" | "middle-cuts" | "record-middle" | "记录中部" => Some(Scheme::MiddleCuts),
            "weight" | "weight-cuts" | "weight-field" | "权重切断" => Some(Scheme::WeightCuts),
            "burst" | "burst-large" | "突发大块" => Some(Scheme::BurstLarge),
            "fixed" | "block" | "stream" => Some(Scheme::FixedBlock),
            "cuts" | "custom" => Some(Scheme::CustomCuts),
            _ => None,
        }
    }

    pub fn code(self) -> &'static str {
        match self {
            Scheme::Whole => "whole",
            Scheme::Byte => "byte",
            Scheme::HalfRecord => "half-record",
            Scheme::MiddleCuts => "middle-cuts",
            Scheme::WeightCuts => "weight-cuts",
            Scheme::BurstLarge => "burst-large",
            Scheme::FixedBlock => "fixed-block",
            Scheme::CustomCuts => "custom-cuts",
        }
    }

    /// Whether per-block latency samples should be retained.  The byte plan
    /// has tens of millions of blocks and only aggregate throughput matters.
    pub fn sample_block_latency(self) -> bool {
        !matches!(self, Scheme::Byte)
    }
}

/// A contiguous chunk range `[start, end)` into the input byte stream.
#[derive(Clone, Copy, Debug)]
pub struct ChunkRange {
    pub start: usize,
    pub end: usize,
}

impl ChunkRange {
    pub fn slice<'a>(&self, data: &'a [u8]) -> &'a [u8] {
        &data[self.start..self.end]
    }
}

/// Build the ordered, gap-free chunk ranges for a line-aware scheme.
pub fn plan_ranges(data: &[u8], scheme: Scheme, fixed_block: usize, cuts: &[u64]) -> Vec<ChunkRange> {
    match scheme {
        Scheme::Whole => vec![ChunkRange {
            start: 0,
            end: data.len(),
        }],
        Scheme::FixedBlock => {
            let size = fixed_block.max(1);
            let mut ranges = Vec::new();
            let mut start = 0;
            while start < data.len() {
                let end = (start + size).min(data.len());
                ranges.push(ChunkRange { start, end });
                start = end;
            }
            ranges
        }
        Scheme::CustomCuts => {
            let mut ends: Vec<usize> = cuts.iter().map(|c| *c as usize).collect();
            ends.retain(|e| *e > 0 && *e <= data.len());
            ends.sort_unstable();
            ends.dedup();
            let mut ranges = Vec::new();
            let mut start = 0usize;
            for end in ends {
                if end > start {
                    ranges.push(ChunkRange { start, end });
                    start = end;
                }
            }
            if start < data.len() {
                ranges.push(ChunkRange {
                    start,
                    end: data.len(),
                });
            }
            ranges
        }
        Scheme::Byte => (0..data.len())
            .map(|i| ChunkRange {
                start: i,
                end: i + 1,
            })
            .collect(),
        Scheme::HalfRecord | Scheme::MiddleCuts | Scheme::WeightCuts | Scheme::BurstLarge => {
            let mut boundaries = Vec::new();
            let mut line_start = 0usize;
            let mut i = 0usize;
            while i < data.len() {
                if data[i] == b'\n' {
                    let line_end_content = i; // LF offset
                    let line_after_lf = i + 1;
                    match scheme {
                        Scheme::HalfRecord | Scheme::MiddleCuts => {
                            let len = line_end_content - line_start;
                            if len >= 2 {
                                let mid = line_start + len / 2;
                                if mid > line_start && mid < line_end_content {
                                    boundaries.push(mid);
                                }
                            }
                        }
                        Scheme::WeightCuts => {
                            if let Some(cut) = weight_field_cut(data, line_start, line_end_content) {
                                boundaries.push(cut);
                            } else {
                                let len = line_end_content - line_start;
                                if len >= 2 {
                                    let mid = line_start + len / 2;
                                    if mid > line_start && mid < line_end_content {
                                        boundaries.push(mid);
                                    }
                                }
                            }
                        }
                        Scheme::BurstLarge => {}
                        _ => {}
                    }
                    boundaries.push(line_after_lf);
                    line_start = line_after_lf;
                    i = line_after_lf;
                    continue;
                }
                i += 1;
            }
            // Unterminated tail.
            if line_start < data.len() {
                match scheme {
                    Scheme::HalfRecord | Scheme::MiddleCuts => {
                        let len = data.len() - line_start;
                        if len >= 2 {
                            let mid = line_start + len / 2;
                            if mid > line_start && mid < data.len() {
                                boundaries.push(mid);
                            }
                        }
                    }
                    Scheme::WeightCuts => {
                        if let Some(cut) = weight_field_cut(data, line_start, data.len()) {
                            boundaries.push(cut);
                        }
                    }
                    _ => {}
                }
                boundaries.push(data.len());
            }

            if scheme == Scheme::BurstLarge {
                return burst_ranges(data.len());
            }

            boundaries.sort_unstable();
            boundaries.dedup();
            let mut ranges = Vec::new();
            let mut start = 0usize;
            for end in boundaries {
                if end > start && end <= data.len() {
                    ranges.push(ChunkRange { start, end });
                    start = end;
                }
            }
            if start < data.len() {
                ranges.push(ChunkRange {
                    start,
                    end: data.len(),
                });
            }
            ranges
        }
    }
}

/// Locate a cut inside the 4th tab-separated field (the extraction weight).
fn weight_field_cut(data: &[u8], line_start: usize, line_end: usize) -> Option<usize> {
    let line = &data[line_start..line_end];
    let mut field_index = 0usize;
    let mut field_start = 0usize;
    for (idx, &b) in line.iter().enumerate() {
        if b == b'\t' {
            if field_index == 3 {
                // Weight field spans [field_start, idx) relative to line.
                let ws = line_start + field_start;
                let we = line_start + idx;
                let len = we - ws;
                if len >= 1 {
                    return Some(ws + len / 2);
                }
                return None;
            }
            field_index += 1;
            field_start = idx + 1;
        }
    }
    if field_index == 3 {
        let ws = line_start + field_start;
        let we = line_end;
        let len = we - ws;
        if len >= 1 {
            return Some(ws + len / 2);
        }
    }
    None
}

/// Deterministic burst-large block schedule: mostly 64KiB..~4MiB blocks
/// with periodic 8MiB bursts.  No randomness / external state.
fn burst_ranges(total: usize) -> Vec<ChunkRange> {
    let mut ranges = Vec::new();
    let mut start = 0usize;
    let mut lcg: u64 = 0x1234_5678_9abc_def0;
    let mut block_index = 0u64;
    while start < total {
        lcg = lcg.wrapping_mul(6364_1362_2384_6257_101).wrapping_add(1442_6950_4088_807);
        let span = if block_index % 13 == 12 {
            (8 << 20).min(total - start)
        } else {
            let jitter = (lcg >> 33) % (4 << 20);
            (1 << 16) + jitter as usize
        };
        let end = (start + span).min(total);
        ranges.push(ChunkRange { start, end });
        start = end;
        block_index += 1;
    }
    ranges
}

/// Per-block feed latency samples and aggregate timing.
#[derive(Debug)]
pub struct BlockTiming {
    pub samples_ns: Vec<u64>,
    pub total_block_ns: u64,
    pub chunks: u64,
    pub started: Instant,
    pub elapsed_ns: u64,
}

impl BlockTiming {
    pub fn start() -> Self {
        BlockTiming {
            started: Instant::now(),
            samples_ns: Vec::new(),
            total_block_ns: 0,
            chunks: 0,
            elapsed_ns: 0,
        }
    }

    pub fn record(&mut self, feed_ns: u64, sample: bool) {
        self.chunks += 1;
        self.total_block_ns = self.total_block_ns.saturating_add(feed_ns);
        if sample {
            self.samples_ns.push(feed_ns);
        }
    }

    pub fn finish(&mut self) {
        self.elapsed_ns = self.started.elapsed().as_nanos() as u64;
    }

    pub fn percentile_ns(&self, p: f64) -> u64 {
        if self.samples_ns.is_empty() {
            return 0;
        }
        let mut sorted = self.samples_ns.clone();
        sorted.sort_unstable();
        let n = sorted.len();
        let idx = ((p * n as f64).ceil() as usize).saturating_sub(1).min(n - 1);
        sorted[idx]
    }

    pub fn max_ns(&self) -> u64 {
        self.samples_ns.iter().copied().max().unwrap_or(0)
    }
}

/// Peak resident set size in KiB from `/proc/self/status` (Linux).
pub fn peak_rss_kb() -> u64 {
    if let Ok(status) = std::fs::read_to_string("/proc/self/status") {
        for line in status.lines() {
            if let Some(rest) = line.strip_prefix("VmHWM:") {
                let num = rest.trim().split_whitespace().next().unwrap_or("0");
                return num.parse().unwrap_or(0);
            }
        }
    }
    0
}

/// Parse a cut-offset plan file: one unsigned byte end-offset per line,
/// `#` comments and blank lines allowed.
pub fn read_cuts(path: &str) -> Result<Vec<u64>, String> {
    let text = std::fs::read_to_string(path).map_err(|e| format!("read cuts {path}: {e}"))?;
    let mut cuts = Vec::new();
    for (i, raw) in text.lines().enumerate() {
        let line = raw.trim();
        if line.is_empty() || line.starts_with('#') {
            continue;
        }
        let value: u64 = line
            .parse()
            .map_err(|e| format!("invalid cut at line {}: {line} ({e})", i + 1))?;
        cuts.push(value);
    }
    Ok(cuts)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn plans_cover_stream_without_gap() {
        let data = b"a\tb\t1\t1.0\t1\t x\ny\tz\t2\t2.0\t1\t y\nlast-no-newline";
        for scheme in [
            Scheme::Whole,
            Scheme::Byte,
            Scheme::HalfRecord,
            Scheme::MiddleCuts,
            Scheme::WeightCuts,
            Scheme::BurstLarge,
            Scheme::FixedBlock,
        ] {
            let ranges = plan_ranges(data, scheme, 7, &[]);
            assert!(!ranges.is_empty(), "{scheme:?}");
            assert_eq!(ranges[0].start, 0, "{scheme:?}");
            assert_eq!(ranges.last().unwrap().end, data.len(), "{scheme:?}");
            for w in ranges.windows(2) {
                assert_eq!(w[0].end, w[1].start, "{scheme:?}");
            }
        }
    }

    #[test]
    fn weight_cut_lands_inside_weight_token() {
        let data = b"3\tZK-x\t5\t5.015\t1\t7493\n";
        let ranges = plan_ranges(data, Scheme::WeightCuts, 1 << 20, &[]);
        // There should be a boundary inside `5.015` (weight field).
        let weight_start = data
            .iter()
            .enumerate()
            .position(|(i, &b)| b == b'5' && data[i..].starts_with(b"5.015"))
            .unwrap();
        let cut_inside = ranges.iter().any(|r| r.start >= weight_start && r.start < weight_start + 5);
        assert!(cut_inside, "ranges={ranges:?}");
    }
}
