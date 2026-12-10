#include "nightpatrol/evaluator.hpp"

#include <algorithm>
#include <cmath>
#include <stdexcept>

namespace nightpatrol {

namespace {

void mask_last_word(std::vector<std::uint64_t>& bits, std::size_t target_count) {
  std::size_t remainder = target_count & 63U;
  if (remainder != 0 && !bits.empty()) {
    bits.back() &= (std::uint64_t{1} << remainder) - 1;
  }
}

void fill_constant(std::vector<std::uint64_t>& bits, bool value, std::size_t target_count) {
  std::fill(bits.begin(), bits.end(), value ? ~std::uint64_t{0} : std::uint64_t{0});
  mask_last_word(bits, target_count);
}

void invert_bits(std::vector<std::uint64_t>& bits, std::size_t target_count) {
  for (std::uint64_t& word : bits) word = ~word;
  mask_last_word(bits, target_count);
}

void evaluate_atom_bits(const Atom& atom, const BatchInput& batch,
                        std::vector<std::uint64_t>& bits) {
  std::fill(bits.begin(), bits.end(), 0);
  for (std::size_t target_index = 0; target_index < batch.targets.size(); ++target_index) {
    if (evaluate_atom(atom, batch.targets[target_index])) {
      bits[target_index >> 6] |= std::uint64_t{1} << (target_index & 63U);
    }
  }
}

}  // namespace

void BatchEvaluator::evaluate(const BatchInput& batch, BatchResult& result) {
  const std::size_t target_count = batch.targets.size();
  const std::size_t view_count = batch.views.size();
  const std::size_t word_count = (target_count + 63U) / 64U;

  if (programs_.size() != view_count) programs_.resize(view_count);
  result.target_count = target_count;
  result.view_count = view_count;
  result.view_bits.resize(view_count);
  result.matrix.assign(view_count * target_count, 0);
  result.hit_counts.assign(view_count, 0);
  result.cell_evaluations = 0;
  result.atom_condition_evaluations = 0;

  for (std::size_t view_index = 0; view_index < view_count; ++view_index) {
    const ViewSpec& view = batch.views[view_index];
    Expression& program = programs_[view_index];
    compile_expression_into(view.expression, program);
    if (!program.valid) {
      throw std::runtime_error("view " + view.id + " expression error: " + program.error);
    }

    const std::size_t required_slots = program.instructions.size() + 2;
    if (stack_slots_.size() < required_slots) stack_slots_.resize(required_slots);
    for (auto& slot : stack_slots_) {
      if (slot.size() != word_count) slot.assign(word_count, 0);
    }
    if (result.view_bits[view_index].size() != word_count) {
      result.view_bits[view_index].assign(word_count, 0);
    }

    std::size_t stack_pointer = 0;
    for (const Instruction& instruction : program.instructions) {
      switch (instruction.kind) {
        case InstructionKind::PushAtom: {
          std::vector<std::uint64_t>& slot = stack_slots_[stack_pointer++];
          evaluate_atom_bits(program.atoms[instruction.atom_index], batch, slot);
          break;
        }
        case InstructionKind::PushConstant: {
          std::vector<std::uint64_t>& slot = stack_slots_[stack_pointer++];
          fill_constant(slot, instruction.value, target_count);
          break;
        }
        case InstructionKind::Not:
          invert_bits(stack_slots_[stack_pointer - 1], target_count);
          break;
        case InstructionKind::And:
          for (std::size_t word = 0; word < word_count; ++word) {
            stack_slots_[stack_pointer - 2][word] &= stack_slots_[stack_pointer - 1][word];
          }
          --stack_pointer;
          break;
        case InstructionKind::Or:
          for (std::size_t word = 0; word < word_count; ++word) {
            stack_slots_[stack_pointer - 2][word] |= stack_slots_[stack_pointer - 1][word];
          }
          --stack_pointer;
          break;
      }
    }

    if (stack_pointer != 1) {
      throw std::runtime_error("internal expression stack error for view " + view.id);
    }
    result.view_bits[view_index].swap(stack_slots_[0]);

    std::size_t hit_count = 0;
    for (std::size_t target_index = 0; target_index < target_count; ++target_index) {
      bool matched = (result.view_bits[view_index][target_index >> 6] >>
                      (target_index & 63U)) &
                     std::uint64_t{1};
      result.matrix[view_index * target_count + target_index] = matched ? 1 : 0;
      hit_count += static_cast<std::size_t>(matched);
    }
    result.hit_counts[view_index] = hit_count;
    result.cell_evaluations += target_count;
    result.atom_condition_evaluations +=
        static_cast<std::uint64_t>(target_count) * program.atoms.size();
  }
}

std::vector<std::uint32_t> BatchEvaluator::collect_hit_indices(
    const BatchResult& result, std::size_t view_index) const {
  std::vector<std::uint32_t> hits;
  if (view_index >= result.view_count) return hits;
  hits.reserve(result.hit_counts[view_index]);
  const std::size_t target_count = result.target_count;
  for (std::size_t target_index = 0; target_index < target_count; ++target_index) {
    if (result.matrix[view_index * target_count + target_index]) {
      hits.push_back(static_cast<std::uint32_t>(target_index));
    }
  }
  return hits;
}

std::size_t percentile_nearest_rank(std::vector<double> values, double percentile) {
  if (values.empty()) return 0;
  std::sort(values.begin(), values.end());
  double rank = std::ceil(percentile * static_cast<double>(values.size()));
  std::size_t index = static_cast<std::size_t>(std::max(1.0, rank)) - 1;
  return std::min(index, values.size() - 1);
}

double median_value(std::vector<double> values) {
  if (values.empty()) return 0.0;
  std::sort(values.begin(), values.end());
  std::size_t middle = values.size() / 2;
  if (values.size() % 2 == 1) return values[middle];
  return (values[middle - 1] + values[middle]) * 0.5;
}

}  // namespace nightpatrol
