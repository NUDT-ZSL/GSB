#pragma once
// 航空气象通报归约内核：逐通报解码 + 航线时段加权摘要 + 重复/乱序修订归并。
//
// 典型用法（外部进程高频调用）：
//   wx::Kernel k;
//   k.begin_round();                       // 每轮开始（清空状态、保留容量）
//   k.process_delivery(pack, entries);     // 一次调用处理一个投递批次
//   ...                                    // 单轮连续多次调用
//   auto& summary = k.summary();           // 航线时段加权摘要
//   auto  total   = k.total_value();       // 全局汇总
#include <cstdint>
#include <functional>
#include <string>
#include <string_view>
#include <unordered_map>
#include <utility>
#include <vector>

namespace wx {

// 段处置分类（与 format.h 业务规则一致）
enum class SegClass : uint8_t { Normal = 0, Empty = 1, Degenerate = 2, Truncated = 3 };

// 逐段审计记录（差异定位用）：仅当设置 audit sink 时产生
struct AuditSeg {
  uint64_t bulletin_id;
  uint32_t revision;
  uint32_t seg_seq;   // 段序号（0 起）
  SegClass cls;
  uint32_t key;       // route<<16 | slot；不可计入时段为 0
  int64_t value;      // 该段对键的贡献（Empty/Degenerate/Truncated 为 0）
};

// 重复/乱序修订处置类型
enum class DispKind : uint8_t {
  DuplicateIgnored = 0,  // 相同通报标识+修订重复到达，忽略
  StaleIgnored = 1,      // 较早修订乱序到达，忽略
  ReplacedOlder = 2,     // 较新修订到达，替换已接受的旧修订
};

// 一次投递条目：pack 文件内的 (偏移, 长度)
struct DeliveryEntry {
  uint64_t offset;
  uint32_t length;
};

// 单份通报处理结果
enum class ProcessResult : uint8_t {
  Malformed = 0,      // 报头非法或结束标记缺失（非截断）
  Accepted = 1,       // 新通报标识，已计入
  DuplicateIgnored = 2,
  StaleIgnored = 3,
  ReplacedOlder = 4,
};

inline bool result_accepted(ProcessResult r) {
  return r == ProcessResult::Accepted || r == ProcessResult::ReplacedOlder;
}

// 当前批次/轮次的有界统计（需求 8）
struct BatchStats {
  uint64_t arrivals = 0;        // 到达通报份数（含重复与修订）
  uint64_t accepted = 0;        // 被接受（含替换后新版本）次数
  uint64_t duplicates = 0;      // 重复到达被忽略次数
  uint64_t stale = 0;           // 乱序旧修订被忽略次数
  uint64_t replaced = 0;        // 较新修订替换旧修订次数
  uint64_t malformed = 0;       // 报头非法/结束标记缺失（非截断）次数
  uint64_t seg_total = 0;
  uint64_t seg_normal = 0;
  uint64_t seg_empty = 0;       // 合法空段
  uint64_t seg_degenerate = 0;  // 合法退化段（起止相等或止小于起）
  uint64_t seg_truncated = 0;   // 被截断段
  uint64_t seg_hist[7] = {};    // 每份通报段数分布: 0,1,2-4,5-8,9-16,17-32,33+
};

class Kernel {
 public:
  using AuditSink = std::function<void(const AuditSeg&)>;

  // 每轮开始：清空全部归约状态，但保留已分配容量（多轮常驻内存稳定）
  void begin_round();

  // 处理单份通报字节流。
  ProcessResult process_bulletin(std::string_view bytes);

  // 处理一个投递批次：从 pack 文件按条目读取并逐份归约。
  // 返回到达份数。条目在文件内相邻时自动合并为大块顺序读。
  uint64_t process_delivery(const std::string& pack_path,
                            const std::vector<DeliveryEntry>& entries);

  void set_audit_sink(AuditSink sink) { sink_ = std::move(sink); }

  // 航线时段加权摘要：key = route<<16 | slot
  const std::unordered_map<uint32_t, int64_t>& summary() const { return summary_; }
  int64_t total_value() const { return total_value_; }
  const BatchStats& stats() const { return stats_; }

  // 可回读的重复/乱序修订处置记录（需求 7）
  struct DispositionView {
    uint64_t bulletin_id;
    uint32_t accepted_revision;  // 该事件后被接受的修订
    uint32_t event_revision;     // 本次到达的修订
    DispKind kind;
    std::vector<uint32_t> affected_keys;  // 受影响的航线时段键
  };
  size_t disposition_count() const { return disps_.size(); }
  DispositionView disposition(size_t i) const;

 private:
  struct Accepted {
    uint32_t rev;
    uint32_t off;  // contrib_arena_ 内偏移
    uint32_t len;  // 贡献条目数
  };
  struct SegOut {
    uint32_t key;
    int64_t value;
  };

  bool decode(std::string_view bytes, uint64_t& id, uint32_t& rev,
              std::vector<SegOut>& segs);
  void apply(const std::pair<uint32_t, int64_t>* deltas, size_t n, int sign);

  std::unordered_map<uint64_t, Accepted> accepted_;
  std::vector<std::pair<uint32_t, int64_t>> contrib_arena_;
  std::unordered_map<uint32_t, int64_t> summary_;
  int64_t total_value_ = 0;
  BatchStats stats_;

  struct DispRec {
    uint64_t id;
    uint32_t accepted_rev;
    uint32_t event_rev;
    uint8_t kind;
    uint32_t keys_off;
    uint32_t keys_len;
  };
  std::vector<DispRec> disps_;
  std::vector<uint32_t> disp_keys_;

  AuditSink sink_;
  std::vector<SegOut> scratch_;  // 复用的逐份解码缓冲
};

}  // namespace wx
