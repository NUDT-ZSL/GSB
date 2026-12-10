#pragma once

#include "pollinator/types.hpp"

#include <string>
#include <vector>

namespace pollinator {

struct TierSpec {
  std::string name;
  std::string description;
  std::string kind;
  int cohort_size = 1;
  bool scale_half_even_periods = false;
  bool scale_double_odd_periods = false;
};

std::vector<TierSpec> default_tier_specs();
std::vector<Window> windows_for_spec(const std::vector<int>& periods, const TierSpec& spec);

int common_prefix_length(const std::vector<int>& reference, const std::vector<int>& candidate);
std::vector<SwapPair> find_swap_pairs(const std::string& tier,
                                      const std::vector<int>& reference,
                                      const std::vector<int>& candidate);

}  // namespace pollinator
