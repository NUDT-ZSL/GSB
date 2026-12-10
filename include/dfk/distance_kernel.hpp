#pragma once

#include "dfk/types.hpp"

#include <cstddef>
#include <cstdint>

namespace dfk {

// The canonical tie order is row-major: smallest obstacle row, then smallest
// obstacle column. The transform is deterministic and independent of batch
// boundaries, submission order, allocation addresses, or thread count.
DistanceResult solve_distance_field(const Mask& mask);

MaskSummary summarize_result(const Mask& mask, const DistanceResult& result);

// FNV-1a over the two canonical int32 field arrays. It gives benchmark runs a
// cheap output sink without retaining a batch-wide result cache.
uint64_t checksum_fields(const DistanceResult& result);

// Writes one deterministic JSON result, streaming the insufficient-cell list.
// Returns the number of list entries written.
int64_t write_result_json(const std::string& path, const Mask& mask,
                          const DistanceResult& result,
                          const MaskSummary& summary);

// Writes the compact canonical field used by independent order checks.
void write_full_output(const std::string& path, const DistanceResult& result);

// Loads the little-endian mask and reference contracts.
Mask load_mask_file(const std::string& path);
ReferenceField load_reference_file(const std::string& path);
void write_reference_file(const std::string& path, const ReferenceField& ref);

}  // namespace dfk
