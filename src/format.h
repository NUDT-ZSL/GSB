#pragma once
// 航空气象通报交换格式（WXB1）线格式定义。
//
// 通报 = 定长报头(24B) + 若干变长气象要素段 + 消息结束标记(4B)，全小端。
//
// 报头(24B):
//   u32 magic        = 'A''W''X''B' (0x42585741)
//   u8  version      = 1
//   u8  header_len   = 24
//   u16 seg_count    要素段个数
//   u64 bulletin_id  通报标识
//   u32 revision     修订标识（同一通报标识下越大越新）
//   u32 body_len     报头之后字节数（全部要素段 + 结束标记）
//
// 要素段(变长, 段头20B + 载荷):
//   u16 seg_len      段总长（含段头）
//   u16 route_id     航线归属
//   u16 slot_id      时段归属
//   u8  flags        = 0
//   u8  reserved     = 0
//   i32 weight       段权重（定点，1e-3）
//   u32 valid_start  有效起偏移
//   u32 valid_end    有效止偏移
//   u8  payload[seg_len-20]
//
// 结束标记: u32 = 'E''N''D''!' (0x21444E45)
//
// 段处置分类（内核与独立核对遵循同一业务规则）：
//   Normal     正常段：贡献 = weight * (valid_end - valid_start)，计入 (route,slot) 键
//   Empty      合法空段：seg_len == 20（无载荷），贡献为 0
//   Degenerate 合法退化段：valid_end <= valid_start（含起止相等），贡献为 0
//   Truncated  被截断段：声明段尾超出通报实际可用末尾（含文件被截短），
//              该段及其后各段跳过，不计入摘要
#include <cstdint>
#include <string>
#include <vector>

namespace wx::fmt {

inline constexpr uint32_t kMagic = 0x42585741u;
inline constexpr uint32_t kEndMarker = 0x21444E45u;
inline constexpr uint8_t kVersion = 1;
inline constexpr uint16_t kHeaderLen = 24;
inline constexpr uint16_t kSegHeaderLen = 20;

inline uint16_t load_u16(const uint8_t* p) {
  return static_cast<uint16_t>(p[0] | (p[1] << 8));
}
inline uint32_t load_u32(const uint8_t* p) {
  return static_cast<uint32_t>(p[0]) | (static_cast<uint32_t>(p[1]) << 8) |
         (static_cast<uint32_t>(p[2]) << 16) | (static_cast<uint32_t>(p[3]) << 24);
}
inline int32_t load_i32(const uint8_t* p) {
  return static_cast<int32_t>(load_u32(p));
}
inline uint64_t load_u64(const uint8_t* p) {
  uint64_t v = 0;
  for (int i = 7; i >= 0; --i) v = (v << 8) | p[i];
  return v;
}

inline void put_u8(std::string& s, uint8_t v) { s.push_back(static_cast<char>(v)); }
inline void put_u16(std::string& s, uint16_t v) {
  s.push_back(static_cast<char>(v & 0xff));
  s.push_back(static_cast<char>((v >> 8) & 0xff));
}
inline void put_u32(std::string& s, uint32_t v) {
  for (int i = 0; i < 4; ++i) s.push_back(static_cast<char>((v >> (8 * i)) & 0xff));
}
inline void put_i32(std::string& s, int32_t v) { put_u32(s, static_cast<uint32_t>(v)); }
inline void put_u64(std::string& s, uint64_t v) {
  for (int i = 0; i < 8; ++i) s.push_back(static_cast<char>((v >> (8 * i)) & 0xff));
}

struct SegmentSpec {
  uint16_t route = 0;
  uint16_t slot = 0;
  int32_t weight = 0;
  uint32_t valid_start = 0;
  uint32_t valid_end = 0;
  std::string payload;
};

struct BulletinSpec {
  uint64_t id = 0;
  uint32_t revision = 0;
  std::vector<SegmentSpec> segs;
};

inline std::string encode_bulletin(const BulletinSpec& spec) {
  std::string out;
  out.reserve(kHeaderLen + 64 * spec.segs.size());
  put_u32(out, kMagic);
  put_u8(out, kVersion);
  put_u8(out, static_cast<uint8_t>(kHeaderLen));
  put_u16(out, static_cast<uint16_t>(spec.segs.size()));
  put_u64(out, spec.id);
  put_u32(out, spec.revision);
  uint32_t body_len = 4;
  for (const auto& s : spec.segs)
    body_len += kSegHeaderLen + static_cast<uint32_t>(s.payload.size());
  put_u32(out, body_len);
  for (const auto& s : spec.segs) {
    put_u16(out, static_cast<uint16_t>(kSegHeaderLen + s.payload.size()));
    put_u16(out, s.route);
    put_u16(out, s.slot);
    put_u8(out, 0);
    put_u8(out, 0);
    put_i32(out, s.weight);
    put_u32(out, s.valid_start);
    put_u32(out, s.valid_end);
    out += s.payload;
  }
  put_u32(out, kEndMarker);
  return out;
}

// 编码一份“段尾超出文件末尾”的通报：末尾截去 cut 字节
// （cut >= 4，结束标记与末段部分载荷缺失，body_len 仍声明完整长度）。
inline std::string encode_bulletin_truncated(const BulletinSpec& spec, size_t cut) {
  std::string out = encode_bulletin(spec);
  if (cut >= out.size()) cut = out.size() - 1;
  out.resize(out.size() - cut);
  return out;
}

}  // namespace wx::fmt
