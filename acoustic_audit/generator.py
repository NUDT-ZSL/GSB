"""Fixed-seed room acoustic compute-graph generator.

Produces deterministic JSON graph descriptions (the "local sample inputs"
for the offline audit) including:

* the main room acoustic graph: seeded room geometry, material absorption
  coefficients, microphone positions, seeded excitation, image-source path
  geometry, synthesized RIR, time convolution, DFT power spectrum, band
  aggregation calibration, log power spectrum and element-wise scaling;
* a hand-crafted log-domain boundary sample (low-frequency zero crossing);
* the designer-style aggressive merged candidate for that boundary sample;
* a finite-precision accumulation stress sample;
* three invalid graphs exercising business error codes;
* material/microphone parameter variants for incremental recompute checks.

All randomness comes from ``np.random.default_rng(SEED)`` with a fixed draw
order, so repeated generation is byte-stable.
"""
from __future__ import annotations

import copy
from pathlib import Path

import numpy as np

from .config import (SEED, GRAPHS_DIR, MAIN_GRAPH_NAME, BOUNDARY_GRAPH_NAME,
                     BOUNDARY_NAIVE_NAME, FP_GRAPH_NAME, INVALID_LOG_NAME,
                     INVALID_REF_NAME, INVALID_SHAPE_NAME,
                     MATERIAL_VARIANT_NAME, MIC_VARIANT_NAME)
from .graphio import dump_json


# ---------------------------------------------------------------------------
# Shared acoustic metadata
# ---------------------------------------------------------------------------

BAND_CENTERS_HZ = [63, 125, 250, 500, 1000, 2000]
BAND_LABELS = ["low_63Hz", "low_125Hz", "mid_250Hz", "mid_500Hz",
               "high_1kHz", "high_2kHz"]
BAND_GROUPS = ["low", "low", "mid", "mid", "high", "high"]
BAND_RANGES_HZ = [[45, 90], [90, 180], [180, 355], [355, 710],
                  [710, 1420], [1420, 2800]]
FREQ_BINS_HZ = [50.0, 80.0, 90.0, 140.0, 180.0, 280.0, 355.0, 560.0,
                710.0, 1130.0, 1420.0, 2240.0]
BIN_BAND_INDEX = [0, 0, 1, 1, 2, 2, 3, 3, 4, 4, 5, 5]

MATERIAL_PROFILES = {
    "mat_concrete": {
        "name_zh": "混凝土墙面",
        "absorption": [0.010, 0.010, 0.020, 0.020, 0.030, 0.040]},
    "mat_gypsum": {
        "name_zh": "石膏板墙面",
        "absorption": [0.050, 0.060, 0.080, 0.100, 0.120, 0.150]},
    "mat_carpet": {
        "name_zh": "地毯地面",
        "absorption": [0.100, 0.150, 0.250, 0.400, 0.550, 0.650]},
}

PATH_SPECS = [
    {"id": "direct", "order": 0, "axis": None, "wall": None},
    {"id": "refl_x_min", "order": 1, "axis": 0, "wall": "min"},
    {"id": "refl_x_max", "order": 1, "axis": 0, "wall": "max"},
    {"id": "refl_y_min", "order": 1, "axis": 1, "wall": "min"},
    {"id": "refl_y_max", "order": 1, "axis": 1, "wall": "max"},
    {"id": "refl_z_min", "order": 1, "axis": 2, "wall": "min"},
    {"id": "refl_z_max", "order": 1, "axis": 2, "wall": "max"},
]


def _acoustic_metadata(rng: np.random.Generator) -> dict:
    length = round(float(6.0 + rng.uniform(0.0, 1.6)), 3)
    width = round(float(4.0 + rng.uniform(0.0, 1.2)), 3)
    height = round(float(2.6 + rng.uniform(0.0, 0.5)), 3)
    source = [round(float(0.8 + rng.uniform(0.0, length - 1.6)), 3),
              round(float(0.8 + rng.uniform(0.0, width - 1.6)), 3),
              round(float(1.2 + rng.uniform(0.0, height - 2.0)), 3)]
    microphones = []
    for index in range(3):
        microphones.append({
            "id": f"mic_{index}",
            "position_m": [
                round(float(0.6 + rng.uniform(0.0, length - 1.2)), 3),
                round(float(0.6 + rng.uniform(0.0, width - 1.2)), 3),
                round(float(1.0 + rng.uniform(0.0, height - 1.6)), 3)]})

    materials = []
    for mat_id, profile in MATERIAL_PROFILES.items():
        base = np.asarray(profile["absorption"], dtype=np.float64)
        jitter = rng.uniform(-0.008, 0.008, size=base.shape)
        values = np.clip(base + jitter, 0.005, 0.80).round(4)
        materials.append({"id": mat_id, "name": profile["name_zh"],
                          "absorption_bands_hz": BAND_CENTERS_HZ,
                          "absorption_coefficient": values.tolist()})

    area_x = round(width * height, 3)
    area_y = round(length * height, 3)
    area_z = round(length * width, 3)
    surfaces = [
        {"id": "wall_x_min", "plane": "x=0", "material": "mat_concrete",
         "area_m2": area_x},
        {"id": "wall_x_max", "plane": f"x={length}", "material": "mat_concrete",
         "area_m2": area_x},
        {"id": "wall_y_min", "plane": "y=0", "material": "mat_gypsum",
         "area_m2": area_y},
        {"id": "wall_y_max", "plane": f"y={width}", "material": "mat_gypsum",
         "area_m2": area_y},
        {"id": "floor_z_min", "plane": "z=0", "material": "mat_carpet",
         "area_m2": area_z},
        {"id": "ceiling_z_max", "plane": f"z={height}", "material": "mat_gypsum",
         "area_m2": area_z},
    ]
    return {
        "room": {"length_m": length, "width_m": width, "height_m": height,
                 "source_pos_m": source, "speed_of_sound_m_s": 343.0,
                 "units": "meter"},
        "materials": materials,
        "surfaces": surfaces,
        "microphones": microphones,
    }


def _dft_matrices(n_conv: int, fs: float) -> tuple[list[list[float]], list[list[float]]]:
    t = np.arange(n_conv, dtype=np.float64)
    freqs = np.asarray(FREQ_BINS_HZ, dtype=np.float64)
    phase = 2.0 * np.pi * np.outer(freqs, t) / fs
    return np.cos(phase).tolist(), np.sin(phase).tolist()


# ---------------------------------------------------------------------------
# Main fixed-seed graph
# ---------------------------------------------------------------------------

def build_main_graph(seed: int = SEED) -> dict:
    rng = np.random.default_rng(seed)
    meta = _acoustic_metadata(rng)
    room = meta["room"]
    length, width, height = room["length_m"], room["width_m"], room["height_m"]
    source = room["source_pos_m"]
    mic_pos = [m["position_m"] for m in meta["microphones"]]
    alpha = np.asarray([m["absorption_coefficient"] for m in meta["materials"]],
                       dtype=np.float64)

    r_count = len(mic_pos)
    m_count = len(meta["materials"])
    k_count = len(BAND_CENTERS_HZ)
    f_count = len(FREQ_BINS_HZ)
    t_len = 24
    taps = 160
    fs = 4000.0
    n_conv = t_len + taps - 1
    p_count = len(PATH_SPECS)

    exc = np.zeros(t_len, dtype=np.float64)
    exc[3] = 1.0
    exc += 0.15 * rng.standard_normal(t_len)

    w_cos, w_sin = _dft_matrices(n_conv, fs)
    band_cal = [1.00, 1.00, 0.95, 1.05, 0.90, 1.10,
                1.00, 1.00, 0.95, 1.05, 0.90, 1.00]
    cal_bias = [-3.0, -2.5, -2.0, -1.5, -1.0, -0.8,
                -0.5, -0.3, 0.0, 0.2, 0.4, 0.6]
    loss_weights = [1.2, 1.2, 1.0, 1.0, 0.9, 0.9,
                    0.8, 0.8, 0.7, 0.7, 0.6, 0.6]
    surface_areas = [s["area_m2"] for s in meta["surfaces"]]
    surface_material = [["mat_concrete", "mat_gypsum", "mat_carpet"].index(
        s["material"]) for s in meta["surfaces"]]

    def node(nid, op, inputs, shape, axes=None, params=None, tags=None):
        item = {"id": nid, "op": op, "inputs": inputs, "shape": list(shape)}
        if axes is not None:
            item["axes"] = axes
        if params:
            item["params"] = params
        if tags:
            item["tags"] = tags
        return item

    nodes = [
        node("p_room_dims", "parameter", [], [3], ["coord"],
             {"param_kind": "room_geometry"}, ),
        node("p_src_pos", "parameter", [], [3], ["coord"],
             {"param_kind": "source_position"}),
        node("p_mic_pos", "parameter", [], [r_count, 3], ["mic", "coord"],
             {"param_kind": "microphone_position"}),
        node("p_alpha", "parameter", [], [m_count, k_count],
             ["material", "band"], {"param_kind": "material_absorption"}),
        node("n_alpha_eff", "area_weighted_absorption", ["p_alpha"], [k_count],
             ["band"], {"surface_area": surface_areas,
                        "surface_material": surface_material,
                        "material_count": m_count}),
        node("n_alpha_bb", "reduce_mean", ["n_alpha_eff"], [1], ["band"],
             {"axis": None, "keepdims": True}),
        node("c_one", "constant", [], [1], params={"value_source": "literal"}),
        node("n_one_minus_alpha", "elem_sub", ["c_one", "n_alpha_bb"], [1]),
        node("n_rho", "element_sqrt", ["n_one_minus_alpha"], [1],
             tags=["domain_sensitive"]),
        node("n_paths", "room_image_paths",
             ["p_room_dims", "p_src_pos", "p_mic_pos"], [r_count, p_count],
             ["mic", "path"],
             {"paths": PATH_SPECS, "speed_of_sound": room["speed_of_sound_m_s"]}),
        node("n_path_gain", "path_reflection_gain", ["n_rho", "n_paths"],
             [r_count, p_count], ["mic", "path"],
             {"reflection_order": [p["order"] for p in PATH_SPECS],
              "distance_floor": 1.0}),
        node("c_excitation", "constant", [], [t_len], ["time"]),
        node("n_exc_amp", "element_scale", ["c_excitation"], [t_len],
             ["time"], {"scale": 0.8}),
        node("n_rir", "rir_gaussian_synthesize", ["n_paths", "n_path_gain"],
             [r_count, taps], ["mic", "tap"],
             {"fs": fs, "taps": taps, "sigma_taps": 2.2,
              "support_sigma": 4.0,
              "speed_of_sound": room["speed_of_sound_m_s"]}),
        node("n_rir_norm", "element_scale", ["n_rir"], [r_count, taps],
             ["mic", "tap"], {"scale": 1.0 / taps}),
        node("n_conv", "conv1d_full", ["n_exc_amp", "n_rir_norm"],
             [r_count, n_conv], ["mic", "time"], {"mode": "full"}),
        node("n_dft_cos", "linear_map", ["n_conv"], [r_count, f_count],
             ["mic", "freq_bin"], {"weight": w_cos, "basis": "cosine_dft"}),
        node("n_dft_sin", "linear_map", ["n_conv"], [r_count, f_count],
             ["mic", "freq_bin"], {"weight": w_sin, "basis": "sine_dft"}),
        node("n_power", "power_spectrum", ["n_dft_cos", "n_dft_sin"],
             [r_count, f_count], ["mic", "freq_bin"],
             tags=["power_spectrum"]),
        node("n_band_cal", "element_scale", ["n_power"], [r_count, f_count],
             ["mic", "freq_bin"], {"scale": band_cal}),
        node("n_floor", "element_add_const", ["n_band_cal"],
             [r_count, f_count], ["mic", "freq_bin"], {"bias": 1e-10},
             tags=["numerical_floor"]),
        node("n_logspec", "element_log", ["n_floor"], [r_count, f_count],
             ["mic", "freq_bin"], tags=["log_power_spectrum",
                                          "domain_sensitive"]),
        node("n_db_scale", "element_scale", ["n_logspec"],
             [r_count, f_count], ["mic", "freq_bin"],
             {"scale": 10.0 / float(np.log(10.0))},
             tags=["element_wise_scale"]),
        node("n_cal_bias", "element_add_const", ["n_db_scale"],
             [r_count, f_count], ["mic", "freq_bin"], {"bias": cal_bias},
             tags=["element_wise_add"]),
        node("n_out_gain", "element_scale", ["n_cal_bias"],
             [r_count, f_count], ["mic", "freq_bin"], {"scale": 0.5},
             tags=["output_scale"]),
        node("n_loss", "weighted_sum", ["n_out_gain"], [1], None,
             {"weights": loss_weights}),
    ]

    # Attach leaf literal values (kept next to node construction for clarity).
    value_by_id = {
        "p_room_dims": [length, width, height],
        "p_src_pos": source,
        "p_mic_pos": mic_pos,
        "p_alpha": alpha.tolist(),
        "c_one": [1.0],
        "c_excitation": exc.tolist(),
    }
    for item in nodes:
        if item["id"] in value_by_id:
            item["value"] = value_by_id[item["id"]]

    return {
        "format": "acoustic-compute-graph",
        "schema_version": "1.0",
        "seed": seed,
        "generator": "acoustic_audit.generator.build_main_graph",
        "description": "固定种子房间脉冲响应对数功率谱预测计算图（主样例）",
        "check": dict(rtol=1e-5, atol=1e-7, fd_step=1e-6,
                      step_rule="relative_h_times_max_one_abs_value"),
        **meta,
        "frequency_bins_hz": FREQ_BINS_HZ,
        "bin_band_index": BIN_BAND_INDEX,
        "band_centers_hz": BAND_CENTERS_HZ,
        "band_labels": BAND_LABELS,
        "band_groups": BAND_GROUPS,
        "band_ranges_hz": BAND_RANGES_HZ,
        "nodes": nodes,
        "outputs": ["n_out_gain"],
        "sink": "n_loss",
    }


# ---------------------------------------------------------------------------
# Hand-crafted log-domain boundary sample
# ---------------------------------------------------------------------------

BOUNDARY_FREQ_HZ = [63.0, 125.0, 250.0, 500.0, 1000.0, 2000.0]
BOUNDARY_BAND_INDEX = [0, 0, 1, 1, 2, 2]
BOUNDARY_BANDS = ["low_63_125Hz", "mid_250_500Hz", "high_1k_2k"]
BOUNDARY_RANGES = [[20.0, 180.0], [180.0, 710.0], [710.0, 2400.0]]

# Signed pressure-like spectrum input: low band contains an exact zero and a
# negative near-zero crossing (destructive interference at low frequency).
BOUNDARY_X = [[0.0, -2.5e-9, 0.30, 0.42, 0.55, 0.66]]
BOUNDARY_BIAS = [-2.0, -1.5, -1.0, -0.5, 0.0, 0.5]
BOUNDARY_SCALE = 10.0 / float(np.log(10.0))


def _boundary_metadata() -> dict:
    return {
        "room": {"length_m": 7.0, "width_m": 4.6, "height_m": 2.8,
                 "source_pos_m": [1.4, 2.0, 1.5],
                 "speed_of_sound_m_s": 343.0, "units": "meter",
                 "note": "人工边界样本使用固定房间参数"},
        "materials": [
            {"id": "mat_concrete", "name": "混凝土墙面",
             "absorption_bands_hz": BAND_CENTERS_HZ,
             "absorption_coefficient": [0.01, 0.01, 0.02, 0.02, 0.03, 0.04]},
        ],
        "surfaces": [{"id": "wall_x_min", "plane": "x=0",
                      "material": "mat_concrete", "area_m2": 12.88}],
        "microphones": [{"id": "mic_0", "position_m": [3.2, 1.2, 1.2]}],
    }


def build_boundary_graph() -> dict:
    """Original valid boundary chain: power -> floor -> log -> scale -> bias."""
    nodes = [
        {"id": "n_re", "op": "constant", "inputs": [], "shape": [1, 6],
         "axes": ["mic", "freq_bin"], "value": BOUNDARY_X,
         "note": "带符号声压实部；低频两个 bin 为零/负近零穿越点"},
        {"id": "n_im", "op": "constant", "inputs": [], "shape": [1, 6],
         "axes": ["mic", "freq_bin"], "value": [[0.0] * 6]},
        {"id": "n_power", "op": "power_spectrum", "inputs": ["n_re", "n_im"],
         "shape": [1, 6], "axes": ["mic", "freq_bin"]},
        {"id": "n_floor", "op": "element_add_const", "inputs": ["n_power"],
         "shape": [1, 6], "axes": ["mic", "freq_bin"],
         "params": {"bias": 1e-12}, "tags": ["numerical_floor"]},
        {"id": "n_log", "op": "element_log", "inputs": ["n_floor"],
         "shape": [1, 6], "axes": ["mic", "freq_bin"],
         "tags": ["log_power_spectrum", "domain_sensitive"]},
        {"id": "n_db_scale", "op": "element_scale", "inputs": ["n_log"],
         "shape": [1, 6], "axes": ["mic", "freq_bin"],
         "params": {"scale": BOUNDARY_SCALE}},
        {"id": "n_cal_bias", "op": "element_add_const",
         "inputs": ["n_db_scale"], "shape": [1, 6],
         "axes": ["mic", "freq_bin"], "params": {"bias": BOUNDARY_BIAS}},
        {"id": "n_loss", "op": "weighted_sum", "inputs": ["n_cal_bias"],
         "shape": [1], "params": {"weights": [1.0] * 6}},
    ]
    return {
        "format": "acoustic-compute-graph",
        "schema_version": "1.0",
        "seed": SEED,
        "generator": "acoustic_audit.generator.build_boundary_graph",
        "description": "对数定义域边界人工样本（原始合法链：先功率后对数+地板）",
        "sample_kind": "log_domain_boundary_manual",
        "check": {"rtol": 1e-5, "atol": 1e-9, "fd_step": 1e-6},
        **_boundary_metadata(),
        "frequency_bins_hz": BOUNDARY_FREQ_HZ,
        "bin_band_index": BOUNDARY_BAND_INDEX,
        "band_centers_hz": [63, 125, 250, 500, 1000, 2000],
        "band_labels": BOUNDARY_BANDS,
        "band_ranges_hz": BOUNDARY_RANGES,
        "nodes": nodes,
        "outputs": ["n_cal_bias"],
        "sink": "n_loss",
    }


def build_boundary_naive_graph() -> dict:
    """Designer-style aggressive merge candidate.

    The merge covers ``n_power, n_floor, n_log, n_db_scale, n_cal_bias`` but
    rewrites ``log(power(x)+floor)`` as ``2*log(x)`` with the scale/bias
    folded in, dropping the square guard and the floor. Low-frequency bins
    with x=0 / x<0 violate the logarithm domain.
    """
    original = build_boundary_graph()
    merged_node = {
        "id": "n_naive_merge",
        "op": "fused_naive_logpower",
        "inputs": ["n_re"],
        "shape": [1, 6],
        "axes": ["mic", "freq_bin"],
        "params": {
            "rewrite": "log(power_spectrum(x)) + scale/bias -> "
                        "scale * (2 * log(x)) + bias",
            "covered_original_nodes": ["n_power", "n_floor", "n_log",
                                       "n_db_scale", "n_cal_bias"],
            "scale": BOUNDARY_SCALE,
            "bias": BOUNDARY_BIAS,
            "dropped_guards": ["power_spectrum square (x^2 >= 0)",
                               "additive log floor eps=1e-12"],
        },
        "tags": ["aggressive_fusion", "domain_violating_candidate"],
    }
    nodes = [n for n in original["nodes"]
             if n["id"] in ("n_re", "n_im", "n_loss")]
    loss = next(n for n in nodes if n["id"] == "n_loss")
    loss["inputs"] = ["n_naive_merge"]
    nodes.insert(1, merged_node)
    graph = copy.deepcopy(original)
    graph["nodes"] = nodes
    graph["outputs"] = ["n_naive_merge"]
    graph["description"] = ("设计师式激进融合候选：对数功率谱与相邻逐元素算子"
                            "被合并，但错误改写了幂/对数顺序")
    graph["sample_kind"] = "log_domain_boundary_naive_fused"
    graph["fusion_candidate"] = {
        "covers": ["n_power", "n_floor", "n_log", "n_db_scale", "n_cal_bias"],
        "fused_node": "n_naive_merge",
        "rule": "aggressive_algebraic_rewrite",
    }
    return graph


# ---------------------------------------------------------------------------
# Finite-precision accumulation stress sample
# ---------------------------------------------------------------------------

def build_fp_graph() -> dict:
    """Cubic + long affine accumulation chain checked with a coarse FD step.

    The declared check uses a coarse central-difference step (h=1e-2) so the
    cubic truncation error exceeds the tight declared tolerance; the
    attribution h-sweep then identifies finite-precision/FD accumulation
    rather than a semantic or fusion defect.
    """
    values = [0.70, 0.80, 0.60, 0.90]
    nodes = [
        {"id": "n_x", "op": "constant", "inputs": [], "shape": [4],
         "value": values, "note": "三次非线性链输入"},
        {"id": "n_x2", "op": "elem_mul", "inputs": ["n_x", "n_x"],
         "shape": [4]},
        {"id": "n_x3", "op": "elem_mul", "inputs": ["n_x2", "n_x"],
         "shape": [4]},
    ]
    prev = "n_x3"
    for i in range(16):
        nid = f"n_aff_{i:02d}"
        nodes.append({"id": nid, "op": "element_scale", "inputs": [prev],
                      "shape": [4], "params": {"scale": 1.0003},
                      "tags": ["accumulation_chain"]})
        prev = nid
    nodes.append({"id": "n_loss", "op": "weighted_sum", "inputs": [prev],
                  "shape": [1], "params": {"weights": [1.0, 1.0, 1.0, 1.0]}})
    return {
        "format": "acoustic-compute-graph",
        "schema_version": "1.0",
        "seed": SEED,
        "generator": "acoustic_audit.generator.build_fp_graph",
        "description": "有限精度累积人工样本（三次项+16 级缩放链，粗步长 FD）",
        "sample_kind": "finite_precision_accumulation_manual",
        "check": {"rtol": 1e-7, "atol": 1e-12, "fd_step": 1e-2,
                  "step_mode": "fixed",
                  "step_rule": "fixed_relative_h_times_abs_value"},
        "room": {"length_m": 5.0, "width_m": 3.5, "height_m": 2.6,
                 "source_pos_m": [1.0, 1.0, 1.4],
                 "speed_of_sound_m_s": 343.0},
        "materials": [], "microphones": [],
        "nodes": nodes, "outputs": [prev], "sink": "n_loss",
    }


# ---------------------------------------------------------------------------
# Invalid graphs (business error code coverage)
# ---------------------------------------------------------------------------

def build_invalid_log_graph() -> dict:
    graph = build_boundary_graph()
    graph["description"] = "非法图：对数算子直接作用于含 0/负值的常量"
    graph["sample_kind"] = "invalid_log_domain"
    bad = {"id": "n_x_bad", "op": "constant", "inputs": [], "shape": [2],
           "value": [0.0, -0.4]}
    log_bad = {"id": "n_log_bad", "op": "element_log",
               "inputs": ["n_x_bad"], "shape": [2],
               "tags": ["expected_error:ACG-E-LOG-DOMAIN"]}
    loss = {"id": "n_loss_bad", "op": "weighted_sum",
            "inputs": ["n_log_bad"], "shape": [1],
            "params": {"weights": [1.0, 1.0]}}
    graph["nodes"] = [bad, log_bad, loss]
    graph["outputs"] = ["n_log_bad"]
    graph["sink"] = "n_loss_bad"
    graph.pop("check", None)
    return graph


def build_invalid_ref_graph() -> dict:
    return {
        "format": "acoustic-compute-graph", "schema_version": "1.0",
        "seed": SEED, "sample_kind": "invalid_reference_closure",
        "description": "非法图：输入引用了不存在的节点（引用未闭合）",
        "room": {"length_m": 6.0, "width_m": 4.0, "height_m": 2.8},
        "materials": [], "microphones": [],
        "nodes": [
            {"id": "n_x_ok", "op": "constant", "inputs": [], "shape": [2],
             "value": [1.0, 2.0]},
            {"id": "n_scale_bad", "op": "element_scale",
             "inputs": ["n_missing_node"], "shape": [2],
             "params": {"scale": 2.0},
             "tags": ["expected_error:ACG-E-REF-CLOSURE"]},
        ],
        "outputs": ["n_scale_bad"],
    }


def build_invalid_shape_graph() -> dict:
    return {
        "format": "acoustic-compute-graph", "schema_version": "1.0",
        "seed": SEED, "sample_kind": "invalid_zero_shape",
        "description": "非法图：节点形状维度为 0（维度必须为正）",
        "room": {"length_m": 6.0, "width_m": 4.0, "height_m": 2.8},
        "materials": [], "microphones": [],
        "nodes": [
            {"id": "n_empty", "op": "constant", "inputs": [], "shape": [0],
             "value": [], "tags": ["expected_error:ACG-E-SHAPE-POSITIVE"]},
            {"id": "n_log_empty", "op": "element_log",
             "inputs": ["n_empty"], "shape": [0]},
        ],
        "outputs": ["n_log_empty"],
    }


# ---------------------------------------------------------------------------
# Parameter variants for incremental recompute
# ---------------------------------------------------------------------------

def build_material_variant(base: dict) -> dict:
    graph = copy.deepcopy(base)
    graph["sample_kind"] = "parameter_variant_material"
    graph["description"] = ("参数变化样例：地毯材料低频吸声系数上调 0.15"
                          "（材料参数变化 -> 受影响节点增量重算）")
    for node in graph["nodes"]:
        if node["id"] == "p_alpha":
            alpha = np.asarray(node["value"], dtype=np.float64)
            # mat_carpet is material index 2; raise low bands 0/1 by 0.15.
            alpha[2, 0] = round(min(alpha[2, 0] + 0.15, 0.95), 4)
            alpha[2, 1] = round(min(alpha[2, 1] + 0.15, 0.95), 4)
            node["value"] = alpha.tolist()
            node["change"] = {"kind": "material_absorption",
                              "target": "mat_carpet", "bands": [0, 1],
                              "delta": 0.15}
    return graph


def build_mic_variant(base: dict) -> dict:
    graph = copy.deepcopy(base)
    graph["sample_kind"] = "parameter_variant_microphone"
    graph["description"] = ("参数变化样例：mic_1 位置移动 [0.30, -0.20, 0.10] m"
                          "（传声器位置变化 -> 受影响节点增量重算）")
    for node in graph["nodes"]:
        if node["id"] == "p_mic_pos":
            positions = np.asarray(node["value"], dtype=np.float64)
            positions[1] = np.round(positions[1] + [0.30, -0.20, 0.10], 3)
            node["value"] = positions.tolist()
            node["change"] = {"kind": "microphone_position",
                              "target": "mic_1", "delta_m": [0.30, -0.20, 0.10]}
    for mic in graph.get("microphones", []):
        if mic["id"] == "mic_1":
            mic["position_m"] = [float(v) for v in positions[1]]
    return graph


# ---------------------------------------------------------------------------
# Generation entry point
# ---------------------------------------------------------------------------

def generate_all(graphs_dir: str | Path = GRAPHS_DIR) -> dict[str, Path]:
    graphs_dir = Path(graphs_dir)
    graphs_dir.mkdir(parents=True, exist_ok=True)
    main_graph = build_main_graph(SEED)
    boundary_graph = build_boundary_graph()
    naive_graph = build_boundary_naive_graph()
    fp_graph = build_fp_graph()
    invalid_log = build_invalid_log_graph()
    invalid_ref = build_invalid_ref_graph()
    invalid_shape = build_invalid_shape_graph()
    material_variant = build_material_variant(main_graph)
    mic_variant = build_mic_variant(main_graph)

    written = {
        MAIN_GRAPH_NAME: dump_json(graphs_dir / MAIN_GRAPH_NAME, main_graph),
        BOUNDARY_GRAPH_NAME: dump_json(graphs_dir / BOUNDARY_GRAPH_NAME,
                                       boundary_graph),
        BOUNDARY_NAIVE_NAME: dump_json(graphs_dir / BOUNDARY_NAIVE_NAME,
                                       naive_graph),
        FP_GRAPH_NAME: dump_json(graphs_dir / FP_GRAPH_NAME, fp_graph),
        INVALID_LOG_NAME: dump_json(graphs_dir / INVALID_LOG_NAME, invalid_log),
        INVALID_REF_NAME: dump_json(graphs_dir / INVALID_REF_NAME, invalid_ref),
        INVALID_SHAPE_NAME: dump_json(graphs_dir / INVALID_SHAPE_NAME,
                                      invalid_shape),
        MATERIAL_VARIANT_NAME: dump_json(graphs_dir / MATERIAL_VARIANT_NAME,
                                         material_variant),
        MIC_VARIANT_NAME: dump_json(graphs_dir / MIC_VARIANT_NAME, mic_variant),
    }
    return written


if __name__ == "__main__":
    paths = generate_all()
    for name, path in paths.items():
        print(f"wrote {name}: {path}")
