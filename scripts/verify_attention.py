"""短序列全注意力参考逐元素核对（业务要求 6）。

输出：
* 分块前向与参考前向的最大绝对误差；
* 未连接位置权重是否严格为 0；
* 标准基向量下缺陷令牌行 vs 普通描述令牌行的注意力排序。
"""

import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ship_defect.attention.reference import (
    check_defect_token_ranking,
    compare_sparse_to_reference,
    reference_attention,
)


def main():
    rng = np.random.default_rng(2026)
    # 短序列船体报告片段：L=16，单头维度 8
    q = rng.normal(size=(1, 16, 8))
    k = rng.normal(size=(1, 16, 8))
    v = rng.normal(size=(1, 16, 8))
    global_idx = np.array([0])
    defect_idx = np.array([5, 11])

    # 全连接配置：逐元素误差应接近浮点精度
    full_cover = compare_sparse_to_reference(
        q, k, v, block_size=4, window_blocks=4,
        global_idx=global_idx, defect_idx=defect_idx,
    )
    print("== 全覆盖分块 vs 全注意力参考 ==")
    print(f"最大权重绝对误差(连接位): "
          f"{full_cover['max_abs_weight_error_connected']:.3e}")
    print(f"最大输出绝对误差: {full_cover['max_abs_output_error']:.3e}")
    print(f"未连接位置最大权重: {full_cover['max_unconnected_weight']:.3e}")

    # 稀疏配置：未连接位置必须为 0，连接位仍与参考一致
    sparse = compare_sparse_to_reference(
        q, k, v, block_size=4, window_blocks=1,
        global_idx=global_idx, defect_idx=defect_idx,
    )
    connected = sparse["mask"]
    print("\n== 稀疏分块（window_blocks=1）==")
    print(f"覆盖块对数: {len(sparse['block_pairs'])} / 16")
    print(f"连接位最大权重误差: "
          f"{sparse['max_abs_weight_error_connected']:.3e}")
    print(f"未连接位置最大权重: {sparse['max_unconnected_weight']:.3e}")
    print(f"逐行归一化常数样例: {sparse['row_norm'][0, :4]}")

    # 标准基向量排序核对
    dim = 16
    qb = np.eye(dim).reshape(1, dim, dim)
    kb = np.eye(dim).reshape(1, dim, dim) * 5.0
    vb = np.eye(dim).reshape(1, dim, dim)
    weights, _ = reference_attention(qb, kb, vb)
    ranking = check_defect_token_ranking(
        weights, defect_rows=[5, 11], normal_rows=[1, 6, 12, 14],
        defect_cols=[5, 11],
    )
    print("\n== 缺陷令牌注意力排序（标准基向量）==")
    print(f"缺陷行平均注意力: {ranking['defect_row_attention']:.4f}")
    print(f"普通行平均注意力: {ranking['normal_row_attention']:.4f}")
    print(f"缺陷行更高: {ranking['higher']}，裕量: {ranking['margin']:.4f}")

    ok = (
        full_cover["max_abs_output_error"] < 1e-10
        and sparse["max_unconnected_weight"] == 0.0
        and ranking["higher"]
    )
    print("\n校验结果:", "通过" if ok else "失败")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
