import hashlib
from pathlib import Path

from .alignment import align_stages, attach_alignment
from .config import load_config, resolve_path
from .detection import detect_frames, find_manifest
from .errors import TemplateValidationError
from .findings import derive_findings
from .review import build_review_clips
from .segmentation import segment_stages
from .template import load_template, validate_template
from .utils import canonical_json, canonical_run_id, read_json, sha256_file


PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _resolve_template(config, template_path, manifest, project_root):
    if template_path:
        return Path(template_path)
    configured = config.get("template_path")
    if configured:
        path = resolve_path(configured, project_root)
        if path.exists():
            return path
    template_id = manifest.get("template_id")
    if template_id:
        candidate = Path(project_root) / "templates" / f"{template_id}.json"
        if candidate.exists():
            return candidate
    raise TemplateValidationError(
        "无法定位工序模板：未指定 --template，配置中的 template_path 不存在，"
        "且 manifest.template_id 未对应 templates/<id>.json",
        code="E_TEMPLATE_NOT_FOUND",
        details={"template_path": config.get("template_path"), "template_id": template_id},
    )


def _input_hash(manifest_path, frame_hashes, config, template):
    manifest_hash = sha256_file(manifest_path)
    material = {
        "manifest_sha256": manifest_hash,
        "frames": frame_hashes,
        "config": config,
        "template": template,
        "algorithm": config.get("algorithm_version", "gsb-1.0.0"),
    }
    digest = hashlib.sha256(canonical_json(material).encode("utf-8")).hexdigest()
    run_id = canonical_run_id(
        {
            "input": digest,
            "algorithm": config.get("algorithm_version", "gsb-1.0.0"),
        }
    )
    return digest, run_id


def analyze_sample(input_dir, config=None, config_path=None, template_path=None, project_root=None):
    project_root = Path(project_root or PROJECT_ROOT)
    config = config or load_config(config_path)
    input_dir = Path(input_dir).resolve()
    manifest_path = find_manifest(input_dir)
    manifest = read_json(manifest_path)
    resolved_template = _resolve_template(config, template_path, manifest, project_root)
    template = load_template(resolved_template)
    declared_template = manifest.get("template_id")
    if declared_template and declared_template != template["template_id"]:
        raise TemplateValidationError(
            f"样本 manifest.template_id={declared_template} 与模板 "
            f"{template['template_id']} 不一致",
            code="E_TEMPLATE_MISMATCH",
            details={
                "manifest_template_id": declared_template,
                "template_id": template["template_id"],
            },
        )

    detection = detect_frames(input_dir, config, manifest)
    fps = float(detection["fps"])
    segmentation = segment_stages(detection, config)
    alignment = align_stages(segmentation["stages"], template, config)
    attach_alignment(segmentation["stages"], alignment)
    review_clips = build_review_clips(detection, segmentation["stages"], config)
    findings = derive_findings(
        alignment,
        segmentation["stages"],
        template,
        review_clips,
        config,
        fps,
    )

    frames = detection["frames"]
    occluded = sum(1 for frame in frames if frame.get("tool_occluded"))
    with_tool = sum(1 for frame in frames if frame.get("dominant_tool"))
    omissions = findings["omissions"]
    confirmed_omissions = [item for item in omissions if item["status"] == "omitted"]
    uncertain_omissions = [
        item for item in omissions if item["status"] == "uncertain_missing"
    ]
    statistics = {
        "aligned_path_length": len(alignment["path"]),
        "boundary_count": max(0, len(segmentation["boundaries"]) - 1),
        "confirmed_omission_count": len(confirmed_omissions),
        "cumulative_alignment_cost": alignment["cumulative_cost"],
        "frames_with_occluded_tool": occluded,
        "frames_with_tool": with_tool,
        "interaction_records_per_frame": len(frames),
        "inversion_count": len(findings["inversions"]),
        "omission_count": len(omissions),
        "review_clip_count": len(review_clips),
        "rollback_count": len(findings["rollbacks"]),
        "stage_count": len(segmentation["stages"]),
        "uncertain_omission_count": len(uncertain_omissions),
    }
    input_hash, run_id = _input_hash(
        manifest_path, detection["frame_hashes"], config, template
    )
    template_validation = {
        "template_id": template["template_id"],
        "title": template["title"],
        "step_count": len(template["steps"]),
        "required_criteria_fields": list(template["required_criteria_fields"]),
        "steps": template["steps"],
        "valid": True,
    }
    result = {
        "algorithm_version": config.get("algorithm_version", "gsb-1.0.0"),
        "case_id": manifest.get("case_id", input_dir.name),
        "run_id": run_id,
        "template_id": template["template_id"],
        "template_validation": template_validation,
        "input": {
            "path": str(input_dir),
            "manifest": manifest,
            "input_files_sha256": input_hash,
        },
        "detection": {
            "fps": fps,
            "frame_count": len(frames),
            "frames": frames,
            "summary": detection["summary"],
        },
        "segmentation": segmentation,
        "alignment": alignment,
        "findings": findings,
        "review_clips": review_clips,
        "statistics": statistics,
    }
    return result
