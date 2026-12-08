// 校验器：对照两个性能汇总文件(交付内核 vs 参考实现), 检查业务达标项。
// 用法: verify --kernel k.perf --reference r.perf
//   [--min-speedup 3] [--max-p95-ratio 0.5] [--max-max-ratio 1.5]
//   [--max-rel-err 1e-6] [--max-rss-kb 262144]
// 全部通过退出码 0, 否则 1。检查项逐行打印 PASS/FAIL。

#include "common.h"

#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <map>
#include <string>

namespace {

std::map<std::string, std::string> load_perf(const std::string& path) {
  std::map<std::string, std::string> kv;
  FILE* f = std::fopen(path.c_str(), "r");
  if (!f) { std::fprintf(stderr, "cannot open %s\n", path.c_str()); std::exit(2); }
  char line[512];
  while (std::fgets(line, sizeof(line), f)) {
    char* eq = std::strchr(line, '=');
    if (!eq) continue;
    *eq = '\0';
    std::string v = eq + 1;
    while (!v.empty() && (v.back() == '\n' || v.back() == '\r')) v.pop_back();
    kv[line] = v;
  }
  std::fclose(f);
  return kv;
}

double getd(const std::map<std::string, std::string>& kv, const char* k) {
  auto it = kv.find(k);
  if (it == kv.end()) { std::fprintf(stderr, "missing key %s\n", k); std::exit(2); }
  return std::strtod(it->second.c_str(), nullptr);
}

}  // namespace

int main(int argc, char** argv) {
  std::string kpath, rpath;
  double min_speedup = 3.0, max_p95_ratio = 0.5, max_max_ratio = 1.5;
  double max_rel_err = spd::kRelErrTol;
  double max_rss_kb = 256.0 * 1024.0;
  for (int i = 1; i < argc; ++i) {
    std::string k = argv[i];
    auto need = [&](const char* name) -> std::string {
      if (i + 1 >= argc) { std::fprintf(stderr, "missing value for %s\n", name); std::exit(2); }
      return argv[++i];
    };
    if (k == "--kernel") kpath = need("--kernel");
    else if (k == "--reference") rpath = need("--reference");
    else if (k == "--min-speedup") min_speedup = std::strtod(need("--min-speedup").c_str(), nullptr);
    else if (k == "--max-p95-ratio") max_p95_ratio = std::strtod(need("--max-p95-ratio").c_str(), nullptr);
    else if (k == "--max-max-ratio") max_max_ratio = std::strtod(need("--max-max-ratio").c_str(), nullptr);
    else if (k == "--max-rel-err") max_rel_err = std::strtod(need("--max-rel-err").c_str(), nullptr);
    else if (k == "--max-rss-kb") max_rss_kb = std::strtod(need("--max-rss-kb").c_str(), nullptr);
    else { std::fprintf(stderr, "unknown arg: %s\n", k.c_str()); return 2; }
  }
  auto kp = load_perf(kpath);
  auto rp = load_perf(rpath);

  int fails = 0;
  auto check = [&](const char* name, bool ok, const char* detail) {
    std::printf("%-4s %s (%s)\n", ok ? "PASS" : "FAIL", name, detail);
    if (!ok) ++fails;
  };
  char buf[256];

  double krel = getd(kp, "max_rel_err");
  std::snprintf(buf, sizeof(buf), "max_rel_err=%.3e tol=%.1e", krel, max_rel_err);
  check("kernel_rel_err", krel <= max_rel_err, buf);

  double kfm = getd(kp, "flag_mismatches");
  std::snprintf(buf, sizeof(buf), "flag_mismatches=%.0f", kfm);
  check("kernel_flag_match", kfm == 0.0, buf);

  double kfail = getd(kp, "fail_count");
  std::snprintf(buf, sizeof(buf), "fail_count=%.0f", kfail);
  check("kernel_fail_count", kfail == 0.0, buf);

  double kcalls = getd(kp, "calls");
  std::snprintf(buf, sizeof(buf), "calls=%.0f need>=100000", kcalls);
  check("kernel_call_volume", kcalls >= 100000.0, buf);

  double kt = getd(kp, "throughput_calls_per_s");
  double rt = getd(rp, "throughput_calls_per_s");
  std::snprintf(buf, sizeof(buf), "kernel=%.0f ref=%.0f ratio=%.2f need>=%.2f",
                kt, rt, kt / rt, min_speedup);
  check("throughput_speedup", kt >= min_speedup * rt, buf);

  double kp95 = getd(kp, "p95_us"), rp95 = getd(rp, "p95_us");
  std::snprintf(buf, sizeof(buf), "kernel=%.3fus ref=%.3fus ratio=%.3f need<=%.2f",
                kp95, rp95, kp95 / rp95, max_p95_ratio);
  check("p95_ratio", kp95 <= max_p95_ratio * rp95, buf);

  double kmax = getd(kp, "max_us"), rmax = getd(rp, "max_us");
  std::snprintf(buf, sizeof(buf), "kernel=%.3fus ref=%.3fus ratio=%.3f need<=%.2f",
                kmax, rmax, kmax / rmax, max_max_ratio);
  check("max_latency_ratio", kmax <= max_max_ratio * rmax, buf);

  double khwm = getd(kp, "vmhwm_kb");
  std::snprintf(buf, sizeof(buf), "vmhwm=%.0fKB limit=%.0fKB", khwm, max_rss_kb);
  check("peak_rss_limit", khwm <= max_rss_kb, buf);

  std::printf("%s\n", fails == 0 ? "ALL_PASS" : "SOME_FAIL");
  return fails == 0 ? 0 : 1;
}
