#pragma once
// 公共定义：外部调用帧格式、真值文件格式、标记位、判据阈值、
// 确定性随机数、POSIX 计时与常驻内存读取。
// 所有多字节字段按本机 little-endian 落盘；同一台机器上可重放。

#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <ctime>
#include <string>

namespace spd {

// ---------- 文件格式 ----------
// 调用帧文件 frames.bin:
//   header: magic[8]="SPDFR01", u32 version, u32 frame_count, u32 reserved[4]
//   每帧:   u32 matrix_id, u32 n, double a[n*n] (行主序, 对称正定或近奇异)
// 真值文件 truth.bin:
//   header: magic[8]="SPDT01", u32 version, u32 record_count, u32 reserved[4]
//   每条:   u32 matrix_id, u32 n, u32 ref_flags, u32 pad, double inv[n*n]
inline constexpr char kFramesMagic[8] = {'S','P','D','F','R','0','1','\0'};
inline constexpr char kTruthMagic[8]  = {'S','P','D','T','0','1','\0','\0'};
inline constexpr std::uint32_t kFormatVersion = 1;

struct FileHeader {
  char magic[8];
  std::uint32_t version;
  std::uint32_t count;
  std::uint32_t reserved[4];
};

// ---------- 标记位 ----------
inline constexpr unsigned kFlagIllConditioned = 1u << 0;  // 病态: 条件数估计超过阈值
inline constexpr unsigned kFlagDegraded       = 1u << 1;  // 降级: 需按降级路径处理(判据同上)

// 参考判据: kappa_hat = ||A||_inf * ||A^{-1}||_inf > kCondIllThreshold
// 生成数据时满秩类 kappa <= ~1e3, 近奇异类 kappa >= ~3e6, 阈值两侧裕量 >300x,
// 因此内核(double)与参考判据(long double 真值)的标记必然一致。
inline constexpr double kCondIllThreshold = 1.0e6;

// 误差判据: 逐元素相对误差(分母带范数下限)上限
inline constexpr double kRelErrTol = 1.0e-6;

// ---------- 确定性随机数(跨运行逐位一致) ----------
struct Rng {
  std::uint64_t s;
  explicit Rng(std::uint64_t seed) : s(seed ? seed : 0x9E3779B97F4A7C15ull) {}
  std::uint64_t next() {  // splitmix64, 全平台确定
    std::uint64_t z = (s += 0x9E3779B97F4A7C15ull);
    z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ull;
    z = (z ^ (z >> 27)) * 0x94D049BB133111EBull;
    return z ^ (z >> 31);
  }
  double uniform() {  // [0,1)
    return static_cast<double>(next() >> 11) * (1.0 / 9007199254740992.0);
  }
  double range(double lo, double hi) { return lo + (hi - lo) * uniform(); }
};

// ---------- POSIX 计时 ----------
inline double now_sec() {
  timespec ts;
  clock_gettime(CLOCK_MONOTONIC, &ts);
  return static_cast<double>(ts.tv_sec) + 1.0e-9 * static_cast<double>(ts.tv_nsec);
}

// ---------- 峰值常驻内存 (kB), 失败返回 0 ----------
inline long peak_rss_kb() {
  FILE* f = std::fopen("/proc/self/status", "r");
  if (!f) return 0;
  char line[256];
  long kb = 0;
  while (std::fgets(line, sizeof(line), f)) {
    if (std::strncmp(line, "VmHWM:", 6) == 0) {
      kb = std::strtol(line + 6, nullptr, 10);
      break;
    }
  }
  std::fclose(f);
  return kb;
}

inline long cur_rss_kb() {
  FILE* f = std::fopen("/proc/self/status", "r");
  if (!f) return 0;
  char line[256];
  long kb = 0;
  while (std::fgets(line, sizeof(line), f)) {
    if (std::strncmp(line, "VmRSS:", 6) == 0) {
      kb = std::strtol(line + 6, nullptr, 10);
      break;
    }
  }
  std::fclose(f);
  return kb;
}

}  // namespace spd
