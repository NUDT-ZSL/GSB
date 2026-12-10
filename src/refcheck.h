#pragma once
// 独立逐条核对解码器：与归约内核完全分离的代码路径。
// 按业务含义对同一通报文件逐条解码，作为内核输出的判定依据。
#include <cstdint>
#include <map>
#include <string_view>
#include <vector>

namespace wx::ref {

// 段处置分类，取值与内核 SegClass 相同语义：
// 0=正常段 1=合法空段 2=合法退化段 3=被截断段
struct RefSeg {
  uint32_t seq;
  int cls;
  uint32_t key;    // route<<16 | slot；不可计入时段为 0
  int64_t value;   // 该段贡献
};

struct RefBulletin {
  bool ok = false;  // 报头/结束标记是否合法
  uint64_t id = 0;
  uint32_t rev = 0;
  std::vector<RefSeg> segs;
};

// 逐条解码一份通报
RefBulletin decode_one(std::string_view bytes);

// 独立归约器：按业务规则做去重与修订归并（与内核实现分离）
class Reducer {
 public:
  // 返回是否被接受（含替换旧版本）
  bool add(const RefBulletin& b);
  const std::map<uint32_t, int64_t>& summary() const { return summary_; }
  int64_t total() const { return total_; }
  uint64_t accepted_count() const { return accepted_count_; }

 private:
  std::map<uint32_t, int64_t> summary_;
  std::map<uint64_t, std::pair<uint32_t, std::map<uint32_t, int64_t>>> held_;
  int64_t total_ = 0;
  uint64_t accepted_count_ = 0;
};

}  // namespace wx::ref
