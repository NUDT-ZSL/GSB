"""业务清单/分帧配置校验与错误码测试（要求 1、3 的拒绝路径）。"""

from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path

import numpy as np
import pytest

from bee_bwe.cli import main
from bee_bwe.config import build_plan, load_manifest
from bee_bwe.errors import BusinessError, ErrorCode
from bee_bwe.gen import default_frame_config
from bee_bwe.pcm import write_pcm_wav


def _write_pair(root: Path, *, nb_sr: int = 8000, wb_sr: int = 16000,
                nb_seconds: float = 2.0, stereo: bool = False) -> dict[str, str]:
    nb_n = int(round(nb_sr * nb_seconds))
    wb_n = int(round(wb_sr * nb_seconds))
    rng = np.random.default_rng(0)
    nb = 0.1 * rng.standard_normal(nb_n)
    wb = 0.1 * rng.standard_normal(wb_n)
    nb_path = root / "nb.wav"
    wb_path = root / "wb.wav"
    if stereo:
        write_pcm_wav(nb_path, np.column_stack([nb, nb]).reshape(-1), nb_sr, channels=2)
    else:
        write_pcm_wav(nb_path, nb, nb_sr)
    write_pcm_wav(wb_path, wb, wb_sr)
    return {"nb": nb_path.name, "wb": wb_path.name}


def _manifest(root: Path, audio: dict[str, str], mutate=None, **overrides) -> Path:
    cfg = default_frame_config()
    cfg.update(overrides.get("frame_config_overrides", {}))
    manifest = {
        "schema_version": "1.0",
        "seed": 1,
        "frame_config": cfg,
        "recordings": [
            {
                "recording_id": "r1",
                "source_path": audio["nb"],
                "source_description": "测试来源说明",
                "sample_rate": 8000,
                "sample_width_bits": 16,
                "channels": 1,
                "reference_path": audio["wb"],
                "truth_metadata": None,
            }
        ],
    }
    if mutate is not None:
        mutate(manifest)
    path = root / "manifest.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    return path


def test_valid_manifest_plan(tmp_path: Path) -> None:
    audio = _write_pair(tmp_path)
    path = _manifest(tmp_path, audio)
    plan = load_manifest(path)
    assert plan.config.frame_length == 800
    assert plan.config.frame_shift == 400
    rec = plan.recordings[0]
    assert rec.frame_count == 39
    assert rec.grid_nb == 16000
    assert rec.grid_wb == 32000
    assert plan.config.cola_ok is True
    bands = {b["key"]: b for b in plan.config.band_list()}
    assert bands["low"]["center_hz"] == 1700.0
    assert bands["high"]["center_hz"] == 5500.0
    rows = rec.frame_rows()
    assert rows[0]["start_sample"] == 0
    assert rows[-1]["end_sample_exclusive"] == 16000
    assert all(row["source_description"] == "测试来源说明" for row in rows)


@pytest.mark.parametrize(
    "mutate,code,location_fragment",
    [
        (lambda m: m["frame_config"].update({"frame_shift": 300}),
         ErrorCode.FRAME_DIVISIBILITY, "frame_length"),
        (lambda m: m["frame_config"]["bands"]["low"].update({"hi_hz": 4200}),
         ErrorCode.BAND_BOUNDARY_OUT_OF_RANGE, "low.hi_hz"),
        (lambda m: m["frame_config"]["bands"]["high"].update({"hi_hz": 9000}),
         ErrorCode.BAND_BOUNDARY_OUT_OF_RANGE, "high.hi_hz"),
        (lambda m: m["frame_config"]["bands"]["high"].update({"hi_hz": 7605}),
         ErrorCode.BAND_EDGE_NOT_ON_GRID, "high.hi_hz"),
        (lambda m: m["frame_config"].update({"window": "hamming"}),
         ErrorCode.COLA_FAIL, "window"),
        (lambda m: m["recordings"][0].update({"source_path": "missing.wav"}),
         ErrorCode.AUDIO_NOT_FOUND, "missing.wav"),
    ],
)
def test_bad_config_rejected_with_code(tmp_path: Path, mutate, code: str, location_fragment: str) -> None:
    audio = _write_pair(tmp_path)
    path = _manifest(tmp_path, audio, mutate=mutate)
    with pytest.raises(BusinessError) as excinfo:
        load_manifest(path)
    err = excinfo.value
    assert err.code == code
    assert location_fragment in (err.location or "")
    payload = err.to_dict()
    assert payload["error_code"] == code


def test_sample_rate_mismatch_from_wav_header(tmp_path: Path) -> None:
    audio = _write_pair(tmp_path, nb_sr=16000, wb_sr=16000)
    path = _manifest(tmp_path, audio)
    with pytest.raises(BusinessError) as excinfo:
        load_manifest(path)
    assert excinfo.value.code == ErrorCode.SR_MISMATCH


def test_stereo_rejected(tmp_path: Path) -> None:
    audio = _write_pair(tmp_path, stereo=True)
    path = _manifest(
        tmp_path,
        audio,
        mutate=lambda m: m["recordings"][0].update({"channels": 2}),
    )
    with pytest.raises(BusinessError) as excinfo:
        load_manifest(path)
    assert excinfo.value.code == ErrorCode.CHANNEL_NOT_MONO


def test_cli_error_json_and_exit_code(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    audio = _write_pair(tmp_path)
    path = _manifest(
        tmp_path,
        audio,
        mutate=lambda m: m["frame_config"].update({"frame_shift": 300}),
    )
    rc = main(["inspect", str(path)])
    captured = capsys.readouterr()
    assert rc == 2
    payload = json.loads(captured.out)
    assert payload["ok"] is False
    assert payload["error"]["error_code"] == ErrorCode.FRAME_DIVISIBILITY


def test_build_plan_rejects_manifest_dict_without_files(tmp_path: Path) -> None:
    data = {"frame_config": default_frame_config(), "recordings": []}
    with pytest.raises(BusinessError) as excinfo:
        build_plan(data, tmp_path / "manifest.json")
    assert excinfo.value.code == ErrorCode.MANIFEST_SCHEMA
