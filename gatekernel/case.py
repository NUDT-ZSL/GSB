"""Loading and normalization of gate release cases.

A case bundle is a small JSON manifest that references the three required
sample inputs (transaction script, table definition, failure injection
config) plus the optional concurrent lock-session config. The manifest may
also embed the artifacts directly for self-contained scenarios.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .canonical import load_json
from .errors import InputError


@dataclass
class Case:
    case_id: str
    transaction_id: str
    base_dir: Path
    case_path: Path | None
    title: str
    schema_sql: str
    seed_sql: str
    script: dict[str, Any]
    injections: list[dict[str, Any]] = field(default_factory=list)
    concurrent_actions: list[dict[str, Any]] = field(default_factory=list)
    options: dict[str, Any] = field(default_factory=dict)
    drift_baseline_script: dict[str, Any] | None = None
    source_paths: dict[str, str] = field(default_factory=dict)

    @property
    def session_owner(self) -> str:
        return str(self.options.get("transaction_session", self.transaction_id))

    @property
    def shift_date(self) -> str:
        return str(self.options.get("shift_date", self.script.get("shift_date", "2026-12-05")))

    @property
    def adjudication_policy(self) -> dict[str, Any]:
        policy = self.options.get("adjudication", {})
        return {
            "require_outer_savepoint": bool(policy.get("require_outer_savepoint", True)),
            "block_on_unresolved_lock_conflict": bool(
                policy.get("block_on_unresolved_lock_conflict", True)
            ),
            "require_baseline_restore": bool(policy.get("require_baseline_restore", True)),
        }


def _resolve(base_dir: Path, value: str | None) -> Path | None:
    if not value:
        return None
    path = Path(value)
    if not path.is_absolute():
        path = base_dir / path
    return path.resolve()


def _read_text(path: Path | None, label: str, *, required: bool = True) -> str:
    if path is None:
        if required:
            raise InputError(f"missing {label} path", reason="MISSING_INPUT")
        return ""
    if not path.exists():
        raise InputError(f"{label} file not found: {path}", reason="FILE_NOT_FOUND")
    return path.read_text(encoding="utf-8")


def _extract_list(payload: Any, *keys: str) -> list[dict[str, Any]]:
    if payload is None:
        return []
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if isinstance(payload, dict):
        for key in keys:
            value = payload.get(key)
            if isinstance(value, list):
                return [item for item in value if isinstance(item, dict)]
    raise InputError(f"expected a list under {keys}", reason="BAD_INPUT_FORMAT")


def load_case(case_path: str | Path) -> Case:
    path = Path(case_path).resolve()
    if not path.exists():
        raise InputError(f"case file not found: {path}", reason="FILE_NOT_FOUND")
    manifest = load_json(str(path))
    if not isinstance(manifest, dict):
        raise InputError("case manifest must be a JSON object", reason="BAD_INPUT_FORMAT")
    base_dir = path.parent

    source_paths: dict[str, str] = {"case": str(path)}

    schema_path = _resolve(base_dir, manifest.get("schema_file"))
    seed_path = _resolve(base_dir, manifest.get("seed_file"))
    script_path = _resolve(base_dir, manifest.get("script_file"))
    injections_path = _resolve(base_dir, manifest.get("injections_file"))
    concurrent_path = _resolve(base_dir, manifest.get("concurrent_file"))
    drift_base_path = _resolve(base_dir, manifest.get("drift_baseline_file"))

    schema_sql = _read_text(schema_path, "schema_file")
    seed_sql = _read_text(seed_path, "seed_file", required=False)

    if script_path is not None:
        script = load_json(str(script_path))
        source_paths["script"] = str(script_path)
    elif isinstance(manifest.get("script"), dict):
        script = manifest["script"]
    else:
        raise InputError("case requires script_file or embedded script", reason="MISSING_INPUT")
    if not isinstance(script, dict) or not isinstance(script.get("steps"), list):
        raise InputError("transaction script must contain a steps array", reason="BAD_SCRIPT")

    if injections_path is not None:
        injections_payload = load_json(str(injections_path))
        source_paths["injections"] = str(injections_path)
        injections = _extract_list(injections_payload, "failure_injections", "injections")
    else:
        injections = _extract_list(manifest.get("failure_injections"), "failure_injections")

    if concurrent_path is not None:
        concurrent_payload = load_json(str(concurrent_path))
        source_paths["concurrent"] = str(concurrent_path)
        concurrent_actions = _extract_list(
            concurrent_payload, "concurrent_actions", "actions"
        )
    else:
        concurrent_actions = _extract_list(
            manifest.get("concurrent_actions"), "concurrent_actions", "actions"
        )

    drift_baseline = None
    if drift_base_path is not None:
        drift_baseline = load_json(str(drift_base_path))
        source_paths["drift_baseline"] = str(drift_base_path)

    return Case(
        case_id=str(manifest.get("case_id", script.get("script_id", "case"))),
        transaction_id=str(manifest.get("transaction_id", f"TX-{script.get('script_id')}")),
        base_dir=base_dir,
        case_path=path,
        title=str(manifest.get("title", manifest.get("case_id", script.get("script_id", "case")))),
        schema_sql=schema_sql,
        seed_sql=seed_sql,
        script=script,
        injections=injections,
        concurrent_actions=concurrent_actions,
        options=manifest.get("options", {}) if isinstance(manifest.get("options"), dict) else {},
        drift_baseline_script=drift_baseline,
        source_paths=source_paths,
    )


def load_script_file(script_path: str | Path) -> dict[str, Any]:
    path = Path(script_path).resolve()
    if not path.exists():
        raise InputError(f"script file not found: {path}", reason="FILE_NOT_FOUND")
    script = load_json(str(path))
    if not isinstance(script, dict) or not isinstance(script.get("steps"), list):
        raise InputError("transaction script must contain a steps array", reason="BAD_SCRIPT")
    return script
