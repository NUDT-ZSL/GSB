use gsb_ledger::drive::{self, BlockTiming, Scheme};
use gsb_ledger::ledger::Ledger;
use gsb_ledger::policy::Policy;
use gsb_ledger::report;
use std::fs::File;
use std::io::{BufReader, BufWriter, Read, Write};
use std::path::Path;

struct Args {
    command: String,
    input: Option<String>,
    policy: Option<String>,
    scheme: String,
    block_size: usize,
    cuts: Option<String>,
    decisions: Option<String>,
    account: Option<String>,
    metrics: Option<String>,
    snapshots_out: Option<String>,
    snapshot_every_bytes: u64,
}

impl Default for Args {
    fn default() -> Self {
        Args {
            command: "run".to_string(),
            input: None,
            policy: None,
            scheme: "byte".to_string(),
            block_size: 1 << 20,
            cuts: None,
            decisions: None,
            account: None,
            metrics: None,
            snapshots_out: None,
            snapshot_every_bytes: 1 << 20,
        }
    }
}

fn parse_args(argv: &[String]) -> Result<Args, String> {
    let mut args = Args::default();
    let owned: Vec<String> = argv.to_vec();
    let mut iter = owned.into_iter().skip(1);
    if let Some(first) = iter.next() {
        if !first.starts_with('-') {
            args.command = first.clone();
        } else {
            set_flag(&mut args, &first, &mut iter)?;
        }
    }
    while let Some(arg) = iter.next() {
        set_flag(&mut args, &arg, &mut iter)?;
    }
    Ok(args)
}

fn set_flag<I>(args: &mut Args, flag: &str, iter: &mut I) -> Result<(), String>
where
    I: Iterator<Item = String>,
{
    let next_value = |iter: &mut I, flag: &str| -> Result<String, String> {
        iter.next()
            .ok_or_else(|| format!("missing value for {flag}"))
    };
    match flag {
        "--input" => args.input = Some(next_value(iter, flag)?),
        "--policy" => args.policy = Some(next_value(iter, flag)?),
        "--scheme" => args.scheme = next_value(iter, flag)?,
        "--block-size" => {
            args.block_size = next_value(iter, flag)?
                .parse::<usize>()
                .map_err(|e| format!("invalid --block-size: {e}"))?
                .max(1);
        }
        "--cuts" => args.cuts = Some(next_value(iter, flag)?),
        "--decisions" => args.decisions = Some(next_value(iter, flag)?),
        "--account" => args.account = Some(next_value(iter, flag)?),
        "--metrics" => args.metrics = Some(next_value(iter, flag)?),
        "--snapshots-out" => args.snapshots_out = Some(next_value(iter, flag)?),
        "--snapshot-every-bytes" => {
            args.snapshot_every_bytes = next_value(iter, flag)?
                .parse::<u64>()
                .map_err(|e| format!("invalid --snapshot-every-bytes: {e}"))?
                .max(1);
        }
        "-h" | "--help" => {
            print_help();
            std::process::exit(0);
        }
        other => return Err(format!("unknown argument: {other}")),
    }
    Ok(())
}

fn print_help() {
    println!(
        "gsb-ledger 1.0.0 - split-invariant geotechnical profile ledger kernel\n\
         \n\
         USAGE:\n  \
         gsb-ledger run --input <profile.tsv> --policy <policy.conf>\n  \
         [--scheme whole|byte|half|middle|weight|burst|fixed|cuts]\n  \
         [--block-size N] [--cuts <offsets.txt>]\n  \
         [--decisions <decisions.jsonl>] [--account <account.json>] [--metrics <metrics.json>]\n  \
         [--snapshots-out <snap.jsonl>] [--snapshot-every-bytes N]\n\
         gsb-ledger version\n"
    );
}

struct SnapshotSink {
    writer: Option<BufWriter<File>>,
    every: u64,
    next_at: u64,
}

impl SnapshotSink {
    fn maybe_write(&mut self, ledger: &Ledger) -> std::io::Result<()> {
        if let Some(writer) = self.writer.as_mut() {
            let seen = ledger.bytes_seen();
            if seen >= self.next_at {
                report::write_snapshot(ledger, seen, writer)?;
                writer.flush()?;
                self.next_at = self.next_at.saturating_add(self.every);
            }
        }
        Ok(())
    }
}

fn run(args: Args) -> Result<(), Box<dyn std::error::Error>> {
    let input = args.input.ok_or("run requires --input")?;
    let policy_path = args.policy.ok_or("run requires --policy")?;
    let decisions_path = args.decisions.ok_or("run requires --decisions")?;
    let account_path = args.account.ok_or("run requires --account")?;
    let metrics_path = args.metrics.ok_or("run requires --metrics")?;
    let scheme = Scheme::parse(&args.scheme)
        .ok_or_else(|| format!("unknown scheme `{}`", args.scheme))?;

    let policy = Policy::load(Path::new(&policy_path))?;
    let mut ledger = Ledger::new(policy);

    let dec_file = File::create(&decisions_path)?;
    let mut dec_writer = BufWriter::new(dec_file);
    let mut decision_count = 0usize;

    let mut snap_sink = match &args.snapshots_out {
        Some(path) => SnapshotSink {
            writer: Some(BufWriter::new(File::create(path)?)),
            every: args.snapshot_every_bytes,
            next_at: args.snapshot_every_bytes,
        },
        None => SnapshotSink {
            writer: None,
            every: args.snapshot_every_bytes,
            next_at: u64::MAX,
        },
    };

    // Streaming sink: each decision is serialized and dropped immediately so
    // even a single giant chunk keeps resident memory at the working set.
    let mut emit = |decision: gsb_ledger::Decision| {
        decision
            .write_jsonl(&mut dec_writer)
            .unwrap_or_else(|err| panic!("failed writing decision JSONL: {err}"));
        decision_count += 1;
    };

    let mut timing = BlockTiming::start();
    let sample_latency = scheme.sample_block_latency();

    if scheme == Scheme::Byte || scheme == Scheme::FixedBlock {
        let file = File::open(&input)?;
        let mut reader = BufReader::with_capacity(1 << 16, file);
        let read_cap = args.block_size.min(1 << 20).max(1);
        let mut buffer = vec![0u8; read_cap];
        let mut chunk_index = 0u64;
        loop {
            let read = reader.read(&mut buffer)?;
            if read == 0 {
                break;
            }
            if scheme == Scheme::Byte {
                for &byte in &buffer[..read] {
                    let one = [byte];
                    let feed_start = std::time::Instant::now();
                    ledger.feed_each(&one, chunk_index, &mut emit);
                    let ns = feed_start.elapsed().as_nanos() as u64;
                    timing.record(ns, false);
                    chunk_index += 1;
                }
            } else {
                let chunk = &buffer[..read];
                let feed_start = std::time::Instant::now();
                ledger.feed_each(chunk, chunk_index, &mut emit);
                let ns = feed_start.elapsed().as_nanos() as u64;
                timing.record(ns, sample_latency);
                chunk_index += 1;
            }
            snap_sink.maybe_write(&ledger)?;
        }
    } else {
        let data = std::fs::read(&input)?;
        let cuts = match &args.cuts {
            Some(path) => drive::read_cuts(path)?,
            None => Vec::new(),
        };
        let ranges = drive::plan_ranges(&data, scheme, args.block_size, &cuts);
        for (chunk_index, range) in ranges.iter().enumerate() {
            let chunk = range.slice(&data);
            let feed_start = std::time::Instant::now();
            ledger.feed_each(chunk, chunk_index as u64, &mut emit);
            let ns = feed_start.elapsed().as_nanos() as u64;
            timing.record(ns, sample_latency);
            snap_sink.maybe_write(&ledger)?;
        }
    }

    ledger.finish_each(&mut emit);
    drop(emit);
    dec_writer.flush()?;
    drop(dec_writer);

    if let Some(writer) = snap_sink.writer.as_mut() {
        writer.flush()?;
    }
    timing.finish();
    let peak_rss_kb = drive::peak_rss_kb();

    let account_file = File::create(&account_path)?;
    let mut account_writer = BufWriter::new(account_file);
    let meta = report::AccountMeta {
        scheme: scheme.code(),
        input: &input,
        policy: &policy_path,
        decisions_path: &decisions_path,
        elapsed_ns: timing.elapsed_ns,
        peak_rss_kb,
        timing: &timing,
    };
    report::write_account(&ledger, &meta, &mut account_writer)?;
    account_writer.flush()?;

    let throughput = if timing.elapsed_ns > 0 {
        ledger.bytes_seen() as f64 / (1024.0 * 1024.0) / (timing.elapsed_ns as f64 / 1e9)
    } else {
        0.0
    };
    let p95_ns = timing.percentile_ns(0.95);
    let max_ns = timing.max_ns();

    let metrics_file = File::create(&metrics_path)?;
    let mut metrics_writer = BufWriter::new(metrics_file);
    report::write_metrics(
        &mut metrics_writer,
        &report::MetricsView {
            scheme: scheme.code(),
            input: &input,
            input_bytes: ledger.bytes_seen(),
            elapsed_ns: timing.elapsed_ns,
            throughput_mib_s: throughput,
            peak_rss_kb,
            decisions_written: decision_count,
            timing: &timing,
        },
    )?;
    metrics_writer.flush()?;

    let summary = format!(
        r#"{{"ok":true,"command":"run","scheme":"{}","input_bytes":{},"decisions_written":{},"accepted":{},"rejected":{},"tail_incomplete":{},"throughput_mib_s":{:.6},"p95_ms":{:.6},"max_ms":{:.6},"peak_rss_kb":{},"account":"{}","decisions":"{}","metrics":"{}"}}"#,
        scheme.code(),
        ledger.bytes_seen(),
        decision_count,
        ledger.accepted_count(),
        ledger.rejected_count(),
        ledger.tail_incomplete(),
        throughput,
        p95_ns as f64 / 1e6,
        max_ns as f64 / 1e6,
        peak_rss_kb,
        json_escape(&account_path),
        json_escape(&decisions_path),
        json_escape(&metrics_path),
    );
    println!("{summary}");
    Ok(())
}

fn json_escape(value: &str) -> String {
    let mut out = String::with_capacity(value.len());
    for ch in value.chars() {
        match ch {
            '\\' => out.push_str("\\\\"),
            '"' => out.push_str("\\\""),
            _ => out.push(ch),
        }
    }
    out
}

fn main() {
    let argv: Vec<String> = std::env::args().collect();
    let args = match parse_args(&argv) {
        Ok(args) => args,
        Err(err) => {
            eprintln!("gsb-ledger: {err}");
            print_help();
            std::process::exit(2);
        }
    };

    let result = match args.command.as_str() {
        "version" | "--version" | "-V" => {
            println!("gsb-ledger {}", env!("CARGO_PKG_VERSION"));
            Ok(())
        }
        "help" | "--help" | "-h" => {
            print_help();
            Ok(())
        }
        "run" => run(args),
        other => Err(format!("unknown subcommand `{other}`").into()),
    };

    if let Err(err) = result {
        eprintln!("gsb-ledger error: {err}");
        std::process::exit(1);
    }
}
