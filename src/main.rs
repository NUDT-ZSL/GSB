use std::env;
use std::fs;
use std::path::PathBuf;

use glyph_gc::audit::{
    parse_audit_text, verify_audit_entries, verify_audit_file, verify_protection_file,
};
use glyph_gc::bench::{run_acceptance, AcceptanceConfig};
use glyph_gc::closure::{audit_text, replay_events};
use glyph_gc::generator::{generate_stream, GenerateConfig};
use glyph_gc::model::{parse_events_text, Event, REPORT_HEADER};
use glyph_gc::service::{serve, ServiceConfig};
use glyph_gc::store::Store;

fn main() {
    if let Err(error) = run() {
        eprintln!("error: {error}");
        std::process::exit(1);
    }
}

fn run() -> Result<(), String> {
    let args: Vec<String> = env::args().skip(1).collect();
    let Some(command) = args.first().map(String::as_str) else {
        print_help();
        return Ok(());
    };
    match command {
        "help" | "-h" | "--help" => {
            print_help();
            Ok(())
        }
        "version" | "--version" | "-V" => {
            println!("glyph-gc {}", env!("CARGO_PKG_VERSION"));
            Ok(())
        }
        "generate" => command_generate(&args[1..]),
        "analyze" => command_analyze(&args[1..]),
        "gc" => command_gc(&args[1..]),
        "verify" => command_verify(&args[1..]),
        "acceptance" | "bench" => command_acceptance(&args[1..]),
        "service" => command_service(&args[1..]),
        other => Err(format!("unknown command {other:?}; run `glyph-gc help`")),
    }
}

fn command_generate(args: &[String]) -> Result<(), String> {
    if has_flag(args, "--help") {
        println!(
            "glyph-gc generate [--seed N] [--versions N] [--drafts N] [--out PATH] [--no-final-refs]"
        );
        return Ok(());
    }
    let seed = get_u64(args, "--seed")?.unwrap_or(7);
    let versions = get_usize(args, "--versions")?.unwrap_or(60_000);
    let drafts = get_usize(args, "--drafts")?.unwrap_or(800);
    let out = PathBuf::from(
        get_value(args, "--out")?.unwrap_or_else(|| "artifacts/generated/events.gsb".to_string()),
    );
    let final_references = !has_flag(args, "--no-final-refs");
    if let Some(parent) = out.parent() {
        fs::create_dir_all(parent)
            .map_err(|error| format!("create {}: {error}", parent.display()))?;
    }
    let generated = generate_stream(&GenerateConfig {
        seed,
        versions,
        drafts,
        final_references,
    });
    let text = events_text(&generated.events);
    fs::write(&out, &text).map_err(|error| format!("write {}: {error}", out.display()))?;
    println!(
        "{REPORT_HEADER}\npath={}\nseed={}\nversions={}\nkerning_events={}\nproof_events={}\nwithdrawn_proofs={}\nretract_events={}\nmerge_events={}\nfinal_reference_ids={}\n",
        out.display(),
        seed,
        generated.counts.version_events,
        generated.counts.kerning_events,
        generated.counts.proof_events,
        generated.counts.withdrawn_proofs,
        generated.counts.retract_events,
        generated.counts.merge_events,
        generated.final_reference_ids.len()
    );
    Ok(())
}

fn command_analyze(args: &[String]) -> Result<(), String> {
    if has_flag(args, "--help") {
        println!(
            "glyph-gc analyze --events PATH [--out DIR] [--audit PATH] [--protection PATH] [--round N]"
        );
        return Ok(());
    }
    let events_path = required_path(args, "--events")?;
    let round = get_u64(args, "--round")?.unwrap_or(1);
    let out_dir =
        PathBuf::from(get_value(args, "--out")?.unwrap_or_else(|| "artifacts/analyze".to_string()));
    fs::create_dir_all(&out_dir)
        .map_err(|error| format!("create {}: {error}", out_dir.display()))?;
    let audit_path = get_value(args, "--audit")?
        .map(PathBuf::from)
        .unwrap_or_else(|| out_dir.join("audit.gsb"));
    let protection_path = get_value(args, "--protection")?
        .map(PathBuf::from)
        .unwrap_or_else(|| out_dir.join("protection.gsb"));
    let events = read_events(&events_path)?;
    let closure = replay_events(&events, round)?;
    fs::write(&audit_path, closure.audit_text())
        .map_err(|error| format!("write {}: {error}", audit_path.display()))?;
    fs::write(&protection_path, closure.protection_text())
        .map_err(|error| format!("write {}: {error}", protection_path.display()))?;
    println!(
        "{REPORT_HEADER}\nstream_versions={}\nreachable={}\nreference_protected={}\norphans={}\naudit={}\nprotection={}\n",
        closure.entries.len(),
        closure.reachable_count,
        closure.reference_protected_count,
        closure.reclaimed_count,
        audit_path.display(),
        protection_path.display()
    );
    Ok(())
}

fn command_gc(args: &[String]) -> Result<(), String> {
    if has_flag(args, "--help") {
        println!("glyph-gc gc --events PATH [--out DIR] [--batch N] [--round N] [--sample N]");
        return Ok(());
    }
    let events_path = required_path(args, "--events")?;
    let out_dir =
        PathBuf::from(get_value(args, "--out")?.unwrap_or_else(|| "artifacts/gc".to_string()));
    fs::create_dir_all(&out_dir)
        .map_err(|error| format!("create {}: {error}", out_dir.display()))?;
    let batch = get_usize(args, "--batch")?.unwrap_or(128);
    let round = get_u64(args, "--round")?.unwrap_or(1);
    let sample = get_usize(args, "--sample")?.unwrap_or(200);
    let events = read_events(&events_path)?;
    let store = Store::from_events(&events)?;
    let before = store.stats()?;
    fs::write(
        out_dir.join("storage-before.gsb"),
        before.report("before-gc"),
    )
    .map_err(|error| format!("write before storage: {error}"))?;
    let outcome = store.gc(batch, round)?;
    let after = store.stats()?;
    fs::write(out_dir.join("storage-after.gsb"), after.report("after-gc"))
        .map_err(|error| format!("write after storage: {error}"))?;
    let audit = audit_text(&store.full_audit_entries(round)?);
    let protection = store.protection(round)?.to_text();
    let audit_path = out_dir.join("audit.gsb");
    let protection_path = out_dir.join("protection.gsb");
    fs::write(&audit_path, &audit).map_err(|error| format!("write audit: {error}"))?;
    fs::write(&protection_path, &protection)
        .map_err(|error| format!("write protection: {error}"))?;
    let parsed_audit = parse_audit_text(&audit)?;
    let verification = verify_audit_entries(&events, &parsed_audit, sample)?;
    let summary = format!(
        "{REPORT_HEADER}\nbefore_occupied={}\nafter_occupied={}\nreclaimed={}\norphans={}\nresidual_orphans={}\nprotected={}\naudit_all_consistent={}\n",
        outcome.before_occupied,
        outcome.after_occupied,
        outcome.removed.len(),
        parsed_audit
            .iter()
            .filter(|entry| entry.verdict == glyph_gc::model::Verdict::Reclaimed)
            .count(),
        outcome.residual_orphans,
        protection
            .lines()
            .filter(|line| line.starts_with("V\t"))
            .count(),
        verification.all_consistent
    );
    fs::write(out_dir.join("summary.gsb"), &summary)
        .map_err(|error| format!("write summary: {error}"))?;
    println!("{summary}");
    Ok(())
}

fn command_verify(args: &[String]) -> Result<(), String> {
    if has_flag(args, "--help") {
        println!(
            "glyph-gc verify --events PATH --audit PATH [--protection PATH] [--sample N] [--out PATH]"
        );
        return Ok(());
    }
    let events_path = required_path(args, "--events")?;
    let audit_path = required_path(args, "--audit")?;
    let sample = get_usize(args, "--sample")?.unwrap_or(200);
    let verification = verify_audit_file(&events_path, &audit_path, sample)?;
    let report = verification.report();
    println!("{report}");
    if let Some(out) = get_value(args, "--out")? {
        let out = PathBuf::from(out);
        fs::write(&out, &report).map_err(|error| format!("write {}: {error}", out.display()))?;
    }
    if let Some(protection) = get_value(args, "--protection")? {
        let verification = verify_protection_file(&events_path, &PathBuf::from(protection))?;
        let protection_report = format!(
            "{REPORT_HEADER}\nrelation_checked={}\nrelation_consistent={}\nversion_checked={}\nversion_consistent={}\nmismatches={}\n",
            verification.relation_checked,
            verification.relation_consistent,
            verification.version_checked,
            verification.version_consistent,
            if verification.mismatches.is_empty() {
                String::new()
            } else {
                verification.mismatches.join(",")
            }
        );
        println!("{protection_report}");
    }
    if !verification.passed() {
        return Err("audit verification failed".to_string());
    }
    Ok(())
}

fn command_acceptance(args: &[String]) -> Result<(), String> {
    if has_flag(args, "--help") {
        println!(
            "glyph-gc acceptance [--out DIR] [--seed N] [--streams N] [--stream-versions N]\n\
             [--stream-drafts N] [--versions N] [--drafts N] [--reads N] [--workers N]\n\
             [--gc-batch N] [--dynamic-versions N] [--dynamic-drafts N] [--sample N]"
        );
        return Ok(());
    }
    let out_dir = PathBuf::from(
        get_value(args, "--out")?.unwrap_or_else(|| "artifacts/acceptance".to_string()),
    );
    let mut config = AcceptanceConfig::default();
    if let Some(value) = get_u64(args, "--seed")? {
        config.seed = value;
    }
    if let Some(value) = get_usize(args, "--streams")? {
        config.closure_streams = value;
    }
    if let Some(value) = get_usize(args, "--stream-versions")? {
        config.stream_versions = value;
    }
    if let Some(value) = get_usize(args, "--stream-drafts")? {
        config.stream_drafts = value;
    }
    if let Some(value) = get_usize(args, "--versions")? {
        config.large_versions = value;
    }
    if let Some(value) = get_usize(args, "--drafts")? {
        config.large_drafts = value;
    }
    if let Some(value) = get_usize(args, "--reads")? {
        config.read_batches = value;
    }
    if let Some(value) = get_usize(args, "--workers")? {
        config.read_workers = value.max(1);
    }
    if let Some(value) = get_usize(args, "--gc-batch")? {
        config.gc_batch = value.max(1);
    }
    if let Some(value) = get_usize(args, "--dynamic-versions")? {
        config.dynamic_versions = value;
    }
    if let Some(value) = get_usize(args, "--dynamic-drafts")? {
        config.dynamic_drafts = value;
    }
    if let Some(value) = get_usize(args, "--sample")? {
        config.audit_sample = value;
    }
    let report = run_acceptance(&out_dir, &config)?;
    println!("{report}");
    if !report.contains("result=PASS") {
        return Err("acceptance result is not PASS".to_string());
    }
    Ok(())
}

fn command_service(args: &[String]) -> Result<(), String> {
    if has_flag(args, "--help") {
        println!(
            "glyph-gc service --events PATH [--bind 127.0.0.1:8099] [--out DIR] [--gc-batch N]"
        );
        return Ok(());
    }
    let events_path = required_path(args, "--events")?;
    let mut config = ServiceConfig::default();
    if let Some(value) = get_value(args, "--bind")? {
        config.bind_addr = value;
    }
    if let Some(value) = get_value(args, "--out")? {
        config.output_dir = PathBuf::from(value);
    }
    if let Some(value) = get_usize(args, "--gc-batch")? {
        config.gc_batch = value.max(1);
    }
    serve(&events_path, &config)
}

fn events_text(events: &[Event]) -> String {
    let mut text = String::with_capacity(events.len() * 120 + 32);
    text.push_str(glyph_gc::model::EVENTS_HEADER);
    text.push('\n');
    for event in events {
        text.push_str(&event.to_line());
        text.push('\n');
    }
    text
}

fn read_events(path: &PathBuf) -> Result<Vec<Event>, String> {
    let text =
        fs::read_to_string(path).map_err(|error| format!("read {}: {error}", path.display()))?;
    parse_events_text(&text)
}

fn required_path(args: &[String], name: &str) -> Result<PathBuf, String> {
    get_value(args, name)?
        .map(PathBuf::from)
        .ok_or_else(|| format!("missing required option {name}"))
}

fn get_value(args: &[String], name: &str) -> Result<Option<String>, String> {
    let mut index = 0usize;
    while index < args.len() {
        if args[index] == name {
            return args
                .get(index + 1)
                .cloned()
                .map(Some)
                .ok_or_else(|| format!("{name} requires a value"));
        }
        index += 1;
    }
    Ok(None)
}

fn get_u64(args: &[String], name: &str) -> Result<Option<u64>, String> {
    get_value(args, name)?
        .map(|value| {
            value
                .parse::<u64>()
                .map_err(|_| format!("{name} expects an unsigned integer, got {value:?}"))
        })
        .transpose()
}

fn get_usize(args: &[String], name: &str) -> Result<Option<usize>, String> {
    get_value(args, name)?
        .map(|value| {
            value
                .parse::<usize>()
                .map_err(|_| format!("{name} expects an unsigned integer, got {value:?}"))
        })
        .transpose()
}

fn has_flag(args: &[String], name: &str) -> bool {
    args.iter().any(|arg| arg == name)
}

fn print_help() {
    println!(
        "glyph-gc {}\n\
         \n\
         Commands:\n\
         \x20 generate   Generate a deterministic version-chain event stream.\n\
         \x20 analyze    Replay events and write independent audit/protection ledgers.\n\
         \x20 gc         Run the online reclaimer once and write before/after storage reports.\n\
         \x20 verify     Recompute the closure from events and verify a persisted audit.\n\
         \x20 acceptance Run the full seeded closure, GC, concurrency and repeatability suite.\n\
         \x20 service    Run the local TCP read/GC service on a loopback address.\n\
         \x20 help       Show this message.\n\
         \n\
         Run `glyph-gc <command> --help` for command-specific options.",
        env!("CARGO_PKG_VERSION")
    );
}
