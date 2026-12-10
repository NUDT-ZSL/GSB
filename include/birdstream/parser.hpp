#pragma once

#include <cstddef>
#include <cstdint>
#include <functional>
#include <map>
#include <string>
#include <vector>

namespace birdstream {

// 调用终态：收束时唯一确定，不可回退。
enum class CallState {
  Completed,            // 收到合法 END
  Cancelled,            // 收到合法 CANCEL（含开始即取消、仅取消）
  Truncated,            // 流结束时仍悬挂，缺少 END
  Empty,                // BEGIN 与 END 之间没有任何参数片段
  Malformed             // 控制帧结构畸形，无法归属正常终态
};

// 值班裁决。
enum class Verdict {
  Writable,             // 可写入当日物种记录
  Resend,               // 需终端重发
  Cancelled,            // 已取消，不写入、不重发
  Dropped               // 畸形/悬挂，丢弃并在摘要中计数
};

enum class ResendReason {
  None,
  MissingParam,         // END 时缺少必备参数项
  MalformedFragment,    // 存在畸形参数片段（校验/转义/UTF-8 失败）
  Truncated,            // 缺结束标记
  EmptyCall,            // 空调用
  MalformedControl      // 控制帧畸形
};

const char* toString(CallState state);
const char* toString(Verdict verdict);
const char* toString(ResendReason reason);

// 一条参数片段的审计记录。byteRange 为该物理行在原始字节流中的 [begin,end)。
struct FragmentRecord {
  std::string callId;
  std::string paramName;
  std::string assembled;   // 反转义后的参数文本（畸形片段也保留尽力拼装结果）
  bool malformed = false;
  uint32_t crcExpected = 0;
  uint32_t crcActual = 0;
  std::size_t byteBegin = 0;
  std::size_t byteEnd = 0;
};

struct CallRecord {
  std::string callId;
  std::uint64_t seq = 0;                 // 同一 callId 复用后的第几次调用（0 起）
  CallState state = CallState::Truncated;
  Verdict verdict = Verdict::Dropped;
  ResendReason reason = ResendReason::None;
  std::map<std::string, std::string> params;
  std::vector<FragmentRecord> fragments;
  std::size_t beginOffset = 0;           // BEGIN 行字节区间
  std::size_t endOffset = 0;
  std::size_t terminalOffset = 0;        // 收束依据（END/CANCEL/EOF）的字节位置
  std::size_t fragmentCount = 0;
  std::size_t malformedCount = 0;
  std::vector<std::string> missingParams;
};

struct ParserStats {
  std::uint64_t totalBytes = 0;
  std::uint64_t physicalLines = 0;
  std::uint64_t totalCalls = 0;          // 成功 BEGIN 的调用数
  std::uint64_t completedCalls = 0;
  std::uint64_t cancelledCalls = 0;
  std::uint64_t truncatedCalls = 0;
  std::uint64_t emptyCalls = 0;
  std::uint64_t malformedCalls = 0;
  std::uint64_t writableCalls = 0;
  std::uint64_t resendCalls = 0;
  std::uint64_t droppedCalls = 0;
  std::uint64_t missingParamResends = 0;
  std::uint64_t malformedFragmentResends = 0;
  std::uint64_t truncatedResends = 0;
  std::uint64_t emptyResends = 0;
  std::uint64_t totalFragments = 0;
  std::uint64_t malformedFragments = 0;
  std::uint64_t duplicateBegin = 0;
  std::uint64_t orphanFragments = 0;    // 无法归属到任何活跃槽位的片段/控制帧
  std::uint64_t malformedControl = 0;
  std::size_t openSlotsAtEof = 0;
};

// 调用收束回调。流式模式下调用一结束即下发，内核不保留完整 CallRecord。
using CallSink = std::function<void(const CallRecord&)>;

// 流式解析内核。feed() 可在任意字节边界重复调用；finish() 收束所有悬挂槽位。
// 整段一次处理与任意切分处理走完全相同的状态机，切分只影响 feed 边界。
class StreamParser {
 public:
  explicit StreamParser(CallSink sink = {});

  void feed(const char* data, std::size_t len);
  void feed(const std::string& chunk) { feed(chunk.data(), chunk.size()); }
  void finish();

  const ParserStats& stats() const { return stats_; }
  std::size_t openSlots() const { return slots_.size(); }

 private:
  struct Slot {
    std::string callId;
    std::uint64_t seq = 0;
    std::size_t beginOffset = 0;
    std::size_t endOffset = 0;
    std::size_t fragmentCount = 0;
    std::size_t malformedCount = 0;
    std::map<std::string, std::string> params;
    std::vector<FragmentRecord> fragments;
  };

  void processLine(const char* line, std::size_t len, std::size_t lineBegin,
                   std::size_t lineEnd);
  void handleBegin(const std::vector<std::string>& fields, std::size_t lineBegin,
                   std::size_t lineEnd);
  void handleEnd(const std::vector<std::string>& fields, std::size_t lineBegin,
                 std::size_t lineEnd);
  void handleCancel(const std::vector<std::string>& fields, std::size_t lineBegin,
                    std::size_t lineEnd);
  void handleFragment(const std::vector<std::string>& fields, std::size_t lineBegin,
                      std::size_t lineEnd);
  void closeSlot(Slot& slot, CallState state, std::size_t terminalOffset);
  void countVerdict(const CallRecord& record);

  CallSink sink_;
  ParserStats stats_;
  std::string buffer_;
  std::size_t consumed_ = 0;       // buffer_ 中已按行处理的前缀长度
  std::size_t bufferBase_ = 0;     // 当前 buffer_ 首字节对应的物理流偏移
  std::map<std::string, Slot> slots_;
  std::map<std::string, std::uint64_t> callSeq_;
  bool finished_ = false;
};

}  // namespace birdstream
