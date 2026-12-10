#pragma once

#include <fstream>
#include <string>
#include <vector>

#include "birdstream/parser.hpp"

namespace birdstream {

// 小批量对照口径：收集全部 CallRecord，供整段/切分逐字段比对。
class CollectingSink {
 public:
  void operator()(const CallRecord& record) { records.push_back(record); }
  std::vector<CallRecord> records;
};

// 流式审计落盘：调用收束即写一条 JSONL，常驻内存不随调用总量线性增长。
class JsonlAuditSink {
 public:
  explicit JsonlAuditSink(const std::string& path);
  void operator()(const CallRecord& record);
  std::uint64_t lines() const { return lines_; }

 private:
  std::ofstream out_;
  std::uint64_t lines_ = 0;
};

// 按裁决分流的 JSONL 清单：可写入 / 需重发 / 已取消。
class ListSink {
 public:
  ListSink(const std::string& writablePath, const std::string& resendPath,
           const std::string& cancelledPath);
  void operator()(const CallRecord& record);

  std::uint64_t writableCount = 0;
  std::uint64_t resendCount = 0;
  std::uint64_t cancelledCount = 0;

 private:
  std::ofstream writable_;
  std::ofstream resend_;
  std::ofstream cancelled_;
};

// 运行摘要（键值文本，便于值班员与 CI 同时读取）。
std::string renderSummary(const ParserStats& stats);

// 单条调用的审计 JSON（与 JsonlAuditSink 落盘格式一致）。
std::string renderAuditJson(const CallRecord& record);

}  // namespace birdstream
