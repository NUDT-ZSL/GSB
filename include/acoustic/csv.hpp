#pragma once

#include <cstdint>
#include <string>
#include <vector>

namespace acoustic {

struct CsvTable {
  std::vector<std::string> headers;
  std::vector<std::vector<std::string>> rows;
  std::vector<size_t> source_lines;
};

std::string trimString(const std::string& value);
std::string toLowerAscii(std::string value);
std::vector<std::string> splitCsvLine(const std::string& line);
CsvTable readCsvFile(const std::string& path);

long long parseLongLong(const std::string& value, long long fallback = 0);
double parseDouble(const std::string& value, double fallback = 0.0);
bool parseBooleanFlag(const std::string& value);
uint64_t fnv1a64(const std::string& value);
std::string fnv1aHex(const std::string& value);

std::string csvEscape(const std::string& value);
bool writeCsvFile(const std::string& path, const std::vector<std::string>& headers,
                  const std::vector<std::vector<std::string>>& rows);

}  // namespace acoustic
