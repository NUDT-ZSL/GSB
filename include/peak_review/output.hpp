#pragma once

#include <string>

#include "peak_review/reviewer.hpp"

namespace peak_review {

struct OutputOptions {
  bool pretty = true;
  bool include_facts = true;
  bool include_validation = true;
  bool include_extremes = true;
  bool include_events = true;
};

std::string to_json(const ReviewResult& result, const OutputOptions& options = {});
std::string to_csv(const ReviewResult& result, bool include_header = true);
std::string to_jsonl(const ReviewResult& result, const OutputOptions& options = {});

}  // namespace peak_review
