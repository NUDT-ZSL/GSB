import unittest

import numpy as np

from ship_defect.attention.chunked import (
    attention_backward,
    build_block_pairs,
    dense_attention_forward,
    sparse_attention_forward,
)
from ship_defect.attention.reference import (
    check_defect_token_ranking,
    compare_sparse_to_reference,
    reference_attention,
)


def fixed_qkv(seed=0, b=2, length=16, dim=8):
    rng = np.random.default_rng(seed)
    q = rng.normal(size=(b, length, dim))
    k = rng.normal(size=(b, length, dim))
    v = rng.normal(size=(b, length, dim))
    return q, k, v


class AttentionCorrectnessTests(unittest.TestCase):
    def test_full_coverage_matches_reference(self):
        # 所有键块都落在局部窗口内时，稀疏结果必须与全注意力逐元素一致
        q, k, v = fixed_qkv()
        result = compare_sparse_to_reference(
            q, k, v, block_size=4, window_blocks=4,
            global_idx=np.array([0]), defect_idx=np.array([5, 11]),
        )
        self.assertLess(result["max_abs_weight_error_connected"], 1e-10)
        self.assertLess(result["max_abs_output_error"], 1e-10)
        self.assertEqual(result["max_unconnected_weight"], 0.0)

    def test_sparse_mask_unconnected_zero(self):
        q, k, v = fixed_qkv(seed=3, length=24)
        out, cache = sparse_attention_forward(
            q, k, v, block_size=4, window_blocks=1,
            global_idx=np.array([0]), defect_idx=np.array([9]),
        )
        unconnected = ~cache.mask
        self.assertTrue(np.all(cache.weights[:, unconnected] == 0.0))
        # 每行权重在连接位置归一化
        row_sums = cache.weights.sum(axis=-1)
        np.testing.assert_allclose(row_sums, np.ones_like(row_sums), atol=1e-10)
        np.testing.assert_allclose(cache.row_norm, np.exp(cache.row_lse),
                                   rtol=1e-10)

    def test_block_pairs_include_special_blocks(self):
        pairs, mask = build_block_pairs(
            seq_len=24, block_size=4, window_blocks=1,
            global_idx=np.array([0]), defect_idx=np.array([9]),
        )
        key_blocks_per_query = {}
        for qb, kb in pairs:
            key_blocks_per_query.setdefault(qb, set()).add(kb)
        # 全局块 0 与缺陷块 2 对所有查询块可见
        for qb in range(6):
            self.assertIn(0, key_blocks_per_query[qb])
            self.assertIn(2, key_blocks_per_query[qb])

    def test_backward_matches_dense_when_fully_connected(self):
        q, k, v = fixed_qkv(seed=5, length=12)
        d_out = np.random.default_rng(9).normal(size=q.shape)
        _, dense_cache = dense_attention_forward(q, k, v)
        dq_d, dk_d, dv_d = attention_backward(dense_cache, v, d_out)

        _, sparse_cache = sparse_attention_forward(
            q, k, v, block_size=4, window_blocks=3,
            global_idx=np.array([], dtype=int),
            defect_idx=np.array([], dtype=int),
        )
        dq_s, dk_s, dv_s = attention_backward(sparse_cache, v, d_out)
        np.testing.assert_allclose(dq_s, dq_d, atol=1e-10)
        np.testing.assert_allclose(dk_s, dk_d, atol=1e-10)
        np.testing.assert_allclose(dv_s, dv_d, atol=1e-10)

    def test_unconnected_pairs_have_zero_gradient(self):
        q, k, v = fixed_qkv(seed=7, length=24)
        d_out = np.random.default_rng(11).normal(size=q.shape)
        _, cache = sparse_attention_forward(
            q, k, v, block_size=4, window_blocks=0,
            global_idx=np.array([0]), defect_idx=np.array([9]),
        )
        dq, dk, dv = attention_backward(cache, v, d_out)
        connected = cache.mask
        # dV 仅由连接的权重贡献：对所有查询行都未连接的键位置，dV 必须为 0
        for key_pos in range(24):
            key_connected_to_any = connected[:, key_pos].any()
            if not key_connected_to_any:
                np.testing.assert_array_equal(dv[:, key_pos], 0.0)
        # 同理：对所有键都未连接的查询位置不会产生 dQ（本例不存在，
        # 因每个查询块至少连接自身/全局块），这里复核掩码形状
        self.assertEqual(connected.shape, (24, 24))

    def test_gradient_check_against_numerical(self):
        rng = np.random.default_rng(13)
        q = rng.normal(size=(1, 8, 4))
        k = rng.normal(size=(1, 8, 4))
        v = rng.normal(size=(1, 8, 4))
        d_out = rng.normal(size=q.shape)
        _, cache = sparse_attention_forward(
            q, k, v, block_size=4, window_blocks=1,
            global_idx=np.array([0]), defect_idx=np.array([3]),
        )
        dq, dk, dv = attention_backward(cache, v, d_out)
        eps = 1e-6

        def scalar():
            out, _ = sparse_attention_forward(
                q, k, v, 4, 1, np.array([0]), np.array([3]))
            return float(np.sum(out * d_out))

        num_dq = np.zeros_like(q)
        it = np.nditer(q, flags=["multi_index"])
        while not it.finished:
            idx = it.multi_index
            q[idx] += eps
            plus = scalar()
            q[idx] -= 2 * eps
            minus = scalar()
            q[idx] += eps
            num_dq[idx] = (plus - minus) / (2 * eps)
            it.iternext()
        np.testing.assert_allclose(dq, num_dq, atol=1e-6)

    def test_defect_token_ranking_with_basis_vectors(self):
        # 标准基查询：缺陷查询行与缺陷键方向一致，注意力应高于普通行
        length, dim = 8, 8
        q = np.eye(dim).reshape(1, length, dim)
        k = np.eye(dim).reshape(1, length, dim) * 5.0
        v = np.eye(dim).reshape(1, length, dim)
        weights, _ = reference_attention(q, k, v)
        ranking = check_defect_token_ranking(
            weights, defect_rows=[2, 5], normal_rows=[1, 6, 7],
            defect_cols=[2, 5],
        )
        self.assertTrue(ranking["higher"])
        self.assertGreater(ranking["margin"], 0.1)


if __name__ == "__main__":
    unittest.main()
