from __future__ import annotations

from typing import Any

from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)


class ParagraphInput(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)

    paragraph_id: str | None = Field(
        default=None,
        validation_alias=AliasChoices("paragraph_id", "id", "段落编号"),
    )
    text: str | None = Field(
        default=None,
        validation_alias=AliasChoices("text", "paragraph", "正文", "内容"),
    )
    sentences: list[Any] | None = Field(
        default=None,
        validation_alias=AliasChoices("sentences", "分句", "句子"),
    )
    heading: str | None = Field(
        default=None,
        validation_alias=AliasChoices("heading", "title", "标题"),
    )

    @field_validator("sentences", mode="before")
    @classmethod
    def normalize_sentence_list(cls, value):
        if isinstance(value, str):
            return [value]
        return value

    @model_validator(mode="after")
    def require_body(self) -> "ParagraphInput":
        if not self.text and not self.sentences:
            raise ValueError("each paragraph requires text or sentences")
        return self


class ReviewRequest(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)

    case_id: str = Field(validation_alias=AliasChoices("case_id", "caseId", "卷宗号"))
    title: str = Field(default="", validation_alias=AliasChoices("title", "case_title", "题名"))
    paragraphs: list[ParagraphInput] = Field(
        validation_alias=AliasChoices("paragraphs", "body", "paragraph_texts", "正文")
    )
    catalog_entries: list[Any] = Field(
        default_factory=list,
        validation_alias=AliasChoices("catalog_entries", "catalog", "目录条目"),
    )
    topic_lexicon: list[Any] = Field(
        default_factory=list,
        validation_alias=AliasChoices("topic_lexicon", "topics", "topic_terms", "主题词表"),
    )
    sensitive_words: list[Any] = Field(
        default_factory=list,
        validation_alias=AliasChoices("sensitive_words", "sensitive_terms", "敏感词"),
    )
    sensitive_rules: list[Any] = Field(
        default_factory=list,
        validation_alias=AliasChoices("sensitive_rules", "argument_rules", "敏感论元规则"),
    )
    annotation: dict[str, Any] | None = Field(
        default=None,
        validation_alias=AliasChoices("annotation", "gold", "人工标注"),
    )
    window_size: int = Field(default=5, ge=2, le=20)
    thresholds: dict[str, Any] = Field(default_factory=dict)

    @field_validator("paragraphs", mode="before")
    @classmethod
    def normalize_paragraphs(cls, value):
        if isinstance(value, dict):
            normalized = []
            for key, item in value.items():
                if isinstance(item, str):
                    item = {"text": item}
                elif isinstance(item, list):
                    item = {"sentences": item}
                elif not isinstance(item, dict):
                    continue
                item = dict(item)
                item.setdefault("paragraph_id", str(key))
                normalized.append(item)
            return normalized
        if isinstance(value, str):
            return [{"text": value}]
        if isinstance(value, list):
            normalized = []
            for index, item in enumerate(value):
                if isinstance(item, str):
                    normalized.append({"text": item, "paragraph_id": f"p{index + 1}"})
                elif isinstance(item, list):
                    normalized.append(
                        {"sentences": item, "paragraph_id": f"p{index + 1}"}
                    )
                else:
                    normalized.append(item)
            return normalized
        return value

    @field_validator("topic_lexicon", mode="before")
    @classmethod
    def normalize_topic_input(cls, value):
        if isinstance(value, dict):
            return [
                {
                    "term": term,
                    "topic": (
                        topic
                        if isinstance(topic, str)
                        else topic.get("topic", term)
                        if isinstance(topic, dict)
                        else term
                    ),
                    **(
                        topic
                        if isinstance(topic, dict)
                        else {}
                    ),
                }
                for term, topic in value.items()
            ]
        return value

    @field_validator("sensitive_words", mode="before")
    @classmethod
    def normalize_sensitive_word_input(cls, value):
        if isinstance(value, dict):
            return [
                {
                    "term": term,
                    "category": (
                        category
                        if isinstance(category, str)
                        else category.get("category", "敏感表述")
                        if isinstance(category, dict)
                        else "敏感表述"
                    ),
                    **(
                        category
                        if isinstance(category, dict)
                        else {}
                    ),
                }
                for term, category in value.items()
            ]
        return value

    @field_validator("sensitive_rules", mode="before")
    @classmethod
    def normalize_rule_input(cls, value):
        if isinstance(value, dict):
            if "trigger_terms" in value or "triggers" in value:
                return [value]
            normalized = []
            for rule_id, rule in value.items():
                if not isinstance(rule, dict):
                    continue
                item = dict(rule)
                item.setdefault("rule_id", str(rule_id))
                normalized.append(item)
            return normalized
        return value

    @field_validator("catalog_entries", mode="before")
    @classmethod
    def normalize_catalog_input(cls, value):
        if isinstance(value, dict):
            normalized = []
            for entry_id, entry in value.items():
                if isinstance(entry, str):
                    entry = {"title": entry}
                if not isinstance(entry, dict):
                    continue
                item = dict(entry)
                item.setdefault("entry_id", str(entry_id))
                normalized.append(item)
            return normalized
        return value


class RulingItem(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)

    target_type: str = Field(
        validation_alias=AliasChoices("target_type", "type", "目标类型")
    )
    target_id: str = Field(
        validation_alias=AliasChoices("target_id", "id", "目标编号")
    )
    decision: str = Field(validation_alias=AliasChoices("decision", "action", "裁定"))
    category: str | None = None
    severity: str | None = None
    desensitization: str | None = None
    reason: str | None = Field(default=None, validation_alias=AliasChoices("reason", "note", "备注"))


class RulingsRequest(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)

    reviewer: str = Field(default="审核员", validation_alias=AliasChoices("reviewer", "审核员"))
    note: str = ""
    rulings: list[RulingItem] = Field(
        validation_alias=AliasChoices("rulings", "rulings_list", "裁定")
    )

    @field_validator("rulings", mode="before")
    @classmethod
    def normalize_rulings(cls, value):
        if isinstance(value, dict):
            return [value]
        return value


DEFAULT_THRESHOLDS = {
    "boundary_candidate": 0.30,
    "boundary_confirm": 0.42,
    "near_margin": 0.08,
    "lexical_overlap_low": 0.25,
    "dependency_link_strong": 0.55,
    "mixed_paragraph": 0.30,
}


def validated_thresholds(values: dict[str, Any] | None) -> dict[str, float]:
    result = dict(DEFAULT_THRESHOLDS)
    for key, value in (values or {}).items():
        if key in result:
            try:
                result[key] = float(value)
            except (TypeError, ValueError):
                continue
    return result
