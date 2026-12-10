#include "pollinator/tiers.hpp"

#include <algorithm>
#include <cmath>
#include <map>

namespace pollinator {

std::vector<TierSpec> default_tier_specs() {
  return {
      {"native", "每一条原始观察时段各自成窗", "native", 1, false, false},
      {"cohort2", "相邻两个观察时段合并为一个窗口", "cohort", 2, false, false},
      {"cohort3", "相邻三个观察时段合并为一个窗口", "cohort", 3, false, false},
      {"mixed", "窗口长度按 1,2,3,2 循环的不规则划分", "mixed", 0, false, false},
      {"scale_half", "偶数时段观测规模压缩到一半", "native", 1, true, false},
      {"scale_double", "奇数时段观测规模放大到两倍", "native", 1, false, true},
  };
}

std::vector<Window> windows_for_spec(const std::vector<int>& periods, const TierSpec& spec) {
  if (periods.empty()) {
    return {};
  }
  if (spec.kind == "native") {
    std::vector<Window> windows;
    windows.reserve(periods.size());
    for (std::size_t index = 0; index < periods.size(); ++index) {
      Window window;
      window.id = static_cast<int>(index) + 1;
      window.period_ids = {periods[index]};
      if (spec.scale_half_even_periods && periods[index] % 2 == 0) {
        window.duration_scale = 0.5;
      }
      if (spec.scale_double_odd_periods && periods[index] % 2 == 1) {
        window.duration_scale = 2.0;
      }
      windows.push_back(window);
    }
    return windows;
  }

  std::vector<Window> windows;
  if (spec.kind == "mixed") {
    const std::vector<int> pattern = {1, 2, 3, 2};
    std::size_t cursor = 0;
    std::size_t pattern_index = 0;
    while (cursor < periods.size()) {
      const int span = pattern[pattern_index % pattern.size()];
      Window window;
      window.id = static_cast<int>(windows.size()) + 1;
      for (int offset = 0; offset < span && cursor < periods.size(); ++offset, ++cursor) {
        window.period_ids.push_back(periods[cursor]);
      }
      windows.push_back(window);
      ++pattern_index;
    }
    return windows;
  }

  const int span = std::max(1, spec.cohort_size);
  for (std::size_t cursor = 0; cursor < periods.size(); cursor += span) {
    Window window;
    window.id = static_cast<int>(windows.size()) + 1;
    for (int offset = 0; offset < span && cursor + offset < periods.size(); ++offset) {
      window.period_ids.push_back(periods[cursor + offset]);
    }
    windows.push_back(window);
  }
  return windows;
}

int common_prefix_length(const std::vector<int>& reference, const std::vector<int>& candidate) {
  const std::size_t limit = std::min(reference.size(), candidate.size());
  for (std::size_t index = 0; index < limit; ++index) {
    if (reference[index] != candidate[index]) {
      return static_cast<int>(index);
    }
  }
  return static_cast<int>(limit);
}

std::vector<SwapPair> find_swap_pairs(const std::string& tier,
                                      const std::vector<int>& reference,
                                      const std::vector<int>& candidate) {
  std::map<int, int> reference_position;
  for (std::size_t index = 0; index < reference.size(); ++index) {
    reference_position[reference[index]] = static_cast<int>(index) + 1;
  }
  std::map<int, int> candidate_position;
  for (std::size_t index = 0; index < candidate.size(); ++index) {
    candidate_position[candidate[index]] = static_cast<int>(index) + 1;
  }
  std::vector<SwapPair> swaps;
  for (std::size_t left = 0; left < reference.size(); ++left) {
    for (std::size_t right = left + 1; right < reference.size(); ++right) {
      const int a = reference[left];
      const int b = reference[right];
      const int candidate_a = candidate_position[a];
      const int candidate_b = candidate_position[b];
      if (candidate_a > candidate_b) {
        SwapPair pair;
        pair.tier = tier;
        pair.group_a = a;
        pair.group_b = b;
        pair.reference_a_position = static_cast<int>(left) + 1;
        pair.reference_b_position = static_cast<int>(right) + 1;
        pair.tier_a_position = candidate_a;
        pair.tier_b_position = candidate_b;
        swaps.push_back(pair);
      }
    }
  }
  return swaps;
}

}  // namespace pollinator
