#pragma once

#include <cstdint>
#include <string>
#include <vector>

#include "brm/model.hpp"

namespace brm {

std::string rangeJson(const ByteRange& range);
std::string recordToJson(const RecordResult& record);
std::string pendingSnapshotToJson(std::uint64_t chunk_index,
                                  std::uint64_t offset,
                                  const std::vector<PendingFragment>& pending);
std::string metricsToJson(const ParseMetrics& metrics, std::uint64_t input_bytes);

} // namespace brm
