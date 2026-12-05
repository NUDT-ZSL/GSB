import tempfile
import unittest
from pathlib import Path

from aqcolumn.pipeline import build_report, execute_pipeline
from aqcolumn.storage import BookkeepingStore, verify_trace_against_memory


FILTER = (
    '{"op": "and", "nodes": ['
    '{"col": "site_id", "op": "ge", "value": 100},'
    '{"col": "concentration", "op": "le", "value": 0.3},'
    '{"col": "source", "op": "eq", "value": 1}]}'
)


class StorageAcceptanceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.tmp.name) / "books.db")
        self.result = execute_pipeline(
            expression_text=FILTER,
            batch_sizes=[17, 40, 73],
            db_path=self.db_path,
            seed=99,
            n_sites=3,
            n_pollutants=3,
            n_hours=12,
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_trace_bitmaps_match_memory_every_batch(self):
        with BookkeepingStore(self.db_path) as store:
            for run in self.result.batch_runs:
                for record in run.records:
                    self.assertTrue(
                        verify_trace_against_memory(
                            store,
                            self.result.run_id,
                            self.result.table,
                            run.batch_size,
                            record.batch_index,
                            memory_runs=self.result.batch_runs,
                        )
                    )

    def test_trace_filter_by_site_and_pollutant(self):
        with BookkeepingStore(self.db_path) as store:
            site_trace = store.trace_batch(
                self.result.run_id, batch_size=40, batch_index=0, site_id=101
            )
            pol_trace = store.trace_batch(
                self.result.run_id, batch_size=40, batch_index=0, pollutant=2
            )
        self.assertTrue(site_trace)
        self.assertTrue(pol_trace)
        self.assertEqual(
            [row.level_order for row in site_trace],
            list(range(len(self.result.planned))),
        )

    def test_batch_states_and_accounting_persisted(self):
        with BookkeepingStore(self.db_path) as store:
            counts = store.batch_state_counts(self.result.run_id, 17)
            accounting = store.conn.execute(
                "SELECT total_vector_bytes, n_batches FROM vector_accounting"
                " WHERE run_id = ? AND batch_size = 17",
                (self.result.run_id,),
            ).fetchone()
        self.assertTrue(counts)
        run_17 = next(run for run in self.result.batch_runs if run.batch_size == 17)
        self.assertEqual(accounting[0], run_17.total_vector_bytes)
        self.assertEqual(accounting[1], len(run_17.records))

    def test_report_carries_all_required_sections(self):
        report = build_report(self.result)
        for section in (
            "schema_versions",
            "initial_predicate",
            "cascade_levels",
            "batch_runs",
            "aggregations",
            "duplicate_backfill_batches",
            "backfill_inclusion",
        ):
            self.assertIn(section, report)
        self.assertTrue(report["cascade_matches_rowwise"])
        for run in report["batch_runs"]:
            self.assertEqual(
                run["materialized_selected_rows"], report["final_selected_rows"]
            )

    def test_null_dense_sample_keeps_three_valued_semantics(self):
        db_path = str(Path(self.tmp.name) / "null_dense.db")
        result = execute_pipeline(
            expression_text="concentration ge 0.01",
            batch_sizes=[23],
            db_path=db_path,
            seed=99,
            null_dense=True,
            n_sites=2,
            n_pollutants=2,
            n_hours=10,
        )
        null_outs = sum(level.null_eliminated for level in result.full_levels)
        self.assertGreater(null_outs, 0)
        self.assertEqual(
            list(result.final_rows), list(result.rowwise_rows)
        )
        self.assertTrue(
            all(
                record.state in {"empty", "all_selected", "none_selected", "partial"}
                for run in result.batch_runs
                for record in run.records
            )
        )


if __name__ == "__main__":
    unittest.main()
