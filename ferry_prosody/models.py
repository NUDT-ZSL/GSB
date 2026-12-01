from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .errors import Diagnostic


@dataclass(slots=True)
class Syllable:
    index: int
    sentence_id: str
    token_index: int
    text: str
    pinyin: str
    phonemes: list[str]
    pos: str
    low_confidence: bool = False
    stress: bool = False
    phrase_id: str = ""
    phrase_type: str = ""
    baseline_ms: float = 0.0
    duration_before_ms: int = 0
    duration_ms: int = 0
    ci_low_ms: int = 0
    ci_high_ms: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "sentence_id": self.sentence_id,
            "token_index": self.token_index,
            "text": self.text,
            "pinyin": self.pinyin,
            "phonemes": list(self.phonemes),
            "pos": self.pos,
            "low_confidence": self.low_confidence,
            "stress": self.stress,
            "phrase_id": self.phrase_id,
            "phrase_type": self.phrase_type,
            "baseline_ms": self.baseline_ms,
            "duration_before_ms": self.duration_before_ms,
            "duration_ms": self.duration_ms,
            "ci_low_ms": self.ci_low_ms,
            "ci_high_ms": self.ci_high_ms,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Syllable":
        return cls(
            index=int(data["index"]),
            sentence_id=str(data["sentence_id"]),
            token_index=int(data["token_index"]),
            text=str(data["text"]),
            pinyin=str(data["pinyin"]),
            phonemes=[str(item) for item in data["phonemes"]],
            pos=str(data["pos"]),
            low_confidence=bool(data.get("low_confidence", False)),
            stress=bool(data.get("stress", False)),
            phrase_id=str(data.get("phrase_id", "")),
            phrase_type=str(data.get("phrase_type", "")),
            baseline_ms=float(data.get("baseline_ms", 0.0)),
            duration_before_ms=int(data.get("duration_before_ms", 0)),
            duration_ms=int(data.get("duration_ms", 0)),
            ci_low_ms=int(data.get("ci_low_ms", 0)),
            ci_high_ms=int(data.get("ci_high_ms", 0)),
        )


@dataclass(slots=True)
class Token:
    index: int
    sentence_id: str
    text: str
    spoken: str
    pos: str
    start_char: int
    end_char: int
    kind: str
    syllables: list[Syllable] = field(default_factory=list)

    @property
    def is_punctuation(self) -> bool:
        return self.pos == "PUNC"

    @property
    def syllable_start(self) -> int | None:
        return self.syllables[0].index if self.syllables else None

    @property
    def syllable_end(self) -> int | None:
        return self.syllables[-1].index if self.syllables else None

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "sentence_id": self.sentence_id,
            "text": self.text,
            "spoken": self.spoken,
            "pos": self.pos,
            "start_char": self.start_char,
            "end_char": self.end_char,
            "kind": self.kind,
            "syllables": [item.to_dict() for item in self.syllables],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Token":
        return cls(
            index=int(data["index"]),
            sentence_id=str(data["sentence_id"]),
            text=str(data["text"]),
            spoken=str(data["spoken"]),
            pos=str(data["pos"]),
            start_char=int(data["start_char"]),
            end_char=int(data["end_char"]),
            kind=str(data["kind"]),
            syllables=[
                Syllable.from_dict(item) for item in data.get("syllables", [])
            ],
        )


@dataclass(slots=True)
class Phrase:
    phrase_id: str
    sentence_id: str
    parent_id: str | None
    level: int
    phrase_type: str
    is_leaf: bool
    start_syllable: int
    end_syllable: int
    start_token: int
    end_token: int
    text: str
    target_before_ms: int = 0
    target_after_ms: int = 0

    @property
    def syllable_count(self) -> int:
        return self.end_syllable - self.start_syllable + 1

    def to_dict(self) -> dict[str, Any]:
        return {
            "phrase_id": self.phrase_id,
            "sentence_id": self.sentence_id,
            "parent_id": self.parent_id,
            "level": self.level,
            "phrase_type": self.phrase_type,
            "is_leaf": self.is_leaf,
            "start_syllable": self.start_syllable,
            "end_syllable": self.end_syllable,
            "start_token": self.start_token,
            "end_token": self.end_token,
            "text": self.text,
            "target_before_ms": self.target_before_ms,
            "target_after_ms": self.target_after_ms,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Phrase":
        return cls(
            phrase_id=str(data["phrase_id"]),
            sentence_id=str(data["sentence_id"]),
            parent_id=(
                str(data["parent_id"]) if data.get("parent_id") is not None else None
            ),
            level=int(data["level"]),
            phrase_type=str(data["phrase_type"]),
            is_leaf=bool(data["is_leaf"]),
            start_syllable=int(data["start_syllable"]),
            end_syllable=int(data["end_syllable"]),
            start_token=int(data["start_token"]),
            end_token=int(data["end_token"]),
            text=str(data["text"]),
            target_before_ms=int(data.get("target_before_ms", 0)),
            target_after_ms=int(data.get("target_after_ms", 0)),
        )


@dataclass(slots=True)
class WindowResult:
    min_ms: int
    max_ms: int
    scope: str
    before_total_ms: int
    after_total_ms: int
    trigger: str
    reachable_min_ms: int
    reachable_max_ms: int
    clipped: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "min_ms": self.min_ms,
            "max_ms": self.max_ms,
            "scope": self.scope,
            "before_total_ms": self.before_total_ms,
            "after_total_ms": self.after_total_ms,
            "trigger": self.trigger,
            "reachable_min_ms": self.reachable_min_ms,
            "reachable_max_ms": self.reachable_max_ms,
            "clipped": self.clipped,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "WindowResult":
        return cls(
            min_ms=int(data["min_ms"]),
            max_ms=int(data["max_ms"]),
            scope=str(data["scope"]),
            before_total_ms=int(data["before_total_ms"]),
            after_total_ms=int(data["after_total_ms"]),
            trigger=str(data["trigger"]),
            reachable_min_ms=int(data.get("reachable_min_ms", 0)),
            reachable_max_ms=int(data.get("reachable_max_ms", 0)),
            clipped=bool(data.get("clipped", False)),
        )


@dataclass(slots=True)
class SentencePrediction:
    sentence_id: str
    text: str
    start_char: int
    end_char: int
    text_hash: str
    tokens: list[Token]
    phrases: list[Phrase]
    window: WindowResult
    start_syllable: int = 0
    end_syllable: int = -1
    pause_after_ms: int = 0
    pause_kind: str = "none"

    @property
    def syllables(self) -> list[Syllable]:
        return [
            syllable
            for token in self.tokens
            for syllable in token.syllables
        ]

    def to_dict(self) -> dict[str, Any]:
        return {
            "sentence_id": self.sentence_id,
            "text": self.text,
            "start_char": self.start_char,
            "end_char": self.end_char,
            "text_hash": self.text_hash,
            "tokens": [item.to_dict() for item in self.tokens],
            "phrases": [item.to_dict() for item in self.phrases],
            "window": self.window.to_dict(),
            "start_syllable": self.start_syllable,
            "end_syllable": self.end_syllable,
            "pause_after_ms": self.pause_after_ms,
            "pause_kind": self.pause_kind,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SentencePrediction":
        return cls(
            sentence_id=str(data["sentence_id"]),
            text=str(data["text"]),
            start_char=int(data["start_char"]),
            end_char=int(data["end_char"]),
            text_hash=str(data["text_hash"]),
            tokens=[Token.from_dict(item) for item in data.get("tokens", [])],
            phrases=[Phrase.from_dict(item) for item in data.get("phrases", [])],
            window=WindowResult.from_dict(data["window"]),
            start_syllable=int(data.get("start_syllable", 0)),
            end_syllable=int(data.get("end_syllable", -1)),
            pause_after_ms=int(data.get("pause_after_ms", 0)),
            pause_kind=str(data.get("pause_kind", "none")),
        )


@dataclass(slots=True)
class DocumentPrediction:
    text: str
    context_fingerprint: str
    sentences: list[SentencePrediction]
    diagnostics: list[Diagnostic]
    generated_at: str
    incremental_report: dict[str, Any] | None = None

    @property
    def syllables(self) -> list[Syllable]:
        return [
            syllable
            for sentence in self.sentences
            for syllable in sentence.syllables
        ]

    @property
    def phrases(self) -> list[Phrase]:
        return [phrase for sentence in self.sentences for phrase in sentence.phrases]

    def to_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "context_fingerprint": self.context_fingerprint,
            "sentences": [item.to_dict() for item in self.sentences],
            "diagnostics": [item.to_dict() for item in self.diagnostics],
            "generated_at": self.generated_at,
            "incremental_report": self.incremental_report,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "DocumentPrediction":
        from .errors import Diagnostic, ErrorCode, Severity

        diagnostics: list[Diagnostic] = []
        for item in data.get("diagnostics", []):
            diagnostics.append(
                Diagnostic(
                    code=ErrorCode(str(item["code"])),
                    severity=Severity(str(item["severity"])),
                    message=str(item["message"]),
                    recoverable=bool(item.get("recoverable", True)),
                    action=str(item.get("action", "")),
                    sentence_id=item.get("sentence_id"),
                    syllable_index=item.get("syllable_index"),
                    token_index=item.get("token_index"),
                )
            )
        return cls(
            text=str(data.get("text", "")),
            context_fingerprint=str(data.get("context_fingerprint", "")),
            sentences=[
                SentencePrediction.from_dict(item)
                for item in data.get("sentences", [])
            ],
            diagnostics=diagnostics,
            generated_at=str(data.get("generated_at", "")),
            incremental_report=data.get("incremental_report"),
        )
