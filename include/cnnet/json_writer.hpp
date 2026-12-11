#pragma once

#include <cstdint>
#include <string>
#include <string_view>

#include "cnnet/model.hpp"

namespace cnnet {

std::string json_quote(std::string_view value);
std::string range_json(const Range& range);
std::string element_json(const ElementRecord& element);
std::string point_json(const PointRecord& point);
std::string edge_json(const EdgeRecord& edge);
std::string document_json(const DocumentRecord& document,
                          const std::string& status = {});
std::string pending_pair_json(const PendingPair& pair);
std::string pending_fragment_json(const PendingFragment& fragment);

}  // namespace cnnet
