// 基准运行器：模拟外部进程高频调用求解内核/参考实现。
// 流式读取调用帧(定长块, 内存占用与批大小无关)。
// 两个测量阶段(同一输入顺序):
//   1) 计时延迟阶段: 逐次调用 clock_gettime 夹测, 产出 p95/最长耗时与逐矩阵误差档案;
//   2) 吞吐阶段: 无逐次插装的紧循环, 整批墙钟测吞吐(不含逐次计时插装开销)。
// 用法:
//   runner --impl kernel|reference --frames F --truth T --repeats R (其余参数见下)
//          --archive out.archive --perf out.perf [--warmup 1]

#include "common.h"
#include "kernel.h"
#include "reference.h"

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>

namespace {

constexpr size_t kChunkFrames = 512;   // 流式块大小: 内存占用与批大小解耦
constexpr int kMaxN = 32;

struct Frame {
  std::uint32_t id;
  std::uint32_t n;
  double a[kMaxN * kMaxN];
};

struct Truth {
  std::uint32_t id;
  std::uint32_t n;
  std::uint32_t ref_flags;
  double inv[kMaxN * kMaxN];
};

bool read_header(FILE* f, const char* magic, std::uint32_t& count) {
  spd::FileHeader h{};
  if (std::fread(&h, sizeof(h), 1, f) != 1) return false;
  if (std::memcmp(h.magic, magic, 8) != 0 || h.version != spd::kFormatVersion) return false;
  count = h.count;
  return true;
}

bool read_frame(FILE* f, Frame& fr) {
  std::uint32_t hdr[2];
  if (std::fread(hdr, 4, 2, f) != 2) return false;
  fr.id = hdr[0];
  fr.n = hdr[1];
  if (fr.n == 0 || fr.n > kMaxN) return false;
  return std::fread(fr.a, sizeof(double), static_cast<size_t>(fr.n) * fr.n, f) ==
         static_cast<size_t>(fr.n) * fr.n;
}

bool read_truth(FILE* f, Truth& tr) {
  std::uint32_t hdr[4];
  if (std::fread(hdr, 4, 4, f) != 4) return false;
  tr.id = hdr[0];
  tr.n = hdr[1];
  tr.ref_flags = hdr[2];
  if (tr.n == 0 || tr.n > kMaxN) return false;
  return std::fread(tr.inv, sizeof(double), static_cast<size_t>(tr.n) * tr.n, f) ==
         static_cast<size_t>(tr.n) * tr.n;
}

// 逐元素最大相对误差(分母带范数下限, 避免近零元素除爆)。
double max_rel_err(int n, const double* got, const double* truth) {
  double tmax = 0.0;
  for (int i = 0; i < n * n; ++i) tmax = std::max(tmax, std::fabs(truth[i]));
  double floor_v = tmax * 1e-6;
  double worst = 0.0;
  for (int i = 0; i < n * n; ++i) {
    double denom = std::max(std::fabs(truth[i]), floor_v);
    double e = std::fabs(got[i] - truth[i]) / denom;
    if (e > worst) worst = e;
  }
  return worst;
}

// 残差指标: ||A * Ainv - I||_inf
double residual_inf(int n, const double* a, const double* ainv) {
  double worst = 0.0;
  for (int i = 0; i < n; ++i) {
    double rowsum = 0.0;
    for (int j = 0; j < n; ++j) {
      double s = (i == j) ? -1.0 : 0.0;
      for (int k = 0; k < n; ++k) s += a[i * n + k] * ainv[k * n + j];
      rowsum += std::fabs(s);
    }
    if (rowsum > worst) worst = rowsum;
  }
  return worst;
}

}  // namespace

int main(int argc, char** argv) {
  std::string impl = "kernel";
  std::string frames_path, truth_path, archive_path, perf_path;
  long repeats = 1;
  long warmup = 1;

  for (int i = 1; i < argc; ++i) {
    std::string k = argv[i];
    auto need = [&](const char* name) -> std::string {
      if (i + 1 >= argc) { std::fprintf(stderr, "missing value for %s\n", name); std::exit(2); }
      return argv[++i];
    };
    if (k == "--impl") impl = need("--impl");
    else if (k == "--frames") frames_path = need("--frames");
    else if (k == "--truth") truth_path = need("--truth");
    else if (k == "--repeats") repeats = std::strtol(need("--repeats").c_str(), nullptr, 10);
    else if (k == "--warmup") warmup = std::strtol(need("--warmup").c_str(), nullptr, 10);
    else if (k == "--archive") archive_path = need("--archive");
    else if (k == "--perf") perf_path = need("--perf");
    else { std::fprintf(stderr, "unknown arg: %s\n", k.c_str()); return 2; }
  }
  if (impl != "kernel" && impl != "reference") {
    std::fprintf(stderr, "--impl must be kernel|reference\n");
    return 2;
  }
  // 直接调用(非函数指针), 避免每次调用的间接跳转。
  const bool use_kernel = (impl == "kernel");
  auto solve = [&](int n, const double* a, double* ainv) -> unsigned {
    if (use_kernel) return spd_inverse(n, a, ainv);
    return spd_inverse_reference(n, a, ainv);
  };

  FILE* af = archive_path.empty() ? nullptr : std::fopen(archive_path.c_str(), "w");
  if (!archive_path.empty() && !af) { std::fprintf(stderr, "cannot open archive\n"); return 1; }

  std::vector<double> latencies;
  latencies.reserve(static_cast<size_t>(repeats) * 65536);
  // 吞吐阶段帧缓冲: 提前分配并触页, 保证后续稳态 RSS 探针不受一次性分配影响。
  std::vector<Frame> tbuf(kChunkFrames);

  double ainv[kMaxN * kMaxN];
  double max_rel = 0.0, max_res = 0.0;
  unsigned long flag_mismatches = 0, fail_count = 0, total_calls = 0;
  double solve_time_sum = 0.0;
  double loop_t0 = spd::now_sec();
  long rss_after_warmup = 0;

  for (long round = 0; round < repeats + warmup; ++round) {
    bool timed = round >= warmup;
    long timed_round = round - warmup;
    FILE* ff = std::fopen(frames_path.c_str(), "rb");
    FILE* tf = std::fopen(truth_path.c_str(), "rb");
    if (!ff || !tf) { std::fprintf(stderr, "cannot open frames/truth\n"); return 1; }
    std::uint32_t fc = 0, tc = 0;
    if (!read_header(ff, spd::kFramesMagic, fc) || !read_header(tf, spd::kTruthMagic, tc) || fc != tc) {
      std::fprintf(stderr, "bad or mismatched frames/truth files\n");
      return 1;
    }
    std::uint32_t done = 0;
    while (done < fc) {
      std::uint32_t chunk = std::min<std::uint32_t>(kChunkFrames, fc - done);
      for (std::uint32_t c = 0; c < chunk; ++c) {
        Frame fr{};
        Truth tr{};
        if (!read_frame(ff, fr) || !read_truth(tf, tr) || fr.id != tr.id || fr.n != tr.n) {
          std::fprintf(stderr, "frame/truth stream mismatch\n");
          return 1;
        }
        int n = static_cast<int>(fr.n);
        double t0 = spd::now_sec();
        unsigned flags = solve(n, fr.a, ainv);
        double t1 = spd::now_sec();
        if (!timed) continue;

        double dt = t1 - t0;
        latencies.push_back(dt);
        solve_time_sum += dt;
        ++total_calls;

        double rel = max_rel_err(n, ainv, tr.inv);
        double res = residual_inf(n, fr.a, ainv);
        if (rel > max_rel) max_rel = rel;
        if (res > max_res) max_res = res;
        unsigned ref_ill = tr.ref_flags & spd::kFlagIllConditioned;
        unsigned ref_deg = tr.ref_flags & spd::kFlagDegraded;
        unsigned got_ill = flags & spd::kFlagIllConditioned;
        unsigned got_deg = flags & spd::kFlagDegraded;
        bool flag_match = (ref_ill == got_ill) && (ref_deg == got_deg);
        if (!flag_match) ++flag_mismatches;
        bool pass = flag_match && rel <= spd::kRelErrTol;
        if (!pass) ++fail_count;
        if (af) {
          std::fprintf(af,
              "round=%ld id=%u n=%u rel_err=%.9e residual=%.9e "
              "flag_ill=%u flag_deg=%u ref_ill=%u ref_deg=%u flag_match=%u pass=%u\n",
              timed_round, fr.id, fr.n, rel, res,
              got_ill ? 1u : 0u, got_deg ? 1u : 0u,
              ref_ill ? 1u : 0u, ref_deg ? 1u : 0u,
              flag_match ? 1u : 0u, pass ? 1u : 0u);
        }
      }
      done += chunk;
    }
    std::fclose(ff);
    std::fclose(tf);
    if (round == warmup - 1) rss_after_warmup = spd::cur_rss_kb();
  }
  long rss_after_timed = spd::cur_rss_kb();  // 延迟向量等已全部就位, 进入稳态
  if (af) std::fclose(af);

  // 吞吐阶段: 同一输入顺序、无逐次插装的整批求解时间测量。
  // 按 512 帧块计时(每块两次 clock, 插装开销 <0.1ns/帧), 块内纯求解;
  // 文件 I/O 在计时区间外, 帧缓冲定长, 内存占用与批大小无关。
  unsigned long tput_calls = 0;
  unsigned long checksum = 0;
  double tput_solve = 0.0;
  for (long round = 0; round < repeats; ++round) {
    FILE* ff = std::fopen(frames_path.c_str(), "rb");
    if (!ff) { std::fprintf(stderr, "cannot open frames\n"); return 1; }
    std::uint32_t fc = 0;
    if (!read_header(ff, spd::kFramesMagic, fc)) return 1;
    for (std::uint32_t done = 0; done < fc;) {
      std::uint32_t chunk = std::min<std::uint32_t>(kChunkFrames, fc - done);
      for (std::uint32_t c = 0; c < chunk; ++c)
        if (!read_frame(ff, tbuf[c])) return 1;
      double t0 = spd::now_sec();
      for (std::uint32_t c = 0; c < chunk; ++c) {
        checksum += solve(static_cast<int>(tbuf[c].n), tbuf[c].a, ainv);
        ++tput_calls;
      }
      tput_solve += spd::now_sec() - t0;
      done += chunk;
    }
    std::fclose(ff);
  }
  double loop_wall = spd::now_sec() - loop_t0;

  std::sort(latencies.begin(), latencies.end());
  double p95 = 0.0, maxlat = 0.0;
  if (!latencies.empty()) {
    size_t idx = static_cast<size_t>(0.95 * (latencies.size() - 1));
    p95 = latencies[idx];
    maxlat = latencies.back();
  }
  double throughput = tput_solve > 0.0 ? tput_calls / tput_solve : 0.0;
  long hwm = spd::peak_rss_kb();
  long rss_end = spd::cur_rss_kb();

  FILE* pf = perf_path.empty() ? stdout : std::fopen(perf_path.c_str(), "w");
  if (!pf) { std::fprintf(stderr, "cannot open perf output\n"); return 1; }
  std::fprintf(pf,
      "impl=%s\ncalls=%lu\nrepeats=%ld\n"
      "solve_time_s=%.6f\nloop_wall_s=%.6f\ntput_solve_s=%.6f\nchecksum=%lu\n"
      "throughput_calls_per_s=%.3f\np95_us=%.3f\nmax_us=%.3f\n"
      "vmhwm_kb=%ld\nmax_rel_err=%.9e\nmax_residual=%.9e\n"
      "flag_mismatches=%lu\nfail_count=%lu\n"
      "rss_after_warmup_kb=%ld\nrss_after_timed_kb=%ld\nrss_end_kb=%ld\n",
      impl.c_str(), total_calls, repeats,
      solve_time_sum, loop_wall, tput_solve, checksum,
      throughput, p95 * 1e6, maxlat * 1e6,
      hwm, max_rel, max_res,
      flag_mismatches, fail_count,
      rss_after_warmup, rss_after_timed, rss_end);
  if (pf != stdout) std::fclose(pf);
  return 0;
}
