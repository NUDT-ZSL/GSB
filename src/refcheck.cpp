#include "refcheck.h"

#include <cstring>

namespace wx::ref {

namespace {

// 与内核不同的读取风格：memcpy + 手工小端拼装
uint16_t rd16(const char* base, size_t at) {
  unsigned char b[2];
  std::memcpy(b, base + at, 2);
  return static_cast<uint16_t>(b[0] | (b[1] << 8));
}
uint32_t rd32(const char* base, size_t at) {
  unsigned char b[4];
  std::memcpy(b, base + at, 4);
  uint32_t v = 0;
  for (int i = 3; i >= 0; --i) v = (v << 8) | b[i];
  return v;
}
uint64_t rd64(const char* base, size_t at) {
  unsigned char b[8];
  std::memcpy(b, base + at, 8);
  uint64_t v = 0;
  for (int i = 7; i >= 0; --i) v = (v << 8) | b[i];
  return v;
}

constexpr uint32_t kMagicLE = 0x42585741u;   // 'A''W''X''B'
constexpr uint32_t kEndLE = 0x21444E45u;     // 'E''N''D''!'
constexpr size_t kHdr = 24;
constexpr size_t kSegHdr = 20;

}  // namespace

RefBulletin decode_one(std::string_view bytes) {
  RefBulletin out;
  const char* base = bytes.data();
  const size_t len = bytes.size();
  if (len < kHdr) return out;
  if (rd32(base, 0) != kMagicLE) return out;
  if (static_cast<unsigned char>(base[4]) != 1) return out;
  if (static_cast<unsigned char>(base[5]) != kHdr) return out;

  const uint16_t count = rd16(base, 6);
  out.id = rd64(base, 8);
  out.rev = rd32(base, 16);
  const uint32_t body = rd32(base, 20);

  size_t end = kHdr + static_cast<size_t>(body);
  if (end > len) end = len;  // 文件被截短：可用末尾提前

  size_t pos = kHdr;
  bool cut = false;
  for (uint32_t i = 0; i < count; ++i) {
    if (pos + kSegHdr > end) { cut = true; break; }
    const uint32_t seg_len = rd16(base, pos);
    if (seg_len < kSegHdr || pos + seg_len > end) { cut = true; break; }
    const uint32_t route = rd16(base, pos + 2);
    const uint32_t slot = rd16(base, pos + 4);
    const int32_t weight = static_cast<int32_t>(rd32(base, pos + 8));
    const uint32_t vs = rd32(base, pos + 12);
    const uint32_t ve = rd32(base, pos + 16);
    const size_t payload = seg_len - kSegHdr;

    RefSeg seg;
    seg.seq = i;
    seg.key = 0;
    seg.value = 0;
    if (payload == 0) {
      seg.cls = 1;  // 合法空段
    } else if (ve <= vs) {
      seg.cls = 2;  // 合法退化段
    } else {
      seg.cls = 0;
      seg.key = (route << 16) | slot;
      seg.value = static_cast<int64_t>(weight) * static_cast<int64_t>(ve - vs);
    }
    out.segs.push_back(seg);
    pos += seg_len;
  }
  if (cut) {
    RefSeg seg;
    seg.seq = static_cast<uint32_t>(out.segs.size());
    seg.cls = 3;  // 被截断段
    seg.key = 0;
    seg.value = 0;
    out.segs.push_back(seg);
    out.ok = true;
    return out;
  }
  // 完整通报：结束标记须落在区域末尾
  if (end < kHdr + 4 || rd32(base, end - 4) != kEndLE) {
    out.segs.clear();
    return out;
  }
  out.ok = true;
  return out;
}

bool Reducer::add(const RefBulletin& b) {
  if (!b.ok) return false;
  std::map<uint32_t, int64_t> contrib;
  for (const auto& s : b.segs) {
    if (s.cls == 0 && s.value != 0) contrib[s.key] += s.value;
  }
  auto it = held_.find(b.id);
  if (it == held_.end()) {
    for (const auto& kv : contrib) {
      if (kv.second == 0) continue;
      summary_[kv.first] += kv.second;
      total_ += kv.second;
    }
    held_.emplace(b.id, std::make_pair(b.rev, std::move(contrib)));
    ++accepted_count_;
    return true;
  }
  uint32_t& held_rev = it->second.first;
  if (b.rev <= held_rev) return false;  // 重复到达或乱序旧修订：忽略
  // 较新修订：撤下旧版本全部键贡献，再计入新版本
  for (const auto& kv : it->second.second) {
    auto sit = summary_.find(kv.first);
    if (sit != summary_.end()) {
      sit->second -= kv.second;
      if (sit->second == 0) summary_.erase(sit);
    }
    total_ -= kv.second;
  }
  for (const auto& kv : contrib) {
    if (kv.second == 0) continue;
    summary_[kv.first] += kv.second;
    total_ += kv.second;
  }
  held_rev = b.rev;
  it->second.second = std::move(contrib);
  ++accepted_count_;
  return true;
}

}  // namespace wx::ref
