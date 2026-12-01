"""Local offline persistence for batches, run records, snapshots and reviews.

Layout under the records directory::

    batches/<batch_name>/batch.json                 # batch index / latest run
    batches/<batch_name>/annotations.json          # human review annotations
    batches/<batch_name>/runs/<snapshot_id>/        # one reproducible run
        snapshot.json  result.json  feature_matrix.csv
        transform_records.json  candidates.json  lof_evidence.json  skipped.json
    stability/stability_<feature>_<configs>.json    # multi-config comparison

All writes are UTF-8 JSON/CSV and use atomic replace for the small index
files.  No network or external service is involved.
"""

from __future__ import annotations
import csv
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .errors import Code, KernelError
from .util import dump_json, load_json


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class BatchStore:
    def __init__(self, records_dir: str | Path = "records"):
        self.records_dir = Path(records_dir)
        self.batches_dir = self.records_dir / "batches"
        self.stability_dir = self.records_dir / "stability"

    def batch_dir(self, batch_name: str) -> Path:
        return self.batches_dir / batch_name

    def runs_dir(self, batch_name: str) -> Path:
        return self.batch_dir(batch_name) / "runs"

    def batch_index_path(self, batch_name: str) -> Path:
        return self.batch_dir(batch_name) / "batch.json"

    def annotations_path(self, batch_name: str) -> Path:
        return self.batch_dir(batch_name) / "annotations.json"

    def _atomic_write_json(self, path: Path, payload: Any) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                import json

                json.dump(payload, fh, ensure_ascii=False, indent=2)
                fh.write("\n")
            os.replace(tmp_name, path)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

    def load_batch_index(self, batch_name: str) -> dict[str, Any] | None:
        path = self.batch_index_path(batch_name)
        if not path.exists():
            return None
        return load_json(path)

    def load_annotations(self, batch_name: str) -> dict[str, Any]:
        path = self.annotations_path(batch_name)
        if not path.exists():
            return {"batch_name": batch_name, "annotations": [], "history": []}
        doc = load_json(path)
        doc.setdefault("annotations", [])
        doc.setdefault("history", [])
        return doc

    def add_annotation(
        self,
        batch_name: str,
        shard_id: str,
        review: str,
        note: str = "",
        reviewer: str = "",
        snapshot_id: str = "",
        config_fingerprint: str = "",
    ) -> dict[str, Any]:
        doc = self.load_annotations(batch_name)
        annotation = {
            "shard_id": shard_id,
            "review": review,
            "note": note,
            "reviewer": reviewer,
            "updated_at": utc_now_iso(),
            "based_on_snapshot_id": snapshot_id,
            "config_fingerprint": config_fingerprint,
        }
        doc["annotations"] = [a for a in doc["annotations"] if a["shard_id"] != shard_id]
        doc["annotations"].append(annotation)
        doc["history"].append({**annotation, "event": "annotate"})
        doc["updated_at"] = utc_now_iso()
        self._atomic_write_json(self.annotations_path(batch_name), doc)
        return annotation

    def save_run(self, result: dict[str, Any], feature_matrix_csv: str | None = None) -> dict[str, str]:
        batch_name = result["batch_name"]
        snapshot = result["snapshot_id"]
        run_dir = self.runs_dir(batch_name) / snapshot
        run_dir.mkdir(parents=True, exist_ok=True)

        paths = {
            "run_dir": str(run_dir),
            "snapshot_json": str(run_dir / "snapshot.json"),
            "result_json": str(run_dir / "result.json"),
            "feature_matrix_csv": str(run_dir / "feature_matrix.csv"),
            "transform_records_json": str(run_dir / "transform_records.json"),
            "candidates_json": str(run_dir / "candidates.json"),
            "lof_evidence_json": str(run_dir / "lof_evidence.json"),
            "skipped_json": str(run_dir / "skipped.json"),
        }

        dump_json(paths["snapshot_json"], result.get("snapshot", {}))
        dump_json(paths["result_json"], result)
        dump_json(paths["transform_records_json"], result.get("transforms", {}))
        dump_json(paths["candidates_json"], result.get("candidates", []))
        dump_json(paths["lof_evidence_json"], result.get("evidence", []))
        dump_json(paths["skipped_json"], result.get("skipped", []))
        if feature_matrix_csv is not None:
            (run_dir / "feature_matrix.csv").write_text(feature_matrix_csv, encoding="utf-8")

        index = self.load_batch_index(batch_name) or {
            "batch_name": batch_name,
            "created_at": utc_now_iso(),
            "feature_file": result.get("feature_file", {}).get("path"),
            "feature_sha256": result.get("feature_file", {}).get("sha256"),
            "runs": [],
        }
        index["feature_file"] = result.get("feature_file", {}).get("path")
        index["feature_sha256"] = result.get("feature_file", {}).get("sha256")
        index["updated_at"] = utc_now_iso()
        entry = {
            "snapshot_id": snapshot,
            "config_fingerprint": result.get("config_fingerprint"),
            "config_name": result.get("params", {}).get("config_name"),
            "k": result.get("params", {}).get("k"),
            "grouping_description": result.get("grouping_description"),
            "generated_at": result.get("generated_at"),
            "n_processed": result.get("counts", {}).get("processed"),
            "n_candidates": result.get("counts", {}).get("candidates"),
            "run_dir": str(run_dir),
        }
        index["runs"] = [r for r in index.get("runs", []) if r["snapshot_id"] != snapshot]
        index["runs"].append(entry)
        index["runs"].sort(key=lambda r: r["generated_at"])
        index["latest_snapshot"] = snapshot
        self._atomic_write_json(self.batch_index_path(batch_name), index)
        return paths

    def load_run_result(self, batch_name: str, snapshot_id: str | None = None) -> tuple[dict[str, Any], Path]:
        index = self.load_batch_index(batch_name)
        if index is None:
            raise KernelError(
                Code.BATCH_NOT_FOUND,
                f"批次 [{batch_name}] 不存在，可用 `python -m pottery_lof.cli run` 先生成",
                {"batch_name": batch_name, "path": str(self.batch_dir(batch_name))},
            )
        if snapshot_id is None:
            snapshot_id = index.get("latest_snapshot")
        result_path = self.runs_dir(batch_name) / str(snapshot_id) / "result.json"
        if not result_path.exists():
            raise KernelError(
                Code.SNAPSHOT_NOT_FOUND,
                f"批次 [{batch_name}] 下找不到参数快照 [{snapshot_id}]",
                {"batch_name": batch_name, "snapshot_id": snapshot_id},
            )
        return load_json(result_path), result_path.parent

    def save_stability_report(self, report: dict[str, Any]) -> Path:
        self.stability_dir.mkdir(parents=True, exist_ok=True)
        name = (
            f"stability_{report['feature_sha256'][:8]}_"
            f"{report['configs_fingerprint']}.json"
        )
        path = self.stability_dir / name
        dump_json(path, report)
        return path


def render_feature_matrix_csv(bundle) -> str:
    """Render the unified matrix as CSV text (id line + encoded columns)."""
    import io

    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    header = ["原始编号", "表内行号"]
    for col in bundle.transform_records["columns"]:
        if col["kind"] == "categorical":
            header.append(f"{col['column']}__整数编码")
        else:
            scope = "组内z" if bundle.numeric_scope == "group" else "全局z"
            header.append(f"{col['column']}__{scope}")
    writer.writerow(header)
    for i, shard_id in enumerate(bundle.row_ids):
        row = [shard_id, bundle.row_lines[i]]
        for j in range(bundle.matrix.shape[1]):
            value = bundle.matrix[i, j]
            if bundle.columns[j]["kind"] == "categorical":
                row.append(int(value))
            else:
                row.append(f"{value:.6f}")
        writer.writerow(row)
    return buffer.getvalue()


def annotate_review_state(
    result: dict[str, Any],
    annotations_doc: dict[str, Any],
    current_fingerprint: str,
) -> dict[str, Any]:
    """Merge stored annotations into a run result and flag config drift.

    An annotation made under a different computation fingerprint (e.g. the
    organizer changed the grouping column or k) is marked ``stale_config``
    so old judgments are never presented as current basis (requirement 5).
    """
    annotations = annotations_doc.get("annotations", [])
    by_shard = {a["shard_id"]: a for a in annotations}
    stale: list[dict[str, Any]] = []
    current_snapshot = result.get("snapshot_id")

    for annotation in annotations:
        is_stale = annotation.get("config_fingerprint") != current_fingerprint
        enriched = {
            **annotation,
            "stale_config": bool(is_stale),
            "current_snapshot_id": current_snapshot,
            "current_config_fingerprint": current_fingerprint,
        }
        if is_stale:
            stale.append(enriched)

    for candidate in result.get("candidates", []):
        annotation = by_shard.get(candidate["shard_id"])
        if annotation is not None:
            candidate["review"] = {
                "review": annotation["review"],
                "note": annotation.get("note", ""),
                "reviewer": annotation.get("reviewer", ""),
                "updated_at": annotation.get("updated_at"),
                "based_on_snapshot_id": annotation.get("based_on_snapshot_id"),
                "stale_config": annotation.get("config_fingerprint") != current_fingerprint,
            }

    for evidence in result.get("evidence", []):
        annotation = by_shard.get(evidence["shard_id"])
        if annotation is not None:
            evidence["review"] = {
                "review": annotation["review"],
                "updated_at": annotation.get("updated_at"),
                "stale_config": annotation.get("config_fingerprint") != current_fingerprint,
            }

    return {"annotations": annotations, "stale_annotations": stale, "by_shard": by_shard}
