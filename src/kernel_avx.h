#pragma once
// AVX2+FMA 快速路径: n=4/6/8 对称正定 LDL^T 求逆。
// 设计要点:
//  - A 对称, 行主序载入即得列向量寄存器组, 分解阶段无需转置;
//  - 全程无开方, 每列仅一次标量倒数;
//  - 单位下三角 L 的列在分解后清理(下三角置零、对角置 1),
//    随后前代/回代利用"已消费车道可被安全污染"的性质免去掩码;
//  - L 的转置用 4x4 块转置网络得到, 用于回代;
//  - 逐列求解 A x = e_j 并直接按行写出(对称, 列 j 即行 j)。
// 仅在 __AVX2__ && __FMA__ 下编译; 其他平台回退到标量路径。

#if defined(__AVX2__) && defined(__FMA__)

#include <immintrin.h>
#include <cstddef>
#include <utility>

namespace spd_avx {

template <std::size_t... Is, typename F>
inline void static_for(std::index_sequence<Is...>, F&& f) {
  (static_cast<void>(f(std::integral_constant<std::size_t, Is>{})), ...);
}

// 广播 ymm 的第 L 车道到全部 4 车道(L 为编译期常量)。
template <int L>
inline __m256d bcast4(__m256d v) {
  return _mm256_permute4x64_pd(v, 0x55 * L);
}

template <int N>
struct Vec {
  static constexpr int NV = (N > 4) ? 2 : 1;
  __m256d v[NV];
};

// 广播 Vec 的第 I 车道到整个 Vec。
template <int N, int I>
inline Vec<N> bcast_vec(const Vec<N>& x) {
  Vec<N> o;
  if constexpr (Vec<N>::NV == 1) {
    o.v[0] = bcast4<I>(x.v[0]);
  } else {
    __m256d b = (I < 4) ? bcast4<I>(x.v[0]) : bcast4<I - 4>(x.v[1]);
    o.v[0] = b;
    o.v[1] = b;
  }
  return o;
}

template <int N, int K>
inline double get_lane(const Vec<N>& x) {
  __m256d b;
  if constexpr (Vec<N>::NV == 1 || K < 4) {
    b = bcast4<K % 4>(x.v[0]);
  } else {
    b = bcast4<K - 4>(x.v[1]);
  }
  return _mm_cvtsd_f64(_mm256_castpd256_pd128(b));
}

inline __m256d abs4(__m256d v) {
  return _mm256_and_pd(v, _mm256_castsi256_pd(_mm256_set1_epi64x(0x7FFFFFFFFFFFFFFFLL)));
}

// 4 车道水平求和。
inline double hsum4(__m256d v) {
  __m128d s = _mm_add_pd(_mm256_castpd256_pd128(v), _mm256_extractf128_pd(v, 1));
  return _mm_cvtsd_f64(_mm_add_sd(s, _mm_unpackhi_pd(s, s)));
}

// 4 车道水平最大值。
inline double hmax4(__m256d v) {
  __m128d s = _mm_max_pd(_mm256_castpd256_pd128(v), _mm256_extractf128_pd(v, 1));
  return _mm_cvtsd_f64(_mm_max_sd(s, _mm_unpackhi_pd(s, s)));
}

inline __m256i tail_mask2() { return _mm256_set_epi64x(0, 0, -1, -1); }

// 载入行主序对称矩阵: 行 j 即列 j, 直接得到列寄存器组。
template <int N>
inline void load_all(Vec<N>* c, const double* a) {
  for (int j = 0; j < N; ++j) {
    c[j].v[0] = _mm256_loadu_pd(a + j * N);
    if constexpr (Vec<N>::NV == 2) {
      if constexpr (N == 8) {
        c[j].v[1] = _mm256_loadu_pd(a + j * N + 4);
      } else {  // N == 6: 尾行只读 2 个有效车道, 防止越界
        c[j].v[1] = _mm256_maskload_pd(a + j * N + 4, tail_mask2());
      }
    }
  }
}

template <int N>
inline void store_row(double* out, const Vec<N>& x, int j) {
  _mm256_storeu_pd(out + j * N, x.v[0]);
  if constexpr (Vec<N>::NV == 2) {
    if constexpr (N == 8) {
      _mm256_storeu_pd(out + j * N + 4, x.v[1]);
    } else {
      _mm256_maskstore_pd(out + j * N + 4, tail_mask2(), x.v[1]);
    }
  }
}

// 4x4 块转置(4 个 ymm 原地)。
inline void trans4(__m256d& a0, __m256d& a1, __m256d& a2, __m256d& a3) {
  __m256d t0 = _mm256_unpacklo_pd(a0, a1);
  __m256d t1 = _mm256_unpackhi_pd(a0, a1);
  __m256d t2 = _mm256_unpacklo_pd(a2, a3);
  __m256d t3 = _mm256_unpackhi_pd(a2, a3);
  a0 = _mm256_permute2f128_pd(t0, t2, 0x20);
  a1 = _mm256_permute2f128_pd(t1, t3, 0x20);
  a2 = _mm256_permute2f128_pd(t0, t2, 0x31);
  a3 = _mm256_permute2f128_pd(t1, t3, 0x31);
}

// 快速路径: 无主元 LDL^T + 逐列求解。主元低于 pivot_ratio*maxdiag 时返回 false。
// L 以"严格下三角"(对角置零)形式保存: 前代/回代的向量更新因此不会破坏
// 已求出的结果车道, 无需任何掩码混合。
// 同时在载入/写出阶段以向量归约计算 ||A||_inf 与 ||A^{-1}|_inf, 输出 kappa_hat。
template <int N>
inline bool ldlt_solve_inverse(const double* a, double* ainv, double pivot_ratio,
                               double& kappa_out) {
  constexpr int NV = Vec<N>::NV;
  double max_diag = 0.0;
  for (int i = 0; i < N; ++i) {
    double d = a[i * N + i];
    d = d < 0 ? -d : d;
    if (d > max_diag) max_diag = d;
  }
  const double pivot_floor = pivot_ratio * max_diag;

  Vec<N> c[N];
  load_all<N>(c, a);

  // ||A||_inf = max_i sum_j |A[j][i]|: 利用对称性, 各列寄存器绝对值按车道累加后取车道最大值。
  __m256d acc_a0 = abs4(c[0].v[0]);
  [[maybe_unused]] __m256d acc_a1 = _mm256_setzero_pd();
  for (int j = 1; j < N; ++j) {
    acc_a0 = _mm256_add_pd(acc_a0, abs4(c[j].v[0]));
    if constexpr (NV == 2) acc_a1 = _mm256_add_pd(acc_a1, abs4(c[j].v[1]));
  }
  double norm_a = hmax4(acc_a0);
  if constexpr (NV == 2) {
    double m1 = hmax4(acc_a1);
    if (m1 > norm_a) norm_a = m1;
  }

  Vec<N> l[8];  // 清理后的 L 列; N<8 时补零行/列供转置
  for (int k = N; k < 8; ++k)
    for (int h = 0; h < NV; ++h) l[k].v[h] = _mm256_setzero_pd();
  alignas(32) double r[8] = {};
  bool ok = true;

  static_for(std::make_index_sequence<N>{}, [&](auto kc) {
    constexpr int K = static_cast<int>(kc.value);
    if (!ok) return;
    double dk = get_lane<N, K>(c[K]);
    if (!(dk > pivot_floor)) {
      ok = false;
      return;
    }
    double rk = 1.0 / dk;
    r[K] = rk;
    __m256d rkv = _mm256_set1_pd(rk);
    // 严格下三角 L 列: 车道 >K 保留 c[K]*rk, 其余车道置零。
    const __m256d kv = _mm256_set1_pd(static_cast<double>(K));
    static_for(std::make_index_sequence<NV>{}, [&](auto hc) {
      constexpr int H = static_cast<int>(hc.value);
      const __m256d idx = _mm256_setr_pd(4.0 * H, 4.0 * H + 1, 4.0 * H + 2, 4.0 * H + 3);
      __m256d lk = _mm256_mul_pd(c[K].v[H], rkv);
      lk = _mm256_and_pd(lk, _mm256_cmp_pd(idx, kv, _CMP_GT_OQ));
      l[K].v[H] = lk;
    });
    // 秩一更新: c[J] -= (lane K of c[J]) * rk * c[K]
    static_for(std::make_index_sequence<N - 1 - K>{}, [&](auto jjc) {
      constexpr int J = K + 1 + static_cast<int>(jjc.value);
      Vec<N> b = bcast_vec<N, K>(c[J]);
      __m256d coeff = _mm256_mul_pd(b.v[0], rkv);
      static_for(std::make_index_sequence<NV>{}, [&](auto hc) {
        constexpr int H = static_cast<int>(hc.value);
        c[J].v[H] = _mm256_fnmadd_pd(coeff, c[K].v[H], c[J].v[H]);
      });
    });
  });
  if (!ok) return false;

  // L^T(严格上三角, 对角为零): 4x4 块转置网络(零填充到 8)。
  Vec<N> lt[8];
  {
    __m256d t0, t1, t2, t3;
    t0 = l[0].v[0]; t1 = l[1].v[0]; t2 = l[2].v[0]; t3 = l[3].v[0];
    trans4(t0, t1, t2, t3);
    lt[0].v[0] = t0; lt[1].v[0] = t1; lt[2].v[0] = t2; lt[3].v[0] = t3;
    if constexpr (NV == 2) {
      t0 = l[4].v[0]; t1 = l[5].v[0]; t2 = l[6].v[0]; t3 = l[7].v[0];
      trans4(t0, t1, t2, t3);
      lt[0].v[1] = t0; lt[1].v[1] = t1; lt[2].v[1] = t2; lt[3].v[1] = t3;
      t0 = l[0].v[1]; t1 = l[1].v[1]; t2 = l[2].v[1]; t3 = l[3].v[1];
      trans4(t0, t1, t2, t3);
      lt[4].v[0] = t0; lt[5].v[0] = t1; lt[6].v[0] = t2; lt[7].v[0] = t3;
      t0 = l[4].v[1]; t1 = l[5].v[1]; t2 = l[6].v[1]; t3 = l[7].v[1];
      trans4(t0, t1, t2, t3);
      lt[4].v[1] = t0; lt[5].v[1] = t1; lt[6].v[1] = t2; lt[7].v[1] = t3;
    }
  }

  // r 向量(每车道一个倒数, 尾部为零)。
  Vec<N> rv;
  rv.v[0] = _mm256_load_pd(r);
  if constexpr (NV == 2) rv.v[1] = _mm256_load_pd(r + 4);

  // 逐列求解 A x = e_j: 前代 L y = e_j, 缩放 z = D^{-1} y, 回代 L^T x = z。
  alignas(32) static const double kIdent[8][8] = {
      {1, 0, 0, 0, 0, 0, 0, 0}, {0, 1, 0, 0, 0, 0, 0, 0},
      {0, 0, 1, 0, 0, 0, 0, 0}, {0, 0, 0, 1, 0, 0, 0, 0},
      {0, 0, 0, 0, 1, 0, 0, 0}, {0, 0, 0, 0, 0, 1, 0, 0},
      {0, 0, 0, 0, 0, 0, 1, 0}, {0, 0, 0, 0, 0, 0, 0, 1}};
  __m256d acc_i0 = _mm256_setzero_pd();
  [[maybe_unused]] __m256d acc_i1 = _mm256_setzero_pd();
  static_for(std::make_index_sequence<N>{}, [&](auto jc) {
    constexpr int J = static_cast<int>(jc.value);
    Vec<N> x;
    x.v[0] = _mm256_load_pd(kIdent[J]);
    if constexpr (NV == 2) x.v[1] = _mm256_load_pd(kIdent[J] + 4);
    // 前代 L y = e_j: L 对角为零, 广播车道 I 后更新只影响车道 >I, 结果车道保留。
    static_for(std::make_index_sequence<N - J>{}, [&](auto iic) {
      constexpr int I = J + static_cast<int>(iic.value);
      Vec<N> cf = bcast_vec<N, I>(x);
      static_for(std::make_index_sequence<NV>{}, [&](auto hc) {
        constexpr int H = static_cast<int>(hc.value);
        x.v[H] = _mm256_fnmadd_pd(cf.v[H], l[I].v[H], x.v[H]);
      });
    });
    // 缩放 z = D^{-1} y
    static_for(std::make_index_sequence<NV>{}, [&](auto hc) {
      constexpr int H = static_cast<int>(hc.value);
      x.v[H] = _mm256_mul_pd(x.v[H], rv.v[H]);
    });
    // 回代(逆序)
    static_for(std::make_index_sequence<N>{}, [&](auto iic) {
      constexpr int I = N - 1 - static_cast<int>(iic.value);
      Vec<N> cf = bcast_vec<N, I>(x);
      static_for(std::make_index_sequence<NV>{}, [&](auto hc) {
        constexpr int H = static_cast<int>(hc.value);
        x.v[H] = _mm256_fnmadd_pd(cf.v[H], lt[I].v[H], x.v[H]);
      });
    });
    store_row<N>(ainv, x, J);
    // 累加 |A^{-1}| 各列(行)绝对值, 最后取车道最大值即 ||A^{-1}||_inf
    acc_i0 = _mm256_add_pd(acc_i0, abs4(x.v[0]));
    if constexpr (NV == 2) acc_i1 = _mm256_add_pd(acc_i1, abs4(x.v[1]));
  });
  double norm_inv = hmax4(acc_i0);
  if constexpr (NV == 2) {
    double m1 = hmax4(acc_i1);
    if (m1 > norm_inv) norm_inv = m1;
  }
  kappa_out = norm_a * norm_inv;
  return true;
}

}  // namespace spd_avx

#endif  // __AVX2__ && __FMA__
