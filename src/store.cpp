#include "chessstream/store.hpp"

#include <algorithm>
#include <map>
#include <sstream>

namespace chessstream {

std::uint32_t TreeStore::addComplete(StoredBranch branch) {
  const std::uint32_t index = static_cast<std::uint32_t>(branches_.size());
  if (branch.parentIndex != UINT32_MAX) {
    // Root follows the parent chain; parents are committed before children in
    // stream order, so the chain is already complete.
    std::uint32_t root = branch.parentIndex;
    while (branches_[root].parentIndex != UINT32_MAX) {
      root = branches_[root].parentIndex;
    }
    branch.rootIndex = root;
  } else {
    branch.rootIndex = index;
  }
  idToIndex_[branch.id] = index;
  branches_.push_back(std::move(branch));
  return index;
}

const StoredBranch* TreeStore::findById(const std::string& id) const {
  auto it = idToIndex_.find(id);
  if (it == idToIndex_.end()) return nullptr;
  return &branches_[it->second];
}

std::uint32_t TreeStore::indexOfId(const std::string& id) const {
  auto it = idToIndex_.find(id);
  if (it == idToIndex_.end()) return UINT32_MAX;
  return it->second;
}

const StoredBranch& TreeStore::at(std::uint32_t index) const {
  return branches_.at(index);
}

std::size_t TreeStore::nodeCount() const {
  std::size_t total = 0;
  for (const StoredBranch& branch : branches_) total += branch.nodes.size();
  return total;
}

std::vector<NodeRef> TreeStore::ancestorPath(std::uint32_t branchIndex,
                                             std::uint32_t seq) const {
  std::vector<std::uint32_t> chain;
  std::uint32_t cursor = branchIndex;
  while (true) {
    chain.push_back(cursor);
    const StoredBranch& current = branches_[cursor];
    if (current.parentIndex == UINT32_MAX) break;
    cursor = current.parentIndex;
  }
  std::reverse(chain.begin(), chain.end());  // root -> target branch

  std::vector<NodeRef> path;
  for (std::size_t i = 0; i < chain.size(); ++i) {
    const StoredBranch& branch = branches_[chain[i]];
    std::uint32_t upto = seq;
    if (i + 1 < chain.size()) {
      // The next branch forks inside this branch at its forkSeq anchor.
      upto = static_cast<std::uint32_t>(branches_[chain[i + 1]].forkSeq);
      if (upto > branch.nodes.size()) upto = static_cast<std::uint32_t>(branch.nodes.size());
    }
    for (std::uint32_t k = 1; k <= upto; ++k) {
      const NodeData& node = branch.nodes[k - 1];
      NodeRef ref;
      ref.branchOrdinal = branch.globalOrdinal;
      ref.branchId = branch.id;
      ref.seq = node.seq;
      ref.positionId = node.positionId;
      ref.move = node.move;
      ref.eval = node.eval;
      path.push_back(std::move(ref));
    }
  }
  return path;
}

std::vector<NodeRef> TreeStore::ancestorPathByBranchId(
    const std::string& branchId, std::uint32_t seq) const {
  const StoredBranch* branch = findById(branchId);
  if (branch == nullptr) return {};
  return ancestorPath(static_cast<std::uint32_t>(branch - branches_.data()), seq);
}

CanonicalTree TreeStore::snapshot() const {
  CanonicalTree tree;
  tree.branches.reserve(branches_.size());
  for (std::uint32_t i = 0; i < branches_.size(); ++i) {
    const StoredBranch& branch = branches_[i];
    CanonicalBranch canonical;
    canonical.globalOrdinal = branch.globalOrdinal;
    canonical.id = branch.id;
    canonical.parentId = branch.parentIndex == UINT32_MAX
                             ? "ROOT"
                             : branches_[branch.parentIndex].id;
    canonical.rootOrdinal = branches_[branch.rootIndex].globalOrdinal;
    canonical.forkSeq = branch.forkSeq;
    canonical.branchEval = branch.branchEval;
    canonical.beginOffset = branch.beginOffset;
    canonical.endOffset = branch.endOffset;
    canonical.confirmOffset = branch.confirmOffset;
    canonical.nodes = branch.nodes;
    canonical.pathKeys.reserve(branch.nodes.size());
    for (const NodeData& node : branch.nodes) {
      std::vector<NodeRef> refs = ancestorPath(i, node.seq);
      std::vector<std::string> keys;
      keys.reserve(refs.size());
      for (NodeRef& ref : refs) {
        keys.push_back(nodeKey(ref.branchOrdinal, ref.seq));
      }
      canonical.pathKeys.push_back(std::move(keys));
      tree.nodeCount++;
    }
    tree.branches.push_back(std::move(canonical));
  }
  return tree;
}

std::string TreeStore::nodeKey(std::uint32_t branchOrdinal,
                                std::uint32_t seq) {
  return std::to_string(branchOrdinal) + "#" + std::to_string(seq);
}

namespace {

struct NodeSignature {
  const NodeData* node = nullptr;
  std::vector<std::string> pathKeys;
};

std::map<std::string, NodeSignature> indexTree(const CanonicalTree& tree,
                                                TreeDiff& diff,
                                                bool countDuplicates) {
  std::map<std::string, NodeSignature> index;
  for (const CanonicalBranch& branch : tree.branches) {
    for (std::size_t i = 0; i < branch.nodes.size(); ++i) {
      const NodeData& node = branch.nodes[i];
      std::string key = TreeStore::nodeKey(branch.globalOrdinal, node.seq);
      if (index.find(key) != index.end()) {
        if (countDuplicates) ++diff.duplicateNodes;
      }
      NodeSignature signature;
      signature.node = &node;
      if (i < branch.pathKeys.size()) {
        signature.pathKeys = branch.pathKeys[i];
      }
      index[key] = std::move(signature);
    }
  }
  return index;
}

void addDetail(TreeDiff& diff, const std::string& message) {
  if (diff.details.size() < 256) diff.details.push_back(message);
}

}  // namespace

TreeDiff diffCanonicalTrees(const CanonicalTree& expected,
                            const CanonicalTree& actual) {
  TreeDiff diff;

  if (expected.branches.size() != actual.branches.size()) {
    addDetail(diff, "branch count expected=" +
                        std::to_string(expected.branches.size()) +
                        " actual=" + std::to_string(actual.branches.size()));
  }

  // Branch-level fields, aligned by global ordinal (stream order).
  std::size_t branchCompare =
      std::min(expected.branches.size(), actual.branches.size());
  for (std::size_t i = 0; i < branchCompare; ++i) {
    const CanonicalBranch& e = expected.branches[i];
    const CanonicalBranch& a = actual.branches[i];
    auto check = [&](const char* field, const std::string& ev,
                     const std::string& av) {
      if (ev != av) {
        ++diff.fieldMismatches;
        addDetail(diff, "branch ord=" + std::to_string(e.globalOrdinal) +
                            " field " + field + " expected='" + ev +
                            "' actual='" + av + "'");
      }
    };
    check("id", e.id, a.id);
    check("parent", e.parentId, a.parentId);
    check("root", std::to_string(e.rootOrdinal),
          std::to_string(a.rootOrdinal));
    check("fork", std::to_string(e.forkSeq), std::to_string(a.forkSeq));
    check("eval", e.branchEval, a.branchEval);
    check("begin", std::to_string(e.beginOffset),
          std::to_string(a.beginOffset));
    check("end", std::to_string(e.endOffset), std::to_string(a.endOffset));
    check("confirm", std::to_string(e.confirmOffset),
          std::to_string(a.confirmOffset));
    if (e.nodes.size() != a.nodes.size()) {
      ++diff.fieldMismatches;
      addDetail(diff, "branch ord=" + std::to_string(e.globalOrdinal) +
                          " node count expected=" +
                          std::to_string(e.nodes.size()) +
                          " actual=" + std::to_string(a.nodes.size()));
    }
  }

  TreeDiff duplicateProbe = diff;
  auto expectedIndex = indexTree(expected, diff, false);
  auto actualIndex = indexTree(actual, duplicateProbe, true);
  diff.duplicateNodes = duplicateProbe.duplicateNodes;

  for (const auto& entry : expectedIndex) {
    const std::string& key = entry.first;
    const NodeSignature& expectedNode = entry.second;
    auto it = actualIndex.find(key);
    if (it == actualIndex.end()) {
      ++diff.missingNodes;
      addDetail(diff, "missing node key=" + key);
      continue;
    }
    const NodeSignature& actualNode = it->second;
    const NodeData& e = *expectedNode.node;
    const NodeData& a = *actualNode.node;
    if (e.positionId != a.positionId || e.move != a.move ||
        e.eval != a.eval || e.seq != a.seq) {
      ++diff.fieldMismatches;
      std::ostringstream message;
      message << "node " << key << " field mismatch expected(pid='"
              << e.positionId << "',move='" << e.move << "',eval='" << e.eval
              << "') actual(pid='" << a.positionId << "',move='" << a.move
              << "',eval='" << a.eval << "')";
      addDetail(diff, message.str());
    }
    if (expectedNode.pathKeys != actualNode.pathKeys) {
      ++diff.misattachedNodes;
      std::ostringstream message;
      message << "node " << key << " ancestor path differs: expected[";
      for (std::size_t i = 0; i < expectedNode.pathKeys.size(); ++i) {
        if (i) message << "->";
        message << expectedNode.pathKeys[i];
      }
      message << "] actual[";
      for (std::size_t i = 0; i < actualNode.pathKeys.size(); ++i) {
        if (i) message << "->";
        message << actualNode.pathKeys[i];
      }
      message << "]";
      addDetail(diff, message.str());
    }
  }

  for (const auto& entry : actualIndex) {
    if (expectedIndex.find(entry.first) == expectedIndex.end()) {
      ++diff.extraNodes;
      addDetail(diff, "extra node key=" + entry.first);
    }
  }

  return diff;
}

}  // namespace chessstream
