#pragma once

#include <cstdint>
#include <string>

namespace ocean {

struct CampaignConfig {
  std::string root = "build/acceptance";
  uint64_t seed = 20261209;
  uint32_t baseline_documents = 6;
  uint32_t documents_per_tier_multiplier = 3;
  uint64_t document_target_bytes = 768ULL * 1024;
};

struct GeneratedCampaign {
  std::string baseline_path;
  std::string triple_path;
  std::string manifest_path;
  std::string edge_dir;
  uint64_t baseline_bytes = 0;
  uint64_t triple_bytes = 0;
  uint64_t baseline_max_doc_bytes = 0;
  uint64_t triple_max_doc_bytes = 0;
  uint32_t baseline_documents = 0;
  uint32_t triple_documents = 0;
};

GeneratedCampaign generateCampaign(const CampaignConfig& config);

}  // namespace ocean
