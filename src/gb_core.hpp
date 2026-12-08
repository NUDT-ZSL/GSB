#pragma once

#include <iconv.h>

#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <map>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

namespace gb {

constexpr std::size_t kMinFields = 2;
constexpr std::size_t kMaxFields = 64;
constexpr std::size_t kMinFieldBytes = 4;
constexpr std::size_t kMaxFieldBytes = 4096;

inline constexpr char kValuesHeader[] =
    "frame\tfield\tname\tencoding\tstatus\tvalue\n";
inline constexpr char kFailuresHeader[] =
    "frame\tfield\tname\tencoding\toffset\tlength\tcategory\n";
inline constexpr char kFramesHeader[] =
    "frame\tfield_count\tbatch_id\torigin\tstatus\tok_fields\tfailed_fields\t"
    "failure_count\n";
inline constexpr char kBatchesHeader[] =
    "origin\tbatch\tframes\ttrusted_frames\tfields_total\tfields_ok\t"
    "failed_fields\tfailures\tfield_success_rate\tframe_success_rate\t"
    "trusted\tinvalid_byte\tunconvertible\ttruncated_sequence\tfield_too_long\t"
    "field_too_short\tempty_frame\ttoo_few_fields\ttoo_many_fields\t"
    "unknown_encoding\n";
inline constexpr char kOriginsHeader[] =
    "origin\tbatches\tframes\ttrusted_frames\tfields_total\tfields_ok\t"
    "failed_fields\tfailures\tfield_success_rate\tframe_success_rate\t"
    "invalid_byte\tunconvertible\ttruncated_sequence\tfield_too_long\t"
    "field_too_short\tempty_frame\ttoo_few_fields\ttoo_many_fields\t"
    "unknown_encoding\n";

enum class Encoding {
  Utf8,
  Latin1,
  Utf16Le,
  Utf16Be,
  Gb18030,
  Ascii,
};

enum class FailureCategory {
  InvalidByte,
  Unconvertible,
  TruncatedSequence,
  FieldTooLong,
  FieldTooShort,
  EmptyFrame,
  TooFewFields,
  TooManyFields,
  UnknownEncoding,
};

struct Failure {
  std::size_t offset = 0;
  std::size_t length = 0;
  FailureCategory category = FailureCategory::InvalidByte;
};

struct CategoryCounts {
  std::uint64_t invalid_byte = 0;
  std::uint64_t unconvertible = 0;
  std::uint64_t truncated_sequence = 0;
  std::uint64_t field_too_long = 0;
  std::uint64_t field_too_short = 0;
  std::uint64_t empty_frame = 0;
  std::uint64_t too_few_fields = 0;
  std::uint64_t too_many_fields = 0;
  std::uint64_t unknown_encoding = 0;

  void add(FailureCategory category);
  std::uint64_t total() const;
};

struct BatchStats {
  std::string origin;
  std::string batch;
  std::uint64_t frames = 0;
  std::uint64_t trusted_frames = 0;
  std::uint64_t fields_total = 0;
  std::uint64_t fields_ok = 0;
  std::uint64_t failed_fields = 0;
  std::uint64_t failures = 0;
  CategoryCounts categories;
};

struct OriginStats {
  std::string origin;
  std::uint64_t batches = 0;
  std::uint64_t frames = 0;
  std::uint64_t trusted_frames = 0;
  std::uint64_t fields_total = 0;
  std::uint64_t fields_ok = 0;
  std::uint64_t failed_fields = 0;
  std::uint64_t failures = 0;
  CategoryCounts categories;
};

using BatchKey = std::pair<std::string, std::string>;
using BatchMap = std::map<BatchKey, BatchStats>;
using OriginMap = std::map<std::string, OriginStats>;

const char* encodingName(Encoding encoding);
const char* categoryName(FailureCategory category);
std::string fieldName(std::size_t index);

struct ParsedField {
  Encoding encoding = Encoding::Utf8;
  bool tagged = false;
  std::size_t total_bytes = 0;
  std::string bytes;
};

struct DecodedField {
  std::string utf8;
  std::vector<Failure> failures;

  bool ok() const { return failures.empty(); }
  std::uint64_t failureCount() const {
    return static_cast<std::uint64_t>(failures.size());
  }
};

class Decoder {
 public:
  Decoder();
  ~Decoder();
  Decoder(const Decoder&) = delete;
  Decoder& operator=(const Decoder&) = delete;

  void decode(const ParsedField& field, DecodedField& result);

 private:
  iconv_t gb18030_;

  void decodeUtf8(std::string_view raw, bool cut, DecodedField& result);
  void decodeUtf16(std::string_view raw, bool big_endian, bool cut,
                   DecodedField& result);
  void decodeGb18030(std::string_view raw, bool cut, DecodedField& result);
};

void appendUtf8CodePoint(std::string& out, std::uint32_t code_point);
void appendTsvEscaped(std::string& out, std::string_view value);
void appendUnsigned(std::string& out, std::uint64_t value);
void appendRate(std::string& out, std::uint64_t numerator,
                std::uint64_t denominator);
bool decodeUtf8Strict(std::string_view text, std::uint32_t& code_point,
                      std::size_t& consumed);
bool encodeUtf8ToLatin1(std::string_view text, std::string& out);
bool encodeUtf8ToUtf16(std::string_view text, bool big_endian, std::string& out);
bool encodeUtf8ToGb18030(std::string_view text, std::string& out);

class BufferedWriter {
 public:
  explicit BufferedWriter(std::FILE* file, std::size_t capacity = 1U << 20);
  ~BufferedWriter();
  BufferedWriter(const BufferedWriter&) = delete;
  BufferedWriter& operator=(const BufferedWriter&) = delete;

  void append(std::string_view data);
  void append(const char* data, std::size_t size) { append(std::string_view(data, size)); }
  bool flush();
  std::uint64_t bytesWritten() const { return bytes_written_; }

 private:
  std::FILE* file_;
  std::vector<char> buffer_;
  std::size_t used_ = 0;
  std::uint64_t bytes_written_ = 0;
};

class LineReader {
 public:
  explicit LineReader(std::FILE* file, std::size_t capacity = 1U << 20);

  bool next(std::string& line);
  std::uint64_t bytesConsumed() const { return bytes_consumed_; }

 private:
  std::FILE* file_;
  std::vector<char> buffer_;
  std::size_t begin_ = 0;
  std::size_t end_ = 0;
  std::uint64_t bytes_consumed_ = 0;
  bool eof_ = false;
};

struct ParsedLine {
  std::vector<ParsedField> fields;
  std::size_t encoded_length = 0;
};

void parseLine(std::string_view line, ParsedLine& parsed);

class LatencyHistogram {
 public:
  void add(double microseconds);
  double percentile(double fraction) const;
  std::uint64_t count() const { return count_; }
  double maxMicros() const { return max_us_; }

 private:
  static constexpr std::size_t kBucketMicros = 1;
  static constexpr std::size_t kBuckets = 10001;
  std::vector<std::uint64_t> buckets_ = std::vector<std::uint64_t>(kBuckets, 0);
  std::uint64_t overflow_ = 0;
  std::uint64_t count_ = 0;
  double max_us_ = 0.0;
};

std::uint64_t currentPeakRssBytes();
std::uint64_t currentRssBytes();

}  // namespace gb
