"""端到端验收：把题目验收标准固化为可重复运行的检查并写出 JSON 报告。

运行：``python render_ritual.py acceptance`` 或 ``python scripts/run_acceptance.py``。
检查覆盖：
1. 解析矩形房间上镜像声源到达时刻/方向/幅度链的独立核对；
2. 重叠保留卷积正确性、双耳 ILD/ITD 符号与能量占比/相关度/分段分布合理性；
3. 结构化业务错误码（越界/未登记材质/采样率不一致/快照版本）；
4. 固定种子逐样本可复现；快照指纹校验与拒绝复用；
5. 单面材质修改的路径依赖分区、增量重算与全量重算逐样本一致、
   未受影响声源逐样本复用。
"""

from __future__ import annotations

import copy
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf

from . import OCTAVE_BANDS_HZ, ROOM_SCHEMA
from .dsp import (
    overlap_save_convolve,
    pan_direct_stereo,
    pearson_correlation,
    segment_energy_distribution,
)
from .errors import BusinessError
from .geometry import bearing_angles, enumerate_reflections, enumerate_sequences_for_point
from .generator import generate_dataset
from .pipeline import run_full_render
from .schema import apply_material_override, load_events, load_room, room_from_dict
from .snapshot import read_snapshot, validate_snapshot_against_room


class Acceptance:
    def __init__(self, root: Path, work: Path) -> None:
        self.root = root
        self.work = work
        self.work.mkdir(parents=True, exist_ok=True)
        self.checks: list[dict[str, Any]] = []

    def check(self, name: str, ok: bool, detail: str = "") -> None:
        self.checks.append({"name": name, "ok": bool(ok), "detail": str(detail)[:1800]})
        print(("PASS " if ok else "FAIL ") + name + (f" -- {detail}" if detail and not ok else ""))

    # ------------------------------------------------------------------
    def _cli(self, args: list[str]) -> subprocess.CompletedProcess:
        cmd = [sys.executable, str(self.root / "render_ritual.py"), *args]
        return subprocess.run(
            cmd, cwd=str(self.root), capture_output=True, text=True, timeout=600
        )

    def _read_wav(self, path: Path) -> tuple[np.ndarray, int]:
        audio, sr = sf.read(str(path), dtype="float64", always_2d=True)
        return audio, sr

    def run(self) -> dict[str, Any]:
        self._check_analytic_geometry()
        self._ensure_data()
        self._check_dsp_basics()
        room = load_room(self.root / "data" / "room.json")
        events = load_events(self.root / "data" / "events.json", room, self.root / "data" / "tracks")
        self._check_full_pipeline(room, events)
        self._check_error_codes()
        self._check_incremental_equivalence()
        self._check_shipped_outputs(room)

        passed = sum(1 for c in self.checks if c["ok"])
        failed = len(self.checks) - passed
        report = {
            "all_passed": failed == 0,
            "passed_count": passed,
            "failed_count": failed,
            "checks": self.checks,
            "report_path": str(self.root / "output" / "acceptance_report.json"),
        }
        out_report = self.root / "output" / "acceptance_report.json"
        out_report.parent.mkdir(parents=True, exist_ok=True)
        out_report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return report

    # ------------------------------------------------------------------
    def _check_analytic_geometry(self) -> None:
        """手算矩形房间：声源与听音点同 x/y，六个一阶镜像应落在正方位。"""
        doc = {
            "schema": ROOM_SCHEMA,
            "name": "解析核对房间",
            "seed": 1,
            "sample_rate": 48000,
            "dimensions_cm": {"x": 1000, "y": 800, "z": 400},
            "surfaces": {
                k: {"name": k, "material_id": "m_unit"}
                for k in ("x_minus", "x_plus", "y_minus", "y_plus", "z_minus", "z_plus")
            },
            "materials": {
                "m_unit": {
                    "name": "单位吸声", "version": "v1",
                    "absorption": {str(b): 0.1 for b in OCTAVE_BANDS_HZ},
                }
            },
            "listener": {"id": "L", "position_cm": [500, 400, 120], "facing_deg": 0.0,
                         "head_radius_cm": 9.0},
            "sources": [{"id": "s1", "name": "解析声源", "track": "s1.wav",
                         "position_cm": [500, 400, 100]}],
            "render": {"early_window_ms": 80.0},
        }
        room = room_from_dict(doc)
        source = room.sources[0]
        refs = enumerate_reflections(room, source)
        order1 = {r.sequence_surfaces[0]: r for r in refs if r.order == 1}
        self.check("解析房间一阶镜像数量=6", len(order1) == 6, f"got {sorted(order1)}")

        expected_image = {
            "x_minus": (-500, 400, 100), "x_plus": (1500, 400, 100),
            "y_minus": (500, -400, 100), "y_plus": (500, 1200, 100),
            "z_minus": (500, 400, -100), "z_plus": (500, 400, 700),
        }
        expected_az = {"x_minus": -90.0, "x_plus": 90.0, "y_minus": 180.0, "y_plus": 0.0,
                       "z_minus": 0.0, "z_plus": 0.0}
        expected_el = {"x_minus": -1.1458, "x_plus": -1.1458, "y_minus": -1.4323,
                       "y_plus": -1.4323, "z_minus": -90.0, "z_plus": 90.0}
        all_geom_ok = True
        detail = []
        d_direct = 20.0  # 声源 z=100 与听音点 z=120 的竖直差
        c_cm_s = 343.0 * 100.0
        for key, image in expected_image.items():
            r = order1.get(key)
            if r is None or r.image_cm != image:
                all_geom_ok = False
                detail.append(f"{key} image {None if r is None else r.image_cm}!={image}")
                continue
            d_path = float(np.linalg.norm(np.asarray(image, dtype=float) - np.asarray([500, 400, 120])))
            tau = (d_path - d_direct) / c_cm_s
            az_ok = abs(((r.az_deg - expected_az[key] + 180) % 360) - 180) < 1e-6 or abs(r.az_deg - expected_az[key]) < 1e-6
            el_ok = abs(r.el_deg - expected_el[key]) < 1e-3 or (
                abs(abs(r.el_deg) - 90.0) < 1e-6 and abs(expected_el[key]) == 90.0)
            time_ok = abs(r.delay_s - tau) < 1e-12
            amp_ok = abs(r.absorption_product - 0.9) < 1e-12 and abs(
                r.amplitude_gain - (d_direct / d_path) * 0.9) < 1e-10
            if not (az_ok and el_ok and time_ok and amp_ok):
                all_geom_ok = False
                detail.append(
                    f"{key}: az={r.az_deg:.4f}(exp {expected_az[key]}) el={r.el_deg:.4f} "
                    f"tau={r.delay_s:.9f}(exp {tau:.9f}) amp={r.amplitude_gain:.6f}")
        self.check("镜像坐标/到达时刻/方位/幅度链与手算一致", all_geom_ok, "; ".join(detail))

        seq_images = enumerate_sequences_for_point(source.position_cm, room.dims_cm, 1)
        seq_order1 = {img for img, seq in seq_images if len(seq) == 1}
        lattice_order1 = {r.image_cm for r in refs if r.order == 1}
        self.check("格点法与逐阶序列法一阶镜像集合一致", seq_order1 == lattice_order1,
                   f"seq-only={seq_order1 - lattice_order1} lattice-only={lattice_order1 - seq_order1}")

        # 窗口驱动阶数：把窗口缩到 10ms，最长一阶侧向反射应被排除。
        short = enumerate_reflections(room, source, early_window_s=0.010)
        max_delay = max(r.delay_s for r in short if r.order > 0)
        self.check("阶数/路径由可闻窗口截断", max_delay <= 0.010 + 1e-9 and len(short) < len(refs),
                   f"short max refl delay={max_delay * 1000:.2f}ms paths={len(short)} vs {len(refs)}")

    # ------------------------------------------------------------------
    def _check_dsp_basics(self) -> None:
        rng = np.random.default_rng(42)
        x = rng.standard_normal(4000)
        h = rng.standard_normal(257)
        y_ols = overlap_save_convolve(x, h, block_new=512)
        y_ref = np.convolve(x, h)
        self.check("重叠保留卷积与 np.convolve 逐样本一致",
                   y_ols.shape == y_ref.shape and np.max(np.abs(y_ols - y_ref)) < 1e-10,
                   f"maxdiff={np.max(np.abs(y_ols - y_ref)):.2e}")

        room = load_room(self.root / "data" / "room.json")
        tone = np.sin(2 * np.pi * 440.0 * np.arange(48000) / 48000)
        right = pan_direct_stereo(tone, 35.0, room)
        left = pan_direct_stereo(tone, -35.0, room)
        r_rms_r, r_rms_l = float(np.sqrt(np.mean(right[1] ** 2))), float(np.sqrt(np.mean(right[0] ** 2)))
        l_rms_l, l_rms_r = float(np.sqrt(np.mean(left[0] ** 2))), float(np.sqrt(np.mean(left[1] ** 2)))
        self.check("右方位声源右耳电平更高（ILD 符号）", r_rms_r > r_rms_l * 1.2,
                   f"az+35 L={r_rms_l:.4f} R={r_rms_r:.4f}")
        self.check("左方位声源左耳电平更高（ILD 符号）", l_rms_l > l_rms_r * 1.2,
                   f"az-35 L={l_rms_l:.4f} R={l_rms_r:.4f}")
        center = pan_direct_stereo(tone, 0.0, room)
        self.check("正前方声源双耳完全相关且 ILD=0",
                   abs(center[2]["ild_db_right_minus_left"]) < 1e-9
                   and pearson_correlation(center[0], center[1]) > 0.999,
                   f"ild={center[2]['ild_db_right_minus_left']} corr={pearson_correlation(center[0], center[1]):.4f}")

        stereo = np.stack([rng.standard_normal(48000), rng.standard_normal(48000)])
        segs = segment_energy_distribution(stereo, 48000, segment_count=10)
        share_sum = sum(s["energy_share"] for s in segs)
        self.check("分段能量分布占比求和≈1", len(segs) == 10 and abs(share_sum - 1.0) < 1e-6,
                   f"segments={len(segs)} sum={share_sum:.8f}")

    # ------------------------------------------------------------------
    def _ensure_data(self) -> None:
        needed = [self.root / "data" / "room.json", self.root / "data" / "events.json"]
        if not all(p.is_file() for p in needed) or not (self.root / "data" / "tracks").is_dir():
            generate_dataset(self.root / "data")
            self.check("固定种子题面数据生成", True, "generated data/")
        else:
            self.check("固定种子题面数据已存在", True, "data/room.json + events.json + tracks/")

    def _check_full_pipeline(self, room: Any, events: Any) -> None:
        out = self.work / "full_default"
        report = run_full_render(room, events, self.root / "data" / "tracks", out)
        wav_path = out / "binaural_render.wav"
        audio, sr = self._read_wav(wav_path)
        self.check("全量渲染产出双耳 WAV（48k/立体声/有限/不削波）",
                   wav_path.is_file() and sr == 48000 and audio.shape[1] == 2
                   and np.all(np.isfinite(audio)) and np.max(np.abs(audio)) <= 1.0001,
                   f"shape={audio.shape} peak={np.max(np.abs(audio)):.4f}")

        ok_az = True
        az_detail = []
        for srep in report["sources"]:
            src = next(s for s in room.sources if s.source_id == srep["source_id"])
            az, _, _ = bearing_angles(np.asarray(src.position_cm, float),
                                      np.asarray(room.listener.position_cm, float),
                                      room.listener.facing_deg)
            ild = srep["binaural"]["ild_db_right_minus_left"]
            sign_ok = (abs(az) < 1e-6 and abs(ild) < 1e-9) or (np.sign(ild) == np.sign(az))
            mag_ok = abs(ild) <= float(room.render_config["ild_max_db"]) + 0.01
            if abs(az - srep["azimuth_deg"]) > 1e-3 or not sign_ok or not mag_ok:
                ok_az = False
                az_detail.append(f"{srep['source_id']}: az={srep['azimuth_deg']} calc={az:.3f} ild={ild}")
        self.check("各声源方位角与排布坐标一致且 ILD 符号/量级合理", ok_az, "; ".join(az_detail))

        shares_ok = True
        share_detail = []
        for srep in report["sources"]:
            sh = srep["energy_shares"]
            total = sh["direct"] + sh["early"] + sh["tail"]
            if not (0.999 < total < 1.001) or min(sh.values()) <= 0:
                shares_ok = False
                share_detail.append(f"{srep['source_id']}={sh}")
        gm = report["global_metrics"]
        gsh = gm["energy"]["attributed_shares"]
        global_ok = (abs(sum(gsh.values()) - 1.0) < 1e-6
                     and 0.01 < gsh["direct"] < 0.6
                     and 0.05 < gsh["early"] < 0.8
                     and 0.2 < gsh["tail"] < 0.98)
        self.check("各声源与全局能量占比合理（三分量非零且归一）",
                   shares_ok and global_ok,
                   f"per-source issues={share_detail}; global={ {k: round(v, 3) for k, v in gsh.items()} }")
        corr = gm["binaural_channel_correlation"]
        self.check("双耳声道相关度在合理区间", -0.6 < corr < 0.98, f"correlation={corr:.4f}")
        segs = gm["segment_energy"]
        seg_sum = sum(s["energy_share"] for s in segs)
        self.check("分段时窗能量分布完整", len(segs) == int(room.render_config["segment_count"])
                   and abs(seg_sum - 1.0) < 1e-4, f"segments={len(segs)} sum={seg_sum:.6f}")

        snap = read_snapshot(out / "snapshots" / "snapshot_v1.json")
        checks = validate_snapshot_against_room(snap, room)
        self.check("快照指纹/材质版本校验通过", checks["fingerprint_match"] and checks["material_version_match"])
        tampered = copy.deepcopy(snap)
        tampered["room_fingerprint"] = "fp_deadbeefdeadbeef"
        try:
            validate_snapshot_against_room(tampered, room)
            self.check("篡改指纹的快照被拒绝复用", False, "未抛错")
        except BusinessError as exc:
            self.check("篡改指纹的快照被拒绝复用", exc.code == "E_SNAPSHOT_FINGERPRINT_MISMATCH", exc.code)
        bad_fmt = self.work / "bad_snapshot.json"
        bad_fmt.write_text(json.dumps({"snapshot_format": "old/v0"}), encoding="utf-8")
        proc = self._cli(["verify-snapshot", "--snapshot", str(bad_fmt), "--room",
                          str(self.root / "data" / "room.json")])
        try:
            err = json.loads(proc.stderr)["error"]["code"]
        except Exception:
            err = proc.stderr[:200]
        self.check("旧版本快照返回版本不符业务码", proc.returncode == 2 and err == "E_SNAPSHOT_VERSION_UNSUPPORTED",
                   f"rc={proc.returncode} code={err}")

        # 固定种子：尾音 IR 两次合成逐样本一致；整管线两次全量渲染 WAV 一致。
        from .acoustics import sabine_rt60, synthesize_tail_stereo

        rt = sabine_rt60(room)
        h1 = synthesize_tail_stereo(room, room.sources[0].source_id, rt, 3840)[0]
        h2 = synthesize_tail_stereo(room, room.sources[0].source_id, rt, 3840)[0]
        self.check("固定种子尾音逐样本可复现", np.array_equal(h1, h2))

        out_b = self.work / "full_default_b"
        run_full_render(room, events, self.root / "data" / "tracks", out_b)
        a_audio, _ = self._read_wav(out / "binaural_render.wav")
        b_audio, _ = self._read_wav(out_b / "binaural_render.wav")
        self.check("两次全量渲染双耳 WAV 逐样本一致", np.array_equal(a_audio, b_audio),
                   f"maxdiff={np.max(np.abs(a_audio - b_audio)):.2e}")
        src_a, _ = self._read_wav(out / "sources" / f"{room.sources[2].source_id}.wav")
        src_b, _ = self._read_wav(out_b / "sources" / f"{room.sources[2].source_id}.wav")
        self.check("两次全量渲染单声源 WAV 逐样本一致", np.array_equal(src_a, src_b))

    # ------------------------------------------------------------------
    def _check_error_codes(self) -> None:
        room_doc = json.loads((self.root / "data" / "room.json").read_text(encoding="utf-8"))
        events_arg = str(self.root / "data" / "events.json")
        tracks_arg = str(self.root / "data" / "tracks")

        bad_oob = self.work / "bad_room_oob.json"
        doc = copy.deepcopy(room_doc)
        doc["sources"][0]["position_cm"][0] = 9999
        bad_oob.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
        proc = self._cli(["validate", "--room", str(bad_oob), "--events", events_arg, "--tracks", tracks_arg])
        code = _error_code(proc)
        self.check("坐标越界返回 E_COORD_OUT_OF_BOUNDS 且不渲染",
                   proc.returncode == 2 and code == "E_COORD_OUT_OF_BOUNDS", f"rc={proc.returncode} code={code}")
        no_out = self.work / "should_not_render"
        proc_r = self._cli(["render", "--room", str(bad_oob), "--events", events_arg,
                            "--tracks", tracks_arg, "--out", str(no_out)])
        code_r = _error_code(proc_r)
        self.check("校验失败时不进入渲染（无产物目录）",
                   proc_r.returncode == 2 and code_r == "E_COORD_OUT_OF_BOUNDS"
                   and not (no_out / "binaural_render.wav").exists(), f"code={code_r}")

        bad_mat = self.work / "bad_room_material.json"
        doc = copy.deepcopy(room_doc)
        doc["surfaces"]["x_minus"]["material_id"] = "mat_not_registered"
        bad_mat.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
        proc = self._cli(["validate", "--room", str(bad_mat), "--events", events_arg, "--tracks", tracks_arg])
        code = _error_code(proc)
        self.check("材质编号未登记返回 E_MATERIAL_UNREGISTERED",
                   proc.returncode == 2 and code == "E_MATERIAL_UNREGISTERED", f"code={code}")

        bad_sr = self.work / "bad_room_sr.json"
        doc = copy.deepcopy(room_doc)
        doc["sample_rate"] = 44100
        bad_sr.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
        proc = self._cli(["validate", "--room", str(bad_sr), "--events", events_arg, "--tracks", tracks_arg])
        code = _error_code(proc)
        self.check("采样率与干声不一致返回 E_SAMPLE_RATE_MISMATCH",
                   proc.returncode == 2 and code == "E_SAMPLE_RATE_MISMATCH", f"code={code}")

        bad_alpha = self.work / "bad_room_alpha.json"
        doc = copy.deepcopy(room_doc)
        doc["materials"]["mat_stone_floor"]["absorption"]["500"] = 1.7
        bad_alpha.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
        proc = self._cli(["validate", "--room", str(bad_alpha), "--events", events_arg, "--tracks", tracks_arg])
        code = _error_code(proc)
        self.check("吸声系数越界返回 E_MATERIAL_COEFFICIENT_INVALID",
                   proc.returncode == 2 and code == "E_MATERIAL_COEFFICIENT_INVALID", f"code={code}")

    # ------------------------------------------------------------------
    def _check_incremental_equivalence(self) -> None:
        """40ms 早期窗 + 修改唯一材质的 x_plus 墙：预期 gong 不受影响。"""
        room_doc = json.loads((self.root / "data" / "room.json").read_text(encoding="utf-8"))
        room_doc["render"]["early_window_ms"] = 40.0
        room40_path = self.work / "room_early40.json"
        room40_path.write_text(json.dumps(room_doc, ensure_ascii=False, indent=2), encoding="utf-8")
        room40 = room_from_dict(copy.deepcopy(room_doc), path=room40_path)
        events40 = load_events(self.root / "data" / "events.json", room40, self.root / "data" / "tracks")

        override_path = self.work / "override_xplus.json"
        override_path.write_text(
            (self.root / "data" / "override_xplus.json").read_text(encoding="utf-8"), encoding="utf-8"
        )
        edited, edit_info = apply_material_override(room40, override_path)
        edited_room_path = self.work / "room_xplus_edited.json"
        edited_room_path.write_text(json.dumps(edited.raw, ensure_ascii=False, indent=2), encoding="utf-8")

        # 独立计算路径依赖分区。
        changed_surfaces = set(edit_info["changed_surfaces"])
        for mid in edit_info["changed_materials"]:
            changed_surfaces.update(k for k, s in edited.surfaces.items() if s.material_id == mid)
        affected, unaffected = set(), set()
        for src in room40.sources:
            hits = set()
            for r in enumerate_reflections(room40, src):
                if r.order > 0:
                    hits.update(k for k in r.sequence_surfaces if k in changed_surfaces)
            (affected if hits else unaffected).add(src.source_id)
        self.check("增量依赖分区符合几何（x_plus@40ms：大锣无窗内路径）",
                   affected == {"src_bo", "src_chant_choir", "src_chant_lead", "src_dagu", "src_suona"}
                   and unaffected == {"src_gong"},
                   f"affected={sorted(affected)} unaffected={sorted(unaffected)}")

        events_arg = str(self.root / "data" / "events.json")
        tracks_arg = str(self.root / "data" / "tracks")
        v1 = self.work / "inc_demo" / "v1"
        inc = self.work / "inc_demo" / "inc"
        full_v2 = self.work / "inc_demo" / "full_v2"

        p1 = self._cli(["render", "--room", str(room40_path), "--events", events_arg,
                        "--tracks", tracks_arg, "--out", str(v1)])
        self.check("增量场景 v1 全量渲染 CLI 成功", p1.returncode == 0, p1.stderr[-500:])
        p2 = self._cli(["update-material", "--room", str(room40_path), "--override", str(override_path),
                        "--events", events_arg, "--tracks", tracks_arg,
                        "--prev-out", str(v1), "--out", str(inc)])
        self.check("材质增量更新 CLI 成功", p2.returncode == 0, p2.stderr[-800:])
        p3 = self._cli(["render", "--room", str(edited_room_path), "--events", events_arg,
                        "--tracks", tracks_arg, "--out", str(full_v2)])
        self.check("修改后全量重算 CLI 成功", p3.returncode == 0, p3.stderr[-500:])

        inc_report = json.loads((inc / "incremental_report.json").read_text(encoding="utf-8"))
        self.check("增量清单列明受影响/未受影响声源及判定依据",
                   set(inc_report["affected_sources"]) == affected
                   and set(inc_report["unaffected_sources"]) == unaffected
                   and all(d.get("basis") for d in inc_report["decisions"]),
                   f"affected={inc_report['affected_sources']} unaffected={inc_report['unaffected_sources']}")

        eq_affected = True
        detail = []
        for sid in sorted(affected):
            a, sr_a = self._read_wav(inc / "sources" / f"{sid}.wav")
            b, sr_b = self._read_wav(full_v2 / "sources" / f"{sid}.wav")
            if a.shape != b.shape or not np.array_equal(a, b):
                eq_affected = False
                detail.append(f"{sid} shape {a.shape}/{b.shape} maxdiff={np.max(np.abs(a - b)) if a.shape == b.shape else 'NA'}")
        self.check("受影响声源：增量重算与全量重算逐样本一致", eq_affected, "; ".join(detail))

        gong_inc, _ = self._read_wav(inc / "sources" / "src_gong.wav")
        gong_v1, _ = self._read_wav(v1 / "sources" / "src_gong.wav")
        self.check("未受影响声源（大锣）：增量产物与上一运行逐样本一致",
                   np.array_equal(gong_inc, gong_v1))

        snap_inc = read_snapshot(inc / "snapshots" / "snapshot_v2.json")
        self.check("增量快照版本号递增并记录基于 v1",
                   snap_inc["snapshot_seq"] == 2 and snap_inc["based_on_snapshot"].endswith("snapshot_v1.json")
                   and snap_inc["room_fingerprint"] == edited.fingerprint())
        proc_ok = self._cli(["verify-snapshot", "--snapshot", str(inc / "snapshots" / "snapshot_v2.json"),
                             "--room", str(edited_room_path)])
        proc_bad = self._cli(["verify-snapshot", "--snapshot", str(inc / "snapshots" / "snapshot_v2.json"),
                              "--room", str(room40_path)])
        code_bad = _error_code(proc_bad)
        self.check("新快照对新房间指纹校验通过、对旧房间拒绝复用",
                   proc_ok.returncode == 0 and proc_bad.returncode == 2
                   and code_bad == "E_SNAPSHOT_FINGERPRINT_MISMATCH",
                   f"ok_rc={proc_ok.returncode} bad_code={code_bad}")

        # 材质修改确实改变了受影响声源的 x_plus 反射幅度链。
        v1_dagu = json.loads((v1 / "sources" / "src_dagu.json").read_text(encoding="utf-8"))
        inc_dagu = json.loads((inc / "sources" / "src_dagu.json").read_text(encoding="utf-8"))

        def xplus_gains(rep: dict[str, Any]) -> list[float]:
            return [r["amplitude_gain"] for r in rep["reflections"]
                    if r["order"] > 0 and "x_plus" in r["sequence_surfaces"]]

        self.check("材质系数修改传播到受影响声源反射幅度",
                   xplus_gains(v1_dagu) != xplus_gains(inc_dagu))

    # ------------------------------------------------------------------
    def _check_shipped_outputs(self, room: Any) -> None:
        main_snap = self.root / "output" / "snapshots" / "snapshot_v1.json"
        main_wav = self.root / "output" / "binaural_render.wav"
        if main_snap.is_file() and main_wav.is_file():
            snap = read_snapshot(main_snap)
            try:
                validate_snapshot_against_room(snap, room)
                ok = True
                detail = "output/ 主产物快照与当前 data/room.json 指纹一致"
            except BusinessError as exc:
                ok = False
                detail = f"{exc.code}: {exc.message}"
            self.check("仓库 output/ 主渲染产物与快照可校验", ok, detail)
        else:
            self.check("仓库 output/ 主渲染产物存在", False, "请先运行 python render_ritual.py render")


def _error_code(proc: subprocess.CompletedProcess) -> str:
    try:
        return json.loads(proc.stderr)["error"]["code"]
    except Exception:
        return ""


def run_acceptance(root: str | Path | None = None, work_dir: str | Path | None = None) -> dict[str, Any]:
    root_path = Path(root).resolve() if root else Path.cwd().resolve()
    work_path = Path(work_dir) if work_dir else root_path / "output" / "acceptance_work"
    return Acceptance(root_path, work_path).run()
