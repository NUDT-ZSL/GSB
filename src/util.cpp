#include "segmentledger/model.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <chrono>
#include <cstdio>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <numeric>
#include <sys/stat.h>
#include <unistd.h>

namespace segmentledger {

namespace fs = std::filesystem;

uint64_t NowNanoseconds() {
  struct timespec ts {};
  clock_gettime(CLOCK_MONOTONIC, &ts);
  return static_cast<uint64_t>(ts.tv_sec) * 1'000'000'000ULL +
         static_cast<uint64_t>(ts.tv_nsec);
}

namespace {

uint64_t ReadStatusRss(const char* key) {
  std::ifstream input("/proc/self/status");
  std::string line;
  while (std::getline(input, line)) {
    if (line.rfind(key, 0) == 0) {
      size_t first = line.find_first_of("0123456789");
      if (first == std::string::npos) return 0;
      return std::strtoull(line.substr(first).c_str(), nullptr, 10);
    }
  }
  return 0;
}

}  // namespace

uint64_t ReadPeakRssKib() { return ReadStatusRss("VmHWM:"); }
uint64_t ReadCurrentRssKib() { return ReadStatusRss("VmRSS:"); }

uint32_t Crc32Ieee(const uint8_t* data, size_t length) {
  static std::array<uint32_t, 256> table{};
  static const bool initialized = [] {
    for (uint32_t i = 0; i < 256; ++i) {
      uint32_t value = i;
      for (int bit = 0; bit < 8; ++bit) {
        value = (value & 1U) ? (0xEDB88320U ^ (value >> 1)) : (value >> 1);
      }
      table[i] = value;
    }
    return true;
  }();
  (void)initialized;

  uint32_t crc = 0xFFFFFFFFU;
  for (size_t i = 0; i < length; ++i) {
    crc = table[(crc ^ data[i]) & 0xFFU] ^ (crc >> 8);
  }
  return crc ^ 0xFFFFFFFFU;
}

void PutUInt16LE(uint8_t* output, uint16_t value) {
  output[0] = static_cast<uint8_t>(value & 0xFFU);
  output[1] = static_cast<uint8_t>((value >> 8) & 0xFFU);
}

void PutUInt32LE(uint8_t* output, uint32_t value) {
  for (int i = 0; i < 4; ++i) {
    output[i] = static_cast<uint8_t>((value >> (8 * i)) & 0xFFU);
  }
}

void PutInt64LE(uint8_t* output, int64_t value) {
  uint64_t bits = static_cast<uint64_t>(value);
  for (int i = 0; i < 8; ++i) {
    output[i] = static_cast<uint8_t>((bits >> (8 * i)) & 0xFFU);
  }
}

uint16_t GetUInt16LE(const uint8_t* input) {
  return static_cast<uint16_t>(input[0] | (static_cast<uint16_t>(input[1]) << 8));
}

uint32_t GetUInt32LE(const uint8_t* input) {
  return static_cast<uint32_t>(input[0]) |
         (static_cast<uint32_t>(input[1]) << 8) |
         (static_cast<uint32_t>(input[2]) << 16) |
         (static_cast<uint32_t>(input[3]) << 24);
}

int64_t GetInt64LE(const uint8_t* input) {
  uint64_t bits = 0;
  for (int i = 0; i < 8; ++i) {
    bits |= static_cast<uint64_t>(input[i]) << (8 * i);
  }
  return static_cast<int64_t>(bits);
}

void EncodeRecord(const Record& record, uint8_t* output) {
  PutUInt32LE(output + 0, record.magic);
  PutUInt32LE(output + 4, record.ply_id);
  PutUInt16LE(output + 8, record.channel);
  PutUInt16LE(output + 10, record.step_no);
  PutInt64LE(output + 12, record.load_milli);
  PutUInt32LE(output + 20, record.segment_code);
  PutUInt32LE(output + 24, record.reserved);
}

std::string Int128ToString(__int128 value) {
  if (value == 0) return "0";
  bool negative = value < 0;
  unsigned __int128 magnitude = negative ? static_cast<unsigned __int128>(-(value + 1)) + 1
                                         : static_cast<unsigned __int128>(value);
  std::string digits;
  while (magnitude > 0) {
    digits.push_back(static_cast<char>('0' + magnitude % 10));
    magnitude /= 10;
  }
  if (negative) digits.push_back('-');
  std::reverse(digits.begin(), digits.end());
  return digits;
}

std::string FormatFixedMilli(__int128 total_milli) {
  bool negative = total_milli < 0;
  unsigned __int128 magnitude = negative
      ? static_cast<unsigned __int128>(-(total_milli + 1)) + 1
      : static_cast<unsigned __int128>(total_milli);
  unsigned __int128 whole = magnitude / 1000;
  unsigned fraction = static_cast<unsigned>(magnitude % 1000);
  std::string result = (negative ? "-" : "") + Int128ToString(static_cast<__int128>(whole));
  result.push_back('.');
  result.push_back(static_cast<char>('0' + (fraction / 100) % 10));
  result.push_back(static_cast<char>('0' + (fraction / 10) % 10));
  result.push_back(static_cast<char>('0' + fraction % 10));
  return result;
}

std::string JsonEscape(const std::string& value) {
  std::string output;
  output.reserve(value.size() + 8);
  for (char c : value) {
    switch (c) {
      case '"': output += "\\\""; break;
      case '\\': output += "\\\\"; break;
      case '\b': output += "\\b"; break;
      case '\f': output += "\\f"; break;
      case '\n': output += "\\n"; break;
      case '\r': output += "\\r"; break;
      case '\t': output += "\\t"; break;
      default:
        if (static_cast<unsigned char>(c) < 0x20) {
          char buffer[8];
          std::snprintf(buffer, sizeof(buffer), "\\u%04x", static_cast<unsigned char>(c));
          output += buffer;
        } else {
          output.push_back(c);
        }
    }
  }
  return output;
}

std::string ReadFileToString(const std::string& path) {
  std::ifstream input(path, std::ios::binary);
  if (!input) throw SegmentLedgerError("INPUT_OPEN_FAILED", "cannot open file: " + path);
  std::string contents((std::istreambuf_iterator<char>(input)), std::istreambuf_iterator<char>());
  if (input.bad()) throw SegmentLedgerError("INPUT_READ_FAILED", "cannot read file: " + path);
  return contents;
}

void EnsureParentDirectory(const std::string& path) {
  fs::path parent = fs::path(path).parent_path();
  std::error_code ec;
  if (!parent.empty()) fs::create_directories(parent, ec);
}

void WriteFileAtomic(const std::string& path, const std::string& contents) {
  EnsureParentDirectory(path);
  std::string temporary = path + ".tmp." + std::to_string(::getpid());
  {
    std::ofstream output(temporary, std::ios::binary | std::ios::trunc);
    if (!output) throw SegmentLedgerError("OUTPUT_OPEN_FAILED", "cannot write: " + temporary);
    output.write(contents.data(), static_cast<std::streamsize>(contents.size()));
    output.close();
    if (!output) throw SegmentLedgerError("OUTPUT_WRITE_FAILED", "cannot write: " + temporary);
  }
  if (std::rename(temporary.c_str(), path.c_str()) != 0) {
    ::unlink(temporary.c_str());
    throw SegmentLedgerError("OUTPUT_RENAME_FAILED", "cannot replace: " + path);
  }
}

std::string ResolveRelativePath(const std::string& base_file, const std::string& relative) {
  fs::path base(base_file);
  fs::path resolved = base.parent_path() / fs::path(relative);
  std::error_code ec;
  fs::path canonical = fs::weakly_canonical(resolved, ec);
  return ec ? resolved.string() : canonical.string();
}

uint64_t PercentileNearestRank(std::vector<uint64_t> values, double percentile) {
  if (values.empty()) return 0;
  std::sort(values.begin(), values.end());
  double rank = std::ceil(percentile * static_cast<double>(values.size()));
  size_t index = static_cast<size_t>(std::max(1.0, rank)) - 1;
  index = std::min(index, values.size() - 1);
  return values[index];
}

double MeanDouble(const std::vector<uint64_t>& values) {
  if (values.empty()) return 0.0;
  long double sum = 0;
  for (uint64_t value : values) sum += static_cast<long double>(value);
  return static_cast<double>(sum / static_cast<long double>(values.size()));
}

}  // namespace segmentledger
