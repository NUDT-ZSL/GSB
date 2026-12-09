#pragma once

#include <cstdint>
#include <cstring>
#include <fstream>
#include <string>
#include <vector>

namespace fkplan {

constexpr uint32_t kVersion = 1;
constexpr uint32_t kModeFixed = 0;
constexpr uint32_t kModeLengths = 1;

struct ChunkPlan {
  std::string scheme;
  uint64_t total_bytes = 0;
  uint32_t mode = kModeFixed;
  uint64_t fixed_size = 1;
  std::vector<uint32_t> lengths;
};

struct ChunkRange {
  uint64_t offset;
  uint32_t length;
};

inline void write_le_u16(std::ostream &out, uint16_t value) {
  char bytes[2] = {static_cast<char>(value & 0xffu),
                   static_cast<char>((value >> 8) & 0xffu)};
  out.write(bytes, sizeof(bytes));
}

inline void write_le_u32(std::ostream &out, uint32_t value) {
  char bytes[4] = {static_cast<char>(value & 0xffu),
                   static_cast<char>((value >> 8) & 0xffu),
                   static_cast<char>((value >> 16) & 0xffu),
                   static_cast<char>((value >> 24) & 0xffu)};
  out.write(bytes, sizeof(bytes));
}

inline void write_le_u64(std::ostream &out, uint64_t value) {
  char bytes[8];
  for (int i = 0; i < 8; ++i) {
    bytes[i] = static_cast<char>((value >> (8 * i)) & 0xffu);
  }
  out.write(bytes, sizeof(bytes));
}

inline bool read_le_u16(std::istream &in, uint16_t &value) {
  char bytes[2];
  in.read(bytes, sizeof(bytes));
  if (!in) {
    return false;
  }
  value = static_cast<uint16_t>(static_cast<unsigned char>(bytes[0])) |
          (static_cast<uint16_t>(static_cast<unsigned char>(bytes[1])) << 8);
  return true;
}

inline bool read_le_u32(std::istream &in, uint32_t &value) {
  char bytes[4];
  in.read(bytes, sizeof(bytes));
  if (!in) {
    return false;
  }
  value = static_cast<uint32_t>(static_cast<unsigned char>(bytes[0])) |
          (static_cast<uint32_t>(static_cast<unsigned char>(bytes[1])) << 8) |
          (static_cast<uint32_t>(static_cast<unsigned char>(bytes[2])) << 16) |
          (static_cast<uint32_t>(static_cast<unsigned char>(bytes[3])) << 24);
  return true;
}

inline bool read_le_u64(std::istream &in, uint64_t &value) {
  char bytes[8];
  in.read(bytes, sizeof(bytes));
  if (!in) {
    return false;
  }
  value = 0;
  for (int i = 0; i < 8; ++i) {
    value |= static_cast<uint64_t>(
                 static_cast<unsigned char>(bytes[i]))
             << (8 * i);
  }
  return true;
}

inline bool write_plan(const std::string &path, const ChunkPlan &plan,
                      std::string &error) {
  std::ofstream out(path, std::ios::binary | std::ios::trunc);
  if (!out) {
    error = "cannot open plan for write: " + path;
    return false;
  }
  static const char magic[8] = {'F', 'K', 'P', 'L', 'A', 'N', '1', '\n'};
  out.write(magic, sizeof(magic));
  write_le_u32(out, kVersion);
  write_le_u32(out, plan.mode);
  write_le_u64(out, plan.total_bytes);
  write_le_u64(out, plan.fixed_size);
  write_le_u64(out, plan.lengths.size());
  if (plan.mode == kModeLengths) {
    for (uint32_t length : plan.lengths) {
      write_le_u32(out, length);
    }
  }
  out.close();
  if (!out) {
    error = "failed writing plan: " + path;
    return false;
  }
  return true;
}

inline bool read_plan(const std::string &path, ChunkPlan &plan,
                     std::string &error) {
  std::ifstream in(path, std::ios::binary);
  if (!in) {
    error = "cannot open plan: " + path;
    return false;
  }
  char magic[8];
  in.read(magic, sizeof(magic));
  static const char expected_magic[8] = {'F', 'K', 'P', 'L', 'A', 'N', '1', '\n'};
  if (!in || std::memcmp(magic, expected_magic, sizeof(magic)) != 0) {
    error = "bad chunk plan magic: " + path;
    return false;
  }
  uint32_t version = 0;
  uint32_t mode = 0;
  uint64_t count = 0;
  if (!read_le_u32(in, version) || version != kVersion ||
      !read_le_u32(in, mode) ||
      !read_le_u64(in, plan.total_bytes) ||
      !read_le_u64(in, plan.fixed_size) ||
      !read_le_u64(in, count)) {
    error = "truncated chunk plan header: " + path;
    return false;
  }
  plan.mode = mode;
  if (mode == kModeFixed) {
    if (plan.fixed_size == 0 || plan.fixed_size > UINT32_MAX) {
      error = "invalid fixed chunk size";
      return false;
    }
  } else if (mode == kModeLengths) {
    if (count > 100000000ULL) {
      error = "chunk plan too large";
      return false;
    }
    plan.lengths.resize(static_cast<size_t>(count));
    uint64_t sum = 0;
    for (uint32_t &length : plan.lengths) {
      if (!read_le_u32(in, length) || length == 0) {
        error = "invalid chunk length in " + path;
        return false;
      }
      sum += length;
    }
    if (sum != plan.total_bytes) {
      error = "chunk lengths do not cover stream";
      return false;
    }
  } else {
    error = "unknown chunk plan mode";
    return false;
  }
  return true;
}

inline uint64_t chunk_count(const ChunkPlan &plan) {
  if (plan.mode == kModeLengths) {
    return plan.lengths.size();
  }
  if (plan.total_bytes == 0) {
    return 0;
  }
  return (plan.total_bytes + plan.fixed_size - 1) / plan.fixed_size;
}

template <typename Visitor>
void for_each_chunk(const ChunkPlan &plan, Visitor &&visitor) {
  if (plan.mode == kModeFixed) {
    uint64_t offset = 0;
    while (offset < plan.total_bytes) {
      uint64_t length = std::min<uint64_t>(plan.fixed_size,
                                           plan.total_bytes - offset);
      visitor(ChunkRange{offset, static_cast<uint32_t>(length)});
      offset += length;
    }
  } else {
    uint64_t offset = 0;
    for (uint32_t length : plan.lengths) {
      visitor(ChunkRange{offset, length});
      offset += length;
    }
  }
}

} // namespace fkplan
