#pragma once

#include "pollinator/types.hpp"

#include <string>

namespace pollinator {

std::string analysis_report_json(const AnalysisReport& report);
std::string bank_run_json(const BankRun& run, const std::string& ledger_path, int repeat);
void write_text_file(const std::string& path, const std::string& text);

}  // namespace pollinator
