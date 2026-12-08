#pragma once
// 交付内核：小规模对称正定矩阵求逆（4x4/6x6/8x8 快速路径）。
// C ABI 供外部进程高频调用（可链接 libspdsolve.so）。

#ifdef __cplusplus
extern "C" {
#endif

// 求解 n x n 对称正定矩阵 A(行主序) 的逆, 写入 ainv(行主序, n*n)。
// 返回标记位(kFlagIllConditioned / kFlagDegraded 的组合)。
// 支持 n = 4, 6, 8(快速路径); 其他 n <= 32 走通用路径。
// 调用方须保证 ainv 有 n*n 个 double 空间; 函数内部不做堆分配(快速路径)。
unsigned spd_inverse(int n, const double* a, double* ainv);

#ifdef __cplusplus
}
#endif
