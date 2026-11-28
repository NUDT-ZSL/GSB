import hashlib
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from payclear_inspect import generator, manifest, report, store
from payclear_inspect.crc32c import crc32c


class EndToEndTest(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="payclear-e2e-")
        self.seed = 20261129
        self.batch_id = "batch_seed%d" % self.seed

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def _generate(self):
        return generator.generate(
            seed=self.seed, root=self.root, batch_id=self.batch_id
        )

    def _pristine_bytes(self, manifest_doc, file_name):
        """不依赖备份文件本身，用生成器逻辑独立重建原始字节。"""
        from payclear_inspect.rng import DeterministicRNG

        entry = next(
            item for item in manifest_doc["files"]
            if item["file_name"] == file_name
        )
        rng = DeterministicRNG(self.seed).child("content:" + file_name)
        blocks = []
        for block_index in range(entry["block_count"]):
            size = (
                entry["last_block_size"]
                if block_index == entry["block_count"] - 1
                else entry["block_size"]
            )
            blocks.append(rng.bytes(size))
        return b"".join(blocks), entry

    def test_generator_is_deterministic(self):
        first_doc, first_plan, _ = self._generate()
        first_files = _snapshot_tree(
            manifest.backup_dir(self.root, self.batch_id)
        )
        shutil.rmtree(self.root)
        os.makedirs(self.root)
        second_doc, second_plan, _ = self._generate()
        second_files = _snapshot_tree(
            manifest.backup_dir(self.root, self.batch_id)
        )
        self.assertEqual(first_doc, second_doc)
        self.assertEqual(first_plan, second_plan)
        self.assertEqual(first_files, second_files)

    def test_corruption_plan_matches_detected_blocks(self):
        manifest_doc, plan_doc, _ = self._generate()
        records, _, _ = store.run_batch(
            manifest_doc, self.root, self.batch_id
        )
        plan_by_file = {
            item["file_name"]: item for item in plan_doc["files"]
        }
        for record in records:
            plan = plan_by_file[record["file_name"]]
            detected = {
                block["block_index"]
                for block in record["inspection"]["corrupted_blocks"]
            }
            injected = {
                item["block_index"] for item in plan["bitflip_blocks"]
            }
            self.assertEqual(detected, injected)
            for injected_block in plan["bitflip_blocks"]:
                expected_block_offset = (
                    injected_block["block_index"]
                    * next(
                        item for item in manifest_doc["files"]
                        if item["file_name"] == record["file_name"]
                    )["block_size"]
                )
                self.assertIn(
                    expected_block_offset,
                    [
                        block["byte_offset"]
                        for block in
                        record["inspection"]["corrupted_blocks"]
                    ],
                )

    def test_length_mismatch_skips_block_comparison(self):
        manifest_doc, _, _ = self._generate()
        entry = next(
            item for item in manifest_doc["files"]
            if item["file_name"] == "pay007.ec.truncated.dat"
        )
        inspection = __import__(
            "payclear_inspect.inspector", fromlist=["inspect_file"]
        ).inspect_file(entry, self.root, self.batch_id)
        self.assertEqual(inspection["status"], manifest.STATUS_LENGTH_MISMATCH)
        self.assertEqual(inspection["corrupted_blocks"], [])
        self.assertEqual(inspection["actual_length"],
                         entry["length"] - entry["block_size"])

    def test_recovered_files_byte_identical_to_pristine(self):
        manifest_doc, _, _ = self._generate()
        store.run_batch(manifest_doc, self.root, self.batch_id)
        _, records = store.load_all_records(self.root, self.batch_id)
        for record in records:
            if record["repair"]["outcome"] != manifest.OUTCOME_FULLY_RECOVERED:
                continue
            pristine, entry = self._pristine_bytes(
                manifest_doc, record["file_name"]
            )
            with open(
                manifest.data_path(
                    self.root, self.batch_id, record["file_name"]
                ),
                "rb",
            ) as handle:
                on_disk = handle.read()
            self.assertEqual(on_disk, pristine)
            self.assertEqual(hashlib.sha256(on_disk).hexdigest(),
                             entry["sha256"])

    def test_unrecoverable_stripe_keeps_original_damaged_bytes(self):
        manifest_doc, _, _ = self._generate()
        store.run_batch(manifest_doc, self.root, self.batch_id)
        _, records = store.load_all_records(self.root, self.batch_id)
        failed = next(
            record for record in records
            if record["file_name"] == "pay003.ec.overlimit.dat"
        )
        self.assertEqual(failed["repair"]["outcome"],
                         manifest.OUTCOME_FAILED)
        stripe = next(
            item for item in failed["repair"]["stripe_results"]
            if item["stripe_index"] == 1
        )
        self.assertFalse(stripe["recoverable"])
        self.assertIn("至少需要 4 个健康分片", stripe["failure_reason"])
        # 失败块仍是损坏后的字节，未被猜测数据覆盖
        entry = next(
            item for item in manifest_doc["files"]
            if item["file_name"] == failed["file_name"]
        )
        for block_index in (4, 5, 6):
            block = _read_block(
                manifest.data_path(
                    self.root, self.batch_id, failed["file_name"]
                ),
                block_index,
                entry["block_size"],
            )
            self.assertNotEqual(crc32c(block),
                                entry["block_crc32c"][block_index])

    def test_partial_recovery_isolates_stripes(self):
        manifest_doc, _, _ = self._generate()
        store.run_batch(manifest_doc, self.root, self.batch_id)
        _, records = store.load_all_records(self.root, self.batch_id)
        partial = next(
            record for record in records
            if record["file_name"] == "pay001.ec.dual.dat"
        )
        self.assertEqual(partial["repair"]["outcome"],
                         manifest.OUTCOME_PARTIALLY_RECOVERED)
        self.assertEqual(partial["repair"]["repaired_block_count"], 1)
        self.assertEqual(partial["repair"]["failed_block_count"], 3)
        entry = next(
            item for item in manifest_doc["files"]
            if item["file_name"] == partial["file_name"]
        )
        # 条带 0 的块 1 已恢复，与原始字节逐字节一致
        pristine, _ = self._pristine_bytes(
            manifest_doc, partial["file_name"]
        )
        data_path = manifest.data_path(
            self.root, self.batch_id, partial["file_name"]
        )
        block_one = _read_block(data_path, 1, entry["block_size"])
        self.assertEqual(
            block_one,
            pristine[entry["block_size"]: 2 * entry["block_size"]],
        )
        # 条带 1 的块 5/6/7 保持损坏，未被填充
        for block_index in (5, 6, 7):
            block = _read_block(
                data_path, block_index, entry["block_size"]
            )
            self.assertNotEqual(
                crc32c(block), entry["block_crc32c"][block_index]
            )

    def test_resume_matches_one_shot_run(self):
        manifest_doc, _, _ = self._generate()
        one_shot_root = os.path.join(self.root, "oneshot")
        resume_root = os.path.join(self.root, "resume")
        generator.generate(
            seed=self.seed, root=one_shot_root, batch_id=self.batch_id
        )
        generator.generate(
            seed=self.seed, root=resume_root, batch_id=self.batch_id
        )
        one_doc = manifest.load_json(
            manifest.manifest_path(one_shot_root, self.batch_id)
        )
        resume_doc = manifest.load_json(
            manifest.manifest_path(resume_root, self.batch_id)
        )
        store.run_batch(one_doc, one_shot_root, self.batch_id)

        # 分三段执行，第二段在落盘 3 个文件后模拟进程被杀死
        with self.assertRaises(RuntimeError):
            store.run_batch(
                resume_doc, resume_root, self.batch_id, crash_after=3
            )
        completed = store.completed_files(resume_root, self.batch_id)
        self.assertEqual(len(completed), 3)
        store.run_batch(
            resume_doc, resume_root, self.batch_id, max_files=2
        )
        self.assertEqual(
            len(store.completed_files(resume_root, self.batch_id)), 5
        )
        store.run_batch(resume_doc, resume_root, self.batch_id)
        self.assertEqual(
            len(store.completed_files(resume_root, self.batch_id)), 8
        )

        _, one_records = store.load_all_records(
            one_shot_root, self.batch_id
        )
        _, resume_records = store.load_all_records(
            resume_root, self.batch_id
        )
        self.assertEqual(
            [r["file_name"] for r in one_records],
            [r["file_name"] for r in resume_records],
        )
        one_report = report.build_report(one_doc, one_records)
        resume_report = report.build_report(resume_doc, resume_records)
        self.assertEqual(
            one_report["batch_totals"], resume_report["batch_totals"]
        )
        self.assertEqual(
            [item["totals"] for item in one_report["files"]],
            [item["totals"] for item in resume_report["files"]],
        )
        self.assertTrue(resume_report["recompute_check"]["all_consistent"])

    def test_report_totals_recompute_from_block_records(self):
        manifest_doc, _, _ = self._generate()
        store.run_batch(manifest_doc, self.root, self.batch_id)
        audit, text_path = report.write_report(self.root, self.batch_id)
        totals = audit["batch_totals"]
        self.assertEqual(totals["corrupted_blocks"],
                         totals["repair_success_blocks"]
                         + totals["repair_failed_blocks"])
        self.assertEqual(totals["total_blocks"], 56)
        self.assertEqual(totals["corrupted_blocks"], 14)
        self.assertEqual(totals["repair_success_blocks"], 8)
        self.assertEqual(totals["repair_failed_blocks"], 6)
        self.assertEqual(totals["fully_recovered_files"], 5)
        self.assertEqual(totals["partially_recovered_files"], 1)
        self.assertEqual(totals["repair_failed_files"], 2)
        self.assertEqual(totals["length_mismatch_files"], 1)
        self.assertTrue(audit["recompute_check"]["all_consistent"])
        self.assertTrue(os.path.exists(text_path))
        # 块级逐条复算：损坏块数 == 修复成功 + 修复失败（长度不符除外）
        for item in audit["files"]:
            block_total = item["totals"]
            self.assertEqual(
                block_total["corrupted_blocks"],
                block_total["repair_success_blocks"]
                + block_total["repair_failed_blocks"],
            )


def _snapshot_tree(directory):
    snapshot = {}
    for current_root, _, names in os.walk(directory):
        for name in names:
            path = os.path.join(current_root, name)
            with open(path, "rb") as handle:
                snapshot[os.path.relpath(path, directory)] = handle.read()
    return snapshot


def _read_block(path, block_index, block_size):
    with open(path, "rb") as handle:
        handle.seek(block_index * block_size)
        return handle.read(block_size)


if __name__ == "__main__":
    unittest.main()
