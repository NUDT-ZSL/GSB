#include "birdstream/protocol.hpp"

#include <cstdio>
#include <cctype>

namespace birdstream {

const std::vector<std::string> kRequiredParams = {
    "species", "clip_id", "confidence", "station", "note"};

std::uint16_t crc16Ccitt(const char* data, std::size_t len) {
  std::uint16_t crc = 0xFFFF;
  for (std::size_t i = 0; i < len; ++i) {
    crc ^= static_cast<std::uint16_t>(static_cast<unsigned char>(data[i])) << 8;
    for (int bit = 0; bit < 8; ++bit) {
      if (crc & 0x8000) {
        crc = static_cast<std::uint16_t>((crc << 1) ^ 0x1021);
      } else {
        crc = static_cast<std::uint16_t>(crc << 1);
      }
    }
  }
  return crc;
}

std::vector<std::string> splitRaw(const std::string& line) {
  std::vector<std::string> parts;
  std::size_t start = 0;
  for (std::size_t i = 0; i < line.size(); ++i) {
    if (line[i] == '|') {
      parts.push_back(line.substr(start, i - start));
      start = i + 1;
    }
  }
  parts.push_back(line.substr(start));
  return parts;
}

bool unescapePayload(const std::string& raw, std::string& out) {
  out.clear();
  out.reserve(raw.size());
  for (std::size_t i = 0; i < raw.size(); ++i) {
    if (raw[i] != '\\') {
      out.push_back(raw[i]);
      continue;
    }
    if (i + 1 >= raw.size()) {
      return false;
    }
    char next = raw[++i];
    switch (next) {
      case 'n': out.push_back('\n'); break;
      case 't': out.push_back('\t'); break;
      case '"': out.push_back('"'); break;
      case '\\': out.push_back('\\'); break;
      case '|': out.push_back('|'); break;
      default: return false;
    }
  }
  return true;
}

bool isValidUtf8(const char* data, std::size_t len) {
  const auto* p = reinterpret_cast<const unsigned char*>(data);
  std::size_t i = 0;
  while (i < len) {
    unsigned char b0 = p[i];
    std::uint32_t cp = 0;
    int extra = 0;
    if (b0 <= 0x7F) {
      cp = b0;
      extra = 0;
    } else if ((b0 & 0xE0) == 0xC0) {
      cp = b0 & 0x1F;
      extra = 1;
      if (cp < 2) return false;  // 拒绝过长编码
    } else if ((b0 & 0xF0) == 0xE0) {
      cp = b0 & 0x0F;
      extra = 2;
    } else if ((b0 & 0xF8) == 0xF0) {
      cp = b0 & 0x07;
      extra = 3;
      if (cp > 4) return false;  // 超过 U+10FFFF
    } else {
      return false;
    }
    if (i + static_cast<std::size_t>(extra) >= len) return false;
    for (int k = 1; k <= extra; ++k) {
      if ((p[i + k] & 0xC0) != 0x80) return false;
      cp = (cp << 6) | (p[i + k] & 0x3F);
    }
    if (extra == 2 && (cp >= 0xD800 && cp <= 0xDFFF)) return false;  // 代理项
    i += static_cast<std::size_t>(extra) + 1;
  }
  return true;
}

bool parseHex4(const std::string& text, std::uint16_t& value) {
  if (text.size() != 4) return false;
  value = 0;
  for (char c : text) {
    int digit = -1;
    if (c >= '0' && c <= '9') digit = c - '0';
    else if (c >= 'a' && c <= 'f') digit = c - 'a' + 10;
    else if (c >= 'A' && c <= 'F') digit = c - 'A' + 10;
    else return false;
    value = static_cast<std::uint16_t>(value * 16 + digit);
  }
  return true;
}

std::string jsonEscape(const std::string& text) {
  std::string out;
  out.reserve(text.size() + 2);
  for (char c : text) {
    switch (c) {
      case '"': out += "\\\""; break;
      case '\\': out += "\\\\"; break;
      case '\n': out += "\\n"; break;
      case '\t': out += "\\t"; break;
      case '\r': out += "\\r"; break;
      default:
        if (static_cast<unsigned char>(c) < 0x20) {
          char buf[8];
          std::snprintf(buf, sizeof(buf), "\\u%04x",
                        static_cast<unsigned char>(c));
          out += buf;
        } else {
          out.push_back(c);
        }
    }
  }
  return out;
}

bool isValidConfidence(const std::string& text) {
  if (text.size() < 4 || text[text.size() - 3] != '.') return false;
  for (std::size_t i = 0; i + 3 < text.size(); ++i) {
    if (i == 0 && text[i] == '0' && text.size() != 4) return false;
    if (!std::isdigit(static_cast<unsigned char>(text[i]))) return false;
  }
  for (std::size_t i = text.size() - 2; i < text.size(); ++i) {
    if (!std::isdigit(static_cast<unsigned char>(text[i]))) return false;
  }
  // 数值范围 0.00–1.00
  double value = 0.0;
  try {
    value = std::stod(text);
  } catch (...) {
    return false;
  }
  return value >= 0.0 && value <= 1.0;
}

}  // namespace birdstream
