// 参考实现：Gauss-Jordan 部分主元求逆，增广矩阵 [A|I] 每次调用堆分配。
// 标记判据与内核一致: kappa_hat = ||A||_inf * ||A^{-1}||_inf。

#include "reference.h"
#include "common.h"

#include <cmath>
#include <vector>

unsigned spd_inverse_reference(int n, const double* a, double* ainv) {
  const int w = 2 * n;
  std::vector<double> aug(static_cast<size_t>(n) * w, 0.0);
  for (int i = 0; i < n; ++i) {
    for (int j = 0; j < n; ++j) aug[i * w + j] = a[i * n + j];
    aug[i * w + n + i] = 1.0;
  }
  for (int col = 0; col < n; ++col) {
    int piv = col;
    double best = std::fabs(aug[col * w + col]);
    for (int r = col + 1; r < n; ++r) {
      double v = std::fabs(aug[r * w + col]);
      if (v > best) { best = v; piv = r; }
    }
    if (piv != col) {
      for (int j = 0; j < w; ++j) std::swap(aug[col * w + j], aug[piv * w + j]);
    }
    double d = aug[col * w + col];
    if (d == 0.0) d = 1e-300;
    for (int j = 0; j < w; ++j) aug[col * w + j] /= d;
    for (int r = 0; r < n; ++r) {
      if (r == col) continue;
      double f = aug[r * w + col];
      if (f == 0.0) continue;
      for (int j = 0; j < w; ++j) aug[r * w + j] -= f * aug[col * w + j];
    }
  }
  for (int i = 0; i < n; ++i)
    for (int j = 0; j < n; ++j) ainv[i * n + j] = aug[i * w + n + j];

  double na = 0.0, ni = 0.0;
  for (int i = 0; i < n; ++i) {
    double sa = 0.0, si = 0.0;
    for (int j = 0; j < n; ++j) {
      sa += std::fabs(a[i * n + j]);
      si += std::fabs(ainv[i * n + j]);
    }
    if (sa > na) na = sa;
    if (si > ni) ni = si;
  }
  if (na * ni > spd::kCondIllThreshold)
    return spd::kFlagIllConditioned | spd::kFlagDegraded;
  return 0u;
}
