#include "chessstream/runner.hpp"

#include <algorithm>
#include <chrono>
#include <limits>
#include <sys/resource.h>

namespace chessstream {

double nowUs() {
  return std::chrono::duration_cast<std::chrono::microseconds>(
             std::chrono::steady_clock::now().time_since_epoch())
      .count();
}

long peakRssMiB() {
  rusage usage{};
  getrusage(RUSAGE_SELF, &usage);
  return usage.ru_maxrss / 1024;  // Linux: KiB
}

double percentileUs(std::vector<double> values, double quantile) {
  if (values.empty()) return 0.0;
  std::sort(values.begin(), values.end());
  std::size_t index = static_cast<std::size_t>(
      quantile * static_cast<double>(values.size() - 1) + 0.5);
  if (index >= values.size()) index = values.size() - 1;
  return values[index];
}

double ModeMetrics::percentileCompleteWaitMs(double quantile) const {
  std::vector<double> values;
  for (const LatencySample& sample : samples) {
    if (sample.state == BranchState::Complete) values.push_back(sample.waitUs);
  }
  return percentileUs(std::move(values), quantile) / 1000.0;
}

double ModeMetrics::percentileCompleteWorkMs(double quantile) const {
  std::vector<double> values;
  for (const LatencySample& sample : samples) {
    if (sample.state == BranchState::Complete) values.push_back(sample.workUs);
  }
  return percentileUs(std::move(values), quantile) / 1000.0;
}

double ModeMetrics::maxCompleteWaitMs() const {
  double maximum = 0.0;
  for (const LatencySample& sample : samples) {
    if (sample.state == BranchState::Complete) maximum = std::max(maximum, sample.waitUs);
  }
  return maximum / 1000.0;
}

double ModeMetrics::maxCompleteWorkMs() const {
  double maximum = 0.0;
  for (const LatencySample& sample : samples) {
    if (sample.state == BranchState::Complete) maximum = std::max(maximum, sample.workUs);
  }
  return maximum / 1000.0;
}

namespace {

void addCheckpointViolation(CheckpointReport& report, const std::string& message) {
  ++report.violations;
  if (report.details.size() < 256) report.details.push_back(message);
}

}  // namespace

void verifyCheckpointStore(const TreeStore& store,
                           const CanonicalTree& oracle, std::size_t r,
                           CheckpointReport& report) {
  ++report.checkpoints;
  std::vector<const CanonicalBranch*> visible;
  for (const CanonicalBranch& branch : oracle.branches) {
    if (branch.confirmOffset <= r) visible.push_back(&branch);
  }

  if (store.branchCount() != visible.size()) {
    addCheckpointViolation(
        report, "checkpoint R=" + std::to_string(r) + " committed branches=" +
                    std::to_string(store.branchCount()) + " expected=" +
                    std::to_string(visible.size()));
    return;
  }

  for (std::uint32_t i = 0; i < static_cast<std::uint32_t>(visible.size()); ++i) {
    const CanonicalBranch& expected = *visible[i];
    const StoredBranch& actual = store.at(i);
    auto expectEqual = [&](const char* field, const std::string& ev,
                           const std::string& av) {
      if (ev != av) {
        addCheckpointViolation(report, "R=" + std::to_string(r) +
                                          " branch[" + std::to_string(i) + "] " +
                                          field + " expected='" + ev +
                                          "' actual='" + av + "'");
      }
    };
    expectEqual("id", expected.id, actual.id);
    expectEqual("ordinal", std::to_string(expected.globalOrdinal),
                std::to_string(actual.globalOrdinal));
    expectEqual("confirm", std::to_string(expected.confirmOffset),
                std::to_string(actual.confirmOffset));
    expectEqual("fork", std::to_string(expected.forkSeq),
                std::to_string(actual.forkSeq));
    if (actual.confirmOffset > r) {
      addCheckpointViolation(report, "R=" + std::to_string(r) +
                                         " branch " + actual.id +
                                         " committed after checkpoint");
    }
    if (expected.nodes.size() != actual.nodes.size()) {
      addCheckpointViolation(report, "R=" + std::to_string(r) + " branch " +
                                         expected.id + " node count expected=" +
                                         std::to_string(expected.nodes.size()) +
                                         " actual=" +
                                         std::to_string(actual.nodes.size()));
      continue;
    }
    for (std::size_t j = 0; j < expected.nodes.size(); ++j) {
      const NodeData& en = expected.nodes[j];
      const NodeData& an = actual.nodes[j];
      if (en.seq != an.seq || en.positionId != an.positionId ||
          en.move != an.move || en.eval != an.eval) {
        addCheckpointViolation(report, "R=" + std::to_string(r) + " node " +
                                           expected.id + "#" +
                                           std::to_string(en.seq) +
                                           " field mismatch");
      }
      std::vector<NodeRef> path = store.ancestorPath(i, an.seq);
      std::vector<std::string> actualKeys;
      actualKeys.reserve(path.size());
      for (const NodeRef& ref : path) {
        actualKeys.push_back(
            TreeStore::nodeKey(ref.branchOrdinal, ref.seq));
      }
      if (j >= expected.pathKeys.size() ||
          actualKeys != expected.pathKeys[j]) {
        addCheckpointViolation(report, "R=" + std::to_string(r) + " node " +
                                           expected.id + "#" +
                                           std::to_string(en.seq) +
                                           " ancestor path mismatch");
      }
    }
  }
}

ScenarioResult runScenario(const std::string& bytes, FeedMode mode,
                           const RunOptions& options) {
  ScenarioResult result;
  result.metrics.mode = mode;
  result.metrics.bytes = bytes.size();

  double feedStartUs = 0.0;
  result.receiver.setTerminalCallback([&](const BranchOutcome& outcome) {
    result.metrics.samples.push_back(
        LatencySample{outcome.ordinal, outcome.state, nowUs() - feedStartUs,
                      0.0});
  });

  ChunkScheduler scheduler(bytes, mode, options.seed);
  std::vector<std::size_t> targets;
  if (options.checkpointOracle != nullptr && options.checkpointCount > 0 &&
      !bytes.empty()) {
    const std::size_t k = options.checkpointCount;
    for (std::size_t i = 1; i <= k; ++i) {
      targets.push_back(bytes.size() * i / (k + 1));
    }
  }
  std::size_t targetIndex = 0;
  std::size_t lastCheckpointR = std::numeric_limits<std::size_t>::max();

  double totalUs = 0.0;
  std::size_t terminalsBefore = 0;
  ChunkRange chunk;
  while (scheduler.next(chunk)) {
    const double t0 = nowUs();
    feedStartUs = t0;
    result.receiver.feed(bytes.data() + chunk.begin, chunk.end - chunk.begin);
    const double t1 = nowUs();
    const double feedUs = t1 - t0;
    totalUs += feedUs;
    ++result.metrics.chunks;
    ++result.metrics.feedCalls;
    result.metrics.feedCallMaxUs =
        std::max(result.metrics.feedCallMaxUs, feedUs);

    const std::size_t closed = result.receiver.outcomes().size() - terminalsBefore;
    terminalsBefore = result.receiver.outcomes().size();
    const std::size_t firstSample = result.metrics.samples.size() - closed;
    for (std::size_t k = 0; k < closed; ++k) {
      result.metrics.samples[firstSample + k].workUs =
          feedUs / static_cast<double>(closed);
    }

    if (options.checkpointOracle != nullptr && options.checkpointReport != nullptr) {
      const std::size_t readBytes = chunk.end;
      bool crossed = false;
      while (targetIndex < targets.size() && readBytes >= targets[targetIndex]) {
        ++targetIndex;
        crossed = true;
      }
      if (crossed && readBytes != lastCheckpointR) {
        lastCheckpointR = readBytes;
        verifyCheckpointStore(result.receiver.store(),
                              *options.checkpointOracle, readBytes,
                              *options.checkpointReport);
      }
    }
  }

  const double finish0 = nowUs();
  feedStartUs = finish0;
  result.receiver.finish();
  const double finish1 = nowUs();
  const double finishUs = finish1 - finish0;
  totalUs += finishUs;

  const std::size_t closed =
      result.receiver.outcomes().size() - terminalsBefore;
  const std::size_t firstSample = result.metrics.samples.size() - closed;
  for (std::size_t k = 0; k < closed; ++k) {
    result.metrics.samples[firstSample + k].workUs =
        finishUs / static_cast<double>(closed > 0 ? closed : 1);
  }

  result.metrics.processMs = totalUs / 1000.0;
  if (result.metrics.processMs > 0.0) {
    result.metrics.throughputMiBps =
        static_cast<double>(bytes.size()) / (1024.0 * 1024.0) /
        (result.metrics.processMs / 1000.0);
  }
  return result;
}

CanonicalTree runWholeTree(const std::string& bytes) {
  RunOptions options;
  options.seed = 1;
  ScenarioResult result = runScenario(bytes, FeedMode::Whole, options);
  return result.receiver.store().snapshot();
}

OutcomeDiff compareOutcomes(const std::vector<BranchOutcome>& expected,
                            const std::vector<BranchOutcome>& actual) {
  OutcomeDiff diff;
  auto mismatch = [&](const std::string& message) {
    ++diff.mismatches;
    if (diff.details.size() < 512) diff.details.push_back(message);
  };
  if (expected.size() != actual.size()) {
    mismatch("outcome count expected=" + std::to_string(expected.size()) +
             " actual=" + std::to_string(actual.size()));
  }
  const std::size_t count = std::min(expected.size(), actual.size());
  for (std::size_t i = 0; i < count; ++i) {
    const BranchOutcome& e = expected[i];
    const BranchOutcome& a = actual[i];
    auto checkStr = [&](const char* field, const std::string& ev,
                        const std::string& av) {
      if (ev != av)
        mismatch("outcome[" + std::to_string(i) + "] " + field +
                 " expected='" + ev + "' actual='" + av + "'");
    };
    auto checkU64 = [&](const char* field, std::uint64_t ev, std::uint64_t av) {
      if (ev != av)
        mismatch("outcome[" + std::to_string(i) + "] " + field + " expected=" +
                 std::to_string(ev) + " actual=" + std::to_string(av));
    };
    checkU64("ordinal", e.ordinal, a.ordinal);
    checkStr("id", e.id, a.id);
    checkStr("parent", e.parentId, a.parentId);
    checkU64("fork", static_cast<std::uint32_t>(e.forkSeq),
             static_cast<std::uint32_t>(a.forkSeq));
    checkStr("eval", e.branchEval, a.branchEval);
    checkStr("state", toString(e.state), toString(a.state));
    checkStr("reason", toString(e.reason), toString(a.reason));
    checkU64("nodeCount", e.nodeCount, a.nodeCount);
    checkU64("begin", e.beginOffset, a.beginOffset);
    checkU64("end", e.endOffset, a.endOffset);
    checkU64("confirm", e.confirmOffset, a.confirmOffset);
    checkU64("faultBegin", e.faultBegin, a.faultBegin);
    checkU64("faultEnd", e.faultEnd, a.faultEnd);
    if (e.hasLastDelivered != a.hasLastDelivered) {
      mismatch("outcome[" + std::to_string(i) + "] hasLastDelivered expected=" +
               std::to_string(e.hasLastDelivered) + " actual=" +
               std::to_string(a.hasLastDelivered));
    } else if (e.hasLastDelivered) {
      checkU64("lastSeq", e.lastDelivered.seq, a.lastDelivered.seq);
      checkStr("lastPid", e.lastDelivered.positionId,
               a.lastDelivered.positionId);
      checkStr("lastMove", e.lastDelivered.move, a.lastDelivered.move);
    }
  }
  return diff;
}

}  // namespace chessstream
