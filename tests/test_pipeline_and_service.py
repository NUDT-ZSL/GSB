from __future__ import annotations

import base64
import io
import json
from http.client import HTTPConnection
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
import torch
from PIL import Image

from plankton_compression.benchmark import run_http_benchmark
from plankton_compression.config import DatasetConfig, ModelConfig
from plankton_compression.dataset import load_manifest, manifest_samples
from plankton_compression.db import ExperimentDB
from plankton_compression.pipeline import (
    evaluate_stage,
    prepare_dataset,
    run_distillation_stage,
    run_quantization_stage,
    train_baseline,
)
from plankton_compression.quantization import load_quantized_payload
from plankton_compression.report import generate_report
from plankton_compression.service import serve_in_background


@pytest.fixture(scope="module")
def pipeline(tmp_path_factory: pytest.TempPathFactory) -> SimpleNamespace:
    root = tmp_path_factory.mktemp("plankton-pipeline")
    dataset_config = DatasetConfig(
        seed=99, num_classes=3, train_per_class=12, val_per_class=8, image_size=32
    )
    model_config = ModelConfig(
        input_size=32, channels=(8, 16, 24), hidden_dim=32, num_classes=3
    )
    dataset_dir = root / "dataset"
    manifests = prepare_dataset(dataset_config, dataset_dir, force=True)
    train_manifest = manifests["train"]
    val_manifest = manifests["val"]
    pipeline_id = "test-pipeline-v1"
    db = ExperimentDB(root / "db" / "experiments.db")
    model_dir = root / "models"

    baseline_model, baseline_document = train_baseline(
        dataset_config,
        model_config,
        train_manifest,
        dataset_dir / "train",
        val_manifest,
        dataset_dir / "val",
        model_dir / "baseline.pt",
        epochs=6,
        batch_size=16,
        seed=99,
        verbose=False,
    )
    baseline_eval, _ = evaluate_stage(
        baseline_model,
        stage="baseline",
        model_id=baseline_document["model_id"],
        model_path=model_dir / "baseline.pt",
        model_size_bytes=baseline_document["artifact_size_bytes"],
        manifest=val_manifest,
        split_dir=dataset_dir / "val",
        db=db,
        pipeline_id=pipeline_id,
    )
    quantized_model, quantized_document, quantized_eval = run_quantization_stage(
        model_dir / "baseline.pt",
        model_dir / "quantized_int8.pt",
        val_manifest,
        dataset_dir / "val",
        db,
        pipeline_id=pipeline_id,
    )
    distilled_model, distilled_document, distilled_eval = run_distillation_stage(
        model_dir / "baseline.pt",
        model_dir / "quantized_int8.pt",
        model_dir / "distilled_int8.pt",
        train_manifest,
        dataset_dir / "train",
        val_manifest,
        dataset_dir / "val",
        db,
        pipeline_id=pipeline_id,
        epochs=3,
        batch_size=16,
        seed=100,
        verbose=False,
    )
    report = generate_report(
        db, root / "reports", pipeline_id=pipeline_id
    )
    return SimpleNamespace(
        root=root,
        dataset_config=dataset_config,
        model_config=model_config,
        dataset_dir=dataset_dir,
        train_manifest=train_manifest,
        val_manifest=val_manifest,
        pipeline_id=pipeline_id,
        db=db,
        model_dir=model_dir,
        baseline_document=baseline_document,
        quantized_document=quantized_document,
        distilled_document=distilled_document,
        baseline_eval=baseline_eval,
        quantized_eval=quantized_eval,
        distilled_eval=distilled_eval,
        report=report,
    )


def _post(port: int, body: bytes) -> tuple[int, dict]:
    return _post_raw(port, body, "application/json")


def _post_raw(port: int, body: bytes, content_type: str) -> tuple[int, dict]:
    connection = HTTPConnection("127.0.0.1", port, timeout=15)
    connection.request(
        "POST",
        "/v1/infer",
        body=body,
        headers={"Content-Type": content_type},
    )
    response = connection.getresponse()
    payload = json.loads(response.read().decode("utf-8"))
    connection.close()
    return response.status, payload


def _encoded_images(paths: list[str]) -> list[dict[str, str]]:
    return [
        {
            "filename": Path(path).name,
            "image_base64": base64.b64encode(Path(path).read_bytes()).decode("ascii"),
        }
        for path in paths
    ]


def test_three_stage_metrics_and_report_are_consistent(pipeline: SimpleNamespace) -> None:
    records = pipeline.db.stage_records(pipeline.pipeline_id)
    assert set(records) == {"baseline", "quantized", "distilled"}
    assert len({row["dataset_id"] for row in records.values()}) == 1
    assert len({row["dataset_manifest_sha256"] for row in records.values()}) == 1
    assert {row["validation_samples"] for row in records.values()} == {24}

    report_stages = {stage["stage"]: stage for stage in pipeline.report["stages"]}
    for stage_name, record in records.items():
        stage = report_stages[stage_name]
        assert stage["accuracy"] == pytest.approx(record["accuracy"], abs=1e-12)
        assert stage["avg_latency_ms"] == pytest.approx(
            record["avg_latency_ms"], abs=1e-12
        )
        assert stage["model_id"] == record["model_id"]
        assert stage["model_size_bytes"] == record["model_size_bytes"]
        assert Path(record["model_path"]).stat().st_size == record["model_size_bytes"]

    quantized_payload = load_quantized_payload(
        pipeline.model_dir / "quantized_int8.pt"
    )
    distilled_payload = load_quantized_payload(
        pipeline.model_dir / "distilled_int8.pt"
    )
    assert quantized_payload["format"] == "plankton-int8-v1"
    assert distilled_payload["format"] == "plankton-int8-v1"
    for payload in (quantized_payload, distilled_payload):
        assert all(
            layer["weight_int8"].dtype == torch.int8
            for layer in payload["layers"].values()
        )
        assert all(
            layer["weight_scale"].numel() == layer["weight_int8"].shape[0]
            for layer in payload["layers"].values()
        )

    distilled_record = records["distilled"]
    assert len(pipeline.db.epochs_for(distilled_record["id"])) == 3
    assert distilled_payload["model_id"] != quantized_payload["model_id"]
    assert pipeline.report["validation_set"]["manifest_sha256"] == records[
        "baseline"
    ]["dataset_manifest_sha256"]
    assert pipeline.report["validation_set"]["manifest_path"] == records[
        "baseline"
    ]["dataset_manifest_path"]


def test_batch_service_errors_and_continuity(pipeline: SimpleNamespace) -> None:
    samples = manifest_samples(
        pipeline.val_manifest, pipeline.dataset_dir / "val"
    )
    paths = [sample["absolute_path"] for sample in samples[:4]]
    with serve_in_background(
        pipeline.model_dir / "distilled_int8.pt",
        pipeline.db.path,
        max_batch_size=4,
    ) as info:
        _, port = info["server"].server_address[:2]
        valid_body = json.dumps(
            {"request_id": "test-valid", "images": _encoded_images(paths)}
        ).encode()
        status, response = _post(port, valid_body)
        assert status == 200
        assert response["ok"] is True
        assert response["image_count"] == 4
        assert response["batch_id"]
        assert response["batch_processing_ms"] >= 0
        assert len(response["results"]) == 4
        for result in response["results"]:
            assert 0 <= result["class_id"] < 3
            assert 0.0 <= result["confidence"] <= 1.0
            assert isinstance(result["record_id"], int)
            stored = pipeline.db.record_for_id(result["record_id"])
            assert stored is not None
            assert stored["batch_id"] == response["batch_id"]
            assert stored["class_id"] == result["class_id"]

        too_many = json.dumps(
            {"images": _encoded_images(paths + [paths[0]])}
        ).encode()
        status, response = _post(port, too_many)
        assert status == 413
        assert response["error"]["code"] == "BATCH_TOO_LARGE"

        wrong_size_buffer = io.BytesIO()
        Image.fromarray(np.zeros((40, 40), dtype=np.uint8), mode="L").save(
            wrong_size_buffer, format="PNG"
        )
        wrong_size = json.dumps(
            {
                "images": [
                    {
                        "image_base64": base64.b64encode(
                            wrong_size_buffer.getvalue()
                        ).decode()
                    }
                ]
            }
        ).encode()
        status, response = _post(port, wrong_size)
        assert status == 422
        assert response["error"]["code"] == "IMAGE_SIZE_MISMATCH"

        status, response = _post(port, b"")
        assert status == 400
        assert response["error"]["code"] == "EMPTY_REQUEST"

        status, response = _post(port, b"not-json")
        assert status == 400
        assert response["error"]["code"] == "INVALID_JSON"

        boundary = "plankton-test-boundary"
        parts = []
        for index, path in enumerate(paths[:2]):
            parts.append(
                (
                    f"--{boundary}\r\n"
                    f'Content-Disposition: form-data; name="image_{index}"; '
                    f'filename="{Path(path).name}"\r\n'
                    "Content-Type: image/png\r\n\r\n"
                ).encode()
                + Path(path).read_bytes()
                + b"\r\n"
            )
        multipart_body = b"".join(parts) + f"--{boundary}--\r\n".encode()
        status, response = _post_raw(
            port,
            multipart_body,
            f"multipart/form-data; boundary={boundary}",
        )
        assert status == 200
        assert response["image_count"] == 2

        status, response = _post(port, valid_body)
        assert status == 200
        assert response["ok"] is True


def test_http_benchmark_is_persisted(pipeline: SimpleNamespace) -> None:
    samples = manifest_samples(
        pipeline.val_manifest, pipeline.dataset_dir / "val"
    )
    paths = [sample["absolute_path"] for sample in samples[:4]]
    with serve_in_background(
        pipeline.model_dir / "distilled_int8.pt",
        pipeline.db.path,
        max_batch_size=4,
    ) as info:
        health = info["service"].health()
        result = run_http_benchmark(
            info["base_url"],
            paths,
            batch_size=4,
            batch_count=2,
            warmup_batches=0,
            pipeline_id=pipeline.pipeline_id,
            run_id="test-benchmark-run",
            config_id="test-pipeline-v1:bench:distilled:b4",
            model_id=health["model_id"],
            model_path=pipeline.model_dir / "distilled_int8.pt",
            model_size_bytes=health["model_size_bytes"],
            dataset_id=pipeline.val_manifest["dataset_id"],
            db=pipeline.db,
        )
    assert result["image_count"] == 8
    assert result["throughput_images_per_sec"] > 0
    assert result["latency_p50_ms"] > 0
    assert result["latency_p95_ms"] >= result["latency_p50_ms"]
    rows = pipeline.db.benchmarks(pipeline.pipeline_id)
    matching = [
        row
        for row in rows
        if row["config_id"] == "test-pipeline-v1:bench:distilled:b4"
    ]
    assert len(matching) == 1
    assert matching[0]["batch_size"] == 4
    assert matching[0]["image_count"] == 8
    details = json.loads(matching[0]["details_json"])
    assert len(details["batches"]) == 2
    assert details["record_id_first"] is not None
