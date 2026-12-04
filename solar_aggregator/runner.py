"""Scenario execution, independent verification and checkpoint orchestration."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .canonical import scenario_fingerprint
from .checkpoint import CheckpointStore
from .config import ScenarioConfig, load_scenario
from .engine import SimulationEngine, SimulationResult
from .oracle import verify_result
from .reporting import write_run_artifacts
from .validation import load_events


@dataclass
class PreparedScenario:
    config: ScenarioConfig
    events_path: Path
    fingerprint: str
    events: list[Any]
    rejected: list[dict[str, Any]]


@dataclass
class ExecutionOutcome:
    result: SimulationResult | None
    oracle_report: dict[str, Any] | None
    manifest: dict[str, Any] | None
    checkpoint_generation: int
    stopped_at_tick: int | None


def prepare_scenario(scenario_dir: str | Path) -> PreparedScenario:
    config, events_path = load_scenario(scenario_dir)
    events, rejected = load_events(events_path, config)
    fingerprint = scenario_fingerprint(config.source_path, events_path)
    return PreparedScenario(
        config=config,
        events_path=events_path,
        fingerprint=fingerprint,
        events=events,
        rejected=rejected,
    )


def execute_scenario(
    scenario_dir: str | Path,
    *,
    output_dir: str | Path | None = None,
    checkpoint_path: str | Path | None = None,
    checkpoint_every: int = 0,
    stop_at_tick: int | None = None,
    resume: bool = False,
) -> ExecutionOutcome:
    prepared = prepare_scenario(scenario_dir)
    config = prepared.config
    if stop_at_tick is not None:
        if stop_at_tick < 0 or stop_at_tick >= config.horizon_ticks:
            raise ValueError(
                f"stop_at_tick must be in [0, {config.horizon_ticks - 1}]"
            )
        if checkpoint_path is None:
            raise ValueError("stop_at_tick requires a checkpoint_path")
    if checkpoint_every < 0:
        raise ValueError("checkpoint_every must be >= 0")

    checkpoint_store = CheckpointStore(checkpoint_path) if checkpoint_path else None
    generation = 0
    checkpoint_state: dict[str, Any] | None = None
    if resume:
        if checkpoint_store is None:
            raise ValueError("resume requires a checkpoint_path")
        checkpoint_state = checkpoint_store.load(
            expected_scenario_fingerprint=prepared.fingerprint
        )
        generation = int(checkpoint_state["generation"])

    engine = SimulationEngine(
        config,
        prepared.events,
        prepared.rejected,
        checkpoint_state=checkpoint_state,
    )
    target_exclusive = (
        config.horizon_ticks
        if stop_at_tick is None
        else stop_at_tick + 1
    )
    if target_exclusive < engine.next_tick:
        raise ValueError(
            f"requested stop tick precedes checkpoint progress ({engine.next_tick})"
        )

    if checkpoint_store is not None and checkpoint_every > 0:
        while engine.next_tick < target_exclusive:
            next_exclusive = min(
                target_exclusive, engine.next_tick + checkpoint_every
            )
            engine.advance_to(next_exclusive)
            generation = checkpoint_store.save(
                engine.snapshot(),
                expected_generation=generation,
                scenario_fingerprint=prepared.fingerprint,
            )
    else:
        engine.advance_to(target_exclusive)
        if checkpoint_store is not None:
            generation = checkpoint_store.save(
                engine.snapshot(),
                expected_generation=generation,
                scenario_fingerprint=prepared.fingerprint,
            )

    if engine.next_tick < config.horizon_ticks:
        return ExecutionOutcome(
            result=None,
            oracle_report=None,
            manifest=None,
            checkpoint_generation=generation,
            stopped_at_tick=engine.next_tick - 1,
        )

    result = engine.result()
    oracle_report = verify_result(config, prepared.events, result)
    manifest = None
    if output_dir is not None:
        manifest = write_run_artifacts(
            result,
            output_dir,
            scenario_fingerprint=prepared.fingerprint,
            oracle_report=oracle_report,
        )
    return ExecutionOutcome(
        result=result,
        oracle_report=oracle_report,
        manifest=manifest,
        checkpoint_generation=generation,
        stopped_at_tick=None,
    )

