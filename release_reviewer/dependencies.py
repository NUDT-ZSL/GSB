"""Dependency manifest checks against provenance materials and allowlist."""

from __future__ import annotations

import fnmatch
import json
from pathlib import Path
from typing import Any

from .canonical import sha256_file
from .findings import make_finding, sort_findings


def _is_blank(value: Any) -> bool:
    return not isinstance(value, str) or not value.strip()


def _version_allowed(version: str, patterns: list[str]) -> bool:
    for pattern in patterns:
        if pattern == "*" or pattern == version:
            return True
        if fnmatch.fnmatchcase(version, pattern):
            return True
    return False


def _material_matches(
    material: dict[str, Any], name: str, version: str
) -> bool:
    return material.get("name") == name and material.get("version") == version


def check_dependencies(
    artifact: dict[str, Any],
    artifact_dir: Path,
    provenance_facts: dict[str, Any],
    allowlist: dict[str, Any],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    findings: list[dict[str, Any]] = []
    manifest_name = artifact.get("dependencies_file", "dependencies.json")
    if not isinstance(manifest_name, str) or not manifest_name:
        manifest_name = "dependencies.json"
    manifest_path = artifact_dir / manifest_name

    facts: dict[str, Any] = {
        "present": False,
        "path": manifest_name,
        "sha256": None,
        "entries": [],
        "materials_available": isinstance(provenance_facts.get("materials"), list),
        "risk_count": 0,
        "finding_count": 0,
    }

    if not manifest_path.is_file():
        findings.append(
            make_finding(
                "DEP_MANIFEST_MISSING",
                "dependency",
                "dependencies_file",
                expected=manifest_name,
                actual=None,
                detail="依赖清单文件不存在",
            )
        )
        facts["finding_count"] = len(findings)
        return facts, findings

    raw = manifest_path.read_bytes()
    facts["present"] = True
    facts["sha256"] = sha256_file(manifest_path)
    if not raw.strip():
        findings.append(
            make_finding(
                "DEP_MANIFEST_INVALID",
                "dependency",
                "dependencies",
                expected="non-empty dependency manifest",
                actual="empty file",
                detail="依赖清单为空文件",
            )
        )
        facts["finding_count"] = len(findings)
        return facts, findings

    try:
        manifest = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        findings.append(
            make_finding(
                "DEP_MANIFEST_INVALID",
                "dependency",
                "dependencies",
                expected="valid JSON",
                actual=str(exc),
                detail="依赖清单 JSON 无法解析",
            )
        )
        facts["finding_count"] = len(findings)
        return facts, findings

    if isinstance(manifest, list):
        raw_entries = manifest
    elif isinstance(manifest, dict) and isinstance(manifest.get("dependencies"), list):
        raw_entries = manifest["dependencies"]
    else:
        findings.append(
            make_finding(
                "DEP_MANIFEST_INVALID",
                "dependency",
                "dependencies",
                expected="array or object with dependencies array",
                actual=type(manifest).__name__,
                detail="依赖清单结构无效",
            )
        )
        facts["finding_count"] = len(findings)
        return facts, findings

    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for index, entry in enumerate(raw_entries):
        if not isinstance(entry, dict):
            findings.append(
                make_finding(
                    "DEP_ENTRY_INVALID",
                    "dependency",
                    f"dependencies[{index}]",
                    expected="object",
                    actual=type(entry).__name__,
                    detail="依赖条目不是对象",
                )
            )
            continue
        name = entry.get("name")
        if not isinstance(name, str) or not name.strip():
            findings.append(
                make_finding(
                    "DEP_ENTRY_INVALID",
                    "dependency",
                    f"dependencies[{index}].name",
                    expected="non-empty dependency name",
                    actual=name,
                    detail="依赖条目缺少名称",
                )
            )
            continue
        name = name.strip()
        version = entry.get("version")
        if not isinstance(version, str) or not version.strip():
            findings.append(
                make_finding(
                    "DEP_VERSION_MISSING",
                    "dependency",
                    f"dependencies[{index}].version",
                    expected="non-empty dependency version",
                    actual=version,
                    dependency={
                        "name": name,
                        "version": "" if version is None else version,
                        "license": entry.get("license", ""),
                    },
                    detail="依赖条目缺少版本",
                )
            )
            continue
        version = version.strip()
        normalized = {
            "name": name,
            "version": version,
            "license": entry.get("license") if isinstance(entry.get("license"), str) else "",
        }
        groups.setdefault((name, version), []).append(normalized)

    allow_by_name = {
        entry["name"]: entry for entry in allowlist.get("dependencies", [])
    }
    default_allow_clause = allowlist.get("default_clause_id", "WL-DEFAULT")
    materials = provenance_facts.get("materials")
    materials_available = isinstance(materials, list)

    if not materials_available:
        findings.append(
            make_finding(
                "DEP_MATERIALS_UNAVAILABLE",
                "dependency",
                "materials",
                expected="provenance materials array",
                actual=provenance_facts.get("materials"),
                detail="构建来源证明物料段不可用，无法核对清单依赖",
            )
        )

    normalized_entries: list[dict[str, Any]] = []
    for (name, version), occurrences in sorted(groups.items()):
        representative = occurrences[0]
        license_value = representative["license"]
        entry_fact = {
            "name": name,
            "version": version,
            "license": license_value,
            "occurrences": len(occurrences),
        }
        normalized_entries.append(entry_fact)

        if len(occurrences) > 1:
            findings.append(
                make_finding(
                    "DEP_DUPLICATE",
                    "dependency",
                    f"dependencies.{name}.{version}",
                    expected="exactly one entry",
                    actual=f"{len(occurrences)} entries",
                    dependency={
                        "name": name,
                        "version": version,
                        "license": license_value,
                        "allowlist_clause": default_allow_clause,
                        "reason": "duplicate",
                    },
                    detail="依赖清单包含重复条目",
                )
            )

        blank_license = next(
            (item for item in occurrences if _is_blank(item.get("license"))), None
        )
        if blank_license is not None:
            findings.append(
                make_finding(
                    "DEP_LICENSE_MISSING",
                    "dependency",
                    f"dependencies.{name}.{version}.license",
                    expected="SPDX license identifier",
                    actual=blank_license.get("license"),
                    dependency={
                        "name": name,
                        "version": version,
                        "license": "",
                        "allowlist_clause": default_allow_clause,
                        "reason": "license_missing",
                    },
                    detail="依赖缺少许可标识",
                )
            )

        allow_entry = allow_by_name.get(name)
        allow_clause = (
            allow_entry.get("clause_id", default_allow_clause)
            if allow_entry is not None
            else default_allow_clause
        )
        if allow_entry is None:
            findings.append(
                make_finding(
                    "DEP_NOT_ALLOWLISTED",
                    "dependency",
                    f"dependencies.{name}",
                    expected="name present in dependency allowlist",
                    actual=name,
                    dependency={
                        "name": name,
                        "version": version,
                        "license": license_value,
                        "allowlist_clause": allow_clause,
                        "reason": "name",
                    },
                    detail="依赖名称不在批准白名单中",
                )
            )
        else:
            versions = [str(item) for item in allow_entry.get("versions", [])]
            if not _version_allowed(version, versions):
                findings.append(
                    make_finding(
                        "DEP_NOT_ALLOWLISTED",
                        "dependency",
                        f"dependencies.{name}.{version}",
                        expected=versions,
                        actual=version,
                        dependency={
                            "name": name,
                            "version": version,
                            "license": license_value,
                            "allowlist_clause": allow_clause,
                            "reason": "version",
                        },
                        detail="依赖版本不在批准白名单中",
                    )
                )

        if materials_available:
            material = next(
                (
                    item
                    for item in materials
                    if _material_matches(item, name, version)
                ),
                None,
            )
            if material is None:
                findings.append(
                    make_finding(
                        "DEP_MATERIAL_MISMATCH",
                        "dependency",
                        f"dependencies.{name}.{version}",
                        expected=f"{name}@{version} in provenance.materials",
                        actual=None,
                        dependency={
                            "name": name,
                            "version": version,
                            "license": license_value,
                            "allowlist_clause": allow_clause,
                            "reason": "not_in_materials",
                        },
                        detail="依赖清单条目未出现在构建来源证明物料段",
                    )
                )
            elif _is_blank(material.get("license")) and not _is_blank(license_value):
                findings.append(
                    make_finding(
                        "DEP_MATERIAL_LICENSE_MISSING",
                        "dependency",
                        f"materials.{name}.{version}.license",
                        expected="SPDX license identifier",
                        actual=material.get("license"),
                        dependency={
                            "name": name,
                            "version": version,
                            "license": license_value,
                            "allowlist_clause": allow_clause,
                            "reason": "material_license_missing",
                        },
                        detail="构建来源证明物料缺少许可标识",
                    )
                )

    findings = sort_findings(findings)
    facts["entries"] = normalized_entries
    facts["finding_count"] = len(findings)
    facts["risk_count"] = sum(1 for item in findings if item.get("dependency"))
    return facts, findings
