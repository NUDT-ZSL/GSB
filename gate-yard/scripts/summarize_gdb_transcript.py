#!/usr/bin/env python3
import argparse
import json
import re

THREAD_RE = re.compile(r"^Thread\s+(?P<number>\d+)\s+\(Thread\s+0x[0-9a-fA-F]+(?:\s+\(LWP\s+(?P<lwp>\d+)\))?")
SAMPLE_START_RE = re.compile(r"===GDB_SAMPLE_(?P<index>\d+)_(\d{8}T\d{6})===")
SAMPLE_DONE_RE = re.compile(r"===GDB_SAMPLE_(?P<index>\d+)_DONE===")


def parse_thread_blocks(text):
    lines = text.splitlines()
    blocks = []
    current = None
    for line in lines:
        match = THREAD_RE.match(line)
        if match:
            if current is not None:
                blocks.append(current)
            current = {"number": int(match.group("number")), "lwp": match.group("lwp"),
                      "header": line.strip(), "frames": []}
        elif current is not None:
            if re.match(r"^#\d+\s", line):
                current["frames"].append(line.strip())
            elif line.startswith("Thread ") or line.startswith("(gdb)"):
                pass
    if current is not None:
        blocks.append(current)
    return blocks


def classify(block):
    frames = "\n".join(block["frames"])
    if "pthread_mutex_lock" in frames and "process_one_request" in frames:
        if "src/server.c:306" in frames:
            return "legacy_global_lock_waiter"
        return "process_request_mutex_waiter"
    if "gate_business_run_schedule" in frames and "process_one_request" in frames:
        return "long_schedule_holder"
    if "pthread_cond_wait" in frames and "worker_main" in frames:
        return "worker_queue_idle"
    if "pthread_mutex_lock" in frames and "log_event" in frames:
        return "log_lock_waiter"
    return "other"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--transcript", required=True)
    parser.add_argument("--output-json", required=True)
    parser.add_argument("--output-text", required=True)
    args = parser.parse_args()
    text = open(args.transcript, "r", encoding="utf-8", errors="replace").read()

    markers = []
    for match in SAMPLE_START_RE.finditer(text):
        markers.append((match.start(), "start", int(match.group("index")), match.group(2)))
    for match in SAMPLE_DONE_RE.finditer(text):
        markers.append((match.start(), "done", int(match.group("index")), None))
    markers.sort()

    samples = []
    current_start = None
    current_index = None
    current_timestamp = None
    for position, kind, index, timestamp in markers:
        if kind == "start":
            current_start = position
            current_index = index
            current_timestamp = timestamp
        elif kind == "done" and current_start is not None and index == current_index:
            segment = text[current_start:position]
            blocks = parse_thread_blocks(segment)
            classified = []
            counts = {}
            for block in blocks:
                category = classify(block)
                counts[category] = counts.get(category, 0) + 1
                classified.append({**block, "category": category})
            representative = {}
            for category in ("legacy_global_lock_waiter", "long_schedule_holder",
                             "worker_queue_idle", "log_lock_waiter"):
                for block in classified:
                    if block["category"] == category:
                        representative[category] = {
                            "thread": block["number"], "lwp": block["lwp"],
                            "header": block["header"], "frames": block["frames"][:8],
                        }
                        break
            samples.append({
                "sample": current_index, "timestamp": current_timestamp,
                "thread_blocks": len(blocks), "counts": counts,
                "representative": representative,
            })
            current_start = None

    aggregate = {}
    for sample in samples:
        for category, count in sample["counts"].items():
            aggregate[category] = aggregate.get(category, 0) + count
    payload = {"transcript": args.transcript, "samples": samples, "aggregate_thread_observations": aggregate}
    with open(args.output_json, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)

    lines = ["GDB live all-thread attribution summary", f"transcript={args.transcript}", ""]
    for sample in samples:
        lines.append(f"Sample {sample['sample']} timestamp={sample['timestamp']} threads={sample['thread_blocks']}")
        lines.append("  counts=" + json.dumps(sample["counts"], ensure_ascii=False, sort_keys=True))
        waiter = sample["representative"].get("legacy_global_lock_waiter")
        holder = sample["representative"].get("long_schedule_holder")
        if waiter:
            lines.append(f"  representative waiter Thread {waiter['thread']} LWP {waiter['lwp']}:")
            lines.extend("    " + frame for frame in waiter["frames"][:6])
        if holder:
            lines.append(f"  representative holder Thread {holder['thread']} LWP {holder['lwp']}:")
            lines.extend("    " + frame for frame in holder["frames"][:7])
        lines.append("")
    lines.append("Aggregate thread observations across samples:")
    for category, count in sorted(aggregate.items()):
        lines.append(f"  {category}: {count}")
    with open(args.output_text, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")
    print(json.dumps({"samples": len(samples), "aggregate": aggregate}, ensure_ascii=False, indent=2))
    print(f"wrote {args.output_json} and {args.output_text}")


if __name__ == "__main__":
    main()
