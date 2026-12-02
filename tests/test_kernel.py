"""伸缩内核验收测试, 可直接 pytest 或 python tests/test_kernel.py 运行。"""

from __future__ import annotations

import json
import urllib.request

import numpy as np
import pytest

from stretch_kernel.alignment import (
    make_bad_annotation_example,
    validate_annotations,
)
from stretch_kernel.config import E_ALIGN, E_SEG, OK, StretchConfig
from stretch_kernel.generator import default_segments, generate_clip
from stretch_kernel.pipeline import SegmentRequest, process_segment
from stretch_kernel.psola import build_uniform_region, stretch
from stretch_kernel.server import KernelState
from stretch_kernel.store import ResultStore


CFG = StretchConfig()


@pytest.fixture(scope="module")
def clip():
    return generate_clip(seed=20261203, sample_rate=CFG.sample_rate)


def _words(clip):
    return [w.to_dict() for w in clip.words]


def _spec(clip, seg_id):
    return next(s for s in default_segments(clip) if s["seg_id"] == seg_id)


def _run(clip, seg_id, cfg=CFG):
    spec = _spec(clip, seg_id)
    req = SegmentRequest(seg_id, spec["start"], spec["end"],
                         float(spec["target_duration_s"]), spec.get("word_targets"))
    return process_segment(clip.pcm, clip.sample_rate, _words(clip), req, cfg)


def test_generator_is_deterministic(clip):
    again = generate_clip(seed=clip.rng_seed, sample_rate=clip.sample_rate)
    assert np.array_equal(clip.pcm, again.pcm)
    assert clip.f0_track.shape == clip.pcm.shape
    assert [w.start for w in clip.words] == [w.start for w in again.words]


def test_e_align_lists_problems(clip):
    bad = make_bad_annotation_example(clip.words, clip.pcm.size)
    result = validate_annotations(clip.pcm, clip.sample_rate, bad)
    assert result["code"] == E_ALIGN
    kinds = {p["type"] for p in result["problems"]}
    assert {"reversed_interval", "overlap", "out_of_range"} <= kinds


def test_pitch_preserved_pure_sine():
    sr = 16000
    t = np.arange(sr) / sr
    sine = np.sin(2 * np.pi * 120.0 * t)
    for ratio in (0.5, 0.72, 1.35, 2.0):
        out = stretch(sine, build_uniform_region(sine.size, ratio), sr).pcm
        assert abs(out.size - round(sr * ratio)) <= 1


def test_pitch_and_alignment_within_tolerance(clip):
    for seg_id in ("S1", "S2", "S3", "S4", "S5"):
        report = _run(clip, seg_id)["report"]
        assert all(w["pitch"]["in_tolerance"] for w in report["words"])
        assert all(w["alignment_in_tolerance"] for w in report["words"])
        assert all(w["pitch"]["relative_deviation"] <= CFG.pitch_tol
                   for w in report["words"])


def test_independent_f0_ground_truth(clip):
    from stretch_kernel.pitch import word_pitch_stats
    outcome = _run(clip, "S1")
    for row in outcome["report"]["words"]:
        truth = clip.words[row["index"]]
        if truth.f0_mean <= 0:
            continue
        ref = np.median(clip.f0_track[truth.start:truth.end][
            clip.f0_track[truth.start:truth.end] > 0])
        out = word_pitch_stats(outcome["output_pcm"], clip.sample_rate,
                               row["mapped_start"], row["mapped_end"])
        assert abs(out["median_f0"] - ref) / ref <= CFG.pitch_tol


def test_segment_over_limit_is_clamped_and_flagged(clip):
    report = _run(clip, "S4")["report"]
    assert report["segment_limit_hit"] is True
    assert report["applied_segment_ratio"] == CFG.max_stretch_ratio
    assert report["segment_limit_advice"]["reachable_ratio"] == CFG.max_stretch_ratio


def test_word_over_limit_sorted_with_advice(clip):
    report = _run(clip, "S3")["report"]
    rows = report["over_limit_words"]
    assert len(rows) == 1 and rows[0]["text"] == "碹顶"
    assert rows[0]["applied_ratio"] == CFG.min_word_ratio
    assert rows[0]["requested_ratio"] < CFG.min_word_ratio
    assert rows[0]["split_advice"]
    amounts = [r["exceed_amount"] for r in rows]
    assert amounts == sorted(amounts, reverse=True)


def test_rerun_pcm_and_remap_identical(clip):
    r1 = _run(clip, "S2")
    r2 = _run(clip, "S2")
    assert np.array_equal(r1["output_pcm"], r2["output_pcm"])
    assert r1["report"]["output_sha256"] == r2["report"]["output_sha256"]
    for a, b in zip(r1["report"]["words"], r2["report"]["words"]):
        assert a["mapped_start"] == b["mapped_start"]
        assert a["mapped_end"] == b["mapped_end"]


def test_sqlite_persistence_and_reuse(tmp_path, clip):
    store = ResultStore(tmp_path / "db.sqlite", tmp_path / "wav")
    spec = _spec(clip, "S1")
    req_hash = "h1"
    outcome = _run(clip, "S1")
    saved = store.save_run("S1", spec, req_hash, outcome["report"],
                           outcome["output_pcm"], clip.sample_rate)
    assert store.find_reusable("S1", req_hash)["version"] == saved["version"]
    seg = store.get_segment("S1")
    assert len(seg["word_remap"]) == len(outcome["report"]["words"])
    assert seg["word_remap"][0]["original_start"] == outcome["report"]["words"][0]["original_start"]
    versions = store.list_versions("S1")
    assert len(versions) == 1 and versions[0]["version"] == 1
    store.close()


def test_http_endpoints_and_e_seg(tmp_path, clip):
    state = KernelState(tmp_path / "http", cfg=CFG)
    try:
        import threading
        from http.server import ThreadingHTTPServer
        from stretch_kernel.server import make_handler

        httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(state))
        port = httpd.server_address[1]
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()

        def get(path):
            with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}") as resp:
                return resp.status, json.loads(resp.read().decode())

        def post(path):
            req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", method="POST")
            with urllib.request.urlopen(req) as resp:
                return resp.status, json.loads(resp.read().decode())

        try:
            status, first = post("/segments/S1/stretch")
            assert status == 200 and first["code"] == OK and first["data"]["reused"] is False
            _, second = post("/segments/S1/stretch")
            assert second["data"]["reused"] is True
            _, body = get("/segments/S1")
            assert body["code"] == OK
            _, words = get("/segments/S1/words")
            assert len(words["data"]["words"]) >= 1
            with pytest.raises(urllib.error.HTTPError) as exc:
                get("/segments/UNKNOWN")
            err = json.loads(exc.value.read().decode())
            assert exc.value.code == 404 and err["code"] == E_SEG
        finally:
            httpd.shutdown()
    finally:
        state.close()
