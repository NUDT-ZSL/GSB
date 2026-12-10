#include <cstdint>
#include <fstream>
#include <iostream>
#include <sstream>
#include <stdexcept>
#include <string>

#include "chessstream/ledger.hpp"
#include "chessstream/protocol.hpp"
#include "chessstream/runner.hpp"

using namespace chessstream;

namespace {

std::string readFile(const std::string& path) {
  std::ifstream file(path, std::ios::binary);
  if (!file) throw std::runtime_error("cannot open input: " + path);
  std::ostringstream buffer;
  buffer << file.rdbuf();
  return buffer.str();
}

std::string getOption(int argc, char** argv, const std::string& name,
                      const std::string& fallback = "") {
  for (int i = 1; i < argc; ++i) {
    if (name == argv[i] && i + 1 < argc) return argv[i + 1];
  }
  return fallback;
}

void printSummary(const ScenarioResult& result) {
  const Receiver& receiver = result.receiver;
  const ReceiverStats& stats = receiver.stats();
  std::cout << "bytes=" << stats.totalBytes
            << " lines=" << stats.physicalLines
            << " branch_starts=" << stats.branchStarts
            << " complete=" << stats.completeBranches
            << " rejected=" << stats.rejectedBranches
            << " pending=" << stats.pendingBranches
            << " nodes=" << stats.totalNodes
            << " orphan_frames=" << stats.orphanFrames << '\n';
  std::cout << "throughput=" << result.metrics.throughputMiBps
            << " MiB/s p95_wait="
            << result.metrics.percentileCompleteWaitMs(0.95) << " ms\n";
}

int runCommand(int argc, char** argv) {
  std::string input = getOption(argc, argv, "--input");
  if (input.empty()) throw std::runtime_error("run requires --input FILE");
  std::string modeName = getOption(argc, argv, "--mode", "whole");
  FeedMode mode;
  if (!parseFeedMode(modeName, mode))
    throw std::runtime_error("unknown --mode: " + modeName);

  std::string bytes = readFile(input);
  ScenarioResult result = runScenario(bytes, mode);
  printSummary(result);

  std::string ledger = getOption(argc, argv, "--ledger");
  if (!ledger.empty()) {
    LedgerWriteResult written = writeDeliveryLedger(result.receiver, ledger);
    std::cout << "ledger: " << written.records << " rows, " << written.bytes
              << " bytes -> " << ledger << '\n';
  }
  std::string binaryLedger = getOption(argc, argv, "--binary-ledger");
  if (!binaryLedger.empty()) {
    LedgerWriteResult written =
        writeBinaryLedger(result.receiver, binaryLedger);
    std::cout << "binary ledger: " << written.records << " rows, "
              << written.bytes << " bytes -> " << binaryLedger << '\n';
  }
  std::string audit = getOption(argc, argv, "--audit");
  if (!audit.empty()) {
    LedgerWriteResult written = writeBranchAudit(result.receiver, audit);
    std::cout << "audit: " << written.records << " records -> " << audit
              << '\n';
  }
  std::string incidents = getOption(argc, argv, "--incidents");
  if (!incidents.empty()) {
    LedgerWriteResult written = writeIncidentLog(result.receiver, incidents);
    std::cout << "incidents: " << written.records << " records -> "
              << incidents << '\n';
  }
  return 0;
}

int queryCommand(int argc, char** argv) {
  std::string input = getOption(argc, argv, "--input");
  std::string branch = getOption(argc, argv, "--branch");
  std::string seqText = getOption(argc, argv, "--seq", "1");
  if (input.empty() || branch.empty())
    throw std::runtime_error("query requires --input FILE --branch ID --seq N");
  std::uint32_t seq = static_cast<std::uint32_t>(std::stoul(seqText));
  ScenarioResult result = runScenario(readFile(input), FeedMode::Whole);
  std::vector<NodeRef> path = result.receiver.ancestorPath(branch, seq);
  if (path.empty()) {
    std::cout << "null\n";
    return 2;
  }
  std::cout << "[";
  for (std::size_t i = 0; i < path.size(); ++i) {
    const NodeRef& node = path[i];
    if (i) std::cout << ",";
    std::cout << "{\"branch\":\"" << jsonEscape(node.branchId)
              << "\",\"seq\":" << node.seq << ",\"position_id\":\""
              << jsonEscape(node.positionId) << "\",\"move\":\""
              << jsonEscape(node.move) << "\",\"eval\":\""
              << jsonEscape(node.eval) << "\"}";
  }
  std::cout << "]\n";
  return 0;
}

}  // namespace

int main(int argc, char** argv) {
  try {
    if (argc < 2) {
      std::cout << "usage:\n"
                   "  chess_cli run --input FILE [--mode MODE] [--ledger P] "
                   "[--audit P] [--incidents P] [--binary-ledger P]\n"
                   "  chess_cli query --input FILE --branch ID --seq N\n";
      return 1;
    }
    std::string command = argv[1];
    if (command == "run") return runCommand(argc, argv);
    if (command == "query") return queryCommand(argc, argv);
    throw std::runtime_error("unknown command: " + command);
  } catch (const std::exception& error) {
    std::cerr << "chess_cli failed: " << error.what() << '\n';
    return 1;
  }
}
