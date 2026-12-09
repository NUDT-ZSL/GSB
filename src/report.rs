//! Serialization of the cumulative account, run metrics and incremental
//! snapshots to JSON.  Writers are streamed so large accepted-key sets do
//! not need a second in-memory copy.

use crate::drive::BlockTiming;
use crate::ledger::Ledger;
use crate::model::append_json_escaped_bytes;
use std::io::{self, Write};

pub struct AccountMeta<'a> {
    pub scheme: &'a str,
    pub input: &'a str,
    pub policy: &'a str,
    pub decisions_path: &'a str,
    pub elapsed_ns: u64,
    pub peak_rss_kb: u64,
    pub timing: &'a BlockTiming,
}

fn write_json_key_bytes<W: Write>(w: &mut W, key: &[u8]) -> io::Result<()> {
    w.write_all(b"\"")?;
    let mut tmp = String::new();
    append_json_escaped_bytes(&mut tmp, key);
    w.write_all(tmp.as_bytes())?;
    w.write_all(b"\"")
}

/// Write the full cumulative account document.
pub fn write_account<W: Write>(ledger: &Ledger, meta: &AccountMeta<'_>, w: &mut W) -> io::Result<()> {
    let bytes = ledger.bytes_seen();
    let elapsed_s = meta.elapsed_ns as f64 / 1_000_000_000.0;
    let throughput = if elapsed_s > 0.0 {
        bytes as f64 / (1024.0 * 1024.0) / elapsed_s
    } else {
        0.0
    };
    let p95_ns = meta.timing.percentile_ns(0.95);
    let max_ns = meta.timing.max_ns();

    w.write_all(b"{\n")?;
    write!(w, "  \"tool\": \"gsb-ledger\",\n")?;
    write!(w, "  \"version\": \"1.0.0\",\n")?;
    write!(w, "  \"scheme\": \"{}\",\n", meta.scheme)?;
    write_json_string_field(w, "input", meta.input, true)?;
    w.write_all(b",\n")?;
    write_json_string_field(w, "policy", meta.policy, true)?;
    w.write_all(b",\n")?;
    write_json_string_field(w, "decisions", meta.decisions_path, true)?;
    w.write_all(b",\n")?;
    write!(w, "  \"input_bytes\": {bytes},\n")?;
    write!(w, "  \"bytes_seen\": {bytes},\n")?;
    write!(w, "  \"complete_records\": {},\n", ledger.complete_records())?;
    write!(w, "  \"tail_incomplete\": {},\n", ledger.tail_incomplete())?;
    write!(w, "  \"accepted\": {},\n", ledger.accepted_count())?;
    write!(w, "  \"rejected\": {},\n", ledger.rejected_count())?;

    w.write_all(b"  \"accepted_by_layer\": {")?;
    let mut first = true;
    for (layer, count) in ledger.accepted_by_layer() {
        if !first {
            w.write_all(b", ")?;
        }
        first = false;
        write!(w, "\"{layer}\": {count}")?;
    }
    w.write_all(b"},\n")?;

    w.write_all(b"  \"accepted_by_sampling_layer\": {")?;
    first = true;
    for (sl, count) in ledger.accepted_by_sampling_layer() {
        if !first {
            w.write_all(b", ")?;
        }
        first = false;
        write_json_key_bytes(w, sl.as_bytes())?;
        write!(w, ": {count}")?;
    }
    w.write_all(b"},\n")?;

    w.write_all(b"  \"rejected_by_category\": {")?;
    first = true;
    for (cat, count) in ledger.rejected_by_category() {
        if !first {
            w.write_all(b", ")?;
        }
        first = false;
        write!(w, "\"{cat}\": {count}")?;
    }
    w.write_all(b"},\n")?;

    w.write_all(b"  \"observed_layer_text\": {")?;
    first = true;
    for (text, count) in ledger.observed_layer_text() {
        if !first {
            w.write_all(b", ")?;
        }
        first = false;
        write_json_key_bytes(w, text.as_bytes())?;
        write!(w, ": {count}")?;
    }
    w.write_all(b"},\n")?;

    let table = ledger.key_table();
    write!(w, "  \"accepted_sample_count\": {},\n", table.len())?;

    w.write_all(b"  \"accepted_sample_keys\": [")?;
    for (i, slot_idx) in table.order_slots().iter().enumerate() {
        let view = table.slot(*slot_idx);
        if i > 0 {
            w.write_all(b",")?;
        }
        w.write_all(b"\n    ")?;
        write_json_key_bytes(w, view.key)?;
    }
    if !table.order_slots().is_empty() {
        w.write_all(b"\n  ")?;
    }
    w.write_all(b"],\n")?;

    w.write_all(b"  \"first_accept\": {")?;
    for (i, slot_idx) in table.order_slots().iter().enumerate() {
        let view = table.slot(*slot_idx);
        if i > 0 {
            w.write_all(b",")?;
        }
        w.write_all(b"\n    ")?;
        write_json_key_bytes(w, view.key)?;
        write!(
            w,
            ": {{\"seq\": {}, \"byte_start\": {}}}",
            view.owner.seq, view.owner.byte_start
        )?;
    }
    if !table.order_slots().is_empty() {
        w.write_all(b"\n  ")?;
    }
    w.write_all(b"},\n")?;

    write!(w, "  \"peak_rss_kb\": {},\n", meta.peak_rss_kb)?;
    write!(w, "  \"elapsed_ns\": {},\n", meta.elapsed_ns)?;
    write!(w, "  \"throughput_mib_s\": {throughput:.6},\n")?;
    write!(
        w,
        "  \"block_latency\": {{\"chunks\": {}, \"latency_samples\": {}, \
         \"total_block_ns\": {}, \"p95_ns\": {p95_ns}, \"max_ns\": {max_ns}, \
         \"p95_ms\": {:.6}, \"max_ms\": {:.6}}}\n",
        meta.timing.chunks,
        meta.timing.samples_ns.len(),
        meta.timing.total_block_ns,
        p95_ns as f64 / 1_000_000.0,
        max_ns as f64 / 1_000_000.0,
    )?;
    w.write_all(b"}\n")?;
    Ok(())
}

/// Compact incremental snapshot of the cumulative account at a prefix.
pub fn write_snapshot<W: Write>(ledger: &Ledger, bytes_seen: u64, w: &mut W) -> io::Result<()> {
    w.write_all(b"{")?;
    write!(w, "\"bytes_seen\":{bytes_seen},")?;
    write!(w, "\"complete_records\":{},", ledger.complete_records())?;
    write!(w, "\"tail_incomplete\":{},", ledger.tail_incomplete())?;
    write!(w, "\"accepted\":{},", ledger.accepted_count())?;
    write!(w, "\"rejected\":{},", ledger.rejected_count())?;
    w.write_all(b"\"accepted_by_layer\":{")?;
    let mut first = true;
    for (layer, count) in ledger.accepted_by_layer() {
        if !first {
            w.write_all(b",")?;
        }
        first = false;
        write!(w, "\"{layer}\":{count}")?;
    }
    w.write_all(b"},")?;
    w.write_all(b"\"accepted_by_sampling_layer\":{")?;
    first = true;
    for (sl, count) in ledger.accepted_by_sampling_layer() {
        if !first {
            w.write_all(b",")?;
        }
        first = false;
        write_json_key_bytes(w, sl.as_bytes())?;
        write!(w, ":{count}")?;
    }
    w.write_all(b"}")?;
    write!(w, ",\"accepted_key_count\":{}", ledger.key_table().len())?;
    w.write_all(b"}\n")?;
    Ok(())
}

fn write_json_string_field<W: Write>(w: &mut W, key: &str, value: &str, _first: bool) -> io::Result<()> {
    w.write_all(b"  \"")?;
    w.write_all(key.as_bytes())?;
    w.write_all(b"\": \"")?;
    let mut tmp = String::new();
    crate::model::append_json_escaped(&mut tmp, value);
    w.write_all(tmp.as_bytes())?;
    w.write_all(b"\"")?;
    Ok(())
}

pub struct MetricsView<'a> {
    pub scheme: &'a str,
    pub input: &'a str,
    pub input_bytes: u64,
    pub elapsed_ns: u64,
    pub throughput_mib_s: f64,
    pub peak_rss_kb: u64,
    pub decisions_written: usize,
    pub timing: &'a BlockTiming,
}

/// Write the standalone metrics JSON document (one object + newline).
pub fn write_metrics<W: Write>(w: &mut W, m: &MetricsView<'_>) -> io::Result<()> {
    let p50 = m.timing.percentile_ns(0.50);
    let p95 = m.timing.percentile_ns(0.95);
    let p99 = m.timing.percentile_ns(0.99);
    let max = m.timing.max_ns();
    w.write_all(b"{")?;
    write_json_string_field(w, "scheme", m.scheme, true)?;
    w.write_all(b",")?;
    write_json_string_field(w, "input", m.input, true)?;
    write!(w, ",\"input_bytes\":{}", m.input_bytes)?;
    write!(w, ",\"elapsed_ns\":{}", m.elapsed_ns)?;
    write!(w, ",\"throughput_mib_s\":{:.6}", m.throughput_mib_s)?;
    write!(w, ",\"peak_rss_kb\":{}", m.peak_rss_kb)?;
    write!(w, ",\"decisions_written\":{}", m.decisions_written)?;
    w.write_all(b",\"block_latency\":{")?;
    write!(w, "\"chunks\":{}", m.timing.chunks)?;
    write!(w, ",\"latency_samples\":{}", m.timing.samples_ns.len())?;
    write!(w, ",\"total_block_ns\":{}", m.timing.total_block_ns)?;
    write!(w, ",\"p50_ns\":{p50}")?;
    write!(w, ",\"p95_ns\":{p95}")?;
    write!(w, ",\"p99_ns\":{p99}")?;
    write!(w, ",\"max_ns\":{max}")?;
    write!(w, ",\"p95_ms\":{:.6}", p95 as f64 / 1_000_000.0)?;
    write!(w, ",\"max_ms\":{:.6}", max as f64 / 1_000_000.0)?;
    w.write_all(b"}}\n")?;
    Ok(())
}
