#pragma once

#include "pollinator/types.hpp"

#include <istream>
#include <ostream>
#include <string>

namespace pollinator {

Ledger parse_ledger(std::istream& input);
Ledger read_ledger(const std::string& path);
void write_ledger(std::ostream& output, const Ledger& ledger);
void write_ledger(const std::string& path, const Ledger& ledger);

std::vector<int> unique_periods(const Ledger& ledger);
std::vector<int> unique_plots(const Ledger& ledger);
std::vector<int> unique_groups(const Ledger& ledger);

struct LedgerValidation {
  bool ok = true;
  std::vector<std::string> errors;
};

LedgerValidation validate_ledger(const Ledger& ledger);

}  // namespace pollinator
