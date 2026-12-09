use std::collections::{BTreeMap, BTreeSet};

#[derive(Clone, Debug)]
pub struct GenerateConfig {
    pub seed: u64,
    pub versions: usize,
    pub drafts: usize,
    /// Emit the final large proof/kerning declarations used by the read workload.
    pub final_references: bool,
}

#[derive(Clone, Debug, Default, Eq, PartialEq)]
pub struct GeneratedCounts {
    pub version_events: usize,
    pub kerning_events: usize,
    pub proof_events: usize,
    pub withdrawn_proofs: usize,
    pub retract_events: usize,
    pub merge_events: usize,
}

#[derive(Clone, Debug)]
pub struct GeneratedStream {
    pub events: Vec<crate::model::Event>,
    pub counts: GeneratedCounts,
    pub final_reference_ids: BTreeSet<u64>,
}

#[derive(Clone, Debug)]
pub struct SplitMix64 {
    state: u64,
}

impl SplitMix64 {
    pub fn new(seed: u64) -> Self {
        Self {
            state: seed.wrapping_add(0x9e3779b97f4a7c15),
        }
    }

    pub fn next_u64(&mut self) -> u64 {
        self.state = self.state.wrapping_add(0x9e3779b97f4a7c15);
        let mut z = self.state;
        z = (z ^ (z >> 30)).wrapping_mul(0xbf58476d1ce4e5b9);
        z = (z ^ (z >> 27)).wrapping_mul(0x94d049bb133111eb);
        z ^ (z >> 31)
    }

    pub fn range(&mut self, upper: usize) -> usize {
        if upper == 0 {
            0
        } else {
            (self.next_u64() % upper as u64) as usize
        }
    }

    pub fn i64_range(&mut self, low: i64, high: i64) -> i64 {
        debug_assert!(low <= high);
        let span = (high - low + 1) as u64;
        low + (self.next_u64() % span) as i64
    }
}

#[derive(Clone, Debug)]
struct DraftTrack {
    head: u64,
    active: bool,
}

pub fn generate_stream(config: &GenerateConfig) -> GeneratedStream {
    assert!(config.versions >= 2, "need at least two versions");
    let mut rng = SplitMix64::new(config.seed);
    let mut seq = 0u64;
    let mut events = Vec::new();
    let mut counts = GeneratedCounts::default();
    let draft_count = config.drafts.max(2).min(config.versions);
    let first = draft_count.min(config.versions);
    let mut version_ids = Vec::with_capacity(config.versions);
    let mut drafts: BTreeMap<u64, DraftTrack> = BTreeMap::new();

    for version in 0..first {
        let (outline, point_count, kerning) = make_glyph_payload(&mut rng);
        let glyph = rng.range(4096) as u64;
        let advance = rng.i64_range(420, 740) as u64;
        events.push(crate::model::Event::Version {
            seq,
            version: version as u64,
            draft: version as u64,
            glyph,
            parent: None,
            advance,
            outline,
            kerning,
            point_count,
        });
        seq += 1;
        counts.version_events += 1;
        version_ids.push(version as u64);
        drafts.insert(
            version as u64,
            DraftTrack {
                head: version as u64,
                active: true,
            },
        );
    }

    let initial_targets = (0..first.min(32))
        .map(|v| v as u64)
        .collect::<BTreeSet<_>>();
    events.push(crate::model::Event::KerningRef {
        seq,
        source: 0,
        targets: initial_targets.clone(),
    });
    seq += 1;
    counts.kerning_events += 1;
    events.push(crate::model::Event::ProofRef {
        seq,
        source: 0,
        targets: initial_targets,
    });
    seq += 1;
    counts.proof_events += 1;

    let remaining = config.versions.saturating_sub(first);
    let kerning_count = (config.versions / 55).max(6);
    let proof_count = (config.versions / 95).max(5);
    let withdraw_count = proof_count.saturating_mul(3) / 4;
    let retract_count = (draft_count / 5).max(2);
    let merge_count = (draft_count / 7).max(2);
    let mut emitted_kerning = 0usize;
    let mut emitted_proof = 0usize;
    let mut emitted_withdraw = 0usize;
    let mut emitted_retract = 0usize;
    let mut emitted_merge = 0usize;
    let mut next_kerning_source = 1000u64;
    let mut next_proof_source = 1000u64;
    let mut active_drafts: Vec<u64> = (0..first as u64).collect();
    let mut active_proofs: Vec<u64> = vec![0];

    let mut created = first;
    while created < config.versions {
        let progress = created - first + 1;
        if emitted_kerning < kerning_count
            && progress * kerning_count / remaining.max(1) > emitted_kerning
        {
            let target_count = 1 + rng.range(6.min(version_ids.len()).max(1));
            let mut targets = BTreeSet::new();
            for _ in 0..target_count {
                targets.insert(version_ids[rng.range(version_ids.len())]);
            }
            events.push(crate::model::Event::KerningRef {
                seq,
                source: next_kerning_source,
                targets,
            });
            next_kerning_source += 1;
            emitted_kerning += 1;
            seq += 1;
            counts.kerning_events += 1;
        }
        if emitted_proof < proof_count && progress * proof_count / remaining.max(1) > emitted_proof
        {
            let target_count = 1 + rng.range(4.min(version_ids.len()).max(1));
            let mut targets = BTreeSet::new();
            for _ in 0..target_count {
                targets.insert(version_ids[rng.range(version_ids.len())]);
            }
            events.push(crate::model::Event::ProofRef {
                seq,
                source: next_proof_source,
                targets,
            });
            active_proofs.push(next_proof_source);
            next_proof_source += 1;
            emitted_proof += 1;
            seq += 1;
            counts.proof_events += 1;
        }
        if emitted_withdraw < withdraw_count
            && progress * withdraw_count / remaining.max(1) > emitted_withdraw
            && !active_proofs.is_empty()
        {
            let index = rng.range(active_proofs.len());
            let source = active_proofs.swap_remove(index);
            events.push(crate::model::Event::ProofWithdraw { seq, source });
            emitted_withdraw += 1;
            seq += 1;
            counts.withdrawn_proofs += 1;
        }
        if emitted_retract < retract_count
            && progress * retract_count / remaining.max(1) > emitted_retract
            && !active_drafts.is_empty()
        {
            let index = rng.range(active_drafts.len());
            let draft = active_drafts.swap_remove(index);
            if let Some(track) = drafts.get_mut(&draft) {
                track.active = false;
            }
            events.push(crate::model::Event::DraftRetract { seq, draft });
            emitted_retract += 1;
            seq += 1;
            counts.retract_events += 1;
        }
        if emitted_merge < merge_count
            && progress * merge_count / remaining.max(1) > emitted_merge
            && active_drafts.len() >= 2
        {
            let from_index = rng.range(active_drafts.len());
            let from = active_drafts.swap_remove(from_index);
            let to = active_drafts[rng.range(active_drafts.len())];
            if let Some(track) = drafts.get_mut(&from) {
                track.active = false;
            }
            events.push(crate::model::Event::DraftMerge { seq, from, to });
            emitted_merge += 1;
            seq += 1;
            counts.merge_events += 1;
        }

        let draft = active_drafts[rng.range(active_drafts.len())];
        let parent = drafts.get(&draft).map(|track| track.head);
        let version = created as u64;
        let (outline, point_count, kerning) = make_glyph_payload(&mut rng);
        let glyph = rng.range(4096) as u64;
        let advance = rng.i64_range(420, 740) as u64;
        events.push(crate::model::Event::Version {
            seq,
            version,
            draft,
            glyph,
            parent,
            advance,
            outline,
            kerning,
            point_count,
        });
        seq += 1;
        counts.version_events += 1;
        version_ids.push(version);
        if let Some(track) = drafts.get_mut(&draft) {
            track.head = version;
        }
        created += 1;
    }

    while emitted_kerning < kerning_count {
        let target_count = 1 + rng.range(6.min(version_ids.len()).max(1));
        let mut targets = BTreeSet::new();
        for _ in 0..target_count {
            targets.insert(version_ids[rng.range(version_ids.len())]);
        }
        events.push(crate::model::Event::KerningRef {
            seq,
            source: next_kerning_source,
            targets,
        });
        next_kerning_source += 1;
        emitted_kerning += 1;
        seq += 1;
        counts.kerning_events += 1;
    }
    while emitted_proof < proof_count {
        let target_count = 1 + rng.range(4.min(version_ids.len()).max(1));
        let mut targets = BTreeSet::new();
        for _ in 0..target_count {
            targets.insert(version_ids[rng.range(version_ids.len())]);
        }
        events.push(crate::model::Event::ProofRef {
            seq,
            source: next_proof_source,
            targets,
        });
        active_proofs.push(next_proof_source);
        next_proof_source += 1;
        emitted_proof += 1;
        seq += 1;
        counts.proof_events += 1;
    }
    while emitted_withdraw < withdraw_count && !active_proofs.is_empty() {
        let index = rng.range(active_proofs.len());
        let source = active_proofs.swap_remove(index);
        events.push(crate::model::Event::ProofWithdraw { seq, source });
        emitted_withdraw += 1;
        seq += 1;
        counts.withdrawn_proofs += 1;
    }
    while emitted_retract < retract_count && !active_drafts.is_empty() {
        let index = rng.range(active_drafts.len());
        let draft = active_drafts.swap_remove(index);
        if let Some(track) = drafts.get_mut(&draft) {
            track.active = false;
        }
        events.push(crate::model::Event::DraftRetract { seq, draft });
        emitted_retract += 1;
        seq += 1;
        counts.retract_events += 1;
    }
    while emitted_merge < merge_count && active_drafts.len() >= 2 {
        let from_index = rng.range(active_drafts.len());
        let from = active_drafts.swap_remove(from_index);
        let to = active_drafts[rng.range(active_drafts.len())];
        if let Some(track) = drafts.get_mut(&from) {
            track.active = false;
        }
        events.push(crate::model::Event::DraftMerge { seq, from, to });
        emitted_merge += 1;
        seq += 1;
        counts.merge_events += 1;
    }

    let mut final_reference_ids = BTreeSet::new();
    if config.final_references {
        let mut targets = BTreeSet::new();
        for (draft, track) in &drafts {
            if track.active {
                targets.insert(track.head);
            }
            let _ = draft;
        }
        for (index, version) in version_ids.iter().enumerate() {
            if index % 17 == 0 {
                targets.insert(*version);
            }
        }
        final_reference_ids = targets.clone();
        events.push(crate::model::Event::ProofRef {
            seq,
            source: 9_000_000,
            targets: targets.clone(),
        });
        seq += 1;
        counts.proof_events += 1;
        events.push(crate::model::Event::KerningRef {
            seq,
            source: 9_000_000,
            targets,
        });
        counts.kerning_events += 1;
    }

    GeneratedStream {
        events,
        counts,
        final_reference_ids,
    }
}

pub(crate) fn make_glyph_payload(rng: &mut SplitMix64) -> (String, usize, String) {
    let point_count = 5 + rng.range(5);
    let start_x = rng.i64_range(-900, 900);
    let mut points = Vec::with_capacity(point_count);
    for index in 0..point_count {
        let mut x = start_x + (index as i64) * 37;
        while x > 949 {
            x -= 1898;
        }
        while x < -949 {
            x += 1898;
        }
        let y = rng.i64_range(-949, 949);
        points.push(format!("{x}:{y}"));
    }
    let kerning_count = 1 + rng.range(3);
    let mut kerning = Vec::with_capacity(kerning_count);
    for _ in 0..kerning_count {
        let glyph = rng.range(4096);
        let value = rng.i64_range(-120, 120);
        kerning.push(format!("{glyph}:{value}"));
    }
    (points.join(","), point_count, kerning.join(","))
}

pub fn unreferenced_stress_sources(
    seq_start: u64,
    ids: &BTreeSet<u64>,
) -> (Vec<crate::model::Event>, u64) {
    let mut events = Vec::new();
    let seq = seq_start;
    events.push(crate::model::Event::ProofRef {
        seq,
        source: 9_000_001,
        targets: ids.clone(),
    });
    events.push(crate::model::Event::KerningRef {
        seq: seq + 1,
        source: 9_000_001,
        targets: ids.clone(),
    });
    (events, seq + 2)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn generation_is_reproducible_and_contains_all_markers() {
        let config = GenerateConfig {
            seed: 17,
            versions: 2400,
            drafts: 120,
            final_references: true,
        };
        let a = generate_stream(&config);
        let b = generate_stream(&config);
        assert_eq!(a.events, b.events);
        assert!(a.counts.retract_events > 0);
        assert!(a.counts.merge_events > 0);
        assert!(a.counts.withdrawn_proofs > 0);
        assert!(a.counts.kerning_events > 0);
        assert!(a.counts.proof_events > 0);
        assert_eq!(a.counts.version_events, config.versions);
    }

    #[test]
    fn event_sequences_are_monotonic() {
        let generated = generate_stream(&GenerateConfig {
            seed: 4,
            versions: 300,
            drafts: 20,
            final_references: true,
        });
        let mut previous = 0;
        for event in &generated.events {
            assert!(event.seq() >= previous);
            previous = event.seq();
        }
    }
}
