#pragma once

#include <cstddef>
#include <cstdint>
#include <string>
#include <unordered_map>
#include <vector>

#include "chessstream/model.hpp"

namespace chessstream {

// A node reference on a root-to-node ancestor path.
struct NodeRef {
  std::uint32_t branchOrdinal = 0;
  std::string branchId;
  std::uint32_t seq = 0;
  std::string positionId;
  std::string move;
  std::string eval;
};

// Compact committed branch: only COMPLETE branches enter the queryable tree.
struct StoredBranch {
  std::uint32_t globalOrdinal = 0;  // ordinal among all BR attempts
  std::string id;
  std::uint32_t parentIndex = UINT32_MAX;  // index in TreeStore::branches_
  std::uint32_t rootIndex = UINT32_MAX;
  std::int32_t forkSeq = 0;
  std::string branchEval;
  std::size_t beginOffset = 0;
  std::size_t endOffset = 0;
  std::size_t confirmOffset = 0;
  std::vector<NodeData> nodes;
};

struct CanonicalBranch {
  std::uint32_t globalOrdinal = 0;
  std::string id;
  std::string parentId;  // "ROOT" for roots
  std::uint32_t rootOrdinal = UINT32_MAX;
  std::int32_t forkSeq = 0;
  std::string branchEval;
  std::size_t beginOffset = 0;
  std::size_t endOffset = 0;
  std::size_t confirmOffset = 0;
  std::vector<NodeData> nodes;
  // For each node (aligned with nodes[]), the root->node ancestor path as
  // ordered node keys "branchOrdinal#seq". Payload equality is covered by the
  // node field comparison; keys avoid quadratic string copies.
  std::vector<std::vector<std::string>> pathKeys;
};

struct CanonicalTree {
  std::vector<CanonicalBranch> branches;  // commit (END) order
  std::uint64_t nodeCount = 0;
};

struct TreeDiff {
  std::uint64_t missingNodes = 0;      // oracle has, actual lacks
  std::uint64_t duplicateNodes = 0;  // actual node key repeated
  std::uint64_t misattachedNodes = 0; // same node key but path/parent differs
  std::uint64_t fieldMismatches = 0;
  std::uint64_t extraNodes = 0;
  std::vector<std::string> details;
  bool identical() const {
    return missingNodes == 0 && duplicateNodes == 0 &&
           misattachedNodes == 0 && fieldMismatches == 0 &&
           extraNodes == 0 && details.empty();
  }
};

// Append-only queryable tree. All operations are O(depth + nodes) and the store
// never re-parses or rescans the byte stream.
class TreeStore {
 public:
  // Adds a fully validated branch. parentIndex/rootIndex are resolved from the
  // id map; returns the store index. Parent must already be committed.
  std::uint32_t addComplete(StoredBranch branch);

  const StoredBranch* findById(const std::string& id) const;
  std::uint32_t indexOfId(const std::string& id) const;
  const StoredBranch& at(std::uint32_t index) const;
  const std::vector<StoredBranch>& branches() const { return branches_; }

  std::size_t branchCount() const { return branches_.size(); }
  std::size_t nodeCount() const;

  // Root-to-node ancestor path using fork anchors; see docs/protocol.md.
  std::vector<NodeRef> ancestorPath(std::uint32_t branchIndex,
                                     std::uint32_t seq) const;
  std::vector<NodeRef> ancestorPathByBranchId(const std::string& branchId,
                                               std::uint32_t seq) const;

  // Canonical snapshot with per-node ancestor paths, in commit order.
  CanonicalTree snapshot() const;

  // Node key = (global branch ordinal, node seq).
  static std::string nodeKey(std::uint32_t branchOrdinal, std::uint32_t seq);

 private:
  std::vector<StoredBranch> branches_;
  std::unordered_map<std::string, std::uint32_t> idToIndex_;
};

// Node-by-node comparison of two canonical trees (the chunked delivery vs the
// whole-stream control). Counts missing / wrong-parent / duplicate explicitly.
TreeDiff diffCanonicalTrees(const CanonicalTree& expected,
                            const CanonicalTree& actual);

}  // namespace chessstream
