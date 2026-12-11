#pragma once

#include "ldf/adjudicator.hpp"

#include <string>

namespace ldf {

std::string json_escape(std::string_view value);
std::string render_ledger_line(const CallRecord& call);
std::string render_dispatch_line(const DispatchEntry& entry);
std::string render_rejected_line(const RejectedFragment& fragment);
std::string render_summary_json(const AdjudicationResult& result, const std::string& label,
                                const std::string& chunk_mode, const std::string& input_path,
                                const std::string& chunks_dir, std::int64_t ledger_bytes,
                                std::int64_t dispatch_bytes, std::int64_t rejected_bytes,
                                std::int64_t peak_rss_kib, double wall_ms);

}  // namespace ldf
