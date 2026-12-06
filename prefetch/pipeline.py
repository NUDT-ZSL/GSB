"""端到端编排：准备样本 -> 仿真 -> 凭证 -> 验收 -> 落账 -> 报告。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Optional

from .config import REPO_ROOT, load_bundle, load_json, dump_json
from .credential import build_credential, verify_credential_independently
from .engine import PrefetchEngine
from .acceptance import evaluate_acceptance
from .generate_samples import generate_all
from .hashing import sha256_file
from .ledger import Ledger, list_versions, restore_equality_check, write_ledger_index
from .manifest import parse_manifest
from .report import render_report


SAMPLE_INPUT_NAMES = ["manifest.json", "volumes.json", "events.json", "truth.json"]


def ensure_samples(bundle, regenerate: bool):
    required = [bundle.manifest_path, bundle.volumes_path, bundle.events_path, bundle.truth_path]
    if regenerate or any(not path.exists() for path in required):
        config = load_json(bundle.config_path)
        generate_all(config, repo_root=REPO_ROOT)
    return load_bundle(str(bundle.config_path))


def execute_run(config_path: Optional[str] = None, regenerate: bool = False) -> Dict[str, Any]:
    bundle = load_bundle(config_path)
    bundle = ensure_samples(bundle, regenerate)
    version = str(bundle.config["param_version"])
    seed = int(bundle.config["seed"])

    input_hashes: Dict[str, str] = {
        "samples/seed_config.json": sha256_file(bundle.config_path),
        "samples/<version>/manifest.json": sha256_file(bundle.manifest_path),
        "samples/<version>/volumes.json": sha256_file(bundle.volumes_path),
        "samples/<version>/events.json": sha256_file(bundle.events_path),
        "samples/<version>/truth.json": sha256_file(bundle.truth_path),
    }

    ledger = Ledger(version, seed, input_hashes)
    engine = PrefetchEngine(bundle, ledger)
    result = engine.run()

    credential = build_credential(version, engine.shards, ledger.data["shards"], input_hashes)
    ledger.data["credential"] = credential
    cred_check = verify_credential_independently(credential, engine.shards, bundle.local_shard_dir)
    acceptance = evaluate_acceptance(bundle, engine, result, credential, cred_check)

    # ---- 写出机器可读产物 ----
    bundle.output_dir.mkdir(parents=True, exist_ok=True)
    dump_json(
        bundle.output_dir / "mapping.json",
        {
            "param_version": version,
            "volumes": [volume.to_dict() for volume in engine.volumes.values()],
            "entries": result["mapping"],
        },
    )
    dump_json(
        bundle.output_dir / "plan.json",
        {
            "param_version": version,
            "unique_order": result["order"],
            "plan": result["plan"],
            "dependency_violations": result["dep_violations"],
            "tie_break_rule": "(卷访问延迟升序, 分片字节降序, 分片标识升序) 的 Kahn 可用集合最小键",
        },
    )
    dump_json(
        bundle.output_dir / "prefetch_report.json",
        {
            "param_version": version,
            "order": result["order"],
            "records": result["records"],
            "interrupt": result["interrupt"],
            "resume": result["resume"],
            "fallbacks": result["fallbacks"],
            "final_failures": result["final_failures"],
            "downstream_affected": result["downstream_affected"],
            "status": result["status"],
        },
    )
    if result["resume"] is not None:
        dump_json(bundle.output_dir / "resume.json", result["resume"])
    dump_json(bundle.output_dir / "fallbacks.json", result["fallbacks"])
    dump_json(
        bundle.output_dir / "final_failures.json",
        {
            "final_failures": result["final_failures"],
            "downstream_affected": result["downstream_affected"],
        },
    )
    dump_json(bundle.output_dir / "credential.json", credential)
    dump_json(bundle.output_dir / "credential_verification.json", cred_check)

    # ---- 账目落盘 + 回读一致性 ----
    ledger.data["acceptance"] = acceptance
    ledger.save(bundle.ledger_path)
    restore_check = restore_equality_check(ledger, bundle.ledger_path)
    acceptance["checks"].append(
        {
            "id": "ledger_restore_roundtrip",
            "name": "账目写盘后重新载入，逐项恢复为写入前状态",
            "ok": restore_check["ok"],
            "detail": restore_check,
        }
    )
    acceptance["passed_count"] = sum(1 for check in acceptance["checks"] if check["ok"])
    acceptance["check_count"] = len(acceptance["checks"])
    acceptance["overall_pass"] = all(check["ok"] for check in acceptance["checks"])
    ledger.data["acceptance"] = acceptance
    ledger.data["restore_check"] = restore_check
    ledger.save(bundle.ledger_path)
    write_ledger_index(bundle.ledger_dir, version, bundle.ledger_path)
    dump_json(bundle.output_dir / "acceptance.json", acceptance)
    dump_json(bundle.output_dir / "ledger_restore_check.json", restore_check)

    report_text = render_report(
        bundle, engine, result, credential, cred_check, acceptance, restore_check
    )
    (bundle.output_dir / "report.txt").write_text(report_text, encoding="utf-8")

    return {
        "bundle": bundle,
        "engine": engine,
        "result": result,
        "ledger": ledger,
        "credential": credential,
        "cred_check": cred_check,
        "acceptance": acceptance,
        "restore_check": restore_check,
        "report_text": report_text,
    }


def verify_existing(config_path: Optional[str] = None) -> Dict[str, Any]:
    """从已落盘凭证/账目独立重算并复核，不重新执行仿真。"""
    bundle = load_bundle(config_path)
    credential_path = bundle.output_dir / "credential.json"
    if not credential_path.exists():
        raise FileNotFoundError(f"缺少凭证 {credential_path}，请先执行 run")
    credential = load_json(credential_path)
    _, shards = parse_manifest(bundle.manifest_path)
    cred_check = verify_credential_independently(credential, shards, bundle.local_shard_dir)

    ledger = Ledger.load(bundle.ledger_path) if bundle.ledger_path.exists() else None
    ledger_checks: Dict[str, Any] = {"ledger_present": ledger is not None}
    if ledger is not None:
        records = ledger.all_shard_records()
        inconsistent = []
        for sid, record in records.items():
            if record.get("status") == "ready":
                attempts = record.get("attempts", [])
                verified = [
                    attempt
                    for attempt in attempts
                    if attempt.get("status") == "verified"
                    and attempt.get("digest_match")
                    and attempt.get("actual_digest") == record.get("verified_digest")
                ]
                if not verified:
                    inconsistent.append(f"{sid}: ready 但缺少匹配的校验通过记录")
            if record.get("status") == "failed" and not record.get("failure_reason"):
                inconsistent.append(f"{sid}: failed 但缺少失败原因")
        ledger_checks.update(
            {
                "shard_record_count": len(records),
                "event_log_count": len(ledger.data.get("event_log", [])),
                "fallback_count": len(ledger.data.get("fallbacks", [])),
                "final_failure_count": len(ledger.data.get("final_failures", [])),
                "credential_embedded": ledger.data.get("credential") is not None,
                "consistent": not inconsistent,
                "problems": inconsistent,
            }
        )

    acceptance_path = bundle.output_dir / "acceptance.json"
    acceptance = load_json(acceptance_path) if acceptance_path.exists() else None
    ok = bool(cred_check["ok"] and ledger_checks.get("consistent", True))
    verification = {
        "ok": ok,
        "credential_recompute": cred_check,
        "ledger_check": ledger_checks,
        "historical_acceptance_pass": acceptance.get("overall_pass") if acceptance else None,
    }
    dump_json(bundle.output_dir / "verification.json", verification)
    return verification


def ledger_show(config_path: Optional[str], version: Optional[str], shard_id: Optional[str]) -> str:
    bundle = load_bundle(config_path)
    version = version or str(bundle.config["param_version"])
    ledger_path = bundle.ledger_dir / f"{version}.json"
    if not ledger_path.exists():
        index = list_versions(bundle.ledger_dir)
        raise FileNotFoundError(f"找不到版本 {version} 的账目 {ledger_path}；已有版本: {list(index.get('versions', {}))}")
    ledger = Ledger.load(ledger_path)
    lines = [f"账目版本: {version}    文件: {ledger_path}", ""]
    records = ledger.all_shard_records()
    if shard_id:
        record = records.get(shard_id)
        if record is None:
            raise KeyError(f"账目里没有分片 {shard_id}")
        lines.append(json.dumps(record, ensure_ascii=False, indent=2))
        return "\n".join(lines)
    lines.append(f"{'分片':<12}{'状态':<14}{'就绪时刻':>10}{'失败时刻':>10}  来源卷/原因")
    for sid, record in records.items():
        ready_at = record.get("ready_at")
        failed_at = record.get("failed_at")
        source = record.get("ready_via_volume") or record.get("failure_code") or record.get("blocked_reason") or ""
        lines.append(
            f"{sid:<12}{record.get('status', '?'):<14}"
            f"{(str(ready_at) if ready_at is not None else '-'):>10}"
            f"{(str(failed_at) if failed_at is not None else '-'):>10}  {source}"
        )
    return "\n".join(lines)


def ledger_versions(config_path: Optional[str]) -> str:
    bundle = load_bundle(config_path)
    index = list_versions(bundle.ledger_dir)
    return json.dumps(index, ensure_ascii=False, indent=2)
