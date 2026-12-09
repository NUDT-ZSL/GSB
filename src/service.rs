use std::fs;
use std::io::{BufRead, BufReader, Write};
use std::net::{TcpListener, TcpStream};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::thread;
use std::time::Duration;

use crate::closure::audit_text;
use crate::model::{parse_events_text, Event, REPORT_HEADER};
use crate::store::Store;

#[derive(Clone, Debug)]
pub struct ServiceConfig {
    pub bind_addr: String,
    pub output_dir: PathBuf,
    pub gc_batch: usize,
}

impl Default for ServiceConfig {
    fn default() -> Self {
        Self {
            bind_addr: "127.0.0.1:8099".to_string(),
            output_dir: PathBuf::from("artifacts/service"),
            gc_batch: 128,
        }
    }
}

pub fn serve(events_path: &Path, config: &ServiceConfig) -> Result<(), String> {
    let events_text = fs::read_to_string(events_path)
        .map_err(|error| format!("read {}: {error}", events_path.display()))?;
    let events: Vec<Event> = parse_events_text(&events_text)?;
    let store = Arc::new(Store::from_events(&events)?);
    fs::create_dir_all(&config.output_dir)
        .map_err(|error| format!("create {}: {error}", config.output_dir.display()))?;
    let listener = TcpListener::bind(&config.bind_addr)
        .map_err(|error| format!("bind {}: {error}", config.bind_addr))?;
    listener
        .set_nonblocking(true)
        .map_err(|error| format!("set listener nonblocking: {error}"))?;
    let address = listener
        .local_addr()
        .map_err(|error| format!("local addr: {error}"))?;
    let address_text = format!("GSB-REPORT-V1\naddress={address}\n");
    fs::write(config.output_dir.join("service-address.gsb"), &address_text)
        .map_err(|error| format!("write service address: {error}"))?;
    println!("LISTEN {address}");
    std::io::stdout().flush().ok();

    let stopping = Arc::new(AtomicBool::new(false));
    while !stopping.load(Ordering::Relaxed) {
        match listener.accept() {
            Ok((stream, _peer)) => {
                let store = store.clone();
                let stopping = stopping.clone();
                let output_dir = config.output_dir.clone();
                let gc_batch = config.gc_batch;
                thread::spawn(move || {
                    if let Err(error) = handle_client(stream, store, stopping, output_dir, gc_batch)
                    {
                        eprintln!("service client error: {error}");
                    }
                });
            }
            Err(error) if error.kind() == std::io::ErrorKind::WouldBlock => {
                thread::sleep(Duration::from_millis(3));
            }
            Err(error) => return Err(format!("accept failed: {error}")),
        }
    }
    println!("STOPPED");
    Ok(())
}

fn handle_client(
    stream: TcpStream,
    store: Arc<Store>,
    stopping: Arc<AtomicBool>,
    output_dir: PathBuf,
    gc_batch: usize,
) -> Result<(), String> {
    stream
        .set_nodelay(true)
        .map_err(|error| format!("set nodelay: {error}"))?;
    let mut reader = BufReader::new(
        stream
            .try_clone()
            .map_err(|error| format!("clone stream: {error}"))?,
    );
    let mut writer = stream;
    let mut line = String::new();
    loop {
        line.clear();
        match reader.read_line(&mut line) {
            Ok(0) => return Ok(()),
            Ok(_) => {}
            Err(error) => return Err(format!("read command: {error}")),
        }
        let command = line.trim_end_matches(['\r', '\n']);
        if command.is_empty() {
            continue;
        }
        let mut fields = command.split_whitespace();
        let verb = fields.next().unwrap_or_default();
        match verb {
            "PING" => writeln!(writer, "OK pong").map_err(io_error)?,
            "READ" => {
                let ids_text = fields.collect::<Vec<_>>().join(" ");
                let ids = match parse_id_list(&ids_text) {
                    Ok(ids) => ids,
                    Err(error) => {
                        writeln!(writer, "ERR {error}").map_err(io_error)?;
                        continue;
                    }
                };
                match store.read_batch(&ids) {
                    Ok(readouts) => {
                        let tokens = readouts
                            .iter()
                            .map(crate::store::Readout::to_token)
                            .collect::<Vec<_>>()
                            .join(",");
                        writeln!(writer, "OK {tokens}").map_err(io_error)?
                    }
                    Err(error) => writeln!(writer, "ERR {error}").map_err(io_error)?,
                }
            }
            "PROTECTED" => {
                let ids = store
                    .protected_ids()?
                    .iter()
                    .map(u64::to_string)
                    .collect::<Vec<_>>()
                    .join(",");
                writeln!(writer, "OK {ids}").map_err(io_error)?
            }
            "STATS" => {
                let stats = store.stats()?;
                let protected = store.protected_ids()?.len();
                writeln!(
                    writer,
                    "OK occupied={} logical_bytes={} resident_bytes={} protected={}",
                    stats.occupied_versions, stats.logical_bytes, stats.resident_bytes, protected
                )
                .map_err(io_error)?
            }
            "GC" => {
                let round = store.round()? + 1;
                let outcome = store.gc(gc_batch, round)?;
                let audit = audit_text(&store.full_audit_entries(round)?);
                let protection = store.protection(round)?.to_text();
                let stats = store.stats()?;
                fs::write(output_dir.join("audit.gsb"), audit)
                    .map_err(|error| format!("write service audit: {error}"))?;
                fs::write(output_dir.join("protection.gsb"), protection)
                    .map_err(|error| format!("write service protection: {error}"))?;
                fs::write(
                    output_dir.join("storage-after.gsb"),
                    stats.report("after-gc"),
                )
                .map_err(|error| format!("write service storage: {error}"))?;
                writeln!(
                    writer,
                    "OK removed={} residual={} occupied={} round={}",
                    outcome.removed.len(),
                    outcome.residual_orphans,
                    outcome.after_occupied,
                    round
                )
                .map_err(io_error)?
            }
            "AUDIT" => {
                let path = fields.collect::<Vec<_>>().join(" ");
                let round = store.round()?.max(1);
                let text = audit_text(&store.full_audit_entries(round)?);
                fs::write(&path, text).map_err(|error| format!("write audit {path}: {error}"))?;
                writeln!(writer, "OK audit {path}").map_err(io_error)?
            }
            "PROTECTION" => {
                let path = fields.collect::<Vec<_>>().join(" ");
                let round = store.round()?.max(1);
                let text = store.protection(round)?.to_text();
                fs::write(&path, text)
                    .map_err(|error| format!("write protection {path}: {error}"))?;
                writeln!(writer, "OK protection {path}").map_err(io_error)?
            }
            "SUMMARY" => {
                let stats = store.stats()?;
                let protected = store.protected_ids()?.len();
                let orphans = store.orphan_ids()?.len();
                let text = format!(
                    "{REPORT_HEADER}\noccupied_versions={}\nprotected_versions={}\norphan_versions={}\nlogical_bytes={}\nresident_bytes={}\n",
                    stats.occupied_versions,
                    protected,
                    orphans,
                    stats.logical_bytes,
                    stats.resident_bytes
                );
                writeln!(writer, "OK {}", text.replace('\n', "|")).map_err(io_error)?
            }
            "SHUTDOWN" | "QUIT" => {
                writeln!(writer, "OK bye").map_err(io_error)?;
                stopping.store(true, Ordering::Relaxed);
                return Ok(());
            }
            other => writeln!(writer, "ERR unknown command {other}").map_err(io_error)?,
        }
    }
}

fn parse_id_list(text: &str) -> Result<Vec<u64>, String> {
    let trimmed = text.trim();
    if trimmed.is_empty() {
        return Err("READ requires at least one version id".to_string());
    }
    trimmed
        .split(',')
        .map(|token| {
            token
                .trim()
                .parse::<u64>()
                .map_err(|_| format!("invalid version id {token:?}"))
        })
        .collect()
}

fn io_error(error: std::io::Error) -> String {
    format!("socket write: {error}")
}
