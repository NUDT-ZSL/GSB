#ifndef GLAZE_REPORT_HPP
#define GLAZE_REPORT_HPP

#include <string>

#include "glaze/kernel.hpp"

namespace glaze {

std::string json_escape(std::string_view value);
void write_canonical_json(const AnalysisResult& result, const std::string& path);
void write_batch_accounts_jsonl(const AnalysisResult& result, const std::string& path);
void write_batches_csv(const AnalysisResult& result, const std::string& path);
void write_groups_csv(const AnalysisResult& result, const std::string& path);
void write_batch_conflicts_csv(const AnalysisResult& result, const std::string& path);
void write_group_conflicts_csv(const AnalysisResult& result, const std::string& path);
void write_batch_observations_csv(const AnalysisResult& result, const std::string& path);

}  // namespace glaze

#endif
