"""固定种子样本生成器。

按种子确定性生成三份台账（节目单 cues / 灯具台账 fixtures / 素材索引 assets）、
独立真值清单 truth.json、脚本化修订计划 revision.json 与运行摘要 run_summary.json。

精选场景显式覆盖：断链引用（缺失图案片/材质/灯具）、歧义引用（重复索引）、
同刻争用（F01、F02 两台灯具各一对）、相邻间隔过短（F03）、淡入淡出重叠（F04）、
缺坐标灯具（F07）、拍号/绝对时刻混排与 .5cs 取整边界。
坐标微扰由种子 RNG 派生，锚点灯具 F05/F06 保持精确几何用于手算姿态锚点。
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import random
from typing import Any, Dict, List, Tuple

from . import __version__
from .truth import build_truth
from .util import dump_json, sha256_file

DEFAULT_SEED = 20261206
SAMPLE_STEP_CS = 50


def _fixtures_base() -> List[Dict[str, Any]]:
    return [
        {
            "fixture_id": "F01", "name": "面光左一", "type": "moving_head",
            "position": {"x": -4.0, "y": 6.0, "z": 7.0},
            "beam": {"beam_angle_deg": 18.0, "aim_target": {"x": 0.0, "y": 0.0, "z": 1.2}},
            "min_interval_ms": 1500, "active": True, "jitter": True,
        },
        {
            "fixture_id": "F02", "name": "面光右一", "type": "moving_head",
            "position": {"x": 4.0, "y": 6.0, "z": 7.0},
            "beam": {"beam_angle_deg": 18.0, "aim_target": {"x": 0.0, "y": 0.0, "z": 1.2}},
            "min_interval_ms": 1500, "active": True, "jitter": True,
        },
        {
            "fixture_id": "F03", "name": "侧光左", "type": "spot",
            "position": {"x": -2.5, "y": 1.5, "z": 5.5},
            "beam": {"beam_angle_deg": 22.0, "aim_target": {"x": 0.0, "y": -1.0, "z": 1.0}},
            "min_interval_ms": 2000, "active": True, "jitter": True,
        },
        {
            "fixture_id": "F04", "name": "侧光右", "type": "spot",
            "position": {"x": 2.5, "y": 1.5, "z": 5.5},
            "beam": {"beam_angle_deg": 22.0, "aim_target": {"x": 0.0, "y": -1.0, "z": 1.0}},
            "min_interval_ms": 800, "active": True, "jitter": True,
        },
        {
            "fixture_id": "F05", "name": "后区逆光", "type": "wash",
            "position": {"x": 0.0, "y": -4.0, "z": 6.0},
            "beam": {"beam_angle_deg": 24.0, "aim_target": {"x": 0.0, "y": 2.0, "z": 6.0}},
            "min_interval_ms": 500, "active": True, "jitter": False,
            "_anchor": "水平光束手算锚点：d=(0,6,0) -> az=90, el=0, u=(0,1,0)",
        },
        {
            "fixture_id": "F06", "name": "顶光正中", "type": "moving_head",
            "position": {"x": 0.0, "y": 0.0, "z": 8.0},
            "beam": {"beam_angle_deg": 15.0, "aim_target": {"x": 0.0, "y": 0.0, "z": 0.0}},
            "min_interval_ms": 1000, "active": True, "jitter": False,
            "_anchor": "垂直光束手算锚点：d=(0,0,-8) -> az=0, el=-90, u=(0,0,-1)",
        },
        {
            "fixture_id": "F07", "name": "返修中灯具", "type": "moving_head",
            "position": None,
            "beam": {"beam_angle_deg": 10.0, "aim_target": {"x": 0.0, "y": 0.0, "z": 1.0}},
            "min_interval_ms": 1000, "active": False, "jitter": False,
            "_note": "台账中存在该灯但坐标缺失，用于缺参记录",
        },
        {
            "fixture_id": "F08", "name": "地排灯（备用）", "type": "wash",
            "position": {"x": 0.0, "y": -7.0, "z": 0.3},
            "beam": {"beam_angle_deg": 40.0, "aim_target": {"x": 0.0, "y": 0.0, "z": 1.5}},
            "min_interval_ms": 1000, "active": True, "jitter": True,
        },
        {
            "fixture_id": "F09", "name": "流动摇头灯-台账甲（重复登记）", "type": "moving_head",
            "position": {"x": -1.0, "y": 3.0, "z": 4.0},
            "beam": {"beam_angle_deg": 16.0, "aim_target": {"x": 0.0, "y": 0.0, "z": 1.0}},
            "min_interval_ms": 1000, "active": True, "jitter": True,
        },
        {
            "fixture_id": "F09", "name": "流动摇头灯-台账乙（重复登记）", "type": "moving_head",
            "position": {"x": 1.5, "y": 3.5, "z": 4.2},
            "beam": {"beam_angle_deg": 16.0, "aim_target": {"x": 0.0, "y": 0.0, "z": 1.0}},
            "min_interval_ms": 1200, "active": True, "jitter": True,
        },
    ]


def _assets_base() -> List[Dict[str, Any]]:
    return [
        # 材质索引
        {"index": "M-ALU-07", "type": "material", "name": "铝合金灯体材质", "version": "v3", "status": "active"},
        {"index": "M-ALU-09", "type": "material", "name": "航空铝轻质材质", "version": "v1", "status": "active"},
        {"index": "M-STEEL-02", "type": "material", "name": "钢制夹具材质", "version": "v2", "status": "active"},
        {"index": "M-ACET-03", "type": "material", "name": "耐高温醋酸酯片材", "version": "v4", "status": "active"},
        {"index": "M-GLASS-05", "type": "material", "name": "耐热玻璃镜片", "version": "v2", "status": "active"},
        {"index": "M-ALU-08", "type": "material", "name": "备用铝合金", "version": "v1", "status": "active"},
        # 图案片索引（gobo）
        {"index": "G-101", "type": "gobo", "name": "水波纹图案片", "version": "v3",
         "status": "active", "material_ref": "M-ALU-07"},
        {"index": "G-201", "type": "gobo", "name": "星形图案片", "version": "v2",
         "status": "active", "material_ref": "M-STEEL-02"},
        {"index": "G-202", "type": "gobo", "name": "环形图案片", "version": "v1",
         "status": "active", "material_ref": "M-ALU-07"},
        {"index": "G-301", "type": "gobo", "name": "树叶图案片", "version": "v1",
         "status": "active", "material_ref": "M-ACET-03"},
        {"index": "G-302", "type": "gobo", "name": "网格图案片", "version": "v2",
         "status": "active", "material_ref": "M-ACET-03"},
        {"index": "G-401", "type": "gobo", "name": "云雾图案片", "version": "v1",
         "status": "active", "material_ref": "M-GLASS-05"},
        {"index": "G-402", "type": "gobo", "name": "火焰图案片", "version": "v1",
         "status": "active", "material_ref": "M-GLASS-05"},
        # G-501 已被替换：同一索引保留两个候选版本 -> 歧义引用
        {"index": "G-501", "type": "gobo", "name": "月亮图案片（旧版）", "version": "v1",
         "status": "superseded", "material_ref": "M-ALU-07"},
        {"index": "G-501", "type": "gobo", "name": "月亮图案片（替换版）", "version": "v2",
         "status": "active", "material_ref": "M-ALU-09"},
        # G-502 花瓣图案片已从索引移除 -> C13 缺失引用（修订时补登）
        # G-503 声明了不存在的材质 M-9999 -> C14 材质断链
        {"index": "G-503", "type": "gobo", "name": "抽象线条图案片", "version": "v1",
         "status": "active", "material_ref": "M-9999"},
        {"index": "G-601", "type": "gobo", "name": "基础光斑图案片", "version": "v1",
         "status": "active", "material_ref": "M-ALU-07"},
        {"index": "G-701", "type": "gobo", "name": "柔边圆斑图案片", "version": "v2",
         "status": "active", "material_ref": "M-ALU-08"},
        {"index": "G-702", "type": "gobo", "name": "点阵图案片", "version": "v1",
         "status": "active", "material_ref": "M-ACET-03"},
        {"index": "G-800", "type": "gobo", "name": "备用扇形图案片", "version": "v1",
         "status": "active", "material_ref": "M-ALU-08"},
    ]


def _cues_base() -> List[Dict[str, Any]]:
    return [
        {
            "cue_id": "C01", "name": "开场蓝调", "time_source": "beat",
            "bpm": 120.0, "beat": 0, "beat_offset_ms": 0,
            "duration_s": 6.0, "fade_in_s": 1.5, "fade_out_s": 1.5,
            "fixture_refs": ["F01", "F02"], "gobo_ref": "G-101",
            "aim_target": {"x": 0.0, "y": 0.0, "z": 1.0},
            "scenario": "可执行基线（拍号起点）",
        },
        {
            "cue_id": "C02", "name": "晨光渐亮", "time_source": "absolute",
            "absolute_time_s": 2.00,
            "duration_s": 5.0, "fade_in_s": 1.0, "fade_out_s": 1.0,
            "fixture_refs": ["F01", "F02"], "gobo_ref": "G-101",
            "scenario": "可执行；与 C01 间隔 200cs 大于 F01/F02 最小间隔 150cs",
        },
        {
            "cue_id": "C03", "name": "顶光铺底", "time_source": "beat",
            "bpm": 120.0, "beat": 2, "beat_offset_ms": 0,
            "duration_s": 4.0, "fade_in_s": 1.0, "fade_out_s": 1.0,
            "fixture_refs": ["F06"], "gobo_ref": "G-601",
            "scenario": "F06 垂直光束手算锚点（t=100cs）",
        },
        {
            "cue_id": "C04", "name": "争用A-面光指令", "time_source": "absolute",
            "absolute_time_s": 5.00,
            "duration_s": 2.0, "fade_in_s": 0.0, "fade_out_s": 0.0,
            "fixture_refs": ["F01"], "gobo_ref": "G-201",
            "scenario": "同刻争用对（F01，与 C05 同在 500cs）",
        },
        {
            "cue_id": "C05", "name": "争用B-面光指令", "time_source": "absolute",
            "absolute_time_s": 5.00,
            "duration_s": 2.0, "fade_in_s": 0.0, "fade_out_s": 0.0,
            "fixture_refs": ["F01"], "gobo_ref": "G-202",
            "scenario": "同刻争用对（F01）",
        },
        {
            "cue_id": "C06", "name": "争用C-侧面指令", "time_source": "absolute",
            "absolute_time_s": 5.00,
            "duration_s": 2.0, "fade_in_s": 0.0, "fade_out_s": 0.0,
            "fixture_refs": ["F02"], "gobo_ref": "G-201",
            "scenario": "同刻争用对（F02，与 C07 同在 500cs）",
        },
        {
            "cue_id": "C07", "name": "争用D-侧面指令", "time_source": "absolute",
            "absolute_time_s": 5.00,
            "duration_s": 2.0, "fade_in_s": 0.0, "fade_out_s": 0.0,
            "fixture_refs": ["F02"], "gobo_ref": "G-202",
            "scenario": "同刻争用对（F02）",
        },
        {
            "cue_id": "C08", "name": "快切甲", "time_source": "beat",
            "bpm": 120.0, "beat": 16, "beat_offset_ms": 0,
            "duration_s": 1.0, "fade_in_s": 0.2, "fade_out_s": 0.2,
            "fixture_refs": ["F03"], "gobo_ref": "G-301",
            "scenario": "相邻间隔过短对（F03，t=800cs）",
        },
        {
            "cue_id": "C09", "name": "快切乙", "time_source": "absolute",
            "absolute_time_s": 8.60,
            "duration_s": 1.0, "fade_in_s": 0.1, "fade_out_s": 0.3,
            "fixture_refs": ["F03"], "gobo_ref": "G-302",
            "scenario": "与 C08 间隔 60cs < F03 最小间隔 200cs；修订时推迟到 10.00s 解除",
        },
        {
            "cue_id": "C10", "name": "叠化甲", "time_source": "absolute",
            "absolute_time_s": 10.00,
            "duration_s": 4.0, "fade_in_s": 1.5, "fade_out_s": 1.5,
            "fixture_refs": ["F04"], "gobo_ref": "G-401",
            "scenario": "淡入淡出重叠对（F04，t=1000cs）",
        },
        {
            "cue_id": "C11", "name": "叠化乙", "time_source": "absolute",
            "absolute_time_s": 11.00,
            "duration_s": 4.0, "fade_in_s": 2.0, "fade_out_s": 1.0,
            "fixture_refs": ["F04"], "gobo_ref": "G-402",
            "scenario": "与 C10 两处淡窗各重叠 50cs",
        },
        {
            "cue_id": "C12", "name": "歧义-月亮图案", "time_source": "beat",
            "bpm": 100.0, "beat": 12, "beat_offset_ms": 50,
            "duration_s": 3.0, "fade_in_s": 0.5, "fade_out_s": 0.5,
            "fixture_refs": ["F05"], "gobo_ref": "G-501",
            "scenario": "G-501 双版本候选 -> 歧义引用；F05 为水平姿态锚点（t=725cs）",
        },
        {
            "cue_id": "C13", "name": "断链-花瓣图案片", "time_source": "absolute",
            "absolute_time_s": 13.20,
            "duration_s": 2.0, "fade_in_s": 0.3, "fade_out_s": 0.3,
            "fixture_refs": ["F05"], "gobo_ref": "G-502",
            "scenario": "G-502 已被替换出索引 -> 缺失图案片；修订时补登",
        },
        {
            "cue_id": "C14", "name": "断链-材质缺失", "time_source": "beat",
            "bpm": 120.0, "beat": 28, "beat_offset_ms": 0,
            "duration_s": 2.0, "fade_in_s": 0.2, "fade_out_s": 0.2,
            "fixture_refs": ["F05"], "gobo_ref": "G-503",
            "scenario": "G-503 -> M-9999 材质不存在 -> 缺失材质",
        },
        {
            "cue_id": "C15", "name": "歧义-重复灯位", "time_source": "absolute",
            "absolute_time_s": 15.00,
            "duration_s": 2.0, "fade_in_s": 0.2, "fade_out_s": 0.2,
            "fixture_refs": ["F09"], "gobo_ref": "G-601",
            "scenario": "F09 在灯具台账中有两条重复登记 -> 歧义灯位引用",
        },
        {
            "cue_id": "C16", "name": "缺坐标-返修灯", "time_source": "absolute",
            "absolute_time_s": 12.50,
            "duration_s": 3.0, "fade_in_s": 0.4, "fade_out_s": 0.4,
            "fixture_refs": ["F07"], "gobo_ref": "G-701",
            "scenario": "F07 索引命中但坐标为空 -> 可定位缺参记录",
        },
        {
            "cue_id": "C17", "name": "断链-未知灯具", "time_source": "beat",
            "bpm": 120.0, "beat": 30, "beat_offset_ms": 0,
            "duration_s": 2.0, "fade_in_s": 0.2, "fade_out_s": 0.2,
            "fixture_refs": ["F99"], "gobo_ref": "G-101",
            "scenario": "F99 不在灯具台账 -> 缺失灯位引用",
        },
        {
            "cue_id": "C18", "name": "拍号取整锚点", "time_source": "beat",
            "bpm": 96.0, "beat": 3, "beat_offset_ms": 300,
            "duration_s": 3.0, "fade_in_s": 0.5, "fade_out_s": 0.1,
            "fixture_refs": ["F06"], "gobo_ref": "G-101",
            "scenario": "3*625+300=2175ms=217.5cs -> 半入 218cs（手算边界）",
        },
        {
            "cue_id": "C19", "name": "收尾大光", "time_source": "absolute",
            "absolute_timecode": "00:00:22.000",
            "duration_s": 6.0, "fade_in_s": 1.0, "fade_out_s": 2.0,
            "fixture_refs": ["F01", "F02"], "gobo_ref": "G-101",
            "scenario": "时码字符串来源 22.000s -> 2200cs",
        },
        {
            "cue_id": "C20", "name": "绝对毫秒取整锚点", "time_source": "absolute",
            "absolute_time_s": 7.125,
            "duration_s": 2.0, "fade_in_s": 0.3, "fade_out_s": 0.3,
            "fixture_refs": ["F06"], "gobo_ref": "G-702",
            "scenario": "7.125s=712.5cs -> 半入 713cs（手算边界）",
        },
    ]


def _revision_plan(seed: int) -> Dict[str, Any]:
    return {
        "schema": "lightcue.revision/v1",
        "seed": seed,
        "description": (
            "联排修订脚本（确定性）：1) 素材索引补登被替换的 G-502 花瓣图案片，"
            "解除 C13 断链；2) 将 C09 快切乙从 8.60s 推迟到 10.00s，"
            "使 F03 上 C08/C09 起点间隔达到 200cs 最小间隔，消除相邻过短冲突。"
        ),
        "revisions": [
            {
                "op": "asset_upsert",
                "target_file": "assets.json",
                "entry": {
                    "index": "G-502", "type": "gobo", "name": "花瓣图案片（修订补登）",
                    "version": "v1", "status": "active", "material_ref": "M-ALU-07",
                },
            },
            {
                "op": "cue_update",
                "target_file": "cues.json",
                "cue_id": "C09",
                "set": {"absolute_time_s": 10.0,
                        "scenario": "修订后：与 C08 间隔 200cs，等于 F03 最小间隔（不判冲突）"},
            },
        ],
    }


def _apply_seed_jitter(fixtures: List[Dict[str, Any]], seed: int) -> Dict[str, Any]:
    rng = random.Random(seed)
    jitter_log: Dict[str, Any] = {}
    amplitude = 0.08
    for fixture in fixtures:
        if not fixture.get("jitter"):
            continue
        position = fixture.get("position")
        if not isinstance(position, dict):
            continue
        deltas = []
        for axis in ("x", "y", "z"):
            delta = round(rng.uniform(-amplitude, amplitude), 4)
            position[axis] = round(float(position[axis]) + delta, 4)
            deltas.append(delta)
        jitter_log[str(fixture["fixture_id"]) + ("#" + fixture["name"][:4] if
                                                  sum(1 for f in fixtures if f["fixture_id"] == fixture["fixture_id"]) > 1
                                                  else "")] = {
            "deltas_xyz": deltas, "amplitude_m": amplitude,
        }
    return jitter_log


def generate_sample_set(seed: int = DEFAULT_SEED,
                        out_dir: str = "data",
                        sample_step_cs: int = SAMPLE_STEP_CS) -> Dict[str, Any]:
    """生成整套样本与真值，返回运行摘要字典（同时写入 run_summary.json）。"""
    os.makedirs(out_dir, exist_ok=True)
    fixtures = _fixtures_base()
    jitter_log = _apply_seed_jitter(fixtures, seed)

    # 内部辅助字段不写入台账
    fixtures_doc = {
        "schema": "lightcue.fixtures/v1",
        "project": "GSB 联排灯具台账（固定种子样本）",
        "coordinate_convention": {
            "units": "meter",
            "axes": {"x": "stage-right 舞台右侧", "y": "toward-audience 朝向观众",
                     "z": "up 竖直向上"},
            "handedness": "right-handed",
            "azimuth_deg": "atan2(dy,dx) 归一化到 [0,360)，零位 +X，向 +Y 为正",
            "elevation_deg": "asin(dz/|d|)，零位 XY 平面，向 +Z 为正",
        },
        "fixtures": [_public_fixture(f) for f in fixtures],
    }
    assets_doc = {
        "schema": "lightcue.assets/v1",
        "project": "GSB 素材索引（图案片/材质，固定种子样本）",
        "assets": _assets_base(),
    }
    cues_doc = {
        "schema": "lightcue.cues/v1",
        "project": "GSB 联排节目单（固定种子样本）",
        "seed": seed,
        "time_base": {"unit": "centisecond", "cs_per_second": 100,
                      "note": "统一整数时间基 1/100 秒；拍号按每拍毫秒与拍内偏移折算"},
        "rounding": "ROUND_HALF_UP 到整 cs",
        "default_bpm": 120.0,
        "cues": _cues_base(),
    }
    revision_doc = _revision_plan(seed)

    cues_path = os.path.join(out_dir, "cues.json")
    fixtures_path = os.path.join(out_dir, "fixtures.json")
    assets_path = os.path.join(out_dir, "assets.json")
    truth_path = os.path.join(out_dir, "truth.json")
    revision_path = os.path.join(out_dir, "revision.json")
    summary_path = os.path.join(out_dir, "run_summary.json")

    dump_json(cues_path, cues_doc)
    dump_json(fixtures_path, fixtures_doc)
    dump_json(assets_path, assets_doc)
    dump_json(revision_path, revision_doc)

    truth = build_truth(cues_doc, fixtures_doc, assets_doc, seed=seed,
                        sample_step_cs=sample_step_cs)
    dump_json(truth_path, truth)

    summary = {
        "schema": "lightcue.run_summary/v1",
        "generator": "lightcue.generator",
        "generator_version": __version__,
        "seed": seed,
        "python_required": "3.10",
        "numpy_required": "numpy",
        "sample_step_cs": sample_step_cs,
        "generated_files": {
            "cues": "cues.json", "fixtures": "fixtures.json", "assets": "assets.json",
            "truth": "truth.json", "revision": "revision.json",
        },
        "derived_parameters": {
            "default_bpm": cues_doc["default_bpm"],
            "time_unit": "centisecond (1/100 s)",
            "rounding": "ROUND_HALF_UP",
            "coordinate_jitter": {
                "enabled": True,
                "amplitude_m": 0.08,
                "rng": f"random.Random({seed})",
                "per_fixture": jitter_log,
                "anchors_unjittered": ["F05", "F06"],
            },
            "scenario_coverage": {
                "missing_refs": ["C13/gobo/G-502", "C14/material/M-9999", "C17/fixture/F99"],
                "ambiguous_refs": ["C12/gobo/G-501 x2", "C15/fixture/F09 x2"],
                "same_time_contention": ["F01:C04|C05@500cs", "F02:C06|C07@500cs"],
                "adjacent_too_close": ["F03:C08@800cs-C09@860cs gap60cs < 200cs"],
                "fade_overlap": ["F04:C10/C11 overlap 50cs x2 windows"],
                "missing_coordinates": ["C16/F07 position=null"],
                "rounding_anchors": ["C18 beat 96bpm -> 217.5cs -> 218",
                                     "C20 absolute 7.125s -> 712.5cs -> 713"],
            },
        },
        "file_sha256": {
            "cues.json": sha256_file(cues_path),
            "fixtures.json": sha256_file(fixtures_path),
            "assets.json": sha256_file(assets_path),
            "truth.json": sha256_file(truth_path),
            "revision.json": sha256_file(revision_path),
        },
        "truth_stats": truth["stats"],
    }
    dump_json(summary_path, summary)
    return summary


def _public_fixture(fixture: Dict[str, Any]) -> Dict[str, Any]:
    """去掉生成器内部标记字段后写入台账。"""
    result = copy.deepcopy(fixture)
    result.pop("jitter", None)
    result.pop("_anchor", None)
    result.pop("_note", None)
    return result
