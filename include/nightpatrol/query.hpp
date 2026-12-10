#pragma once

#include <cstddef>
#include <string>

#include "nightpatrol/evaluator.hpp"
#include "nightpatrol/json.hpp"
#include "nightpatrol/model.hpp"

namespace nightpatrol {

std::size_t find_view_selector(const BatchInput& batch, const std::string& selector);
std::size_t find_target_selector(const BatchInput& batch, const std::string& selector);

json::Value build_view_query(const BatchInput& batch, const BatchResult& result,
                              std::size_t view_index, const std::string& target_selector,
                              bool include_all_targets);

json::Value build_target_query(const BatchInput& batch, const BatchResult& result,
                                std::size_t target_index, const std::string& view_selector);

}  // namespace nightpatrol
