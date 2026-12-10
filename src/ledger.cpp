#include "chessstream/ledger.hpp"

#include <cstring>
#include <fstream>
#include <sstream>
#include <stdexcept>

#include "chessstream/protocol.hpp"

namespace chessstream {

namespace {

void writeU16(std::ofstream& out, std::uint16_t value) {
  char buffer[2];
  buffer[0] = static_cast<char>(value & 0xFF);
  buffer[1] = static_cast<char>((value >> 8) & 0xFF);
  out.write(buffer, 2);
}

void writeU32(std::ofstream& out, std::uint32_t value) {
  char buffer[4];
  for (int i = 0; i < 4; ++i) buffer[i] = static_cast<char>((value >> (8 * i)) & 0xFF);
  out.write(buffer, 4);
}

void writeU64(std::ofstream& out, std::uint64_t value) {
  char buffer[8];
  for (int i = 0; i < 8; ++i) buffer[i] = static_cast<char>((value >> (8 * i)) & 0xFF);
  out.write(buffer, 8);
}

const StoredBranch* resolveRootStored(const Receiver& receiver,
                                      const BranchOutcome& outcome) {
  const TreeStore& store = receiver.store();
  if (outcome.state == BranchState::Complete) {
    const StoredBranch* self = store.findById(outcome.id);
    if (self != nullptr && self->rootIndex != UINT32_MAX) {
      return &store.at(self->rootIndex);
    }
    return self;
  }
  std::string parentId = outcome.parentId;
  const StoredBranch* root = nullptr;
  std::uint32_t guard = 0;
  while (parentId != "ROOT" && !parentId.empty() && guard++ < 1024) {
    const StoredBranch* parent = store.findById(parentId);
    if (parent == nullptr) break;
    root = parent;
    if (parent->parentIndex == UINT32_MAX) break;
    parentId = store.at(parent->parentIndex).id;
  }
  return root;
}

std::string nodeJson(const NodeData& node) {
  std::ostringstream out;
  out << "{";
  out << "\"seq\":" << node.seq << ",";
  out << "\"position_id\":\"" << jsonEscape(node.positionId) << "\",";
  out << "\"move\":\"" << jsonEscape(node.move) << "\",";
  out << "\"eval\":\"" << jsonEscape(node.eval) << "\",";
  out << "\"byte_begin\":" << node.lineBegin << ",";
  out << "\"byte_end\":" << node.lineEnd;
  out << "}";
  return out.str();
}

}  // namespace

std::string resolveRootId(const Receiver& receiver,
                            const BranchOutcome& outcome) {
  const StoredBranch* root = resolveRootStored(receiver, outcome);
  if (root != nullptr) return root->id;
  if (outcome.parentId == "ROOT") return outcome.id;
  return "";
}

std::string renderLedgerLine(const BranchOutcome& outcome,
                             const std::string& rootId) {
  std::ostringstream out;
  out << "{\"branch\":\"" << jsonEscape(outcome.id) << "\","
      << "\"state\":\"" << toString(outcome.state) << "\","
      << "\"root\":\"" << jsonEscape(rootId) << "\"}\n";
  return out.str();
}

LedgerWriteResult writeDeliveryLedger(const Receiver& receiver,
                                        const std::string& path) {
  std::ofstream out(path, std::ios::binary | std::ios::trunc);
  if (!out) throw std::runtime_error("cannot open ledger for write: " + path);
  LedgerWriteResult result;
  for (const BranchOutcome& outcome : receiver.outcomes()) {
    std::string line =
        renderLedgerLine(outcome, resolveRootId(receiver, outcome));
    out << line;
    ++result.records;
    result.bytes += line.size();
  }
  out.close();
  if (!out) throw std::runtime_error("failed writing ledger: " + path);
  return result;
}

LedgerWriteResult writeBinaryLedger(const Receiver& receiver,
                                      const std::string& path) {
  std::ofstream out(path, std::ios::binary | std::ios::trunc);
  if (!out) throw std::runtime_error("cannot open binary ledger: " + path);
  out.write("CSLD", 4);
  writeU16(out, kProtocolVersion);
  writeU16(out, 40);  // record size
  writeU32(out, static_cast<std::uint32_t>(receiver.outcomes().size()));
  LedgerWriteResult result;
  for (const BranchOutcome& outcome : receiver.outcomes()) {
    const TreeStore& store = receiver.store();
    std::uint32_t parentOrdinal = UINT32_MAX;
    std::uint32_t rootOrdinal = UINT32_MAX;
    if (outcome.state == BranchState::Complete) {
      const StoredBranch* self = store.findById(outcome.id);
      if (self != nullptr) {
        parentOrdinal = self->parentIndex == UINT32_MAX
                            ? UINT32_MAX
                            : store.at(self->parentIndex).globalOrdinal;
        rootOrdinal = store.at(self->rootIndex).globalOrdinal;
      }
    } else {
      const StoredBranch* root = resolveRootStored(receiver, outcome);
      if (root != nullptr) rootOrdinal = root->globalOrdinal;
      if (outcome.parentId != "ROOT") {
        const StoredBranch* parent = store.findById(outcome.parentId);
        if (parent != nullptr) parentOrdinal = parent->globalOrdinal;
      } else {
        parentOrdinal = UINT32_MAX;
      }
    }
    writeU32(out, outcome.ordinal);
    writeU32(out, parentOrdinal);
    writeU32(out, rootOrdinal);
    writeU16(out, static_cast<std::uint16_t>(outcome.nodeCount));
    out.put(static_cast<char>(static_cast<std::uint8_t>(outcome.state)));
    out.put(static_cast<char>(static_cast<std::uint8_t>(outcome.reason)));
    writeU64(out, outcome.beginOffset);
    writeU64(out, outcome.endOffset);
    writeU64(out, outcome.confirmOffset);
    ++result.records;
    result.bytes += 40;
  }
  result.bytes += 16;
  out.close();
  if (!out) throw std::runtime_error("failed writing binary ledger: " + path);
  return result;
}

std::string renderOutcomeAuditJson(const BranchOutcome& o) {
  std::ostringstream out;
  out << "{";
  out << "\"ordinal\":" << o.ordinal << ",";
  out << "\"branch\":\"" << jsonEscape(o.id) << "\",";
  out << "\"parent\":\"" << jsonEscape(o.parentId) << "\",";
  out << "\"fork_seq\":" << o.forkSeq << ",";
  out << "\"branch_eval\":\"" << jsonEscape(o.branchEval) << "\",";
  out << "\"state\":\"" << toString(o.state) << "\",";
  out << "\"reason\":\"" << toString(o.reason) << "\",";
  out << "\"category\":\"" << reasonCategory(o.reason) << "\",";
  out << "\"detail\":\"" << jsonEscape(o.detail) << "\",";
  out << "\"node_count\":" << o.nodeCount << ",";
  out << "\"expected_node_count\":" << o.expectedNodeCount << ",";
  out << "\"crc_expected\":" << o.crcExpected << ",";
  out << "\"crc_actual\":" << o.crcActual << ",";
  out << "\"begin_offset\":" << o.beginOffset << ",";
  out << "\"end_offset\":" << o.endOffset << ",";
  out << "\"confirm_offset\":" << o.confirmOffset << ",";
  if (o.hasFaultRange) {
    out << "\"fault_range\":{\"begin\":" << o.faultBegin
        << ",\"end\":" << o.faultEnd << "},";
  } else {
    out << "\"fault_range\":null,";
  }
  if (o.hasLastDelivered) {
    out << "\"last_delivered_node\":" << nodeJson(o.lastDelivered) << ",";
  } else {
    out << "\"last_delivered_node\":null,";
  }
  out << "\"delivered_nodes\":[";
  for (std::size_t i = 0; i < o.nodes.size(); ++i) {
    if (i) out << ",";
    out << nodeJson(o.nodes[i]);
  }
  out << "]}";
  return out.str();
}

LedgerWriteResult writeBranchAudit(const Receiver& receiver,
                                    const std::string& path) {
  std::ofstream out(path, std::ios::binary | std::ios::trunc);
  if (!out) throw std::runtime_error("cannot open audit log: " + path);
  LedgerWriteResult result;
  for (const BranchOutcome& outcome : receiver.outcomes()) {
    std::string line = renderOutcomeAuditJson(outcome) + "\n";
    out << line;
    ++result.records;
    result.bytes += line.size();
  }
  out.close();
  if (!out) throw std::runtime_error("failed writing audit log: " + path);
  return result;
}

std::string renderIncidentJson(const IncidentRecord& incident) {
  std::ostringstream out;
  out << "{";
  out << "\"serial\":" << incident.serial << ",";
  out << "\"branch_ordinal\":" << incident.branchOrdinal << ",";
  out << "\"branch\":\"" << jsonEscape(incident.branchId) << "\",";
  out << "\"reason\":\"" << toString(incident.reason) << "\",";
  out << "\"category\":\"" << incident.category << "\",";
  out << "\"detail\":\"" << jsonEscape(incident.detail) << "\",";
  out << "\"begin\":" << incident.begin << ",";
  out << "\"end\":" << incident.end << ",";
  out << "\"raw_preview\":\"" << jsonEscape(incident.rawPreview) << "\",";
  if (incident.hasLastDelivered) {
    out << "\"last_delivered_node\":" << nodeJson(incident.lastDelivered) << "}";
  } else {
    out << "\"last_delivered_node\":null}";
  }
  return out.str();
}

LedgerWriteResult writeIncidentLog(const Receiver& receiver,
                                    const std::string& path) {
  std::ofstream out(path, std::ios::binary | std::ios::trunc);
  if (!out) throw std::runtime_error("cannot open incident log: " + path);
  LedgerWriteResult result;
  for (const IncidentRecord& incident : receiver.incidents()) {
    std::string line = renderIncidentJson(incident) + "\n";
    out << line;
    ++result.records;
    result.bytes += line.size();
  }
  out.close();
  if (!out) throw std::runtime_error("failed writing incident log: " + path);
  return result;
}

}  // namespace chessstream
