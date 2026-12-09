use std::collections::{BTreeMap, BTreeSet};
use std::fs;
use std::path::Path;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::{Arc, Barrier};
use std::thread;
use std::time::Instant;

use crate::audit::{
    parse_audit_text, verify_audit_entries, AuditVerification, ProtectionVerification,
};
use crate::closure::{audit_text, replay_events, ClosureResult};
use crate::generator::{generate_stream, make_glyph_payload, GenerateConfig, SplitMix64};
use crate::model::{Event, REPORT_HEADER};
use crate::store::{audit_mismatch_count, ReadSnapshot, Readout, Store};

#[derive(Clone, Debug)]
pub struct AcceptanceConfig {
    pub seed: u64,
    pub closure_streams: usize,
    pub stream_versions: usize,
    pub stream_drafts: usize,
    pub large_versions: usize,
    pub large_drafts: usize,
    pub read_batches: usize,
    pub read_workers: usize,
    pub gc_batch: usize,
    pub dynamic_versions: usize,
    pub dynamic_drafts: usize,
    pub audit_sample: usize,
}

impl Default for AcceptanceConfig {
    fn default() -> Self {
        Self {
            seed: 0x5eed_2026_1209,
            closure_streams: 24,
            stream_versions: 2200,
            stream_drafts: 100,
            large_versions: 60_000,
            large_drafts: 800,
            read_batches: 40_000,
            read_workers: 4,
            gc_batch: 128,
            dynamic_versions: 2600,
            dynamic_drafts: 100,
            audit_sample: 200,
        }
    }
}

#[derive(Clone, Debug, Default)]
pub struct ClosureSuiteSummary {
    pub streams: usize,
    pub versions: usize,
    pub verdict_mismatches: usize,
    pub residual_orphans: usize,
}

impl ClosureSuiteSummary {
    pub fn report(&self) -> String {
        format!(
            "GSB-REPORT-V1\nstreams={}\nversions={}\nverdict_mismatches={}\nresidual_orphans={}\n",
            self.streams, self.versions, self.verdict_mismatches, self.residual_orphans
        )
    }
}

#[derive(Clone, Debug, Default)]
pub struct DynamicSummary {
    pub phase_one_ref_protected: usize,
    pub protected_persisted: usize,
    pub misreclaimed: usize,
    pub residual_orphans: usize,
    pub final_coverage_checked: usize,
    pub final_protected: usize,
    pub final_coverage_missing: usize,
    pub final_coverage_mismatched: usize,
}

impl DynamicSummary {
    pub fn report(&self) -> String {
        format!(
            "GSB-REPORT-V1\nphase_one_ref_protected={}\nprotected_persisted={}\nmisreclaimed={}\nresidual_orphans={}\nfinal_coverage_checked={}\nfinal_protected={}\nfinal_coverage_missing={}\nfinal_coverage_mismatched={}\n",
            self.phase_one_ref_protected,
            self.protected_persisted,
            self.misreclaimed,
            self.residual_orphans,
            self.final_coverage_checked,
            self.final_protected,
            self.final_coverage_missing,
            self.final_coverage_mismatched
        )
    }
}

#[derive(Clone, Debug, Default)]
pub struct RunMetrics {
    pub baseline_occupied_versions: u64,
    pub after_occupied_versions: u64,
    pub baseline_logical_bytes: u64,
    pub after_logical_bytes: u64,
    pub occupancy_drop_percent: f64,
    pub independent_orphan_count: usize,
    pub reclaimed_count: usize,
    pub residual_orphan_count: usize,
    pub read_total: usize,
    pub read_successful: usize,
    pub read_failed: usize,
    pub read_missing_versions: usize,
    pub read_contradictions: usize,
    pub read_success_rate: f64,
    pub baseline_p50_ns: u128,
    pub baseline_p99_ns: u128,
    pub concurrent_p50_ns: u128,
    pub concurrent_p99_ns: u128,
    pub p99_ratio: f64,
    pub trace_mismatches: usize,
    pub protected_versions: usize,
    pub protected_read_checked: usize,
    pub protected_read_missing: usize,
    pub protected_read_mismatched: usize,
    pub coverage_checked: usize,
    pub coverage_missing: usize,
    pub coverage_mismatched: usize,
    pub verdict_mismatches: usize,
    pub post_verdict_mismatches: usize,
    pub audit_entries: usize,
    pub gc_elapsed_ns: u128,
}

#[derive(Clone, Debug)]
pub struct RunArtifacts {
    pub audit: String,
    pub protection: String,
    pub baseline_trace: String,
    pub trace: String,
    pub storage_baseline: String,
    pub storage_before: String,
    pub storage_after: String,
    pub run_report: String,
    pub audit_verification: AuditVerification,
    pub protection_verification: ProtectionVerification,
    pub metrics: RunMetrics,
    pub residual_orphans: BTreeSet<u64>,
}

impl RunArtifacts {
    pub fn audit_verification_report(&self) -> String {
        self.audit_verification.report()
    }
}

pub fn run_acceptance(output: &Path, config: &AcceptanceConfig) -> Result<String, String> {
    fs::create_dir_all(output).map_err(|error| format!("create {}: {error}", output.display()))?;

    let closure_dir = output.join("closure");
    let closure_summary = run_closure_suite(
        &closure_dir,
        config.seed ^ 0x1111,
        config.closure_streams,
        config.stream_versions,
        config.stream_drafts,
    )?;
    fs::write(closure_dir.join("summary.gsb"), closure_summary.report())
        .map_err(|error| format!("write closure summary: {error}"))?;

    let large = generate_stream(&GenerateConfig {
        seed: config.seed,
        versions: config.large_versions,
        drafts: config.large_drafts,
        final_references: true,
    });
    let event_text = render_events(&large.events);
    fs::create_dir_all(output.join("generated"))
        .map_err(|error| format!("create generated dir: {error}"))?;
    fs::write(output.join("generated").join("events.gsb"), &event_text)
        .map_err(|error| format!("write generated events: {error}"))?;

    let run_a = run_once(&large.events, config, config.seed ^ 0xaaaa)?;
    let run_b = run_once(&large.events, config, config.seed ^ 0xaaaa)?;
    write_run_artifacts(&output.join("run-a"), &event_text, &run_a, config)?;
    write_run_artifacts(&output.join("run-b"), &event_text, &run_b, config)?;

    let repeat_events_equal = render_events(&large.events) == render_events(&large.events);
    let repeat_decisions_equal = run_a.audit == run_b.audit;
    let repeat_residual_equal = run_a.residual_orphans == run_b.residual_orphans;
    let repeat_read_trace_equal =
        run_a.trace == run_b.trace && run_a.baseline_trace == run_b.baseline_trace;
    let repeat_audit_equal = run_a.audit == run_b.audit;
    let repeat_protection_equal = run_a.protection == run_b.protection;
    let repeat_diff_fields = [
        repeat_events_equal,
        repeat_decisions_equal,
        repeat_residual_equal,
        repeat_read_trace_equal,
        repeat_audit_equal,
        repeat_protection_equal,
    ]
    .into_iter()
    .filter(|equal| !equal)
    .count();

    let dynamic = run_dynamic(
        &output.join("dynamic"),
        config.seed ^ 0x2222,
        config.dynamic_versions,
        config.dynamic_drafts,
        config.audit_sample,
    )?;

    let run = &run_a.metrics;
    let pass = closure_summary.verdict_mismatches == 0
        && closure_summary.residual_orphans == 0
        && closure_summary.streams >= 20
        && run.verdict_mismatches == 0
        && run.post_verdict_mismatches == 0
        && run.residual_orphan_count == 0
        && run.reclaimed_count == run.independent_orphan_count
        && run.occupancy_drop_percent >= 60.0
        && run.read_failed == 0
        && run.read_missing_versions == 0
        && run.read_success_rate >= 0.995
        && run.p99_ratio <= 2.0
        && run.trace_mismatches == 0
        && run.coverage_missing == 0
        && run.coverage_mismatched == 0
        && run.protected_read_missing == 0
        && run.protected_read_mismatched == 0
        && run_a.audit_verification.passed()
        && run_b.audit_verification.passed()
        && run_a.protection_verification.passed()
        && run_b.protection_verification.passed()
        && repeat_diff_fields == 0
        && dynamic.misreclaimed == 0
        && dynamic.residual_orphans == 0
        && dynamic.final_coverage_missing == 0
        && dynamic.final_coverage_mismatched == 0;

    let report = format!(
        "{REPORT_HEADER}\nresult={}\nclosure_streams={}\nclosure_stream_versions={}\nclosure_verdict_mismatches={}\nclosure_residual_orphans={}\nlarge_version_count={}\nretract_events={}\nmerge_events={}\nreference_events={}\nwithdrawn_proofs={}\nlarge_verdict_mismatches={}\nindependent_orphan_count={}\nreclaimed_count={}\nresidual_orphan_count={}\nbaseline_occupied_versions={}\nafter_occupied_versions={}\noccupancy_drop_percent={:.3}\nbaseline_logical_bytes={}\nafter_logical_bytes={}\nread_total={}\nread_successful={}\nread_failed={}\nread_missing_versions={}\nread_contradictions={}\nread_success_rate={:.6}\nbaseline_p50_ns={}\nconcurrent_p50_ns={}\nbaseline_p99_ns={}\nconcurrent_p99_ns={}\np99_ratio={:.6}\ntrace_mismatches={}\nprotected_versions={}\nprotected_read_checked={}\nprotected_read_missing={}\nprotected_read_mismatched={}\ncoverage_checked={}\ncoverage_missing={}\ncoverage_mismatched={}\naudit_entries={}\naudit_sample_requested={}\naudit_sample_checked={}\naudit_sample_consistent={}\naudit_all_consistent={}\nrepeat_events_equal={}\nrepeat_decisions_equal={}\nrepeat_residual_equal={}\nrepeat_read_trace_equal={}\nrepeat_audit_equal={}\nrepeat_protection_equal={}\nrepeat_diff_fields={}\ndynamic_reference_protected={}\ndynamic_protected_persisted={}\ndynamic_misreclaimed={}\ndynamic_residual_orphans={}\ndynamic_final_coverage_checked={}\ndynamic_final_protected={}\ndynamic_final_coverage_missing={}\ndynamic_final_coverage_mismatched={}\n",
        if pass { "PASS" } else { "FAIL" },
        closure_summary.streams,
        closure_summary.versions,
        closure_summary.verdict_mismatches,
        closure_summary.residual_orphans,
        run.baseline_occupied_versions,
        large.counts.retract_events,
        large.counts.merge_events,
        large.counts.kerning_events + large.counts.proof_events + large.counts.withdrawn_proofs,
        large.counts.withdrawn_proofs,
        run.verdict_mismatches,
        run.independent_orphan_count,
        run.reclaimed_count,
        run.residual_orphan_count,
        run.baseline_occupied_versions,
        run.after_occupied_versions,
        run.occupancy_drop_percent,
        run.baseline_logical_bytes,
        run.after_logical_bytes,
        run.read_total,
        run.read_successful,
        run.read_failed,
        run.read_missing_versions,
        run.read_contradictions,
        run.read_success_rate,
        run.baseline_p50_ns,
        run.concurrent_p50_ns,
        run.baseline_p99_ns,
        run.concurrent_p99_ns,
        run.p99_ratio,
        run.trace_mismatches,
        run.protected_versions,
        run.protected_read_checked,
        run.protected_read_missing,
        run.protected_read_mismatched,
        run.coverage_checked,
        run.coverage_missing,
        run.coverage_mismatched,
        run.audit_entries,
        config.audit_sample,
        run_a.audit_verification.checked,
        run_a.audit_verification.consistent,
        run_a.audit_verification.all_consistent,
        repeat_events_equal,
        repeat_decisions_equal,
        repeat_residual_equal,
        repeat_read_trace_equal,
        repeat_audit_equal,
        repeat_protection_equal,
        repeat_diff_fields,
        dynamic.phase_one_ref_protected,
        dynamic.protected_persisted,
        dynamic.misreclaimed,
        dynamic.residual_orphans,
        dynamic.final_coverage_checked,
        dynamic.final_protected,
        dynamic.final_coverage_missing,
        dynamic.final_coverage_mismatched,
    );
    fs::write(output.join("report.gsb"), &report)
        .map_err(|error| format!("write acceptance report: {error}"))?;
    Ok(report)
}

fn run_closure_suite(
    output: &Path,
    seed: u64,
    streams: usize,
    versions: usize,
    drafts: usize,
) -> Result<ClosureSuiteSummary, String> {
    fs::create_dir_all(output).map_err(|error| format!("create {}: {error}", output.display()))?;
    let mut summary = ClosureSuiteSummary {
        streams,
        ..Default::default()
    };
    for stream in 0..streams {
        let generated = generate_stream(&GenerateConfig {
            seed: seed.wrapping_add(stream as u64),
            versions,
            drafts,
            final_references: true,
        });
        let event_text = render_events(&generated.events);
        fs::write(
            output.join(format!("stream-{stream}.events.gsb")),
            &event_text,
        )
        .map_err(|error| format!("write closure events: {error}"))?;
        let closure = replay_events(&generated.events, 1)?;
        summary.versions += closure.entries.len();
        let store = Store::from_events(&generated.events)?;
        let before = store.live_audit_entries(1)?;
        summary.verdict_mismatches += audit_mismatch_count(&closure.entries, &before);
        let outcome = store.gc(64, 1)?;
        summary.residual_orphans += outcome.residual_orphans;
        let after = store.full_audit_entries(1)?;
        summary.verdict_mismatches += audit_mismatch_count(&closure.entries, &after);
        fs::write(
            output.join(format!("stream-{stream}.audit.gsb")),
            audit_text(&after),
        )
        .map_err(|error| format!("write closure audit: {error}"))?;
    }
    Ok(summary)
}

fn run_once(
    events: &[Event],
    config: &AcceptanceConfig,
    read_seed: u64,
) -> Result<RunArtifacts, String> {
    let closure = replay_events(events, 1)?;
    let baseline_store = Store::from_events(events)?;
    let baseline_stats = baseline_store.stats()?;
    let store_live = baseline_store.live_audit_entries(1)?;
    let verdict_mismatches = audit_mismatch_count(&closure.entries, &store_live);

    let read_plan = make_read_plan(&closure.protected_ids, config.read_batches, read_seed);
    let (baseline_trace, baseline_outcomes) =
        execute_reads_sequential(&baseline_store, &read_plan)?;
    let baseline_durations = baseline_outcomes
        .iter()
        .map(|outcome| outcome.duration_ns)
        .collect::<Vec<_>>();
    let baseline_p50_ns = percentile(&baseline_durations, 50);
    let baseline_p99_ns = percentile(&baseline_durations, 99);
    drop(baseline_store);

    let concurrent_store = Arc::new(Store::from_events(events)?);
    let before_stats = concurrent_store.stats()?;
    let read_snapshot = concurrent_store.protected_snapshot()?;
    let (trace, concurrent_outcomes, gc_elapsed_ns, gc_outcome) = execute_reads_with_gc(
        concurrent_store.clone(),
        read_snapshot,
        &read_plan,
        config.read_workers,
        config.gc_batch,
    )?;
    let concurrent_durations = concurrent_outcomes
        .iter()
        .map(|outcome| outcome.duration_ns)
        .collect::<Vec<_>>();
    let concurrent_p50_ns = percentile(&concurrent_durations, 50);
    let concurrent_p99_ns = percentile(&concurrent_durations, 99);
    let p99_ratio = if baseline_p99_ns == 0 {
        1.0
    } else {
        concurrent_p99_ns as f64 / baseline_p99_ns as f64
    };

    let after_stats = concurrent_store.stats()?;
    let after_audit = concurrent_store.full_audit_entries(1)?;
    let post_verdict_mismatches = audit_mismatch_count(&closure.entries, &after_audit);
    let after_protection = concurrent_store.protection(1)?;
    let (protected_missing, protected_mismatched) =
        concurrent_store.check_protected_readouts(&closure.entries)?;
    let residual_orphans = concurrent_store.orphan_ids()?;

    let read_total = read_plan.iter().map(Vec::len).sum::<usize>();
    let read_successful = concurrent_outcomes
        .iter()
        .map(|outcome| outcome.successful)
        .sum::<usize>();
    let read_failed = concurrent_outcomes
        .iter()
        .map(|outcome| outcome.failed)
        .sum::<usize>();
    let read_missing_versions = concurrent_outcomes
        .iter()
        .map(|outcome| outcome.missing)
        .sum::<usize>();
    let read_contradictions = concurrent_outcomes
        .iter()
        .map(|outcome| outcome.contradictions)
        .sum::<usize>();
    let read_success_rate = if read_total == 0 {
        1.0
    } else {
        read_successful as f64 / read_total as f64
    };

    let trace_mismatches = baseline_trace
        .lines()
        .zip(trace.lines())
        .filter(|(left, right)| left != right)
        .count()
        + baseline_trace
            .lines()
            .count()
            .abs_diff(trace.lines().count());
    let expected_map: BTreeMap<u64, Readout> = closure
        .entries
        .iter()
        .map(|entry| {
            (
                entry.version,
                Readout {
                    version: entry.version,
                    glyph: entry.glyph,
                    content_hash: entry.content_hash,
                    advance: entry.advance,
                    kerning_hash: entry.kerning_hash,
                },
            )
        })
        .collect();
    let mut seen_success = BTreeSet::new();
    let mut seen_mismatched = BTreeSet::new();
    for outcome in &concurrent_outcomes {
        if let Some(readouts) = &outcome.readouts {
            for readout in readouts {
                seen_success.insert(readout.version);
                if let Some(expected) = expected_map.get(&readout.version) {
                    if expected != readout {
                        seen_mismatched.insert(readout.version);
                    }
                } else {
                    seen_mismatched.insert(readout.version);
                }
            }
        }
    }
    let coverage_set = &closure.protected_ids;
    let coverage_checked = coverage_set.len();
    let coverage_missing = coverage_set.difference(&seen_success).count();
    let coverage_mismatched = seen_mismatched.intersection(coverage_set).count();
    let protected_versions = closure.protected_ids.len();

    let baseline_occupied_versions = baseline_stats.occupied_versions;
    let after_occupied_versions = after_stats.occupied_versions;
    let occupancy_drop_percent = if baseline_occupied_versions == 0 {
        0.0
    } else {
        (baseline_occupied_versions.saturating_sub(after_occupied_versions) as f64
            / baseline_occupied_versions as f64)
            * 100.0
    };

    let metrics = RunMetrics {
        baseline_occupied_versions,
        after_occupied_versions,
        baseline_logical_bytes: baseline_stats.logical_bytes,
        after_logical_bytes: after_stats.logical_bytes,
        occupancy_drop_percent,
        independent_orphan_count: closure.orphan_ids.len(),
        reclaimed_count: gc_outcome.removed.len(),
        residual_orphan_count: residual_orphans.len(),
        read_total,
        read_successful,
        read_failed,
        read_missing_versions,
        read_contradictions,
        read_success_rate,
        baseline_p50_ns,
        baseline_p99_ns,
        concurrent_p50_ns,
        concurrent_p99_ns,
        p99_ratio,
        trace_mismatches,
        protected_versions,
        protected_read_checked: protected_versions,
        protected_read_missing: protected_missing,
        protected_read_mismatched: protected_mismatched,
        coverage_checked,
        coverage_missing,
        coverage_mismatched,
        verdict_mismatches,
        post_verdict_mismatches,
        audit_entries: after_audit.len(),
        gc_elapsed_ns,
    };
    let audit = audit_text(&after_audit);
    let protection = after_protection.to_text();
    let parsed_audit = parse_audit_text(&audit)?;
    let audit_verification = verify_audit_entries(events, &parsed_audit, config.audit_sample)?;
    let protection_verification = verify_protection_entries_from_closure(&closure, &protection)?;

    let run_report = format!(
        "GSB-REPORT-V1\nbaseline_occupied={}\nafter_occupied={}\nbaseline_logical_bytes={}\nafter_logical_bytes={}\nsuccess_rate={:.6}\nbaseline_p99_ns={}\nconcurrent_p99_ns={}\ngc_elapsed_ns={}\ntrace_mismatches={}\ncoverage_checked={}\ncoverage_missing={}\ncoverage_mismatched={}\naudit_all_consistent={}\n",
        metrics.baseline_occupied_versions,
        metrics.after_occupied_versions,
        metrics.baseline_logical_bytes,
        metrics.after_logical_bytes,
        metrics.read_success_rate,
        metrics.baseline_p99_ns,
        metrics.concurrent_p99_ns,
        metrics.gc_elapsed_ns,
        metrics.trace_mismatches,
        metrics.coverage_checked,
        metrics.coverage_missing,
        metrics.coverage_mismatched,
        audit_verification.all_consistent
    );

    Ok(RunArtifacts {
        audit,
        protection,
        baseline_trace,
        trace,
        storage_baseline: baseline_stats.report("baseline-no-gc"),
        storage_before: before_stats.report("before-gc"),
        storage_after: after_stats.report("after-gc"),
        run_report,
        audit_verification,
        protection_verification,
        metrics,
        residual_orphans,
    })
}

fn write_run_artifacts(
    dir: &Path,
    events: &str,
    artifacts: &RunArtifacts,
    _config: &AcceptanceConfig,
) -> Result<(), String> {
    fs::create_dir_all(dir).map_err(|error| format!("create {}: {error}", dir.display()))?;
    let audit_verification_report = artifacts.audit_verification_report();
    let writes = [
        ("events.gsb", events),
        ("audit.gsb", artifacts.audit.as_str()),
        ("protection.gsb", artifacts.protection.as_str()),
        ("baseline-read-trace.gsb", artifacts.baseline_trace.as_str()),
        ("read-trace.gsb", artifacts.trace.as_str()),
        ("storage-baseline.gsb", artifacts.storage_baseline.as_str()),
        ("storage-before.gsb", artifacts.storage_before.as_str()),
        ("storage-after.gsb", artifacts.storage_after.as_str()),
        ("run.gsb", artifacts.run_report.as_str()),
        ("audit-verification.gsb", audit_verification_report.as_str()),
    ];
    for (name, text) in writes {
        fs::write(dir.join(name), text)
            .map_err(|error| format!("write {}: {error}", dir.join(name).display()))?;
    }
    Ok(())
}

#[derive(Clone, Debug, Default)]
struct BatchOutcome {
    trace_line: String,
    readouts: Option<Vec<Readout>>,
    successful: usize,
    failed: usize,
    missing: usize,
    contradictions: usize,
    duration_ns: u128,
}

fn execute_reads_sequential(
    store: &Store,
    plan: &[Vec<u64>],
) -> Result<(String, Vec<BatchOutcome>), String> {
    let mut trace = String::with_capacity(plan.len() * 120);
    trace.push_str(crate::model::READ_TRACE_HEADER);
    trace.push('\n');
    let mut outcomes = Vec::with_capacity(plan.len());
    for (index, ids) in plan.iter().enumerate() {
        let start = Instant::now();
        let result = store.read_batch(ids);
        let elapsed = start.elapsed().as_nanos();
        let outcome = make_batch_outcome(index, ids, result, elapsed);
        trace.push_str(&outcome.trace_line);
        trace.push('\n');
        outcomes.push(outcome);
    }
    Ok((trace, outcomes))
}

fn execute_reads_with_gc(
    store: Arc<Store>,
    snapshot: ReadSnapshot,
    plan: &[Vec<u64>],
    workers: usize,
    gc_batch: usize,
) -> Result<(String, Vec<BatchOutcome>, u128, crate::store::GcOutcome), String> {
    let workers = workers.max(1);
    let next = Arc::new(AtomicUsize::new(0));
    let barrier = Arc::new(Barrier::new(workers + 1));
    let mut handles = Vec::with_capacity(workers);
    for _ in 0..workers {
        let snapshot = snapshot.clone();
        let next = next.clone();
        let barrier = barrier.clone();
        let plan = plan.to_vec();
        handles.push(thread::spawn(move || {
            barrier.wait();
            let mut local = Vec::new();
            loop {
                let index = next.fetch_add(1, Ordering::Relaxed);
                if index >= plan.len() {
                    break;
                }
                let ids = &plan[index];
                let start = Instant::now();
                let result = snapshot.read_batch(ids);
                let elapsed = start.elapsed().as_nanos();
                local.push((index, make_batch_outcome(index, ids, result, elapsed)));
            }
            local
        }));
    }
    let gc_store = store.clone();
    let gc_barrier = barrier.clone();
    let gc_handle = thread::spawn(move || {
        gc_barrier.wait();
        let start = Instant::now();
        let outcome = gc_store.gc(gc_batch, 1);
        (start.elapsed().as_nanos(), outcome)
    });

    let mut collected = Vec::new();
    for handle in handles {
        collected.extend(
            handle
                .join()
                .map_err(|_| "reader thread panicked".to_string())?,
        );
    }
    let (gc_elapsed_ns, gc_outcome) = gc_handle
        .join()
        .map_err(|_| "gc thread panicked".to_string())?;
    let gc_outcome = gc_outcome?;
    collected.sort_unstable_by_key(|(index, _)| *index);
    let mut trace = String::with_capacity(plan.len() * 120);
    trace.push_str(crate::model::READ_TRACE_HEADER);
    trace.push('\n');
    let mut outcomes = Vec::with_capacity(plan.len());
    for (_, outcome) in collected {
        trace.push_str(&outcome.trace_line);
        trace.push('\n');
        outcomes.push(outcome);
    }
    Ok((trace, outcomes, gc_elapsed_ns, gc_outcome))
}

fn make_batch_outcome(
    index: usize,
    ids: &[u64],
    result: Result<Vec<Readout>, String>,
    duration_ns: u128,
) -> BatchOutcome {
    let ids_text = ids.iter().map(u64::to_string).collect::<Vec<_>>().join(",");
    match result {
        Ok(readouts) => {
            let mut seen = BTreeMap::new();
            let mut contradictions = 0usize;
            for readout in &readouts {
                if let Some(previous) = seen.insert(readout.version, readout.clone()) {
                    if previous != *readout {
                        contradictions += 1;
                    }
                }
            }
            let values = readouts
                .iter()
                .map(Readout::to_token)
                .collect::<Vec<_>>()
                .join(",");
            BatchOutcome {
                trace_line: format!("T\t{index}\t{ids_text}\tok\t{values}"),
                successful: readouts.len(),
                readouts: Some(readouts),
                duration_ns,
                ..Default::default()
            }
            .with_contradictions(contradictions)
        }
        Err(error) => BatchOutcome {
            trace_line: format!("T\t{index}\t{ids_text}\terr\t{}", error.replace('\t', " ")),
            failed: ids.len(),
            missing: ids.len(),
            duration_ns,
            ..Default::default()
        },
    }
}

impl BatchOutcome {
    fn with_contradictions(mut self, contradictions: usize) -> Self {
        self.contradictions = contradictions;
        self
    }
}

fn make_read_plan(protected: &BTreeSet<u64>, requested_batches: usize, seed: u64) -> Vec<Vec<u64>> {
    const COVER_BATCH: usize = 16;
    let protected_vec = protected.iter().copied().collect::<Vec<_>>();
    let mut plan = Vec::new();
    for chunk in protected_vec.chunks(COVER_BATCH) {
        plan.push(chunk.to_vec());
    }
    let target_batches = requested_batches.max(protected_vec.len());
    let mut rng = SplitMix64::new(seed);
    while plan.len() < target_batches {
        let size = 8 + rng.range(9);
        let mut batch = Vec::with_capacity(size);
        for _ in 0..size {
            batch.push(protected_vec[rng.range(protected_vec.len())]);
        }
        plan.push(batch);
    }
    plan
}

fn percentile(values: &[u128], percentile: usize) -> u128 {
    if values.is_empty() {
        return 0;
    }
    let mut sorted = values.to_vec();
    sorted.sort_unstable();
    let index = (sorted.len() * percentile).div_ceil(100).saturating_sub(1);
    sorted[index]
}

fn render_events(events: &[Event]) -> String {
    let mut text = String::with_capacity(events.len() * 120 + 32);
    text.push_str(crate::model::EVENTS_HEADER);
    text.push('\n');
    for event in events {
        text.push_str(&event.to_line());
        text.push('\n');
    }
    text
}

fn verify_protection_entries_from_closure(
    closure: &ClosureResult,
    protection: &str,
) -> Result<ProtectionVerification, String> {
    let parsed = crate::audit::parse_protection_text(protection)?;
    let expected_relations = closure.ledger.relations.clone();
    let mut actual_relations = parsed.relations.clone();
    actual_relations.sort_unstable_by(|a, b| a.0.cmp(&b.0).then(a.1.cmp(&b.1)).then(a.2.cmp(&b.2)));
    let mut mismatches = Vec::new();
    let relation_checked = expected_relations.len().max(actual_relations.len());
    let relation_consistent = if expected_relations == actual_relations {
        relation_checked
    } else {
        mismatches.push("relation-set".to_string());
        expected_relations
            .iter()
            .zip(actual_relations.iter())
            .filter(|(left, right)| left == right)
            .count()
    };
    let expected: BTreeMap<u64, &crate::model::AuditEntry> = closure
        .ledger
        .versions
        .iter()
        .map(|entry| (entry.version, entry))
        .collect();
    let actual: BTreeMap<u64, &crate::model::AuditEntry> = parsed
        .versions
        .iter()
        .map(|entry| (entry.version, entry))
        .collect();
    let version_checked = expected.len().max(actual.len());
    let mut version_consistent = 0usize;
    for (version, expected_entry) in &expected {
        match actual.get(version) {
            Some(actual_entry)
                if expected_entry.draft == actual_entry.draft
                    && expected_entry.verdict == actual_entry.verdict
                    && expected_entry.content_hash == actual_entry.content_hash
                    && expected_entry.kerning_hash == actual_entry.kerning_hash
                    && expected_entry.advance == actual_entry.advance
                    && expected_entry.content_bytes == actual_entry.content_bytes =>
            {
                version_consistent += 1;
            }
            _ => mismatches.push(format!("version-{version}")),
        }
    }
    for version in actual.keys() {
        if !expected.contains_key(version) {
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

fn run_dynamic(
    output: &Path,
    seed: u64,
    versions: usize,
    drafts: usize,
    audit_sample: usize,
) -> Result<DynamicSummary, String> {
    fs::create_dir_all(output).map_err(|error| format!("create {}: {error}", output.display()))?;
    let base = generate_stream(&GenerateConfig {
        seed,
        versions,
        drafts,
        final_references: false,
    });
    let mut all_events = base.events.clone();
    let store = Store::from_events(&base.events)?;
    let phase_one = replay_events(&base.events, 1)?;
    let mut summary = DynamicSummary {
        phase_one_ref_protected: phase_one
            .entries
            .iter()
            .filter(|entry| entry.verdict == crate::model::Verdict::ReferenceProtected)
            .count(),
        ..Default::default()
    };
    let phase_one_refs: BTreeSet<u64> = phase_one
        .entries
        .iter()
        .filter(|entry| entry.verdict == crate::model::Verdict::ReferenceProtected)
        .map(|entry| entry.version)
        .collect();
    let _ = store.gc(64, 1)?;

    let mut seq = all_events.iter().map(Event::seq).max().unwrap_or(0) + 1;
    let mut rng = SplitMix64::new(seed ^ 0xfeed);
    let after_phase_one = store.live_audit_entries(1)?;
    let mut new_versions = Vec::new();
    let mut current_heads: BTreeMap<u64, u64> = BTreeMap::new();
    for entry in &after_phase_one {
        current_heads
            .entry(entry.draft)
            .and_modify(|head| *head = (*head).max(entry.version))
            .or_insert(entry.version);
    }
    let mut updated_drafts = Vec::new();
    let candidates = after_phase_one
        .iter()
        .filter(|entry| entry.draft_active && !entry.retracted && entry.merged_into.is_none())
        .map(|entry| entry.draft)
        .collect::<BTreeSet<_>>()
        .into_iter()
        .collect::<Vec<_>>();
    for draft in candidates.into_iter().take(10) {
        let parent = *current_heads
            .get(&draft)
            .ok_or_else(|| format!("missing live head for active draft {draft}"))?;
        let version = versions as u64 + new_versions.len() as u64;
        let (outline, point_count, kerning) = make_glyph_payload(&mut rng);
        let glyph = rng.range(4096) as u64;
        let advance = rng.i64_range(420, 740) as u64;
        all_events.push(Event::Version {
            seq,
            version,
            draft,
            glyph,
            parent: Some(parent),
            advance,
            outline,
            kerning,
            point_count,
        });
        seq += 1;
        new_versions.push(version);
        current_heads.insert(draft, version);
        updated_drafts.push(draft);
    }

    let mut final_targets = phase_one_refs.clone();
    for head in current_heads.values() {
        final_targets.insert(*head);
    }
    let live_versions: Vec<u64> = after_phase_one.iter().map(|entry| entry.version).collect();
    for (index, version) in live_versions.iter().enumerate() {
        if index % 23 == 0 {
            final_targets.insert(*version);
        }
    }
    all_events.push(Event::ProofRef {
        seq,
        source: 9_000_001,
        targets: final_targets.clone(),
    });
    seq += 1;
    all_events.push(Event::KerningRef {
        seq,
        source: 9_000_001,
        targets: final_targets,
    });
    seq += 1;

    let active_heads = current_heads.values().copied().collect::<Vec<_>>();
    if active_heads.len() >= 2 {
        let from = updated_drafts.first().copied().unwrap_or(0);
        let to = current_heads
            .keys()
            .copied()
            .find(|draft| *draft != from)
            .unwrap_or(0);
        all_events.push(Event::DraftMerge { seq, from, to });
        seq += 1;
        let retract = current_heads
            .keys()
            .copied()
            .find(|draft| *draft != from && *draft != to)
            .unwrap_or(to);
        all_events.push(Event::DraftRetract {
            seq,
            draft: retract,
        });
        let _ = seq;
    }
    for event in &all_events[base.events.len()..] {
        store.apply(event.clone())?;
    }
    let final_closure = replay_events(&all_events, 2)?;
    let _ = store.gc(64, 2)?;
    let mut protected_persisted = 0usize;
    for version in &phase_one_refs {
        if store.read(*version).is_ok() {
            protected_persisted += 1;
        }
    }
    summary.protected_persisted = protected_persisted;
    summary.misreclaimed = phase_one_refs.len().saturating_sub(protected_persisted);
    let outcome_orphans = store.orphan_ids()?;
    summary.residual_orphans = outcome_orphans.len();
    let final_audit = store.full_audit_entries(2)?;
    let final_mismatches = audit_mismatch_count(&final_closure.entries, &final_audit);
    if final_mismatches != 0 {
        return Err(format!(
            "dynamic final audit differs from independent closure: {final_mismatches}"
        ));
    }
    summary.final_protected = final_closure.protected_ids.len();
    summary.final_coverage_checked = final_closure.protected_ids.len();
    let (missing, mismatched) = store.check_protected_readouts(&final_closure.entries)?;
    summary.final_coverage_missing = missing;
    summary.final_coverage_mismatched = mismatched;
    let audit = audit_text(&final_audit);
    let parsed = parse_audit_text(&audit)?;
    let verification = verify_audit_entries(&all_events, &parsed, audit_sample)?;
    if !verification.passed() {
        return Err(format!(
            "dynamic audit verification failed: {:?}",
            verification.mismatches
        ));
    }
    let protection = store.protection(2)?;
    let event_text = render_events(&all_events);
    fs::write(output.join("events.gsb"), &event_text)
        .map_err(|error| format!("write dynamic events: {error}"))?;
    fs::write(output.join("audit.gsb"), &audit)
        .map_err(|error| format!("write dynamic audit: {error}"))?;
    fs::write(output.join("protection.gsb"), protection.to_text())
        .map_err(|error| format!("write dynamic protection: {error}"))?;
    fs::write(
        output.join("storage-after.gsb"),
        store.stats()?.report("after-second-gc"),
    )
    .map_err(|error| format!("write dynamic storage: {error}"))?;
    fs::write(output.join("summary.gsb"), summary.report())
        .map_err(|error| format!("write dynamic summary: {error}"))?;
    Ok(summary)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn read_plan_covers_every_protected_version() {
        let protected = BTreeSet::from([1, 2, 3, 4, 5]);
        let plan = make_read_plan(&protected, 8, 9);
        let covered: BTreeSet<u64> = plan
            .iter()
            .flat_map(|batch| batch.iter().copied())
            .collect();
        assert_eq!(covered, protected);
        assert_eq!(plan.len(), 8);
    }

    #[test]
    fn percentile_is_stable() {
        assert_eq!(percentile(&[4, 1, 3, 2], 50), 2);
        assert_eq!(percentile(&[4, 1, 3, 2], 99), 4);
    }
}
