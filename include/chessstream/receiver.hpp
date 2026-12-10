#pragma once

#include <cstddef>
#include <cstdint>
#include <functional>
#include <memory>
#include <string>
#include <vector>

#include "chessstream/model.hpp"
#include "chessstream/store.hpp"

namespace chessstream {

using TerminalCallback = std::function<void(const BranchOutcome&)>;
using IncidentCallback = std::function<void(const IncidentRecord&)>;

// Incremental receive kernel.
//
// The same state machine drives whole-stream processing and arbitrary chunk
// feeding: feed() may be called at any byte boundary (including inside marker
// tokens, escaped sequences and multi-byte UTF-8 characters). Chunk boundaries
// only affect when bytes arrive, never how frames are interpreted.
//
// Guarantees:
//  * a branch is committed to the queryable TreeStore only after its valid E;
//  * a malformed fragment rejects exactly its own branch and the kernel
//    resynchronises at that branch's E / next BR, so neighbours are untouched;
//  * a branch without E at finish() gets the unique PENDING terminal state;
//  * offsets are canonical absolute byte positions independent of chunking.
class Receiver {
 public:
  Receiver();
  Receiver(TerminalCallback onTerminal, IncidentCallback onIncident = {});

  void setTerminalCallback(TerminalCallback callback) {
    onTerminal_ = std::move(callback);
  }

  void feed(const char* data, std::size_t len);
  void feed(const std::string& chunk) { feed(chunk.data(), chunk.size()); }
  void finish();

  const TreeStore& store() const { return store_; }
  const std::vector<BranchOutcome>& outcomes() const { return outcomes_; }
  const std::vector<IncidentRecord>& incidents() const { return incidents_; }
  const ReceiverStats& stats() const { return stats_; }
  bool finished() const { return finished_; }

  // Display-side incremental query surface.
  const StoredBranch* queryBranch(const std::string& id) const {
    return store_.findById(id);
  }
  std::vector<NodeRef> ancestorPath(const std::string& branchId,
                                     std::uint32_t seq) const {
    return store_.ancestorPathByBranchId(branchId, seq);
  }

 private:
  struct ActiveBranch {
    BranchOutcome outcome;
    std::string canonical;  // CRC input for the branch E checksum
    bool rejected = false;
    RejectReason firstReason = RejectReason::None;
    std::string firstDetail;
    std::size_t faultBegin = 0;
    std::size_t faultEnd = 0;
    bool hasFaultRange = false;
  };

  void processLine(const char* line, std::size_t len, std::size_t begin,
                   std::size_t end);
  void handleBranchStart(const std::vector<std::string>& fields,
                         std::size_t begin, std::size_t end);
  void handleNode(const std::vector<std::string>& fields, std::size_t begin,
                  std::size_t end);
  void handleBranchEnd(const std::vector<std::string>& fields,
                       std::size_t begin, std::size_t end);
  void handleUnknownFrame(const std::string& type, const std::string& rawLine,
                         std::size_t begin, std::size_t end);

  void markRejected(ActiveBranch& active, RejectReason reason,
                    std::string detail, std::size_t faultBegin,
                    std::size_t faultEnd);
  void finalizeComplete(ActiveBranch& active, std::size_t terminalOffset);
  void finalizeRejected(ActiveBranch& active, std::size_t spanEnd);
  void finalizePending(ActiveBranch& active, std::size_t spanEnd);
  void emitOutcome(BranchOutcome outcome);
  void addIncident(RejectReason reason, std::uint32_t branchOrdinal,
                   const std::string& branchId, std::string detail,
                   std::size_t begin, std::size_t end,
                   const std::string& preview, const NodeData* last);

  TreeStore store_;
  std::vector<BranchOutcome> outcomes_;
  std::vector<IncidentRecord> incidents_;
  ReceiverStats stats_;
  TerminalCallback onTerminal_;
  IncidentCallback onIncident_;

  std::string buffer_;
  std::size_t baseOffset_ = 0;
  std::size_t consumed_ = 0;  // buffer_ 中已按行处理的前缀长度
  std::uint32_t nextOrdinal_ = 0;
  std::unique_ptr<ActiveBranch> active_;
  bool finished_ = false;
};

}  // namespace chessstream
