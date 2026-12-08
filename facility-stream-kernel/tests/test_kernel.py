from __future__ import annotations

import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from stream_render_kernel.accounting import diff_fields, recompute_curve, to_jsonable
from stream_render_kernel.events import event_to_dict
from stream_render_kernel.generator import (
    DEFAULT_SEED,
    build_canonical_scenario,
    build_capacity_scenario,
)
from stream_render_kernel.json_scan import IncrementalUtf8
from stream_render_kernel.kernel import (
    CancelEvent,
    FragmentEvent,
    StreamingRenderKernel,
)
from stream_render_kernel.benchmark import run_benchmark
from stream_render_kernel.records import account_to_dict


class SequenceFactory:
    def __init__(self) -> None:
        self.event_seq = 0
        self.fragment_seq = 0
        self.cancel_seq = 0

    def fragment(
        self,
        call_id: str,
        index: int,
        stage: str,
        payload: bytes | str,
    ) -> FragmentEvent:
        if isinstance(payload, str):
            payload = payload.encode("utf-8")
        event = FragmentEvent(
            event_seq=self.event_seq,
            fragment_seq=self.fragment_seq,
            call_id=call_id,
            call_fragment_index=index,
            stage=stage,
            payload=payload,
        )
        self.event_seq += 1
        self.fragment_seq += 1
        return event

    def cancel(self, call_id: str) -> CancelEvent:
        event = CancelEvent(
            event_seq=self.event_seq,
            cancel_seq=self.cancel_seq,
            call_id=call_id,
        )
        self.event_seq += 1
        self.cancel_seq += 1
        return event


class KernelTests(unittest.TestCase):
    def test_utf8_sequence_split_across_fragments(self) -> None:
        decoder = IncrementalUtf8()
        chinese = "社区报修".encode("utf-8")
        self.assertEqual(decoder.feed(chinese[:2]), "")
        self.assertEqual(decoder.pending_bytes, 2)
        self.assertEqual(decoder.feed(chinese[2:5]), "社")
        self.assertEqual(decoder.feed(chinese[5:]), "区报修")
        self.assertEqual(decoder.pending_bytes, 0)

    def test_seeded_generator_is_deterministic_and_covers_four_classes(self) -> None:
        first = build_canonical_scenario(DEFAULT_SEED)
        second = build_canonical_scenario(DEFAULT_SEED)
        self.assertEqual(
            [event_to_dict(event) for event in first.events],
            [event_to_dict(event) for event in second.events],
        )
        self.assertEqual(
            [(plan.call_id, plan.category, plan.after_call_fragment_index, plan.depth) for plan in first.plans],
            [(plan.call_id, plan.category, plan.after_call_fragment_index, plan.depth) for plan in second.plans],
        )
        categories = {plan.category for plan in first.plans}
        self.assertEqual(
            categories,
            {
                "tool_name_middle",
                "arguments_middle",
                "nested_arguments_middle",
                "after_finish",
            },
        )
        self.assertGreaterEqual(len(first.plans), 8)

    def test_canonical_classification_release_and_reference(self) -> None:
        scenario = build_canonical_scenario(DEFAULT_SEED)
        kernel = StreamingRenderKernel(max_slots=16)
        for event in scenario.events:
            kernel.process_event(event)
        kernel.close()

        self.assertEqual(kernel.used_slots(), 0)
        self.assertEqual(kernel.live_buffer_bytes, 0)
        for plan in scenario.plans:
            record = next(
                item
                for item in kernel.cancellations
                if item.cancel_seq == plan.cancel_seq and item.call_id == plan.call_id
            )
            account = kernel.accounts[plan.call_id]
            release = kernel.releases[record.release_seq - 1]
            self.assertEqual(record.category, plan.category)
            self.assertEqual(record.after_fragment_seq, plan.after_fragment_seq)
            self.assertEqual(record.after_call_fragment_index, plan.after_call_fragment_index)
            self.assertEqual(record.depth, plan.depth)
            self.assertEqual(record.path, list(plan.path))
            self.assertEqual(release.blocks, account.rendered_fragment_count)
            self.assertEqual(release.bytes, account.rendered_bytes)
            self.assertEqual(
                release.bytes,
                sum(step.bytes for step in account.render_steps),
            )
            self.assertIsNone(account.slot)

        curve_report = recompute_curve(
            [to_jsonable(admission) for admission in kernel.admissions],
            [account_to_dict(account) for account in kernel.accounts.values()],
            [to_jsonable(release) for release in kernel.releases],
            [to_jsonable(point) for point in kernel.curve],
        )
        self.assertEqual(curve_report["mismatch_count"], 0, curve_report["mismatches"])

    def test_late_fragments_after_cancel_are_suppressed(self) -> None:
        factory = SequenceFactory()
        kernel = StreamingRenderKernel(max_slots=1)
        events = [
            factory.fragment("call-a", 0, "tool_name", "repair"),
            factory.fragment("call-a", 1, "arguments", '{"address":"幸福里"}'),
            factory.cancel("call-a"),
            factory.fragment("call-a", 2, "arguments", b"late-residue"),
            factory.fragment("call-b", 0, "tool_name", "booking"),
            factory.fragment("call-b", 1, "finish", b""),
            factory.cancel("call-b"),
        ]
        for event in events:
            kernel.process_event(event)
        kernel.close()

        call_a = kernel.accounts["call-a"]
        self.assertEqual(call_a.rendered_fragment_count, 2)
        self.assertEqual(call_a.rendered_bytes, len(b"repair") + len('{"address":"幸福里"}'.encode()))
        self.assertEqual(call_a.suppressed_fragments, 1)
        self.assertTrue(all(step.fragment_seq != 3 for step in call_a.render_steps))
        self.assertEqual(kernel.cancellations[0].category, "arguments_middle")

        call_b = kernel.accounts["call-b"]
        self.assertEqual(kernel.cancellations[1].category, "after_finish")
        self.assertEqual(call_b.rendered_fragment_count, 2)
        self.assertEqual(kernel.releases[-1].reason, "cancel_after_finish")
        self.assertEqual(kernel.used_slots(), 0)

        duplicate = CancelEvent(event_seq=100, cancel_seq=0, call_id="call-a")
        kernel.process_event(duplicate)
        self.assertEqual(len(kernel.cancellations), 2)
        self.assertEqual(len(kernel.releases), 2)

    def test_capacity_fifo_zero_inversions_and_timing(self) -> None:
        scenario = build_capacity_scenario()
        kernel = StreamingRenderKernel(max_slots=8)
        for event in scenario.events:
            kernel.process_event(event)
        kernel.close()

        self.assertEqual(len(kernel.accounts), 48)
        self.assertEqual(max(point.used_slots for point in kernel.curve), 8)
        self.assertEqual(max(point.queued_calls for point in kernel.curve), 40)
        arrival_order = []
        seen = set()
        for event in scenario.events:
            if event.__class__.__name__ == "FragmentEvent" and event.call_id not in seen:
                seen.add(event.call_id)
                arrival_order.append(event.call_id)
        admission_order = [item.call_id for item in kernel.admissions]
        self.assertEqual(admission_order, arrival_order)
        ranks = {call_id: index for index, call_id in enumerate(arrival_order)}
        inversions = sum(
            ranks[left] > ranks[right]
            for i, left in enumerate(admission_order)
            for right in admission_order[i + 1 :]
        )
        self.assertEqual(inversions, 0)
        self.assertEqual(kernel.used_slots(), 0)

        release_by_seq = {release.release_seq: release for release in kernel.releases}
        for admission in kernel.admissions:
            if admission.was_queued:
                release = release_by_seq[admission.trigger_release_seq]
                self.assertLessEqual(
                    admission.allocated_fragment_seq - release.fragment_seq,
                    1,
                )

    def test_pause_resume_bundle_matches_one_shot(self) -> None:
        scenario = build_canonical_scenario(DEFAULT_SEED)
        one_shot = StreamingRenderKernel(max_slots=16)
        for event in scenario.events:
            one_shot.process_event(event)
        one_shot.close()

        paused = StreamingRenderKernel(max_slots=16)
        split = len(scenario.events) // 2
        for event in scenario.events[:split]:
            paused.process_event(event)
        for event in scenario.events[split:]:
            paused.process_event(event)
        paused.close()

        differences = diff_fields(
            to_jsonable(one_shot.export_bundle()),
            to_jsonable(paused.export_bundle()),
        )
        self.assertEqual(differences, [])

    def test_benchmark_contract_200000_fragments(self) -> None:
        result = run_benchmark(fragment_count=200_000, call_count=8, max_slots=8)
        self.assertTrue(result["all_thresholds_passed"], result)
        self.assertGreaterEqual(result["throughput_fragments_per_second"], 8_000)
        self.assertLessEqual(result["max_single_fragment_process_ms"], 40)
        self.assertLessEqual(result["peak_rss_mib"], 192)


if __name__ == "__main__":
    unittest.main(verbosity=2)
