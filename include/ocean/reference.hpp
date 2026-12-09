#pragma once

#include "ocean/types.hpp"

#include <string_view>
#include <vector>

namespace ocean {

struct ReferenceResult {
  std::vector<ObjectRecord> records;
  std::vector<PendingView> pending;
  std::vector<uint64_t> document_parse_ns;
  uint64_t input_bytes = 0;
  uint32_t documents_started = 0;
  uint32_t markers_completed = 0;
  bool truncated_marker_prefix = false;
};

// Independent whole-buffer parser. It is intentionally recursive/one-shot and
// does not share the streaming state machine's feed path.
ReferenceResult parseWholeStream(std::string_view input);

}  // namespace ocean
