#pragma once

#include <cstdint>
#include <cstring>
#include <exception>
#include <stdexcept>
#include <string>
#include <vector>

namespace segmentledger {

inline constexpr uint32_t kMagic = 0x31524C53u;  // Little-endian bytes: "SLR1"
inline constexpr size_t kRecordSize = 28;
inline constexpr int kLoadScale = 1000;

class SegmentLedgerError : public std::runtime_error {
 public:
  SegmentLedgerError(std::string code, std::string message)
      : std::runtime_error(std::move(message)), code_(std::move(code)) {}
  const std::string& code() const noexcept { return code_; }

 private:
  std::string code_;
};

struct Record {
  uint32_t magic = kMagic;
  uint32_t ply_id = 0;
  uint16_t channel = 0;
  uint16_t step_no = 0;
  int64_t load_milli = 0;
  uint32_t segment_code = 0;
  uint32_t reserved = 0;
};

struct Location {
  std::string batch_id;
  std::string path;
  uint64_t batch_sequence = 0;
  uint64_t global_record_index = 0;
  uint64_t record_index = 0;
  uint64_t byte_offset = 0;
  bool valid = false;
};

struct SegmentDeclaration {
  uint32_t code = 0;
  std::string name;
  std::string kind = "normal";
  size_t declaration_index = 0;
};

struct Declaration {
  std::string schema = "segment-ledger-declaration/v1";
  std::string batch_set_id;
  std::string record_format = "SLR1";
  uint32_t record_size = kRecordSize;
  int64_t load_scale = kLoadScale;
  std::string sort_rule = "declaration";
  std::string source_path;
  std::vector<SegmentDeclaration> segments;
};

struct BatchInput {
  std::string id;
  std::string path;
  uint64_t expected_records = 0;
};

struct Manifest {
  std::string schema;
  std::string batch_set_id;
  std::string declaration_path;
  std::string source_path;
  std::vector<BatchInput> batches;
};

struct BatchStat {
  std::string id;
  std::string path;
  uint64_t sequence = 0;
  uint64_t records = 0;
  uint64_t bytes = 0;
  uint64_t elapsed_ns = 0;
  uint64_t rss_kib = 0;
};

struct SegmentAccumulator {
  SegmentDeclaration declaration;
  __int128 total_milli = 0;
  uint64_t count = 0;
  uint64_t batch_count = 0;
  uint64_t last_batch_sequence = 0;
  bool has_last_batch = false;
  Location first_location;
  Location last_location;
};

uint64_t NowNanoseconds();
uint64_t ReadPeakRssKib();
uint64_t ReadCurrentRssKib();
uint32_t Crc32Ieee(const uint8_t* data, size_t length);

void PutUInt16LE(uint8_t* output, uint16_t value);
void PutUInt32LE(uint8_t* output, uint32_t value);
void PutInt64LE(uint8_t* output, int64_t value);
uint16_t GetUInt16LE(const uint8_t* input);
uint32_t GetUInt32LE(const uint8_t* input);
int64_t GetInt64LE(const uint8_t* input);

void EncodeRecord(const Record& record, uint8_t* output);
inline Record DecodeRecord(const uint8_t* input, uint64_t byte_offset) {
  uint32_t magic = 0;
  std::memcpy(&magic, input + 0, sizeof(magic));
  if (magic != kMagic) {
    throw SegmentLedgerError("BAD_RECORD_MAGIC",
                             "invalid SLR1 magic at byte offset " + std::to_string(byte_offset));
  }
  Record record;
  std::memcpy(&record.ply_id, input + 4, sizeof(record.ply_id));
  std::memcpy(&record.channel, input + 8, sizeof(record.channel));
  std::memcpy(&record.step_no, input + 10, sizeof(record.step_no));
  std::memcpy(&record.load_milli, input + 12, sizeof(record.load_milli));
  std::memcpy(&record.segment_code, input + 20, sizeof(record.segment_code));
  std::memcpy(&record.reserved, input + 24, sizeof(record.reserved));
  return record;
}

std::string Int128ToString(__int128 value);
std::string FormatFixedMilli(__int128 total_milli);
std::string JsonEscape(const std::string& value);
std::string ReadFileToString(const std::string& path);
void WriteFileAtomic(const std::string& path, const std::string& contents);
void EnsureParentDirectory(const std::string& path);
std::string ResolveRelativePath(const std::string& base_file, const std::string& relative);

uint64_t PercentileNearestRank(std::vector<uint64_t> values, double percentile);
double MeanDouble(const std::vector<uint64_t>& values);

}  // namespace segmentledger
