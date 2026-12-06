import unittest

from railcodec.dynamic_table import DynamicTable, TableContext


def context(side="encoder", message_id="M1"):
    return TableContext(
        side=side,
        station_code="S1",
        message_id=message_id,
        message_index=0,
        station_message_index=1,
        field_path=f"{message_id}.field",
    )


class DynamicTableTests(unittest.TestCase):
    def test_fifo_eviction_and_relative_index_reindex(self):
        table = DynamicTable(
            side="encoder",
            capacity=60,
            max_capacity=60,
            hot_field_names=("a",),
        )
        table.insert("a", "A" * 19, context())
        table.insert("b", "B" * 19, context())
        table.insert("c", "C" * 19, context())

        snapshot = table.snapshot()
        self.assertEqual(snapshot["used_bytes"], 60)
        self.assertEqual(snapshot["insert_count"], 3)
        self.assertEqual(
            [(entry["name"], entry["relative_index"]) for entry in snapshot["entries_oldest_to_newest"]],
            [("a", 2), ("b", 1), ("c", 0)],
        )

        table.insert("d", "D" * 19, context("encoder", "M2"))
        snapshot = table.snapshot()
        self.assertEqual(snapshot["used_bytes"], 60)
        self.assertEqual(snapshot["insert_count"], 4)
        self.assertEqual(
            [(entry["name"], entry["relative_index"]) for entry in snapshot["entries_oldest_to_newest"]],
            [("b", 2), ("c", 1), ("d", 0)],
        )
        self.assertEqual(len(table.eviction_events), 1)
        eviction = table.eviction_events[0]
        self.assertEqual(eviction["entry_name"], "a")
        self.assertEqual(eviction["entry_insert_count"], 1)
        self.assertEqual(eviction["making_room_for"]["name"], "d")
        self.assertEqual(eviction["attribution"]["category"], "insertion_pressure")

    def test_capacity_reduction_evicts_oldest_first(self):
        table = DynamicTable(
            side="decoder",
            capacity=60,
            max_capacity=60,
            hot_field_names=(),
        )
        table.insert("a", "A" * 19, context("decoder"))
        table.insert("b", "B" * 19, context("decoder"))
        table.insert("c", "C" * 19, context("decoder"))
        table.set_capacity(20, context("decoder", "M2"))
        self.assertEqual(
            [entry.name for entry in table.entries],
            ["c"],
        )
        self.assertEqual(len(table.eviction_events), 2)
        self.assertEqual(
            [event["entry_name"] for event in table.eviction_events],
            ["a", "b"],
        )
        self.assertTrue(
            all(
                event["reason"] == "capacity_reduced"
                and event["attribution"]["category"] == "capacity_shortage"
                for event in table.eviction_events
            )
        )

    def test_oversized_decoder_instruction_keeps_ordinal_gap(self):
        table = DynamicTable(
            side="decoder",
            capacity=40,
            max_capacity=40,
            hot_field_names=(),
        )
        entry, reason = table.insert(
            "wide-name",
            "X" * 60,
            context("decoder"),
            absolute_index=0,
        )
        self.assertIsNone(entry)
        self.assertEqual(reason, "entry_exceeds_capacity")
        self.assertEqual(table.insert_count, 1)
        self.assertEqual(table.lookup_relative(0).reason, "entry_not_inserted_by_decoder")


if __name__ == "__main__":
    unittest.main()
