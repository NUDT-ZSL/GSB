#pragma once

#include <string>
#include <vector>

#include "types.h"

namespace rbd {

// Build the human-readable basis summary (requirement 8): it names the
// out-of-bounds reason categories and drift evidence behind a verdict.
std::string buildBandRationale(const BandReport& band);

// Apply out-of-bounds localization, sticky divergence and the two-tier
// verdict to a grouped report in place.
void classifyAndAdjudicate(std::map<std::string, BandReport>& bands,
                           const DiagnosticsConfig& cfg);

}  // namespace rbd
