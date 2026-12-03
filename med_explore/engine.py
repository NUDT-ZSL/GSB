"""The offline matching and exploration engine."""

from __future__ import annotations

import hashlib
from datetime import date
from pathlib import Path
from typing import Any, Iterable, Mapping

from .config import ExplorationConfig
from .errors import KernelError, as_error
from .matching import (
    cold_start_prior,
    confidence_bound,
    ranking_score,
    rounded,
    topic_match,
)
from .models import (
    Resource,
    parse_date_input,
    parse_historical_exposure,
    parse_query,
    parse_resource,
)
from .store import ExplorationStore
from .topics import TopicLexicon


def _items(value: Any, plural_key: str) -> list[Any]:
    if isinstance(value, list):
        return value
    if isinstance(value, Mapping):
        items = value.get(plural_key)
        if isinstance(items, list):
            return items
    raise KernelError(
        "E_DATA_INVALID",
        f"输入必须为数组或含 {plural_key} 数组的对象",
    )


class ExplorationKernel:
    def __init__(
        self,
        config: ExplorationConfig | Mapping[str, Any] | None = None,
        db_path: str | Path = ":memory:",
    ) -> None:
        if isinstance(config, ExplorationConfig):
            self.config = config
        else:
            self.config = ExplorationConfig.from_mapping(config)
        self.lexicon = TopicLexicon(
            self.config.body_lexicon,
            self.config.sign_lexicon,
        )
        self.store = ExplorationStore(db_path)

    def close(self) -> None:
        self.store.close()

    def __enter__(self) -> "ExplorationKernel":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    # ------------------------------------------------------------------
    # Input loading
    # ------------------------------------------------------------------
    def register_resources(
        self,
        raw_resources: Iterable[Mapping[str, Any] | Resource],
    ) -> tuple[list[Resource], list[dict[str, Any]]]:
        valid: list[Resource] = []
        errors: list[dict[str, Any]] = []
        seen: set[str] = set()
        for index, raw in enumerate(raw_resources):
            try:
                if isinstance(raw, Resource):
                    resource = raw
                else:
                    resource = parse_resource(raw, self.lexicon, index)
                if resource.resource_id in seen:
                    raise KernelError(
                        "E_RESOURCE_DUPLICATE",
                        "resource_id 重复，跳过后续条目",
                        resource_id=resource.resource_id,
                        index=index,
                    )
                seen.add(resource.resource_id)
                valid.append(resource)
            except KernelError as exc:
                detail = exc.as_dict()
                detail["index"] = index
                detail["resource_id"] = (
                    raw.get("resource_id")
                    if isinstance(raw, Mapping) and isinstance(raw.get("resource_id"), str)
                    else detail.get("resource_id")
                )
                errors.append(detail)
            except Exception as exc:
                errors.append(
                    as_error(
                        "E_RESOURCE_INVALID",
                        f"资源条目无法解析: {exc}",
                        index=index,
                    )
                )

        self.store.sync_resources([resource.as_dict() for resource in valid])
        return valid, errors

    def import_historical_exposures(
        self,
        raw_exposures: Iterable[Mapping[str, Any]],
        valid_resource_ids: set[str],
        default_date: date | None,
    ) -> tuple[int, list[dict[str, Any]]]:
        imported = 0
        errors: list[dict[str, Any]] = []
        with self.store.transaction() as conn:
            for index, raw in enumerate(raw_exposures):
                try:
                    event = parse_historical_exposure(
                        raw,
                        valid_resource_ids,
                        default_date,
                        index,
                    )
                    # Count recognized records, including already-persisted
                    # duplicates, so a replay has the same public summary.
                    imported += 1
                    if self.store.event_exists(event["event_key"]):
                        continue
                    self.store.insert_event(event, conn=conn)
                except KernelError as exc:
                    detail = exc.as_dict()
                    detail["index"] = index
                    errors.append(detail)
                except Exception as exc:
                    errors.append(
                        as_error(
                            "E_EXPOSURE_INVALID",
                            f"曝光记录无法解析: {exc}",
                            index=index,
                        )
                    )
        return imported, errors

    # ------------------------------------------------------------------
    # Coverage
    # ------------------------------------------------------------------
    def coverage_state(self) -> dict[str, Any]:
        resources = self.store.get_resources()
        topics: dict[str, set[str]] = {}
        resource_themes: dict[str, list[str]] = {}
        for resource in resources:
            themes = list(resource["signs"])
            resource_themes[resource["resource_id"]] = themes
            for theme in themes:
                topics.setdefault(theme, set()).add(resource["resource_id"])

        covered: dict[str, set[str]] = {theme: set() for theme in topics}
        curve: dict[str, list[dict[str, Any]]] = {theme: [] for theme in topics}
        for event in self.store.iter_exposure_events():
            resource_id = event["resource_id"]
            if resource_id not in resource_themes:
                continue
            for theme in resource_themes[resource_id]:
                if resource_id in covered[theme]:
                    continue
                covered[theme].add(resource_id)
                total = len(topics[theme])
                curve[theme].append(
                    {
                        "event_id": event["event_id"],
                        "resource_id": resource_id,
                        "query_id": event["query_id"],
                        "query_date": event["query_date"],
                        "position": event["position"],
                        "covered_resources": len(covered[theme]),
                        "total_resources": total,
                        "coverage_ratio": rounded(len(covered[theme]) / total),
                    }
                )

        topic_state: dict[str, dict[str, Any]] = {}
        low_coverage: list[dict[str, Any]] = []
        for theme in sorted(topics):
            total = len(topics[theme])
            covered_count = len(covered[theme])
            ratio = rounded(covered_count / total) if total else 0.0
            gap = rounded(1.0 - ratio)
            entry = {
                "topic": theme,
                "total_resources": total,
                "covered_resources": covered_count,
                "uncovered_resources": total - covered_count,
                "coverage_ratio": ratio,
                "gap_ratio": gap,
                "below_minimum": ratio < self.config.min_coverage_ratio,
            }
            topic_state[theme] = entry
            if entry["below_minimum"]:
                low_coverage.append(entry)

        ordered_curves = [
            {
                "topic": theme,
                "points": curve[theme],
                "final_coverage_ratio": topic_state[theme]["coverage_ratio"],
            }
            for theme in sorted(topics)
        ]
        return {
            "topics": topic_state,
            "low_coverage_topics": low_coverage,
            "min_coverage_ratio": self.config.min_coverage_ratio,
            "coverage_curve": ordered_curves,
        }

    def coverage_curve(self) -> list[dict[str, Any]]:
        return self.coverage_state()["coverage_curve"]

    # ------------------------------------------------------------------
    # Query processing
    # ------------------------------------------------------------------
    def process_query(
        self,
        raw_query: Mapping[str, Any],
        resources: Iterable[Resource],
        default_date: date | None = None,
    ) -> dict[str, Any]:
        query_id = raw_query.get("query_id") if isinstance(raw_query, Mapping) else None
        try:
            query = parse_query(raw_query, self.lexicon, default_date)
        except KernelError as exc:
            return {
                "query_id": query_id,
                "status": "error",
                "errors": [exc.as_dict()],
            }

        decision_key = f"{query.query_date.isoformat()}:{query.query_id}"
        saved = self.store.get_decision(decision_key)
        if saved is not None:
            return saved

        budgets = self._budget_snapshot(query.query_date.isoformat())
        budget_before = budgets["remaining"]
        budget_remaining = budget_before

        resources = list(resources)
        stats = self.store.resource_stats()
        total_exposures = sum(item["exposure_count"] for item in stats.values())
        coverage = self.coverage_state()

        evaluations: list[dict[str, Any]] = []
        priors: list[dict[str, Any]] = []
        for resource in resources:
            match = topic_match(resource, query, self.config)
            counts = stats.get(
                resource.resource_id,
                {"exposure_count": 0, "click_count": 0},
            )
            prior = cold_start_prior(
                resource,
                query.query_date,
                counts["exposure_count"],
                self.config,
            )
            if prior is not None:
                priors.append(prior)
            rank = ranking_score(match["theme_match_score"], prior, self.config)
            conf = confidence_bound(counts["exposure_count"], total_exposures)

            topic_gaps = [
                coverage["topics"][sign]["gap_ratio"]
                for sign in match["matched_signs"]
                if sign in coverage["topics"]
            ]
            max_gap = max(topic_gaps, default=0.0)
            explore_eligible = bool(
                match["related"]
                and counts["exposure_count"] < self.config.sufficient_exposure_count
                and max_gap > 0
            )
            ucb_score = rounded(rank + self.config.ucb_weight * conf)
            exploration_score = rounded(
                ucb_score + self.config.coverage_gap_weight * max_gap
            )
            selection_score = (
                exploration_score
                if explore_eligible and budget_remaining > 0
                else rank
            )

            evaluations.append(
                {
                    "resource_id": resource.resource_id,
                    "title": resource.title,
                    "body_part": resource.body_part,
                    "signs": list(resource.signs),
                    "quality_score": rounded(resource.quality_score),
                    "uploaded_at": resource.uploaded_at.isoformat(),
                    "exposure_count": counts["exposure_count"],
                    "click_count": counts["click_count"],
                    "is_cold_start": prior is not None,
                    **match,
                    "prior": prior,
                    "rank_score": rank,
                    "confidence_bound": conf,
                    "ucb_score": ucb_score,
                    "coverage_gap": rounded(max_gap),
                    "exploration_eligible": explore_eligible,
                    "exploration_score": exploration_score,
                    "selection_score": rounded(selection_score),
                    "candidate_position": None,
                    "display_position": None,
                    "is_exploration": False,
                    "exploration_cost": 0.0,
                    "budget_after": None,
                }
            )

        display_candidates = [item for item in evaluations if item["related"]]
        display_candidates.sort(
            key=lambda item: (
                -item["selection_score"],
                -item["rank_score"],
                -item["theme_match_score"],
                -item["quality_score"],
                item["resource_id"],
            )
        )
        for position, item in enumerate(display_candidates, start=1):
            item["candidate_position"] = position

        display = display_candidates[: self.config.display_slots]
        for position, item in enumerate(display, start=1):
            is_exploration = bool(
                item["exploration_eligible"] and budget_remaining > 0
            )
            cost = 1.0 if is_exploration else 0.0
            if is_exploration:
                budget_remaining = max(0.0, budget_remaining - cost)
            item["display_position"] = position
            item["is_exploration"] = is_exploration
            item["exploration_cost"] = cost
            item["budget_after"] = rounded(budget_remaining)

        evaluations.sort(
            key=lambda item: (
                -item["rank_score"],
                -item["theme_match_score"],
                item["resource_id"],
            )
        )

        uncovered_signs = [
            sign
            for sign in query.signs
            if not any(sign in resource.signs for resource in resources)
        ]
        uncovered_bodies = [
            part
            for part in query.body_parts
            if not any(part == resource.body_part for resource in resources)
        ]
        for item in display:
            item["uncovered_query_topics"] = list(uncovered_signs)
            item["display_order"] = [entry["resource_id"] for entry in display]

        events: list[dict[str, Any]] = []
        for item in display:
            event_key = (
                f"kernel:{query.query_date.isoformat()}:{query.query_id}:"
                f"{item['display_position']}:{item['resource_id']}"
            )
            events.append(
                {
                    "event_key": event_key,
                    "source": "kernel",
                    "resource_id": item["resource_id"],
                    "query_id": query.query_id,
                    "query_date": query.query_date.isoformat(),
                    "position": item["display_position"],
                    "is_exploration": item["is_exploration"],
                    "cost": item["exploration_cost"],
                    "clicked": False,
                    "theme_tags": item["matched_signs"],
                    "score": item["rank_score"],
                    "selection_score": item["selection_score"],
                }
            )

        coverage_summary = {
            "low_coverage_topics": coverage["low_coverage_topics"],
            "topics": coverage["topics"],
        }
        result = {
            "query_id": query.query_id,
            "query_date": query.query_date.isoformat(),
            "status": "ok",
            "query_text": query.text,
            "body_part": query.body_parts[0],
            "body_parts": list(query.body_parts),
            "signs": list(query.signs),
            "mentions": list(query.mentions),
            "uncovered_query_topics": uncovered_signs,
            "uncovered_body_parts": uncovered_bodies,
            "resources": evaluations,
            "display_candidates": display_candidates,
            "prior_adjusted_resources": priors,
            "display": display,
            "display_order": [item["resource_id"] for item in display],
            "budget_total": budgets["total"],
            "budget_before": rounded(budget_before),
            "remaining_budget": rounded(budget_remaining),
            "exploration_slots_spent": len(
                [item for item in display if item["is_exploration"]]
            ),
            "budget_exhausted": budget_remaining <= 0,
            "coverage_before": coverage_summary,
            "errors": [],
        }

        self.store.save_decision(
            decision_key,
            {
                "query_id": query.query_id,
                "query_date": query.query_date.isoformat(),
                "query_text": query.text,
                "budget_total": budgets["total"],
            },
            result,
            events,
        )
        return result

    def _budget_snapshot(self, query_date: str) -> dict[str, Any]:
        spent = self.store.daily_spent(query_date)
        total = self.config.daily_exploration_budget
        return {
            "query_date": query_date,
            "total": total,
            "spent": rounded(spent),
            "remaining": rounded(max(0.0, total - spent)),
        }

    def remaining_budget(self, query_date: str | date) -> float:
        date_string = (
            query_date.isoformat() if isinstance(query_date, date) else str(query_date)
        )
        return self._budget_snapshot(date_string)["remaining"]

    # ------------------------------------------------------------------
    # Attribution
    # ------------------------------------------------------------------
    def attribute_neglected_resources(
        self,
        query_dates: Iterable[str] | None = None,
    ) -> dict[str, Any]:
        decisions = self.store.list_decisions(query_dates)
        ok_decisions = [
            decision for decision in decisions if decision["result"].get("status") == "ok"
        ]
        resources = self.store.get_resources()
        stats = self.store.resource_stats()
        coverage = self.coverage_state()["topics"]

        records: list[dict[str, Any]] = []
        theme_hints: dict[str, set[str]] = {}
        for resource in resources:
            resource_id = resource["resource_id"]
            counts = stats.get(resource_id, {"exposure_count": 0, "click_count": 0})
            if counts["exposure_count"] > self.config.neglect_exposure_threshold:
                continue
            if counts["click_count"] > 0:
                continue

            best = None
            best_decision = None
            for decision in ok_decisions:
                result = decision["result"]
                for evaluation in result.get("resources", []):
                    if evaluation.get("resource_id") != resource_id:
                        continue
                    if best is None or (
                        evaluation.get("theme_match_score", 0.0),
                        evaluation.get("rank_score", 0.0),
                    ) > (
                        best.get("theme_match_score", 0.0),
                        best.get("rank_score", 0.0),
                    ):
                        best = evaluation
                        best_decision = decision

            history = self.store.exposure_history(resource_id=resource_id)
            best_query_event = None
            if best_decision is not None:
                matching_events = [
                    event
                    for event in history
                    if event["query_id"] == best_decision["query_id"]
                ]
                if matching_events:
                    best_query_event = matching_events[0]

            best_score = float(best.get("theme_match_score", 0.0)) if best else 0.0
            best_rank = float(best.get("rank_score", 0.0)) if best else 0.0
            relevant = bool(
                best
                and best.get("related")
                and best_score >= self.config.relevance_floor
            )

            if not relevant:
                category = "low_topic_match"
                reason = "资源与已记录查询的主题匹配分低于相关度门槛"
                position = best.get("display_position") if best else None
                position_type = "exposure" if position is not None else "none"
                if best_query_event is not None:
                    position = best_query_event["position"]
                    position_type = "exposure"
                hint_action = "supplement_annotations"
            elif counts["exposure_count"] == 0:
                budget_after = (
                    float(best_decision["result"].get("remaining_budget", 0.0))
                    if best_decision is not None
                    else 0.0
                )
                if budget_after <= 0:
                    category = "budget_limited"
                    reason = "资源与请求相关，但对应查询日的探索预算已耗尽"
                    position = None
                    position_type = "none"
                    hint_action = "increase_budget"
                else:
                    category = "low_position"
                    reason = "资源未进入展示位，候选展示排序靠后"
                    position = best.get("candidate_position") if best else None
                    position_type = "candidate"
                    hint_action = "improve_position"
            else:
                category = "low_position"
                chosen_event = best_query_event or (history[-1] if history else None)
                if chosen_event is not None:
                    position = chosen_event["position"]
                    position_type = "exposure"
                else:
                    position = best.get("candidate_position") if best else None
                    position_type = "candidate"
                position_beyond = bool(
                    position is not None
                    and position > self.config.low_position_threshold
                )
                if position_beyond:
                    reason = "资源曝光次数很少且从未点击，曝光位置超出高可见区间"
                else:
                    reason = "资源虽有少量曝光但从未点击，未形成有效曝光转化"
                hint_action = "improve_position"

            chosen_event = best_query_event
            if chosen_event is None and history:
                chosen_event = history[-1]
            evidence: dict[str, Any] = {
                "category": category,
                "reason": reason,
                "query_id": best_decision["query_id"] if best_decision else "",
                "query_date": best_decision["query_date"] if best_decision else "",
                "best_match_score": rounded(best_score),
                "best_rank_score": rounded(best_rank),
                "position": position,
                "position_type": position_type,
                "position_query_id": (
                    chosen_event["query_id"] if chosen_event is not None else ""
                ),
                "position_query_date": (
                    chosen_event["query_date"] if chosen_event is not None else ""
                ),
                "position_event_score": (
                    chosen_event.get("score") if chosen_event is not None else None
                ),
                "position_over_threshold": (
                    bool(position > self.config.low_position_threshold)
                    if position is not None
                    else False
                ),
                "low_position_threshold": self.config.low_position_threshold,
                "budget_before": (
                    best_decision["result"].get("budget_before")
                    if best_decision
                    else None
                ),
                "budget_after": (
                    best_decision["result"].get("remaining_budget")
                    if best_decision
                    else None
                ),
                "matched_signs": best.get("matched_signs", []) if best else [],
                "history_events": history,
            }

            themes = list(resource["signs"])
            if best:
                themes = list(best.get("matched_signs", [])) or themes
            hints = []
            for theme in themes:
                theme_hints.setdefault(theme, set()).add(hint_action)
                hints.append(
                    {
                        "topic": theme,
                        "action": hint_action,
                        "coverage_gap": (
                            coverage.get(theme, {}).get("gap_ratio") if coverage else None
                        ),
                    }
                )

            record = {
                "resource_id": resource_id,
                "body_part": resource["body_part"],
                "signs": resource["signs"],
                "category": category,
                "reason": reason,
                "query_id": best_decision["query_id"] if best_decision else "",
                "query_date": best_decision["query_date"] if best_decision else "",
                "match_score": rounded(best_score),
                "rank_score": rounded(best_rank),
                "position": position,
                "position_type": position_type,
                "position_query_id": (
                    chosen_event["query_id"] if chosen_event is not None else ""
                ),
                "position_query_date": (
                    chosen_event["query_date"] if chosen_event is not None else ""
                ),
                "position_event_score": (
                    chosen_event.get("score") if chosen_event is not None else None
                ),
                "exposure_count": counts["exposure_count"],
                "click_count": counts["click_count"],
                "evidence": evidence,
                "hints": hints,
            }
            records.append(record)

        records.sort(key=lambda item: (item["category"], item["resource_id"]))
        summary = {
            "budget_limited": sum(
                1 for item in records if item["category"] == "budget_limited"
            ),
            "low_topic_match": sum(
                1 for item in records if item["category"] == "low_topic_match"
            ),
            "low_position": sum(
                1 for item in records if item["category"] == "low_position"
            ),
            "total": len(records),
        }
        hints_by_topic = [
            {
                "topic": theme,
                "actions": sorted(actions),
                "coverage": coverage.get(theme),
            }
            for theme, actions in sorted(theme_hints.items())
        ]

        decision_keys = self.store.decision_keys(query_dates)
        run_seed = "|".join(decision_keys)
        run_key = "attribution:" + hashlib.sha256(
            run_seed.encode("utf-8")
        ).hexdigest()[:32]
        self.store.save_attribution_run(run_key, records)
        return {
            "run_key": run_key,
            "neglect_exposure_threshold": self.config.neglect_exposure_threshold,
            "records": records,
            "summary": summary,
            "theme_hints": hints_by_topic,
        }

    # ------------------------------------------------------------------
    # Batch entry point and history
    # ------------------------------------------------------------------
    def run_batch(
        self,
        resources: Any,
        queries: Any,
        initial_exposures: Any = None,
        default_date: date | str | None = None,
    ) -> dict[str, Any]:
        default_day = (
            parse_date_input(default_date, "default_date")
            if default_date is not None
            else None
        )
        resource_items = _items(resources, "resources")
        query_items = _items(queries, "queries")
        valid_resources, resource_errors = self.register_resources(resource_items)

        exposure_errors: list[dict[str, Any]] = []
        imported_exposures = 0
        if initial_exposures is not None:
            exposure_items = _items(initial_exposures, "exposures")
            imported_exposures, exposure_errors = self.import_historical_exposures(
                exposure_items,
                {resource.resource_id for resource in valid_resources}
                | {resource["resource_id"] for resource in self.store.get_resources()},
                default_day,
            )

        results: list[dict[str, Any]] = []
        for raw_query in query_items:
            results.append(
                self.process_query(raw_query, valid_resources, default_day)
            )

        query_dates = sorted(
            {
                result["query_date"]
                for result in results
                if result.get("status") == "ok"
            }
        )
        if default_day is not None:
            query_dates = sorted(set(query_dates) | {default_day.isoformat()})

        attribution = self.attribute_neglected_resources(query_dates)
        coverage = self.coverage_state()
        daily_budgets = [
            self._budget_snapshot(day) for day in query_dates
        ]

        return {
            "status": "ok",
            "config": self.config.as_public_dict(),
            "imported_historical_exposures": imported_exposures,
            "skipped_resources": resource_errors,
            "exposure_errors": exposure_errors,
            "resource_errors": resource_errors + exposure_errors,
            "queries": results,
            "daily_budgets": daily_budgets,
            "coverage": coverage,
            "coverage_curve": coverage["coverage_curve"],
            "low_coverage_topics": coverage["low_coverage_topics"],
            "attribution": attribution,
        }

    def exposure_history(
        self,
        query_date: str | date | None = None,
        resource_id: str | None = None,
    ) -> list[dict[str, Any]]:
        date_string = (
            query_date.isoformat()
            if isinstance(query_date, date)
            else str(query_date) if query_date is not None else None
        )
        return self.store.exposure_history(date_string, resource_id)

    def record_click(
        self,
        query_id: str,
        resource_id: str,
        position: int | None = None,
    ) -> bool:
        return self.store.record_click(query_id, resource_id, position)
