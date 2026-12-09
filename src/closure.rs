use std::collections::{BTreeMap, BTreeSet};

use crate::model::{AuditEntry, Event, GlyphVersion, ProtectionLedger, Verdict, AUDIT_HEADER};

#[derive(Clone, Debug, Default)]
struct ReplayVersion {
    draft: u64,
    glyph: u64,
    parent: Option<u64>,
    advance: u64,
    content_hash: u64,
    kerning_hash: u64,
    content_bytes: usize,
}

#[derive(Clone, Debug)]
struct ReplayDraft {
    head: u64,
    active: bool,
    merged_into: Option<u64>,
    retracted: bool,
}

#[derive(Debug, Default)]
struct ReplayState {
    versions: BTreeMap<u64, ReplayVersion>,
    drafts: BTreeMap<u64, ReplayDraft>,
    kerning: BTreeMap<u64, BTreeSet<u64>>,
    proofs: BTreeMap<u64, BTreeSet<u64>>,
}

impl ReplayState {
    fn apply(&mut self, event: &Event) -> Result<(), String> {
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
                let record = GlyphVersion::new(
                    *version,
                    *draft,
                    *glyph,
                    *parent,
                    *advance,
                    outline.clone(),
                    kerning.clone(),
                    *point_count,
                );
                self.versions.insert(
                    *version,
                    ReplayVersion {
                        draft: *draft,
                        glyph: *glyph,
                        parent: *parent,
                        advance: *advance,
                        content_hash: record.content_hash,
                        kerning_hash: record.kerning_hash,
                        content_bytes: record.content_bytes,
                    },
                );
                let draft_state = self.drafts.entry(*draft).or_insert_with(|| ReplayDraft {
                    head: *version,
                    active: true,
                    merged_into: None,
                    retracted: false,
                });
                draft_state.head = *version;
            }
            Event::KerningRef {
                source, targets, ..
            } => {
                self.kerning.insert(*source, targets.clone());
            }
            Event::ProofRef {
                source, targets, ..
            } => {
                self.proofs.insert(*source, targets.clone());
            }
            Event::ProofWithdraw { source, .. } => {
                self.proofs.remove(source);
            }
            Event::DraftRetract { draft, .. } => {
                if let Some(state) = self.drafts.get_mut(draft) {
                    state.active = false;
                    state.retracted = true;
                }
            }
            Event::DraftMerge { from, to, .. } => {
                if let Some(state) = self.drafts.get_mut(from) {
                    state.active = false;
                    state.merged_into = Some(*to);
                }
                self.drafts.entry(*to).or_insert_with(|| ReplayDraft {
                    head: *to,
                    active: true,
                    merged_into: None,
                    retracted: false,
                });
            }
        }
        Ok(())
    }

    fn source_maps(&self) -> (BTreeMap<u64, BTreeSet<u64>>, BTreeMap<u64, BTreeSet<u64>>) {
        let mut kerning_sources: BTreeMap<u64, BTreeSet<u64>> = BTreeMap::new();
        for (source, targets) in &self.kerning {
            for target in targets {
                kerning_sources.entry(*target).or_default().insert(*source);
            }
        }
        let mut proof_sources: BTreeMap<u64, BTreeSet<u64>> = BTreeMap::new();
        for (source, targets) in &self.proofs {
            for target in targets {
                proof_sources.entry(*target).or_default().insert(*source);
            }
        }
        (kerning_sources, proof_sources)
    }
}

#[derive(Clone, Debug)]
pub struct ClosureResult {
    pub round: u64,
    pub entries: Vec<AuditEntry>,
    pub ledger: ProtectionLedger,
    pub protected_ids: BTreeSet<u64>,
    pub orphan_ids: BTreeSet<u64>,
    pub reachable_count: usize,
    pub reference_protected_count: usize,
    pub reclaimed_count: usize,
}

impl ClosureResult {
    pub fn audit_text(&self) -> String {
        audit_text(&self.entries)
    }

    pub fn protection_text(&self) -> String {
        self.ledger.to_text()
    }
}

pub fn audit_text(entries: &[AuditEntry]) -> String {
    let mut out = String::with_capacity(entries.len().saturating_mul(210) + 256);
    out.push_str(AUDIT_HEADER);
    out.push('\n');
    out.push_str(
        "# A|round|version|draft|glyph|parent|draft_head|draft_active|merged_into|retracted|is_head|kerning_sources|proof_sources|verdict|action|content_hash|kerning_hash|advance|content_bytes|reclaimed\n",
    );
    for entry in entries {
        out.push_str(&entry.to_line());
        out.push('\n');
    }
    out
}

pub fn replay_events(events: &[Event], round: u64) -> Result<ClosureResult, String> {
    let mut state = ReplayState::default();
    for event in events {
        state.apply(event)?;
    }
    analyze_state(&state, round)
}

fn analyze_state(state: &ReplayState, round: u64) -> Result<ClosureResult, String> {
    let (kerning_sources, proof_sources) = state.source_maps();
    let mut entries = Vec::with_capacity(state.versions.len());
    let mut protected_ids = BTreeSet::new();
    let mut orphan_ids = BTreeSet::new();
    let mut reachable_count = 0usize;
    let mut reference_protected_count = 0usize;
    let mut relations = Vec::new();
    let mut ledger_versions = Vec::new();

    for (version, record) in &state.versions {
        let draft_state = state.drafts.get(&record.draft).ok_or_else(|| {
            format!(
                "version {version} refers to missing draft state {}",
                record.draft
            )
        })?;
        let is_head = draft_state.head == *version;
        let ks = kerning_sources.get(version).cloned().unwrap_or_default();
        let ps = proof_sources.get(version).cloned().unwrap_or_default();
        let verdict = if !ks.is_empty() || !ps.is_empty() {
            Verdict::ReferenceProtected
        } else if is_head && draft_state.active && !draft_state.retracted {
            Verdict::Reachable
        } else {
            Verdict::Reclaimed
        };
        match verdict {
            Verdict::ReferenceProtected => reference_protected_count += 1,
            Verdict::Reachable => reachable_count += 1,
            Verdict::Reclaimed => {}
        }
        if verdict.protected() {
            protected_ids.insert(*version);
        } else {
            orphan_ids.insert(*version);
        }
        let entry = AuditEntry {
            round,
            version: *version,
            draft: record.draft,
            glyph: record.glyph,
            parent: record.parent,
            draft_head: draft_state.head,
            draft_active: draft_state.active,
            merged_into: draft_state.merged_into,
            retracted: draft_state.retracted,
            is_head,
            kerning_sources: ks,
            proof_sources: ps,
            verdict,
            content_hash: record.content_hash,
            kerning_hash: record.kerning_hash,
            advance: record.advance,
            content_bytes: record.content_bytes,
            reclaimed: !verdict.protected(),
        };
        if verdict.protected() {
            ledger_versions.push(entry.clone());
        }
        entries.push(entry);
    }

    for (source, targets) in &state.kerning {
        for target in targets {
            relations.push(('K', *source, *target));
        }
    }
    for (source, targets) in &state.proofs {
        for target in targets {
            relations.push(('P', *source, *target));
        }
    }
    relations.sort_unstable_by(|a, b| {
        let kind = a.0.cmp(&b.0);
        kind.then(a.1.cmp(&b.1)).then(a.2.cmp(&b.2))
    });

    let reclaimed_count = orphan_ids.len();
    Ok(ClosureResult {
        round,
        entries,
        ledger: ProtectionLedger {
            relations,
            versions: ledger_versions,
        },
        protected_ids,
        orphan_ids,
        reachable_count,
        reference_protected_count,
        reclaimed_count,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn ev(seq: u64, version: u64, draft: u64, parent: Option<u64>) -> Event {
        Event::Version {
            seq,
            version,
            draft,
            glyph: version,
            parent,
            advance: 500,
            outline: "1:2,3:4,5:6".to_string(),
            kerning: "7:-1".to_string(),
            point_count: 3,
        }
    }

    #[test]
    fn retract_merge_and_reference_revocation_are_honored() {
        let events = vec![
            ev(0, 0, 0, None),
            ev(1, 1, 1, None),
            ev(2, 2, 2, None),
            Event::KerningRef {
                seq: 3,
                source: 10,
                targets: BTreeSet::from([0, 1]),
            },
            Event::ProofRef {
                seq: 4,
                source: 11,
                targets: BTreeSet::from([1, 2]),
            },
            Event::ProofWithdraw { seq: 5, source: 11 },
            Event::DraftRetract { seq: 6, draft: 2 },
            Event::DraftMerge {
                seq: 7,
                from: 0,
                to: 1,
            },
        ];
        let result = replay_events(&events, 1).unwrap();
        let by_version: BTreeMap<_, _> = result
            .entries
            .iter()
            .map(|entry| (entry.version, entry))
            .collect();
        assert_eq!(by_version[&0].verdict, Verdict::ReferenceProtected);
        assert_eq!(by_version[&0].merged_into, Some(1));
        assert_eq!(by_version[&1].verdict, Verdict::ReferenceProtected);
        assert_eq!(by_version[&2].verdict, Verdict::Reclaimed);
        assert!(by_version[&2].retracted);
    }

    #[test]
    fn head_is_reachable_only_while_draft_is_active() {
        let events = vec![ev(0, 0, 0, None), ev(1, 1, 1, None)];
        let result = replay_events(&events, 1).unwrap();
        assert_eq!(result.entries.len(), 2);
        assert!(result
            .entries
            .iter()
            .all(|entry| entry.verdict == Verdict::Reachable));
        let tail = EventsTail::new(&events).retract(0);
        let result = replay_events(&tail, 1).unwrap();
        assert!(
            result
                .entries
                .iter()
                .find(|entry| entry.version == 0)
                .unwrap()
                .reclaimed
        );
    }

    struct EventsTail {
        events: Vec<Event>,
    }

    impl EventsTail {
        fn new(events: &[Event]) -> Self {
            Self {
                events: events.to_vec(),
            }
        }

        fn retract(mut self, draft: u64) -> Vec<Event> {
            self.events.push(Event::DraftRetract { seq: 2, draft });
            self.events
        }
    }
}
