// 批次与外部调用帧生成器：固定整数种子 -> 确定性矩阵批次 + 独立参考解(真值)。
// 用法:
//   genbatch --seed 42 --sizes 4,6,8 --batch-size 4096 (其余参数见下)
//            --near-singular-ratio 0.3 --repeats 30 --out-dir data/r30
// 输出: frames.bin(调用帧) truth.bin(逐矩阵逆真值+参考标记) meta.txt(配置回执)

#include "common.h"

#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>

namespace {

// 独立参考解: long double Gauss-Jordan 部分主元求逆(与交付内核算法完全独立)。
// 对 kappa <= 1e8 的矩阵, 80-bit 扩展精度下相对误差 ~1e-11 量级, 可作真值。
void reference_inverse_ld(int n, const double* a, double* ainv, long double& kappa) {
  const int w = 2 * n;
  std::vector<long double> aug(static_cast<size_t>(n) * w, 0.0L);
  for (int i = 0; i < n; ++i) {
    for (int j = 0; j < n; ++j) aug[i * w + j] = a[i * n + j];
    aug[i * w + n + i] = 1.0L;
  }
  for (int col = 0; col < n; ++col) {
    int piv = col;
    long double best = fabsl(aug[col * w + col]);
    for (int r = col + 1; r < n; ++r) {
      long double v = fabsl(aug[r * w + col]);
      if (v > best) { best = v; piv = r; }
    }
    if (piv != col)
      for (int j = 0; j < w; ++j) std::swap(aug[col * w + j], aug[piv * w + j]);
    long double d = aug[col * w + col];
    if (d == 0.0L) d = 1e-4900L;
    for (int j = 0; j < w; ++j) aug[col * w + j] /= d;
    for (int r = 0; r < n; ++r) {
      if (r == col) continue;
      long double f = aug[r * w + col];
      if (f == 0.0L) continue;
      for (int j = 0; j < w; ++j) aug[r * w + j] -= f * aug[col * w + j];
    }
  }
  long double na = 0.0L, ni = 0.0L;
  for (int i = 0; i < n; ++i) {
    long double sa = 0.0L, si = 0.0L;
    for (int j = 0; j < n; ++j) {
      sa += fabsl(static_cast<long double>(a[i * n + j]));
      si += fabsl(aug[i * w + n + j]);
    }
    if (sa > na) na = sa;
    if (si > ni) ni = si;
  }
  kappa = na * ni;
  for (int i = 0; i < n; ++i)
    for (int j = 0; j < n; ++j) ainv[i * n + j] = static_cast<double>(aug[i * w + n + j]);
}

// 满秩(良态)对称正定: A = s * L L^T
void gen_well_conditioned(spd::Rng& rng, int n, double* a) {
  std::vector<long double> l(static_cast<size_t>(n) * n, 0.0L);
  for (int i = 0; i < n; ++i) {
    l[i * n + i] = rng.range(0.8, 1.6);
    for (int j = 0; j < i; ++j) l[i * n + j] = rng.range(-0.25, 0.25);
  }
  long double s = rng.range(0.5, 2.0);
  for (int i = 0; i < n; ++i)
    for (int j = 0; j <= i; ++j) {
      long double acc = 0.0L;
      for (int k = 0; k <= j; ++k) acc += l[i * n + k] * l[j * n + k];
      acc *= s;
      a[i * n + j] = static_cast<double>(acc);
      a[j * n + i] = a[i * n + j];
    }
}

// 近奇异对称正定: A = s * Q D Q^T, lambda_min = 10^-u, u in [7.0, 7.5]。
// 小特征值对应特征向量各分量 |v_i| >= ~0.17, 保证逆矩阵所有元素同量级,
// 逐元素相对误差判据对每个元素都有意义。
void gen_near_singular(spd::Rng& rng, int n, double* a) {
  std::vector<long double> q(static_cast<size_t>(n) * n, 0.0L);  // 列主序逻辑: q[col*n+row]
  // 最后一列: 小特征值特征向量, 分量有界远离 0。
  {
    std::vector<long double> v(n);
    long double norm = 0.0L;
    for (int i = 0; i < n; ++i) {
      double mag = rng.range(0.5, 1.0);
      double sgn = rng.uniform() < 0.5 ? -1.0 : 1.0;
      v[i] = sgn * mag;
      norm += v[i] * v[i];
    }
    norm = sqrtl(norm);
    for (int i = 0; i < n; ++i) q[(n - 1) * n + i] = v[i] / norm;
  }
  // 其余列: 随机向量对已有列做两次 Gram-Schmidt 正交化。
  for (int col = 0; col < n - 1; ++col) {
    std::vector<long double> v(n);
    for (int i = 0; i < n; ++i) v[i] = rng.range(-1.0, 1.0);
    for (int pass = 0; pass < 2; ++pass) {
      // 已确定的列: 最后一列(小特征向量)与列 0..col-1。
      for (int c = 0; c < col; ++c) {
        long double dot = 0.0L;
        for (int i = 0; i < n; ++i) dot += v[i] * q[c * n + i];
        for (int i = 0; i < n; ++i) v[i] -= dot * q[c * n + i];
      }
      {
        long double dot = 0.0L;
        for (int i = 0; i < n; ++i) dot += v[i] * q[(n - 1) * n + i];
        for (int i = 0; i < n; ++i) v[i] -= dot * q[(n - 1) * n + i];
      }
    }
    long double norm = 0.0L;
    for (int i = 0; i < n; ++i) norm += v[i] * v[i];
    norm = sqrtl(norm);
    for (int i = 0; i < n; ++i) q[col * n + i] = v[i] / norm;
  }
  // 特征值: 前 n-1 个 in [0.5, 2], 最小为 10^-u。
  std::vector<long double> lam(n);
  for (int i = 0; i < n - 1; ++i) lam[i] = rng.range(0.5, 2.0);
  lam[n - 1] = powl(10.0L, -rng.range(7.0, 7.5));
  long double s = rng.range(0.5, 2.0);
  for (int i = 0; i < n; ++i)
    for (int j = 0; j <= i; ++j) {
      long double acc = 0.0L;
      for (int k = 0; k < n; ++k) acc += q[k * n + i] * lam[k] * q[k * n + j];
      acc *= s;
      a[i * n + j] = static_cast<double>(acc);
      a[j * n + i] = a[i * n + j];
    }
}

void write_header(FILE* f, const char* magic, std::uint32_t count) {
  spd::FileHeader h{};
  std::memcpy(h.magic, magic, 8);
  h.version = spd::kFormatVersion;
  h.count = count;
  std::fwrite(&h, sizeof(h), 1, f);
}

}  // namespace

int main(int argc, char** argv) {
  std::uint64_t seed = 42;
  std::string sizes_arg = "4,6,8";
  long batch = 4096;
  double ratio = 0.0;
  long repeats = 30;
  std::string out_dir = "data/out";

  for (int i = 1; i < argc; ++i) {
    std::string k = argv[i];
    auto need = [&](const char* name) -> std::string {
      if (i + 1 >= argc) { std::fprintf(stderr, "missing value for %s\n", name); std::exit(2); }
      return argv[++i];
    };
    if (k == "--seed") seed = std::strtoull(need("--seed").c_str(), nullptr, 10);
    else if (k == "--sizes") sizes_arg = need("--sizes");
    else if (k == "--batch-size") batch = std::strtol(need("--batch-size").c_str(), nullptr, 10);
    else if (k == "--near-singular-ratio") ratio = std::strtod(need("--near-singular-ratio").c_str(), nullptr);
    else if (k == "--repeats") repeats = std::strtol(need("--repeats").c_str(), nullptr, 10);
    else if (k == "--out-dir") out_dir = need("--out-dir");
    else { std::fprintf(stderr, "unknown arg: %s\n", k.c_str()); return 2; }
  }

  std::vector<int> sizes;
  {
    size_t pos = 0;
    while (pos <= sizes_arg.size()) {
      size_t comma = sizes_arg.find(',', pos);
      std::string tok = sizes_arg.substr(pos, comma == std::string::npos ? comma : comma - pos);
      if (!tok.empty()) sizes.push_back(std::atoi(tok.c_str()));
      if (comma == std::string::npos) break;
      pos = comma + 1;
    }
  }
  if (sizes.empty() || batch <= 0) { std::fprintf(stderr, "bad config\n"); return 2; }

  std::string mk = "mkdir -p " + out_dir;
  if (std::system(mk.c_str()) != 0) return 1;
  std::string frames_path = out_dir + "/frames.bin";
  std::string truth_path = out_dir + "/truth.bin";
  std::string meta_path = out_dir + "/meta.txt";

  FILE* ff = std::fopen(frames_path.c_str(), "wb");
  FILE* tf = std::fopen(truth_path.c_str(), "wb");
  if (!ff || !tf) { std::fprintf(stderr, "cannot open output\n"); return 1; }
  write_header(ff, spd::kFramesMagic, static_cast<std::uint32_t>(batch));
  write_header(tf, spd::kTruthMagic, static_cast<std::uint32_t>(batch));

  spd::Rng rng(seed);
  long near_count = 0;
  std::vector<double> a, ainv;
  for (long idx = 0; idx < batch; ++idx) {
    int n = sizes[rng.next() % sizes.size()];
    bool near_singular = rng.uniform() < ratio;
    if (near_singular) ++near_count;
    a.assign(static_cast<size_t>(n) * n, 0.0);
    ainv.assign(static_cast<size_t>(n) * n, 0.0);
    if (near_singular) gen_near_singular(rng, n, a.data());
    else gen_well_conditioned(rng, n, a.data());

    long double kappa = 0.0L;
    reference_inverse_ld(n, a.data(), ainv.data(), kappa);
    std::uint32_t ref_flags = 0;
    if (kappa > static_cast<long double>(spd::kCondIllThreshold))
      ref_flags = spd::kFlagIllConditioned | spd::kFlagDegraded;

    std::uint32_t id32 = static_cast<std::uint32_t>(idx);
    std::uint32_t n32 = static_cast<std::uint32_t>(n);
    std::fwrite(&id32, 4, 1, ff);
    std::fwrite(&n32, 4, 1, ff);
    std::fwrite(a.data(), sizeof(double), a.size(), ff);
    std::uint32_t pad = 0;
    std::fwrite(&id32, 4, 1, tf);
    std::fwrite(&n32, 4, 1, tf);
    std::fwrite(&ref_flags, 4, 1, tf);
    std::fwrite(&pad, 4, 1, tf);
    std::fwrite(ainv.data(), sizeof(double), ainv.size(), tf);
  }
  std::fclose(ff);
  std::fclose(tf);

  FILE* mf = std::fopen(meta_path.c_str(), "w");
  std::fprintf(mf,
      "seed=%llu\nsizes=%s\nbatch_size=%ld\nnear_singular_ratio=%.6f\n"
      "near_singular_count=%ld\nrepeats=%ld\nframes=frames.bin\ntruth=truth.bin\n",
      static_cast<unsigned long long>(seed), sizes_arg.c_str(), batch, ratio,
      near_count, repeats);
  std::fclose(mf);
  std::fprintf(stderr, "genbatch: seed=%llu batch=%ld near=%ld (%.1f%%) -> %s\n",
      static_cast<unsigned long long>(seed), batch, near_count,
      100.0 * near_count / batch, out_dir.c_str());
  return 0;
}
