use std::collections::{BTreeMap, BTreeSet};
use std::fs;
use std::sync::{Arc, RwLock};

use crate::model::{sources, AuditEntry, Event, GlyphVersion, ProtectionLedger, Verdict};

#[derive(Clone, Debug)]
struct DraftState {
    head: u64,
    active: bool,
    merged_into: Option<u64>,
    retracted: bool,
}

#[derive(Debug, Default)]
struct Inner {
    versions: BTreeMap<u64, Arc<GlyphVersion>>,
    drafts: BTreeMap<u64, DraftState>,
    kerning: BTreeMap<u64, BTreeSet<u64>>,
    proofs: BTreeMap<u64, BTreeSet<u64>>,
    kerning_targets: BTreeMap<u64, BTreeSet<u64>>,
    proof_targets: BTreeMap<u64, BTreeSet<u64>>,
    archived: BTreeMap<u64, AuditEntry>,
    round: u64,
}

impl Inner {
    fn set_kerning_source(&mut self, source: u64, targets: BTreeSet<u64>) {
        if let Some(old) = self.kerning.remove(&source) {
            for target in old {
                if let Some(set) = self.kerning_targets.get_mut(&target) {
                    set.remove(&source);
                    if set.is_empty() {
                        self.kerning_targets.remove(&target);
                    }
                }
            }
        }
        for target in &targets {
            self.kerning_targets
                .entry(*target)
                .or_default()
                .insert(source);
        }
        if !targets.is_empty() {
            self.kerning.insert(source, targets);
        }
    }

    fn set_proof_source(&mut self, source: u64, targets: BTreeSet<u64>) {
        if let Some(old) = self.proofs.remove(&source) {
            for target in old {
                if let Some(set) = self.proof_targets.get_mut(&target) {
                    set.remove(&source);
                    if set.is_empty() {
                        self.proof_targets.remove(&target);
                    }
                }
            }
        }
        for target in &targets {
            self.proof_targets
                .entry(*target)
                .or_default()
                .insert(source);
        }
        if !targets.is_empty() {
            self.proofs.insert(source, targets);
        }
    }

    fn withdraw_proof_source(&mut self, source: u64) {
        self.set_proof_source(source, BTreeSet::new());
    }

    fn is_protected_locked(&self, version: &GlyphVersion) -> bool {
        if self.kerning_targets.contains_key(&version.version)
            || self.proof_targets.contains_key(&version.version)
        {
            return true;
        }
        match self.drafts.get(&version.draft) {
            Some(draft) => {
                draft.head == version.version
                    && draft.active
                    && !draft.retracted
                    && draft.merged_into.is_none()
            }
            None => false,
        }
    }

    fn verdict_locked(&self, version: &GlyphVersion) -> Verdict {
        if self.kerning_targets.contains_key(&version.version)
            || self.proof_targets.contains_key(&version.version)
        {
            Verdict::ReferenceProtected
        } else if let Some(draft) = self.drafts.get(&version.draft) {
            if draft.head == version.version
                && draft.active
                && !draft.retracted
                && draft.merged_into.is_none()
            {
                Verdict::Reachable
            } else {
                Verdict::Reclaimed
            }
        } else {
            Verdict::Reclaimed
        }
    }

    fn entry_locked(&self, version: &GlyphVersion, round: u64) -> Result<AuditEntry, String> {
        let draft = self.drafts.get(&version.draft).ok_or_else(|| {
            format!(
                "missing draft {} for version {}",
                version.draft, version.version
            )
        })?;
        let verdict = self.verdict_locked(version);
        Ok(AuditEntry {
            round,
            version: version.version,
            draft: version.draft,
            glyph: version.glyph,
            parent: version.parent,
            draft_head: draft.head,
            draft_active: draft.active,
            merged_into: draft.merged_into,
            retracted: draft.retracted,
            is_head: draft.head == version.version,
            kerning_sources: self
                .kerning_targets
                .get(&version.version)
                .cloned()
                .unwrap_or_default(),
            proof_sources: self
                .proof_targets
                .get(&version.version)
                .cloned()
                .unwrap_or_default(),
            verdict,
            content_hash: version.content_hash,
            kerning_hash: version.kerning_hash,
            advance: version.advance,
            content_bytes: version.content_bytes,
            reclaimed: !verdict.protected(),
        })
    }

    fn refresh_archive_draft(&mut self, draft_id: u64) {
        if self.archived.is_empty() {
            return;
        }
        let draft = match self.drafts.get(&draft_id).cloned() {
            Some(draft) => draft,
            None => return,
        };
        for entry in self.archived.values_mut() {
            if entry.draft == draft_id {
                entry.draft_head = draft.head;
                entry.draft_active = draft.active;
                entry.merged_into = draft.merged_into;
                entry.retracted = draft.retracted;
                entry.is_head = draft.head == entry.version;
                entry.verdict = if self.kerning_targets.contains_key(&entry.version)
                    || self.proof_targets.contains_key(&entry.version)
                {
                    Verdict::ReferenceProtected
                } else if entry.is_head
                    && draft.active
                    && !draft.retracted
                    && draft.merged_into.is_none()
                {
                    Verdict::Reachable
                } else {
                    Verdict::Reclaimed
                };
                entry.reclaimed = !entry.verdict.protected();
            }
        }
    }
}

#[derive(Clone, Debug)]
pub struct Store {
    inner: Arc<RwLock<Inner>>,
}

#[derive(Clone, Debug, Eq, PartialEq)]
pub struct StoreStats {
    pub occupied_versions: u64,
    pub logical_bytes: u64,
    pub resident_bytes: u64,
}

impl StoreStats {
    pub fn bytes_per_occupied_version(&self) -> f64 {
        if self.occupied_versions == 0 {
            0.0
        } else {
            self.logical_bytes as f64 / self.occupied_versions as f64
        }
    }

    pub fn report(&self, label: &str) -> String {
        format!(
            "GSB-REPORT-V1\nlabel={}\noccupied_versions={}\nlogical_bytes={}\nresident_bytes={}\nbytes_per_occupied_version={:.6}\n",
            label,
            self.occupied_versions,
            self.logical_bytes,
            self.resident_bytes,
            self.bytes_per_occupied_version()
        )
    }
}

#[derive(Clone, Debug, Default, Eq, PartialEq)]
pub struct Readout {
    pub version: u64,
    pub glyph: u64,
    pub content_hash: u64,
    pub advance: u64,
    pub kerning_hash: u64,
}

#[derive(Clone, Debug)]
pub struct ReadSnapshot {
    values: Arc<BTreeMap<u64, Readout>>,
}

impl ReadSnapshot {
    pub fn read_batch(&self, versions: &[u64]) -> Result<Vec<Readout>, String> {
        let mut out = Vec::with_capacity(versions.len());
        for version in versions {
            let readout = self
                .values
                .get(version)
                .ok_or_else(|| format!("version {version} is not in the protected snapshot"))?;
            out.push(readout.clone());
        }
        Ok(out)
    }

    pub fn len(&self) -> usize {
        self.values.len()
    }

    pub fn is_empty(&self) -> bool {
        self.values.is_empty()
    }
}

impl Readout {
    pub fn to_token(&self) -> String {
        format!(
            "{}:{}:{}:{}:{}",
            self.version, self.glyph, self.content_hash, self.advance, self.kerning_hash
        )
    }
}

#[derive(Clone, Debug, Default)]
pub struct GcOutcome {
    pub removed: Vec<u64>,
    pub residual_orphans: usize,
    pub before_occupied: u64,
    pub after_occupied: u64,
    pub before_logical_bytes: u64,
    pub after_logical_bytes: u64,
}

impl Store {
    pub fn new() -> Self {
        Self {
            inner: Arc::new(RwLock::new(Inner::default())),
        }
    }

    pub fn from_events(events: &[Event]) -> Result<Self, String> {
        let store = Self::new();
        for event in events {
            store.apply(event.clone())?;
        }
        Ok(store)
    }

    pub fn apply(&self, event: Event) -> Result<(), String> {
        let mut inner = self
            .inner
            .write()
            .map_err(|_| "store write lock poisoned".to_string())?;
        match event {
            Event::Version {
                version,
                draft,
                glyph,
                parent,
                advance,
                outline,
                kerning,
                point_count,
                ..
            } => {
                let record = Arc::new(GlyphVersion::new(
                    version,
                    draft,
                    glyph,
                    parent,
                    advance,
                    outline,
                    kerning,
                    point_count,
                ));
                inner.versions.insert(version, record);
                let draft_state = inner.drafts.entry(draft).or_insert_with(|| DraftState {
                    head: version,
                    active: true,
                    merged_into: None,
                    retracted: false,
                });
                draft_state.head = version;
                inner.refresh_archive_draft(draft);
            }
            Event::KerningRef {
                source, targets, ..
            } => {
                inner.set_kerning_source(source, targets);
                inner.refresh_archive_all_refs();
            }
            Event::ProofRef {
                source, targets, ..
            } => {
                inner.set_proof_source(source, targets);
                inner.refresh_archive_all_refs();
            }
            Event::ProofWithdraw { source, .. } => {
                inner.withdraw_proof_source(source);
                inner.refresh_archive_all_refs();
            }
            Event::DraftRetract { draft, .. } => {
                if let Some(state) = inner.drafts.get_mut(&draft) {
                    state.active = false;
                    state.retracted = true;
                }
                inner.refresh_archive_draft(draft);
            }
            Event::DraftMerge { from, to, .. } => {
                if let Some(state) = inner.drafts.get_mut(&from) {
                    state.active = false;
                    state.merged_into = Some(to);
                }
                inner.drafts.entry(to).or_insert_with(|| DraftState {
                    head: to,
                    active: true,
                    merged_into: None,
                    retracted: false,
                });
                inner.refresh_archive_draft(from);
                inner.refresh_archive_draft(to);
            }
        }
        Ok(())
    }

    pub fn read(&self, version: u64) -> Result<Readout, String> {
        let inner = self
            .inner
            .read()
            .map_err(|_| "store read lock poisoned".to_string())?;
        let record = inner
            .versions
            .get(&version)
            .ok_or_else(|| format!("version {version} is not resident"))?;
        Ok(Readout {
            version: record.version,
            glyph: record.glyph,
            content_hash: record.content_hash,
            advance: record.advance,
            kerning_hash: record.kerning_hash,
        })
    }

    pub fn read_batch(&self, versions: &[u64]) -> Result<Vec<Readout>, String> {
        let inner = self
            .inner
            .read()
            .map_err(|_| "store read lock poisoned".to_string())?;
        let mut out = Vec::with_capacity(versions.len());
        for version in versions {
            let record = inner
                .versions
                .get(version)
                .ok_or_else(|| format!("version {version} is not resident"))?;
            out.push(Readout {
                version: record.version,
                glyph: record.glyph,
                content_hash: record.content_hash,
                advance: record.advance,
                kerning_hash: record.kerning_hash,
            });
        }
        Ok(out)
    }

    pub fn occupied_versions(&self) -> Result<u64, String> {
        let inner = self
            .inner
            .read()
            .map_err(|_| "store read lock poisoned".to_string())?;
        Ok(inner.versions.len() as u64)
    }

    pub fn set_round(&self, round: u64) -> Result<(), String> {
        let mut inner = self
            .inner
            .write()
            .map_err(|_| "store write lock poisoned".to_string())?;
        inner.round = round;
        Ok(())
    }

    pub fn round(&self) -> Result<u64, String> {
        let inner = self
            .inner
            .read()
            .map_err(|_| "store read lock poisoned".to_string())?;
        Ok(inner.round)
    }

    pub fn stats(&self) -> Result<StoreStats, String> {
        let inner = self
            .inner
            .read()
            .map_err(|_| "store read lock poisoned".to_string())?;
        let logical_bytes = inner
            .versions
            .values()
            .map(|record| record.logical_bytes() as u64)
            .sum();
        Ok(StoreStats {
            occupied_versions: inner.versions.len() as u64,
            logical_bytes,
            resident_bytes: resident_bytes(),
        })
    }

    pub fn full_audit_entries(&self, round: u64) -> Result<Vec<AuditEntry>, String> {
        let inner = self
            .inner
            .read()
            .map_err(|_| "store read lock poisoned".to_string())?;
        let mut entries = Vec::with_capacity(inner.versions.len() + inner.archived.len());
        for entry in inner.archived.values() {
            let mut entry = entry.clone();
            entry.round = round;
            entries.push(entry);
        }
        for record in inner.versions.values() {
            entries.push(inner.entry_locked(record, round)?);
        }
        entries.sort_unstable_by_key(|entry| entry.version);
        Ok(entries)
    }

    pub fn live_audit_entries(&self, round: u64) -> Result<Vec<AuditEntry>, String> {
        let inner = self
            .inner
            .read()
            .map_err(|_| "store read lock poisoned".to_string())?;
        inner
            .versions
            .values()
            .map(|record| inner.entry_locked(record, round))
            .collect()
    }

    pub fn protection(&self, round: u64) -> Result<ProtectionLedger, String> {
        let inner = self
            .inner
            .read()
            .map_err(|_| "store read lock poisoned".to_string())?;
        let mut relations = Vec::new();
        for (source, targets) in &inner.kerning {
            for target in targets {
                relations.push(('K', *source, *target));
            }
        }
        for (source, targets) in &inner.proofs {
            for target in targets {
                relations.push(('P', *source, *target));
            }
        }
        relations.sort_unstable_by(|a, b| a.0.cmp(&b.0).then(a.1.cmp(&b.1)).then(a.2.cmp(&b.2)));
        let mut versions = Vec::new();
        for record in inner.versions.values() {
            let entry = inner.entry_locked(record, round)?;
            if entry.verdict.protected() {
                versions.push(entry);
            }
        }
        Ok(ProtectionLedger {
            relations,
            versions,
        })
    }

    pub fn protected_ids(&self) -> Result<BTreeSet<u64>, String> {
        let inner = self
            .inner
            .read()
            .map_err(|_| "store read lock poisoned".to_string())?;
        Ok(inner
            .versions
            .values()
            .filter(|record| inner.is_protected_locked(record))
            .map(|record| record.version)
            .collect())
    }

    pub fn protected_snapshot(&self) -> Result<ReadSnapshot, String> {
        let inner = self
            .inner
            .read()
            .map_err(|_| "store read lock poisoned".to_string())?;
        let mut values = BTreeMap::new();
        for record in inner.versions.values() {
            if inner.is_protected_locked(record) {
                values.insert(
                    record.version,
                    Readout {
                        version: record.version,
                        glyph: record.glyph,
                        content_hash: record.content_hash,
                        advance: record.advance,
                        kerning_hash: record.kerning_hash,
                    },
                );
            }
        }
        Ok(ReadSnapshot {
            values: Arc::new(values),
        })
    }

    pub fn orphan_ids(&self) -> Result<BTreeSet<u64>, String> {
        let inner = self
            .inner
            .read()
            .map_err(|_| "store read lock poisoned".to_string())?;
        Ok(inner
            .versions
            .values()
            .filter(|record| !inner.is_protected_locked(record))
            .map(|record| record.version)
            .collect())
    }

    pub fn gc(&self, batch_size: usize, round: u64) -> Result<GcOutcome, String> {
        let batch = batch_size.max(1);
        let before_stats = self.stats()?;
        let candidates = {
            let inner = self
                .inner
                .read()
                .map_err(|_| "store read lock poisoned".to_string())?;
            inner
                .versions
                .values()
                .filter(|record| !inner.is_protected_locked(record))
                .map(|record| record.version)
                .collect::<Vec<_>>()
        };
        let mut removed = Vec::with_capacity(candidates.len());
        let mut cursor = 0usize;
        while cursor < candidates.len() {
            let end = (cursor + batch).min(candidates.len());
            {
                let mut inner = self
                    .inner
                    .write()
                    .map_err(|_| "store write lock poisoned".to_string())?;
                inner.round = round;
                for version in &candidates[cursor..end] {
                    let should_remove = match inner.versions.get(version) {
                        Some(record) => !inner.is_protected_locked(record),
                        None => false,
                    };
                    if !should_remove {
                        continue;
                    }
                    if let Some(record) = inner.versions.get(version) {
                        let entry = inner.entry_locked(record, round)?;
                        inner.archived.insert(*version, entry);
                    }
                    if inner.versions.remove(version).is_some() {
                        removed.push(*version);
                    }
                }
            }
            cursor = end;
            std::thread::yield_now();
        }
        let after_stats = self.stats()?;
        let residual_orphans = self.orphan_ids()?.len();
        Ok(GcOutcome {
            removed,
            residual_orphans,
            before_occupied: before_stats.occupied_versions,
            after_occupied: after_stats.occupied_versions,
            before_logical_bytes: before_stats.logical_bytes,
            after_logical_bytes: after_stats.logical_bytes,
        })
    }

    pub fn check_protected_readouts(
        &self,
        entries: &[AuditEntry],
    ) -> Result<(usize, usize), String> {
        let mut missing = 0usize;
        let mut mismatched = 0usize;
        for entry in entries.iter().filter(|entry| entry.verdict.protected()) {
            match self.read(entry.version) {
                Ok(readout) => {
                    if readout.glyph != entry.glyph
                        || readout.content_hash != entry.content_hash
                        || readout.advance != entry.advance
                        || readout.kerning_hash != entry.kerning_hash
                    {
                        mismatched += 1;
                    }
                }
                Err(_) => missing += 1,
            }
        }
        Ok((missing, mismatched))
    }
}

impl Default for Store {
    fn default() -> Self {
        Self::new()
    }
}

impl Inner {
    fn refresh_archive_all_refs(&mut self) {
        if self.archived.is_empty() {
            return;
        }
        let entries: Vec<u64> = self.archived.keys().copied().collect();
        for version in entries {
            let ks = self
                .kerning_targets
                .get(&version)
                .cloned()
                .unwrap_or_default();
            let ps = self
                .proof_targets
                .get(&version)
                .cloned()
                .unwrap_or_default();
            let draft = self.archived[&version].draft;
            let head = self.drafts.get(&draft).map(|d| d.head);
            if let Some(entry) = self.archived.get_mut(&version) {
                entry.kerning_sources = ks;
                entry.proof_sources = ps;
                if let Some(head) = head {
                    entry.draft_head = head;
                    entry.is_head = head == version;
                }
                entry.verdict =
                    if !entry.kerning_sources.is_empty() || !entry.proof_sources.is_empty() {
                        Verdict::ReferenceProtected
                    } else if entry.is_head
                        && entry.draft_active
                        && !entry.retracted
                        && entry.merged_into.is_none()
                    {
                        Verdict::Reachable
                    } else {
                        Verdict::Reclaimed
                    };
                entry.reclaimed = !entry.verdict.protected();
            }
        }
    }
}

fn resident_bytes() -> u64 {
    if let Ok(statm) = fs::read_to_string("/proc/self/statm") {
        let mut parts = statm.split_whitespace();
        let _size = parts.next();
        if let Some(resident_pages) = parts.next().and_then(|value| value.parse::<u64>().ok()) {
            return resident_pages.saturating_mul(4096);
        }
    }
    0
}

pub fn audit_mismatch_count(expected: &[AuditEntry], actual: &[AuditEntry]) -> usize {
    let expected_map: BTreeMap<u64, &AuditEntry> = expected
        .iter()
        .map(|entry| (entry.version, entry))
        .collect();
    let actual_map: BTreeMap<u64, &AuditEntry> =
        actual.iter().map(|entry| (entry.version, entry)).collect();
    let mut mismatches = 0usize;
    for version in expected_map.keys() {
        match (expected_map.get(version), actual_map.get(version)) {
            (Some(a), Some(b)) if *a == *b => {}
            _ => mismatches += 1,
        }
    }
    for version in actual_map.keys() {
        if !expected_map.contains_key(version) {
            mismatches += 1;
        }
    }
    mismatches
}

pub fn reference_account_line(kind: char, source: u64, targets: &BTreeSet<u64>) -> String {
    format!(
        "R\t{}\t{}\t{}",
        kind,
        source,
        if targets.is_empty() {
            "-".to_string()
        } else {
            targets
                .iter()
                .map(u64::to_string)
                .collect::<Vec<_>>()
                .join(",")
        }
    )
}

pub fn sources_text(values: &BTreeSet<u64>) -> String {
    sources(values)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::closure::replay_events;

    fn version(seq: u64, version: u64, draft: u64, parent: Option<u64>) -> Event {
        Event::Version {
            seq,
            version,
            draft,
            glyph: version,
            parent,
            advance: 500,
            outline: "1:2,3:4,5:6".to_string(),
            kerning: "9:-1".to_string(),
            point_count: 3,
        }
    }

    #[test]
    fn store_matches_independent_closure() {
        let events = vec![
            version(0, 0, 0, None),
            version(1, 1, 1, None),
            version(2, 2, 2, None),
            Event::ProofRef {
                seq: 3,
                source: 77,
                targets: BTreeSet::from([0, 1]),
            },
            Event::DraftRetract { seq: 4, draft: 2 },
        ];
        let closure = replay_events(&events, 1).unwrap();
        let store = Store::from_events(&events).unwrap();
        let actual = store.live_audit_entries(1).unwrap();
        assert_eq!(audit_mismatch_count(&closure.entries, &actual), 0);
        assert_eq!(closure.protected_ids, store.protected_ids().unwrap());
    }

    #[test]
    fn gc_reclaims_only_orphans_and_keeps_reads_consistent() {
        let events = vec![
            version(0, 0, 0, None),
            version(1, 1, 1, None),
            version(2, 2, 2, None),
            Event::KerningRef {
                seq: 3,
                source: 10,
                targets: BTreeSet::from([1]),
            },
            Event::DraftRetract { seq: 4, draft: 2 },
            Event::DraftRetract { seq: 5, draft: 0 },
        ];
        let closure = replay_events(&events, 1).unwrap();
        let store = Store::from_events(&events).unwrap();
        let read_before = store.read(1).unwrap();
        let outcome = store.gc(1, 1).unwrap();
        assert_eq!(outcome.residual_orphans, 0);
        assert_eq!(store.read(1).unwrap(), read_before);
        assert!(store.read(2).is_err());
        assert!(store.read(0).is_err());
        assert_eq!(outcome.removed.len(), closure.orphan_ids.len());
        assert_eq!(store.protected_ids().unwrap(), closure.protected_ids);
    }
}
