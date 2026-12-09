use std::collections::BTreeSet;
use std::fmt;

pub const EVENTS_HEADER: &str = "GSB-EVENTS-V1";
pub const AUDIT_HEADER: &str = "GSB-AUDIT-V1";
pub const PROTECTION_HEADER: &str = "GSB-PROTECTION-V1";
pub const READ_TRACE_HEADER: &str = "GSB-READ-TRACE-V1";
pub const REPORT_HEADER: &str = "GSB-REPORT-V1";

#[derive(Clone, Debug, Eq, PartialEq)]
pub enum Event {
    Version {
        seq: u64,
        version: u64,
        draft: u64,
        glyph: u64,
        parent: Option<u64>,
        advance: u64,
        outline: String,
        kerning: String,
        point_count: usize,
    },
    KerningRef {
        seq: u64,
        source: u64,
        targets: BTreeSet<u64>,
    },
    ProofRef {
        seq: u64,
        source: u64,
        targets: BTreeSet<u64>,
    },
    ProofWithdraw {
        seq: u64,
        source: u64,
    },
    DraftRetract {
        seq: u64,
        draft: u64,
    },
    DraftMerge {
        seq: u64,
        from: u64,
        to: u64,
    },
}

impl Event {
    pub fn seq(&self) -> u64 {
        match self {
            Event::Version { seq, .. }
            | Event::KerningRef { seq, .. }
            | Event::ProofRef { seq, .. }
            | Event::ProofWithdraw { seq, .. }
            | Event::DraftRetract { seq, .. }
            | Event::DraftMerge { seq, .. } => *seq,
        }
    }

    pub fn type_name(&self) -> &'static str {
        match self {
            Event::Version { .. } => "E",
            Event::KerningRef { .. } => "K",
            Event::ProofRef { .. } => "P",
            Event::ProofWithdraw { .. } => "W",
            Event::DraftRetract { .. } => "R",
            Event::DraftMerge { .. } => "M",
        }
    }

    pub fn to_line(&self) -> String {
        match self {
            Event::Version {
                seq,
                version,
                draft,
                glyph,
                parent,
                advance,
                outline,
                kerning,
                point_count,
            } => format!(
                "E\t{}\t{}\t{}\t{}\t{}\t{}\t{}\t{}\t{}",
                seq,
                version,
                draft,
                glyph,
                parent.map_or_else(|| "-".to_string(), |v| v.to_string()),
                advance,
                outline,
                kerning,
                point_count
            ),
            Event::KerningRef {
                seq,
                source,
                targets,
            } => {
                format!("K\t{}\t{}\t{}", seq, source, format_targets(targets))
            }
            Event::ProofRef {
                seq,
                source,
                targets,
            } => {
                format!("P\t{}\t{}\t{}", seq, source, format_targets(targets))
            }
            Event::ProofWithdraw { seq, source } => format!("W\t{}\t{}", seq, source),
            Event::DraftRetract { seq, draft } => format!("R\t{}\t{}", seq, draft),
            Event::DraftMerge { seq, from, to } => format!("M\t{}\t{}\t{}", seq, from, to),
        }
    }
}

fn format_targets(targets: &BTreeSet<u64>) -> String {
    if targets.is_empty() {
        "-".to_string()
    } else {
        targets
            .iter()
            .map(u64::to_string)
            .collect::<Vec<_>>()
            .join(",")
    }
}

pub fn parse_events_text(text: &str) -> Result<Vec<Event>, String> {
    let mut lines = text.lines();
    let header = lines
        .next()
        .ok_or_else(|| "empty event stream".to_string())?;
    if header.trim_end_matches('\r') != EVENTS_HEADER {
        return Err(format!("expected {EVENTS_HEADER}, got {header}"));
    }
    let mut events = Vec::new();
    let mut last_seq = None;
    for (idx, raw) in lines.enumerate() {
        let line_no = idx + 2;
        let line = raw.trim_end_matches('\r');
        if line.is_empty() || line.starts_with('#') {
            continue;
        }
        let parts: Vec<&str> = line.split('\t').collect();
        let event = parse_event(&parts, line_no)?;
        if let Some(prev) = last_seq {
            if event.seq() < prev {
                return Err(format!(
                    "line {line_no}: event sequence regressed from {prev} to {}",
                    event.seq()
                ));
            }
        }
        last_seq = Some(event.seq());
        events.push(event);
    }
    Ok(events)
}

fn parse_event(parts: &[&str], line_no: usize) -> Result<Event, String> {
    let bad = |why: &str| format!("line {line_no}: {why}");
    match parts.first().copied() {
        Some("E") if parts.len() == 10 => {
            let seq = parse_u64(parts[1]).map_err(|e| bad(&e))?;
            let version = parse_u64(parts[2]).map_err(|e| bad(&e))?;
            let draft = parse_u64(parts[3]).map_err(|e| bad(&e))?;
            let glyph = parse_u64(parts[4]).map_err(|e| bad(&e))?;
            let parent = if parts[5] == "-" {
                None
            } else {
                Some(parse_u64(parts[5]).map_err(|e| bad(&e))?)
            };
            let advance = parse_u64(parts[6]).map_err(|e| bad(&e))?;
            let outline = parts[7].to_string();
            let kerning = parts[8].to_string();
            let point_count = parse_usize(parts[9]).map_err(|e| bad(&e))?;
            let counted = outline_pairs(&outline);
            if counted != point_count {
                return Err(bad(&format!(
                    "point count {point_count} does not match outline pairs {counted}"
                )));
            }
            Ok(Event::Version {
                seq,
                version,
                draft,
                glyph,
                parent,
                advance,
                outline,
                kerning,
                point_count,
            })
        }
        Some("K") if parts.len() == 4 => Ok(Event::KerningRef {
            seq: parse_u64(parts[1]).map_err(|e| bad(&e))?,
            source: parse_u64(parts[2]).map_err(|e| bad(&e))?,
            targets: parse_targets(parts[3], line_no)?,
        }),
        Some("P") if parts.len() == 4 => Ok(Event::ProofRef {
            seq: parse_u64(parts[1]).map_err(|e| bad(&e))?,
            source: parse_u64(parts[2]).map_err(|e| bad(&e))?,
            targets: parse_targets(parts[3], line_no)?,
        }),
        Some("W") if parts.len() == 3 => Ok(Event::ProofWithdraw {
            seq: parse_u64(parts[1]).map_err(|e| bad(&e))?,
            source: parse_u64(parts[2]).map_err(|e| bad(&e))?,
        }),
        Some("R") if parts.len() == 3 => Ok(Event::DraftRetract {
            seq: parse_u64(parts[1]).map_err(|e| bad(&e))?,
            draft: parse_u64(parts[2]).map_err(|e| bad(&e))?,
        }),
        Some("M") if parts.len() == 4 => Ok(Event::DraftMerge {
            seq: parse_u64(parts[1]).map_err(|e| bad(&e))?,
            from: parse_u64(parts[2]).map_err(|e| bad(&e))?,
            to: parse_u64(parts[3]).map_err(|e| bad(&e))?,
        }),
        Some(other) => Err(bad(&format!(
            "unknown event type {other:?} or wrong field count {}",
            parts.len()
        ))),
        None => Err(bad("empty event")),
    }
}

fn parse_targets(text: &str, line_no: usize) -> Result<BTreeSet<u64>, String> {
    if text == "-" || text.is_empty() {
        return Ok(BTreeSet::new());
    }
    let mut out = BTreeSet::new();
    for token in text.split(',') {
        if token.is_empty() {
            return Err(format!("line {line_no}: empty target in list"));
        }
        out.insert(
            token
                .parse::<u64>()
                .map_err(|_| format!("line {line_no}: invalid target {token}"))?,
        );
    }
    Ok(out)
}

fn parse_u64(text: &str) -> Result<u64, String> {
    text.parse::<u64>()
        .map_err(|_| format!("invalid integer {text:?}"))
}

fn parse_usize(text: &str) -> Result<usize, String> {
    text.parse::<usize>()
        .map_err(|_| format!("invalid integer {text:?}"))
}

pub fn outline_pairs(outline: &str) -> usize {
    if outline.trim().is_empty() || outline == "-" {
        0
    } else {
        outline.split(',').count()
    }
}

pub fn kerning_pairs(kerning: &str) -> usize {
    if kerning.trim().is_empty() || kerning == "-" {
        0
    } else {
        kerning.split(',').count()
    }
}

/// Stable encoding estimate used by both baseline and post-GC measurements.
/// It intentionally counts only the retained glyph payload, not the audit log.
pub fn format_content_bytes(point_count: usize, kerning_pair_count: usize) -> usize {
    let kp = kerning_pair_count.max(1);
    108 + 4 * point_count + 12 * (kp - 1)
}

pub fn parse_content_bytes(point_count: usize, kerning_pair_count: usize) -> usize {
    format_content_bytes(point_count, kerning_pair_count)
}

/// Small deterministic hash.  No process-randomized hasher is used.
pub fn stable_hash64(bytes: &[u8]) -> u64 {
    let mut hash = 0xcbf29ce484222325u64;
    for b in bytes {
        hash ^= *b as u64;
        hash = hash.wrapping_mul(0x100000001b3);
    }
    hash
}

#[derive(Clone, Copy, Debug, Eq, PartialEq, Ord, PartialOrd)]
pub enum Verdict {
    Reachable,
    ReferenceProtected,
    Reclaimed,
}

impl Verdict {
    pub fn as_str(self) -> &'static str {
        match self {
            Verdict::Reachable => "reachable",
            Verdict::ReferenceProtected => "reference-protected",
            Verdict::Reclaimed => "reclaimed",
        }
    }

    pub fn action(self) -> &'static str {
        match self {
            Verdict::Reachable => "keep-reachable",
            Verdict::ReferenceProtected => "keep-protected",
            Verdict::Reclaimed => "reclaim",
        }
    }

    pub fn protected(self) -> bool {
        self != Verdict::Reclaimed
    }
}

#[derive(Clone, Debug, Eq, PartialEq)]
pub struct GlyphVersion {
    pub version: u64,
    pub draft: u64,
    pub glyph: u64,
    pub parent: Option<u64>,
    pub advance: u64,
    pub outline: String,
    pub kerning: String,
    pub point_count: usize,
    pub kerning_pair_count: usize,
    pub content_hash: u64,
    pub kerning_hash: u64,
    pub content_bytes: usize,
}

impl GlyphVersion {
    #[allow(clippy::too_many_arguments)]
    pub fn new(
        version: u64,
        draft: u64,
        glyph: u64,
        parent: Option<u64>,
        advance: u64,
        outline: String,
        kerning: String,
        point_count: usize,
    ) -> Self {
        let kerning_pair_count = kerning_pairs(&kerning);
        let content_hash = stable_hash64(outline.as_bytes());
        let kerning_hash = stable_hash64(kerning.as_bytes());
        let content_bytes = format_content_bytes(point_count, kerning_pair_count);
        Self {
            version,
            draft,
            glyph,
            parent,
            advance,
            outline,
            kerning,
            point_count,
            kerning_pair_count,
            content_hash,
            kerning_hash,
            content_bytes,
        }
    }

    pub fn logical_bytes(&self) -> usize {
        // Header, table entry, ids, flags, hashes, and the two payload strings.
        80 + self.outline.len() + self.kerning.len()
    }
}

#[derive(Clone, Debug, Eq, PartialEq)]
pub struct AuditEntry {
    pub round: u64,
    pub version: u64,
    pub draft: u64,
    pub glyph: u64,
    pub parent: Option<u64>,
    pub draft_head: u64,
    pub draft_active: bool,
    pub merged_into: Option<u64>,
    pub retracted: bool,
    pub is_head: bool,
    pub kerning_sources: BTreeSet<u64>,
    pub proof_sources: BTreeSet<u64>,
    pub verdict: Verdict,
    pub content_hash: u64,
    pub kerning_hash: u64,
    pub advance: u64,
    pub content_bytes: usize,
    pub reclaimed: bool,
}

impl AuditEntry {
    pub fn to_line(&self) -> String {
        format!(
            "A\t{}\t{}\t{}\t{}\t{}\t{}\t{}\t{}\t{}\t{}\t{}\t{}\t{}\t{}\t{}\t{}\t{}\t{}\t{}",
            self.round,
            self.version,
            self.draft,
            self.glyph,
            opt(self.parent),
            self.draft_head,
            u8b(self.draft_active),
            opt(self.merged_into),
            u8b(self.retracted),
            u8b(self.is_head),
            sources(&self.kerning_sources),
            sources(&self.proof_sources),
            self.verdict.as_str(),
            self.verdict.action(),
            self.content_hash,
            self.kerning_hash,
            self.advance,
            self.content_bytes,
            u8b(self.reclaimed)
        )
    }

    pub fn audit_key(&self) -> Vec<String> {
        vec![
            self.version.to_string(),
            self.draft.to_string(),
            self.glyph.to_string(),
            opt(self.parent),
            self.draft_head.to_string(),
            u8b(self.draft_active),
            opt(self.merged_into),
            u8b(self.retracted),
            u8b(self.is_head),
            sources(&self.kerning_sources),
            sources(&self.proof_sources),
            self.verdict.as_str().to_string(),
            self.verdict.action().to_string(),
            self.content_hash.to_string(),
            self.kerning_hash.to_string(),
            self.advance.to_string(),
            self.content_bytes.to_string(),
            u8b(self.reclaimed),
        ]
    }
}

fn opt(value: Option<u64>) -> String {
    value.map_or_else(|| "-".to_string(), |v| v.to_string())
}

fn u8b(value: bool) -> String {
    if value {
        "1".to_string()
    } else {
        "0".to_string()
    }
}

pub fn sources(set: &BTreeSet<u64>) -> String {
    if set.is_empty() {
        "-".to_string()
    } else {
        set.iter().map(u64::to_string).collect::<Vec<_>>().join(",")
    }
}

#[derive(Clone, Debug, Default, Eq, PartialEq)]
pub struct ProtectionLedger {
    pub relations: Vec<(char, u64, u64)>,
    pub versions: Vec<AuditEntry>,
}

impl ProtectionLedger {
    pub fn to_text(&self) -> String {
        let mut out = String::new();
        out.push_str(PROTECTION_HEADER);
        out.push('\n');
        out.push_str(
            "# R|kind|source|target  V|version|draft|verdict|content_hash|kerning_hash|advance|content_bytes\n",
        );
        for (kind, source, target) in &self.relations {
            out.push_str(&format!("R\t{}\t{}\t{}\n", kind, source, target));
        }
        for entry in &self.versions {
            out.push_str(&format!(
                "V\t{}\t{}\t{}\t{}\t{}\t{}\t{}\n",
                entry.version,
                entry.draft,
                entry.verdict.as_str(),
                entry.content_hash,
                entry.kerning_hash,
                entry.advance,
                entry.content_bytes
            ));
        }
        out
    }
}

impl fmt::Display for Verdict {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(self.as_str())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn content_size_matches_reference_shape() {
        assert_eq!(format_content_bytes(6, 3), 156);
        assert_eq!(format_content_bytes(7, 3), 160);
        assert_eq!(format_content_bytes(9, 1), 144);
        assert_eq!(format_content_bytes(5, 1), 128);
    }

    #[test]
    fn event_line_round_trip() {
        let e = Event::Version {
            seq: 0,
            version: 0,
            draft: 0,
            glyph: 7,
            parent: None,
            advance: 500,
            outline: "1:2,3:4".to_string(),
            kerning: "2:-3".to_string(),
            point_count: 2,
        };
        let text = format!("{}\n{}\n", EVENTS_HEADER, e.to_line());
        let parsed = parse_events_text(&text).unwrap();
        assert_eq!(parsed, vec![e]);
    }
}
