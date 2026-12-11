#include "sectorledger/core.hpp"

#include <cctype>
#include <cstdlib>
#include <cstring>

namespace sectorledger {

namespace {

void skipJsonWhitespace(const std::string& line, size_t& position) {
  while (position < line.size() &&
         std::isspace(static_cast<unsigned char>(line[position]))) {
    ++position;
  }
}

bool findJsonKey(const std::string& line, const std::string& key, size_t& value_position) {
  std::string pattern = "\"" + key + "\"";
  size_t key_position = line.find(pattern);
  if (key_position == std::string::npos) return false;
  size_t colon = line.find(':', key_position + pattern.size());
  if (colon == std::string::npos) return false;
  value_position = colon + 1;
  skipJsonWhitespace(line, value_position);
  return value_position < line.size();
}

bool parseJsonStringAt(const std::string& line, size_t position, std::string& value) {
  if (position >= line.size() || line[position] != '"') return false;
  ++position;
  value.clear();
  while (position < line.size()) {
    char ch = line[position++];
    if (ch == '"') return true;
    if (ch == '\\' && position < line.size()) {
      char escaped = line[position++];
      switch (escaped) {
        case '"': value.push_back('"'); break;
        case '\\': value.push_back('\\'); break;
        case '/': value.push_back('/'); break;
        case 'b': value.push_back('\b'); break;
        case 'f': value.push_back('\f'); break;
        case 'n': value.push_back('\n'); break;
        case 'r': value.push_back('\r'); break;
        case 't': value.push_back('\t'); break;
        default:
          value.push_back(escaped);
          break;
      }
    } else {
      value.push_back(ch);
    }
  }
  return false;
}

bool extractStringField(const std::string& line, const std::string& key, std::string& value) {
  size_t position = 0;
  if (!findJsonKey(line, key, position)) return false;
  return parseJsonStringAt(line, position, value);
}

bool extractNumberField(const std::string& line, const std::string& key, double& value) {
  size_t position = 0;
  if (!findJsonKey(line, key, position)) return false;
  const char* begin = line.c_str() + position;
  char* end = nullptr;
  double parsed = std::strtod(begin, &end);
  if (end == begin) return false;
  value = parsed;
  return true;
}

bool extractIntegerField(const std::string& line, const std::string& key, int64_t& value) {
  size_t position = 0;
  if (!findJsonKey(line, key, position)) return false;
  const char* begin = line.c_str() + position;
  char* end = nullptr;
  long long parsed = std::strtoll(begin, &end, 10);
  if (end == begin) return false;
  value = static_cast<int64_t>(parsed);
  return true;
}

}  // namespace

bool readJsonlPointLine(const std::string& line, Point& point, std::string* error) {
  size_t first_nonspace = 0;
  while (first_nonspace < line.size() &&
         std::isspace(static_cast<unsigned char>(line[first_nonspace]))) {
    ++first_nonspace;
  }
  if (first_nonspace == line.size()) return true;

  if (!extractStringField(line, "point_id", point.id)) {
    if (error != nullptr) *error = "missing point_id";
    return false;
  }

  double angle = 0.0;
  if (!extractNumberField(line, "angle_deg", angle) &&
      !extractNumberField(line, "angle", angle)) {
    if (error != nullptr) *error = "missing angle_deg";
    return false;
  }
  point.angle_deg = angle;

  double radius = 0.0;
  extractNumberField(line, "radius_mm", radius) || extractNumberField(line, "radius", radius);
  point.radius_mm = radius;

  int64_t numeric_id = 0;
  if (extractIntegerField(line, "numeric_id", numeric_id)) {
    point.source_index = static_cast<uint64_t>(numeric_id);
  }
  return true;
}

}  // namespace sectorledger
