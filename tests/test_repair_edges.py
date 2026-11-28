import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from payclear_inspect import generator, manifest
from payclear_inspect.crc32c import crc32c
from payclear_inspect.inspector import inspect_file
from payclear_inspect.repair import repair_file
from payclear_inspect.rng import DeterministicRNG


def _scenario(file_name, scheme, k=4, m=2, blocks=8, corrupt=()):
    return {
        "file": file_name,
        "scheme": scheme,
        "k": k,
        "m": m,
        "blocks": blocks,
        "partial_last": False,
        "corrupt_blocks": corrupt,
        "length_mismatch": False,
    }


class RepairEdgeTest(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="payclear-edge-")
        self.seed = 777
        self.batch_id = "batch_seed777"

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def _generate(self, scenarios):
        return generator.generate(
            seed=self.seed, root=self.root,
            batch_id=self.batch_id, scenarios=scenarios,
        )

    def test_corrupted_parity_shard_is_excluded(self):
        scenario = _scenario("edge.parity.dat", "erasure_coding",
                             corrupt=(2,))
        manifest_doc, _, _ = self._generate([scenario])
        entry = manifest_doc["files"][0]
        pack_path = manifest.parity_pack_path(
            self.root, self.batch_id, entry["file_name"]
        )
        # 手工破坏第一个校验分片首字节（不改变长度），数据块 2 仍损坏
        with open(pack_path, "r+b") as handle:
            handle.seek(0)
            original = handle.read(1)[0]
            handle.seek(0)
            handle.write(bytes([original ^ 0xFF]))

        inspection = inspect_file(entry, self.root, self.batch_id)
        record = repair_file(entry, inspection, self.root, self.batch_id)
        stripe = record["stripe_results"][0]
        self.assertTrue(stripe["recoverable"])
        # 4 个数据块坏 1 块剩 3 个，加 1 个健康校验分片，共 4 个
        self.assertEqual(stripe["healthy_shard_count"], 4)
        self.assertEqual(stripe["bad_parity_indices"], [0])
        self.assertEqual(record["outcome"],
                         manifest.OUTCOME_FULLY_RECOVERED)

    def test_mirror_corruption_makes_fallback_fail(self):
        scenario = _scenario("edge.mirror.dat", "replicated",
                             k=1, m=1, blocks=4, corrupt=(1,))
        manifest_doc, _, _ = self._generate([scenario])
        entry = manifest_doc["files"][0]
        mirror_path = manifest.mirror_pack_path(
            self.root, self.batch_id, entry["file_name"]
        )
        # 同时破坏镜像副本中对应块，回退源不可信
        with open(mirror_path, "r+b") as handle:
            handle.seek(entry["block_size"])
            original = handle.read(1)[0]
            handle.seek(entry["block_size"])
            handle.write(bytes([original ^ 0x01]))

        inspection = inspect_file(entry, self.root, self.batch_id)
        record = repair_file(entry, inspection, self.root, self.batch_id)
        self.assertEqual(record["outcome"], manifest.OUTCOME_FAILED)
        self.assertEqual(record["failed_block_count"], 1)
        self.assertEqual(
            record["stripe_results"][0]["method"],
            manifest.METHOD_MIRROR,
        )
        self.assertIn("镜像副本块 CRC32C",
                      record["stripe_results"][0]["failure_reason"])

    def test_pristine_content_matches_independent_rng_stream(self):
        # 独立依据校验：清单 CRC 与直接由 RNG 重放的块内容一致
        scenario = _scenario("edge.rng.dat", "erasure_coding", blocks=5)
        manifest_doc, _, _ = self._generate([scenario])
        entry = manifest_doc["files"][0]
        rng = DeterministicRNG(self.seed).child(
            "content:" + entry["file_name"]
        )
        for block_index, expected_crc in enumerate(entry["block_crc32c"]):
            block = rng.bytes(entry["block_size"])
            self.assertEqual(crc32c(block), expected_crc)


if __name__ == "__main__":
    unittest.main()
