#pragma once

#include <cstddef>
#include <cstdint>
#include <vector>

#include "nightpatrol/expression.hpp"
#include "nightpatrol/model.hpp"

namespace nightpatrol {

struct BatchResult {
  std::size_t target_count = 0;
  std::size_t view_count = 0;
  std::vector<std::vector<std::uint64_t>> view_bits;
  std::vector<std::uint8_t> matrix;
  std::vector<std::size_t> hit_counts;
  std::uint64_t cell_evaluations = 0;
  std::uint64_t atom_condition_evaluations = 0;
};

class BatchEvaluator {
 public:
  void evaluate(const BatchInput& batch, BatchResult& result);

  std::vector<std::uint32_t> collect_hit_indices(const BatchResult& result,
                                                 std::size_t view_index) const;

 private:
  std::vector<Expression> programs_;
  std::vector<std::vector<std::uint64_t>> stack_slots_;
};

std::size_t percentile_nearest_rank(std::vector<double> values, double percentile);
double median_value(std::vector<double> values);

}  // namespace nightpatrol
