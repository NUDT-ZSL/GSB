from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware

from app import ENGINE_VERSION
from app.config import DB_PATH
from app.db import Database
from app.engine import ArchiveReviewEngine
from app.sample_loader import SampleLoader
from app.schemas import ReviewRequest, RulingsRequest
from app.service import ReviewService


database = Database(DB_PATH)
engine = ArchiveReviewEngine()
service = ReviewService(database, engine)
samples = SampleLoader()


@asynccontextmanager
async def lifespan(_: FastAPI):
    database.init()
    yield


app = FastAPI(
    title="公共档案馆开放审核服务",
    version="1.0.0",
    description=(
        "离线规则式中文句法、主题边界、敏感论元识别与版本化开放审核服务。"
        "所有结构、证据、复核裁定均持久化到本地 SQLite。"
    ),
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


def _get_version(case_id: str, version_no: str | int | None = None) -> dict[str, Any]:
    state = database.get_version(case_id, version_no)
    if state is None:
        raise HTTPException(status_code=404, detail="case or version not found")
    return state


def _version_input(version_no: str | int | None) -> int | str:
    return version_no or "current"


@app.get("/health")
def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "service": "archive-openness-review",
        "engine_version": ENGINE_VERSION,
        "database": str(DB_PATH),
        "offline": True,
    }


@app.get("/api")
def api_index() -> dict[str, Any]:
    return {
        "service": "公共档案馆开放审核服务",
        "version": "1.0.0",
        "docs": "/docs",
        "offline": True,
        "endpoints": {
            "submit_review": "POST /api/reviews",
            "review_sample": "POST /api/samples/{sample_id}/review",
            "list_versions": "GET /api/cases/{case_id}/versions",
            "view_version": "GET /api/cases/{case_id}/versions/{version_no}",
            "chapters": "GET /api/cases/{case_id}/versions/{version_no}/chapters",
            "boundaries": "GET /api/cases/{case_id}/versions/{version_no}/boundaries",
            "sensitive_items": "GET /api/cases/{case_id}/versions/{version_no}/sensitive-items",
            "review_queue": "GET /api/cases/{case_id}/versions/{version_no}/review-queue",
            "open_opinions": "GET /api/cases/{case_id}/versions/{version_no}/opinions",
            "submit_rulings": "POST /api/cases/{case_id}/versions/{version_no}/rulings",
            "rerun": "POST /api/cases/{case_id}/versions/{version_no}/rerun",
            "trace": "GET /api/cases/{case_id}/versions/{version_no}/trace",
            "evaluation": "GET /api/cases/{case_id}/versions/{version_no}/evaluation",
        },
    }


@app.post("/api/reviews")
def submit_review(request: ReviewRequest) -> dict[str, Any]:
    payload = request.model_dump(exclude_none=True)
    annotation = payload.pop("annotation", None)
    return service.review(payload, annotation)


@app.post("/api/review", include_in_schema=False)
@app.post("/api/analyze", include_in_schema=False)
def submit_review_alias(request: ReviewRequest) -> dict[str, Any]:
    return submit_review(request)


@app.post("/api/cases/{case_id}/review")
def submit_case_review(case_id: str, request: ReviewRequest) -> dict[str, Any]:
    if request.case_id != case_id:
        raise HTTPException(
            status_code=400,
            detail="path case_id and request case_id do not match",
        )
    payload = request.model_dump(exclude_none=True)
    annotation = payload.pop("annotation", None)
    return service.review(payload, annotation)


@app.get("/api/cases")
def list_cases() -> dict[str, Any]:
    return {"cases": database.list_cases()}


@app.get("/api/cases/{case_id}")
def get_case(case_id: str) -> dict[str, Any]:
    case = database.get_case(case_id)
    if case is None:
        raise HTTPException(status_code=404, detail="case not found")
    return {
        "case": case,
        "versions": database.list_versions(case_id),
    }


@app.get("/api/cases/{case_id}/versions")
def list_versions(case_id: str) -> dict[str, Any]:
    case = database.get_case(case_id)
    if case is None:
        raise HTTPException(status_code=404, detail="case not found")
    return {
        "case_id": case_id,
        "current_version_no": case["current_version_no"],
        "versions": database.list_versions(case_id),
    }


@app.get("/api/cases/{case_id}/versions/{version_no}")
def get_version(case_id: str, version_no: str) -> dict[str, Any]:
    return _get_version(case_id, version_no)


@app.get("/api/cases/{case_id}/versions/{version_no}/chapters")
def get_chapters(case_id: str, version_no: str) -> dict[str, Any]:
    state = _get_version(case_id, version_no)
    return {
        "case_id": case_id,
        "version_no": state["version_no"],
        "is_current": database.get_case(case_id)["current_version_no"]
        == state["version_no"],
        "chapters": state["chapters"],
        "open_opinions": state["open_opinions"],
        "confirmed_boundary_list": state.get("chapter_boundary_list", []),
        "paragraph_topic_differences": state.get(
            "paragraph_topic_differences", []
        ),
    }


@app.get("/api/cases/{case_id}/versions/{version_no}/chapters/{chapter_id}")
def get_chapter(case_id: str, version_no: str, chapter_id: str) -> dict[str, Any]:
    state = _get_version(case_id, version_no)
    chapter = next(
        (item for item in state["chapters"] if item["chapter_id"] == chapter_id),
        None,
    )
    if chapter is None:
        raise HTTPException(status_code=404, detail="chapter not found")
    opinion = next(
        (
            item
            for item in state["open_opinions"]
            if item["chapter_id"] == chapter_id
        ),
        None,
    )
    return {
        "case_id": case_id,
        "version_no": state["version_no"],
        "chapter": chapter,
        "opinion": opinion,
        "sensitive_items": [
            item
            for item in state["sensitive_items"]
            if item.get("chapter_id") == chapter_id
        ],
        "boundaries": [
            item
            for item in state["boundaries"]
            if item["after_paragraph_index"]
            in {
                chapter["start_paragraph_index"] - 1,
                chapter["end_paragraph_index"],
            }
        ],
    }


@app.get("/api/cases/{case_id}/versions/{version_no}/boundaries")
def get_boundaries(
    case_id: str,
    version_no: str,
    status: str | None = Query(default=None, pattern="^(confirmed|rejected|needs_review)$"),
) -> dict[str, Any]:
    state = _get_version(case_id, version_no)
    items = state["boundaries"]
    if status:
        items = [item for item in items if item["status"] == status]
    return {
        "case_id": case_id,
        "version_no": state["version_no"],
        "confirmed_boundaries": [
            item["after_paragraph_index"]
            for item in state["boundaries"]
            if item["status"] == "confirmed"
        ],
        "confirmed_boundary_list": state.get("chapter_boundary_list", []),
        "items": items,
    }


@app.get("/api/cases/{case_id}/versions/{version_no}/sensitive-items")
def get_sensitive_items(
    case_id: str,
    version_no: str,
    status: str | None = Query(default=None),
    confirmed_only: bool = Query(default=False),
    chapter_id: str | None = Query(default=None),
) -> dict[str, Any]:
    state = _get_version(case_id, version_no)
    items = state["sensitive_items"]
    if status:
        requested = {value.strip() for value in status.split(",") if value.strip()}
        items = [item for item in items if item["status"] in requested]
    if confirmed_only:
        items = [item for item in items if item["is_sensitive"] is True]
    if chapter_id:
        items = [item for item in items if item.get("chapter_id") == chapter_id]
    return {
        "case_id": case_id,
        "version_no": state["version_no"],
        "count": len(items),
        "confirmed_count": sum(
            1 for item in items if item["is_sensitive"] is True
        ),
        "items": items,
    }


@app.get("/api/cases/{case_id}/versions/{version_no}/review-queue")
def get_review_queue(
    case_id: str,
    version_no: str,
    pending_only: bool = Query(default=False),
) -> dict[str, Any]:
    state = _get_version(case_id, version_no)
    items = state["review_queue"]
    if pending_only:
        items = [item for item in items if item["status"] == "pending"]
    return {
        "case_id": case_id,
        "version_no": state["version_no"],
        "pending_count": sum(
            1 for item in state["review_queue"] if item["status"] == "pending"
        ),
        "items": items,
    }


@app.get("/api/cases/{case_id}/versions/{version_no}/opinions")
def get_opinions(case_id: str, version_no: str) -> dict[str, Any]:
    state = _get_version(case_id, version_no)
    return {
        "case_id": case_id,
        "version_no": state["version_no"],
        "kind": state["kind"],
        "status": state["status"],
        "opinions": state["open_opinions"],
    }


@app.get("/api/cases/{case_id}/versions/{version_no}/sentences")
def get_sentences(
    case_id: str,
    version_no: str,
    paragraph_id: str | None = Query(default=None),
    sentence_id: str | None = Query(default=None),
) -> dict[str, Any]:
    state = _get_version(case_id, version_no)
    items = state["sentences"]
    if paragraph_id:
        items = [item for item in items if item["paragraph_id"] == paragraph_id]
    if sentence_id:
        items = [item for item in items if item["sentence_id"] == sentence_id]
    return {
        "case_id": case_id,
        "version_no": state["version_no"],
        "count": len(items),
        "items": items,
    }


@app.get("/api/cases/{case_id}/versions/{version_no}/paragraphs")
def get_paragraphs(
    case_id: str,
    version_no: str,
    paragraph_id: str | None = Query(default=None),
) -> dict[str, Any]:
    state = _get_version(case_id, version_no)
    items = state["paragraphs"]
    if paragraph_id:
        items = [item for item in items if item["paragraph_id"] == paragraph_id]
    return {
        "case_id": case_id,
        "version_no": state["version_no"],
        "count": len(items),
        "items": items,
    }


@app.get("/api/cases/{case_id}/versions/{version_no}/paragraphs/{paragraph_id}")
def get_paragraph(
    case_id: str, version_no: str, paragraph_id: str
) -> dict[str, Any]:
    state = _get_version(case_id, version_no)
    paragraph = next(
        (
            item
            for item in state["paragraphs"]
            if item["paragraph_id"] == paragraph_id
        ),
        None,
    )
    if paragraph is None:
        raise HTTPException(status_code=404, detail="paragraph not found")
    return {
        "case_id": case_id,
        "version_no": state["version_no"],
        "paragraph": paragraph,
    }


@app.post("/api/cases/{case_id}/versions/{version_no}/rulings")
def submit_rulings(
    case_id: str, version_no: str, request: RulingsRequest
) -> dict[str, Any]:
    state = service.rule(
        case_id, _get_version(case_id, version_no)["version_no"], request.model_dump()
    )
    if state is None:
        raise HTTPException(status_code=404, detail="case or version not found")
    return state


@app.post("/api/cases/{case_id}/versions/{version_no}/recompute")
def recompute(case_id: str, version_no: str, request: RulingsRequest) -> dict[str, Any]:
    return submit_rulings(case_id, version_no, request)


@app.post("/api/cases/{case_id}/versions/{version_no}/rerun")
def rerun(case_id: str, version_no: str) -> dict[str, Any]:
    state = service.rerun(case_id, _get_version(case_id, version_no)["version_no"])
    if state is None:
        raise HTTPException(status_code=404, detail="case or version not found")
    return state


@app.get("/api/cases/{case_id}/versions/{version_no}/evaluation")
def evaluation(case_id: str, version_no: str) -> dict[str, Any]:
    state = _get_version(case_id, version_no)
    return {
        "case_id": case_id,
        "version_no": state["version_no"],
        "has_annotation": state["metrics"].get("has_annotation", False),
        "metrics": state["metrics"],
    }


@app.get("/api/cases/{case_id}/versions/{version_no}/metrics")
def metrics(case_id: str, version_no: str) -> dict[str, Any]:
    state = _get_version(case_id, version_no)
    return {
        "case_id": case_id,
        "version_no": state["version_no"],
        "summary": state["summary"],
        "metrics": state["metrics"],
    }


@app.get("/api/cases/{case_id}/versions/{version_no}/rulings")
def version_rulings(case_id: str, version_no: str) -> dict[str, Any]:
    state = _get_version(case_id, version_no)
    return {
        "case_id": case_id,
        "version_no": state["version_no"],
        "rulings": database.list_rulings(case_id, state["version_no"]),
        "ruling_history": state.get("ruling_history", []),
    }


@app.get("/api/cases/{case_id}/rulings")
def case_rulings(case_id: str) -> dict[str, Any]:
    if database.get_case(case_id) is None:
        raise HTTPException(status_code=404, detail="case not found")
    return {
        "case_id": case_id,
        "rulings": database.list_rulings(case_id),
    }


@app.get("/api/cases/{case_id}/versions/{version_no}/trace")
def trace(
    case_id: str,
    version_no: str,
    paragraph_id: str | None = Query(default=None),
    sentence_id: str | None = Query(default=None),
) -> dict[str, Any]:
    if not paragraph_id and not sentence_id:
        raise HTTPException(
            status_code=400,
            detail="paragraph_id or sentence_id is required",
        )
    state = _get_version(case_id, version_no)
    selected_sentences = []
    selected_paragraph_ids: set[str] = set()
    for sentence in state["sentences"]:
        if paragraph_id and sentence["paragraph_id"] == paragraph_id:
            selected_sentences.append(sentence)
            selected_paragraph_ids.add(sentence["paragraph_id"])
        elif sentence_id and sentence["sentence_id"] == sentence_id:
            selected_sentences.append(sentence)
            selected_paragraph_ids.add(sentence["paragraph_id"])
    if not selected_sentences:
        raise HTTPException(status_code=404, detail="paragraph or sentence not found")
    selected_paragraphs = [
        paragraph
        for paragraph in state["paragraphs"]
        if paragraph["paragraph_id"] in selected_paragraph_ids
    ]
    indexes = {paragraph["paragraph_index"] for paragraph in selected_paragraphs}
    related_boundaries = [
        boundary
        for boundary in state["boundaries"]
        if boundary["after_paragraph_index"] in indexes
        or boundary["before_paragraph_index"] in indexes
    ]
    related_chapters = [
        chapter
        for chapter in state["chapters"]
        if selected_paragraph_ids
        & {
            paragraph["paragraph_id"]
            for paragraph in state["paragraphs"][
                chapter["start_paragraph_index"]: chapter["end_paragraph_index"] + 1
            ]
        }
    ]
    selected_sentence_ids = {sentence["sentence_id"] for sentence in selected_sentences}
    related_sensitive = [
        item
        for item in state["sensitive_items"]
        if item["sentence_id"] in selected_sentence_ids
    ]
    related_reviews = [
        item
        for item in state["review_queue"]
        if item.get("location", {}).get("sentence_id") in selected_sentence_ids
        or item.get("location", {}).get("paragraph_id") in selected_paragraph_ids
        or item.get("location", {}).get("after_paragraph_id") in selected_paragraph_ids
        or item.get("location", {}).get("before_paragraph_id") in selected_paragraph_ids
    ]
    related_rulings = [
        item
        for item in database.list_rulings(case_id, state["version_no"])
        if item["target_id"]
        in {
            *(item_id for item_id in (sensitive["item_id"] for sensitive in related_sensitive)),
            *(boundary["boundary_id"] for boundary in related_boundaries),
            *(review["review_item_id"] for review in related_reviews),
        }
    ]
    return {
        "case_id": case_id,
        "version_no": state["version_no"],
        "kind": state["kind"],
        "sentences": selected_sentences,
        "paragraphs": selected_paragraphs,
        "boundaries": related_boundaries,
        "chapters": related_chapters,
        "sensitive_items": related_sensitive,
        "review_items": related_reviews,
        "rulings": related_rulings,
        "version_history": state.get("ruling_history", []),
        "explanation": {
            "chapter_boundary": [
                {
                    "boundary_id": boundary["boundary_id"],
                    "status": boundary["status"],
                    "reason": boundary["reason"],
                    "topic_diff": boundary["topic_diff"],
                    "dependency_link_strength": boundary[
                        "dependency_link_strength"
                    ],
                }
                for boundary in related_boundaries
            ],
            "sensitive_evidence": [
                {
                    "item_id": item["item_id"],
                    "status": item["status"],
                    "reason": item["reason"],
                    "role_check": item["role_check"],
                }
                for item in related_sensitive
            ],
        },
    }


@app.get("/api/samples")
def list_samples() -> dict[str, Any]:
    return {
        "sample_root": str(samples.root),
        "code_root": "app",
        "samples": samples.list_samples(),
    }


@app.get("/api/samples/{sample_id}/annotation")
def sample_annotation(sample_id: str) -> dict[str, Any]:
    try:
        annotation = samples.annotation(sample_id)
    except KeyError as error:
        raise HTTPException(status_code=404, detail="sample not found") from error
    if annotation is None:
        raise HTTPException(status_code=404, detail="sample annotation not found")
    return annotation


@app.post("/api/samples/{sample_id}/review")
def review_sample(sample_id: str) -> dict[str, Any]:
    try:
        payload, annotation = samples.load(sample_id)
    except KeyError as error:
        raise HTTPException(status_code=404, detail="sample not found") from error
    return service.review(payload, annotation)


@app.get("/api/cases/{case_id}/state")
def current_state(case_id: str) -> dict[str, Any]:
    return _get_version(case_id, "current")


@app.get("/api/cases/{case_id}/chapters")
def current_chapters(case_id: str) -> dict[str, Any]:
    return get_chapters(case_id, "current")


@app.get("/api/cases/{case_id}/boundaries")
def current_boundaries(
    case_id: str,
    status: str | None = Query(default=None, pattern="^(confirmed|rejected|needs_review)$"),
) -> dict[str, Any]:
    return get_boundaries(case_id, "current", status)


@app.get("/api/cases/{case_id}/sensitive-items")
def current_sensitive_items(
    case_id: str,
    status: str | None = Query(default=None),
    confirmed_only: bool = Query(default=False),
    chapter_id: str | None = Query(default=None),
) -> dict[str, Any]:
    return get_sensitive_items(case_id, "current", status, confirmed_only, chapter_id)


@app.get("/api/cases/{case_id}/review-queue")
def current_review_queue(
    case_id: str,
    pending_only: bool = Query(default=False),
) -> dict[str, Any]:
    return get_review_queue(case_id, "current", pending_only)


@app.get("/api/cases/{case_id}/opinions")
def current_opinions(case_id: str) -> dict[str, Any]:
    return get_opinions(case_id, "current")


@app.get("/api/cases/{case_id}/evaluation")
def current_evaluation(case_id: str) -> dict[str, Any]:
    return evaluation(case_id, "current")


@app.post("/api/cases/{case_id}/rulings")
def current_rulings(case_id: str, request: RulingsRequest) -> dict[str, Any]:
    return submit_rulings(case_id, "current", request)


@app.post("/api/cases/{case_id}/recompute")
def current_recompute(case_id: str, request: RulingsRequest) -> dict[str, Any]:
    return submit_rulings(case_id, "current", request)


@app.post("/api/cases/{case_id}/rerun")
def current_rerun(case_id: str) -> dict[str, Any]:
    return rerun(case_id, "current")
