from __future__ import annotations

import json
from pathlib import Path


def _write_json(path: Path, payload) -> None:
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=False), encoding="utf-8")


def _write_jsonl(path: Path, rows) -> None:
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


def export_ledger(out_dir: str | Path, bundle: dict) -> dict[str, str]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    paths: dict[str, str] = {}

    def emit(name: str, payload, lines: bool = False):
        path = out / name
        if lines:
            _write_jsonl(path, payload)
        else:
            _write_json(path, payload)
        paths[name] = str(path)

    emit("run_config.json", bundle["config"])
    emit("sample_summary.json", bundle["sample_summary"])
    emit("chunk_inventory.jsonl", bundle["chunk_inventory"]["per_sample"], lines=True)
    emit("chunk_inventory_summary.json", {k: v for k, v in bundle["chunk_inventory"].items() if k != "per_sample"})

    merge_rows = []
    for chunk_merge in bundle["merges"]:
        for entry in chunk_merge.entries:
            row = {"chunk_id": chunk_merge.chunk_id, "sample_id": chunk_merge.sample_id}
            row.update(entry.to_record())
            merge_rows.append(row)
    emit("merge_records.jsonl", merge_rows, lines=True)

    emit("reduction_tree.json", bundle["tree_shape"])
    tree_rows = [record for level in bundle["tree_ledger"] for record in level]
    emit("reduction_tree_ledger.jsonl", tree_rows, lines=True)

    gradient_rows = []
    for row_index, row_value in enumerate(bundle["fp32_table"]):
        gradient_rows.append(
            {
                "embedding_index": row_index,
                "fp32_gradient": row_value.tolist(),
                "participating_chunks": bundle["participation"][str(row_index)],
            }
        )
    emit("gradient_ledger.jsonl", gradient_rows, lines=True)
    emit("gradient_table_fp32.json", bundle["fp32_table"].tolist())

    low = bundle["low_precision"]
    emit("fp16_error_by_row.jsonl", low["row_reports"], lines=True)
    emit("fp16_error_components.jsonl", low["component_details"], lines=True)
    emit("fp16_error_summary.json", {
        "band_totals": low["band_totals"],
        "saturation_events": low["saturation_events"],
        "tree_shape": low["tree_shape"],
    })

    emit("reference_gather_log.jsonl", bundle["reference_log"], lines=True)
    emit("gradient_comparison.json", bundle["gradient_comparison"])
    emit("merge_count_comparison.json", bundle["merge_comparison"])
    emit("cross_chunk_isolation.json", bundle["isolation"])
    emit("shuffle_invariance.json", bundle["shuffle"])
    emit("shuffle_merge_invariance.json", bundle["shuffle_merge"])

    index = {
        "files": paths,
        "lookup_hint": {
            "by_embedding_row": "gradient_ledger.jsonl / fp16_error_by_row.jsonl filter embedding_index",
            "by_chunk": "merge_records.jsonl / chunk_inventory.jsonl / reduction_tree_ledger.jsonl filter chunk_id or node",
        },
    }
    emit("ledger_index.json", index)
    return paths


def query_ledger(out_dir: str | Path, row: int | None = None, chunk: str | None = None) -> dict:
    out = Path(out_dir)
    result: dict = {"row": row, "chunk": chunk, "gradient": None, "errors": None, "merges": [], "chunk_inventory": None}
    if row is not None:
        for line in (out / "gradient_ledger.jsonl").read_text(encoding="utf-8").splitlines():
            record = json.loads(line)
            if record["embedding_index"] == row:
                result["gradient"] = record
        for line in (out / "fp16_error_by_row.jsonl").read_text(encoding="utf-8").splitlines():
            record = json.loads(line)
            if record["embedding_index"] == row:
                result["errors"] = record
    if chunk is not None:
        for line in (out / "merge_records.jsonl").read_text(encoding="utf-8").splitlines():
            record = json.loads(line)
            if record["chunk_id"] == chunk:
                result["merges"].append(record)
        for line in (out / "chunk_inventory.jsonl").read_text(encoding="utf-8").splitlines():
            record = json.loads(line)
            if record["chunk_id"] == chunk:
                result["chunk_inventory"] = record
    return result
