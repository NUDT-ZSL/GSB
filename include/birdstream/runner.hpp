#pragma once

#include <cstdint>
#include <string>
#include <vector>

#include "birdstream/parser.hpp"

namespace birdstream {

enum class FeedMode {
  Whole,              // 整段一次处理（独立对照口径）
  ByteAtATime,        // 逐字节
  MarkerSplit,        // 开始/结束标记内部中断
  Utf8Split,          // 多字节字符中部
  EscapeSplit,        // 转义序列中部
  FragmentBoundary,   // 片段交界中断
  Burst,              // 突发大块
  Mixed               // 逐字节与突发大块交错
};

const char* toString(FeedMode mode);

struct FeedResult {
  std::vector<CallRecord> records;
  ParserStats stats;
  double elapsedMs = 0.0;
  std::vector<double> confirmationLatencyUs;  // 每次调用收束的处理时延
  double throughputMiBs() const;
};

// 以指定形态把同一字节流送入全新解析器，回收全部调用记录。
FeedResult runStream(const std::string& bytes, FeedMode mode,
                     std::uint64_t seed = 0x9E3779B97F4A7C15ULL);

// 逐字段比对两次运行；返回不一致描述（空向量表示完全一致）。
struct Mismatch {
  std::string detail;
};
std::vector<Mismatch> compareRuns(const FeedResult& reference,
                                  const FeedResult& actual);

}  // namespace birdstream
