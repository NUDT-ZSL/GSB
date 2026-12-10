// wxgen: 按业务定义构造通报文件（pack）与投递批次描述。
//
// 用法:
//   wxgen --dir OUT --bulletins N --max-segs M --deliveries K --seed S
//         [--revised-pct 12] [--dup-pct 5] [--truncate-pct 0.5]
//
// 输出:
//   OUT/pack.wxp              全部到达事件（含重复与修订版本）按投递序拼接
//   OUT/deliveries/d_%05d.txt 每个投递批次内各通报的 "offset length"
//   OUT/meta.txt              规模与构造参数
#include "format.h"

#include <algorithm>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cmath>
#include <random>
#include <string>
#include <sys/stat.h>
#include <vector>

namespace {

struct Args {
  std::string dir = "data";
  uint64_t bulletins = 200000;
  uint32_t max_segs = 32;
  uint32_t deliveries = 20;
  uint64_t seed = 42;
  double revised_pct = 12.0;   // 有乱序修订的通报占比（%）
  double dup_pct = 5.0;        // 有重复到达的通报占比（%）
  double truncate_pct = 0.5;   // 末段被截断的通报占比（%）
  double skew = 3.0;           // 段数/载荷倾斜指数（越大越向小段倾斜）
};

Args parse(int argc, char** argv) {
  Args a;
  for (int i = 1; i < argc; i += 2) {
    std::string k = argv[i];
    if (i + 1 >= argc) { std::fprintf(stderr, "missing value for %s\n", k.c_str()); std::exit(2); }
    std::string v = argv[i + 1];
    if (k == "--dir") a.dir = v;
    else if (k == "--bulletins") a.bulletins = std::stoull(v);
    else if (k == "--max-segs") a.max_segs = std::stoul(v);
    else if (k == "--deliveries") a.deliveries = std::stoul(v);
    else if (k == "--seed") a.seed = std::stoull(v);
    else if (k == "--revised-pct") a.revised_pct = std::stod(v);
    else if (k == "--dup-pct") a.dup_pct = std::stod(v);
    else if (k == "--truncate-pct") a.truncate_pct = std::stod(v);
    else if (k == "--skew") a.skew = std::stod(v);
    else { std::fprintf(stderr, "unknown arg %s\n", k.c_str()); std::exit(2); }
  }
  return a;
}

struct Gen {
  std::mt19937_64 rng;
  uint32_t max_segs;
  double truncate_pct;
  double skew;

  double u01() { return std::generate_canonical<double, 53>(rng); }
  uint32_t rand(uint32_t lo, uint32_t hi) {  // [lo,hi]
    return lo + static_cast<uint32_t>(rng() % (hi - lo + 1));
  }

  wx::fmt::BulletinSpec make(uint64_t id, uint32_t rev) {
    wx::fmt::BulletinSpec spec;
    spec.id = id;
    spec.revision = rev;
    // 段数 1..max_segs，向小段数倾斜（u^3）
    const double u = std::pow(u01(), skew);
    const uint32_t nseg = 1 + static_cast<uint32_t>((max_segs - 1) * u);
    for (uint32_t i = 0; i < nseg; ++i) {
      wx::fmt::SegmentSpec s;
      s.route = static_cast<uint16_t>(rand(0, 63));
      s.slot = static_cast<uint16_t>(rand(0, 23));
      s.weight = static_cast<int32_t>(rand(1, 1000));
      s.valid_start = rand(0, 86399);
      const double r = u01();
      if (r < 0.02) {
        s.valid_end = s.valid_start;  // 合法退化段：起止相等
      } else {
        s.valid_end = s.valid_start + rand(1, 3600);
      }
      // 载荷 0..492 字节（段总长 20..512），向短段倾斜；约 3% 为合法空段
      const double p = u01();
      size_t plen = p < 0.03 ? 0 : static_cast<size_t>(492.0 * std::pow(p, skew));
      s.payload.resize(plen);
      for (size_t j = 0; j < plen; ++j) s.payload[j] = static_cast<char>(rng() & 0xff);
      spec.segs.push_back(std::move(s));
    }
    return spec;
  }

  std::string encode(wx::fmt::BulletinSpec& spec) {
    if (u01() * 100.0 < truncate_pct) {
      // 末段尾部超出文件末尾：截去结束标记与末段若干字节
      return wx::fmt::encode_bulletin_truncated(spec, 5 + rand(0, 20));
    }
    return wx::fmt::encode_bulletin(spec);
  }
};

}  // namespace

int main(int argc, char** argv) {
  Args args = parse(argc, argv);
  Gen gen{std::mt19937_64(args.seed), args.max_segs, args.truncate_pct, args.skew};

  std::string ddir = args.dir + "/deliveries";
  std::string cmd = "mkdir -p " + ddir;
  if (std::system(cmd.c_str()) != 0) return 1;

  // 构造到达事件流：正常通报 + 乱序修订版本 + 重复到达
  std::vector<std::string> events;
  events.reserve(static_cast<size_t>(args.bulletins * 1.2));
  uint64_t n_revised = 0, n_dup = 0;
  for (uint64_t id = 1; id <= args.bulletins; ++id) {
    const double roll = gen.u01() * 100.0;
    if (roll < args.revised_pct) {
      // 两个修订版本，乱序到达
      auto older = gen.make(id, 1000);
      auto newer = gen.make(id, 1001);
      std::string e1 = gen.encode(older);
      std::string e2 = gen.encode(newer);
      if (gen.u01() < 0.5) {
        events.push_back(std::move(e1));
        events.push_back(std::move(e2));
      } else {
        events.push_back(std::move(e2));
        events.push_back(std::move(e1));
      }
      ++n_revised;
    } else if (roll < args.revised_pct + args.dup_pct) {
      auto spec = gen.make(id, 1000);
      std::string e = gen.encode(spec);
      events.push_back(e);
      events.push_back(e);  // 重复到达
      ++n_dup;
    } else {
      auto spec = gen.make(id, 1000);
      events.push_back(gen.encode(spec));
    }
  }
  // 全局乱序（修订版本可能跨批次乱序到达）
  std::shuffle(events.begin(), events.end(), gen.rng);

  // 写 pack 与投递描述
  std::string pack_path = args.dir + "/pack.wxp";
  FILE* pack = std::fopen(pack_path.c_str(), "wb");
  if (!pack) { std::perror("pack"); return 1; }
  const uint64_t total = events.size();
  const uint64_t per = (total + args.deliveries - 1) / args.deliveries;
  uint64_t off = 0;
  std::vector<std::pair<uint64_t, uint32_t>> loc(total);
  for (uint64_t i = 0; i < total; ++i) {
    loc[i] = {off, static_cast<uint32_t>(events[i].size())};
    off += events[i].size();
  }
  for (uint64_t i = 0; i < total; ++i)
    std::fwrite(events[i].data(), 1, events[i].size(), pack);
  std::fclose(pack);

  for (uint32_t d = 0; d < args.deliveries; ++d) {
    char name[64];
    std::snprintf(name, sizeof name, "/d_%05u.txt", d);
    FILE* f = std::fopen((ddir + name).c_str(), "w");
    const uint64_t lo = static_cast<uint64_t>(d) * per;
    const uint64_t hi = std::min(total, lo + per);
    for (uint64_t i = lo; i < hi; ++i) std::fprintf(f, "%llu %u\n", (unsigned long long)loc[i].first, loc[i].second);
    std::fclose(f);
  }

  FILE* meta = std::fopen((args.dir + "/meta.txt").c_str(), "w");
  std::fprintf(meta, "bulletins=%llu\n", (unsigned long long)args.bulletins);
  std::fprintf(meta, "arrivals=%llu\n", (unsigned long long)total);
  std::fprintf(meta, "deliveries=%u\n", args.deliveries);
  std::fprintf(meta, "max_segs=%u\n", args.max_segs);
  std::fprintf(meta, "seed=%llu\n", (unsigned long long)args.seed);
  std::fprintf(meta, "revised=%llu\n", (unsigned long long)n_revised);
  std::fprintf(meta, "duplicated=%llu\n", (unsigned long long)n_dup);
  std::fprintf(meta, "duprev_arrival_pct=%.3f\n",
               100.0 * (total - args.bulletins) / total);
  std::fclose(meta);

  std::printf("pack=%s arrivals=%llu bytes=%llu revised=%llu dup=%llu duprev=%.2f%%\n",
              pack_path.c_str(), (unsigned long long)total, (unsigned long long)off,
              (unsigned long long)n_revised, (unsigned long long)n_dup,
              100.0 * (total - args.bulletins) / total);
  return 0;
}
