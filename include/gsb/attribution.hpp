// Shared result types and canonical integrity checksum used by every kernel
// implementation and by the benchmark driver.
#pragma once

#include <cstdint>
#include <span>
#include <string>
#include <string_view>
#include <vector>

namespace gsb {

// One frame's attribution result. All variable fields are owned byte strings
// (notes are opaque bytes; callers may treat them as UTF-8/ASCII text).
struct AttributionRecord {
  uint32_t seq = 0;
  uint32_t offset = 0;      // byte offset of the frame in the source stream
  uint32_t frame_len = 0;  // total frame bytes
  std::string category;
  std::string batch;
  std::string spectrum;
  std::string note;
  uint64_t timestamp_ns = 0;
  int64_t weight_g = 0;
};

struct CategorySummary {
  std::string category;
  uint64_t frame_count = 0;
  int64_t weight_g_sum = 0;
};

// FNV-1a 64-bit canonical checksum. The byte sequence is identical to the
// Python independent checker (tools/reference_check.py):
//   for each record in the supplied order:
//     mix u32le(seq), u64le(timestamp_ns), i64le(weight_g)
//     for each string in {category,batch,spectrum,note}:
//       mix u32le(byte_length) followed by the raw bytes
class CanonicalChecksum {
 public:
  CanonicalChecksum() : hash_(0xcbf29ce484222325ULL) {}

  void UpdateBytes(const uint8_t* data, size_t len) {
    for (size_t i = 0; i < len; ++i) {
      hash_ ^= data[i];
      hash_ *= 0x100000001b3ULL;
    }
  }

  void UpdateU32(uint32_t value) {
    uint8_t buf[4];
    for (int i = 0; i < 4; ++i) buf[i] = static_cast<uint8_t>((value >> (8 * i)) & 0xff);
    UpdateBytes(buf, sizeof(buf));
  }

  void UpdateU64(uint64_t value) {
    uint8_t buf[8];
    for (int i = 0; i < 8; ++i) buf[i] = static_cast<uint8_t>((value >> (8 * i)) & 0xff);
    UpdateBytes(buf, sizeof(buf));
  }

  void UpdateString(std::string_view s) {
    UpdateU32(static_cast<uint32_t>(s.size()));
    UpdateBytes(reinterpret_cast<const uint8_t*>(s.data()), s.size());
  }

  void UpdateRecord(const AttributionRecord& r) {
    UpdateU32(r.seq);
    UpdateU64(r.timestamp_ns);
    UpdateU64(static_cast<uint64_t>(r.weight_g));
    UpdateString(r.category);
    UpdateString(r.batch);
    UpdateString(r.spectrum);
    UpdateString(r.note);
  }

  uint64_t value() const { return hash_; }
  std::string Hex() const;

 private:
  uint64_t hash_;
};

std::string HexEncode(std::span<const uint8_t> bytes);
std::string HexEncode(std::string_view bytes);
// Formats a 64-bit integer as 16 lowercase hex digits.
std::string ChecksumHex(uint64_t value);

// Stable TSV schema shared with the generator reference files:
//   seq  offset  frame_len  category  batch  spectrum
//   timestamp_ns  weight_g  note_hex
// The writer sorts records by seq and hex-encodes notes, so the file is
// byte-exact and independent of locale/encoding.
void WriteAttributionTsv(const std::string& path,
                         std::vector<AttributionRecord> records);

// Reads query keys (category<TAB>batch per line; blank lines ignored).
std::vector<std::pair<std::string, std::string>> ReadKeysFile(const std::string& path);

// Reads an entire binary file into memory. Throws std::runtime_error on failure.
std::vector<uint8_t> ReadFileBytes(const std::string& path);

// Reads VmHWM (peak resident set in KiB) from /proc/self/status; -1 if unavailable.
int64_t ReadPeakRssKb();

}  // namespace gsb
