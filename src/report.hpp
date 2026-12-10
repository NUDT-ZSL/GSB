#pragma once

#include "adjudicator.hpp"
#include "data.hpp"
#include "jsonmini.hpp"

#include <string>

namespace gsb {

void writeReports(const Report& report, const Dataset& dataset,
                  const std::string& outDirectory);

std::string renderMarkdownReport(const Report& report, const Dataset& dataset);

Json buildBatchSummaryJson(const Report& report, const Dataset& dataset);

}  // namespace gsb
