from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .model import EngineResult, NormalizedConfig
from .referee import ComparisonResult, ReferenceRun
from .residual import ResidualReport


@dataclass
class VersionRun:
    label: str
    config: NormalizedConfig
    result: EngineResult
    reference: ReferenceRun
    comparison: ComparisonResult
    residual: ResidualReport


@dataclass
class DiffRow:
    category: str
    session_id: str | None
    field: str
    values: dict[str, str]
    normalized_values: dict[str, str]
    status: str
    explanation: str


@dataclass
class CrossVersionReport:
    labels: list[str]
    rows: list[DiffRow] = field(default_factory=list)
    semantic_mismatch_count: int = 0
    explainable_surface_count: int = 0
    normalized_match_count: int = 0
    consistent: bool = True


def _trace_signature(result: EngineResult, session_id: str) -> tuple[tuple[Any, ...], ...]:
    runtime = result.sessions[session_id]
    return tuple(
        (transition.kind, transition.at_ms, transition.event_seq, transition.from_state, transition.to_state)
        for transition in runtime.transitions
    )


def _attribution_signature(result: EngineResult, session_id: str) -> tuple[Any, ...] | None:
    attribution = result.sessions[session_id].attribution
    if attribution is None:
        return None
    return (
        attribution.deadline_ms,
        attribution.timeout_at_ms,
        attribution.trigger_event_seq,
        attribution.trigger_event_type,
        attribution.reason_code,
        attribution.boundary_renewal_seq,
        attribution.preempted_renewal_seq,
        attribution.offline_event_seq,
        attribution.last_renewal_seq,
        tuple(attribution.release_record_ids),
    )


def _release_signature(result: EngineResult, session_id: str) -> tuple[tuple[Any, ...], ...]:
    return tuple(
        record.signature()
        for record in result.release_records
        if record.session_id == session_id
    )


def _resource_signature(result: EngineResult, resource_id: str) -> tuple[Any, ...]:
    resource = result.resources[resource_id]
    return (
        resource.status,
        tuple(resource.active_owners()),
        resource.last_owner_session,
        resource.last_change_seq,
        tuple(resource.release_record_ids),
    )


def _add_row(
    report: CrossVersionReport,
    *,
    category: str,
    session_id: str | None,
    field: str,
    values: dict[str, Any],
    normalized_values: dict[str, Any] | None = None,
    explanation: str,
    surface: bool = False,
) -> None:
    string_values = {label: str(value) for label, value in values.items()}
    string_normalized = {
        label: str(value) for label, value in (normalized_values or values).items()
    }
    normalized_equal = len(set(string_normalized.values())) == 1
    raw_equal = len(set(string_values.values())) == 1
    if surface and not normalized_equal:
        status = "SEMANTIC_MISMATCH"
        report.semantic_mismatch_count += 1
        report.consistent = False
    elif surface and not raw_equal and normalized_equal:
        status = "EXPLAINABLE_SCHEMA_DIFFERENCE"
        report.explainable_surface_count += 1
    elif not normalized_equal:
        status = "SEMANTIC_MISMATCH"
        report.semantic_mismatch_count += 1
        report.consistent = False
    else:
        status = "NORMALIZED_MATCH"
        report.normalized_match_count += 1
    report.rows.append(
        DiffRow(
            category=category,
            session_id=session_id,
            field=field,
            values=string_values,
            normalized_values=string_normalized,
            status=status,
            explanation=explanation,
        )
    )


def compare_versions(runs: list[VersionRun]) -> CrossVersionReport:
    labels = [run.label for run in runs]
    report = CrossVersionReport(labels=labels)
    base = runs[0]
    session_ids = [session.session_id for session in base.config.sessions]

    for session_id in session_ids:
        configs = {run.label: run.config.session(session_id) for run in runs}

        _add_row(
            report,
            category="normalized_session",
            session_id=session_id,
            field="terminal_id",
            values={label: session_config.terminal_id for label, session_config in configs.items()},
            explanation="统一终端逻辑标识；原生终端字段名与取值由 schema 映射归一",
        )
        _add_row(
            report,
            category="normalized_session",
            session_id=session_id,
            field="lease_ms",
            values={label: session_config.lease_ms for label, session_config in configs.items()},
            explanation="租约统一为整数毫秒；秒/毫秒声明按各自单位精确换算",
        )
        _add_row(
            report,
            category="normalized_session",
            session_id=session_id,
            field="warning_ms",
            values={label: session_config.warning_ms for label, session_config in configs.items()},
            explanation="临期预警时长统一为整数毫秒",
        )
        _add_row(
            report,
            category="normalized_resource",
            session_id=session_id,
            field="resources[canonical_id,category]",
            values={
                label: tuple(
                    (resource.canonical_id, resource.category.value)
                    for resource in sorted(session_config.resources, key=lambda item: item.canonical_id)
                )
                for label, session_config in configs.items()
            },
            explanation="资源逻辑键与三类统一枚举一致",
        )
        _add_row(
            report,
            category="normalized_release",
            session_id=session_id,
            field="release_actions[order,action,resource]",
            values={
                label: tuple(
                    (release.order, release.action, release.resource_id)
                    for release in sorted(session_config.releases, key=lambda item: item.order)
                )
                for label, session_config in configs.items()
            },
            explanation="释放声明按声明顺序归一为统一动作和规范资源对象",
        )

        _add_row(
            report,
            category="schema_surface",
            session_id=session_id,
            field="native_session_id",
            values={label: session_config.native_session_id for label, session_config in configs.items()},
            normalized_values={label: session_id for label in labels},
            explanation="sid/sessionUuid/session.code 是不同 schema 的原生会话标识",
            surface=True,
        )
        _add_row(
            report,
            category="schema_surface",
            session_id=session_id,
            field="native_terminal_id",
            values={label: session_config.native_terminal_id for label, session_config in configs.items()},
            normalized_values={label: configs[label].terminal_id for label in labels},
            explanation="tid/terminalId/terminal.code 映射到同一规范终端",
            surface=True,
        )
        _add_row(
            report,
            category="schema_surface",
            session_id=session_id,
            field="lease_raw_declaration",
            values={label: session_config.raw_lease_display for label, session_config in configs.items()},
            normalized_values={label: f"{configs[label].lease_ms}ms" for label in labels},
            explanation="秒与毫秒字段命名和数值不同，换算后语义相同",
            surface=True,
        )
        _add_row(
            report,
            category="schema_surface",
            session_id=session_id,
            field="warning_raw_declaration",
            values={label: session_config.raw_warning_display for label, session_config in configs.items()},
            normalized_values={label: f"{configs[label].warning_ms}ms" for label in labels},
            explanation="预警时长的单位与嵌套结构不同，归一后相同",
            surface=True,
        )

        canonical_resource_ids = sorted(
            {resource.canonical_id for session_config in configs.values() for resource in session_config.resources}
        )
        for resource_id in canonical_resource_ids:
            raw_enums: dict[str, str] = {}
            raw_ids: dict[str, str] = {}
            normalized_categories: dict[str, str] = {}
            for label, session_config in configs.items():
                resource = next(item for item in session_config.resources if item.canonical_id == resource_id)
                raw_enums[label] = resource.schema_enum
                raw_ids[label] = resource.local_id
                normalized_categories[label] = resource.category.value
            _add_row(
                report,
                category="schema_surface",
                session_id=session_id,
                field=f"resource_enum:{resource_id}",
                values=raw_enums,
                normalized_values=normalized_categories,
                explanation="legacy kind、mixed enum 与 numeric type_code 均映射到统一资源类别",
                surface=True,
            )
            _add_row(
                report,
                category="schema_surface",
                session_id=session_id,
                field=f"resource_native_id:{resource_id}",
                values=raw_ids,
                normalized_values={label: resource_id for label in labels},
                explanation="各版本原生资源 ID 不同，通过逻辑键对齐到同一规范资源",
                surface=True,
            )

        for order in range(1, max(len(configs[label].releases) for label in labels) + 1):
            raw_actions: dict[str, str] = {}
            normalized_actions: dict[str, str] = {}
            for label, session_config in configs.items():
                release = next((item for item in session_config.releases if item.order == order), None)
                raw_actions[label] = release.raw_declaration if release else "<missing>"
                normalized_actions[label] = (
                    f"{release.action}->{release.resource_id}" if release else "<missing>"
                )
            _add_row(
                report,
                category="schema_surface",
                session_id=session_id,
                field=f"release_declaration_order_{order}",
                values=raw_actions,
                normalized_values=normalized_actions,
                explanation="字符串策略、对象动作和命令声明语法不同，归一为同一释放动作",
                surface=True,
            )

        trajectory_values = {
            run.label: _trace_signature(run.result, session_id) for run in runs
        }
        _add_row(
            report,
            category="behavior",
            session_id=session_id,
            field="state_trajectory",
            values=trajectory_values,
            explanation="比较状态类型、生效逻辑时刻、事件序号与前后状态",
        )
        attribution_values = {
            run.label: _attribution_signature(run.result, session_id) for run in runs
        }
        _add_row(
            report,
            category="behavior",
            session_id=session_id,
            field="timeout_attribution",
            values=attribution_values,
            explanation="比较超时原因码、到期时刻、触发序号和证据引用",
        )
        release_values = {
            run.label: _release_signature(run.result, session_id) for run in runs
        }
        _add_row(
            report,
            category="behavior",
            session_id=session_id,
            field="release_list",
            values=release_values,
            explanation="比较释放动作、对象、序号、实际释放/递减和归属快照",
        )

    for resource_id in sorted(base.result.resources):
        _add_row(
            report,
            category="resource_final",
            session_id=None,
            field=f"resource_final:{resource_id}",
            values={run.label: _resource_signature(run.result, resource_id) for run in runs},
            explanation="比较资源最终状态、活跃归属、最后变更序号与释放记录",
        )

    report.consistent = report.consistent and all(run.comparison.ok for run in runs)
    return report
