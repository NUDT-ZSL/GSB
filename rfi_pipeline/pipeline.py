"""流水线编排：读取输入目录，产出确定性结果文件与归因报告。"""

import hashlib
import os
import statistics

import numpy as np

from . import errors as err
from .attribute import match_segment
from .fuse import fuse
from .models import SCHEMA_VERSION, disagreement, load_model, predict_label, predict_proba
from .spectrum import load_segment, model_features, morphology, select_usable
from .util import (
    dump_json,
    fingerprint,
    fmt,
    load_json,
    parse_ts,
    read_csv_dicts,
    round6,
    sha256_file,
    write_csv,
)


def _load_pointing(path):
    rows = read_csv_dicts(path)
    samples = []
    for r in rows:
        samples.append((parse_ts(r["timestamp"]), float(r["az_deg"]), float(r["el_deg"])))
    samples.sort(key=lambda s: s[0])
    return samples


def _pointing_window(samples, start, end):
    win = [s for s in samples if start <= s[0] <= end]
    if not win:
        return None
    azs = [s[1] for s in win]
    els = [s[2] for s in win]
    return {
        "n_samples": len(win),
        "az_range": [round6(min(azs)), round6(max(azs))],
        "el_range": [round6(min(els)), round6(max(els))],
    }


def run(input_dir, output_dir, threshold=0.5, trust_confidence=0.7):
    os.makedirs(output_dir, exist_ok=True)
    error_rows = []
    seg_errors = {}

    def add_error(code, scope, segment_id, message):
        error_rows.append((code, scope, segment_id, message))
        if segment_id:
            seg_errors.setdefault(segment_id, []).append(code)

    catalog_path = os.path.join(input_dir, "rfi_catalog.json")
    pattern_path = os.path.join(input_dir, "antenna_pattern.json")
    catalog = load_json(catalog_path)
    pattern = load_json(pattern_path)
    catalog_fp = fingerprint(catalog_path)
    pattern_fp = fingerprint(pattern_path)

    models = []
    model_fps = {}
    models_dir = os.path.join(input_dir, "models")
    for fname in sorted(os.listdir(models_dir)):
        if not fname.endswith(".json"):
            continue
        path = os.path.join(models_dir, fname)
        model = load_model(path, load_json(path))
        models.append(model)
        model_fps[model["name"]] = fingerprint(path)

    global_error = False
    for m in models:
        if m["schema"] != SCHEMA_VERSION:
            add_error(err.E_202, "global", "",
                      f"模型{m['name']}的schema版本{m['schema']}不受支持")
            global_error = True
        if catalog["version"] not in m["compatible_catalog_versions"]:
            add_error(err.E_201, "global", "",
                      f"模型{m['name']}兼容清单版本{m['compatible_catalog_versions']}，"
                      f"当前清单版本{catalog['version']}")
            global_error = True

    pointing = _load_pointing(os.path.join(input_dir, "pointing.csv"))
    segments = sorted(read_csv_dicts(os.path.join(input_dir, "segments.csv")),
                      key=lambda r: r["segment_id"])

    labels_path = os.path.join(input_dir, "labels.csv")
    labels = {}
    if os.path.exists(labels_path):
        for r in read_csv_dicts(labels_path):
            labels[r["segment_id"]] = r

    pred_rows, dis_rows, feat_rows, attr_rows, fused_rows = [], [], [], [], []
    seg_summaries = []

    for seg in segments:
        sid = seg["segment_id"]
        start, end = parse_ts(seg["start_time"]), parse_ts(seg["end_time"])
        spec_path = os.path.join(input_dir, "spectra", f"{sid}.npz")

        try:
            freq, inten, valid = load_segment(spec_path)
        except Exception as exc:
            add_error(err.E_103, "segment", sid, f"频谱文件不可读取: {exc}")
            fused_rows.append([sid, "ERROR", fmt(0), "", "E_103"])
            seg_summaries.append({"segment_id": sid, "final_label": "ERROR",
                                  "errors": [err.E_103]})
            continue

        f_use, i_use, n_missing, n_zero = select_usable(freq, inten, valid)
        if len(valid) and n_missing / len(valid) > err.MISSING_CHANNEL_TOLERANCE:
            add_error(err.E_101, "segment", sid,
                      f"缺失频点{n_missing}/{len(valid)}超过容忍{err.MISSING_CHANNEL_TOLERANCE}")

        pw = _pointing_window(pointing, start, end)
        if pw is None:
            add_error(err.E_102, "segment", sid,
                      f"观测时段[{seg['start_time']},{seg['end_time']}]内无指向角采样")
            az_range = None
        else:
            az_range = pw["az_range"]

        feats = model_features(f_use, i_use)
        probs, labs = [], []
        for m in models:
            p = predict_proba(m, feats)
            probs.append(p)
            labs.append(predict_label(p))
            pred_rows.append([sid, m["name"], m["version"], fmt(p[0]), fmt(p[1]),
                              predict_label(p)])
        dis = disagreement(probs, labs, threshold)
        dis_rows.append([sid, fmt(dis["score"]), dis["type"],
                         int(dis["label_conflict"]), fmt(dis["prob_spread"]),
                         int(dis["high"])])

        attribution = None
        if dis["high"]:
            morph = morphology(freq, inten, valid)
            feat_rows.append([
                sid, morph["n_channels_total"], morph["n_missing"], morph["n_zero"],
                morph["n_used"], int(morph["degraded"]),
                morph["line_width_channels"] if morph["line_width_channels"] is not None else "",
                "" if morph["narrowband_spike"] is None else int(morph["narrowband_spike"]),
                "" if morph["peak_freq_mhz"] is None else fmt(morph["peak_freq_mhz"]),
                "" if morph["elevated_fraction"] is None else fmt(morph["elevated_fraction"]),
                "" if morph["continuum_slope_per_100mhz"] is None
                else fmt(morph["continuum_slope_per_100mhz"]),
                "" if morph["inband_ripple"] is None else fmt(morph["inband_ripple"]),
            ])
            if az_range is not None and not morph["degraded"]:
                excess = np.clip(i_use - float(np.median(i_use)), 0.0, None)
                total_excess = float(excess.sum())
                band_excess = {}
                for src in catalog["sources"]:
                    lo, hi = float(src["band_mhz"][0]), float(src["band_mhz"][1])
                    m = (f_use >= lo) & (f_use <= hi)
                    frac = float(excess[m].sum()) / total_excess if total_excess > 0 else 0.0
                    band_excess[src["source_id"]] = round(frac, 6)
                attribution = match_segment(morph, float(freq.min()), float(freq.max()),
                                            az_range, catalog, pattern, band_excess)
                for rank, cand in enumerate(attribution["candidates"], start=1):
                    attr_rows.append([
                        sid, rank, cand["source_id"], fmt(cand["confidence"]),
                        fmt(cand["band_score"]), fmt(cand["shape_score"]),
                        fmt(cand["azimuth_score"]),
                        f"[{cand['az_offset_range_deg'][0]:.2f},{cand['az_offset_range_deg'][1]:.2f}]",
                        f"[{cand['gain_range_db'][0]:.2f},{cand['gain_range_db'][1]:.2f}]",
                        int(cand["sidelobe_entry_possible"]),
                        "|".join(cand["exclusion_reasons"]),
                    ])
                if not attribution["attributed"]:
                    attr_rows.append([sid, 0, "UNATTRIBUTED", "", "", "", "", "", "",
                                      "", attribution["unattributed_reason"]])

        median_p_astro = statistics.median(p[0] for p in probs)
        fused = fuse(median_p_astro, dis, attribution, threshold)
        fused_rows.append([sid, fused["final_label"], fmt(fused["fused_confidence"]),
                           fmt(fused["fused_p_astro"]), "; ".join(fused["evidence"])])
        seg_summaries.append({
            "segment_id": sid,
            "final_label": fused["final_label"],
            "fused_confidence": fused["fused_confidence"],
            "disagreement": dis,
            "evidence": fused["evidence"],
            "errors": seg_errors.get(sid, []),
        })

    trusted_rows, review_rows = [], []
    for rec in seg_summaries:
        sid = rec["segment_id"]
        codes = []
        if rec.get("errors"):
            codes.append("R_ERR_SEGMENT")
        if global_error:
            codes.append("R_ERR_GLOBAL")
        dis = rec.get("disagreement")
        if dis and dis["high"]:
            codes.append("R_DIV_LABEL" if dis["label_conflict"] else "R_DIV_PROB")
        if rec["final_label"] == "RFI":
            codes.append("R_RFI")
        if rec["final_label"] == "ERROR":
            codes.append("R_ERR_SEGMENT")
        conf = rec.get("fused_confidence", 0.0)
        if rec["final_label"] == "ASTRO" and conf < trust_confidence:
            codes.append("R_LOWCONF")
        reason = "+".join(dict.fromkeys(codes)) if codes else "OK"
        row = [sid, rec["final_label"], fmt(conf), reason]
        if rec["final_label"] == "ASTRO" and not codes:
            trusted_rows.append(row)
        else:
            review_rows.append(row)

    write_csv(os.path.join(output_dir, "model_predictions.csv"),
              ["segment_id", "model", "model_version", "p_astro", "p_rfi", "pred_label"],
              pred_rows)
    write_csv(os.path.join(output_dir, "disagreement.csv"),
              ["segment_id", "score", "type", "label_conflict", "prob_spread",
               "high_disagreement"], dis_rows)
    write_csv(os.path.join(output_dir, "features.csv"),
              ["segment_id", "n_channels_total", "n_missing", "n_zero", "n_used",
               "degraded", "line_width_channels", "narrowband_spike", "peak_freq_mhz",
               "elevated_fraction", "continuum_slope_per_100mhz", "inband_ripple"],
              feat_rows)
    write_csv(os.path.join(output_dir, "attribution.csv"),
              ["segment_id", "rank", "source_id", "confidence", "band_score",
               "shape_score", "azimuth_score", "az_offset_range_deg", "gain_range_db",
               "sidelobe_entry_possible", "exclusion_reasons"], attr_rows)
    write_csv(os.path.join(output_dir, "fused_results.csv"),
              ["segment_id", "final_label", "fused_confidence", "fused_p_astro",
               "evidence"], fused_rows)
    write_csv(os.path.join(output_dir, "trusted_signals.csv"),
              ["segment_id", "final_label", "fused_confidence", "review_reason_code"],
              trusted_rows)
    write_csv(os.path.join(output_dir, "review_list.csv"),
              ["segment_id", "final_label", "fused_confidence", "review_reason_code"],
              review_rows)
    write_csv(os.path.join(output_dir, "errors.csv"),
              ["error_code", "scope", "segment_id", "message"], error_rows)

    label_check = None
    if labels:
        checked = correct = 0
        per_seg = {}
        fused_map = {r[0]: r for r in fused_rows}
        for sid, lab in sorted(labels.items()):
            if sid not in fused_map or fused_map[sid][1] == "ERROR":
                continue
            checked += 1
            ok = fused_map[sid][1] == lab["true_label"]
            correct += int(ok)
            per_seg[sid] = {"true_label": lab["true_label"],
                            "pred_label": fused_map[sid][1], "correct": ok}
        label_check = {"n_checked": checked, "n_correct": correct,
                       "accuracy": round6(correct / checked) if checked else None,
                       "segments": per_seg}

    input_hash_parts = sorted([catalog_fp, pattern_fp] +
                              [model_fps[m["name"]] for m in models])
    seg_fp = sha256_file(os.path.join(input_dir, "segments.csv"))[:12]
    run_fp = hashlib.sha256(
        "".join(input_hash_parts + [seg_fp]).encode()).hexdigest()[:12]

    report = {
        "run_fingerprint": run_fp,
        "versions": {
            "models": {m["name"]: m["version"] for m in models},
            "rfi_catalog": catalog["version"],
            "antenna_pattern": pattern.get("version", ""),
        },
        "input_fingerprints": {
            "models": model_fps,
            "rfi_catalog": catalog_fp,
            "antenna_pattern": pattern_fp,
        },
        "parameters": {"disagreement_threshold": threshold,
                       "trust_confidence": trust_confidence},
        "counts": {
            "segments_total": len(segments),
            "high_disagreement": sum(1 for r in dis_rows if r[5] == 1),
            "trusted": len(trusted_rows),
            "review": len(review_rows),
            "errors": len(error_rows),
        },
        "errors": [{"code": c, "scope": s, "segment_id": g, "message": m}
                   for c, s, g, m in error_rows],
        "label_check": label_check,
        "segments": seg_summaries,
    }
    dump_json(os.path.join(output_dir, "report.json"), report)
    return report
