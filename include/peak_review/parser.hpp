#pragma once

#include <functional>
#include <string>
#include <vector>

#include "peak_review/model.hpp"

namespace peak_review {

struct LedgerParseOptions {
  bool match_positive_only = true;
  bool strict_eleven_fields = false;
};

using LedgerRowCallback = std::function<void(const LedgerRow&)>;
using EventCallback = std::function<void(const MaintenanceEvent&)>;

struct LedgerParser {
  ParseStats stats;
  LedgerParseOptions options;
  LedgerRowCallback on_row;
  EventCallback on_event;

  bool parse_file(const std::string& path);
  bool parse_buffer(const char* data, std::size_t size, const std::string& source_name);
};

struct Facts {
  std::unordered_map<i64, std::unordered_map<i64, FactValue>> by_batch_group;
  std::unordered_map<i64, FactValue> by_batch;
  u64 rows = 0;
};

bool load_facts_file(const std::string& path, Facts& facts, std::vector<std::string>& warnings);
bool load_events_file(const std::string& path, std::vector<MaintenanceEvent>& events,
                      std::vector<std::string>& warnings);

}  // namespace peak_review
