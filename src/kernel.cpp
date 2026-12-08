// 交付内核实现：固定规模模板化 Cholesky 求逆 + 近奇异降级路径(带主元 LDLT)。
// 快速路径全程栈上定长数组、无堆分配、无数据相关分支之外的间接调用。

#include "kernel.h"
#include "common.h"
#include "kernel_avx.h"

#include <cmath>
#include <vector>

namespace {

// 快速路径触发降级的主元比阈值: d_k/max(diag(A)) < 该值时改走带主元 LDLT 安全路径。
// 生成的近奇异矩阵主元比 >= ~1e-8, 仍在快速路径上(无主元 LDLT 对 SPD 向后稳定,
// kappa<=1e8 时前向误差 ~1e-8 量级, 远低于 1e-6 容差); 更病态的输入才落入降级路径。
constexpr double kPivotFallbackRatio = 1.0e-10;

inline double inf_norm(int n, const double* a) {
  double norm = 0.0;
  for (int i = 0; i < n; ++i) {
    double rowsum = 0.0;
    for (int j = 0; j < n; ++j) rowsum += std::fabs(a[i * n + j]);
    if (rowsum > norm) norm = rowsum;
  }
  return norm;
}

// 快速路径: 无主元 LDL^T 分解求逆(单位下三角 L, 全程无开方、除法仅每列一次倒数)。
// 任一向下主元低于阈值时立即中止并返回 false, 由调用方改走带主元降级路径。
template <int N>
bool ldlt_fast_inverse(const double* a, double* ainv) {
  double max_diag = 0.0;
  for (int i = 0; i < N; ++i) {
    double d = std::fabs(a[i * N + i]);
    if (d > max_diag) max_diag = d;
  }
  const double pivot_floor = kPivotFallbackRatio * max_diag;
  double m[N * N];
  for (int i = 0; i < N * N; ++i) m[i] = a[i];
  double l[N * N];
  double r[N];  // r[k] = 1 / d[k]
  for (int i = 0; i < N * N; ++i) l[i] = 0.0;

  for (int k = 0; k < N; ++k) {
    double dk = m[k * N + k];
    if (!(dk > pivot_floor)) return false;  // 含非正数: 数值上不可接受, 降级
    r[k] = 1.0 / dk;
    l[k * N + k] = 1.0;
    for (int i = k + 1; i < N; ++i) l[i * N + k] = m[i * N + k] * r[k];
    // 秩一更新剩余下三角子矩阵
    for (int i = k + 1; i < N; ++i) {
      double lik_dk = l[i * N + k] * dk;  // = 原 m[i][k]
      for (int j = k + 1; j <= i; ++j) m[i * N + j] -= lik_dk * l[j * N + k];
    }
  }

  // M = L^{-1} (单位下三角, 无除法)
  double li[N * N];
  for (int i = 0; i < N * N; ++i) li[i] = 0.0;
  for (int j = 0; j < N; ++j) {
    li[j * N + j] = 1.0;
    for (int i = j + 1; i < N; ++i) {
      double s = 0.0;
      for (int k = j; k < i; ++k) s += l[i * N + k] * li[k * N + j];
      li[i * N + j] = -s;
    }
  }
  // A^{-1} = M^T D^{-1} M
  for (int i = 0; i < N; ++i) {
    for (int j = i; j < N; ++j) {
      double s = 0.0;
      for (int k = j; k < N; ++k) s += li[k * N + i] * r[k] * li[k * N + j];
      ainv[i * N + j] = s;
      ainv[j * N + i] = s;
    }
  }
  return true;
}

// 降级路径: 带对角主元的 LDL^T 分解求逆(对称置换), 用于近奇异矩阵。
template <int N>
void ldlt_inverse(const double* a, double* ainv) {
  double m[N * N];
  int perm[N];
  for (int i = 0; i < N * N; ++i) m[i] = a[i];
  for (int i = 0; i < N; ++i) perm[i] = i;
  double l[N * N];
  double d[N];
  for (int i = 0; i < N * N; ++i) l[i] = 0.0;

  for (int k = 0; k < N; ++k) {
    // 在剩余对角元中选绝对值最大者换到 k。
    int p = k;
    double best = std::fabs(m[k * N + k]);
    for (int i = k + 1; i < N; ++i) {
      double v = std::fabs(m[i * N + i]);
      if (v > best) { best = v; p = i; }
    }
    if (p != k) {
      for (int j = 0; j < N; ++j) {
        double t = m[k * N + j]; m[k * N + j] = m[p * N + j]; m[p * N + j] = t;
      }
      for (int i = 0; i < N; ++i) {
        double t = m[i * N + k]; m[i * N + k] = m[i * N + p]; m[i * N + p] = t;
      }
      // 已算出的 L 前 k-1 列对应行也要同步交换。
      for (int j = 0; j < k; ++j) {
        double t = l[k * N + j]; l[k * N + j] = l[p * N + j]; l[p * N + j] = t;
      }
      int tp = perm[k]; perm[k] = perm[p]; perm[p] = tp;
    }
    double dk = m[k * N + k];
    if (dk == 0.0) dk = 1e-300;  // 数值兜底, 生成数据不会触发
    d[k] = dk;
    l[k * N + k] = 1.0;
    for (int i = k + 1; i < N; ++i) {
      l[i * N + k] = m[i * N + k] / dk;
    }
    // 秩一更新剩余子矩阵(下三角)。
    for (int i = k + 1; i < N; ++i) {
      for (int j = k + 1; j <= i; ++j) {
        m[i * N + j] -= l[i * N + k] * dk * l[j * N + k];
        m[j * N + i] = m[i * N + j];
      }
    }
  }

  // 求 L^{-1}(单位下三角)。
  double li[N * N];
  for (int i = 0; i < N * N; ++i) li[i] = 0.0;
  for (int j = 0; j < N; ++j) {
    li[j * N + j] = 1.0;
    for (int i = j + 1; i < N; ++i) {
      double s = 0.0;
      for (int k = j; k < i; ++k) s += l[i * N + k] * li[k * N + j];
      li[i * N + j] = -s;
    }
  }
  // A^{-1} = P * L^{-T} D^{-1} L^{-1} * P^T
  double w[N * N];  // w = D^{-1/2} 展开: 直接算 B = L^{-T} D^{-1} L^{-1}
  for (int i = 0; i < N; ++i) {
    for (int j = i; j < N; ++j) {
      double s = 0.0;
      for (int k = j; k < N; ++k) s += li[k * N + i] * li[k * N + j] / d[k];
      w[i * N + j] = s;
      w[j * N + i] = s;
    }
  }
  // W = (P A P^T)^{-1} = P A^{-1} P^T, 故 A^{-1} = P^T W P, 需用逆置换。
  int inv_perm[N];
  for (int i = 0; i < N; ++i) inv_perm[perm[i]] = i;
  for (int i = 0; i < N; ++i)
    for (int j = 0; j < N; ++j) ainv[i * N + j] = w[inv_perm[i] * N + inv_perm[j]];
}

template <int N>
unsigned solve_fixed(const double* a, double* ainv) {
  double kappa = 0.0;
#if defined(__AVX2__) && defined(__FMA__)
  if (spd_avx::ldlt_solve_inverse<N>(a, ainv, kPivotFallbackRatio, kappa)) {
    if (kappa > spd::kCondIllThreshold)
      return spd::kFlagIllConditioned | spd::kFlagDegraded;
    return 0u;
  }
  ldlt_inverse<N>(a, ainv);  // 降级路径: 带主元的稳健分解
#else
  if (!ldlt_fast_inverse<N>(a, ainv)) {
    ldlt_inverse<N>(a, ainv);  // 降级路径: 更稳健的分解
  }
#endif
  // 标记判据与参考实现一致: kappa_hat = ||A||_inf * ||A^{-1}||_inf
  kappa = inf_norm(N, a) * inf_norm(N, ainv);
  if (kappa > spd::kCondIllThreshold)
    return spd::kFlagIllConditioned | spd::kFlagDegraded;
  return 0u;
}

unsigned solve_generic(int n, const double* a, double* ainv) {
  // 通用路径(n 不在快速档内): 动态 LDLT, 仅作兼容性兜底。
  std::vector<double> m(a, a + n * n), l(n * n, 0.0), d(n, 0.0);
  std::vector<int> perm(n);
  for (int i = 0; i < n; ++i) perm[i] = i;
  for (int k = 0; k < n; ++k) {
    int p = k;
    double best = std::fabs(m[k * n + k]);
    for (int i = k + 1; i < n; ++i) {
      double v = std::fabs(m[i * n + i]);
      if (v > best) { best = v; p = i; }
    }
    if (p != k) {
      for (int j = 0; j < n; ++j) std::swap(m[k * n + j], m[p * n + j]);
      for (int i = 0; i < n; ++i) std::swap(m[i * n + k], m[i * n + p]);
      for (int j = 0; j < k; ++j) std::swap(l[k * n + j], l[p * n + j]);
      std::swap(perm[k], perm[p]);
    }
    double dk = m[k * n + k] == 0.0 ? 1e-300 : m[k * n + k];
    d[k] = dk;
    l[k * n + k] = 1.0;
    for (int i = k + 1; i < n; ++i) l[i * n + k] = m[i * n + k] / dk;
    for (int i = k + 1; i < n; ++i)
      for (int j = k + 1; j <= i; ++j) {
        m[i * n + j] -= l[i * n + k] * dk * l[j * n + k];
        m[j * n + i] = m[i * n + j];
      }
  }
  std::vector<double> li(n * n, 0.0), w(n * n, 0.0);
  for (int j = 0; j < n; ++j) {
    li[j * n + j] = 1.0;
    for (int i = j + 1; i < n; ++i) {
      double s = 0.0;
      for (int k = j; k < i; ++k) s += l[i * n + k] * li[k * n + j];
      li[i * n + j] = -s;
    }
  }
  for (int i = 0; i < n; ++i)
    for (int j = i; j < n; ++j) {
      double s = 0.0;
      for (int k = j; k < n; ++k) s += li[k * n + i] * li[k * n + j] / d[k];
      w[i * n + j] = s;
      w[j * n + i] = s;
    }
  std::vector<int> inv_perm(n);
  for (int i = 0; i < n; ++i) inv_perm[perm[i]] = i;
  for (int i = 0; i < n; ++i)
    for (int j = 0; j < n; ++j) ainv[i * n + j] = w[inv_perm[i] * n + inv_perm[j]];
  double kappa = inf_norm(n, a) * inf_norm(n, ainv);
  if (kappa > spd::kCondIllThreshold)
    return spd::kFlagIllConditioned | spd::kFlagDegraded;
  return 0u;
}

}  // namespace

unsigned spd_inverse(int n, const double* a, double* ainv) {
  switch (n) {
    case 4: return solve_fixed<4>(a, ainv);
    case 6: return solve_fixed<6>(a, ainv);
    case 8: return solve_fixed<8>(a, ainv);
    default: return solve_generic(n, a, ainv);
  }
}
