"""End-to-end loading, adjudication, pairing, reporting and persistence."""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path

import torch

from .adjudication import judge_candidate
from .errors import (
    E_BLANK_CANDIDATE,
    E_DUPLICATE_CANDIDATE,
    E_INVALID_THRESHOLD,
    E_LOAD_FAILED,
    E_NO_PACKAGE,
    E_UNKNOWN_PROCESS,
    AdjudicationError,
)
from .generator import DEFAULT_SEED, generate_package
from .models import Candidate, InputPackage
from .pairing import build_preference_pairs
from .report import build_report


def _json_default(value):
    if hasattr(value, "item"):
        return value.item()
    return str(value)


def dump_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, default=_json_default),
        encoding="utf-8",
    )


def validate_threshold(misuse_threshold) -> int:
    if isinstance(misuse_threshold, bool) or not isinstance(misuse_threshold, int):
        raise AdjudicationError(
            E_INVALID_THRESHOLD,
            f"阈值类型非法：{type(misuse_threshold).__name__}",
        )
    if misuse_threshold < 0:
        raise AdjudicationError(
            E_INVALID_THRESHOLD, f"阈值不能为负数：{misuse_threshold}"
        )
    return misuse_threshold


class Pipeline:
    def __init__(self, base_dir: Path) -> None:
        self.base_dir = Path(base_dir)
        self.data_dir = self.base_dir / "data"
        self.log_dir = self.base_dir / "logs"
        self.package: InputPackage | None = None
        self.judgments: list[dict] = []
        self.pair_groups: list[dict] = []
        self.report: dict = {}

    # ------------------------------------------------------------------ load
    def load(self, seed: int = DEFAULT_SEED) -> dict:
        torch.manual_seed(seed)
        package = generate_package(seed)
        self._validate_package(package)
        self.package = package
        self.judgments = []
        self.pair_groups = []
        self.report = {}

        self.data_dir.mkdir(parents=True, exist_ok=True)
        dump_json(self.data_dir / "sample_package.json", self._sample_payload())
        dump_json(
            self.data_dir / "candidate_package.json",
            self._candidate_payload(),
        )
        dump_json(
            self.data_dir / "pending_backlog.json",
            [asdict(item) for item in package.pending],
        )
        return {
            "seed": seed,
            "sample_total": len(package.samples),
            "candidate_total": len(package.candidates),
            "pending_total": len(package.pending),
            "pending": [asdict(item) for item in package.pending],
        }

    @staticmethod
    def _validate_package(package: InputPackage) -> None:
        sample_ids = {sample.process_id for sample in package.samples}
        seen: set[str] = set()
        for candidate in package.candidates:
            if candidate.process_id not in sample_ids:
                raise AdjudicationError(
                    E_LOAD_FAILED,
                    f"候选{candidate.candidate_id}缺少对应样本，应进入待补录",
                )
            if not candidate.text or not candidate.text.strip():
                raise AdjudicationError(
                    E_LOAD_FAILED, f"候选{candidate.candidate_id}文本空白"
                )
            if candidate.candidate_id in seen:
                raise AdjudicationError(
                    E_DUPLICATE_CANDIDATE, candidate.candidate_id
                )
            seen.add(candidate.candidate_id)
        for sample in package.samples:
            if not sample.steps:
                raise AdjudicationError(
                    E_LOAD_FAILED, f"样本{sample.process_id}缺少步骤真值"
                )

    def _sample_payload(self) -> dict:
        return {
            "seed": self.package.seed,
            "samples": [asdict(sample) for sample in self.package.samples],
        }

    def _candidate_payload(self) -> dict:
        return {
            "seed": self.package.seed,
            "candidates": [
                asdict(candidate) for candidate in self.package.candidates
            ],
        }

    def _require_loaded(self) -> InputPackage:
        if self.package is None:
            raise AdjudicationError(E_NO_PACKAGE)
        return self.package

    # ----------------------------------------------------------------- judge
    def adjudicate_all(self, misuse_threshold: int = 0) -> list[dict]:
        threshold = validate_threshold(misuse_threshold)
        package = self._require_loaded()
        sample_map = package.sample_map()
        self.judgments = [
            judge_candidate(candidate, sample_map[candidate.process_id], threshold)
            for candidate in package.candidates
        ]
        dump_json(self.data_dir / "judgments.json", self.judgments)
        return self.judgments

    def judge_inline(
        self,
        process_id: str,
        adapter_id: str,
        text: str,
        misuse_threshold: int = 0,
    ) -> dict:
        threshold = validate_threshold(misuse_threshold)
        package = self._require_loaded()
        if process_id not in package.sample_map():
            raise AdjudicationError(
                E_UNKNOWN_PROCESS, f"未知工序编号：{process_id}"
            )
        if text is None or not str(text).strip():
            raise AdjudicationError(E_BLANK_CANDIDATE)
        candidate = Candidate(
            candidate_id=f"{adapter_id}-{process_id}-inline",
            adapter_id=adapter_id,
            process_id=process_id,
            text=str(text),
            mutations=["inline"],
        )
        return judge_candidate(
            candidate, package.sample_map()[process_id], threshold
        )

    # ------------------------------------------------------------------ pair
    def pair(self) -> list[dict]:
        self._require_loaded()
        if not self.judgments:
            self.adjudicate_all()
        self.pair_groups = build_preference_pairs(self.judgments)
        dump_json(self.data_dir / "preference_pairs.json", self.pair_groups)
        return self.pair_groups

    # ---------------------------------------------------------------- report
    def build_verdict_report(self) -> dict:
        self._require_loaded()
        if not self.pair_groups:
            self.pair()
        pending = [asdict(item) for item in self.package.pending]
        self.report = build_report(self.judgments, self.pair_groups, pending)
        dump_json(self.data_dir / "merge_report.json", self.report)
        return self.report

    def run_all(self, seed: int = DEFAULT_SEED, misuse_threshold: int = 0) -> dict:
        load_summary = self.load(seed)
        self.adjudicate_all(misuse_threshold)
        self.pair()
        report = self.build_verdict_report()
        return {
            "load": load_summary,
            "judgment_total": len(self.judgments),
            "pair_group_total": len(self.pair_groups),
            "report_overall": report["overall"],
        }
