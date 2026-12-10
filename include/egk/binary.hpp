#pragma once

#include <cstdint>
#include <string>
#include <vector>

#include "egk/egk.hpp"

namespace egk {

// 预编译紧凑语料格式（小端）：
//   magic "EGKB" u32, version u32, problemCount u32, reserved u32
//   stringTableLen u64, stringTable bytes
//   每个 problem：
//     nodeCount u32, moveCount u32, horizon u32, flags u32
//     pid/diff/width/depth 各 (u32 off, u16 len)
//     nodeCount 个 NodeRec
//     moveCount 个 MoveRec
// 字符串全部内联在 stringTable，加载后只需一次基址重定位。

struct BinHeader {
  char magic[4];
  uint32_t version;
  uint32_t problemCount;
  uint32_t reserved;
  uint64_t stringTableLen;
};

struct BinStr {
  uint32_t off;
  uint16_t len;
  uint16_t pad;
};

struct BinNode {
  BinStr id;
  BinStr enc;
  uint32_t depth;
  uint8_t side;
  uint8_t kind;
  uint8_t fixed;
  uint8_t pad0;
  uint32_t moveBegin;
  uint32_t moveCount;
};

struct BinMove {
  BinStr san;
  uint32_t child;
  uint32_t pad0;
};

// 把文本语料编译为二进制文件。
bool compileCorpus(const std::string& textPath, const std::string& binPath);

// 零解析加载器：mmap 二进制，按题目偏移建立索引。
class BinCorpus {
 public:
  explicit BinCorpus(const std::string& binPath);
  ~BinCorpus();
  BinCorpus(const BinCorpus&) = delete;
  BinCorpus& operator=(const BinCorpus&) = delete;

  size_t size() const noexcept { return entries_.size(); }
  uint64_t totalNodes() const noexcept { return totalNodes_; }
  uint64_t totalMoves() const noexcept { return totalMoves_; }

  struct Entry {
    std::string pid;
    uint64_t recordOffset;
  };

  // 把第 idx 题物化为 Problem（string_view 指向 mmap，生命周期随本对象）。
  void materialize(size_t idx, Problem& out) const;
  // 回收 [0, recordOffset) 区间的干净文件页，约束常驻集。
  void releaseBefore(uint64_t recordOffset) const;
  void releaseAll() const;
  const std::vector<Entry>& entries() const noexcept { return entries_; }

 private:
  int fd_ = -1;
  char* data_ = nullptr;
  size_t length_ = 0;
  const char* strTable_ = nullptr;
  uint64_t strTableLen_ = 0;
  std::vector<Entry> entries_;
  uint64_t totalNodes_ = 0;
  uint64_t totalMoves_ = 0;
};

}  // namespace egk
