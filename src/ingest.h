#pragma once

#include <string>
#include <vector>

#include "types.h"

namespace rbd {

// Parse one whitespace-separated record line:
//   block_id band_config experiment_id valid_channels rare_channels weight
// Blank lines and lines starting with '#' are skipped. Throws on malformed
// input with a message containing the 1-based line number.
Record parseLine(const std::string& line, std::size_t line_no);

// Read every non-blank line from path. Shard/file ordering never affects the
// canonical result: rows are keyed by (band, experiment, block) and sorted.
std::vector<Record> readShardFile(const std::string& path);

// Read all given shard files (any order, any split) and canonicalizeRecords them:
// duplicate (band, experiment, block_id) rows are rejected so a block can
// never be double counted, and the output is fully deterministically ordered.
std::vector<Record> readAndCanonicalize(
    const std::vector<std::string>& shard_paths);

// Canonicalize an in-memory batch (used by tests and the weight-scaled copy).
std::vector<Record> canonicalizeRecords(std::vector<Record> records);

// Multiply every weight by the same positive coefficient. Structural fields
// are untouched, which is exactly the "weight-scaled replica" scenario.
std::vector<Record> scaleWeights(const std::vector<Record>& records,
                                 double coefficient);

}  // namespace rbd
