from __future__ import annotations

import jsonschema

from .errors import InputValidationError


RULE_SCHEMA = {
    "type": "object",
    "required": ["rule_id", "topology_key", "max_skew", "policy"],
    "properties": {
        "rule_id": {"type": "string", "minLength": 1},
        "topology_key": {"type": "string", "minLength": 1},
        "max_skew": {"type": "integer", "minimum": 0},
        "policy": {"enum": ["hard", "soft"]},
        "min_domains": {"type": ["integer", "null"], "minimum": 1},
        "selector": {"type": "object"},
        "scope": {"type": "object"},
        "source_rule_index": {"type": "integer", "minimum": 0},
    },
    "additionalProperties": True,
}


DECLARATION_SCHEMA = {
    "type": "object",
    "required": ["key", "version_key", "declaration_ids", "rules"],
    "properties": {
        "key": {"type": "string", "minLength": 1},
        "version_key": {"type": "string", "minLength": 1},
        "declaration_ids": {"type": "array", "items": {"type": "string"}, "minItems": 1},
        "workload_id": {"type": "string"},
        "version": {"type": "string"},
        "replicas": {"type": "integer", "minimum": 0},
        "rules": {"type": "array", "items": RULE_SCHEMA},
        "tolerations": {"type": "array"},
        "labels": {"type": "object"},
        "node_selector": {"type": ["object", "null"]},
        "node_scope": {"type": "object"},
        "resource_requests": {"type": "object"},
        "source_count": {"type": "integer", "minimum": 1},
    },
    "additionalProperties": True,
}


NODE_SCHEMA = {
    "type": "object",
    "required": ["node_id", "pool_id", "labels", "taints", "capacity", "free"],
    "properties": {
        "node_id": {"type": "string", "minLength": 1},
        "pool_id": {"type": "string"},
        "labels": {"type": "object"},
        "taints": {"type": "array", "items": {"type": "object"}},
        "capacity": {
            "type": "object",
            "required": ["cpu_milli", "memory_mib"],
            "properties": {"cpu_milli": {"type": "integer", "minimum": 0}, "memory_mib": {"type": "integer", "minimum": 0}},
        },
        "used": {"type": "object"},
        "free": {"type": "object"},
        "ready": {"type": "boolean"},
        "unschedulable": {"type": "boolean"},
    },
    "additionalProperties": True,
}


POD_SCHEMA = {
    "type": "object",
    "required": ["pod_id", "declaration_key", "resource_requests", "tolerations"],
    "properties": {
        "pod_id": {"type": "string", "minLength": 1},
        "declaration_key": {"type": "string", "minLength": 1},
        "resource_requests": {
            "type": "object",
            "required": ["cpu_milli", "memory_mib"],
            "properties": {"cpu_milli": {"type": "integer", "minimum": 0}, "memory_mib": {"type": "integer", "minimum": 0}},
        },
        "tolerations": {"type": "array"},
        "labels": {"type": "object"},
        "node_selector": {"type": ["object", "null"]},
    },
    "additionalProperties": True,
}


def validate_canonical_dataset(nodes: list[dict], declarations: list[dict], pods: list[dict]) -> None:
    validator = jsonschema.Draft202012Validator(
        {"type": "object", "properties": {"nodes": {"type": "array"}, "declarations": {"type": "array"}, "pods": {"type": "array"}}}
    )
    validator.validate({"nodes": nodes, "declarations": declarations, "pods": pods})
    node_validator = jsonschema.Draft202012Validator(NODE_SCHEMA)
    declaration_validator = jsonschema.Draft202012Validator(DECLARATION_SCHEMA)
    pod_validator = jsonschema.Draft202012Validator(POD_SCHEMA)
    for index, node in enumerate(nodes):
        errors = sorted(node_validator.iter_errors(node), key=lambda error: error.path)
        if errors:
            raise InputValidationError(f"节点 {index} 校验失败: {errors[0].message}")
    for index, declaration in enumerate(declarations):
        errors = sorted(declaration_validator.iter_errors(declaration), key=lambda error: error.path)
        if errors:
            raise InputValidationError(f"声明 {index} 校验失败: {errors[0].message}")
    for index, pod in enumerate(pods):
        errors = sorted(pod_validator.iter_errors(pod), key=lambda error: error.path)
        if errors:
            raise InputValidationError(f"Pod {index} 校验失败: {errors[0].message}")
