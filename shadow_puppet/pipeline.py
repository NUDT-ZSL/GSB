"""命令式流水线：样本 -> 解析 -> 编码 -> 生成 -> 核验 -> 评分 -> 归档。"""

import json
import os
import uuid

import numpy as np
from PIL import Image

from . import archive, encoder, generator, samples, scoring, verify
from .errors import E_COND, E_OUTLINE, E_POSE, PoseTextError
from .parser import parse_pose_text


def run_once(
    sample,
    pose_text,
    seed,
    results_dir,
    db_path,
    thresholds=None,
    role_id=None,
    save_artifacts=True,
):
    """执行一次完整生成并归档，返回结构化结果 dict。"""
    role_id = role_id or sample["role_id"]
    mask = sample["mask"]
    coords = sample["coords"]
    margin = sample["declared_margin"]
    run_id = uuid.uuid4().hex

    try:
        parsed = parse_pose_text(pose_text)
        tensor, condition_summary = encoder.encode(mask, coords, parsed["angle_ranges"])
        result = generator.generate(mask, coords, parsed, seed, declared_margin=margin)
        report = verify.verify_generation(
            result["labels"],
            result["markers"],
            mask,
            result["input_coords"],
            result["generated_coords"],
            parsed,
            result["oob"],
            thresholds=thresholds,
            raise_on_fail=False,
            play_area=sample.get("play_area"),
            structural_result=result.get("structural_oob"),
        )
        score = scoring.score_generation(report)
        status = "ok" if report["passed_outline"] and not report["joints"]["misaligned"] else "flagged"
        error_code = E_OUTLINE if report["failed_metrics"] else None
        output = _build_success(
            run_id, role_id, pose_text, seed, sample, parsed, condition_summary,
            tensor, result, report, score, status, error_code,
        )
    except PoseTextError as exc:
        return _error_payload(run_id, role_id, pose_text, seed, E_POSE, exc.to_dict())
    except Exception as exc:
        code = getattr(exc, "code", E_COND)
        if code not in (E_POSE, E_COND, E_OUTLINE):
            code = E_COND
        return _error_payload(run_id, role_id, pose_text, seed, code, exc.to_dict() if hasattr(exc, "to_dict") else {"message": str(exc)})

    if save_artifacts:
        _persist(output, results_dir, db_path, result, mask)
    return output


def _build_success(
    run_id, role_id, pose_text, seed, sample, parsed, condition_summary,
    tensor, result, report, score, status, error_code,
):
    structural = result.get("structural_oob", {"entries": []})
    oob_entries = list(result["oob"]["entries"]) + list(structural.get("entries", []))
    joint_report = report["joints"]
    cond_hash = archive.condition_hash(
        sample["mask"], sample["coords"], parsed["angle_ranges"], seed
    )
    chash = archive.content_hash(result["rgb"], result["labels"], oob_entries, joint_report)
    return {
        "run_id": run_id,
        "role_id": role_id,
        "pose_text": pose_text,
        "seed": int(seed),
        "status": status,
        "error_code": error_code,
        "condition_summary": condition_summary,
        "tensor_shape": list(tensor.shape),
        "outline": report["outline"],
        "thresholds": report["thresholds"],
        "failed_metrics": report["failed_metrics"],
        "joints": joint_report,
        "scoring": score,
        "oob": {
            "count": result["oob"]["count"],
            "first_pixel": result["oob"]["first_pixel"],
            "by_segment": result["oob"]["by_segment"],
            "entries": oob_entries,
            "declared_margin": result["declared_margin"],
        },
        "condition_hash": cond_hash,
        "content_hash": chash,
        "parsed_pose": {
            "text": parsed["text"],
            "angle_ranges": parsed["angle_ranges"],
            "mentions": parsed["mentions"],
        },
    }


def _error_payload(run_id, role_id, pose_text, seed, code, details):
    return {
        "run_id": run_id,
        "role_id": role_id,
        "pose_text": pose_text,
        "seed": int(seed) if seed is not None else None,
        "status": "error",
        "error_code": code,
        "error": details,
    }


def _persist(output, results_dir, db_path, generation_result, mask):
    os.makedirs(results_dir, exist_ok=True)
    safe_pose = _safe_name(output["pose_text"])
    stem = f"{output['role_id']}_seed{output['seed']}_{safe_pose}_{output['run_id'][:8]}"
    image_path = os.path.join(results_dir, stem + "_image.png")
    label_path = os.path.join(results_dir, stem + "_labels.npy")
    report_path = os.path.join(results_dir, stem + "_report.json")

    Image.fromarray(generation_result["rgb"], mode="RGB").save(image_path)
    np.save(label_path, generation_result["labels"])
    with open(report_path, "w", encoding="utf-8") as handle:
        json.dump(output, handle, ensure_ascii=False, indent=2, default=_json_default)

    connection = archive.connect(db_path)
    try:
        record = {
            "run_id": output["run_id"],
            "role_id": output["role_id"],
            "pose_text": output["pose_text"],
            "seed": output["seed"],
            "content_hash": output["content_hash"],
            "condition_hash": output["condition_hash"],
            "score": output["scoring"]["score"],
            "tier": output["scoring"]["tier"],
            "recommendation": output["scoring"]["recommendation"],
            "coverage_recall": output["outline"]["coverage_recall"],
            "overflow_ratio": output["outline"]["overflow_ratio"],
            "boundary_fit": output["outline"]["boundary_fit"],
            "joint_rmse": output["joints"]["rmse"],
            "overflow_count": output["oob"]["count"],
            "misaligned_count": len(output["joints"]["misaligned"]),
            "status": output["status"],
            "error_code": output["error_code"],
            "condition_summary": json.dumps(output["condition_summary"], ensure_ascii=False),
            "scoring_detail": json.dumps(output["scoring"], ensure_ascii=False),
            "joint_report": json.dumps(output["joints"], ensure_ascii=False, default=_json_default),
            "oob_entries": json.dumps(output["oob"]["entries"], ensure_ascii=False),
            "image_path": image_path,
            "report_path": report_path,
        }
        archive.insert_record(connection, record)
    finally:
        connection.close()
    output["image_path"] = image_path
    output["report_path"] = report_path


def _json_default(value):
    if isinstance(value, (np.floating, np.integer)):
        return value.item()
    if isinstance(value, np.ndarray):
        return value.tolist()
    raise TypeError(f"not serializable: {type(value)}")


def _safe_name(text):
    cleaned = "".join(char if char.isalnum() else "_" for char in text)
    return cleaned[:24]


def run_demo(workdir, seed=20260705, pose_seed=7, thresholds=None):
    """端到端演示：构造样本并对全部姿态文本各生成一次。"""
    samples_dir = os.path.join(workdir, "samples")
    results_dir = os.path.join(workdir, "results")
    db_path = os.path.join(results_dir, "gen_records.db")
    sample = samples.ensure_samples(samples_dir, seed=seed)
    outputs = []
    for text in sample["pose_texts"]:
        outputs.append(
            run_once(sample, text, pose_seed, results_dir, db_path, thresholds=thresholds)
        )
    return sample, outputs


def run_extreme(workdir, seed=20260705, pose_seed=7):
    """人工极端角度样本：直接驱动大角度增量并核验，应触发越界/错位。"""
    samples_dir = os.path.join(workdir, "samples")
    results_dir = os.path.join(workdir, "results")
    db_path = os.path.join(results_dir, "gen_records.db")
    sample = samples.ensure_samples(samples_dir, seed=seed)
    outcomes = []
    for case in sample["extreme_poses"]:
        parsed = parse_pose_text(case["text"])
        # 人工覆盖目标关节为极端角度区间
        parsed["angle_ranges"][case["joint"]] = (case["delta"], case["delta"] + 4.0)
        parsed["mentions"].append(
            {
                "joint": case["joint"],
                "side": case["joint"][0],
                "part": case["joint"].split("_", 1)[1],
                "action": "extreme",
                "range": [case["delta"], case["delta"] + 4.0],
                "clause": case["text"],
            }
        )
        tensor, summary = encoder.encode(
            sample["mask"], sample["coords"], parsed["angle_ranges"]
        )
        generation = generator.generate(
            sample["mask"], sample["coords"], parsed, pose_seed,
            declared_margin=sample["declared_margin"],
        )
        report = verify.verify_generation(
            generation["labels"],
            generation["markers"],
            sample["mask"],
            generation["input_coords"],
            generation["generated_coords"],
            parsed,
            generation["oob"],
            raise_on_fail=False,
            play_area=sample.get("play_area"),
            structural_result=generation.get("structural_oob"),
        )
        score = scoring.score_generation(report)
        status = "ok" if report["passed_outline"] and not report["joints"]["misaligned"] else "flagged"
        error_code = E_OUTLINE if report["failed_metrics"] else None
        condition_summary = encoder.condition_summary(
            sample["mask"], sample["coords"], parsed["angle_ranges"]
        )
        output = _build_success(
            uuid.uuid4().hex, sample["role_id"], case["text"], pose_seed, sample,
            parsed, condition_summary,
            np.empty((10, sample["size"], sample["size"]), dtype=np.float32),
            generation, report, score, status, error_code,
        )
        _persist(output, results_dir, db_path, generation, sample["mask"])
        outcome = {
            "case_id": case["id"],
            "text": case["text"],
            "joint": case["joint"],
            "delta": case["delta"],
            "content_hash": output["content_hash"],
            "image_path": output["image_path"],
            "outline": report["outline"],
            "failed_metrics": report["failed_metrics"],
            "misaligned": [item["joint"] for item in report["joints"]["misaligned"]],
            "joint_rmse": report["joints"]["rmse"],
            "scoring": score,
        }
        outcomes.append(outcome)
    return outcomes
