#include "ocean/types.hpp"

#include <cerrno>
#include <cstdio>
#include <cstring>
#include <fstream>
#include <sstream>
#include <stdexcept>
#include <sys/resource.h>

namespace ocean {

std::string jsonQuote(std::string_view value) {
  std::string out;
  out.reserve(value.size() + 2);
  out.push_back('"');
  for (unsigned char c : value) {
    switch (c) {
      case '"': out += "\\\""; break;
      case '\\': out += "\\\\"; break;
      case '\b': out += "\\b"; break;
      case '\f': out += "\\f"; break;
      case '\n': out += "\\n"; break;
      case '\r': out += "\\r"; break;
      case '\t': out += "\\t"; break;
      default:
        if (c < 0x20) {
          char buffer[7];
          std::snprintf(buffer, sizeof(buffer), "\\u%04x", c);
          out += buffer;
        } else {
          out.push_back(static_cast<char>(c));
        }
    }
  }
  out.push_back('"');
  return out;
}

namespace {

int hexValue(char c) {
  if (c >= '0' && c <= '9') return c - '0';
  if (c >= 'a' && c <= 'f') return c - 'a' + 10;
  if (c >= 'A' && c <= 'F') return c - 'A' + 10;
  return -1;
}

void appendUtf8(std::string& out, uint32_t codepoint) {
  if (codepoint <= 0x7f) {
    out.push_back(static_cast<char>(codepoint));
  } else if (codepoint <= 0x7ff) {
    out.push_back(static_cast<char>(0xc0 | (codepoint >> 6)));
    out.push_back(static_cast<char>(0x80 | (codepoint & 0x3f)));
  } else if (codepoint <= 0xffff) {
    out.push_back(static_cast<char>(0xe0 | (codepoint >> 12)));
    out.push_back(static_cast<char>(0x80 | ((codepoint >> 6) & 0x3f)));
    out.push_back(static_cast<char>(0x80 | (codepoint & 0x3f)));
  } else {
    out.push_back(static_cast<char>(0xf0 | (codepoint >> 18)));
    out.push_back(static_cast<char>(0x80 | ((codepoint >> 12) & 0x3f)));
    out.push_back(static_cast<char>(0x80 | ((codepoint >> 6) & 0x3f)));
    out.push_back(static_cast<char>(0x80 | (codepoint & 0x3f)));
  }
}

uint32_t readUnicodeEscape(std::string_view raw, size_t& index) {
  if (index + 6 > raw.size() || raw[index] != '\\' || raw[index + 1] != 'u') {
    return 0;
  }
  uint32_t value = 0;
  for (int digit = 0; digit < 4; ++digit) {
    int nibble = hexValue(raw[index + 2 + digit]);
    if (nibble < 0) return 0;
    value = (value << 4) | static_cast<uint32_t>(nibble);
  }
  index += 6;
  if (value >= 0xd800 && value <= 0xdbff && index + 6 <= raw.size() &&
      raw[index] == '\\' && raw[index + 1] == 'u') {
    uint32_t low = 0;
    for (int digit = 0; digit < 4; ++digit) {
      int nibble = hexValue(raw[index + 2 + digit]);
      if (nibble < 0) return value;
      low = (low << 4) | static_cast<uint32_t>(nibble);
    }
    if (low >= 0xdc00 && low <= 0xdfff) {
      index += 6;
      return 0x10000 + ((value - 0xd800) << 10) + (low - 0xdc00);
    }
  }
  return value;
}

}  // namespace

std::string decodeJsonString(std::string_view raw_content) {
  std::string decoded;
  decoded.reserve(raw_content.size());
  for (size_t i = 0; i < raw_content.size();) {
    char c = raw_content[i];
    if (c != '\\') {
      decoded.push_back(c);
      ++i;
      continue;
    }
    if (i + 1 >= raw_content.size()) {
      decoded.push_back(c);
      ++i;
      continue;
    }
    char escape = raw_content[i + 1];
    switch (escape) {
      case '"': decoded.push_back('"'); i += 2; break;
      case '\\': decoded.push_back('\\'); i += 2; break;
      case '/': decoded.push_back('/'); i += 2; break;
      case 'b': decoded.push_back('\b'); i += 2; break;
      case 'f': decoded.push_back('\f'); i += 2; break;
      case 'n': decoded.push_back('\n'); i += 2; break;
      case 'r': decoded.push_back('\r'); i += 2; break;
      case 't': decoded.push_back('\t'); i += 2; break;
      case 'u': {
        size_t before = i;
        uint32_t codepoint = readUnicodeEscape(raw_content, i);
        if (i == before) {
          decoded.push_back(c);
          ++i;
        } else {
          appendUtf8(decoded, codepoint);
        }
        break;
      }
      default:
        decoded.push_back(escape);
        i += 2;
        break;
    }
  }
  return decoded;
}

std::string readFileBinary(const std::string& path) {
  std::ifstream input(path, std::ios::binary);
  if (!input) {
    throw std::runtime_error("cannot open input file: " + path + ": " + std::strerror(errno));
  }
  std::ostringstream buffer;
  buffer << input.rdbuf();
  if (!input.good() && !input.eof()) {
    throw std::runtime_error("cannot read input file: " + path);
  }
  return buffer.str();
}

bool writeFileBinary(const std::string& path, const std::string& data) {
  std::ofstream output(path, std::ios::binary | std::ios::trunc);
  if (!output) return false;
  output.write(data.data(), static_cast<std::streamsize>(data.size()));
  return static_cast<bool>(output);
}

uint64_t peakRssKb() {
  std::ifstream status("/proc/self/status");
  std::string line;
  while (status && std::getline(status, line)) {
    if (line.rfind("VmHWM:", 0) == 0) {
      unsigned long value = 0;
      if (std::sscanf(line.c_str(), "VmHWM: %lu kB", &value) == 1) {
        return static_cast<uint64_t>(value);
      }
    }
  }
  rusage usage{};
  if (getrusage(RUSAGE_SELF, &usage) != 0) return 0;
  return static_cast<uint64_t>(usage.ru_maxrss);
}

}  // namespace ocean
