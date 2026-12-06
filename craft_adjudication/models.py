"""Dataclasses shared by the generator, evidence builders and FastAPI layer."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field


@dataclass
class StepTruth:
    seq: int
    term_id: str
    canonical: str
    keyword: str
    tool: str
    truth_sentence: str


@dataclass
class ProcessSample:
    process_id: str
    domain: str
    domain_label: str
    paragraph: str
    tools: list[str]
    work_record: str
    steps: list[StepTruth]


@dataclass
class Candidate:
    candidate_id: str
    adapter_id: str
    process_id: str
    text: str
    mutations: list[str] = field(default_factory=list)


@dataclass
class PendingItem:
    reason_code: str
    reason: str
    process_id: str | None
    adapter_id: str | None
    candidate_id: str | None
    detail: str


@dataclass
class InputPackage:
    seed: int
    samples: list[ProcessSample]
    candidates: list[Candidate]
    pending: list[PendingItem]

    def to_jsonable(self) -> dict:
        return asdict(self)

    def sample_map(self) -> dict[str, ProcessSample]:
        return {sample.process_id: sample for sample in self.samples}
