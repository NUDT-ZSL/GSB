#pragma once

#include "energyledger/model.hpp"

#include <string>

namespace energyledger {

std::string BuildReportJson(const AnalysisReport& report);
bool WriteTextFile(const std::string& path, const std::string& content);

}  // namespace energyledger
