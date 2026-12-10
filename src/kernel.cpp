#include "wx/kernel.h"

#include "format.h"

#include <algorithm>
#include <cerrno>
#include <cstdio>
#include <stdexcept>
#include <sys/stat.h>

namespace wx {

void Kernel::begin_round() {
  accepted_.clear();
  contrib_arena_.clear();  // 保留容量，避免多轮 RSS 爬升
  summary_.clear();
  total_value_ = 0;
  stats_ = BatchStats{};
  disps_.clear();
  disp_keys_.clear();
}

bool Kernel::decode(std::string_view bytes, uint64_t& id, uint32_t& rev,
                    std::vector<SegOut>& segs) {
  segs.clear();
  const auto* p = reinterpret_cast<const uint8_t*>(bytes.data());
  const size_t n = bytes.size();
  if (n < fmt::kHeaderLen) {
    ++stats_.malformed;
    return false;
  }
  if (fmt::load_u32(p) != fmt::kMagic || p[4] != fmt::kVersion ||
      p[5] != fmt::kHeaderLen) {
    ++stats_.malformed;
    return false;
  }
  const uint16_t seg_count = fmt::load_u16(p + 6);
  id = fmt::load_u64(p + 8);
  rev = fmt::load_u32(p + 16);
  const uint32_t body_len = fmt::load_u32(p + 20);

  // 通报实际可用末尾：声明区域与文件实际长度的较小者（文件可能被截短）
  const uint64_t declared_end = static_cast<uint64_t>(fmt::kHeaderLen) + body_len;
  const size_t region_end = static_cast<size_t>(std::min<uint64_t>(declared_end, n));

  int bucket;
  if (seg_count == 0) bucket = 0;
  else if (seg_count == 1) bucket = 1;
  else if (seg_count <= 4) bucket = 2;
  else if (seg_count <= 8) bucket = 3;
  else if (seg_count <= 16) bucket = 4;
  else if (seg_count <= 32) bucket = 5;
  else bucket = 6;
  ++stats_.seg_hist[bucket];

  size_t cur = fmt::kHeaderLen;
  bool truncated = false;
  uint32_t parsed = 0;
  for (uint32_t i = 0; i < seg_count; ++i) {
    uint16_t seg_len = 0;
    if (cur + fmt::kSegHeaderLen > region_end ||
        (seg_len = fmt::load_u16(p + cur)) < fmt::kSegHeaderLen ||
        cur + seg_len > region_end) {
      // 被截断段：声明段尾超出通报实际可用末尾，该段及其后各段跳过
      truncated = true;
      ++stats_.seg_truncated;
      ++stats_.seg_total;
      if (sink_) sink_(AuditSeg{id, rev, i, SegClass::Truncated, 0, 0});
      break;
    }
    const uint16_t route = fmt::load_u16(p + cur + 2);
    const uint16_t slot = fmt::load_u16(p + cur + 4);
    const int32_t weight = fmt::load_i32(p + cur + 8);
    const uint32_t vs = fmt::load_u32(p + cur + 12);
    const uint32_t ve = fmt::load_u32(p + cur + 16);
    const size_t payload = seg_len - fmt::kSegHeaderLen;

    SegClass cls;
    int64_t value = 0;
    uint32_t key = (static_cast<uint32_t>(route) << 16) | slot;
    if (payload == 0) {
      cls = SegClass::Empty;  // 合法空段
      ++stats_.seg_empty;
    } else if (ve <= vs) {
      cls = SegClass::Degenerate;  // 合法退化段（起止相等或止小于起）
      ++stats_.seg_degenerate;
    } else {
      cls = SegClass::Normal;
      value = static_cast<int64_t>(weight) * static_cast<int64_t>(ve - vs);
      ++stats_.seg_normal;
    }
    ++stats_.seg_total;
    if (sink_) sink_(AuditSeg{id, rev, i, cls, cls == SegClass::Normal ? key : 0, value});
    if (value != 0) segs.push_back({key, value});
    cur += seg_len;
    ++parsed;
  }

  if (!truncated) {
    // 完整通报须以结束标记收尾
    if (region_end < fmt::kHeaderLen + 4 ||
        fmt::load_u32(p + region_end - 4) != fmt::kEndMarker) {
      ++stats_.malformed;
      return false;
    }
  }
  (void)parsed;
  return true;
}

void Kernel::apply(const std::pair<uint32_t, int64_t>* deltas, size_t n, int sign) {
  for (size_t i = 0; i < n; ++i) {
    const int64_t d = deltas[i].second * sign;
    auto it = summary_.find(deltas[i].first);
    if (it == summary_.end()) {
      if (d != 0) summary_.emplace(deltas[i].first, d);
    } else {
      it->second += d;
      if (it->second == 0) summary_.erase(it);
    }
    total_value_ += d;
  }
}

ProcessResult Kernel::process_bulletin(std::string_view bytes) {
  ++stats_.arrivals;
  uint64_t id = 0;
  uint32_t rev = 0;
  if (!decode(bytes, id, rev, scratch_)) return ProcessResult::Malformed;

  // 逐份聚合：按航线时段键合并同通报内各段贡献
  std::sort(scratch_.begin(), scratch_.end(),
            [](const SegOut& a, const SegOut& b) { return a.key < b.key; });
  size_t merged = 0;
  for (size_t i = 0; i < scratch_.size(); ++i) {
    if (merged > 0 && scratch_[merged - 1].key == scratch_[i].key) {
      scratch_[merged - 1].value += scratch_[i].value;
    } else {
      scratch_[merged++] = scratch_[i];
    }
  }
  scratch_.resize(merged);

  auto it = accepted_.find(id);
  if (it == accepted_.end()) {
    const uint32_t off = static_cast<uint32_t>(contrib_arena_.size());
    for (const auto& s : scratch_) contrib_arena_.push_back({s.key, s.value});
    accepted_.emplace(id, Accepted{rev, off, static_cast<uint32_t>(merged)});
    apply(contrib_arena_.data() + off, merged, +1);
    ++stats_.accepted;
    return ProcessResult::Accepted;
  }

  Accepted& acc = it->second;
  if (rev == acc.rev) {
    // 重复到达：只计一次，忽略
    ++stats_.duplicates;
    disps_.push_back(DispRec{id, acc.rev, rev,
                             static_cast<uint8_t>(DispKind::DuplicateIgnored),
                             static_cast<uint32_t>(disp_keys_.size()), 0});
    return ProcessResult::DuplicateIgnored;
  }
  if (rev < acc.rev) {
    // 乱序旧修订：忽略，已接受的较新版本不受影响
    ++stats_.stale;
    disps_.push_back(DispRec{id, acc.rev, rev,
                             static_cast<uint8_t>(DispKind::StaleIgnored),
                             static_cast<uint32_t>(disp_keys_.size()), 0});
    return ProcessResult::StaleIgnored;
  }

  // 较新修订：先从所有航线时段键撤下旧版本贡献，再计入新版本
  const uint32_t keys_off = static_cast<uint32_t>(disp_keys_.size());
  for (uint32_t i = 0; i < acc.len; ++i)
    disp_keys_.push_back(contrib_arena_[acc.off + i].first);
  apply(contrib_arena_.data() + acc.off, acc.len, -1);
  const uint32_t off = static_cast<uint32_t>(contrib_arena_.size());
  for (const auto& s : scratch_) {
    contrib_arena_.push_back({s.key, s.value});
    disp_keys_.push_back(s.key);
  }
  acc = Accepted{rev, off, static_cast<uint32_t>(merged)};
  apply(contrib_arena_.data() + off, merged, +1);
  ++stats_.replaced;
  ++stats_.accepted;
  disps_.push_back(DispRec{id, rev, rev, static_cast<uint8_t>(DispKind::ReplacedOlder),
                           keys_off,
                           static_cast<uint32_t>(disp_keys_.size() - keys_off)});
  return ProcessResult::ReplacedOlder;
}

uint64_t Kernel::process_delivery(const std::string& pack_path,
                                  const std::vector<DeliveryEntry>& entries) {
  FILE* fp = std::fopen(pack_path.c_str(), "rb");
  if (!fp) throw std::runtime_error("cannot open pack: " + pack_path);

  constexpr uint64_t kSpanCap = 4ull << 20;  // 单次顺序读上限 4MiB
  std::string buf;
  uint64_t done = 0;
  size_t i = 0;
  while (i < entries.size()) {
    // 合并文件内相邻条目为一个顺序读 span
    uint64_t span_off = entries[i].offset;
    uint64_t span_end = entries[i].offset + entries[i].length;
    size_t j = i + 1;
    while (j < entries.size() && entries[j].offset == span_end &&
           span_end + entries[j].length - span_off <= kSpanCap) {
      span_end += entries[j].length;
      ++j;
    }
    buf.resize(static_cast<size_t>(span_end - span_off));
    if (std::fseek(fp, static_cast<long>(span_off), SEEK_SET) != 0 ||
        std::fread(buf.data(), 1, buf.size(), fp) != buf.size()) {
      std::fclose(fp);
      throw std::runtime_error("pack read failed at offset " +
                               std::to_string(span_off));
    }
    for (size_t k = i; k < j; ++k) {
      const uint64_t rel = entries[k].offset - span_off;
      process_bulletin(std::string_view(buf.data() + rel, entries[k].length));
      ++done;
    }
    i = j;
  }
  std::fclose(fp);
  return done;
}

Kernel::DispositionView Kernel::disposition(size_t i) const {
  const DispRec& r = disps_.at(i);
  DispositionView v;
  v.bulletin_id = r.id;
  v.accepted_revision = r.accepted_rev;
  v.event_revision = r.event_rev;
  v.kind = static_cast<DispKind>(r.kind);
  v.affected_keys.assign(disp_keys_.begin() + r.keys_off,
                         disp_keys_.begin() + r.keys_off + r.keys_len);
  return v;
}

}  // namespace wx
