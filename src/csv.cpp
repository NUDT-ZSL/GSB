#include "acoustic/csv.hpp"

#include <algorithm>
#include <cctype>
#include <fstream>
#include <stdexcept>
#include <sstream>

namespace acoustic {

std::string trimString(const std::string& value) {
  size_t begin = 0;
  while (begin < value.size() &&
         std::isspace(static_cast<unsigned char>(value[begin]))) {
    ++begin;
  }
  size_t end = value.size();
  while (end > begin &&
         std::isspace(static_cast<unsigned char>(value[end - 1]))) {
    --end;
  }
  return value.substr(begin, end - begin);
}

std::string toLowerAscii(std::string value) {
  for (char& ch : value) {
    if (ch >= 'A' && ch <= 'Z') ch = static_cast<char>(ch + ('a' - 'A'));
  }
  return value;
}

std::vector<std::string> splitCsvLine(const std::string& line) {
  std::vector<std::string> fields;
  std::string field;
  bool in_quotes = false;
  bool quoted_field = false;
  for (size_t i = 0; i < line.size(); ++i) {
    char ch = line[i];
    if (in_quotes) {
      if (ch == '"') {
        if (i + 1 < line.size() && line[i + 1] == '"') {
          field.push_back('"');
          ++i;
        } else {
          in_quotes = false;
        }
      } else {
        field.push_back(ch);
      }
    } else if (ch == '"' && field.empty()) {
      in_quotes = true;
      quoted_field = true;
    } else if (ch == ',') {
      fields.push_back(trimString(field));
      field.clear();
      quoted_field = false;
    } else {
      field.push_back(ch);
    }
  }
  fields.push_back(trimString(field));
  if (quoted_field && !in_quotes) {
    // The parser retains the unquoted content; quoted_field only documents state.
  }
  return fields;
}

CsvTable readCsvFile(const std::string& path) {
  std::ifstream input(path, std::ios::binary);
  if (!input) {
    throw std::runtime_error("cannot open CSV file: " + path);
  }
  CsvTable table;
  std::string line;
  size_t line_number = 0;
  bool header_read = false;
  while (std::getline(input, line)) {
    ++line_number;
    if (!line.empty() && line.back() == '\r') line.pop_back();
    if (line.empty()) continue;
    if (line_number == 1 && line.size() >= 3 &&
        static_cast<unsigned char>(line[0]) == 0xEF &&
        static_cast<unsigned char>(line[1]) == 0xBB &&
        static_cast<unsigned char>(line[2]) == 0xBF) {
      line.erase(0, 3);
    }
    std::vector<std::string> fields = splitCsvLine(line);
    for (std::string& field : fields) field = trimString(field);
    if (!header_read) {
      table.headers = std::move(fields);
      header_read = true;
      continue;
    }
    table.rows.push_back(std::move(fields));
    table.source_lines.push_back(line_number);
  }
  if (!header_read) {
    throw std::runtime_error("CSV file has no header: " + path);
  }
  return table;
}

long long parseLongLong(const std::string& value, long long fallback) {
  std::string text = trimString(value);
  if (text.empty()) return fallback;
  try {
    size_t consumed = 0;
    long long result = std::stoll(text, &consumed, 10);
    if (consumed == 0) return fallback;
    return result;
  } catch (...) {
    return fallback;
  }
}

double parseDouble(const std::string& value, double fallback) {
  std::string text = trimString(value);
  if (text.empty()) return fallback;
  try {
    size_t consumed = 0;
    double result = std::stod(text, &consumed);
    if (consumed == 0) return fallback;
    return result;
  } catch (...) {
    return fallback;
  }
}

bool parseBooleanFlag(const std::string& value) {
  std::string text = toLowerAscii(trimString(value));
  if (text == "1" || text == "true" || text == "yes" || text == "y" ||
      text == "t" || text == "是" || text == "补采" || text == "true_flag") {
    return true;
  }
  return false;
}

uint64_t fnv1a64(const std::string& value) {
  uint64_t hash = 1469598103934665603ULL;
  for (unsigned char ch : value) {
    hash ^= static_cast<uint64_t>(ch);
    hash *= 1099511628211ULL;
  }
  return hash;
}

std::string fnv1aHex(const std::string& value) {
  static const char digits[] = "0123456789abcdef";
  uint64_t hash = fnv1a64(value);
  std::string result(16, '0');
  for (int i = 15; i >= 0; --i) {
    result[static_cast<size_t>(i)] = digits[hash & 15ULL];
    hash >>= 4;
  }
  return result;
}

std::string csvEscape(const std::string& value) {
  bool needs_quotes = value.find(',') != std::string::npos ||
                      value.find('"') != std::string::npos ||
                      value.find('\n') != std::string::npos ||
                      value.find('\r') != std::string::npos;
  if (!needs_quotes) return value;
  std::string result = "\"";
  for (char ch : value) {
    if (ch == '"') result += "\"\"";
    else result.push_back(ch);
  }
  result.push_back('"');
  return result;
}

bool writeCsvFile(const std::string& path, const std::vector<std::string>& headers,
                  const std::vector<std::vector<std::string>>& rows) {
  std::ofstream output(path, std::ios::binary | std::ios::trunc);
  if (!output) return false;
  for (size_t i = 0; i < headers.size(); ++i) {
    if (i) output << ',';
    output << csvEscape(headers[i]);
  }
  output << '\n';
  for (const auto& row : rows) {
    for (size_t i = 0; i < row.size(); ++i) {
      if (i) output << ',';
      output << csvEscape(row[i]);
    }
    output << '\n';
  }
  return static_cast<bool>(output);
}

}  // namespace acoustic
