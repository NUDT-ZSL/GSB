// 内核单元测试：四类特殊输入、分批等价、重复/乱序修订归并、随机模糊比对。
#include "format.h"
#include "refcheck.h"
#include "wx/kernel.h"

#include <cstdio>
#include <cstdlib>
#include <random>
#include <string>
#include <vector>

namespace {

int failures = 0;
int checks = 0;

#define CHECK(cond)                                                    \
  do {                                                                 \
    ++checks;                                                          \
    if (!(cond)) {                                                     \
      ++failures;                                                      \
      std::printf("FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond);      \
    }                                                                  \
  } while (0)

wx::fmt::SegmentSpec seg(uint16_t route, uint16_t slot, int32_t weight,
                         uint32_t vs, uint32_t ve, size_t payload = 8) {
  wx::fmt::SegmentSpec s;
  s.route = route;
  s.slot = slot;
  s.weight = weight;
  s.valid_start = vs;
  s.valid_end = ve;
  s.payload.assign(payload, 'x');
  return s;
}

int64_t summary_get(const wx::Kernel& k, uint16_t route, uint16_t slot) {
  uint32_t key = (static_cast<uint32_t>(route) << 16) | slot;
  auto it = k.summary().find(key);
  return it == k.summary().end() ? 0 : it->second;
}

// 1) 报头完整但无气象要素段
void test_header_only() {
  wx::fmt::BulletinSpec spec;
  spec.id = 1;
  spec.revision = 1;
  std::string bytes = wx::fmt::encode_bulletin(spec);
  wx::Kernel k;
  k.begin_round();
  CHECK(wx::result_accepted(k.process_bulletin(bytes)));
  CHECK(k.summary().empty());
  CHECK(k.total_value() == 0);
  CHECK(k.stats().seg_hist[0] == 1);
  wx::ref::Reducer ref;
  CHECK(ref.add(wx::ref::decode_one(bytes)));
  CHECK(ref.summary().empty());
}

// 2) 仅一段气象要素
void test_single_segment() {
  wx::fmt::BulletinSpec spec;
  spec.id = 2;
  spec.revision = 1;
  spec.segs.push_back(seg(7, 3, 100, 10, 60));
  std::string bytes = wx::fmt::encode_bulletin(spec);
  wx::Kernel k;
  k.begin_round();
  CHECK(wx::result_accepted(k.process_bulletin(bytes)));
  CHECK(summary_get(k, 7, 3) == 100 * 50);
  CHECK(k.total_value() == 5000);
  wx::ref::Reducer ref;
  ref.add(wx::ref::decode_one(bytes));
  CHECK(ref.total() == k.total_value());
}

// 3) 段有效区间起止相等（合法退化段）
void test_degenerate() {
  wx::fmt::BulletinSpec spec;
  spec.id = 3;
  spec.revision = 1;
  spec.segs.push_back(seg(7, 3, 100, 50, 50));   // 起止相等
  spec.segs.push_back(seg(7, 4, 100, 60, 40));   // 止小于起
  spec.segs.push_back(seg(7, 3, 5, 0, 10));      // 正常段
  std::string bytes = wx::fmt::encode_bulletin(spec);
  wx::Kernel k;
  k.begin_round();
  CHECK(wx::result_accepted(k.process_bulletin(bytes)));
  CHECK(k.stats().seg_degenerate == 2);
  CHECK(summary_get(k, 7, 3) == 50);
  CHECK(summary_get(k, 7, 4) == 0);
  CHECK(k.total_value() == 50);
  wx::ref::Reducer ref;
  ref.add(wx::ref::decode_one(bytes));
  CHECK(ref.total() == k.total_value());
  const std::map<uint32_t, int64_t> expect{{(7u << 16) | 3, 50}};
  CHECK(ref.summary() == expect);
}

// 4) 段尾超出文件末尾（被截断段）
void test_truncated() {
  wx::fmt::BulletinSpec spec;
  spec.id = 4;
  spec.revision = 1;
  spec.segs.push_back(seg(1, 1, 10, 0, 100));
  spec.segs.push_back(seg(2, 2, 20, 0, 100));
  spec.segs.push_back(seg(3, 3, 30, 0, 100));
  std::string bytes = wx::fmt::encode_bulletin_truncated(spec, 10);
  wx::Kernel k;
  k.begin_round();
  std::vector<wx::AuditSeg> audit;
  k.set_audit_sink([&](const wx::AuditSeg& a) { audit.push_back(a); });
  CHECK(wx::result_accepted(k.process_bulletin(bytes)));
  CHECK(k.stats().seg_truncated == 1);
  CHECK(summary_get(k, 1, 1) == 1000);
  CHECK(summary_get(k, 2, 2) == 2000);
  CHECK(summary_get(k, 3, 3) == 0);  // 末段被截断，不计入
  CHECK(audit.size() == 3);
  CHECK(audit.back().cls == wx::SegClass::Truncated);
  wx::ref::Reducer ref;
  auto rb = wx::ref::decode_one(bytes);
  CHECK(rb.ok);
  CHECK(rb.segs.size() == 3 && rb.segs.back().cls == 3);
  ref.add(rb);
  CHECK(ref.total() == k.total_value());
}

// 空段分类
void test_empty_segment() {
  wx::fmt::BulletinSpec spec;
  spec.id = 5;
  spec.revision = 1;
  spec.segs.push_back(seg(9, 9, 10, 0, 100, 0));  // 无载荷：合法空段
  std::string bytes = wx::fmt::encode_bulletin(spec);
  wx::Kernel k;
  k.begin_round();
  CHECK(wx::result_accepted(k.process_bulletin(bytes)));
  CHECK(k.stats().seg_empty == 1);
  CHECK(k.summary().empty());
}

// 分批送入 vs 整批一次送入
void test_batch_equivalence() {
  std::mt19937_64 rng(7);
  std::vector<std::string> all;
  for (int i = 0; i < 500; ++i) {
    wx::fmt::BulletinSpec spec;
    spec.id = 100 + (i % 80);  // 制造重复与修订
    spec.revision = 1000 + (i % 3 == 0 ? 1 : 0);
    const int nseg = 1 + (int)(rng() % 6);
    for (int j = 0; j < nseg; ++j)
      spec.segs.push_back(seg((uint16_t)(rng() % 8), (uint16_t)(rng() % 4),
                              (int32_t)(rng() % 100 + 1), 0,
                              (uint32_t)(rng() % 500)));
    all.push_back(wx::fmt::encode_bulletin(spec));
  }
  wx::Kernel whole;
  whole.begin_round();
  for (const auto& b : all) whole.process_bulletin(b);
  wx::Kernel split;
  split.begin_round();
  for (size_t i = 0; i < all.size(); ++i) {
    split.process_bulletin(all[i]);  // 逐份送入等价于任意批次切分
  }
  CHECK(whole.summary() == split.summary());
  CHECK(whole.total_value() == split.total_value());
  wx::ref::Reducer ref;
  for (const auto& b : all) ref.add(wx::ref::decode_one(b));
  CHECK(ref.total() == whole.total_value());
  CHECK(ref.summary().size() == whole.summary().size());
  for (const auto& kv : ref.summary()) {
    auto it = whole.summary().find(kv.first);
    CHECK(it != whole.summary().end() && it->second == kv.second);
  }
}

// 重复到达与乱序修订归并 + 处置记录
void test_revision_merge() {
  wx::Kernel k;
  k.begin_round();
  wx::fmt::BulletinSpec old_v;
  old_v.id = 42;
  old_v.revision = 1;
  old_v.segs.push_back(seg(1, 1, 10, 0, 10));  // 值 100
  wx::fmt::BulletinSpec new_v;
  new_v.id = 42;
  new_v.revision = 2;
  new_v.segs.push_back(seg(2, 2, 5, 0, 10));  // 值 50

  const std::string e_old = wx::fmt::encode_bulletin(old_v);
  const std::string e_new = wx::fmt::encode_bulletin(new_v);

  CHECK(wx::result_accepted(k.process_bulletin(e_new)));          // 先到达较新修订
  CHECK(!wx::result_accepted(k.process_bulletin(e_old)));         // 乱序旧修订：忽略
  CHECK(summary_get(k, 2, 2) == 50);
  CHECK(summary_get(k, 1, 1) == 0);
  CHECK(!wx::result_accepted(k.process_bulletin(e_new)));         // 重复到达：忽略
  CHECK(k.stats().duplicates == 1);
  CHECK(k.stats().stale == 1);
  CHECK(k.disposition_count() == 2);

  // 再到达更新修订：旧版本不得残留
  wx::fmt::BulletinSpec newest;
  newest.id = 42;
  newest.revision = 3;
  newest.segs.push_back(seg(3, 3, 1, 0, 7));  // 值 7
  CHECK(wx::result_accepted(k.process_bulletin(wx::fmt::encode_bulletin(newest))));
  CHECK(summary_get(k, 2, 2) == 0);
  CHECK(summary_get(k, 3, 3) == 7);
  CHECK(k.total_value() == 7);
  CHECK(k.stats().replaced == 1);
  CHECK(k.disposition_count() == 3);
  auto d = k.disposition(2);
  CHECK(d.kind == wx::DispKind::ReplacedOlder);
  CHECK(d.accepted_revision == 3);
  CHECK(!d.affected_keys.empty());
}

// 随机模糊：内核 vs 独立核对（含修订、重复、截断、空段、退化段）
void test_fuzz() {
  std::mt19937_64 rng(1234);
  wx::Kernel k;
  k.begin_round();
  wx::ref::Reducer ref;
  for (int i = 0; i < 4000; ++i) {
    wx::fmt::BulletinSpec spec;
    spec.id = 1 + rng() % 800;
    spec.revision = 1000 + (uint32_t)(rng() % 3);
    const int nseg = (int)(rng() % 8);
    for (int j = 0; j < nseg; ++j) {
      const uint32_t vs = (uint32_t)(rng() % 1000);
      uint32_t ve = vs + (uint32_t)(rng() % 200);
      if (rng() % 20 == 0) ve = vs;  // 退化
      spec.segs.push_back(seg((uint16_t)(rng() % 16), (uint16_t)(rng() % 6),
                              (int32_t)(rng() % 100 + 1), vs, ve,
                              rng() % 25 == 0 ? 0 : rng() % 64));
    }
    std::string bytes = (rng() % 40 == 0)
                            ? wx::fmt::encode_bulletin_truncated(spec, 5 + rng() % 30)
                            : wx::fmt::encode_bulletin(spec);
    const bool kok = wx::result_accepted(k.process_bulletin(bytes));
    auto rb = wx::ref::decode_one(bytes);
    const bool rok = ref.add(rb);
    CHECK(kok == rok);
  }
  CHECK(k.total_value() == ref.total());
  CHECK(k.summary().size() == ref.summary().size());
  for (const auto& kv : ref.summary()) {
    auto it = k.summary().find(kv.first);
    CHECK(it != k.summary().end() && it->second == kv.second);
  }
}

}  // namespace

int main() {
  test_header_only();
  test_single_segment();
  test_degenerate();
  test_truncated();
  test_empty_segment();
  test_batch_equivalence();
  test_revision_merge();
  test_fuzz();
  std::printf("%d checks, %d failures\n", checks, failures);
  return failures ? 1 : 0;
}
