#pragma once

#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

#include "chessstream/model.hpp"
#include "chessstream/receiver.hpp"
#include "chessstream/scheduler.hpp"
#include "chessstream/store.hpp"

namespace chessstream {

struct LatencySample {
  std::uint32_t ordinal = 0;
  BranchState state = BranchState::Pending;
  double waitUs = 0.0;   // feed 起点到该分支终态提交的墙钟时间（块内等待）
  double workUs = 0.0;   // 归属到该分支的 feed 处理耗时（feed 耗时/同批终态数）
};

struct ModeMetrics {
  FeedMode mode = FeedMode::Whole;
  std::uint64_t bytes = 0;
  std::size_t chunks = 0;
  double processMs = 0.0;
  double throughputMiBps = 0.0;
  std::vector<LatencySample> samples;
  std::uint64_t feedCalls = 0;
  double feedCallMaxUs = 0.0;

  double percentileCompleteWaitMs(double quantile) const;
  double percentileCompleteWorkMs(double quantile) const;
  double maxCompleteWaitMs() const;
  double maxCompleteWorkMs() const;
};

struct CheckpointReport {
  std::size_t checkpoints = 0;
  std::uint64_t violations = 0;
  std::vector<std::string> details;
  bool ok() const { return violations == 0 && details.empty(); }
};

struct RunOptions {
  std::uint64_t seed = 0x9E3779B97F4A7C15ULL;
  // 非空时在均匀分布的检查点上把增量树与该整段对照快照做前缀闸门核对。
  const CanonicalTree* checkpointOracle = nullptr;
  std::size_t checkpointCount = 32;
  CheckpointReport* checkpointReport = nullptr;
};

struct ScenarioResult {
  Receiver receiver;
  ModeMetrics metrics;
};

// Feed the same bytes through one arrival shape using the shared state machine.
ScenarioResult runScenario(const std::string& bytes, FeedMode mode,
                           const RunOptions& options = {});

// Whole-stream control run producing the canonical comparison tree.
CanonicalTree runWholeTree(const std::string& bytes);

// Compare terminal outcomes (state/reason/offsets/intervals/last node).
struct OutcomeDiff {
  std::uint64_t mismatches = 0;
  std::vector<std::string> details;
  bool identical() const { return mismatches == 0 && details.empty(); }
};
OutcomeDiff compareOutcomes(const std::vector<BranchOutcome>& expected,
                            const std::vector<BranchOutcome>& actual);

// Percentile of a microsecond sample vector (nearest-rank).
double percentileUs(std::vector<double> values, double quantile);

// Peak resident set size of this process in MiB (Linux ru_maxrss is KiB).
long peakRssMiB();

// Current monotonic wall time in microseconds.
double nowUs();

// Verify one checkpoint: the committed store at byte position R must contain
// exactly the oracle complete branches whose confirmOffset <= R, node for node
// with identical ancestor paths.
void verifyCheckpointStore(const TreeStore& store,
                           const CanonicalTree& oracle, std::size_t r,
                           CheckpointReport& report);

}  // namespace chessstream
