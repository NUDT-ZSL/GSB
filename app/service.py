from __future__ import annotations

import hashlib
import json
from typing import Any

from app.db import Database, json_dumps
from app.engine import ArchiveReviewEngine


def input_fingerprint(payload: dict[str, Any]) -> str:
    encoded = json_dumps(payload).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


class ReviewService:
    def __init__(self, database: Database, engine: ArchiveReviewEngine) -> None:
        self.database = database
        self.engine = engine

    def review(
        self,
        payload: dict[str, Any],
        annotation: dict[str, Any] | None = None,
        *,
        parent_version_no: int | None = None,
    ) -> dict[str, Any]:
        payload = json.loads(json.dumps(payload, ensure_ascii=False))
        if annotation is None:
            annotation = payload.pop("annotation", None)
        else:
            payload.pop("annotation", None)
        analysis_payload = dict(payload)
        analysis_payload["annotation"] = annotation
        state = self.engine.review(analysis_payload)
        state["input_fingerprint"] = input_fingerprint(payload)
        state["annotation"] = annotation or {
            "boundaries": [],
            "sensitive_entries": [],
            "notes": {},
        }
        state = self.database.create_version(
            payload=payload,
            annotation=annotation,
            state=state,
            kind="machine",
            parent_version_no=parent_version_no,
        )
        return state

    def rerun(
        self, case_id: str, version_no: int, *, parent_version_no: int | None = None
    ) -> dict[str, Any] | None:
        version_input = self.database.get_version_input(case_id, version_no)
        if version_input is None:
            return None
        return self.review(
            version_input["payload"],
            version_input["annotation"],
            parent_version_no=(
                version_no if parent_version_no is None else parent_version_no
            ),
        )

    def rule(
        self,
        case_id: str,
        version_no: int,
        rulings_payload: dict[str, Any],
    ) -> dict[str, Any] | None:
        state = self.database.get_version(case_id, version_no)
        if state is None:
            return None
        version_input = self.database.get_version_input(case_id, version_no)
        if version_input is None:
            return None
        readjudicated = self.engine.apply_rulings(state, rulings_payload)
        applied_rulings = [
            {
                **ruling,
                "source_version_no": version_no,
            }
            for ruling in readjudicated.get("rulings_applied", [])
        ]
        source_payload = version_input["payload"]
        source_annotation = version_input["annotation"]
        return self.database.create_version(
            payload=source_payload,
            annotation=source_annotation,
            state=readjudicated,
            kind="adjudicated",
            parent_version_no=version_no,
            reviewer=rulings_payload.get("reviewer", "审核员"),
            note=rulings_payload.get("note", ""),
            rulings_payload=applied_rulings,
        )
