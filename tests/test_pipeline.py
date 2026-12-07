"""验收测试：梯度核对、错误码命中、双跑一致性。"""

import unittest

from wafer_broadcast import generate, loader, runner
from wafer_broadcast.errors import (
    E_BROADCAST,
    E_NEG_STRIDE,
    E_NO_INPUT,
    E_PARAM_OVERFLOW,
)

TOL = 1e-5


class PipelineTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        descriptors = generate.build_descriptors()
        cls.bundles = [loader.materialize(desc) for desc in descriptors]
        cls.report = runner.run_pipeline(cls.bundles)

    def _result(self, sample_id):
        return next(r for r in self.report["results"] if r["sample"] == sample_id)

    def test_summary_counts(self):
        summary = self.report["summary"]
        self.assertEqual(summary["total"], 6)
        self.assertEqual(summary["ok"], 2)
        self.assertEqual(summary["aborted"], 4)

    def test_numeric_gradient_all_inputs(self):
        for sample_id in ("S1_broadcast_ok", "S2_expand_axis_ok"):
            result = self._result(sample_id)
            check = result["gradient_check"]
            self.assertLess(check["max_error"], TOL)
            inputs = {r["input"] for r in check["records"]}
            self.assertIn("scale", inputs)
            self.assertIn("bias", inputs)
            self.assertTrue(any(k.startswith("feature:") for k in inputs))
            # 差异清单按绝对误差降序
            errors = [r["abs_error"] for r in check["records"]]
            self.assertEqual(errors, sorted(errors, reverse=True))

    def test_stage_labels(self):
        result = self._result("S1_broadcast_ok")
        stages = {r["stage"] for r in result["gradient_check"]["records"]}
        self.assertEqual(stages, {"broadcast_reduction", "activation_derivative"})

    def test_broadcast_error_report(self):
        result = self._result("S3_inject_mismatch")
        self.assertEqual(result["status"], "aborted")
        codes = {e["code"] for e in result["errors"]}
        self.assertIn(E_BROADCAST, codes)
        dim_error = next(e for e in result["errors"] if e["code"] == E_BROADCAST)
        self.assertEqual(dim_error["tensor"], "scale")
        self.assertEqual(dim_error["dim_index"], 2)
        self.assertEqual(dim_error["feature_size"], 4)
        self.assertEqual(dim_error["param_size"], 3)

    def test_overflow_error_code(self):
        result = self._result("S4_inject_overflow")
        self.assertEqual(result["status"], "aborted")
        self.assertIn(E_PARAM_OVERFLOW, {e["code"] for e in result["errors"]})

    def test_no_input_error_code(self):
        result = self._result("S5_inject_no_input")
        self.assertEqual(result["status"], "aborted")
        self.assertEqual(result["errors"][0]["code"], E_NO_INPUT)

    def test_negative_stride_error_code(self):
        result = self._result("S6_inject_neg_stride")
        self.assertEqual(result["status"], "aborted")
        self.assertEqual(result["errors"][0]["code"], E_NEG_STRIDE)

    def test_other_samples_unaffected(self):
        ok_ids = {
            r["sample"] for r in self.report["results"] if r["status"] == "ok"
        }
        self.assertEqual(ok_ids, {"S1_broadcast_ok", "S2_expand_axis_ok"})

    def test_rerun_field_identical(self):
        consistency = runner.rerun_consistency(generate.build_descriptors())
        self.assertTrue(consistency["identical"])

    def test_reuse_and_reduction_stats(self):
        result = self._result("S1_broadcast_ok")
        stats = result["memory_stats"]
        scale_entry = next(e for e in stats["entries"] if e["name"] == "scale")
        # scale 形状 (4,5) -> 输出 (3,2,4,5)，每元素复用 3*2=6
        self.assertEqual(scale_entry["reuse_per_element"], 6)
        self.assertGreater(stats["total_collapsed_elements"], 0)
        # 贡献分解轴覆盖前导两维
        tensors = {c["tensor"] for c in result["contributions"]}
        self.assertEqual(tensors, {"scale", "bias"})

    def test_gradient_mass_conservation_and_partition(self):
        import numpy as np

        result = self._result("S2_expand_axis_ok")
        # 归约后梯度总和应等于全输出梯度质量（在 runner 内已断言，这里复核数值）
        grad_scale = np.array(result["gradients"]["scale"])
        scale_mass = grad_scale.sum()
        scale_contrib = next(
            c for c in result["contributions"] if c["tensor"] == "scale"
        )
        # 每个广播轴的逐下标贡献之和都等于同一总质量（质量在轴间完整分配）
        for axis in scale_contrib["axes"]:
            self.assertAlmostEqual(
                axis["axis_contribution_total"], float(scale_mass), places=10
            )
            # 下标数等于该轴输出长度
            self.assertEqual(len(axis["index_rows"]), axis["out_size"])


if __name__ == "__main__":
    unittest.main()
