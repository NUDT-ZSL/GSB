#pragma once

#include "segmentledger/model.hpp"

#include <cstddef>
#include <vector>

namespace segmentledger {

Declaration LoadDeclaration(const std::string& path);
Manifest LoadManifest(const std::string& path);
std::vector<size_t> OrderedSegmentIndices(const Declaration& declaration);

}  // namespace segmentledger
