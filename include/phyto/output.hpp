#pragma once

#include <string>

#include "phyto/types.hpp"

namespace phyto {

struct OutputOptions {
  bool pretty = true;
  bool include_validation = true;
  bool include_digest = true;
};

std::string to_json(const DiagnosisResult& result, const OutputOptions& options = {});
std::string to_csv(const DiagnosisResult& result);
std::string to_jsonl(const DiagnosisResult& result);

}  // namespace phyto
