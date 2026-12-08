#pragma once
// 参考实现（性能基线）：教科书式 Gauss-Jordan 求逆，每次调用堆分配增广矩阵。
// 与交付内核在同一机器、同一输入顺序下对比测量。

#ifdef __cplusplus
extern "C" {
#endif

// 语义与 spd_inverse 完全一致(输入/输出/标记判据), 仅实现策略不同。
unsigned spd_inverse_reference(int n, const double* a, double* ainv);

#ifdef __cplusplus
}
#endif
