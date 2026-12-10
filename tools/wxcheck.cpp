// wxcheck: 内核输出 vs 独立逐条核对的差异定位。
//
// 用法: wxcheck --dir DATA
//   1) 内核按投递批次归约，独立核对器逐条解码同一 pack，逐通报逐段比对；
//   2) 存在差异时给出首批差异的通报标识、段序号与受影响航线时段键；
//   3) 差异为零时明确给出无差异结论，并报告合法空段/合法退化段/被截断段处置；
//   4) 校验分批送入与整批一次送入的全局汇总逐键一致；
//   5) 导出重复/乱序修订处置记录 dispositions.txt。
#include "format.h"
#include "refcheck.h"
#include "wx/kernel.h"

#include <algorithm>
#include <cinttypes>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>

namespace {

std::vector<std::vector<wx::DeliveryEntry>> load_deliveries(const std::string& dir,
                                                            uint32_t count) {
  std::vector<std::vector<wx::DeliveryEntry>> out(count);
  for (uint32_t d = 0; d < count; ++d) {
    char name[64];
    std::snprintf(name, sizeof name, "/deliveries/d_%05u.txt", d);
    FILE* f = std::fopen((dir + name).c_str(), "r");
    if (!f) { std::perror(name); std::exit(1); }
    unsigned long long off;
    unsigned len;
    while (std::fscanf(f, "%llu %u", &off, &len) == 2)
      out[d].push_back({off, len});
    std::fclose(f);
  }
  return out;
}

uint32_t meta_value(const std::string& dir, const char* key) {
  FILE* f = std::fopen((dir + "/meta.txt").c_str(), "r");
  if (!f) { std::perror("meta.txt"); std::exit(1); }
  char k[64];
  unsigned long long v;
  uint32_t result = 0;
  while (std::fscanf(f, "%63[^=]=%llu\n", k, &v) == 2)
    if (std::strcmp(k, key) == 0) result = static_cast<uint32_t>(v);
  std::fclose(f);
  return result;
}

}  // namespace

int main(int argc, char** argv) {
  std::string dir = "data";
  for (int i = 1; i + 1 < argc; i += 2)
    if (std::string(argv[i]) == "--dir") dir = argv[i + 1];

  const uint32_t deliveries = meta_value(dir, "deliveries");
  auto batches = load_deliveries(dir, deliveries);
  const std::string pack_path = dir + "/pack.wxp";

  wx::Kernel kernel;
  kernel.begin_round();
  wx::ref::Reducer ref;

  std::vector<wx::AuditSeg> audit;
  kernel.set_audit_sink([&](const wx::AuditSeg& a) { audit.push_back(a); });

  uint64_t seg_diffs = 0, sum_diffs = 0;
  uint64_t arrivals = 0;
  std::string buf;

  FILE* pack = std::fopen(pack_path.c_str(), "rb");
  if (!pack) { std::perror("pack"); return 1; }

  for (const auto& entries : batches) {
    for (const auto& e : entries) {
      buf.resize(e.length);
      if (std::fseek(pack, static_cast<long>(e.offset), SEEK_SET) != 0 ||
          std::fread(buf.data(), 1, buf.size(), pack) != buf.size()) {
        std::fprintf(stderr, "pack read failed\n");
        return 1;
      }
      audit.clear();
      const wx::ProcessResult kres = kernel.process_bulletin(buf);
      const bool k_malformed = (kres == wx::ProcessResult::Malformed);
      wx::ref::RefBulletin rb = wx::ref::decode_one(buf);
      ref.add(rb);
      ++arrivals;

      if (k_malformed == rb.ok) {
        if (seg_diffs < 10)
          std::printf("差异: 通报=%" PRIu64 " 内核合法性=%d 核对合法性=%d\n",
                      rb.id, (int)!k_malformed, (int)rb.ok);
        ++seg_diffs;
        continue;
      }
      if (!rb.ok) continue;
      // 逐段比对（段序号、处置分类、航线时段键、贡献）
      const size_t n = std::max(audit.size(), rb.segs.size());
      for (size_t i = 0; i < n; ++i) {
        const bool ka = i < audit.size(), ra = i < rb.segs.size();
        bool same = ka && ra && audit[i].seg_seq == rb.segs[i].seq &&
                    (int)audit[i].cls == rb.segs[i].cls &&
                    audit[i].key == rb.segs[i].key &&
                    audit[i].value == rb.segs[i].value;
        if (!same) {
          if (seg_diffs < 10) {
            std::printf("差异: 通报=%" PRIu64 " 段序号=%u ", rb.id,
                        static_cast<unsigned>(i));
            if (ka)
              std::printf("内核[类=%d 键=%u:%u 值=%lld] ", (int)audit[i].cls,
                          audit[i].key >> 16, audit[i].key & 0xffff,
                          (long long)audit[i].value);
            else
              std::printf("内核[缺失] ");
            if (ra)
              std::printf("核对[类=%d 键=%u:%u 值=%lld]", rb.segs[i].cls,
                          rb.segs[i].key >> 16, rb.segs[i].key & 0xffff,
                          (long long)rb.segs[i].value);
            else
              std::printf("核对[缺失]");
            std::printf("\n");
          }
          ++seg_diffs;
        }
      }
    }
  }
  std::fclose(pack);

  // 全局加权汇总逐键比对
  const auto& ks = kernel.summary();
  const auto& rs = ref.summary();
  std::vector<uint32_t> keys;
  for (const auto& kv : ks) keys.push_back(kv.first);
  for (const auto& kv : rs)
    if (ks.find(kv.first) == ks.end()) keys.push_back(kv.first);
  std::sort(keys.begin(), keys.end());
  keys.erase(std::unique(keys.begin(), keys.end()), keys.end());
  for (uint32_t key : keys) {
    auto ki = ks.find(key);
    auto ri = rs.find(key);
    const int64_t kv = ki == ks.end() ? 0 : ki->second;
    const int64_t rv = ri == rs.end() ? 0 : ri->second;
    if (kv != rv) {
      if (sum_diffs < 10)
        std::printf("汇总差异: 航线时段键=%u:%u 内核=%lld 核对=%lld\n", key >> 16,
                    key & 0xffff, (long long)kv, (long long)rv);
      ++sum_diffs;
    }
  }
  if (kernel.total_value() != ref.total()) {
    std::printf("全局汇总差异: 内核=%lld 核对=%lld\n",
                (long long)kernel.total_value(), (long long)ref.total());
    ++sum_diffs;
  }

  // 分批 vs 整批一次送入：全局汇总须逐键相同
  wx::Kernel whole;
  whole.begin_round();
  std::vector<wx::DeliveryEntry> all;
  for (const auto& b : batches)
    all.insert(all.end(), b.begin(), b.end());
  whole.process_delivery(pack_path, all);
  uint64_t batch_diffs = 0;
  {
    const auto& ws = whole.summary();
    std::vector<uint32_t> wkeys;
    for (const auto& kv : ks) wkeys.push_back(kv.first);
    for (const auto& kv : ws)
      if (ks.find(kv.first) == ks.end()) wkeys.push_back(kv.first);
    std::sort(wkeys.begin(), wkeys.end());
    wkeys.erase(std::unique(wkeys.begin(), wkeys.end()), wkeys.end());
    for (uint32_t key : wkeys) {
      auto a = ks.find(key);
      auto b = ws.find(key);
      if ((a == ks.end() ? 0 : a->second) != (b == ws.end() ? 0 : b->second))
        ++batch_diffs;
    }
    if (whole.total_value() != kernel.total_value()) ++batch_diffs;
  }

  // 处置记录导出（可回读）
  {
    FILE* f = std::fopen((dir + "/dispositions.txt").c_str(), "w");
    for (size_t i = 0; i < kernel.disposition_count(); ++i) {
      auto v = kernel.disposition(i);
      const char* kind = v.kind == wx::DispKind::DuplicateIgnored
                             ? "重复到达已忽略"
                             : v.kind == wx::DispKind::StaleIgnored
                                   ? "乱序旧修订已忽略"
                                   : "较新修订已替换旧版本";
      std::fprintf(f, "通报=%" PRIu64 " 处置=%s 到达修订=%u 接受修订=%u 影响键=",
                   v.bulletin_id, kind, v.event_revision, v.accepted_revision);
      if (v.affected_keys.empty()) std::fprintf(f, "(无)");
      for (uint32_t k : v.affected_keys) std::fprintf(f, " %u:%u", k >> 16, k & 0xffff);
      std::fprintf(f, "\n");
    }
    std::fclose(f);
  }

  const auto& st = kernel.stats();
  std::printf("\n== 核对结论 ==\n");
  std::printf("到达通报=%" PRIu64 " 段级差异=%" PRIu64 " 汇总差异=%" PRIu64
              " 分批一致性差异=%" PRIu64 "\n",
              arrivals, seg_diffs, sum_diffs, batch_diffs);
  if (seg_diffs == 0 && sum_diffs == 0 && batch_diffs == 0) {
    std::printf("无差异：逐通报解码与加权摘要同独立逐条核对逐键一致。\n");
  }
  std::printf("段处置: 正常段=%" PRIu64 " 合法空段=%" PRIu64 " 合法退化段=%" PRIu64
              " 被截断段=%" PRIu64 "（空报文段按合法空段、零长度区间按合法退化段、"
              "超尾段按被截断段处置）\n",
              st.seg_normal, st.seg_empty, st.seg_degenerate, st.seg_truncated);
  std::printf("归并: 接受=%" PRIu64 " 重复忽略=%" PRIu64 " 乱序旧修订忽略=%" PRIu64
              " 较新修订替换=%" PRIu64 " 非法报文=%" PRIu64 "\n",
              st.accepted, st.duplicates, st.stale, st.replaced, st.malformed);
  std::printf("处置记录=%zu 条，已导出 %s/dispositions.txt\n",
              kernel.disposition_count(), dir.c_str());
  return (seg_diffs || sum_diffs || batch_diffs) ? 1 : 0;
}
