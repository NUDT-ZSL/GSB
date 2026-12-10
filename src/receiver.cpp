#include "chessstream/receiver.hpp"

#include <cstdlib>
#include <utility>

#include "chessstream/protocol.hpp"

namespace chessstream {

namespace {

bool parseDecimalU32(const std::string& text, std::uint32_t& value) {
  if (text.empty() || text.size() > 10) return false;
  std::uint64_t parsed = 0;
  for (char c : text) {
    if (c < '0' || c > '9') return false;
    parsed = parsed * 10 + static_cast<unsigned>(c - '0');
    if (parsed > 0xFFFFFFFFULL) return false;
  }
  value = static_cast<std::uint32_t>(parsed);
  return true;
}

std::string previewLine(const char* line, std::size_t len) {
  std::string preview(line, len);
  if (preview.size() > 160) preview.resize(160);
  return preview;
}

}  // namespace

Receiver::Receiver() : Receiver(nullptr, nullptr) {}

Receiver::Receiver(TerminalCallback onTerminal, IncidentCallback onIncident)
    : onTerminal_(std::move(onTerminal)),
      onIncident_(std::move(onIncident)) {}

void Receiver::feed(const char* data, std::size_t len) {
  if (len == 0 || finished_) return;
  stats_.totalBytes += len;
  buffer_.append(data, len);

  // Linear scan over newly available bytes: find each LF starting at the
  // current consumption position. Processed prefixes are not erased per line
  // (that would make a single huge chunk O(n^2) via repeated memmoves); instead
  // the prefix is compacted in amortised O(n) fashion once it is both large
  // and dominant.
  while (true) {
    std::size_t newline = buffer_.find('\n', consumed_);
    if (newline == std::string::npos) break;
    std::size_t lineBegin = baseOffset_ + consumed_;
    std::size_t lineEnd = baseOffset_ + newline + 1;
    processLine(buffer_.data() + consumed_, newline - consumed_, lineBegin,
                lineEnd);
    consumed_ = newline + 1;
  }

  if (consumed_ >= 4096 && consumed_ >= buffer_.size() / 2) {
    buffer_.erase(0, consumed_);
    baseOffset_ += consumed_;
    consumed_ = 0;
  }
}

void Receiver::finish() {
  if (finished_) return;
  finished_ = true;

  if (consumed_ < buffer_.size()) {
    std::size_t lineBegin = baseOffset_ + consumed_;
    std::size_t lineEnd = baseOffset_ + buffer_.size();
    processLine(buffer_.data() + consumed_, buffer_.size() - consumed_,
                lineBegin, lineEnd);
  }
  buffer_.clear();
  consumed_ = 0;

  if (active_) {
    if (active_->rejected) {
      finalizeRejected(*active_, stats_.totalBytes);
    } else {
      finalizePending(*active_, stats_.totalBytes);
    }
    active_.reset();
  }
}

void Receiver::processLine(const char* line, std::size_t len,
                            std::size_t begin, std::size_t end) {
  ++stats_.physicalLines;
  std::string text(line, len);
  if (text.empty()) return;  // 空行仅计数

  std::vector<std::string> fields = splitFields(text);
  if (fields.empty()) return;
  const std::string& type = fields.front();

  // Resynchronisation for a branch already doomed by a local malformed frame:
  // consume the remainder of its frame and close exactly at its E (or at the
  // next BR / EOF). This is what prevents one bad fragment from swallowing
  // neighbouring branches.
  if (active_ && active_->rejected) {
    if (type == "E") {
      handleBranchEnd(fields, begin, end);
      return;
    }
    if (type == "BR") {
      finalizeRejected(*active_, begin);
      active_.reset();
      // Fall through: the new BR starts a fresh branch below.
    } else {
      return;  // 属于被拒分支的残余 N/杂帧，不再影响树
    }
  }

  if (type == "BR") {
    handleBranchStart(fields, begin, end);
  } else if (type == "N") {
    handleNode(fields, begin, end);
  } else if (type == "E") {
    handleBranchEnd(fields, begin, end);
  } else if (type == "GSBSTREAM") {
    if (fields.size() < 2 || fields[1] != std::to_string(kProtocolVersion)) {
      addIncident(RejectReason::UnknownFrame, UINT32_MAX, "",
                  "bad stream header version", begin, end,
                  previewLine(line, len), nullptr);
    }
  } else {
    if (active_ && !active_->rejected) {
      // 分支内部出现无法识别的帧：局部畸形只否决所属分支。
      markRejected(*active_, RejectReason::UnknownFrame,
                   "unrecognized frame type '" + jsonEscape(type) + "'",
                   begin, end);
    } else {
      handleUnknownFrame(type, text, begin, end);
    }
  }
}

void Receiver::handleBranchStart(const std::vector<std::string>& fields,
                                  std::size_t begin, std::size_t end) {
  // A BR while a well-formed active branch never saw E means the previous frame
  // is truncated at this boundary. Close it as PENDING first: never attach the
  // new branch's nodes to the old slot.
  if (active_) {
    finalizePending(*active_, begin);
    active_.reset();
  }

  ++stats_.branchStarts;
  auto active = std::make_unique<ActiveBranch>();
  active->outcome.ordinal = nextOrdinal_++;
  active->outcome.beginOffset = begin;
  active->outcome.endOffset = end;
  active->outcome.confirmOffset = end;

  if (fields.size() != 5) {
    if (fields.size() >= 2) active->outcome.id = fields[1];
    markRejected(*active, RejectReason::BadBranchHeader,
                 "BR field count=" + std::to_string(fields.size()) + " expected 5",
                 begin, end);
    active_ = std::move(active);
    return;
  }

  const std::string& id = fields[1];
  const std::string& parent = fields[2];
  const std::string& forkText = fields[3];
  const std::string& branchEval = fields[4];

  active->outcome.id = id;
  active->outcome.parentId = parent;
  active->outcome.branchEval = branchEval;

  if (!isValidBranchId(id)) {
    markRejected(*active, RejectReason::BadBranchHeader,
                 "invalid branch id '" + jsonEscape(id) + "'", begin, end);
    active_ = std::move(active);
    return;
  }
  std::uint32_t forkValue = 0;
  if (!parseDecimalU32(forkText, forkValue) || forkValue > 100000) {
    markRejected(*active, RejectReason::BadBranchHeader,
                 "invalid fork anchor '" + forkText + "'", begin, end);
    active_ = std::move(active);
    return;
  }
  active->outcome.forkSeq = static_cast<std::int32_t>(forkValue);

  if (!isValidEval(branchEval)) {
    markRejected(*active, RejectReason::BadEval,
                 "invalid branch eval '" + branchEval + "'", begin, end);
    active_ = std::move(active);
    return;
  }

  if (store_.findById(id) != nullptr) {
    markRejected(*active, RejectReason::DuplicateBranch,
                 "branch id already committed: " + id, begin, end);
    active_ = std::move(active);
    return;
  }

  if (parent != "ROOT") {
    const StoredBranch* parentBranch = store_.findById(parent);
    if (parentBranch == nullptr) {
      markRejected(*active, RejectReason::ParentUnresolved,
                   "parent branch not committed: " + parent, begin, end);
      active_ = std::move(active);
      return;
    }
    if (forkValue > parentBranch->nodes.size()) {
      markRejected(*active, RejectReason::BadForkAnchor,
                   "fork seq " + std::to_string(forkValue) +
                       " exceeds parent node count " +
                       std::to_string(parentBranch->nodes.size()),
                   begin, end);
      active_ = std::move(active);
      return;
    }
  }

  active_ = std::move(active);
}

void Receiver::handleNode(const std::vector<std::string>& fields,
                          std::size_t begin, std::size_t end) {
  if (!active_) {
    ++stats_.orphanFrames;
    addIncident(RejectReason::OrphanFrame, UINT32_MAX, "",
                "node frame without active branch", begin, end,
                "", nullptr);
    return;
  }
  ActiveBranch& active = *active_;
  if (active.rejected) return;

  if (fields.size() != 6) {
    markRejected(active, RejectReason::BadFieldCount,
                 "N field count=" + std::to_string(fields.size()) + " expected 6",
                 begin, end);
    return;
  }

  const std::string& seqText = fields[1];
  const std::string& positionId = fields[2];
  const std::string& moveRaw = fields[3];
  const std::string& eval = fields[4];
  const std::string& crcText = fields[5];

  std::uint32_t seq = 0;
  if (!parseDecimalU32(seqText, seq) || seq == 0) {
    markRejected(active, RejectReason::BadNodeSequence,
                 "invalid node seq '" + seqText + "'", begin, end);
    return;
  }
  const std::uint32_t expectedSeq =
      static_cast<std::uint32_t>(active.outcome.nodes.size()) + 1;
  if (seq != expectedSeq) {
    markRejected(active, RejectReason::BadNodeSequence,
                 "node seq=" + std::to_string(seq) + " expected " +
                     std::to_string(expectedSeq),
                 begin, end);
    return;
  }

  if (!isValidPositionId(positionId)) {
    markRejected(active, RejectReason::BadPositionId,
                 "invalid position id '" + jsonEscape(positionId) + "'",
                 begin, end);
    return;
  }

  std::string move;
  if (!unescapeField(moveRaw, move)) {
    markRejected(active, RejectReason::BadEscape,
                 "illegal escape sequence in move field", begin, end);
    return;
  }
  if (move.empty()) {
    markRejected(active, RejectReason::BadFieldCount,
                 "empty move name", begin, end);
    return;
  }
  if (move.size() > 1024 || !isValidUtf8(move)) {
    markRejected(active, RejectReason::InvalidUtf8,
                 "move is not valid strict UTF-8 (bytes=" +
                     std::to_string(move.size()) + ")",
                 begin, end);
    return;
  }
  if (!isValidEval(eval)) {
    markRejected(active, RejectReason::BadEval,
                 "invalid node eval '" + eval + "'", begin, end);
    return;
  }

  std::uint32_t expectedCrc = 0;
  if (!parseHex8(crcText, expectedCrc)) {
    markRejected(active, RejectReason::NodeChecksumMismatch,
                 "bad node crc hex '" + crcText + "'", begin, end);
    return;
  }
  const std::string canonical =
      canonicalNodeText(seq, positionId, move, eval);
  const std::uint32_t actualCrc = crc32(canonical);
  if (actualCrc != expectedCrc) {
    markRejected(active, RejectReason::NodeChecksumMismatch,
                 "node crc expected=" + crcText +
                     " actual=" + std::to_string(actualCrc),
                 begin, end);
    return;
  }

  NodeData node;
  node.seq = seq;
  node.positionId = positionId;
  node.move = std::move(move);
  node.eval = eval;
  node.crc = actualCrc;
  node.lineBegin = begin;
  node.lineEnd = end;

  if (!active.canonical.empty()) active.canonical.push_back('\n');
  active.canonical += canonical;

  active.outcome.nodes.push_back(node);
  active.outcome.lastDelivered = node;
  active.outcome.hasLastDelivered = true;
  ++stats_.totalNodes;
}

void Receiver::handleBranchEnd(const std::vector<std::string>& fields,
                                std::size_t begin, std::size_t end) {
  if (fields.size() != 4) {
    if (active_ && !active_->rejected) {
      markRejected(*active_, RejectReason::BadFieldCount,
                   "E field count=" + std::to_string(fields.size()) +
                       " expected 4",
                   begin, end);
    } else {
      ++stats_.orphanFrames;
      addIncident(RejectReason::OrphanEnd, UINT32_MAX, "",
                  "malformed E frame", begin, end, "", nullptr);
    }
    return;
  }

  const std::string& id = fields[1];
  std::uint32_t declaredCount = 0;
  std::uint32_t expectedCrc = 0;
  const bool countOk = parseDecimalU32(fields[2], declaredCount);
  const bool crcOk = parseHex8(fields[3], expectedCrc);

  if (!active_) {
    ++stats_.orphanFrames;
    addIncident(RejectReason::OrphanEnd, UINT32_MAX, id,
                "E without active branch", begin, end, "", nullptr);
    return;
  }

  ActiveBranch& active = *active_;
  if (active.outcome.id != id) {
    ++stats_.orphanFrames;
    addIncident(RejectReason::OrphanEnd, active.outcome.ordinal,
                active.outcome.id,
                "E id '" + id + "' does not match active branch '" +
                    active.outcome.id + "'",
                begin, end, "",
                active.outcome.hasLastDelivered ? &active.outcome.lastDelivered
                                                 : nullptr);
    return;
  }

  if (active.rejected) {
    // First fatal reason already recorded; the matching E closes the span.
    finalizeRejected(active, end);
    active_.reset();
    return;
  }

  active.outcome.expectedNodeCount = declaredCount;
  active.outcome.crcExpected = expectedCrc;

  if (!countOk) {
    markRejected(active, RejectReason::EndCountMismatch,
                 "E node count not decimal: '" + fields[2] + "'", begin, end);
    finalizeRejected(active, end);
    active_.reset();
    return;
  }
  if (declaredCount != active.outcome.nodes.size()) {
    markRejected(active, RejectReason::EndCountMismatch,
                 "E declares " + std::to_string(declaredCount) +
                     " nodes but kernel parsed " +
                     std::to_string(active.outcome.nodes.size()),
                 begin, end);
    finalizeRejected(active, end);
    active_.reset();
    return;
  }
  if (!crcOk) {
    markRejected(active, RejectReason::EndChecksumMismatch,
                 "E crc not 8 hex digits: '" + fields[3] + "'", begin, end);
    finalizeRejected(active, end);
    active_.reset();
    return;
  }
  const std::uint32_t actualCrc = crc32(active.canonical);
  active.outcome.crcActual = actualCrc;
  if (actualCrc != expectedCrc) {
    markRejected(active, RejectReason::EndChecksumMismatch,
                 "branch crc expected=" + fields[3] +
                     " actual=" + std::to_string(actualCrc),
                 begin, end);
    finalizeRejected(active, end);
    active_.reset();
    return;
  }

  finalizeComplete(active, end);
  active_.reset();
}

void Receiver::handleUnknownFrame(const std::string& type,
                                  const std::string& rawLine,
                                  std::size_t begin, std::size_t end) {
  ++stats_.malformedLines;
  ++stats_.orphanFrames;
  addIncident(RejectReason::UnknownFrame, UINT32_MAX, "",
              "unrecognized frame type '" + jsonEscape(type) + "'", begin, end,
              rawLine, nullptr);
}

void Receiver::markRejected(ActiveBranch& active, RejectReason reason,
                             std::string detail, std::size_t faultBegin,
                             std::size_t faultEnd) {
  ++stats_.malformedLines;
  if (!active.rejected) {
    active.rejected = true;
    active.firstReason = reason;
    active.firstDetail = std::move(detail);
    active.faultBegin = faultBegin;
    active.faultEnd = faultEnd;
    active.hasFaultRange = true;
  }
}

void Receiver::finalizeComplete(ActiveBranch& active,
                                 std::size_t terminalOffset) {
  BranchOutcome outcome = std::move(active.outcome);
  outcome.state = BranchState::Complete;
  outcome.reason = RejectReason::None;
  outcome.detail.clear();
  outcome.endOffset = terminalOffset;
  outcome.confirmOffset = terminalOffset;
  outcome.nodeCount = static_cast<std::uint32_t>(outcome.nodes.size());

  StoredBranch stored;
  stored.globalOrdinal = outcome.ordinal;
  stored.id = outcome.id;
  stored.forkSeq = outcome.forkSeq;
  stored.branchEval = outcome.branchEval;
  stored.beginOffset = outcome.beginOffset;
  stored.endOffset = terminalOffset;
  stored.confirmOffset = terminalOffset;
  stored.nodes = std::move(outcome.nodes);
  if (outcome.parentId == "ROOT") {
    stored.parentIndex = UINT32_MAX;
  } else {
    stored.parentIndex = store_.indexOfId(outcome.parentId);
  }
  store_.addComplete(std::move(stored));

  ++stats_.completeBranches;
  emitOutcome(std::move(outcome));
}

void Receiver::finalizeRejected(ActiveBranch& active, std::size_t spanEnd) {
  BranchOutcome outcome = std::move(active.outcome);
  outcome.state = BranchState::Rejected;
  outcome.reason = active.firstReason;
  outcome.detail = std::move(active.firstDetail);
  outcome.endOffset = spanEnd;
  outcome.confirmOffset = spanEnd;
  outcome.faultBegin = active.faultBegin;
  outcome.faultEnd = active.faultEnd;
  outcome.hasFaultRange = active.hasFaultRange;
  outcome.nodeCount = static_cast<std::uint32_t>(outcome.nodes.size());
  ++stats_.rejectedBranches;
  emitOutcome(std::move(outcome));
}

void Receiver::finalizePending(ActiveBranch& active, std::size_t spanEnd) {
  BranchOutcome outcome = std::move(active.outcome);
  outcome.state = BranchState::Pending;
  outcome.reason = RejectReason::TruncatedMissingEnd;
  outcome.detail = "stream ended before the branch E marker";
  outcome.endOffset = spanEnd;
  outcome.confirmOffset = spanEnd;
  outcome.nodeCount = static_cast<std::uint32_t>(outcome.nodes.size());
  ++stats_.pendingBranches;
  emitOutcome(std::move(outcome));
}

void Receiver::emitOutcome(BranchOutcome outcome) {
  outcomes_.push_back(std::move(outcome));
  if (onTerminal_) onTerminal_(outcomes_.back());
}

void Receiver::addIncident(RejectReason reason, std::uint32_t branchOrdinal,
                            const std::string& branchId, std::string detail,
                            std::size_t begin, std::size_t end,
                            const std::string& preview,
                            const NodeData* last) {
  IncidentRecord record;
  record.serial = static_cast<std::uint64_t>(incidents_.size()) + 1;
  record.branchOrdinal = branchOrdinal;
  record.branchId = branchId;
  record.reason = reason;
  record.category = reasonCategory(reason);
  record.detail = std::move(detail);
  record.begin = begin;
  record.end = end;
  record.rawPreview = preview;
  if (last != nullptr) {
    record.hasLastDelivered = true;
    record.lastDelivered = *last;
  }
  incidents_.push_back(std::move(record));
  if (onIncident_) onIncident_(incidents_.back());
}

}  // namespace chessstream
