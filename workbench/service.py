"""Task orchestration, fixed-concurrency execution and resumable generation."""

from __future__ import annotations

import hashlib
import json
import threading
import traceback
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from typing import Any

from PIL import Image

from .artifacts import build_contact_sheet, save_png_atomic, write_json_atomic
from .conditioning import build_condition_tensor
from .consistency import compute_consistency
from .database import TaskDatabase
from .generator import generate_raw_frame
from .image_utils import image_pixel_sha256, load_rgb
from .parser import parse_storyboard
from .references import ReferenceResolver
from .reporting import build_generation_log, build_report
from .settings import (
    WorkbenchPaths,
    canonical_json,
    condition_config_payload,
    sha256_text,
)
from .style import project_style


FINGERPRINT_SCHEMA = "storyboard-kf-fingerprint-v1"


class TaskNotFound(LookupError):
    pass


class ArtifactNotFound(LookupError):
    pass


def _safe_reference_details(reference: dict[str, Any] | None) -> dict[str, Any] | None:
    if reference is None:
        return None
    return {
        "kind": reference["kind"],
        "relative_path": reference["relative_path"],
        "size": reference["size"],
        "format": reference["format"],
    }


class TaskService:
    def __init__(
        self,
        config: dict[str, Any],
        paths: WorkbenchPaths,
        start_executor: bool = True,
    ):
        self.config = config
        self.paths = paths.ensure()
        self.database = TaskDatabase(paths.database_path)
        self.resolver = ReferenceResolver(
            paths.reference_root, tuple(config["reference_size"])
        )
        self.reference_manifest_sha256 = self.resolver.manifest_fingerprint()
        workers = int(config["concurrency"]["task_workers"])
        self.executor = (
            ThreadPoolExecutor(max_workers=workers, thread_name_prefix="workbench")
            if start_executor
            else None
        )
        self._lock = threading.RLock()
        self._futures: dict[str, Future[Any]] = {}
        self._running: set[str] = set()
        self._closed = False

    @property
    def task_workers(self) -> int:
        return int(self.config["concurrency"]["task_workers"])

    def compute_fingerprint(self, storyboard: str, seed: int) -> tuple[str, str]:
        normalized = "\n".join(
            line.rstrip() for line in storyboard.replace("\r\n", "\n").split("\n")
        ).strip()
        payload = {
            "schema": FINGERPRINT_SCHEMA,
            "storyboard_sha256": sha256_text(normalized),
            "seed": int(seed),
            "condition_config": condition_config_payload(self.config),
            "reference_manifest_sha256": self.reference_manifest_sha256,
        }
        fingerprint = hashlib.sha256(
            canonical_json(payload).encode("utf-8")
        ).hexdigest()
        return fingerprint, "task_" + fingerprint[:20]

    def submit(
        self,
        storyboard: str,
        seed: int | None = None,
        storyboard_source: str | None = None,
    ) -> dict[str, Any]:
        selected_seed = int(self.config["seed"] if seed is None else seed)
        fingerprint, task_id = self.compute_fingerprint(storyboard, selected_seed)
        existing = self.database.get_task_by_fingerprint(fingerprint)
        if existing:
            self._schedule(task_id)
            return {"task": existing, "idempotent": True}

        normalized_storyboard = storyboard.replace("\r\n", "\n")
        parsed = parse_storyboard(normalized_storyboard, storyboard_source)
        task, was_existing = self.database.create_task(
            task_id=task_id,
            fingerprint=fingerprint,
            storyboard=normalized_storyboard,
            storyboard_sha256=sha256_text(normalized_storyboard.strip()),
            storyboard_source=storyboard_source,
            seed=selected_seed,
            config_version=str(self.config["version"]),
            config=self.config,
            parsed=parsed,
        )
        self._schedule(task_id)
        return {"task": task, "idempotent": was_existing}

    def _schedule(self, task_id: str) -> None:
        if self.executor is None or self._closed:
            return
        with self._lock:
            future = self._futures.get(task_id)
            if future is not None and not future.done():
                return
            if task_id in self._running:
                return
            future = self.executor.submit(self._execute_safe, task_id)
            self._futures[task_id] = future
            future.add_done_callback(
                lambda _: self._futures.pop(task_id, None)
            )

    def _execute_safe(self, task_id: str) -> None:
        try:
            self.execute_task(task_id)
        except Exception as exc:  # pragma: no cover - defensive worker boundary
            task = self.database.get_task(task_id)
            error = {
                "business_code": "SYS000_TASK_FAILED",
                "code": "TASK_FAILED",
                "message": str(exc),
                "traceback": traceback.format_exc(limit=8),
            }
            self.database.update_task(
                task_id,
                status="failed",
                stage="failed",
                error_json=error,
            )
            self.database.append_event(task_id, "task_failed", error)
            if task:
                self.database.append_event(
                    task_id,
                    "task_snapshot",
                    {"status": task["status"]},
                )

    def recover_after_restart(self) -> list[str]:
        tasks = self.database.recover_interrupted_tasks()
        scheduled = []
        for task in tasks:
            self._schedule(task["id"])
            scheduled.append(task["id"])
        return scheduled

    def _task_output_dir(self, task_id: str) -> Path:
        return self.paths.output_root / task_id

    def artifact_path(self, task_id: str, relative_path: str) -> Path:
        task_directory = self._task_output_dir(task_id)
        candidate = (task_directory / relative_path).resolve()
        if not candidate.is_relative_to(task_directory.resolve()):
            raise ArtifactNotFound("artifact path escapes task directory")
        if not candidate.exists():
            raise ArtifactNotFound(relative_path)
        return candidate

    def _artifact_checksum_valid(
        self,
        task_id: str,
        relative_path: str | None,
        expected_sha256: str | None,
    ) -> bool:
        if not relative_path or not expected_sha256:
            return False
        try:
            path = self.artifact_path(task_id, relative_path)
            with Image.open(path) as image:
                digest = image_pixel_sha256(image)
            return digest == expected_sha256
        except Exception:
            return False

    def _existing_shot_is_valid(
        self, task_id: str, shot_row: dict[str, Any]
    ) -> bool:
        if shot_row["status"] != "completed" or not shot_row["result_json"]:
            return False
        return bool(
            self._artifact_checksum_valid(
                task_id, shot_row["raw_path"], shot_row["raw_sha256"]
            )
            and self._artifact_checksum_valid(
                task_id, shot_row["final_path"], shot_row["final_sha256"]
            )
        )

    def _shot_failure(
        self, shot: dict[str, Any], exc: Exception
    ) -> dict[str, Any]:
        return {
            "business_code": "GEN001_SHOT_DECODE_FAILED",
            "code": "SHOT_DECODE_FAILED",
            "message": f"镜头解码失败：{exc}",
            "shot_id": shot["shot_id"],
            "ordinal": shot["ordinal"],
            "shot_number": shot["shot_number"],
            "traceback": traceback.format_exc(limit=6),
        }

    def _render_shot(
        self,
        task: dict[str, Any],
        shot: dict[str, Any],
        style_reference_image: Image.Image,
        config: dict[str, Any],
        resolver: ReferenceResolver,
    ) -> dict[str, Any]:
        references = resolver.resolve_for_shot(shot)
        selected_reference = references["selected_reference"]
        selected_reference_image = ReferenceResolver.load_reference(
            selected_reference
        )
        scene_reference_image = ReferenceResolver.load_reference(
            references["scene_reference"]
        )
        character_reference = references["character_reference"]
        character_reference_image = (
            ReferenceResolver.load_reference(character_reference)
            if character_reference
            else None
        )
        condition = build_condition_tensor(
            shot,
            selected_reference_image,
            style_reference_image,
            config,
        )
        generated = generate_raw_frame(
            shot,
            condition,
            scene_reference_image,
            character_reference_image,
            style_reference_image,
            config,
            int(task["seed"]),
        )
        shot_id = shot["shot_id"]
        raw_relative = f"raw/{shot_id}.png"
        final_relative = f"frames/{shot_id}.png"
        task_directory = self._task_output_dir(task["id"])
        raw_path = task_directory / raw_relative
        final_path = task_directory / final_relative
        raw_image = generated["raw_image"]
        save_png_atomic(raw_image, raw_path)
        final_image, style_report = project_style(
            raw_image,
            generated["shot_seed"],
            config["style"],
        )
        save_png_atomic(final_image, final_path)
        raw_sha256 = image_pixel_sha256(raw_image)
        final_sha256 = image_pixel_sha256(final_image)
        reference_payload = {
            "character_reference": _safe_reference_details(
                references["character_reference"]
            ),
            "scene_reference": _safe_reference_details(
                references["scene_reference"]
            ),
            "selected_reference": _safe_reference_details(selected_reference),
            "reference_kind": references["reference_kind"],
            "degraded": references["degraded"],
            "degradation": references["degradation"],
        }
        result = {
            "shot": shot,
            "condition": condition,
            "generation": {
                "shot_seed": generated["shot_seed"],
                "latent_sha256": generated["latent_sha256"],
                "latent_shape": generated["latent_shape"],
                "steps": generated["steps"],
                "condition_sha256": generated["condition_sha256"],
                "generation_signature": generated["generation_signature"],
                "character_bbox": generated["character_bbox"],
                "character_palette": generated["character_palette"],
                "decoder": generated["decoder"],
            },
            "reference": reference_payload,
            "style_reference": _safe_reference_details(
                resolver.resolve_style_reference()
            ),
            "style": style_report,
            "artifacts": {
                "raw": raw_relative,
                "final": final_relative,
            },
        }
        return {
            "result": result,
            "raw_relative": raw_relative,
            "final_relative": final_relative,
            "raw_sha256": raw_sha256,
            "final_sha256": final_sha256,
        }

    def execute_task(
        self,
        task_id: str,
        interrupt_after: int | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            if task_id in self._running:
                raise RuntimeError(f"task {task_id} is already running")
            self._running.add(task_id)
        try:
            task = self.database.get_task(task_id)
            if task is None:
                raise TaskNotFound(task_id)
            if task["status"] in {"completed", "completed_with_errors"}:
                return {
                    "task_id": task_id,
                    "status": task["status"],
                    "skipped": True,
                }
            self.database.update_task(task_id, status="running", stage="generating")
            self.database.append_event(
                task_id, "task_started", {"stage": "generating"}
            )
            parsed = json.loads(task["parse_json"])
            config = json.loads(task["config_json"])
            task_resolver = ReferenceResolver(
                self.paths.reference_root, tuple(config["reference_size"])
            )
            style_reference = task_resolver.resolve_style_reference()
            style_reference_image = ReferenceResolver.load_reference(
                style_reference
            )
            shallow_rows = self.database.get_shots(task_id)
            processed = 0
            for shot, shot_row in zip(parsed["shots"], shallow_rows):
                if interrupt_after is not None and processed >= interrupt_after:
                    self.database.update_task(
                        task_id, status="queued", stage="interrupted"
                    )
                    self.database.append_event(
                        task_id,
                        "task_interrupted",
                        {
                            "processed_shots": processed,
                            "reason": "controlled test interruption",
                        },
                    )
                    return {
                        "task_id": task_id,
                        "status": "queued",
                        "interrupted": True,
                        "processed_shots": processed,
                    }
                processed += 1
                if self._existing_shot_is_valid(task_id, shot_row):
                    self.database.append_event(
                        task_id,
                        "shot_reused",
                        {"ordinal": shot["ordinal"], "shot_id": shot["shot_id"]},
                    )
                    continue
                self.database.mark_shot_running(task_id, shot["ordinal"])
                try:
                    rendered = self._render_shot(
                        task,
                        shot,
                        style_reference_image,
                        config,
                        task_resolver,
                    )
                    result = rendered["result"]
                    self.database.mark_shot_completed(
                        task_id,
                        shot["ordinal"],
                        result,
                        rendered["raw_relative"],
                        rendered["final_relative"],
                        rendered["raw_sha256"],
                        rendered["final_sha256"],
                      )
                    self.database.append_event(
                        task_id,
                        "shot_completed",
                        {
                            "ordinal": shot["ordinal"],
                            "shot_id": shot["shot_id"],
                            "raw_sha256": rendered["raw_sha256"],
                            "final_sha256": rendered["final_sha256"],
                            "degraded": result["reference"]["degraded"],
                        },
                    )
                    if result["reference"]["degradation"]:
                        self.database.append_event(
                            task_id,
                            "reference_degraded",
                            result["reference"]["degradation"],
                        )
                    if not result["style"]["in_constraints"]:
                        self.database.append_event(
                            task_id,
                            "style_constraint_miss",
                            {
                                "ordinal": shot["ordinal"],
                                "projected": result["style"]["projected"],
                            },
                        )
                except Exception as exc:
                    error = self._shot_failure(shot, exc)
                    self.database.mark_shot_failed(
                        task_id, shot["ordinal"], error
                    )
                    self.database.append_event(
                        task_id, "shot_failed", error
                    )

            shot_rows = self.database.get_shots(task_id)
            consistency = self._compute_consistency_from_rows(
                shot_rows, parsed, config
            )
            contact_sheet_relative = "contact_sheet.png"
            completed_frames = [
                {
                    "path": self.artifact_path(
                        task_id, row["result_json"]["artifacts"]["final"]
                    ),
                    "shot_number": row["shot_number"],
                    "sizes": row["result_json"]["shot"]["sizes"],
                    "emotion": row["result_json"]["shot"]["emotion"],
                }
                for row in shot_rows
                if row["status"] == "completed" and row["result_json"]
            ]
            if completed_frames:
                build_contact_sheet(
                    completed_frames,
                    self._task_output_dir(task_id) / contact_sheet_relative,
                )
            report = build_report(
                task,
                parsed,
                shot_rows,
                config,
                consistency,
                self.reference_manifest_sha256,
            )
            generation_log = build_generation_log(
                task,
                parsed,
                shot_rows,
                config,
                self.reference_manifest_sha256,
            )
            write_json_atomic(
                self._task_output_dir(task_id) / "report.json", report
            )
            write_json_atomic(
                self._task_output_dir(task_id) / "generation_log.json",
                generation_log,
            )
            final_status = (
                "completed_with_errors"
                if report["conclusion"]["failed_shot_count"] > 0
                else "completed"
            )
            self.database.update_task(
                task_id,
                status=final_status,
                stage="complete",
                report_json=report,
                log_json=generation_log,
                error_json=None,
            )
            self.database.append_event(
                task_id,
                "task_completed",
                {
                    "status": final_status,
                    "conclusion": report["conclusion"]["overall"],
                    "failed_shots": report["conclusion"]["failed_shot_count"],
                },
            )
            return {
                "task_id": task_id,
                "status": final_status,
                "report": report,
            }
        finally:
            with self._lock:
                self._running.discard(task_id)

    def _reference_absolute_path(self, relative_path: str) -> Path:
        candidate = (self.paths.reference_root / relative_path).resolve()
        if not candidate.is_relative_to(self.paths.reference_root.resolve()):
            raise ArtifactNotFound("reference path escapes reference root")
        return candidate

    def _compute_consistency_from_rows(
        self,
        shot_rows: list[dict[str, Any]],
        parsed: dict[str, Any],
        config: dict[str, Any],
    ) -> dict[str, Any]:
        completed = [
            row for row in shot_rows if row["status"] == "completed" and row["result_json"]
        ]
        frame_images: dict[int, Image.Image] = {}
        reference_images: dict[int, Image.Image] = {}
        shot_analysis = []
        for row in completed:
            result = row["result_json"]
            frame_images[row["ordinal"]] = load_rgb(
                self.artifact_path(task_id=row["task_id"], relative_path=row["final_path"])
            )
            reference = result["reference"]["selected_reference"]
            reference_images[row["ordinal"]] = load_rgb(
                self._reference_absolute_path(reference["relative_path"])
            )
            shot_analysis.append(
                {
                    "ordinal": row["ordinal"],
                    "shot_id": result["shot"]["shot_id"],
                    "shot_number": result["shot"]["shot_number"],
                    "character": result["shot"]["character"] or None,
                    "character_bbox": result["generation"]["character_bbox"],
                    "reference_kind": result["reference"]["reference_kind"],
                    "degraded": result["reference"]["degraded"],
                }
            )
        return compute_consistency(
            shot_analysis, frame_images, reference_images, config
        )

    def recompute_report(self, task_id: str, write: bool = True) -> dict[str, Any]:
        task = self.database.get_task(task_id)
        if task is None:
            raise TaskNotFound(task_id)
        parsed = json.loads(task["parse_json"])
        config = json.loads(task["config_json"])
        shot_rows = self.database.get_shots(task_id)
        consistency = self._compute_consistency_from_rows(
            shot_rows, parsed, config
        )
        report = build_report(
            task,
            parsed,
            shot_rows,
            config,
            consistency,
            self.reference_manifest_sha256,
        )
        log = build_generation_log(
            task,
            parsed,
            shot_rows,
            config,
            self.reference_manifest_sha256,
        )
        if write:
            write_json_atomic(self._task_output_dir(task_id) / "report.json", report)
            write_json_atomic(
                self._task_output_dir(task_id) / "generation_log.json", log
            )
            self.database.update_task(
                task_id,
                report_json=report,
                log_json=log,
            )
        return report

    def get_task_status(self, task_id: str) -> dict[str, Any]:
        task = self.database.get_task(task_id)
        if task is None:
            raise TaskNotFound(task_id)
        progress = self.database.task_progress(task_id)
        report = json.loads(task["report_json"]) if task["report_json"] else None
        error = json.loads(task["error_json"]) if task["error_json"] else None
        return {
            "task_id": task_id,
            "fingerprint": task["fingerprint"],
            "status": task["status"],
            "stage": task["stage"],
            "seed": task["seed"],
            "config_version": task["config_version"],
            "storyboard_source": task["storyboard_source"],
            "storyboard_sha256": task["storyboard_sha256"],
            "progress": progress,
            "degradation_count": (
                len(report["references"]["degradations"]) if report else 0
            ),
            "failed_shots": (
                report["generation"]["failed_shots"] if report else []
            ),
            "conclusion": report["conclusion"] if report else None,
            "consistency_summary": (
                report["consistency"]["summary"] if report else None
            ),
            "error": error,
            "links": {
                "self": f"/api/tasks/{task_id}",
                "report": f"/api/tasks/{task_id}/report",
                "log": f"/api/tasks/{task_id}/log",
                "contact_sheet": (
                    f"/api/tasks/{task_id}/contact-sheet"
                    if report and report["artifacts"]["contact_sheet"]
                    else None
                ),
                "frames": [
                    f"/api/tasks/{task_id}/frames/{Path(path).name}"
                    for path in (
                        report["artifacts"]["frames"] if report else []
                    )
                ],
            },
        }

    def retry(self, task_id: str) -> dict[str, Any]:
        task = self.database.get_task(task_id)
        if task is None:
            raise TaskNotFound(task_id)
        self.database.reset_task_for_retry(task_id)
        self.database.append_event(
            task_id, "retry_requested", {"previous_status": task["status"]}
        )
        self._schedule(task_id)
        return self.get_task_status(task_id)

    def get_report(self, task_id: str) -> dict[str, Any]:
        task = self.database.get_task(task_id)
        if task is None:
            raise TaskNotFound(task_id)
        path = self._task_output_dir(task_id) / "report.json"
        if path.exists():
            with path.open("r", encoding="utf-8") as handle:
                return json.load(handle)
        if task["report_json"]:
            return json.loads(task["report_json"])
        raise ArtifactNotFound("report not ready")

    def get_log(self, task_id: str) -> dict[str, Any]:
        task = self.database.get_task(task_id)
        if task is None:
            raise TaskNotFound(task_id)
        path = self._task_output_dir(task_id) / "generation_log.json"
        if path.exists():
            with path.open("r", encoding="utf-8") as handle:
                return json.load(handle)
        if task["log_json"]:
            return json.loads(task["log_json"])
        raise ArtifactNotFound("generation log not ready")

    def shutdown(self) -> None:
        self._closed = True
        if self.executor is not None:
            self.executor.shutdown(wait=False, cancel_futures=False)
