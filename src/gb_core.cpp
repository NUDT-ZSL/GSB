#include "gb_core.hpp"

#include <algorithm>
#include <charconv>
#include <cerrno>
#include <chrono>
#include <cmath>
#include <cstdlib>
#include <cstring>
#include <limits>
#include <sstream>
#include <stdexcept>

namespace gb {

namespace {

constexpr char kReplacement[] = "\xEF\xBF\xBD";

enum class Utf8Probe {
  Valid,
  NeedMore,
  Invalid,
};

Utf8Probe probeUtf8(std::string_view text, std::size_t pos,
                    std::uint32_t& code_point, std::size_t& consumed) {
  if (pos >= text.size()) {
    return Utf8Probe::NeedMore;
  }
  const auto b0 = static_cast<unsigned char>(text[pos]);
  if (b0 <= 0x7F) {
    code_point = b0;
    consumed = 1;
    return Utf8Probe::Valid;
  }

  unsigned char lo = 0x80;
  unsigned char hi = 0xBF;
  if (b0 >= 0xC2 && b0 <= 0xDF) {
    consumed = 2;
  } else if (b0 >= 0xE0 && b0 <= 0xEF) {
    consumed = 3;
    if (b0 == 0xE0) {
      lo = 0xA0;
    } else if (b0 == 0xED) {
      hi = 0x9F;
    }
  } else if (b0 >= 0xF0 && b0 <= 0xF4) {
    consumed = 4;
    if (b0 == 0xF0) {
      lo = 0x90;
    } else if (b0 == 0xF4) {
      hi = 0x8F;
    }
  } else {
    return Utf8Probe::Invalid;
  }

  if (pos + consumed > text.size()) {
    return Utf8Probe::NeedMore;
  }
  const auto b1 = static_cast<unsigned char>(text[pos + 1]);
  if (b1 < lo || b1 > hi) {
    return Utf8Probe::Invalid;
  }
  for (std::size_t i = 2; i < consumed; ++i) {
    const auto bi = static_cast<unsigned char>(text[pos + i]);
    if (bi < 0x80 || bi > 0xBF) {
      return Utf8Probe::Invalid;
    }
  }

  if (consumed == 2) {
    code_point = static_cast<std::uint32_t>(b0 & 0x1F) << 6 |
                 static_cast<std::uint32_t>(b1 & 0x3F);
  } else if (consumed == 3) {
    code_point = static_cast<std::uint32_t>(b0 & 0x0F) << 12 |
                 static_cast<std::uint32_t>(b1 & 0x3F) << 6 |
                 static_cast<std::uint32_t>(text[pos + 2] & 0x3F);
  } else {
    code_point = static_cast<std::uint32_t>(b0 & 0x07) << 18 |
                 static_cast<std::uint32_t>(b1 & 0x3F) << 12 |
                 static_cast<std::uint32_t>(text[pos + 2] & 0x3F) << 6 |
                 static_cast<std::uint32_t>(text[pos + 3] & 0x3F);
  }
  return Utf8Probe::Valid;
}

std::size_t invalidUtf8Span(std::string_view text, std::size_t start) {
  std::size_t pos = start + 1;
  while (pos < text.size()) {
    std::uint32_t ignored_cp = 0;
    std::size_t ignored_len = 0;
    const auto probe = probeUtf8(text, pos, ignored_cp, ignored_len);
    if (probe == Utf8Probe::Valid || probe == Utf8Probe::NeedMore) {
      break;
    }
    ++pos;
  }
  return pos - start;
}

enum class GbProbe {
  Valid,
  NeedMore,
  Invalid,
};

GbProbe probeGb18030(std::string_view text, std::size_t pos,
                     std::size_t& consumed) {
  if (pos >= text.size()) {
    return GbProbe::NeedMore;
  }
  const auto b0 = static_cast<unsigned char>(text[pos]);
  if (b0 <= 0x7F) {
    consumed = 1;
    return GbProbe::Valid;
  }
  if (b0 < 0x81 || b0 > 0xFE) {
    return GbProbe::Invalid;
  }
  if (pos + 1 >= text.size()) {
    return GbProbe::NeedMore;
  }
  const auto b1 = static_cast<unsigned char>(text[pos + 1]);
  if ((b1 >= 0x40 && b1 <= 0xFE && b1 != 0x7F)) {
    consumed = 2;
    return GbProbe::Valid;
  }
  if (b1 >= 0x30 && b1 <= 0x39) {
    if (pos + 3 >= text.size()) {
      return GbProbe::NeedMore;
    }
    const auto b2 = static_cast<unsigned char>(text[pos + 2]);
    const auto b3 = static_cast<unsigned char>(text[pos + 3]);
    if (b2 >= 0x81 && b2 <= 0xFE && b3 >= 0x30 && b3 <= 0x39) {
      consumed = 4;
      return GbProbe::Valid;
    }
    return GbProbe::Invalid;
  }
  return GbProbe::Invalid;
}

struct EncodingTag {
  const char* text;
  Encoding encoding;
};

constexpr EncodingTag kTags[] = {
    {"gb18030", Encoding::Gb18030}, {"utf16le", Encoding::Utf16Le},
    {"utf16be", Encoding::Utf16Be}, {"latin1", Encoding::Latin1},
    {"utf8", Encoding::Utf8},       {"u16l", Encoding::Utf16Le},
    {"u16b", Encoding::Utf16Be},    {"u16e", Encoding::Utf16Be},
    {"ascii", Encoding::Ascii},     {"gbk", Encoding::Gb18030},
    {"gb", Encoding::Gb18030},      {"l1", Encoding::Latin1},
    {"u8", Encoding::Utf8},
};

bool matchTag(std::string_view field, Encoding& encoding, std::size_t& payload_start) {
  for (const auto& tag : kTags) {
    const std::size_t n = std::strlen(tag.text);
    if (field.size() >= n + 1 && field[n] == ':' &&
        field.substr(0, n) == tag.text) {
      encoding = tag.encoding;
      payload_start = n + 1;
      return true;
    }
  }
  return false;
}

bool parseUnsignedToken(std::string_view text, std::size_t start,
                        std::size_t& value) {
  if (start >= text.size()) {
    return false;
  }
  value = 0;
  std::size_t pos = start;
  while (pos < text.size() && text[pos] >= '0' && text[pos] <= '9') {
    value = value * 10 + static_cast<std::size_t>(text[pos] - '0');
    ++pos;
  }
  return pos > start;
}

void appendCategoryName(std::string& out, FailureCategory category) {
  out.append(categoryName(category));
}

std::uint64_t readRssValue(const char* key) {
  std::FILE* file = std::fopen("/proc/self/status", "r");
  if (file == nullptr) {
    return 0;
  }
  char line[256];
  std::uint64_t value = 0;
  const std::size_t key_len = std::strlen(key);
  while (std::fgets(line, sizeof(line), file) != nullptr) {
    if (std::strncmp(line, key, key_len) == 0 &&
        std::strncmp(line + key_len, ":", 1) == 0) {
      const char* p = line + key_len + 1;
      while (*p == ' ' || *p == '\t') {
        ++p;
      }
      value = std::strtoull(p, nullptr, 10) * 1024ULL;
      break;
    }
  }
  std::fclose(file);
  return value;
}

}  // namespace

void CategoryCounts::add(FailureCategory category) {
  switch (category) {
    case FailureCategory::InvalidByte:
      ++invalid_byte;
      break;
    case FailureCategory::Unconvertible:
      ++unconvertible;
      break;
    case FailureCategory::TruncatedSequence:
      ++truncated_sequence;
      break;
    case FailureCategory::FieldTooLong:
      ++field_too_long;
      break;
    case FailureCategory::FieldTooShort:
      ++field_too_short;
      break;
    case FailureCategory::EmptyFrame:
      ++empty_frame;
      break;
    case FailureCategory::TooFewFields:
      ++too_few_fields;
      break;
    case FailureCategory::TooManyFields:
      ++too_many_fields;
      break;
    case FailureCategory::UnknownEncoding:
      ++unknown_encoding;
      break;
  }
}

std::uint64_t CategoryCounts::total() const {
  return invalid_byte + unconvertible + truncated_sequence + field_too_long +
         field_too_short + empty_frame + too_few_fields + too_many_fields +
         unknown_encoding;
}

const char* encodingName(Encoding encoding) {
  switch (encoding) {
    case Encoding::Utf8:
      return "utf8";
    case Encoding::Latin1:
      return "latin1";
    case Encoding::Utf16Le:
      return "utf16le";
    case Encoding::Utf16Be:
      return "utf16be";
    case Encoding::Gb18030:
      return "gb18030";
    case Encoding::Ascii:
      return "ascii";
  }
  return "unknown";
}

const char* categoryName(FailureCategory category) {
  switch (category) {
    case FailureCategory::InvalidByte:
      return "invalid_byte";
    case FailureCategory::Unconvertible:
      return "unconvertible";
    case FailureCategory::TruncatedSequence:
      return "truncated_sequence";
    case FailureCategory::FieldTooLong:
      return "field_too_long";
    case FailureCategory::FieldTooShort:
      return "field_too_short";
    case FailureCategory::EmptyFrame:
      return "empty_frame";
    case FailureCategory::TooFewFields:
      return "too_few_fields";
    case FailureCategory::TooManyFields:
      return "too_many_fields";
    case FailureCategory::UnknownEncoding:
      return "unknown_encoding";
  }
  return "unknown";
}

std::string fieldName(std::size_t index) {
  static const char* kNames[] = {
      "batch_id",     "origin",       "bean_variety", "process",
      "moisture_pct", "cupping_note", "roast_level",  "grade",
      "lot_code",     "altitude_m",   "harvest_date", "farm",
      "region",       "country",      "screen_size",  "defects",
  };
  if (index < sizeof(kNames) / sizeof(kNames[0])) {
    return kNames[index];
  }
  char buffer[32];
  std::snprintf(buffer, sizeof(buffer), "field_%02zu", index);
  return buffer;
}

void appendUtf8CodePoint(std::string& out, std::uint32_t cp) {
  if (cp <= 0x7F) {
    out.push_back(static_cast<char>(cp));
  } else if (cp <= 0x7FF) {
    out.push_back(static_cast<char>(0xC0 | (cp >> 6)));
    out.push_back(static_cast<char>(0x80 | (cp & 0x3F)));
  } else if (cp <= 0xFFFF) {
    out.push_back(static_cast<char>(0xE0 | (cp >> 12)));
    out.push_back(static_cast<char>(0x80 | ((cp >> 6) & 0x3F)));
    out.push_back(static_cast<char>(0x80 | (cp & 0x3F)));
  } else {
    out.push_back(static_cast<char>(0xF0 | (cp >> 18)));
    out.push_back(static_cast<char>(0x80 | ((cp >> 12) & 0x3F)));
    out.push_back(static_cast<char>(0x80 | ((cp >> 6) & 0x3F)));
    out.push_back(static_cast<char>(0x80 | (cp & 0x3F)));
  }
}

bool decodeUtf8Strict(std::string_view text, std::uint32_t& code_point,
                      std::size_t& consumed) {
  return probeUtf8(text, 0, code_point, consumed) == Utf8Probe::Valid;
}

void appendTsvEscaped(std::string& out, std::string_view value) {
  for (const char raw_ch : value) {
    const auto c = static_cast<unsigned char>(raw_ch);
    switch (c) {
      case '\\':
        out.append("\\\\");
        break;
      case '\t':
        out.append("\\t");
        break;
      case '\n':
        out.append("\\n");
        break;
      case '\r':
        out.append("\\r");
        break;
      case '\0':
        out.append("\\0");
        break;
      default:
        if (c < 0x20 || c == 0x7F) {
          char hex[5];
          std::snprintf(hex, sizeof(hex), "\\x%02x", c);
          out.append(hex);
        } else {
          out.push_back(raw_ch);
        }
        break;
    }
  }
}

void appendUnsigned(std::string& out, std::uint64_t value) {
  char buffer[24];
  const auto result =
      std::to_chars(buffer, buffer + sizeof(buffer), value, 10);
  out.append(buffer, result.ptr);
}

void appendRate(std::string& out, std::uint64_t numerator,
                std::uint64_t denominator) {
  if (denominator == 0) {
    out.push_back('0');
    return;
  }
  char buffer[64];
  const double rate =
      static_cast<double>(numerator) / static_cast<double>(denominator);
  std::snprintf(buffer, sizeof(buffer), "%.6f", rate);
  out.append(buffer);
}

Decoder::Decoder() : gb18030_(iconv_open("UTF-8", "GB18030")) {}

Decoder::~Decoder() {
  if (gb18030_ != reinterpret_cast<iconv_t>(-1)) {
    iconv_close(gb18030_);
  }
}

void Decoder::decodeUtf8(std::string_view raw, bool cut,
                         DecodedField& result) {
  std::size_t pos = 0;
  while (pos < raw.size()) {
    std::uint32_t cp = 0;
    std::size_t consumed = 0;
    const auto probe = probeUtf8(raw, pos, cp, consumed);
    if (probe == Utf8Probe::Valid) {
      result.utf8.append(raw.data() + pos, consumed);
      pos += consumed;
      continue;
    }
    if (probe == Utf8Probe::NeedMore) {
      if (cut) {
        break;
      }
      result.failures.push_back(
          {pos, raw.size() - pos, FailureCategory::TruncatedSequence});
      result.utf8.append(kReplacement);
      break;
    }

    const std::size_t span = invalidUtf8Span(raw, pos);
    result.failures.push_back({pos, span, FailureCategory::InvalidByte});
    result.utf8.append(kReplacement);
    pos += span;
  }
}

void Decoder::decodeUtf16(std::string_view raw, bool big_endian, bool cut,
                          DecodedField& result) {
  std::size_t pos = 0;
  if (raw.size() >= 2) {
    const auto b0 = static_cast<unsigned char>(raw[0]);
    const auto b1 = static_cast<unsigned char>(raw[1]);
    if ((big_endian && b0 == 0xFE && b1 == 0xFF) ||
        (!big_endian && b0 == 0xFF && b1 == 0xFE)) {
      pos = 2;
    }
  }

  auto unitAt = [&](std::size_t offset) -> std::uint16_t {
    const auto a = static_cast<std::uint16_t>(
        static_cast<unsigned char>(raw[offset]));
    const auto b = static_cast<std::uint16_t>(
        static_cast<unsigned char>(raw[offset + 1]));
    return big_endian ? static_cast<std::uint16_t>((a << 8) | b)
                      : static_cast<std::uint16_t>((b << 8) | a);
  };

  while (pos < raw.size()) {
    if (pos + 2 > raw.size()) {
      result.failures.push_back(
          {pos, raw.size() - pos, FailureCategory::TruncatedSequence});
      result.utf8.append(kReplacement);
      break;
    }
    const std::uint16_t u0 = unitAt(pos);
    if (u0 >= 0xD800 && u0 <= 0xDBFF) {
      if (pos + 4 > raw.size()) {
        if (cut) {
          break;
        }
        result.failures.push_back({pos, 2, FailureCategory::Unconvertible});
        result.utf8.append(kReplacement);
        pos += 2;
        continue;
      }
      const std::uint16_t u1 = unitAt(pos + 2);
      if (u1 >= 0xDC00 && u1 <= 0xDFFF) {
        const std::uint32_t cp =
            0x10000U + ((static_cast<std::uint32_t>(u0) - 0xD800U) << 10) +
            (static_cast<std::uint32_t>(u1) - 0xDC00U);
        appendUtf8CodePoint(result.utf8, cp);
        pos += 4;
        continue;
      }
      result.failures.push_back({pos, 2, FailureCategory::Unconvertible});
      result.utf8.append(kReplacement);
      pos += 2;
      continue;
    }
    if (u0 >= 0xDC00 && u0 <= 0xDFFF) {
      result.failures.push_back({pos, 2, FailureCategory::Unconvertible});
      result.utf8.append(kReplacement);
      pos += 2;
      continue;
    }
    appendUtf8CodePoint(result.utf8, u0);
    pos += 2;
  }
}

void Decoder::decodeGb18030(std::string_view raw, bool cut,
                              DecodedField& result) {
  if (gb18030_ == reinterpret_cast<iconv_t>(-1)) {
    result.failures.push_back(
        {0, raw.size(), FailureCategory::UnknownEncoding});
    result.utf8.append(kReplacement);
    return;
  }
  iconv(gb18030_, nullptr, nullptr, nullptr, nullptr);

  std::size_t pos = 0;
  while (pos < raw.size()) {
    std::size_t run_end = pos;
    while (run_end < raw.size()) {
      std::size_t consumed = 0;
      if (probeGb18030(raw, run_end, consumed) != GbProbe::Valid) {
        break;
      }
      run_end += consumed;
    }

    if (run_end == pos) {
      std::size_t consumed = 0;
      const auto probe = probeGb18030(raw, pos, consumed);
      if (probe == GbProbe::NeedMore) {
        if (!cut) {
          result.failures.push_back(
              {pos, raw.size() - pos, FailureCategory::TruncatedSequence});
          result.utf8.append(kReplacement);
        }
        break;
      }
      std::size_t span_end = pos + 1;
      while (span_end < raw.size()) {
        std::size_t ignored = 0;
        if (probeGb18030(raw, span_end, ignored) != GbProbe::Invalid) {
          break;
        }
        ++span_end;
      }
      result.failures.push_back(
          {pos, span_end - pos, FailureCategory::InvalidByte});
      result.utf8.append(kReplacement);
      pos = span_end;
      continue;
    }

    std::size_t absolute = pos;
    std::size_t remaining = run_end - pos;
    char output_buffer[8192];
    while (remaining > 0) {
      char* input = const_cast<char*>(raw.data() + absolute);
      char* output = output_buffer;
      std::size_t output_left = sizeof(output_buffer);
      const std::size_t rc = iconv(gb18030_, &input, &remaining, &output,
                                   &output_left);
      result.utf8.append(output_buffer,
                         sizeof(output_buffer) - output_left);
      absolute = static_cast<std::size_t>(input - raw.data());
      if (rc == 0) {
        break;
      }
      if (errno == E2BIG) {
        continue;
      }
      if (errno == EILSEQ) {
        std::size_t bad_len = 0;
        if (probeGb18030(raw, absolute, bad_len) == GbProbe::Valid) {
          result.failures.push_back(
              {absolute, bad_len, FailureCategory::Unconvertible});
          result.utf8.append(kReplacement);
          absolute += bad_len;
          remaining = run_end - absolute;
          iconv(gb18030_, nullptr, nullptr, nullptr, nullptr);
          continue;
        }
        result.failures.push_back(
            {absolute, run_end - absolute, FailureCategory::Unconvertible});
        result.utf8.append(kReplacement);
        absolute = run_end;
        remaining = 0;
        iconv(gb18030_, nullptr, nullptr, nullptr, nullptr);
        continue;
      }
      if (errno == EINVAL) {
        if (!cut) {
          result.failures.push_back(
              {absolute, raw.size() - absolute,
               FailureCategory::TruncatedSequence});
          result.utf8.append(kReplacement);
        }
        break;
      }
      result.failures.push_back(
          {absolute, run_end - absolute, FailureCategory::Unconvertible});
      result.utf8.append(kReplacement);
      absolute = run_end;
      remaining = 0;
      iconv(gb18030_, nullptr, nullptr, nullptr, nullptr);
    }
    pos = std::max(run_end, absolute);
  }
}

void Decoder::decode(const ParsedField& field, DecodedField& result) {
  result.utf8.clear();
  result.failures.clear();
  const bool cut = field.total_bytes > field.bytes.size();
  if (field.total_bytes < kMinFieldBytes) {
    result.failures.push_back(
        {0, field.total_bytes, FailureCategory::FieldTooShort});
  }

  switch (field.encoding) {
    case Encoding::Utf8:
      decodeUtf8(field.bytes, cut, result);
      break;
    case Encoding::Latin1:
      for (const char ch : field.bytes) {
        appendUtf8CodePoint(result.utf8, static_cast<unsigned char>(ch));
      }
      break;
    case Encoding::Utf16Le:
      decodeUtf16(field.bytes, false, cut, result);
      break;
    case Encoding::Utf16Be:
      decodeUtf16(field.bytes, true, cut, result);
      break;
    case Encoding::Gb18030:
      decodeGb18030(field.bytes, cut, result);
      break;
    case Encoding::Ascii:
      for (std::size_t i = 0; i < field.bytes.size();) {
        const auto c = static_cast<unsigned char>(field.bytes[i]);
        if (c <= 0x7F) {
          result.utf8.push_back(field.bytes[i]);
          ++i;
          continue;
        }
        std::size_t end = i + 1;
        while (end < field.bytes.size() &&
               static_cast<unsigned char>(field.bytes[end]) > 0x7F) {
          ++end;
        }
        result.failures.push_back({i, end - i, FailureCategory::InvalidByte});
        result.utf8.append(kReplacement);
        i = end;
      }
      break;
  }

  if (cut) {
    result.failures.push_back(
        {kMaxFieldBytes, field.total_bytes - kMaxFieldBytes,
         FailureCategory::FieldTooLong});
    result.utf8.append(kReplacement);
  }
}

bool encodeUtf8ToLatin1(std::string_view text, std::string& out) {
  out.clear();
  std::size_t pos = 0;
  while (pos < text.size()) {
    std::uint32_t cp = 0;
    std::size_t consumed = 0;
    if (!decodeUtf8Strict(text.substr(pos), cp, consumed) || cp > 0xFF) {
      return false;
    }
    out.push_back(static_cast<char>(cp));
    pos += consumed;
  }
  return true;
}

bool encodeUtf8ToUtf16(std::string_view text, bool big_endian,
                       std::string& out) {
  out.clear();
  std::size_t pos = 0;
  auto emitUnit = [&](std::uint16_t unit) {
    const auto lo = static_cast<char>(unit & 0xFF);
    const auto hi = static_cast<char>((unit >> 8) & 0xFF);
    if (big_endian) {
      out.push_back(hi);
      out.push_back(lo);
    } else {
      out.push_back(lo);
      out.push_back(hi);
    }
  };
  while (pos < text.size()) {
    std::uint32_t cp = 0;
    std::size_t consumed = 0;
    if (!decodeUtf8Strict(text.substr(pos), cp, consumed)) {
      return false;
    }
    if (cp <= 0xFFFF) {
      emitUnit(static_cast<std::uint16_t>(cp));
    } else {
      const std::uint32_t v = cp - 0x10000U;
      emitUnit(static_cast<std::uint16_t>(0xD800U + (v >> 10)));
      emitUnit(static_cast<std::uint16_t>(0xDC00U + (v & 0x3FFU)));
    }
    pos += consumed;
  }
  return true;
}

bool encodeUtf8ToGb18030(std::string_view text, std::string& out) {
  out.clear();
  iconv_t cd = iconv_open("GB18030", "UTF-8");
  if (cd == reinterpret_cast<iconv_t>(-1)) {
    return false;
  }
  std::size_t remaining = text.size();
  char* input = const_cast<char*>(text.data());
  std::vector<char> buffer(8192);
  bool ok = true;
  while (remaining > 0) {
    char* output = buffer.data();
    std::size_t output_left = buffer.size();
    const std::size_t rc = iconv(cd, &input, &remaining, &output, &output_left);
    out.append(buffer.data(), buffer.size() - output_left);
    if (rc != 0) {
      if (errno != E2BIG) {
        ok = false;
        break;
      }
    }
  }
  iconv_close(cd);
  return ok;
}

BufferedWriter::BufferedWriter(std::FILE* file, std::size_t capacity)
    : file_(file), buffer_(capacity) {}

BufferedWriter::~BufferedWriter() {
  if (used_ > 0 && file_ != nullptr) {
    std::fwrite(buffer_.data(), 1, used_, file_);
  }
}

void BufferedWriter::append(std::string_view data) {
  if (data.empty()) {
    return;
  }
  if (used_ + data.size() > buffer_.size()) {
    flush();
  }
  if (data.size() > buffer_.size()) {
    const std::size_t written =
        std::fwrite(data.data(), 1, data.size(), file_);
    if (written != data.size()) {
      throw std::runtime_error("output write failed");
    }
    bytes_written_ += written;
    return;
  }
  std::memcpy(buffer_.data() + used_, data.data(), data.size());
  used_ += data.size();
}

bool BufferedWriter::flush() {
  if (used_ > 0) {
    const std::size_t written =
        std::fwrite(buffer_.data(), 1, used_, file_);
    if (written != used_) {
      used_ = 0;
      return false;
    }
    bytes_written_ += written;
    used_ = 0;
  }
  return std::fflush(file_) == 0;
}

LineReader::LineReader(std::FILE* file, std::size_t capacity)
    : file_(file), buffer_(capacity) {}

bool LineReader::next(std::string& line) {
  line.clear();
  bool received = false;
  for (;;) {
    if (begin_ == end_) {
      if (eof_) {
        return received;
      }
      const std::size_t n =
          std::fread(buffer_.data(), 1, buffer_.size(), file_);
      bytes_consumed_ += n;
      begin_ = 0;
      end_ = n;
      if (n == 0) {
        eof_ = true;
        return received;
      }
    }

    const char* data = buffer_.data() + begin_;
    const std::size_t available = end_ - begin_;
    const char* newline = static_cast<const char*>(
        std::memchr(data, '\n', available));
    if (newline != nullptr) {
      const std::size_t taken = static_cast<std::size_t>(newline - data);
      line.append(data, taken);
      begin_ += taken + 1;
      if (!line.empty() && line.back() == '\r') {
        line.pop_back();
      }
      return true;
    }
    line.append(data, available);
    begin_ = end_;
    received = true;
  }
}

void parseLine(std::string_view line, ParsedLine& parsed) {
  parsed.fields.clear();
  parsed.encoded_length = line.size();
  if (line.empty()) {
    return;
  }
  parsed.fields.reserve(kMaxFields);

  std::size_t pos = 0;
  for (;;) {
    ParsedField field;
    std::size_t payload_start = pos;
    std::size_t tag_end = 0;
    if (matchTag(line.substr(pos), field.encoding, tag_end)) {
      field.tagged = true;
      payload_start = pos + tag_end;
    } else {
      field.encoding = Encoding::Utf8;
    }
    field.bytes.reserve(std::min(kMaxFieldBytes, line.size() - payload_start));

    std::size_t i = payload_start;
    bool ended_by_delimiter = false;
    auto emit = [&](unsigned char byte) {
      if (field.bytes.size() < kMaxFieldBytes) {
        field.bytes.push_back(static_cast<char>(byte));
      }
      ++field.total_bytes;
    };

    while (i < line.size()) {
      const char ch = line[i];
      if (ch == '|') {
        ++i;
        ended_by_delimiter = true;
        break;
      }
      if (ch == '\\' && i + 1 < line.size()) {
        const char escaped = line[i + 1];
        unsigned char replacement = 0;
        bool recognized = true;
        switch (escaped) {
          case '\\':
            replacement = '\\';
            break;
          case '|':
            replacement = '|';
            break;
          case 'n':
            replacement = '\n';
            break;
          case 'r':
            replacement = '\r';
            break;
          case 't':
            replacement = '\t';
            break;
          default:
            recognized = false;
            break;
        }
        if (recognized) {
          emit(replacement);
          i += 2;
          continue;
        }
      }
      emit(static_cast<unsigned char>(ch));
      ++i;
    }

    parsed.fields.push_back(std::move(field));
    pos = i;
    if (!ended_by_delimiter) {
      break;
    }
    if (pos == line.size()) {
      ParsedField trailing;
      trailing.total_bytes = 0;
      parsed.fields.push_back(std::move(trailing));
      break;
    }
  }
}

void LatencyHistogram::add(double microseconds) {
  ++count_;
  max_us_ = std::max(max_us_, microseconds);
  const double rounded = std::ceil(microseconds);
  if (rounded < 0.0) {
    buckets_[0]++;
  } else {
    const auto index = static_cast<std::size_t>(rounded);
    if (index < buckets_.size()) {
      buckets_[index]++;
    } else {
      ++overflow_;
    }
  }
}

double LatencyHistogram::percentile(double fraction) const {
  if (count_ == 0) {
    return 0.0;
  }
  fraction = std::max(0.0, std::min(1.0, fraction));
  const auto rank = static_cast<std::uint64_t>(
      std::ceil(fraction * static_cast<double>(count_)));
  std::uint64_t seen = 0;
  for (std::size_t i = 0; i < buckets_.size(); ++i) {
    seen += buckets_[i];
    if (seen >= rank) {
      return static_cast<double>(i * kBucketMicros);
    }
  }
  return max_us_;
}

std::uint64_t currentPeakRssBytes() {
  return readRssValue("VmHWM");
}

std::uint64_t currentRssBytes() {
  return readRssValue("VmRSS");
}

}  // namespace gb
