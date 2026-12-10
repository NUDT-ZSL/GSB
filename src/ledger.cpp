#include "pollinator/ledger.hpp"

#include <algorithm>
#include <fstream>
#include <iomanip>
#include <sstream>
#include <stdexcept>

namespace pollinator {

namespace {

std::map<std::string, std::string> parse_meta(const std::string& line) {
  std::map<std::string, std::string> values;
  std::istringstream stream(line);
  std::string token;
  stream >> token;
  while (stream >> token) {
    const auto eq = token.find('=');
    if (eq == std::string::npos) {
      continue;
    }
    values[token.substr(0, eq)] = token.substr(eq + 1);
  }
  return values;
}

int parse_int(const std::string& text, const std::string& field, int line_number) {
  try {
    std::size_t consumed = 0;
    const int value = std::stoi(text, &consumed);
    if (consumed != text.size()) {
      throw std::invalid_argument("trailing characters");
    }
    return value;
  } catch (const std::exception&) {
    throw std::runtime_error("invalid integer in field '" + field + "' at line " +
                             std::to_string(line_number));
  }
}

std::int64_t parse_i64(const std::string& text, const std::string& field, int line_number) {
  try {
    std::size_t consumed = 0;
    const std::int64_t value = std::stoll(text, &consumed);
    if (consumed != text.size()) {
      throw std::invalid_argument("trailing characters");
    }
    return value;
  } catch (const std::exception&) {
    throw std::runtime_error("invalid integer in field '" + field + "' at line " +
                             std::to_string(line_number));
  }
}

}  // namespace

std::vector<int> Ledger::periods() const { return unique_periods(*this); }
std::vector<int> Ledger::plots() const { return unique_plots(*this); }
std::vector<int> Ledger::groups() const { return unique_groups(*this); }

std::vector<int> unique_periods(const Ledger& ledger) {
  std::vector<int> values;
  values.reserve(ledger.records.size());
  for (const Record& record : ledger.records) {
    values.push_back(record.period);
  }
  std::sort(values.begin(), values.end());
  values.erase(std::unique(values.begin(), values.end()), values.end());
  return values;
}

std::vector<int> unique_plots(const Ledger& ledger) {
  std::vector<int> values;
  values.reserve(ledger.records.size());
  for (const Record& record : ledger.records) {
    values.push_back(record.plot);
  }
  std::sort(values.begin(), values.end());
  values.erase(std::unique(values.begin(), values.end()), values.end());
  return values;
}

std::vector<int> unique_groups(const Ledger& ledger) {
  std::vector<int> values;
  values.reserve(ledger.records.size());
  for (const Record& record : ledger.records) {
    values.push_back(record.group);
  }
  std::sort(values.begin(), values.end());
  values.erase(std::unique(values.begin(), values.end()), values.end());
  return values;
}

Ledger parse_ledger(std::istream& input) {
  Ledger ledger;
  std::string line;
  int line_number = 0;
  while (std::getline(input, line)) {
    ++line_number;
    if (!line.empty() && line.back() == '\r') {
      line.pop_back();
    }
    const auto first = line.find_first_not_of(" \t");
    if (first == std::string::npos) {
      continue;
    }
    if (line[first] == '#') {
      continue;
    }
    if (line[first] == '@') {
      const auto meta = parse_meta(line);
      std::size_t tag_begin = first + 1;
      std::size_t tag_end = line.find_first_of(" \t", tag_begin);
      if (tag_end == std::string::npos) {
        tag_end = line.size();
      }
      const std::string tag = line.substr(tag_begin, tag_end - tag_begin);
      if (tag == "meta") {
        const auto schema_it = meta.find("schema");
        if (schema_it != meta.end()) {
          ledger.schema = schema_it->second;
        }
        const auto seed_it = meta.find("seed");
        if (seed_it != meta.end()) {
          ledger.seed = parse_int(seed_it->second, "seed", line_number);
        }
        const auto periods_it = meta.find("periods");
        if (periods_it != meta.end()) {
          ledger.declared_periods = parse_int(periods_it->second, "periods", line_number);
        }
        const auto plots_it = meta.find("plots");
        if (plots_it != meta.end()) {
          ledger.declared_plots = parse_int(plots_it->second, "plots", line_number);
        }
        const auto groups_it = meta.find("groups");
        if (groups_it != meta.end()) {
          ledger.declared_groups = parse_int(groups_it->second, "groups", line_number);
        }
      }
      continue;
    }

    std::istringstream row(line);
    std::vector<std::string> fields;
    std::string field;
    while (row >> field) {
      fields.push_back(field);
    }
    if (fields.size() != 6) {
      throw std::runtime_error("expected six fixed-width integer fields at line " +
                               std::to_string(line_number) + ", got " +
                               std::to_string(fields.size()));
    }
    Record record;
    record.period = parse_int(fields[0], "period", line_number);
    record.plot = parse_int(fields[1], "plot", line_number);
    record.group = parse_int(fields[2], "group", line_number);
    record.duration_sec = parse_i64(fields[3], "duration_sec", line_number);
    record.count = parse_i64(fields[4], "count", line_number);
    const int flag = parse_int(fields[5], "interrupted", line_number);
    if (!(flag == 0 || flag == 1)) {
      throw std::runtime_error("interrupted flag must be 0 or 1 at line " +
                               std::to_string(line_number));
    }
    record.interrupted = flag == 1;
    ledger.records.push_back(record);
  }
  return ledger;
}

Ledger read_ledger(const std::string& path) {
  std::ifstream input(path);
  if (!input) {
    throw std::runtime_error("cannot open ledger: " + path);
  }
  return parse_ledger(input);
}

void write_ledger(std::ostream& output, const Ledger& ledger) {
  output << "# pollinator-ledger-v1\n";
  output << "@meta schema=" << ledger.schema << " seed=" << ledger.seed
         << " periods=" << ledger.declared_periods << " plots=" << ledger.declared_plots
         << " groups=" << ledger.declared_groups << "\n";
  output << "# period plot group duration_sec visit_count interrupted\n";
  output << std::setfill('0');
  for (const Record& record : ledger.records) {
    output << std::setw(4) << record.period << ' ' << std::setw(2) << record.plot << ' '
           << std::setw(3) << record.group << ' ' << std::setw(8) << record.duration_sec << ' '
           << std::setw(10) << record.count << ' ' << (record.interrupted ? 1 : 0) << '\n';
  }
  output << std::setfill(' ');
}

void write_ledger(const std::string& path, const Ledger& ledger) {
  std::ofstream output(path);
  if (!output) {
    throw std::runtime_error("cannot write ledger: " + path);
  }
  write_ledger(output, ledger);
}

LedgerValidation validate_ledger(const Ledger& ledger) {
  LedgerValidation validation;
  if (ledger.records.empty()) {
    validation.ok = false;
    validation.errors.push_back("ledger contains no records");
    return validation;
  }
  const auto periods = unique_periods(ledger);
  const auto plots = unique_plots(ledger);
  const auto groups = unique_groups(ledger);
  if (ledger.declared_periods > 0 && ledger.declared_periods != static_cast<int>(periods.size())) {
    validation.errors.push_back("declared periods does not match observed periods");
  }
  if (ledger.declared_plots > 0 && ledger.declared_plots != static_cast<int>(plots.size())) {
    validation.errors.push_back("declared plots does not match observed plots");
  }
  if (ledger.declared_groups > 0 && ledger.declared_groups != static_cast<int>(groups.size())) {
    validation.errors.push_back("declared groups does not match observed groups");
  }
  for (const Record& record : ledger.records) {
    if (record.period <= 0 || record.plot <= 0 || record.group <= 0) {
      validation.errors.push_back("non-positive period, plot, or group id");
      break;
    }
    if (record.duration_sec <= 0) {
      validation.errors.push_back("non-positive observation duration");
      break;
    }
    if (record.count < 0) {
      validation.errors.push_back("negative visit count");
      break;
    }
  }
  validation.ok = validation.errors.empty();
  return validation;
}

}  // namespace pollinator
