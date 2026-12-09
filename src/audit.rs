use std::collections::{BTreeMap, BTreeSet};
use std::fs;
use std::path::Path;

use crate::closure::{replay_events, ClosureResult};
use crate::generator::SplitMix64;
use crate::model::{
    parse_events_text, sources, AuditEntry, Event, Verdict, AUDIT_HEADER, PROTECTION_HEADER,
};

#[derive(Clone, Debug, Default, Eq, PartialEq)]
pub struct AuditVerification {
    pub requested: usize,
    pub checked: usize,
    pub consistent: usize,
    pub all_checked: usize,
    pub all_consistent: usize,
    pub mismatches: Vec<u64>,
}

impl AuditVerification {
    pub fn report(&self) -> String {
        format!(
            "GSB-REPORT-V1\nrequested={}\nchecked={}\nconsistent={}\nall_checked={}\nall_consistent={}\nmismatches={}\n",
            self.requested,
            self.checked,
            self.consistent,
            self.all_checked,
            self.all_consistent,
            if self.mismatches.is_empty() {
                String::new()
            } else {
                self.mismatches
                    .iter()
                    .map(u64::to_string)
                    .collect::<Vec<_>>()
                    .join(",")
            }
        )
    }

    pub fn passed(&self) -> bool {
        self.checked == self.requested
            && self.consistent == self.checked
            && self.all_consistent == self.all_checked
            && self.mismatches.is_empty()
    }
}

#[derive(Clone, Debug, Default, Eq, PartialEq)]
pub struct ProtectionVerification {
    pub relation_checked: usize,
    pub relation_consistent: usize,
    pub version_checked: usize,
    pub version_consistent: usize,
    pub mismatches: Vec<String>,
}

impl ProtectionVerification {
    pub fn passed(&self) -> bool {
        self.relation_checked == self.relation_consistent
            && self.version_checked == self.version_consistent
            && self.mismatches.is_empty()
    }
}

pub fn parse_audit_text(text: &str) -> Result<Vec<AuditEntry>, String> {
    let mut lines = text.lines();
    let header = lines.next().ok_or_else(|| "empty audit file".to_string())?;
    if header.trim_end_matches('\r') != AUDIT_HEADER {
        return Err(format!("expected {AUDIT_HEADER}, got {header}"));
    }
    let mut entries = Vec::new();
    for (index, raw) in lines.enumerate() {
        let line_no = index + 2;
        let line = raw.trim_end_matches('\r');
        if line.is_empty() || line.starts_with('#') {
            continue;
        }
        let parts: Vec<&str> = line.split('\t').collect();
        if parts.len() != 20 || parts[0] != "A" {
            return Err(format!(
                "audit line {line_no}: expected 20 A fields, got {}",
                parts.len()
            ));
        }
        entries.push(parse_audit_line(&parts, line_no)?);
    }
    Ok(entries)
}

fn parse_audit_line(parts: &[&str], line_no: usize) -> Result<AuditEntry, String> {
    let bad = |what: &str| format!("audit line {line_no}: {what}");
    let round = u(parts[1]).map_err(|e| bad(&e))?;
    let version = u(parts[2]).map_err(|e| bad(&e))?;
    let draft = u(parts[3]).map_err(|e| bad(&e))?;
    let glyph = u(parts[4]).map_err(|e| bad(&e))?;
    let parent = optional_u(parts[5]).map_err(|e| bad(&e))?;
    let draft_head = u(parts[6]).map_err(|e| bad(&e))?;
    let draft_active = boolean(parts[7]).map_err(|e| bad(&e))?;
    let merged_into = optional_u(parts[8]).map_err(|e| bad(&e))?;
    let retracted = boolean(parts[9]).map_err(|e| bad(&e))?;
    let is_head = boolean(parts[10]).map_err(|e| bad(&e))?;
    let kerning_sources = parse_sources(parts[11]).map_err(|e| bad(&e))?;
    let proof_sources = parse_sources(parts[12]).map_err(|e| bad(&e))?;
    let verdict = match parts[13] {
        "reachable" => Verdict::Reachable,
        "reference-protected" => Verdict::ReferenceProtected,
        "reclaimed" => Verdict::Reclaimed,
        other => return Err(bad(&format!("unknown verdict {other}"))),
    };
    if parts[14] != verdict.action() {
        return Err(bad(&format!(
            "action {} is inconsistent with verdict {}",
            parts[14], parts[13]
        )));
    }
    let content_hash = u(parts[15]).map_err(|e| bad(&e))?;
    let kerning_hash = u(parts[16]).map_err(|e| bad(&e))?;
    let advance = u(parts[17]).map_err(|e| bad(&e))?;
    let content_bytes = u(parts[18]).map_err(|e| bad(&e))? as usize;
    let reclaimed = boolean(parts[19]).map_err(|e| bad(&e))?;
    Ok(AuditEntry {
        round,
        version,
        draft,
        glyph,
        parent,
        draft_head,
        draft_active,
        merged_into,
        retracted,
        is_head,
        kerning_sources,
        proof_sources,
        verdict,
        content_hash,
        kerning_hash,
        advance,
        content_bytes,
        reclaimed,
    })
}

pub fn verify_audit_file(
    events_path: &Path,
    audit_path: &Path,
    sample_requested: usize,
) -> Result<AuditVerification, String> {
    let events_text = fs::read_to_string(events_path)
        .map_err(|error| format!("read {}: {error}", events_path.display()))?;
    let events = parse_events_text(&events_text)?;
    let audit_text = fs::read_to_string(audit_path)
        .map_err(|error| format!("read {}: {error}", audit_path.display()))?;
    let audit = parse_audit_text(&audit_text)?;
    verify_audit_entries(&events, &audit, sample_requested)
}

pub fn verify_audit_entries(
    events: &[Event],
    audit: &[AuditEntry],
    sample_requested: usize,
) -> Result<AuditVerification, String> {
    let round = audit.first().map(|entry| entry.round).unwrap_or(1);
    let closure = replay_events(events, round)?;
    compare_entry_sets(&closure, audit, sample_requested)
}

fn compare_entry_sets(
    closure: &ClosureResult,
    audit: &[AuditEntry],
    sample_requested: usize,
) -> Result<AuditVerification, String> {
    let expected: BTreeMap<u64, &AuditEntry> = closure
        .entries
        .iter()
        .map(|entry| (entry.version, entry))
        .collect();
    let actual: BTreeMap<u64, &AuditEntry> =
        audit.iter().map(|entry| (entry.version, entry)).collect();
    if actual.len() != audit.len() {
        return Err("audit contains duplicate version rows".to_string());
    }
    let mut all_mismatches = Vec::new();
    for version in expected.keys() {
        match (expected.get(version), actual.get(version)) {
            (Some(expected), Some(actual)) if expected == actual => {}
            _ => all_mismatches.push(*version),
        }
    }
    for version in actual.keys() {
        if !expected.contains_key(version) {
            all_mismatches.push(*version);
        }
    }
    all_mismatches.sort_unstable();

    let requested = sample_requested.min(audit.len());
    let sample_versions = deterministic_sample(audit, requested);
    let mut checked = 0usize;
    let mut consistent = 0usize;
    let mut sample_mismatches = Vec::new();
    for version in &sample_versions {
        checked += 1;
        match (expected.get(version), actual.get(version)) {
            (Some(expected), Some(actual)) if expected == actual => consistent += 1,
            _ => sample_mismatches.push(*version),
        }
    }
    if !all_mismatches.is_empty() {
        sample_mismatches.extend(all_mismatches.iter().copied());
        sample_mismatches.sort_unstable();
        sample_mismatches.dedup();
    }
    Ok(AuditVerification {
        requested,
        checked,
        consistent,
        all_checked: expected.len(),
        all_consistent: expected.len().saturating_sub(all_mismatches.len()),
        mismatches: sample_mismatches,
    })
}

fn deterministic_sample(audit: &[AuditEntry], count: usize) -> Vec<u64> {
    if count == 0 {
        return Vec::new();
    }
    if count >= audit.len() {
        return audit.iter().map(|entry| entry.version).collect();
    }
    let seed = audit
        .first()
        .map(|entry| entry.content_hash ^ (entry.version << 17))
        .unwrap_or(0);
    let mut rng = SplitMix64::new(seed);
    let mut sample = Vec::with_capacity(count);
    while sample.len() < count {
        let index = rng.range(audit.len());
        let version = audit[index].version;
        if sample.last().copied() != Some(version) && !sample.contains(&version) {
            sample.push(version);
        }
    }
    sample
}

#[derive(Clone, Debug, Default, Eq, PartialEq)]
pub struct ParsedProtection {
    pub relations: Vec<(char, u64, u64)>,
    pub versions: Vec<AuditEntry>,
}

pub fn parse_protection_text(text: &str) -> Result<ParsedProtection, String> {
    let mut lines = text.lines();
    let header = lines
        .next()
        .ok_or_else(|| "empty protection ledger".to_string())?;
    if header.trim_end_matches('\r') != PROTECTION_HEADER {
        return Err(format!("expected {PROTECTION_HEADER}, got {header}"));
    }
    let mut relations = Vec::new();
    let mut versions = Vec::new();
    for (index, raw) in lines.enumerate() {
        let line_no = index + 2;
        let line = raw.trim_end_matches('\r');
        if line.is_empty() || line.starts_with('#') {
            continue;
        }
        let parts: Vec<&str> = line.split('\t').collect();
        match parts.first().copied() {
            Some("R") if parts.len() == 4 => {
                let kind = match parts[1] {
                    "K" => 'K',
                    "P" => 'P',
                    other => {
                        return Err(format!("protection line {line_no}: unknown kind {other}"))
                    }
                };
                relations.push((
                    kind,
                    u(parts[2]).map_err(|e| format!("line {line_no}: {e}"))?,
                    u(parts[3]).map_err(|e| format!("line {line_no}: {e}"))?,
                ));
            }
            Some("V") if parts.len() == 8 => {
                let version = u(parts[1]).map_err(|e| format!("line {line_no}: {e}"))?;
                let draft = u(parts[2]).map_err(|e| format!("line {line_no}: {e}"))?;
                let verdict = match parts[3] {
                    "reachable" => Verdict::Reachable,
                    "reference-protected" => Verdict::ReferenceProtected,
                    other => {
                        return Err(format!(
                            "protection line {line_no}: unknown verdict {other}"
                        ))
                    }
                };
                let content_hash = u(parts[4]).map_err(|e| format!("line {line_no}: {e}"))?;
                let kerning_hash = u(parts[5]).map_err(|e| format!("line {line_no}: {e}"))?;
                let advance = u(parts[6]).map_err(|e| format!("line {line_no}: {e}"))?;
                let content_bytes =
                    u(parts[7]).map_err(|e| format!("line {line_no}: {e}"))? as usize;
                versions.push(AuditEntry {
                    round: 1,
                    version,
                    draft,
                    glyph: 0,
                    parent: None,
                    draft_head: 0,
                    draft_active: false,
                    merged_into: None,
                    retracted: false,
                    is_head: false,
                    kerning_sources: BTreeSet::new(),
                    proof_sources: BTreeSet::new(),
                    verdict,
                    content_hash,
                    kerning_hash,
                    advance,
                    content_bytes,
                    reclaimed: false,
                });
            }
            _ => {
                return Err(format!(
                    "protection line {line_no}: malformed row with {} fields",
                    parts.len()
                ))
            }
        }
    }
    Ok(ParsedProtection {
        relations,
        versions,
    })
}

pub fn verify_protection_file(
    events_path: &Path,
    protection_path: &Path,
) -> Result<ProtectionVerification, String> {
    let events_text = fs::read_to_string(events_path)
        .map_err(|error| format!("read {}: {error}", events_path.display()))?;
    let events = parse_events_text(&events_text)?;
    let protection_text = fs::read_to_string(protection_path)
        .map_err(|error| format!("read {}: {error}", protection_path.display()))?;
    let parsed = parse_protection_text(&protection_text)?;
    let closure = replay_events(&events, 1)?;
    verify_protection_entries(&closure, &parsed)
}

fn verify_protection_entries(
    closure: &ClosureResult,
    parsed: &ParsedProtection,
) -> Result<ProtectionVerification, String> {
    let expected_relations = closure.ledger.relations.clone();
    let mut actual_relations = parsed.relations.clone();
    actual_relations.sort_unstable_by(|a, b| a.0.cmp(&b.0).then(a.1.cmp(&b.1)).then(a.2.cmp(&b.2)));
    let mut mismatches = Vec::new();
    let relation_checked = expected_relations.len().max(actual_relations.len());
    let relation_consistent = if expected_relations == actual_relations {
        relation_checked
    } else {
        expected_relations
            .iter()
            .zip(actual_relations.iter())
            .filter(|(a, b)| a == b)
            .count()
    };
    if expected_relations != actual_relations {
        mismatches.push("relation-set".to_string());
    }
    let expected_versions: BTreeMap<u64, &AuditEntry> = closure
        .ledger
        .versions
        .iter()
        .map(|entry| (entry.version, entry))
        .collect();
    let mut actual_versions: BTreeMap<u64, &AuditEntry> = BTreeMap::new();
    for entry in &parsed.versions {
        if actual_versions.insert(entry.version, entry).is_some() {
            mismatches.push(format!("duplicate-version-{}", entry.version));
        }
    }
    let version_checked = expected_versions.len().max(actual_versions.len());
    let mut version_consistent = 0usize;
    for (version, expected) in &expected_versions {
        let actual = match actual_versions.get(version) {
            Some(actual) => actual,
            None => {
                mismatches.push(format!("missing-version-{version}"));
                continue;
            }
        };
        if expected.draft == actual.draft
            && expected.verdict == actual.verdict
            && expected.content_hash == actual.content_hash
            && expected.kerning_hash == actual.kerning_hash
            && expected.advance == actual.advance
            && expected.content_bytes == actual.content_bytes
        {
            version_consistent += 1;
        } else {
            mismatches.push(format!("version-{version}"));
        }
    }
    for version in actual_versions.keys() {
        if !expected_versions.contains_key(version) {
            mismatches.push(format!("unexpected-version-{version}"));
        }
    }
    mismatches.sort();
    mismatches.dedup();
    Ok(ProtectionVerification {
        relation_checked,
        relation_consistent,
        version_checked,
        version_consistent,
        mismatches,
    })
}

pub fn compare_audits(left: &[AuditEntry], right: &[AuditEntry]) -> usize {
    let left_map: BTreeMap<u64, &AuditEntry> =
        left.iter().map(|entry| (entry.version, entry)).collect();
    let right_map: BTreeMap<u64, &AuditEntry> =
        right.iter().map(|entry| (entry.version, entry)).collect();
    let mut differences = 0usize;
    for version in left_map.keys().chain(right_map.keys()) {
        match (left_map.get(version), right_map.get(version)) {
            (Some(a), Some(b)) if a == b => {}
            _ => differences += 1,
        }
    }
    differences
}

pub fn protection_line_count(ledger: &crate::model::ProtectionLedger) -> (usize, usize) {
    (ledger.relations.len(), ledger.versions.len())
}

fn u(text: &str) -> Result<u64, String> {
    text.parse::<u64>()
        .map_err(|_| format!("invalid integer {text:?}"))
}

fn optional_u(text: &str) -> Result<Option<u64>, String> {
    if text == "-" {
        Ok(None)
    } else {
        u(text).map(Some)
    }
}

fn boolean(text: &str) -> Result<bool, String> {
    match text {
        "0" => Ok(false),
        "1" => Ok(true),
        other => Err(format!("invalid boolean {other:?}")),
    }
}

fn parse_sources(text: &str) -> Result<BTreeSet<u64>, String> {
    if text == "-" || text.is_empty() {
        return Ok(BTreeSet::new());
    }
    let mut out = BTreeSet::new();
    for token in text.split(',') {
        out.insert(u(token)?);
    }
    Ok(out)
}

pub fn sources_string(values: &BTreeSet<u64>) -> String {
    sources(values)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::closure::audit_text;
    use crate::model::Event;

    fn event(seq: u64, version: u64, draft: u64) -> Event {
        Event::Version {
            seq,
            version,
            draft,
            glyph: version,
            parent: None,
            advance: 500,
            outline: "1:2,3:4,5:6".to_string(),
            kerning: "4:1".to_string(),
            point_count: 3,
        }
    }

    #[test]
    fn audit_round_trip_and_verification() {
        let events = vec![
            event(0, 0, 0),
            event(1, 1, 1),
            Event::DraftRetract { seq: 2, draft: 1 },
        ];
        let closure = replay_events(&events, 1).unwrap();
        let text = audit_text(&closure.entries);
        let parsed = parse_audit_text(&text).unwrap();
        assert_eq!(parsed, closure.entries);
        let verification = verify_audit_entries(&events, &parsed, 2).unwrap();
        assert!(verification.passed());
    }

    #[test]
    fn tampering_is_detected() {
        let events = vec![event(0, 0, 0)];
        let mut closure = replay_events(&events, 1).unwrap();
        closure.entries[0].verdict = Verdict::Reclaimed;
        closure.entries[0].reclaimed = true;
        let verification = verify_audit_entries(&events, &closure.entries, 1).unwrap();
        assert!(!verification.passed());
    }
}
