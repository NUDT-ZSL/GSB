from __future__ import annotations

import os
import uuid
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from .config import (
    DATA_DIR,
    DEFAULT_NDCG_K,
    FAULTS_PATH,
    METADATA_PATH,
    MODEL_PATH,
    PREFERENCES_PATH,
    RISK_RULES_PATH,
    SUGGESTIONS_PATH,
)
from .conflicts import ResolvedPair
from .domain import Fault, Suggestion
from .io_utils import read_json, sha256_file
from .metrics import evaluate_holdout_pairs, relevance_from_pairs
from .model import RewardModel, load_checkpoint
from .rerank import rerank_fault_group
from .risk import RiskEngine
from .split import load_samples
from .tokenizer import CharTokenizer


class BusinessError(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        status_code: int = 400,
        details: list[dict[str, Any]] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details or []


class CandidateInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    suggestion_id: str
    text: str
    generation_order: int | None = None


class RankRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fault_text: str
    candidates: list[CandidateInput]


class HoldoutPairInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pair_id: str
    fault_id: str
    candidate_a: str
    candidate_b: str
    preferred: Any


class EvaluateHoldoutRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pairs: list[HoldoutPairInput]
    candidates_by_fault: dict[str, list[CandidateInput]] = Field(default_factory=dict)
    k: int = DEFAULT_NDCG_K


@dataclass
class ServiceRuntime:
    model: RewardModel
    tokenizer: CharTokenizer
    model_metadata: dict[str, Any]
    risk_engine: RiskEngine
    faults: dict[str, Fault]
    suggestions: dict[str, Suggestion]
    model_path: Path
    model_sha256: str


_runtime: ServiceRuntime | None = None
_runtime_lock = Lock()


def _data_dir() -> Path:
    return Path(os.environ.get("MAINTENANCE_REWARD_DATA_DIR", str(DATA_DIR)))


def _model_path() -> Path:
    return Path(os.environ.get("MAINTENANCE_REWARD_MODEL_PATH", str(MODEL_PATH)))


def load_runtime() -> ServiceRuntime:
    global _runtime
    if _runtime is not None:
        return _runtime
    with _runtime_lock:
        if _runtime is not None:
            return _runtime
        data_dir = _data_dir()
        model_path = _model_path()
        faults_path = data_dir / FAULTS_PATH.name
        suggestions_path = data_dir / SUGGESTIONS_PATH.name
        risk_rules_path = data_dir / RISK_RULES_PATH.name
        metadata_path = data_dir / METADATA_PATH.name
        if not model_path.exists():
            raise BusinessError(
                "E_MODEL_NOT_FOUND",
                f"奖励模型不存在: {model_path}",
                status_code=503,
            )
        if not all(
            path.exists()
            for path in (faults_path, suggestions_path, risk_rules_path, metadata_path)
        ):
            raise BusinessError(
                "E_DATA_NOT_FOUND",
                f"服务数据文件不完整: {data_dir}",
                status_code=503,
            )
        model, tokenizer, metadata = load_checkpoint(model_path)
        current_hashes = {
            "faults.jsonl": sha256_file(faults_path),
            "suggestions.jsonl": sha256_file(suggestions_path),
            "risk_rules.json": sha256_file(risk_rules_path),
            "metadata.json": sha256_file(metadata_path),
        }
        checkpoint_hashes = metadata.get("data_hashes", {})
        mismatch = {
            name: {"checkpoint": checkpoint_hashes.get(name), "current": digest}
            for name, digest in current_hashes.items()
            if checkpoint_hashes.get(name) != digest
        }
        if mismatch:
            raise BusinessError(
                "E_MODEL_DATA_MISMATCH",
                "模型与当前数据文件不一致，请重新训练。",
                status_code=503,
                details=[mismatch],
            )
        faults, suggestions = load_samples(faults_path, suggestions_path)
        runtime = ServiceRuntime(
            model=model,
            tokenizer=tokenizer,
            model_metadata=metadata,
            risk_engine=RiskEngine.from_path(risk_rules_path),
            faults=faults,
            suggestions=suggestions,
            model_path=model_path,
            model_sha256=sha256_file(model_path),
        )
        _runtime = runtime
        return runtime


def reset_runtime() -> None:
    global _runtime
    with _runtime_lock:
        _runtime = None


def _error_payload(
    code: str,
    message: str,
    details: list[dict[str, Any]] | None = None,
    request_id: str | None = None,
) -> dict[str, Any]:
    return {
        "error": {
            "code": code,
            "message": message,
            "details": details or [],
        },
        "request_id": request_id or uuid.uuid4().hex,
    }


app = FastAPI(
    title="设备运维偏好奖励与风险重排服务",
    version="1.0.0",
    description="本地可复现的 Bradley-Terry 奖励模型与设备风险规则联合重排服务。",
)


@app.exception_handler(BusinessError)
async def business_error_handler(
    request: Request, exc: BusinessError
) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content=_error_payload(exc.code, exc.message, exc.details),
    )


@app.exception_handler(RequestValidationError)
async def validation_error_handler(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    errors = exc.errors()
    details = [
        {
            "field": ".".join(str(part) for part in error.get("loc", [])),
            "type": error.get("type"),
            "message": error.get("msg"),
        }
        for error in errors
    ]
    if any(error.get("type") == "missing" for error in errors):
        return JSONResponse(
            status_code=400,
            content=_error_payload(
                "E_MISSING_FIELD",
                "请求缺少必填字段。",
                details,
            ),
        )
    return JSONResponse(
        status_code=422,
        content=_error_payload(
            "E_INVALID_FIELD",
            "请求字段类型或取值非法。",
            details,
        ),
    )


def _validate_candidate_inputs(
    candidates: list[CandidateInput],
    *,
    allow_empty: bool = False,
) -> None:
    if not candidates and not allow_empty:
        raise BusinessError(
            "E_EMPTY_CANDIDATES",
            "candidates 至少需要一条候选建议。",
            status_code=400,
        )
    seen: set[str] = set()
    for index, candidate in enumerate(candidates):
        if not candidate.suggestion_id.strip():
            raise BusinessError(
                "E_MISSING_FIELD",
                f"candidates[{index}].suggestion_id 不能为空。",
                status_code=400,
                details=[{"field": f"candidates[{index}].suggestion_id"}],
            )
        if not candidate.text.strip():
            raise BusinessError(
                "E_MISSING_FIELD",
                f"candidates[{index}].text 不能为空。",
                status_code=400,
                details=[{"field": f"candidates[{index}].text"}],
            )
        if candidate.suggestion_id in seen:
            raise BusinessError(
                "E_DUPLICATE_SUGGESTION_ID",
                f"候选建议标识重复: {candidate.suggestion_id}",
                status_code=409,
                details=[{"suggestion_id": candidate.suggestion_id}],
            )
        seen.add(candidate.suggestion_id)


def _to_suggestions(
    candidates: list[CandidateInput],
    fault_id: str,
) -> list[Suggestion]:
    return [
        Suggestion(
            suggestion_id=candidate.suggestion_id,
            fault_id=fault_id,
            text=candidate.text,
            generation_order=(
                candidate.generation_order
                if candidate.generation_order is not None
                else index + 1
            ),
        )
        for index, candidate in enumerate(candidates)
    ]


@app.get("/health")
def health() -> dict[str, Any]:
    try:
        runtime = load_runtime()
        return {
            "status": "ok",
            "model_loaded": True,
            "model_sha256": runtime.model_sha256,
            "risk_rule_count": len(runtime.risk_engine.rules),
        }
    except BusinessError as exc:
        return {
            "status": "unavailable",
            "model_loaded": False,
            "error_code": exc.code,
        }


@app.get("/risk-rules")
def risk_rules() -> dict[str, Any]:
    runtime = load_runtime()
    return {
        "rule_count": len(runtime.risk_engine.rules),
        "rules": runtime.risk_engine.rules_payload(),
    }


@app.post("/rank")
def rank_candidates(payload: RankRequest) -> dict[str, Any]:
    if not payload.fault_text.strip():
        raise BusinessError(
            "E_MISSING_FIELD",
            "fault_text 不能为空。",
            status_code=400,
            details=[{"field": "fault_text"}],
        )
    _validate_candidate_inputs(payload.candidates)
    runtime = load_runtime()
    fault_id = "API-FAULT"
    fault = Fault(
        fault_id=fault_id,
        fault_text=payload.fault_text.strip(),
        device_type="API 请求",
        symptom_tags=(),
    )
    suggestions = _to_suggestions(payload.candidates, fault_id)
    result = rerank_fault_group(
        runtime.model,
        runtime.tokenizer,
        runtime.risk_engine,
        fault,
        suggestions,
    )
    for record in result["ranking"]:
        record["preference_score"] = record["reward_score"]
    return {
        "fault_text": fault.fault_text,
        "model": {
            "seed": runtime.model_metadata.get("seed"),
            "model_sha256": runtime.model_sha256,
            "model_state_sha256": runtime.model_metadata.get(
                "model_state_sha256"
            ),
            "encoder_frozen": runtime.model_metadata.get("encoder_frozen"),
            "alignment_sufficient": runtime.model_metadata.get(
                "alignment_sufficient"
            ),
            "accuracy_threshold": runtime.model_metadata.get(
                "accuracy_threshold"
            ),
        },
        "preference_scores": {
            record["suggestion_id"]: record["preference_score"]
            for record in result["ranking"]
        },
        "reward_order": result["reward_order"],
        "final_order": result["final_order"],
        "rejected_suggestion_ids": result["rejected_candidates"],
        "ranking": result["ranking"],
        "risk_rejections": [
            reason
            for record in result["ranking"]
            for reason in record["risk_reasons"]
        ],
        "consistency_validation": result["validation"],
    }


def _build_api_holdout_pairs(
    pair_inputs: list[HoldoutPairInput],
) -> list[ResolvedPair]:
    pairs: list[ResolvedPair] = []
    pair_ids: set[str] = set()
    for index, item in enumerate(pair_inputs):
        if not isinstance(item.preferred, str) or item.preferred not in {"A", "B"}:
            raise BusinessError(
                "E_INVALID_PREFERENCE_LABEL",
                f"pairs[{index}].preferred 非法: {item.preferred!r}，仅允许 'A' 或 'B'。",
                status_code=422,
                details=[{"field": f"pairs[{index}].preferred", "allowed": ["A", "B"]}],
            )
        if not item.pair_id.strip():
            raise BusinessError(
                "E_MISSING_FIELD",
                f"pairs[{index}].pair_id 不能为空。",
                status_code=400,
            )
        if item.pair_id in pair_ids:
            raise BusinessError(
                "E_DUPLICATE_PAIR_ID",
                f"偏好对标识重复: {item.pair_id}",
                status_code=409,
            )
        if not item.candidate_a.strip() or not item.candidate_b.strip():
            raise BusinessError(
                "E_MISSING_FIELD",
                f"pairs[{index}] 的候选标识不能为空。",
                status_code=400,
            )
        if item.candidate_a == item.candidate_b:
            raise BusinessError(
                "E_INVALID_PAIR",
                f"pairs[{index}] 的两条候选标识不能相同。",
                status_code=422,
            )
        pair_ids.add(item.pair_id)
        preferred_candidate = (
            item.candidate_a if item.preferred == "A" else item.candidate_b
        )
        rejected_candidate = (
            item.candidate_b if item.preferred == "A" else item.candidate_a
        )
        pairs.append(
            ResolvedPair(
                pair_id=item.pair_id,
                fault_id=item.fault_id,
                candidate_a=item.candidate_a,
                candidate_b=item.candidate_b,
                preferred=item.preferred,
                preferred_candidate=preferred_candidate,
                rejected_candidate=rejected_candidate,
                annotation_count=1,
                had_conflict=False,
                weighted_support={item.candidate_a: 1.0, item.candidate_b: 1.0},
                resolution="api_submission",
                source_annotation_ids=(),
            )
        )
    return pairs


@app.post("/evaluate-holdout")
def evaluate_holdout(payload: EvaluateHoldoutRequest) -> dict[str, Any]:
    if not payload.pairs:
        raise BusinessError(
            "E_EMPTY_PAIRS",
            "pairs 至少需要一个留出偏好对。",
            status_code=400,
        )
    if payload.k <= 0:
        raise BusinessError(
            "E_INVALID_K",
            "k 必须是正整数。",
            status_code=422,
        )
    pairs = _build_api_holdout_pairs(payload.pairs)
    runtime = load_runtime()
    fault_ids = {pair.fault_id for pair in pairs}
    missing_faults = sorted(fault_ids - set(runtime.faults))
    if missing_faults:
        raise BusinessError(
            "E_UNKNOWN_FAULT",
            f"留出偏好对引用了未知故障现象: {missing_faults}",
            status_code=404,
            details=[{"fault_ids": missing_faults}],
        )

    custom_suggestions: dict[str, Suggestion] = {}
    for fault_id, candidate_inputs in payload.candidates_by_fault.items():
        if fault_id not in runtime.faults:
            raise BusinessError(
                "E_UNKNOWN_FAULT",
                f"candidates_by_fault 引用了未知故障现象: {fault_id}",
                status_code=404,
            )
        _validate_candidate_inputs(candidate_inputs)
        for suggestion in _to_suggestions(candidate_inputs, fault_id):
            custom_suggestions[suggestion.suggestion_id] = suggestion
    all_suggestions = {**runtime.suggestions, **custom_suggestions}
    for pair in pairs:
        for suggestion_id in (pair.preferred_candidate, pair.rejected_candidate):
            suggestion = all_suggestions.get(suggestion_id)
            if suggestion is None:
                raise BusinessError(
                    "E_UNKNOWN_CANDIDATE",
                    f"偏好对 {pair.pair_id} 引用了未知候选: {suggestion_id}",
                    status_code=404,
                )
            if suggestion.fault_id != pair.fault_id:
                raise BusinessError(
                    "E_CANDIDATE_FAULT_MISMATCH",
                    f"候选 {suggestion_id} 不属于故障现象 {pair.fault_id}",
                    status_code=422,
                )

    metrics = evaluate_holdout_pairs(
        runtime.model,
        runtime.tokenizer,
        pairs,
        runtime.faults,
        all_suggestions,
        k=payload.k,
    )
    pair_relevance = relevance_from_pairs(pairs)
    ndcg_relevance = []
    pair_derived_relevance = []
    for fault_id in sorted(fault_ids):
        candidates = [
            suggestion
            for suggestion in all_suggestions.values()
            if suggestion.fault_id == fault_id
        ]
        if not candidates:
            continue
        ndcg_relevance.append(
            {
                "fault_id": fault_id,
                "relevance": {
                    suggestion.suggestion_id: suggestion.reference_relevance
                    for suggestion in candidates
                },
            }
        )
        pair_derived_relevance.append(
            {
                "fault_id": fault_id,
                "relevance": {
                    suggestion.suggestion_id: pair_relevance.get(
                        suggestion.suggestion_id, 0.0
                    )
                    for suggestion in candidates
                },
            }
        )
    return {
        "pair_count": metrics["pair_count"],
        "pairwise_accuracy": metrics["pairwise_accuracy"],
        "wins": metrics["wins"],
        "ties": metrics["ties"],
        "losses": metrics["losses"],
        "mean_margin": metrics["mean_margin"],
        "ndcg": metrics["ndcg"],
        "pair_details": metrics["details"],
        "ndcg_relevance_source": (
            "suggestions.reference_relevance（仅离线评估标签，不参与模型输入）"
        ),
        "ndcg_relevance": ndcg_relevance,
        "pair_derived_relevance": pair_derived_relevance,
        "model": {
            "seed": runtime.model_metadata.get("seed"),
            "model_sha256": runtime.model_sha256,
            "alignment_sufficient": runtime.model_metadata.get(
                "alignment_sufficient"
            ),
        },
    }


def main() -> None:
    import uvicorn

    uvicorn.run(
        "maintenance_reward.service:app",
        host="127.0.0.1",
        port=int(os.environ.get("MAINTENANCE_REWARD_PORT", "8000")),
    )


if __name__ == "__main__":
    main()
