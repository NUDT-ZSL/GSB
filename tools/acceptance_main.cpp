#include <algorithm>
#include <chrono>
#include <cstdint>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>

#include <sys/wait.h>
#include <unistd.h>

#include "chessstream/generator.hpp"
#include "chessstream/protocol.hpp"
#include "chessstream/ledger.hpp"
#include "chessstream/runner.hpp"

using namespace chessstream;
namespace fs = std::filesystem;

namespace {

constexpr std::size_t kMiB = 1024ULL * 1024ULL;

void writeText(const fs::path& path, const std::string& content) {
  std::ofstream out(path, std::ios::binary | std::ios::trunc);
  if (!out) throw std::runtime_error("cannot write " + path.string());
  out << content;
  if (!out) throw std::runtime_error("write failed " + path.string());
}

std::string quoted(const std::string& value) {
  return "\"" + jsonEscape(value) + "\"";
}

void stageRss(const char* stage) {
  long currentKiB = 0;
  std::ifstream status("/proc/self/status");
  std::string line;
  while (std::getline(status, line)) {
    if (line.rfind("VmRSS:", 0) == 0) {
      currentKiB = std::stol(line.substr(6));
      break;
    }
  }
  std::cerr << "[rss] " << stage << " current=" << currentKiB / 1024
            << "MiB peak=" << peakRssMiB() << "MiB\n";
}

struct ChildBenchResult {
  std::string mode;
  int rc = -1;
  double throughput = 0.0;
  double waitP95 = 0.0;
  double workP95 = 0.0;
  double maxWait = 0.0;
  long rssMiB = 0;
  std::size_t chunks = 0;
};

double extractJsonNumber(const std::string& json, const std::string& key) {
  const std::string needle = "\"" + key + "\"";
  std::size_t pos = json.find(needle);
  if (pos == std::string::npos) return 0.0;
  pos = json.find(':', pos + needle.size());
  if (pos == std::string::npos) return 0.0;
  return std::strtod(json.c_str() + pos + 1, nullptr);
}

fs::path benchBinaryPath() {
  if (const char* env = std::getenv("CHESSSTREAM_BENCH"); env && *env) {
    return fs::path(env);
  }
  char buffer[4096];
  ssize_t length = ::readlink("/proc/self/exe", buffer, sizeof(buffer) - 1);
  if (length > 0) {
    buffer[length] = '\0';
    fs::path candidate = fs::path(buffer).parent_path() / "chess_bench";
    if (fs::exists(candidate)) return candidate;
  }
#ifdef CHESSSTREAM_SOURCE_DIR
  fs::path fallback =
      fs::path(CHESSSTREAM_SOURCE_DIR) / "build" / "chess_bench";
  if (fs::exists(fallback)) return fallback;
#endif
  return "chess_bench";
}

ChildBenchResult runChildBench(const fs::path& bench,
                               const fs::path& corpus,
                               const std::string& mode,
                               const fs::path& outputJson) {
  ChildBenchResult result;
  result.mode = mode;
  std::string command = "\"" + bench.string() + "\" --corpus \"" +
                        corpus.string() + "\" --mode " + mode + " --out \"" +
                        outputJson.string() + "\"";
  int status = std::system(command.c_str());
  result.rc = WIFEXITED(status) ? WEXITSTATUS(status) : -1;
  std::ifstream input(outputJson, std::ios::binary);
  std::ostringstream buffer;
  buffer << input.rdbuf();
  const std::string json = buffer.str();
  result.throughput = extractJsonNumber(json, "throughput_mibps");
  result.waitP95 =
      extractJsonNumber(json, "confirm_wait_p95_ms_complete");
  result.workP95 =
      extractJsonNumber(json, "confirm_work_p95_ms_complete");
  result.maxWait =
      extractJsonNumber(json, "confirm_wait_max_ms_complete");
  result.rssMiB = static_cast<long>(extractJsonNumber(json, "peak_rss_mib"));
  result.chunks =
      static_cast<std::size_t>(extractJsonNumber(json, "chunks"));
  return result;
}

struct ChildGate {
  std::string mode;
  double minThroughput = 0.0;
  double waitLimit = 0.0;   // 0 => 不门控
  double workLimit = 0.0;
  long rssLimit = 384;
};

struct ModeCheck {
  std::string name;
  bool requiredFive = false;
  bool equivalent = false;
  bool outcomesEqual = false;
  bool checkpointsOk = true;
  std::uint64_t missing = 0, misattached = 0, duplicate = 0,
                fieldMismatch = 0, extra = 0;
  std::size_t checkpoints = 0, checkpointViolations = 0;
  std::size_t chunks = 0;
  double processMs = 0.0;
  double throughput = 0.0;
  double p95Wait = 0.0, p95Work = 0.0;
  double maxWait = 0.0, maxWork = 0.0;
  bool perfPass = true;
  std::string perfNote = "no perf gate";
};

struct Gate {
  double minThroughput = 0.0;
  double p95WaitLimit = 0.0;  // 0 => no gate
  double p95WorkLimit = 0.0;
  std::size_t checkpoints = 0;
};

const BranchOutcome* findOutcome(const std::vector<BranchOutcome>& outcomes,
                                 std::uint32_t ordinal) {
  for (const BranchOutcome& outcome : outcomes) {
    if (outcome.ordinal == ordinal) return &outcome;
  }
  return nullptr;
}

}  // namespace

int main(int argc, char** argv) {
  try {
    std::string artifactDir =
#ifdef CHESSSTREAM_SOURCE_DIR
        std::string(CHESSSTREAM_SOURCE_DIR) + "/artifacts/runs";
#else
        "artifacts/runs";
#endif
    std::string corpusDir;
    for (int i = 1; i < argc; ++i) {
      std::string arg = argv[i];
      if (arg == "--artifact-dir" && i + 1 < argc) artifactDir = argv[++i];
      else if (arg == "--corpus-dir" && i + 1 < argc) corpusDir = argv[++i];
    }
    fs::path runDir(artifactDir);
    if (corpusDir.empty()) corpusDir = (runDir / ".." / "corpus").string();
    fs::path corpDir(corpusDir);
    fs::create_directories(runDir);
    fs::create_directories(corpDir);

    bool allPass = true;
    std::vector<std::string> failures;
    auto check = [&](bool condition, const std::string& label,
                     const std::string& detail = "") {
      if (!condition) {
        allPass = false;
        failures.push_back(label + (detail.empty() ? "" : ": " + detail));
        std::cerr << "FAIL " << label << (detail.empty() ? "" : " :: " + detail)
                  << '\n';
      } else {
        std::cout << "ok   " << label << '\n';
      }
    };

    std::cout << "== generating corpora ==\n";
    GenConfig scaleConfig;
    Corpus scale = generateScaleCorpus(scaleConfig);
    Corpus fault = generateFaultCorpus(scaleConfig);
    Corpus single = generateSingleBranchCorpus();
    Corpus samePosition = generateSamePositionIdCorpus();
    std::string emptyBytes = generateEmptyStream();
    std::string malformedBytes = generateBlockMalformedStream();
    std::string miniBytes = generateMiniStream();

    writeText(corpDir / "chess_scale.bin", scale.bytes);
    writeText(corpDir / "chess_fault.bin", fault.bytes);
    writeText(corpDir / "edge_single.bin", single.bytes);
    writeText(corpDir / "edge_same_position.bin", samePosition.bytes);
    writeText(corpDir / "edge_empty.bin", emptyBytes);
    writeText(corpDir / "edge_block_malformed.bin", malformedBytes);
    writeText(corpDir / "mini.bin", miniBytes);
    stageRss("corpora-generated");

    const std::size_t scaleBytes = scale.bytes.size();
    const std::uint32_t scaleBranches =
        static_cast<std::uint32_t>(scale.branches.size());
    std::uint64_t scaleNodes = 0;
    bool nodeRangeOk = true;
    for (const PlannedBranch& branch : scale.branches) {
      scaleNodes += branch.nodes.size();
      if (branch.nodes.size() < scaleConfig.minNodes ||
          branch.nodes.size() > scaleConfig.maxNodes)
        nodeRangeOk = false;
    }
    check(scaleBytes >= 24 * kMiB && scaleBytes <= 32 * kMiB,
          "r1 corpus size 24-32 MiB",
          std::to_string(scaleBytes / kMiB) + " MiB");
    check(scaleBranches >= 2000 && scaleBranches <= 3000,
          "r1 branch count 2000-3000", std::to_string(scaleBranches));
    check(nodeRangeOk, "r1 nodes per branch 20-40",
          "total nodes=" + std::to_string(scaleNodes));
    // The plan strings are no longer needed; the byte stream is the input for
    // every scenario and the ledger comes from the receiver.
    scale.branches.clear();
    scale.branches.shrink_to_fit();

    std::cout << "== whole-stream control ==\n";
    RunOptions wholeOptions;
    wholeOptions.seed = 1;
    ScenarioResult whole = runScenario(scale.bytes, FeedMode::Whole,
                                        wholeOptions);
    CanonicalTree oracle = whole.receiver.store().snapshot();
    check(whole.receiver.stats().pendingBranches == 0,
          "r2 clean corpus has zero pending branches");
    bool offsetsMonotonic = true;
    std::size_t previousConfirm = 0;
    for (const BranchOutcome& outcome : whole.receiver.outcomes()) {
      if (outcome.state == BranchState::Complete) {
        if (outcome.confirmOffset <= previousConfirm) offsetsMonotonic = false;
        previousConfirm = outcome.confirmOffset;
      }
    }
    check(offsetsMonotonic, "r2 first-query offsets strictly monotonic");

    std::cout << "== chunk shape equivalence (full scale) ==\n";
    stageRss("whole-oracle");
    const std::vector<std::pair<FeedMode, Gate>> modeSpecs = {
        {FeedMode::ByteAtATime, Gate{0, 0, 0, 20}},
        {FeedMode::MarkerSplit, Gate{0, 0, 0, 20}},
        {FeedMode::Utf8Split, Gate{0, 0, 0, 20}},
        {FeedMode::Boundary, Gate{0, 0, 0, 20}},
        {FeedMode::Burst, Gate{5.0, 200.0, 200.0, 16}},
        {FeedMode::SmallBlocks, Gate{8.0, 120.0, 120.0, 12}},
        {FeedMode::Batch64, Gate{8.0, 120.0, 120.0, 12}},
        {FeedMode::Mixed, Gate{0, 0, 0, 8}},
        {FeedMode::EscapeSplit, Gate{0, 0, 0, 8}},
    };
    std::vector<ModeCheck> modeChecks;
    std::uint64_t totalMissing = 0, totalMisattached = 0,
                   totalDuplicate = 0;

    for (std::size_t mi = 0; mi < modeSpecs.size(); ++mi) {
      FeedMode mode = modeSpecs[mi].first;
      const Gate& gate = modeSpecs[mi].second;
      ModeCheck mc;
      mc.name = toString(mode);
      mc.requiredFive = mode == FeedMode::ByteAtATime ||
                        mode == FeedMode::MarkerSplit ||
                        mode == FeedMode::Utf8Split ||
                        mode == FeedMode::Boundary ||
                        mode == FeedMode::Burst;

      CheckpointReport cp;
      RunOptions options;
      options.seed = 1000ULL + mi * 7919ULL;
      options.checkpointOracle = &oracle;
      options.checkpointCount = gate.checkpoints;
      options.checkpointReport = &cp;

      ScenarioResult result = runScenario(scale.bytes, mode, options);
      CanonicalTree actual = result.receiver.store().snapshot();
      TreeDiff treeDiff = diffCanonicalTrees(oracle, actual);
      OutcomeDiff outcomeDiff =
          compareOutcomes(whole.receiver.outcomes(),
                          result.receiver.outcomes());

      mc.equivalent = treeDiff.identical();
      mc.outcomesEqual = outcomeDiff.identical();
      mc.checkpointsOk = cp.ok();
      mc.missing = treeDiff.missingNodes;
      mc.misattached = treeDiff.misattachedNodes;
      mc.duplicate = treeDiff.duplicateNodes;
      mc.fieldMismatch = treeDiff.fieldMismatches;
      mc.extra = treeDiff.extraNodes;
      mc.checkpoints = cp.checkpoints;
      mc.checkpointViolations = cp.violations;
      mc.chunks = result.metrics.chunks;
      mc.processMs = result.metrics.processMs;
      mc.throughput = result.metrics.throughputMiBps;
      mc.p95Wait = result.metrics.percentileCompleteWaitMs(0.95);
      mc.p95Work = result.metrics.percentileCompleteWorkMs(0.95);
      mc.maxWait = result.metrics.maxCompleteWaitMs();
      mc.maxWork = result.metrics.maxCompleteWorkMs();

      totalMissing += mc.missing;
      totalMisattached += mc.misattached;
      totalDuplicate += mc.duplicate;

      if (gate.minThroughput > 0.0) {
        bool tputOk = mc.throughput >= gate.minThroughput;
        bool waitOk = gate.p95WaitLimit <= 0.0 || mc.p95Wait <= gate.p95WaitLimit;
        bool workOk = gate.p95WorkLimit <= 0.0 || mc.p95Work <= gate.p95WorkLimit;
        mc.perfPass = tputOk && waitOk && workOk;
        mc.perfNote = "throughput=" + std::to_string(mc.throughput) +
                      " (limit " + std::to_string(gate.minThroughput) +
                      ") p95_wait=" + std::to_string(mc.p95Wait) +
                      "ms (limit " + std::to_string(gate.p95WaitLimit) +
                      ") p95_work=" + std::to_string(mc.p95Work) +
                      "ms (limit " + std::to_string(gate.p95WorkLimit) + ")";
        // In-process timings are diagnostic; authoritative perf/RSS gates run
        // in fresh chess_bench child processes below (isolated RSS, no harness
        // retention or cross-scenario allocator pressure).
      }

      check(mc.equivalent && mc.outcomesEqual,
            "r1 equivalence " + mc.name,
            "missing=" + std::to_string(mc.missing) +
                " misattached=" + std::to_string(mc.misattached) +
                " duplicate=" + std::to_string(mc.duplicate) +
                " field=" + std::to_string(mc.fieldMismatch) +
                (treeDiff.details.empty() ? "" : " first=" + treeDiff.details.front()) +
                (outcomeDiff.details.empty() ? "" : " outcome=" + outcomeDiff.details.front()));
      check(mc.checkpointsOk, "r1 prefix checkpoints " + mc.name,
            "checkpoints=" + std::to_string(cp.checkpoints) +
                " violations=" + std::to_string(cp.violations) +
                (cp.details.empty() ? "" : " " + cp.details.front()));
      modeChecks.push_back(std::move(mc));
      stageRss(("mode-" + std::string(toString(mode))).c_str());
    }

    // In-process whole-batch numbers are reported; the gated headline metrics
    // come from the isolated child-bench runs below.
    const double wholeTput = whole.metrics.throughputMiBps;
    const double wholeWorkP95 = whole.metrics.percentileCompleteWorkMs(0.95);

    const long acceptanceRssMiB = peakRssMiB();
    stageRss("mode-loop-done");

    std::cout << "== fault isolation corpus ==\n";
    ScenarioResult faultWhole = runScenario(fault.bytes, FeedMode::Whole);
    stageRss("fault-whole");
    std::size_t plannedCleanNodes = 0;
    std::size_t plannedCleanBranches = 0;
    std::size_t faultBranchCount = 0;
    std::size_t pendingCount = 0;
    bool planExpectationsOk = true;
    std::string planFailure;
    for (const PlannedBranch& planned : fault.branches) {
      const BranchOutcome* outcome =
          findOutcome(faultWhole.receiver.outcomes(), planned.ordinal);
      if (outcome == nullptr) {
        planExpectationsOk = false;
        planFailure = "missing outcome ordinal " + std::to_string(planned.ordinal);
        break;
      }
      if (planned.pending) {
        ++pendingCount;
        if (outcome->state != BranchState::Pending ||
            outcome->reason != RejectReason::TruncatedMissingEnd ||
            outcome->endOffset != fault.bytes.size() ||
            !outcome->hasLastDelivered ||
            outcome->lastDelivered.seq != planned.nodes.size()) {
          planExpectationsOk = false;
          planFailure = "pending branch ord=" + std::to_string(planned.ordinal) +
                        " not uniquely pending";
        }
      } else if (planned.fault != FaultKind::None) {
        ++faultBranchCount;
        if (outcome->state != BranchState::Rejected ||
            outcome->reason != planned.expectedReason) {
          planExpectationsOk = false;
          planFailure = "fault ord=" + std::to_string(planned.ordinal) +
                         " expected reason " + toString(planned.expectedReason) +
                         " got " + toString(outcome->reason);
        }
        if (outcome->faultBegin != planned.faultBegin ||
            outcome->faultEnd != planned.faultEnd) {
          planExpectationsOk = false;
          planFailure = "fault ord=" + std::to_string(planned.ordinal) +
                         " interval expected [" +
                         std::to_string(planned.faultBegin) + "," +
                         std::to_string(planned.faultEnd) + ") got [" +
                         std::to_string(outcome->faultBegin) + "," +
                         std::to_string(outcome->faultEnd) + ")";
        }
        if ((planned.fault == FaultKind::BadEscape ||
             planned.fault == FaultKind::BadUtf8 ||
             planned.fault == FaultKind::BadEval ||
             planned.fault == FaultKind::BadFieldCount ||
             planned.fault == FaultKind::BadSeq ||
             planned.fault == FaultKind::BadNodeCrc ||
             planned.fault == FaultKind::UnknownFrame) &&
            planned.faultNodeIndex >= 1) {
          if (!outcome->hasLastDelivered ||
              outcome->lastDelivered.seq != planned.faultNodeIndex) {
            planExpectationsOk = false;
            planFailure = "fault ord=" + std::to_string(planned.ordinal) +
                           " last delivered seq expected " +
                           std::to_string(planned.faultNodeIndex) + " got " +
                           (outcome->hasLastDelivered
                                ? std::to_string(outcome->lastDelivered.seq)
                                : "none");
          }
        }
      } else {
        ++plannedCleanBranches;
        plannedCleanNodes += planned.nodes.size();
        if (outcome->state != BranchState::Complete ||
            outcome->nodeCount != planned.nodes.size()) {
          planExpectationsOk = false;
          planFailure = "clean ord=" + std::to_string(planned.ordinal) +
                         " not complete/count mismatch state=" +
                         std::string(toString(outcome->state));
        }
      }
    }
    check(planExpectationsOk, "r3 fault plan states/reasons/intervals/last-node",
          planFailure);
    check(faultWhole.receiver.store().nodeCount() == plannedCleanNodes,
          "r3 adjacent/clean nodes lost = 0",
          "store=" + std::to_string(faultWhole.receiver.store().nodeCount()) +
              " expected=" + std::to_string(plannedCleanNodes));
    check(faultBranchCount >= 20 && pendingCount == 1,
          "r3 injected faults and unique tail pending",
          "faults=" + std::to_string(faultBranchCount) +
              " pending=" + std::to_string(pendingCount));

    bool neighborsOk = true;
    std::string neighborDetail;
    for (const PlannedBranch& planned : fault.branches) {
      if (planned.fault == FaultKind::None && !planned.pending) continue;
      for (int delta : {-1, 1}) {
        std::int64_t neighborOrd =
            static_cast<std::int64_t>(planned.ordinal) + delta;
        if (neighborOrd < 0 ||
            static_cast<std::size_t>(neighborOrd) >= fault.branches.size())
          continue;
        const PlannedBranch& neighborPlan =
            fault.branches[static_cast<std::size_t>(neighborOrd)];
        if (neighborPlan.fault != FaultKind::None || neighborPlan.pending)
          continue;
        const BranchOutcome* neighbor = findOutcome(
            faultWhole.receiver.outcomes(), neighborPlan.ordinal);
        if (neighbor == nullptr ||
            neighbor->state != BranchState::Complete ||
            neighbor->nodeCount != neighborPlan.nodes.size()) {
          neighborsOk = false;
          neighborDetail = "neighbor ord=" + std::to_string(neighborPlan.ordinal);
        }
      }
    }
    check(neighborsOk, "r3 immediate neighbors unaffected", neighborDetail);

    // Fault corpus must stay equivalent under chunking too.
    bool faultChunkEq = true;
    std::string faultChunkDetail;
    for (FeedMode mode : {FeedMode::ByteAtATime, FeedMode::Boundary,
                           FeedMode::Burst}) {
      ScenarioResult chunked = runScenario(fault.bytes, mode,
                                            RunOptions{777 + static_cast<unsigned>(mode)});
      OutcomeDiff diff = compareOutcomes(faultWhole.receiver.outcomes(),
                                         chunked.receiver.outcomes());
      if (!diff.identical()) {
        faultChunkEq = false;
        faultChunkDetail = std::string(toString(mode)) + ": " +
                           (diff.details.empty() ? "count" : diff.details.front());
      }
    }
    check(faultChunkEq, "r3 fault isolation stable across chunk shapes",
          faultChunkDetail);

    std::cout << "== ledger & audit account ==\n";
    LedgerWriteResult cleanLedger =
        writeDeliveryLedger(whole.receiver, runDir / "delivery_ledger_clean.jsonl");
    LedgerWriteResult faultLedger = writeDeliveryLedger(
        faultWhole.receiver, runDir / "delivery_ledger_fault.jsonl");
    LedgerWriteResult cleanBin =
        writeBinaryLedger(whole.receiver, runDir / "binary_ledger_clean.bin");
    LedgerWriteResult faultBin =
        writeBinaryLedger(faultWhole.receiver, runDir / "binary_ledger_fault.bin");
    writeBranchAudit(whole.receiver, runDir / "branch_audit_clean.jsonl");
    writeBranchAudit(faultWhole.receiver, runDir / "branch_audit_fault.jsonl");
    LedgerWriteResult incidents =
        writeIncidentLog(faultWhole.receiver, runDir / "incidents_fault.jsonl");

    check(cleanLedger.records == static_cast<std::size_t>(scaleBranches) &&
              cleanLedger.bytes <= kLedgerByteLimit,
          "r8 clean ledger one row/branch and <=256 KiB",
          "records=" + std::to_string(cleanLedger.records) +
              " expected=" + std::to_string(scaleBranches) +
              " bytes=" + std::to_string(cleanLedger.bytes));
    check(faultLedger.records == fault.branches.size() &&
              faultLedger.bytes <= kLedgerByteLimit,
          "r8 fault ledger one row/branch and <=256 KiB",
          "records=" + std::to_string(faultLedger.records) + " bytes=" +
              std::to_string(faultLedger.bytes));
    check(faultBin.bytes <= kLedgerByteLimit &&
              faultBin.records == fault.branches.size(),
          "r8 binary ledger bounded",
          "bytes=" + std::to_string(faultBin.bytes));

    bool auditComplete = true;
    std::string auditDetail;
    for (const BranchOutcome& outcome : faultWhole.receiver.outcomes()) {
      if (outcome.state == BranchState::Rejected) {
        if (outcome.reason == RejectReason::None ||
            std::string(reasonCategory(outcome.reason)).empty() ||
            !outcome.hasFaultRange || outcome.faultEnd <= outcome.faultBegin) {
          auditComplete = false;
          auditDetail = "rejected ord=" + std::to_string(outcome.ordinal);
        }
      }
      if (outcome.state == BranchState::Pending && !outcome.hasLastDelivered) {
        auditComplete = false;
        auditDetail = "pending ord=" + std::to_string(outcome.ordinal) +
                       " lacks last delivered node";
      }
    }
    check(auditComplete, "r7 rejected/pending audit records complete",
          auditDetail + " incidents=" + std::to_string(incidents.records));

    std::cout << "== boundary inputs ==\n";
    ScenarioResult emptyRun = runScenario(emptyBytes, FeedMode::Whole);
    check(emptyRun.receiver.outcomes().empty() &&
              emptyRun.receiver.store().branchCount() == 0 &&
              emptyRun.receiver.stats().totalBytes == 0,
          "r5 empty input -> empty tree, deterministic");

    ScenarioResult singleRun = runScenario(single.bytes, FeedMode::Whole);
    ScenarioResult singleByte = runScenario(single.bytes, FeedMode::ByteAtATime);
    CanonicalTree singleOracle = singleRun.receiver.store().snapshot();
    TreeDiff singleDiff =
        diffCanonicalTrees(singleOracle, singleByte.receiver.store().snapshot());
    check(singleRun.receiver.outcomes().size() == 1 &&
              singleRun.receiver.store().nodeCount() == 25 &&
              singleRun.receiver.outcomes().front().state ==
                  BranchState::Complete &&
              singleDiff.identical(),
          "r5 single branch -> 1 complete branch, byte-equivalent");

    ScenarioResult sameRun =
        runScenario(samePosition.bytes, FeedMode::Whole);
    ScenarioResult sameByte =
        runScenario(samePosition.bytes, FeedMode::ByteAtATime);
    bool samePidAll = true;
    for (const StoredBranch& branch : sameRun.receiver.store().branches()) {
      for (const NodeData& node : branch.nodes) {
        if (node.positionId != "POS-SAME-ALL-NODES-0000") samePidAll = false;
      }
    }
    CanonicalTree sameOracle = sameRun.receiver.store().snapshot();
    TreeDiff sameDiff =
        diffCanonicalTrees(sameOracle, sameByte.receiver.store().snapshot());
    check(sameRun.receiver.store().branchCount() == 30 &&
              sameRun.receiver.store().nodeCount() == 750 && samePidAll &&
              sameDiff.identical(),
          "r5 all position ids equal -> no dedup/misattach, 750 nodes");
    const std::vector<NodeRef> samePath =
        sameRun.receiver.ancestorPath("b000029", 25);
    bool samePathOk = samePath.size() >= 25 && samePath.back().seq == 25;
    if (samePath.size() >= 25) {
      const std::size_t ownOffset = samePath.size() - 25;
      for (std::uint32_t seq = 1; seq <= 25; ++seq) {
        const NodeRef& node = samePath[ownOffset + seq - 1];
        if (node.branchId != "b000029" || node.seq != seq ||
            node.positionId != "POS-SAME-ALL-NODES-0000")
          samePathOk = false;
      }
    }
    check(samePathOk, "r5 same-id ancestor path intact",
          "path length=" + std::to_string(samePath.size()));

    ScenarioResult malformedRun =
        runScenario(malformedBytes, FeedMode::Whole);
    ScenarioResult malformedByte =
        runScenario(malformedBytes, FeedMode::ByteAtATime);
    bool malformedDeterministic =
        malformedRun.receiver.outcomes().empty() &&
        malformedRun.receiver.store().branchCount() == 0 &&
        !malformedRun.receiver.incidents().empty();
    bool malformedByteSame =
        malformedByte.receiver.outcomes().size() ==
            malformedRun.receiver.outcomes().size() &&
        malformedByte.receiver.incidents().size() ==
            malformedRun.receiver.incidents().size();
    bool intervalsValid = true;
    for (const IncidentRecord& incident : malformedRun.receiver.incidents()) {
      if (incident.end <= incident.begin || incident.end > malformedBytes.size())
        intervalsValid = false;
    }
    check(malformedDeterministic && malformedByteSame && intervalsValid,
          "r5 whole-block malformed -> explicit rejection incidents, no hang/crash",
          "incidents=" +
              std::to_string(malformedRun.receiver.incidents().size()));

    // Mini stream exercised under every mode via the runner equivalence.
    {
      ScenarioResult miniWhole = runScenario(miniBytes, FeedMode::Whole);
      CanonicalTree miniOracle = miniWhole.receiver.store().snapshot();
      bool miniOk = true;
      for (FeedMode mode : {FeedMode::ByteAtATime, FeedMode::MarkerSplit,
                            FeedMode::Utf8Split, FeedMode::EscapeSplit,
                            FeedMode::Boundary, FeedMode::Burst}) {
        ScenarioResult run = runScenario(miniBytes, mode,
                                          RunOptions{4242 + static_cast<unsigned>(mode)});
        if (!diffCanonicalTrees(miniOracle, run.receiver.store().snapshot())
                 .identical())
          miniOk = false;
      }
      check(miniOk, "mini crafted stream equivalent under all splits");
    }

    std::cout << "== isolated child-bench perf & memory gates ==\n";
    const fs::path benchBinary = benchBinaryPath();
    const fs::path scaleCorpusPath = corpDir / "chess_scale.bin";
    const fs::path faultCorpusPath = corpDir / "chess_fault.bin";
    const std::vector<ChildGate> childGates = {
        {"whole", 8.0, 0.0, 120.0, 384},
        {"batch64", 8.0, 120.0, 120.0, 384},
        {"small_blocks", 8.0, 120.0, 120.0, 384},
        {"burst", 5.0, 200.0, 200.0, 384},
        {"byte_at_a_time", 0.0, 0.0, 0.0, 384},
        {"marker_split", 0.0, 0.0, 0.0, 384},
        {"utf8_split", 0.0, 0.0, 0.0, 384},
        {"boundary", 0.0, 0.0, 0.0, 384},
        {"escape_split", 0.0, 0.0, 0.0, 384},
    };
    std::vector<ChildBenchResult> childResults;
    for (const ChildGate& gate : childGates) {
      const fs::path jsonPath = runDir / ("bench_" + gate.mode + ".json");
      ChildBenchResult child =
          runChildBench(benchBinary, scaleCorpusPath, gate.mode, jsonPath);
      childResults.push_back(child);
      bool ok = child.rc == 0;
      if (ok && gate.minThroughput > 0.0)
        ok = child.throughput >= gate.minThroughput;
      if (ok && gate.waitLimit > 0.0) ok = child.waitP95 <= gate.waitLimit;
      if (ok && gate.workLimit > 0.0) ok = child.workP95 <= gate.workLimit;
      if (ok && gate.rssLimit > 0) ok = child.rssMiB <= gate.rssLimit;
      std::string note =
          "rc=" + std::to_string(child.rc) +
          " tput=" + std::to_string(child.throughput) + "MiB/s" +
          " waitP95=" + std::to_string(child.waitP95) + "ms" +
          " workP95=" + std::to_string(child.workP95) + "ms" +
          " maxWait=" + std::to_string(child.maxWait) + "ms" +
          " rss=" + std::to_string(child.rssMiB) + "MiB" +
          " chunks=" + std::to_string(child.chunks) +
          " limits[tput>=" + std::to_string(gate.minThroughput) +
          ",wait<=" + std::to_string(gate.waitLimit) +
          ",work<=" + std::to_string(gate.workLimit) +
          ",rss<=" + std::to_string(gate.rssLimit) + "]";
      check(ok, "r4/r6 child bench " + gate.mode, note);
      std::cout << "child " << gate.mode << ": " << note << '\n';
    }
    const ChildBenchResult faultChild = runChildBench(
        benchBinary, faultCorpusPath, "whole", runDir / "bench_fault_whole.json");
    childResults.push_back(faultChild);
    check(faultChild.rc == 0 && faultChild.rssMiB <= 384,
          "r3 fault corpus child bench RSS",
          "rc=" + std::to_string(faultChild.rc) +
              " rss=" + std::to_string(faultChild.rssMiB) + "MiB");

    std::cout << "== writing report ==\n";

    std::ostringstream report;
    report << "{\n";
    report << "  \"tool\": \"chessstream_acceptance\",\n";
    report << "  \"protocol\": \"GSB-BRANCH-STREAM/1\",\n";
    report << "  \"overall_pass\": " << (allPass ? "true" : "false") << ",\n";
    report << "  \"failures\": [";
    for (std::size_t i = 0; i < failures.size(); ++i) {
      if (i) report << ",";
      report << quoted(failures[i]);
    }
    report << "],\n";
    report << "  \"corpus\": {\"scale_bytes\": " << scaleBytes
           << ", \"scale_mib\": " << (scaleBytes / (double)kMiB)
           << ", \"branches\": " << scaleBranches
           << ", \"nodes\": " << scaleNodes
           << ", \"fault_branches\": " << faultBranchCount
           << ", \"fault_corpus_bytes\": " << fault.bytes.size()
           << ", \"pending_tail\": " << pendingCount << "},\n";
    report << "  \"rss_peak_mib_acceptance_process\": " << acceptanceRssMiB
           << ",\n";
    report << "  \"whole_batch\": {\"throughput_mibps\": "
           << wholeTput << ", \"confirm_work_p95_ms\": " << wholeWorkP95
           << "},\n";
    report << "  \"modes\": [\n";
    for (std::size_t i = 0; i < modeChecks.size(); ++i) {
      const ModeCheck& m = modeChecks[i];
      report << "    {\"mode\": " << quoted(m.name)
             << ", \"required_five\": " << (m.requiredFive ? "true" : "false")
             << ", \"equivalent\": " << (m.equivalent ? "true" : "false")
             << ", \"outcomes_equal\": " << (m.outcomesEqual ? "true" : "false")
             << ", \"checkpoints_ok\": " << (m.checkpointsOk ? "true" : "false")
             << ", \"missing\": " << m.missing
             << ", \"misattached\": " << m.misattached
             << ", \"duplicate\": " << m.duplicate
             << ", \"field_mismatch\": " << m.fieldMismatch
             << ", \"extra\": " << m.extra
             << ", \"checkpoints\": " << m.checkpoints
             << ", \"checkpoint_violations\": " << m.checkpointViolations
             << ", \"chunks\": " << m.chunks
             << ", \"process_ms\": " << m.processMs
             << ", \"throughput_mibps\": " << m.throughput
             << ", \"confirm_wait_p95_ms\": " << m.p95Wait
             << ", \"confirm_work_p95_ms\": " << m.p95Work
             << ", \"confirm_wait_max_ms\": " << m.maxWait
             << ", \"confirm_work_max_ms\": " << m.maxWork
             << ", \"perf_pass\": " << (m.perfPass ? "true" : "false")
             << ", \"perf_note\": " << quoted(m.perfNote) << "}";
      if (i + 1 < modeChecks.size()) report << ",";
      report << "\n";
    }
    report << "  ],\n";
    report << "  \"totals\": {\"missing\": " << totalMissing
           << ", \"misattached\": " << totalMisattached
           << ", \"duplicate\": " << totalDuplicate << "},\n";
    report << "  \"ledger\": {\"clean_records\": " << cleanLedger.records
           << ", \"clean_bytes\": " << cleanLedger.bytes
           << ", \"binary_clean_bytes\": " << cleanBin.bytes
           << ", \"fault_records\": " << faultLedger.records
           << ", \"fault_bytes\": " << faultLedger.bytes
           << ", \"limit_bytes\": " << kLedgerByteLimit
           << ", \"binary_fault_bytes\": " << faultBin.bytes << "},\n";
    report << "  \"boundaries\": {\"empty\": \"EMPTY_TREE\", "
              "\"single_branch_nodes\": 25, "
              "\"same_position_nodes\": 750, "
              "\"block_malformed_incidents\": "
           << malformedRun.receiver.incidents().size() << "},\n";
    report << "  \"child_bench\": [\n";
    for (std::size_t i = 0; i < childResults.size(); ++i) {
      const ChildBenchResult& child = childResults[i];
      report << "    {\"mode\": " << quoted(child.mode)
             << ", \"rc\": " << child.rc
             << ", \"chunks\": " << child.chunks
             << ", \"throughput_mibps\": " << child.throughput
             << ", \"confirm_wait_p95_ms\": " << child.waitP95
             << ", \"confirm_work_p95_ms\": " << child.workP95
             << ", \"confirm_wait_max_ms\": " << child.maxWait
             << ", \"peak_rss_mib\": " << child.rssMiB << "}";
      if (i + 1 < childResults.size()) report << ",";
      report << "\n";
    }
    report << "  ]\n";
    report << "}\n";
    writeText(runDir / "acceptance-report.json", report.str());

    std::ostringstream summary;
    summary << "chessstream acceptance summary\n";
    summary << "overall_pass=" << (allPass ? "PASS" : "FAIL") << '\n';
    summary << "scale=" << scaleBytes / kMiB << " MiB branches=" << scaleBranches
            << " nodes=" << scaleNodes << '\n';
    summary << "harness_process_peak_rss_mib=" << acceptanceRssMiB
            << " (driver retains corpora/trees; informational only)\n";
    summary << "kernel_rss_gate=child-bench peak_rss_mib (all <= 384; "
               "see isolated table below)\n";
    summary << "whole throughput=" << wholeTput
            << " MiB/s work_p95=" << wholeWorkP95 << " ms\n";
    summary << std::left << std::setw(18) << "mode" << std::right
            << std::setw(10) << "tput" << std::setw(12) << "waitP95ms"
            << std::setw(12) << "workP95ms" << std::setw(8) << "eq"
            << std::setw(8) << "cp" << '\n';
    for (const ModeCheck& m : modeChecks) {
      summary << std::left << std::setw(18) << m.name << std::right
              << std::setw(10) << m.throughput << std::setw(12) << m.p95Wait
              << std::setw(12) << m.p95Work << std::setw(8)
              << (m.equivalent && m.outcomesEqual ? "OK" : "DIFF")
              << std::setw(8) << (m.checkpointsOk ? "OK" : "BAD") << '\n';
    }
    summary << "faults injected=" << faultBranchCount
            << " pending=" << pendingCount
            << " clean_nodes_delivered=" <<
                faultWhole.receiver.store().nodeCount()
            << " expected=" << plannedCleanNodes << '\n';
    summary << "isolated child-bench gates (fresh processes):\n";
    summary << std::left << std::setw(18) << "mode" << std::right
            << std::setw(10) << "tput" << std::setw(12) << "waitP95ms"
            << std::setw(12) << "workP95ms" << std::setw(10) << "rssMiB"
            << '\n';
    for (const ChildBenchResult& child : childResults) {
      summary << std::left << std::setw(18) << child.mode << std::right
              << std::setw(10) << child.throughput << std::setw(12)
              << child.waitP95 << std::setw(12) << child.workP95
              << std::setw(10) << child.rssMiB << '\n';
    }
    if (!failures.empty()) {
      summary << "failures:\n";
      for (const std::string& failure : failures) summary << "  - " << failure
                                                          << '\n';
    }
    writeText(runDir / "summary.txt", summary.str());
    std::cout << summary.str();
    std::cout << "report: " << (runDir / "acceptance-report.json").string()
              << '\n';
    return allPass ? 0 : 1;
  } catch (const std::exception& error) {
    std::cerr << "chess_acceptance fatal: " << error.what() << '\n';
    return 2;
  }
}
