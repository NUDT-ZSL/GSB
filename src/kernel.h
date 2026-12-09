#pragma once

#include <vector>

#include "types.h"

namespace rbd {

// Aggregate canonicalized records into per-experiment statistics:
// weighted rare-signal ratios, zero/full-hit block counts, weight spread.
// Records must already be canonicalized; output experiments are sorted by
// (band_config, experiment_id).
std::map<std::string, BandReport> groupExperiments(
    const std::vector<Record>& records);

// Full deterministic pipeline; declared here and implemented in
// diagnostics.cpp.
// Run the full deterministic diagnostic pipeline (ratios, out-of-bounds
// localization with one primary reason, sticky divergence, drift intervals,
// two-tier verdicts and rationale summaries).
DiagnosticReport runDiagnostics(const std::vector<Record>& records,
                                const DiagnosticsConfig& cfg = {});

}  // namespace rbd
