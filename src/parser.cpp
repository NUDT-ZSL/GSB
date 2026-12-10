#include "birdstream/parser.hpp"

#include <algorithm>
#include <utility>

#include "birdstream/protocol.hpp"

namespace birdstream {

namespace {

// 转义感知切分：仅在未被反斜杠转义的 '|' 处分割物理帧。
// payload 内部的 \|、\"、\\ 等序列保持完整，留给 unescapePayload 处理。
std::vector<std::string> splitFrame(const std::string& line) {
  std::vector<std::string> parts;
  std::size_t start = 0;
  for (std::size_t i = 0; i < line.size(); ++i) {
    if (line[i] == '\\') {
      ++i;  // 跳过被转义的下一字符，避免其被当作分隔符
      continue;
    }
    if (line[i] == '|') {
      parts.push_back(line.substr(start, i - start));
      start = i + 1;
    }
  }
  parts.push_back(line.substr(start));
  return parts;
}

}  // namespace

const char* toString(CallState state) {
  switch (state) {
    case CallState::Completed: return "COMPLETED";
    case CallState::Cancelled: return "CANCELLED";
    case CallState::Truncated: return "TRUNCATED";
    case CallState::Empty: return "EMPTY";
    case CallState::Malformed: return "MALFORMED";
  }
  return "UNKNOWN";
}

const char* toString(Verdict verdict) {
  switch (verdict) {
    case Verdict::Writable: return "WRITABLE";
    case Verdict::Resend: return "RESEND";
    case Verdict::Cancelled: return "CANCELLED";
    case Verdict::Dropped: return "DROPPED";
  }
  return "UNKNOWN";
}

const char* toString(ResendReason reason) {
  switch (reason) {
    case ResendReason::None: return "NONE";
    case ResendReason::MissingParam: return "MISSING_PARAM";
    case ResendReason::MalformedFragment: return "MALFORMED_FRAGMENT";
    case ResendReason::Truncated: return "TRUNCATED";
    case ResendReason::EmptyCall: return "EMPTY_CALL";
    case ResendReason::MalformedControl: return "MALFORMED_CONTROL";
  }
  return "UNKNOWN";
}

StreamParser::StreamParser(CallSink sink) : sink_(std::move(sink)) {}

void StreamParser::feed(const char* data, std::size_t len) {
  if (len == 0 || finished_) return;
  stats_.totalBytes += len;
  buffer_.append(data, len);

  std::size_t pos = consumed_;
  while (true) {
    std::size_t nl = buffer_.find('\n', pos);
    if (nl == std::string::npos) break;
    std::size_t lineBegin = bufferBase_ + pos;
    std::size_t lineEnd = bufferBase_ + nl + 1;
    processLine(buffer_.data() + pos, nl - pos, lineBegin, lineEnd);
    pos = nl + 1;
  }
  consumed_ = pos;
  if (consumed_ > 0) {
    buffer_.erase(0, consumed_);
    bufferBase_ += consumed_;
    consumed_ = 0;
  }
}

void StreamParser::finish() {
  if (finished_) return;
  finished_ = true;
  if (consumed_ < buffer_.size()) {
    std::size_t lineBegin = bufferBase_ + consumed_;
    std::size_t lineEnd = bufferBase_ + buffer_.size();
    processLine(buffer_.data() + consumed_, buffer_.size() - consumed_,
                lineBegin, lineEnd);
  }
  buffer_.clear();
  consumed_ = 0;

  stats_.openSlotsAtEof = slots_.size();  // finish 入口处仍悬挂的调用数
  // EOF 收束顺序按调用出现顺序（seq）确定，保证任意切分下输出顺序一致。
  std::vector<Slot*> ordered;
  ordered.reserve(slots_.size());
  for (auto& entry : slots_) ordered.push_back(&entry.second);
  std::sort(ordered.begin(), ordered.end(),
            [](const Slot* a, const Slot* b) { return a->seq < b->seq; });
  for (Slot* slot : ordered) {
    closeSlot(*slot, CallState::Truncated, bufferBase_ + buffer_.size());
  }
  slots_.clear();
  stats_.openSlotsAtEof = 0;  // 全部已唯一收束，流结束后无残留挂起
}

void StreamParser::processLine(const char* line, std::size_t len,
                               std::size_t lineBegin, std::size_t lineEnd) {
  ++stats_.physicalLines;
  std::string text(line, len);
  if (text.empty()) return;  // 空行：物理行计数保留，不参与归属
  std::vector<std::string> fields = splitFrame(text);
  const std::string& type = fields.front();
  if (type == "BEGIN") {
    handleBegin(fields, lineBegin, lineEnd);
  } else if (type == "END") {
    handleEnd(fields, lineBegin, lineEnd);
  } else if (type == "CANCEL") {
    handleCancel(fields, lineBegin, lineEnd);
  } else if (type == "P") {
    handleFragment(fields, lineBegin, lineEnd);
  } else {
    // 全畸形块/未知帧：无法归属任何调用，仅计摘要，绝不影响相邻调用。
    ++stats_.malformedControl;
    ++stats_.orphanFragments;
  }
}

void StreamParser::handleBegin(const std::vector<std::string>& fields,
                               std::size_t lineBegin, std::size_t lineEnd) {
  if (fields.size() != 2 || fields[1].empty()) {
    ++stats_.malformedControl;
    return;
  }
  const std::string& id = fields[1];
  if (slots_.find(id) != slots_.end()) {
    // 重复调用标识：槽位仍活跃，拒绝重复开槽，原调用不受影响。
    ++stats_.duplicateBegin;
    ++stats_.malformedControl;
    return;
  }
  Slot slot;
  slot.callId = id;
  slot.seq = callSeq_[id]++;
  slot.beginOffset = lineBegin;
  slot.endOffset = lineEnd;
  slots_.emplace(id, std::move(slot));
  ++stats_.totalCalls;
}

void StreamParser::handleEnd(const std::vector<std::string>& fields,
                             std::size_t lineBegin, std::size_t lineEnd) {
  if (fields.size() != 2 || fields[1].empty()) {
    ++stats_.malformedControl;
    return;
  }
  auto it = slots_.find(fields[1]);
  if (it == slots_.end()) {
    ++stats_.malformedControl;
    ++stats_.orphanFragments;
    return;
  }
  it->second.endOffset = lineEnd;
  closeSlot(it->second, CallState::Completed, lineBegin);
  slots_.erase(it);
}

void StreamParser::handleCancel(const std::vector<std::string>& fields,
                                std::size_t lineBegin, std::size_t) {
  if (fields.size() != 2 || fields[1].empty()) {
    ++stats_.malformedControl;
    return;
  }
  auto it = slots_.find(fields[1]);
  if (it == slots_.end()) {
    ++stats_.malformedControl;
    ++stats_.orphanFragments;
    return;
  }
  // 收束恰好一次：收束后立即删槽，后续同 ID 帧成为可计数的孤立帧。
  closeSlot(it->second, CallState::Cancelled, lineBegin);
  slots_.erase(it);
}

void StreamParser::handleFragment(const std::vector<std::string>& fields,
                                  std::size_t lineBegin,
                                  std::size_t lineEnd) {
  // 结构不足以取出 ID 时，该块无法归属，按孤立畸形处理。
  if (fields.size() < 2 || fields[1].empty()) {
    ++stats_.malformedControl;
    ++stats_.orphanFragments;
    return;
  }
  const std::string& id = fields[1];
  auto it = slots_.find(id);
  if (it == slots_.end()) {
    ++stats_.orphanFragments;
    ++stats_.malformedControl;
    return;
  }
  Slot& slot = it->second;
  ++stats_.totalFragments;
  ++slot.fragmentCount;

  FragmentRecord record;
  record.callId = id;
  record.byteBegin = lineBegin;
  record.byteEnd = lineEnd;

  bool malformed = false;
  std::string rawPayload;
  if (fields.size() != 5) {
    malformed = true;  // 物理分隔符数量错误（含 payload 中未转义的 '|'）
  } else {
    record.paramName = fields[2];
    rawPayload = fields[4];
    std::uint16_t expectedCrc = 0;
    if (std::find(kRequiredParams.begin(), kRequiredParams.end(),
                  record.paramName) == kRequiredParams.end() ||
        !parseHex4(fields[3], expectedCrc)) {
      malformed = true;
    }
    std::string unescaped;
    if (!unescapePayload(rawPayload, unescaped)) {
      malformed = true;
      record.assembled = rawPayload;  // 尽力保留原文供审计
    } else {
      record.assembled = unescaped;
      if (!isValidUtf8(unescaped.data(), unescaped.size())) {
        malformed = true;  // 拒绝产生替换字符：非法 UTF-8 直接判畸形
      } else {
        std::uint16_t actualCrc =
            crc16Ccitt(unescaped.data(), unescaped.size());
        record.crcExpected = expectedCrc;
        record.crcActual = actualCrc;
        if (actualCrc != expectedCrc) malformed = true;
        if (!malformed && record.paramName == "confidence" &&
            !isValidConfidence(unescaped)) {
          malformed = true;
        }
      }
    }
  }

  record.malformed = malformed;
  if (malformed) {
    ++stats_.malformedFragments;
    ++slot.malformedCount;
    if (record.assembled.empty()) record.assembled = rawPayload;
  } else {
    // 同名片段以最后一条合法值为准；所有片段仍逐条保留在审计记录中。
    slot.params[record.paramName] = record.assembled;
  }
  slot.fragments.push_back(std::move(record));
}

void StreamParser::closeSlot(Slot& slot, CallState state,
                             std::size_t terminalOffset) {
  CallRecord record;
  record.callId = slot.callId;
  record.seq = slot.seq;
  record.beginOffset = slot.beginOffset;
  record.endOffset = slot.endOffset;
  record.terminalOffset = terminalOffset;
  record.fragmentCount = slot.fragmentCount;
  record.malformedCount = slot.malformedCount;
  record.params = slot.params;
  record.fragments = std::move(slot.fragments);

  for (const std::string& required : kRequiredParams) {
    if (record.params.find(required) == record.params.end()) {
      record.missingParams.push_back(required);
    }
  }

  if (state == CallState::Completed && record.fragmentCount == 0) {
    state = CallState::Empty;
  }
  record.state = state;

  switch (state) {
    case CallState::Completed:
      if (record.malformedCount > 0) {
        record.verdict = Verdict::Resend;
        record.reason = ResendReason::MalformedFragment;
      } else if (!record.missingParams.empty()) {
        record.verdict = Verdict::Resend;
        record.reason = ResendReason::MissingParam;
      } else {
        record.verdict = Verdict::Writable;
        record.reason = ResendReason::None;
      }
      break;
    case CallState::Empty:
      record.verdict = Verdict::Resend;
      record.reason = ResendReason::EmptyCall;
      break;
    case CallState::Cancelled:
      record.verdict = Verdict::Cancelled;
      record.reason = ResendReason::None;
      break;
    case CallState::Truncated:
      record.verdict = Verdict::Resend;
      record.reason = ResendReason::Truncated;
      break;
    case CallState::Malformed:
      record.verdict = Verdict::Dropped;
      record.reason = ResendReason::MalformedControl;
      break;
  }

  countVerdict(record);
  if (sink_) sink_(record);
}

void StreamParser::countVerdict(const CallRecord& record) {
  switch (record.state) {
    case CallState::Completed: ++stats_.completedCalls; break;
    case CallState::Cancelled: ++stats_.cancelledCalls; break;
    case CallState::Truncated: ++stats_.truncatedCalls; break;
    case CallState::Empty: ++stats_.emptyCalls; break;
    case CallState::Malformed: ++stats_.malformedCalls; break;
  }
  switch (record.verdict) {
    case Verdict::Writable: ++stats_.writableCalls; break;
    case Verdict::Resend:
      ++stats_.resendCalls;
      switch (record.reason) {
        case ResendReason::MissingParam: ++stats_.missingParamResends; break;
        case ResendReason::MalformedFragment:
          ++stats_.malformedFragmentResends;
          break;
        case ResendReason::Truncated: ++stats_.truncatedResends; break;
        case ResendReason::EmptyCall: ++stats_.emptyResends; break;
        default: break;
      }
      break;
    case Verdict::Cancelled:
    case Verdict::Dropped: ++stats_.droppedCalls; break;
  }
}

}  // namespace birdstream
