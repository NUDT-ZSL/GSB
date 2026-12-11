#pragma once

#include <cstdint>
#include <string>
#include <vector>

namespace gsb {

enum class RejectCategory {
  CharsetMismatch,
  BrokenContinuation,
  LengthMismatch,
  StructureUnclosed,
  CancelTargetMissing,
};

const char* rejectCategoryToken(RejectCategory category) noexcept;
const char* rejectCategoryText(RejectCategory category) noexcept;

struct Reject {
  RejectCategory category = RejectCategory::StructureUnclosed;
  std::uint64_t document = 0;
  std::string document_id;
  std::uint64_t offset = 0;
  std::uint64_t fault_offset = 0;
  std::string tag;
  std::string detail;
};

struct EffectiveSection {
  std::string id;
  std::string station;
  std::string interval;
  std::string start;
  std::string end;
  std::string status;
  double budget = 0.0;
  std::uint64_t document = 0;
  std::uint64_t event_seq = 0;
  const char* basis = nullptr;
};

struct IntervalBudget {
  std::string station;
  std::string interval;
  double occupied = 0.0;
  std::uint64_t sections = 0;
};

struct Stats {
  std::uint64_t input_bytes = 0;
  std::uint64_t documents = 0;
  std::uint64_t events = 0;
  std::uint64_t accepted_sections = 0;
  std::uint64_t corrected_sections = 0;
  std::uint64_t canceled_sections = 0;
  std::uint64_t rejected_fragments = 0;
  std::uint64_t recovered_charset_values = 0;
};

struct Snapshot {
  std::vector<EffectiveSection> active_sections;
  std::vector<IntervalBudget> interval_budgets;
  std::vector<Reject> rejects;
  Stats stats;
};

}  // namespace gsb
