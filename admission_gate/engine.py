from __future__ import annotations

from pathlib import Path
from typing import Any

from .compatibility import (
    build_compatibility_matrix,
    operation_shape_key,
)
from .contract_test import run_contract_tests
from .errors import ErrorCollector, PolicyError
from .evidence import EvidenceStore, SCHEMA_VERSION
from .examples import examples_digest, load_external_examples
from .normalize import ContractParser, validate_model
from .policy import CompatibilityPolicy
from .samples import generate_request_examples
from .stub import ProviderStub
from .util import (
    relative_path,
    sha256_json,
)


def execute_gate(
    contract_dir: Path,
    policy_path: Path,
    ci_commit: str,
    evidence_dir: Path,
    *,
    provider_path: Path | None = None,
    mappings_path: Path | None = None,
    stub_base_url: str | None = None,
) -> dict[str, Any]:
    contract_dir = contract_dir.resolve()
    policy_path = policy_path.resolve()
    evidence_store = EvidenceStore(evidence_dir)
    try:
        policy = CompatibilityPolicy.load(policy_path)
        policy.source = relative_path(policy_path, contract_dir.parent)
    except PolicyError as exc:
        evidence = _error_evidence(
            ci_commit,
            "POLICY_ERROR",
            str(exc),
            errors=[
                {
                    "code": "POLICY_ERROR",
                    "file": relative_path(policy_path, contract_dir.parent),
                    "message": str(exc),
                    "pointer": exc.pointer,
                }
            ],
        )
        paths = evidence_store.write(ci_commit, evidence)
        return _return_result(evidence, paths, 3)
    except Exception as exc:
        evidence = _error_evidence(
            ci_commit,
            "POLICY_LOAD_ERROR",
            f"cannot load policy: {exc}",
            errors=[
                {
                    "code": "POLICY_LOAD_ERROR",
                    "file": relative_path(policy_path, contract_dir.parent),
                    "message": str(exc),
                    "pointer": "",
                }
            ],
        )
        paths = evidence_store.write(ci_commit, evidence)
        return _return_result(evidence, paths, 3)

    parser = ContractParser(
        contract_dir,
        policy,
        provider_path=provider_path,
        mappings_path=mappings_path,
    )
    try:
        model = parser.parse()
        validation_errors = ErrorCollector(contract_dir)
        validate_model(model, contract_dir, policy, validation_errors)
    except Exception as exc:
        evidence = _error_evidence(
            ci_commit,
            "CONTRACT_PARSE_ERROR",
            f"contract parsing failed: {type(exc).__name__}: {exc}",
            policy=policy,
            errors=[
                {
                    "code": "CONTRACT_PARSE_ERROR",
                    "file": ".",
                    "message": f"{type(exc).__name__}: {exc}",
                    "pointer": "",
                }
            ],
        )
        paths = evidence_store.write(ci_commit, evidence)
        return _return_result(evidence, paths, 3)

    errors = _merge_errors(
        model.get("errors", []),
        validation_errors.to_list(),
    )
    if errors:
        evidence = _error_evidence(
            ci_commit,
            "CONTRACT_PARSE_ERROR",
            "contract structure validation failed; gate adjudication was terminated",
            policy=policy,
            contracts=_contract_summary(model),
            errors=errors,
        )
        paths = evidence_store.write(ci_commit, evidence)
        return _return_result(evidence, paths, 3)

    provider = model["provider"]
    consumers = model["consumers"]
    matrix = build_compatibility_matrix(provider, consumers, policy)

    external_examples = load_external_examples(contract_dir)
    samples_by_consumer: dict[str, list[dict[str, Any]]] = {}
    for consumer in consumers:
        samples_by_consumer[consumer["id"]] = generate_request_examples(
            consumer,
            external_examples.get(consumer["id"], []),
        )

    stub: ProviderStub | None = None
    base_url = stub_base_url
    try:
        if base_url is None:
            stub = ProviderStub(provider)
            base_url = stub.start()
        contract_tests = run_contract_tests(
            consumers,
            samples_by_consumer,
            base_url,
        )
    except Exception as exc:
        contract_tests = {
            "error": f"{type(exc).__name__}: {exc}",
            "failed": 1,
            "passed": 0,
            "results": [],
            "total": 1,
        }
    finally:
        if stub is not None:
            stub.stop()

    affected_items = _build_affected_items(
        matrix,
        contract_tests,
        consumers,
        provider,
        policy,
    )
    affected_consumers = _summarize_affected_consumers(
        consumers,
        affected_items,
    )
    gate = _build_gate(affected_items, contract_tests)
    evidence = {
        "affected_consumers": affected_consumers,
        "affected_items": affected_items,
        "ci_commit": ci_commit,
        "compatibility_matrix": matrix,
        "contract_tests": contract_tests,
        "contracts": _contract_summary(model),
        "gate": gate,
        "inputs": {
            "contract_digest": model.get("contract_digest", ""),
            "examples_digest": examples_digest(external_examples),
            "input_digest": sha256_json(
                {
                    "ci_commit": ci_commit,
                    "contract_digest": model.get("contract_digest", ""),
                    "examples_digest": examples_digest(external_examples),
                    "policy_digest": policy.digest,
                }
            ),
            "policy_digest": policy.digest,
        },
        "parse": {
            "errors": [],
            "ok": True,
        },
        "policy": policy.to_summary(),
        "schema_version": SCHEMA_VERSION,
    }
    paths = evidence_store.write(ci_commit, evidence)
    return _return_result(evidence, paths, 1 if gate["conclusion"] == "blocked" else 0)


def _contract_summary(model: dict[str, Any]) -> dict[str, Any]:
    provider = model.get("provider")
    provider_summary = None
    if isinstance(provider, dict):
        provider_summary = {
            "operation_count": len(provider.get("operations", [])),
            "operations": [
                {
                    "field_count": len(operation.get("fields", [])),
                    "key": operation["key"],
                    "method": operation["method"],
                    "path": operation["path"],
                    "request_field_count": sum(
                        1
                        for field in operation.get("fields", [])
                        if field["location"].startswith("request.")
                    ),
                    "response_field_count": sum(
                        1
                        for field in operation.get("fields", [])
                        if field["location"].startswith("response.")
                    ),
                    "source": operation.get("source", {}),
                }
                for operation in provider.get("operations", [])
            ],
            "source": provider.get("source"),
            "title": provider.get("title"),
            "version": provider.get("version"),
        }
    consumer_summaries = []
    for consumer in model.get("consumers", []):
        consumer_summaries.append(
            {
                "id": consumer["id"],
                "operations": [
                    {
                        "field_count": len(operation.get("fields", [])),
                        "key": operation["key"],
                        "method": operation["method"],
                        "path": operation["path"],
                        "request_field_count": sum(
                            1
                            for field in operation.get("fields", [])
                            if field["location"].startswith("request.")
                        ),
                        "response_field_count": sum(
                            1
                            for field in operation.get("fields", [])
                            if field["location"].startswith("response.")
                        ),
                        "source": operation.get("source", {}),
                    }
                    for operation in consumer.get("operations", [])
                ],
                "source": consumer.get("source"),
                "tier": consumer.get("tier"),
                "version": consumer.get("version"),
            }
        )
    return {
        "consumer_count": len(consumer_summaries),
        "consumers": consumer_summaries,
        "contract_dir": ".",
        "contract_digest": model.get("contract_digest", ""),
        "mappings": model.get("mappings", {}),
        "mappings_file": model.get("mappings_file"),
        "provider": provider_summary,
    }


def _build_affected_items(
    matrix: list[dict[str, Any]],
    contract_tests: dict[str, Any],
    consumers: list[dict[str, Any]],
    provider: dict[str, Any],
    policy: CompatibilityPolicy,
) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in matrix:
        if policy.severity(row["compatibility_level"]) <= 0:
            continue
        item = _matrix_item(row)
        if item["id"] in seen:
            continue
        seen.add(item["id"])
        items.append(item)

    consumer_tiers = {
        consumer["id"]: consumer.get("tier", "standard") for consumer in consumers
    }
    provider_operations = {
        operation["key"] for operation in provider.get("operations", [])
    }
    provider_operation_shapes = {
        operation_shape_key(operation["method"], operation["path"])
        for operation in provider.get("operations", [])
    }
    test_failures: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    for result in contract_tests.get("results", []):
        if result.get("passed"):
            continue
        for failure in result.get("failures", []):
            key = (
                str(result["consumer"]),
                str(result["operation"]),
                str(failure.get("field_path", "")),
            )
            test_failures.setdefault(key, []).append(
                {
                    "message": failure.get("message", ""),
                    "phase": failure.get("phase", ""),
                    "sample_id": result["sample_id"],
                }
            )

    for (consumer_id, operation, field_path), failures in sorted(test_failures.items()):
        matching = _matching_affected_item(
            items,
            consumer_id,
            operation,
            field_path,
        )
        if matching is not None:
            matching.setdefault("contract_test_failures", []).extend(failures)
            matching["contract_test_failed"] = True
        if matching is not None and matching.get("decision") == "block":
            continue
        level = policy.level_for_issue("contract_test_failure", "response")
        decision = policy.decide(
            consumer_tiers.get(consumer_id, "standard"),
            level,
            operation=operation,
            field_path=field_path,
        )
        operation_method, _, operation_path = operation.partition(" ")
        cause = (
            "provider_change_direct"
            if operation in provider_operations
            or operation_shape_key(operation_method, operation_path)
            in provider_operation_shapes
            else "consumer_expectation_mismatch"
        )
        item_id = _make_id(
            consumer_id,
            operation,
            "contract-test",
            field_path,
            level,
            decision.reason_code,
        )
        if item_id in seen:
            continue
        seen.add(item_id)
        item = {
            "cause": cause,
            "compatibility_level": level,
            "consumer": consumer_id,
            "consumer_tier": consumer_tiers.get(consumer_id, "standard"),
            "contract_test_failed": True,
            "contract_test_failures": failures,
            "decision": decision.decision,
            "default_applied": decision.default_applied,
            "field_path": field_path,
            "id": item_id,
            "issues": [
                {
                    "level": level,
                    "message": "consumer contract sample failed against the provider stub",
                    "type": "contract_test_failure",
                }
            ],
            "location": "contract-test",
            "operation": operation,
            "raw_consumer_path": field_path,
            "raw_provider_path": "",
            "reason_code": decision.reason_code,
            "selected_issue": "contract_test_failure",
        }
        items.append(item)
    for item in items:
        item.setdefault("contract_test_failures", [])
        item.setdefault("contract_test_failed", False)
    items.sort(
        key=lambda item: (
            item["consumer"],
            item["operation"],
            item["location"],
            item["field_path"],
            item["id"],
        )
    )
    return items


def _matrix_item(row: dict[str, Any]) -> dict[str, Any]:
    decision = row["decision"]
    return {
        "cause": row.get("cause", ""),
        "compatibility_level": row["compatibility_level"],
        "consumer": row["consumer"],
        "consumer_source": row.get("consumer_source", {}),
        "consumer_tier": row.get("consumer_tier", "standard"),
        "contract_test_failed": False,
        "contract_test_failures": [],
        "decision": decision.get("decision", "block"),
        "default_applied": bool(decision.get("default_applied", False)),
        "field_path": row["field_path"],
        "id": _make_id(
            row["consumer"],
            row["operation"],
            row["location"],
            row["field_path"],
            row["compatibility_level"],
            decision.get("reason_code", ""),
        ),
        "issues": row.get("issues", []),
        "location": row["location"],
        "operation": row["operation"],
        "provider_source": row.get("provider_source", {}),
        "raw_consumer_path": row.get("raw_consumer_path", ""),
        "raw_provider_path": row.get("raw_provider_path", ""),
        "reason_code": decision.get("reason_code", ""),
        "selected_issue": row.get("selected_issue"),
    }


def _matching_affected_item(
    items: list[dict[str, Any]],
    consumer: str,
    operation: str,
    field_path: str,
) -> dict[str, Any] | None:
    for item in items:
        if (
            item["consumer"] == consumer
            and item["operation"] == operation
            and field_path
            and field_path
            in {
                item.get("field_path"),
                item.get("raw_consumer_path"),
                item.get("raw_provider_path"),
            }
        ):
            return item
    return None


def _summarize_affected_consumers(
    consumers: list[dict[str, Any]],
    items: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    result = []
    by_consumer: dict[str, list[dict[str, Any]]] = {}
    for item in items:
        by_consumer.setdefault(item["consumer"], []).append(item)
    for consumer in consumers:
        consumer_items = by_consumer.get(consumer["id"], [])
        if not consumer_items:
            continue
        decisions = {item["decision"] for item in consumer_items}
        result.append(
            {
                "blocked": "block" in decisions,
                "consumer": consumer["id"],
                "exempted": "exempt" in decisions,
                "field_paths": sorted(
                    {item["field_path"] for item in consumer_items if item["field_path"]}
                ),
                "item_count": len(consumer_items),
                "items": [item["id"] for item in consumer_items],
                "operations": sorted(
                    {item["operation"] for item in consumer_items}
                ),
                "status": (
                    "blocked"
                    if "block" in decisions
                    else "warned"
                    if "warn" in decisions
                    else "exempted"
                ),
                "tier": consumer.get("tier", "standard"),
                "warned": "warn" in decisions,
            }
        )
    result.sort(key=lambda item: item["consumer"])
    return result


def _build_gate(
    items: list[dict[str, Any]],
    contract_tests: dict[str, Any],
) -> dict[str, Any]:
    blocked = [item for item in items if item["decision"] == "block"]
    warnings = [item for item in items if item["decision"] == "warn"]
    exemptions = [item for item in items if item["decision"] == "exempt"]
    defaulted = [item for item in items if item.get("default_applied")]
    conclusion = "blocked" if blocked else "passed"
    outcome = (
        "blocked"
        if blocked
        else "passed_with_warnings"
        if warnings
        else "passed"
    )
    if contract_tests.get("error"):
        conclusion = "blocked"
        outcome = "blocked"
    default_reasons = sorted(
        {item.get("reason_code", "") for item in defaulted if item.get("reason_code")}
    )
    if contract_tests.get("error"):
        message = (
            "provider stub contract execution failed: "
            f"{contract_tests.get('error', 'unknown execution error')}"
        )
    elif conclusion == "blocked":
        message = "release blocked by one or more compatibility findings"
    elif warnings:
        message = "all affected findings were waived or warned without blocking"
    else:
        message = "no blocking compatibility finding"
    if default_reasons:
        message += (
            "; default blocking policy applied to unmatched tier/level "
            f"combinations: {', '.join(default_reasons)}"
        )
    return {
        "blocked_count": len(blocked),
        "conclusion": conclusion,
        "default_reasons": default_reasons,
        "exempted_count": len(exemptions),
        "exemptions": [
            {
                "consumer": item["consumer"],
                "field_path": item["field_path"],
                "operation": item["operation"],
                "reason_code": item["reason_code"],
            }
            for item in sorted(
                exemptions,
                key=lambda entry: (
                    entry["consumer"],
                    entry["operation"],
                    entry["field_path"],
                ),
            )
        ],
        "message": message,
        "outcome": outcome,
        "release_allowed": conclusion == "passed",
        "warned_count": len(warnings),
    }


def _error_evidence(
    ci_commit: str,
    reason_code: str,
    message: str,
    *,
    policy: CompatibilityPolicy | None = None,
    contracts: dict[str, Any] | None = None,
    errors: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "affected_consumers": [],
        "affected_items": [],
        "ci_commit": ci_commit,
        "compatibility_matrix": [],
        "contract_tests": {
            "executed": False,
            "failed": 0,
            "passed": 0,
            "results": [],
            "total": 0,
        },
        "contracts": contracts or {},
        "gate": {
            "adjudication_terminated": True,
            "blocked_count": 0,
            "conclusion": "error",
            "default_reasons": [],
            "exempted_count": 0,
            "exemptions": [],
            "message": message,
            "outcome": "error",
            "reason_code": reason_code,
            "release_allowed": False,
            "warned_count": 0,
        },
        "parse": {
            "errors": errors or [],
            "ok": False,
        },
        "policy": policy.to_summary() if policy is not None else {},
        "schema_version": SCHEMA_VERSION,
    }


def _return_result(
    evidence: dict[str, Any],
    paths: dict[str, Any],
    exit_code: int,
) -> dict[str, Any]:
    return {
        "evidence": evidence,
        "evidence_paths": paths,
        "exit_code": exit_code,
    }


def _merge_errors(
    first: list[dict[str, Any]],
    second: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    unique: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    for error in first + second:
        key = (
            str(error.get("file", "")),
            str(error.get("pointer", "")),
            str(error.get("code", "")),
            str(error.get("message", "")),
        )
        unique[key] = {
            "code": key[2],
            "file": key[0],
            "message": key[3],
            "pointer": key[1],
        }
    return [unique[key] for key in sorted(unique)]


def _make_id(*parts: Any) -> str:
    return sha256_json([str(part) for part in parts])[:24]


