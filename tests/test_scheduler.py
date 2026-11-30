import sqlite3
import tempfile
import unittest
from datetime import date, datetime, time, timedelta
from pathlib import Path

from duty_scheduler.db import (
    fetch_result,
    initialize_database,
    query_view,
    save_result,
)
from duty_scheduler.incremental import (
    affected_scope,
    apply_changes,
    compare_plans,
)
from duty_scheduler.models import Config, Problem, Shift, Staff, TimeWindow
from duty_scheduler.reports import (
    build_result,
    fatigue_analysis,
)
from duty_scheduler.solver import Scheduler, brute_force_solve


def staff(staff_id, skills, level="L1", max_nights=None):
    return Staff(
        id=staff_id,
        name=staff_id,
        skills=frozenset(skills),
        level=level,
        max_consecutive_nights=max_nights,
    )


def shift(
    shift_id,
    day,
    start_hour,
    end_hour,
    required_skills,
    required_people=1,
    shift_type="early",
    is_night=False,
    end_next_day=False,
):
    start = datetime.combine(day, time(start_hour, 0))
    end_day = day + timedelta(days=1) if end_next_day or end_hour <= start_hour else day
    end = datetime.combine(end_day, time(end_hour, 0))
    return Shift(
        id=shift_id,
        day=day,
        shift_type=shift_type,
        label=shift_type,
        start=start,
        end=end,
        required_people=required_people,
        required_skills=required_skills,
        is_night=is_night,
    )


def problem(staff_records, shifts, config=None):
    config = config or Config(660, 3)
    windows = {
        person.id: [
            TimeWindow(datetime(2026, 12, 1, 0, 0), datetime(2026, 12, 10, 0, 0))
        ]
        for person in staff_records
    }
    return Problem(
        staff={person.id: person for person in staff_records},
        shifts=shifts,
        availability=windows,
        config=config,
    )


class SchedulingAcceptanceTests(unittest.TestCase):
    def test_skill_coverage_daily_rest_and_night_constraints(self):
        people = [
            staff("A", ["payment_callback"]),
            staff("B", ["dispatch_engine"], level="L2"),
            staff("C", ["payment_callback", "dispatch_engine"], level="L2"),
            staff("D", ["dispatch_engine", "gps_anomaly"]),
        ]
        day1 = date(2026, 12, 1)
        day2 = date(2026, 12, 2)
        shifts = [
            shift(
                "d1-early",
                day1,
                6,
                14,
                {"payment_callback": 1, "dispatch_engine": 1},
                required_people=2,
            ),
            shift(
                "d1-night",
                day1,
                22,
                6,
                {"dispatch_engine": 1, "gps_anomaly": 1},
                required_people=2,
                shift_type="night",
                is_night=True,
                end_next_day=True,
            ),
            shift(
                "d2-early",
                day2,
                6,
                14,
                {"payment_callback": 1, "dispatch_engine": 1},
                required_people=2,
            ),
        ]
        sample = problem(people, shifts)
        scheduler = Scheduler(sample)
        assignments, trace = scheduler.solve()
        objective = scheduler.objective(assignments)

        self.assertEqual(objective.skill_gap, 0)
        self.assertEqual(objective.headcount_gap, 0)
        self.assertTrue(scheduler.is_valid(assignments))
        self.assertFalse(fatigue_analysis(sample, assignments)["violations"])

    def test_fatigue_warnings_include_type_shifts_and_remaining_interval(self):
        days = [date(2026, 12, 1) + timedelta(days=index) for index in range(5)]
        night_shifts = [
            shift(
                f"night-{index + 1}",
                day,
                22,
                6,
                {"dispatch_engine": 1},
                shift_type="night",
                is_night=True,
                end_next_day=True,
            )
            for index, day in enumerate(days[:4])
        ]
        early = shift(
            "early-5",
            days[4],
            6,
            14,
            {"dispatch_engine": 1},
        )
        sample = problem(
            [
                staff("A", ["dispatch_engine"]),
                staff("B", ["dispatch_engine"]),
            ],
            night_shifts + [early],
            Config(660, 2),
        )
        assignments = {
            "night-1": ["A"],
            "night-2": ["A"],
            "night-3": ["A"],
            "night-4": ["A"],
            "early-5": ["A"],
        }
        report = fatigue_analysis(sample, assignments)

        self.assertFalse(report["compliant"])
        rest_warning = next(
            item for item in report["violations"] if item["type"] == "rest_interval"
        )
        night_warning = next(
            item for item in report["violations"] if item["type"] == "night_streak"
        )
        self.assertEqual(rest_warning["shift_ids"], ["night-4", "early-5"])
        self.assertEqual(rest_warning["remaining_interval_minutes"], 0)
        self.assertEqual(night_warning["night_streak_length"], 4)
        self.assertEqual(night_warning["max_consecutive_nights"], 2)
        self.assertEqual(
            night_warning["shift_ids"],
            ["night-1", "night-2", "night-3", "night-4"],
        )

    def test_brute_force_confirms_coverage_gap_lower_bound(self):
        people = [
            staff("A", ["payment_callback"]),
            staff("B", ["dispatch_engine"]),
            staff("C", ["payment_callback", "dynamic_pricing"]),
        ]
        day = date(2026, 12, 1)
        shifts = [
            shift(
                "early",
                day,
                6,
                14,
                {"payment_callback": 1, "dynamic_pricing": 1},
            ),
            shift(
                "evening",
                day,
                14,
                22,
                {"dispatch_engine": 1, "gps_anomaly": 1},
            ),
        ]
        sample = problem(people, shifts)
        scheduler = Scheduler(sample)
        assignments, trace = scheduler.solve()
        objective = scheduler.objective(assignments)
        brute = brute_force_solve(sample)

        self.assertEqual(objective.skill_gap, brute.objective.skill_gap)
        self.assertLessEqual(objective.rank(), brute.objective.rank())
        self.assertEqual(brute.objective.skill_gap, 1)
        self.assertGreater(brute.states_explored, 0)

    def test_incremental_recomputes_only_direct_and_shared_person_shifts(self):
        people = [
            staff("A", ["ops"]),
            staff("B", ["ops"]),
            staff("C", ["ops"]),
            staff("D", ["ops"]),
        ]
        days = [date(2026, 12, 1) + timedelta(days=index) for index in range(4)]
        shifts = [
            shift(f"shift-{index + 1}", day, 6, 14, {"ops": 1})
            for index, day in enumerate(days)
        ]
        sample = problem(people, shifts)
        scheduler = Scheduler(sample)
        previous = {
            "shift-1": ["A"],
            "shift-2": ["A"],
            "shift-3": ["B"],
            "shift-4": ["C"],
        }
        before_objective = scheduler.objective(previous)
        changes = {
            "label": "A 第一天请假",
            "leaves": [
                {
                    "staff_id": "A",
                    "start": "2026-12-01T00:00:00",
                    "end": "2026-12-02T00:00:00",
                }
            ],
            "shift_updates": [],
        }
        updated, changed = apply_changes(sample, changes)
        updated_scheduler = Scheduler(updated)
        direct, affected, reasons = affected_scope(
            updated_scheduler, previous, changed
        )

        self.assertEqual(direct, {"shift-1"})
        self.assertEqual(affected, {"shift-1", "shift-2"})
        assignments, trace = updated_scheduler.solve(
            initial_assignments=previous, shift_ids=affected
        )
        after_objective = updated_scheduler.objective(assignments)
        self.assertEqual(assignments["shift-3"], ["B"])
        self.assertEqual(assignments["shift-4"], ["C"])
        self.assertTrue(updated_scheduler.is_valid(assignments))
        self.assertEqual(
            updated_scheduler.shift_skill_gap(updated.get_shift("shift-1"), assignments["shift-1"]),
            0,
        )
        result = build_result(
            updated,
            assignments,
            after_objective,
            trace,
            "replan",
            replanned_shift_ids=affected,
        )
        self.assertEqual(len(result["coverage_check"]), 4)
        self.assertTrue(
            all(
                row["replanned"] == (row["shift_id"] in affected)
                for row in result["coverage_check"]
            )
        )
        comparison = compare_plans(
            sample,
            updated,
            previous,
            assignments,
            before_objective,
            after_objective,
            direct,
            affected,
            changed,
            reasons,
        )
        self.assertEqual(comparison["affected_shift_ids"], ["shift-1", "shift-2"])
        self.assertEqual(comparison["before"]["total_coverage_gap"], 0)
        self.assertEqual(comparison["after"]["total_coverage_gap"], 0)

    def test_sqlite_roundtrip_keeps_plan_coverage_load_and_fatigue(self):
        days = [date(2026, 12, 1) + timedelta(days=index) for index in range(5)]
        night_shifts = [
            shift(
                f"night-{index + 1}",
                day,
                22,
                6,
                {"dispatch_engine": 1},
                shift_type="night",
                is_night=True,
                end_next_day=True,
            )
            for index, day in enumerate(days[:4])
        ]
        early = shift("early-5", days[4], 6, 14, {"dispatch_engine": 1})
        sample = problem(
            [
                staff("A", ["dispatch_engine"]),
                staff("B", ["dispatch_engine"]),
            ],
            night_shifts + [early],
            Config(660, 2),
        )
        scheduler = Scheduler(sample)
        assignments = {
            "night-1": ["A"],
            "night-2": ["A"],
            "night-3": ["A"],
            "night-4": ["A"],
            "early-5": ["A"],
        }
        objective = scheduler.objective(assignments)
        trace = scheduler.local_search(assignments, max_iterations=0)[1]
        result = build_result(sample, assignments, objective, trace, "solve")

        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / "schedule.db"
            initialize_database(db_path)
            connection = sqlite3.connect(db_path)
            try:
                run_id = save_result(connection, result)
            finally:
                connection.close()

            stored = fetch_result(db_path, run_id)
            self.assertEqual(stored["objective"], result["objective"])
            self.assertEqual(stored["database_record"]["run_id"], run_id)
            self.assertEqual(len(stored["schedule"]), 5)
            self.assertEqual(
                len(query_view(db_path, "coverage", run_id)["data"]), 5
            )

            connection = sqlite3.connect(db_path)
            try:
                assignment_count = connection.execute(
                    "SELECT COUNT(*) FROM assignments WHERE run_id = ?",
                    (run_id,),
                ).fetchone()[0]
                fatigue_count = connection.execute(
                    "SELECT COUNT(*) FROM fatigue_risks WHERE run_id = ?",
                    (run_id,),
                ).fetchone()[0]
            finally:
                connection.close()
            self.assertEqual(assignment_count, 5)
            self.assertGreaterEqual(fatigue_count, 2)


if __name__ == "__main__":
    unittest.main()
