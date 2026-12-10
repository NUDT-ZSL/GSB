#include "energyledger/model.hpp"

#include <array>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <iomanip>
#include <sstream>

namespace energyledger {

uint64_t ReadPeakRssKib() {
  std::ifstream input("/proc/self/status");
  std::string line;
  while (std::getline(input, line)) {
    if (line.rfind("VmHWM:", 0) == 0) {
      size_t first = line.find_first_of("0123456789");
      if (first == std::string::npos) return 0;
      return static_cast<uint64_t>(std::strtoull(line.substr(first).c_str(), nullptr, 10));
    }
  }
  return 0;
}

std::string FormatDouble(double value, int digits) {
  if (!std::isfinite(value)) return "null";
  std::ostringstream output;
  output << std::fixed << std::setprecision(digits) << value;
  return output.str();
}

std::string JsonEscape(const std::string& value) {
  std::string output;
  output.reserve(value.size() + 8);
  for (char ch : value) {
    switch (ch) {
      case '"': output += "\\\""; break;
      case '\\': output += "\\\\"; break;
      case '\b': output += "\\b"; break;
      case '\f': output += "\\f"; break;
      case '\n': output += "\\n"; break;
      case '\r': output += "\\r"; break;
      case '\t': output += "\\t"; break;
      default:
        if (static_cast<unsigned char>(ch) < 0x20) {
          char buffer[8];
          std::snprintf(buffer, sizeof(buffer), "\\u%04x", static_cast<unsigned char>(ch));
          output += buffer;
        } else {
          output.push_back(ch);
        }
        break;
    }
  }
  return output;
}

}  // namespace energyledger
