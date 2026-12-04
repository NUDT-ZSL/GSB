"""整形规则的加载、结构校验与内部模型预换算。"""

from __future__ import annotations

import json
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

import jsonschema
import yaml

from .units import RESOURCE_ORDER, parse_quantity


@dataclass(frozen=True)
class VersionRule:
    api_version: str
    kinds: tuple[str, ...]
    pod_spec_path: tuple[str, ...]
    resources_supported: tuple[str, ...]


@dataclass(frozen=True)
class OverageLevel:
    level: int
    multiplier: Decimal


@dataclass(frozen=True)
class Rules:
    defaults: dict[str, int]
    default_source: dict[str, str]
    limits: dict[str, int]
    overage_levels: tuple[OverageLevel, ...]
    version_rules: dict[tuple[str, str], VersionRule]

    def version_rule(self, api_version: str, kind: str) -> VersionRule | None:
        return self.version_rules.get((api_version, kind))


def _load_schema(name: str) -> dict:
    schema_path = Path(__file__).resolve().parent.parent / "config" / "schemas" / name
    with schema_path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def load_rules(path: str | Path) -> Rules:
    """读取并校验规则配置，返回内部整数化后的规则对象。"""
    rule_path = Path(path)
    with rule_path.open("r", encoding="utf-8") as handle:
        raw = yaml.safe_load(handle)

    jsonschema.validate(instance=raw, schema=_load_schema("rules.schema.json"))

    defaults = {
        resource: parse_quantity(resource, raw["defaults"][resource])
        for resource in RESOURCE_ORDER
    }
    default_source = {
        resource: f"rules.yaml#/defaults/{resource}" for resource in RESOURCE_ORDER
    }
    limits = {
        resource: parse_quantity(resource, raw["limits"][resource])
        for resource in RESOURCE_ORDER
    }

    levels = tuple(
        sorted(
            (
                OverageLevel(
                    level=int(item["level"]),
                    multiplier=Decimal(item["multiplier"]),
                )
                for item in raw["overage_levels"]
            ),
            key=lambda item: item.multiplier,
        )
    )

    version_rules: dict[tuple[str, str], VersionRule] = {}
    for item in raw["versions"]:
        rule = VersionRule(
            api_version=item["api_version"],
            kinds=tuple(item["kinds"]),
            pod_spec_path=tuple(item["pod_spec_path"].split(".")),
            resources_supported=tuple(item["resources_supported"]),
        )
        for kind in rule.kinds:
            version_rules[(rule.api_version, kind)] = rule

    return Rules(
        defaults=defaults,
        default_source=default_source,
        limits=limits,
        overage_levels=levels,
        version_rules=version_rules,
    )


def validate_workload_schema(workload: dict) -> None:
    """校验单个工作负载清单的基础结构。"""
    jsonschema.validate(instance=workload, schema=_load_schema("workload.schema.json"))
