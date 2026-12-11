#pragma once

#include <cstdint>
#include <cstdio>
#include <functional>
#include <memory>
#include <optional>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

namespace nightwatch {

inline constexpr std::string_view kSpecSchema = "nightwatch-fixed-width-spec/v1";
inline constexpr std::string_view kProcessSummarySchema = "nightwatch-process-summary/v1";
inline constexpr std::string_view kReconcileSchema = "nightwatch-field-diff/v1";
inline constexpr std::string_view kLayoutSchema = "nightwatch-column-layout/v1";
inline constexpr std::string_view kReaderVersion = "nightwatch-fixed-width-reader/v1";
inline constexpr std::string_view kEngineVersion = "nightarchive-core/1.0.0";

enum class FieldType { UInt, Int, Decimal, Text };
enum class DecimalStyle { Preserve, Plain, Scientific, Auto };
enum class Alignment { Left, Right };

struct FieldSpec {
  std::string name;
  std::size_t start = 0;
  std::size_t width = 0;
  FieldType type = FieldType::Text;
  DecimalStyle style = DecimalStyle::Preserve;
  Alignment alignment = Alignment::Left;

  std::size_t end() const { return start + width - 1; }
  std::size_t offset() const { return start - 1; }
};

struct GradeSpec {
  std::string label;
  std::string upper_text;
};

struct FormatSpec {
  std::string schema;
  std::string spec_id;
  std::string platform_version;
  std::size_t line_width = 0;
  bool allow_crlf = true;
  bool allow_blank = false;
  std::vector<FieldSpec> fields;
  std::vector<GradeSpec> grades;
  std::string source_path;
  std::string source_sha256;

  const FieldSpec& field(std::string_view name) const;
  std::size_t field_index(std::string_view name) const;
  std::string normalized_layout() const;
};

struct DecimalValue {
  bool negative = false;
  bool zero = true;
  std::string digits;
  long long fraction_digits = 0;
  long long exponent = 0;
  std::string lexeme;
};

bool parse_decimal(std::string_view text, DecimalValue& value, std::string& error,
                   bool keep_lexeme = true);
std::string format_decimal(const DecimalValue& value, DecimalStyle style,
                           std::size_t field_width);
int compare_decimal_magnitude(const DecimalValue& left, const DecimalValue& right);
bool decimal_greater_than(const DecimalValue& left, const DecimalValue& right);

struct Counters {
  std::uint64_t records = 0;
  std::uint64_t detected_rows = 0;
  std::uint64_t detection_sum = 0;
  std::uint64_t first_observed_at = 0;
  std::uint64_t last_observed_at = 0;
  std::vector<std::uint64_t> grade_counts;

  void merge(const Counters& other);
};

struct ViewCounters {
  std::uint64_t view_id = 0;
  Counters counters;
};

struct ProcessOptions {
  std::string input_path;
  std::string spec_path;
  std::string output_path;
  std::string summary_path;
  std::string diff_path;
  std::string expected_path;
  std::string engine = "fast";
  std::size_t chunk_size = 1u << 20;
  bool write_summary = true;
  bool write_diff = false;
};

struct ProcessResult {
  std::uint64_t lines = 0;
  std::uint64_t fields = 0;
  std::uint64_t views = 0;
  Counters totals;
  std::string input_sha256;
  std::string output_sha256;
  std::string spec_sha256;
  std::uint64_t elapsed_ns = 0;
  std::uint64_t peak_rss_kib = 0;
};

struct ReconcileResult {
  std::uint64_t lines = 0;
  std::uint64_t differences = 0;
  std::uint64_t compared_fields = 0;
  std::vector<std::uint64_t> per_field_differences;
};

struct StreamLine {
  std::string_view bytes;
  std::uint64_t number = 0;
};

class LineReader {
 public:
  LineReader(const std::string& path, std::size_t chunk_size);
  ~LineReader();
  LineReader(const LineReader&) = delete;
  LineReader& operator=(const LineReader&) = delete;

  bool next(StreamLine& line);
  const std::string& sha256() const { return sha256_; }
  std::uint64_t bytes_read() const { return bytes_read_; }

 private:
  int fd_ = -1;
  std::vector<char> buffer_;
  std::string line_;
  std::size_t position_ = 0;
  std::size_t available_ = 0;
  bool eof_ = false;
  bool pending_final_line_ = false;
  std::uint64_t line_number_ = 0;
  std::uint64_t bytes_read_ = 0;
  std::string sha256_;
  void* hash_state_ = nullptr;
};

class BufferedSink {
 public:
  explicit BufferedSink(const std::string& path,
                        std::size_t buffer_size = 1u << 20,
                        bool compute_sha256 = true);
  ~BufferedSink();
  BufferedSink(const BufferedSink&) = delete;
  BufferedSink& operator=(const BufferedSink&) = delete;

  void write(std::string_view bytes);
  void flush();
  void close();
  const std::string& sha256() const { return sha256_; }
  const std::string& path() const { return path_; }

 private:
  std::string path_;
  int fd_ = -1;
  std::vector<char> buffer_;
  std::size_t used_ = 0;
  std::string sha256_;
  void* hash_state_ = nullptr;
  bool closed_ = false;
};

FormatSpec load_spec(const std::string& path);
std::string sha256_file(const std::string& path);
std::string sha256_string(std::string_view bytes);
std::uint64_t peak_rss_kib();

ProcessResult process_file(const ProcessOptions& options);
ReconcileResult reconcile_files(const FormatSpec& spec, const std::string& expected_path,
                                const std::string& actual_path, const std::string& diff_path,
                                const std::string& summary_path, std::size_t chunk_size);

struct BenchOptions {
  std::string spec_path;
  std::string input_path;
  std::size_t warmup_lines = 2048;
  std::size_t repeats = 3;
  std::size_t chunk_size = 1u << 20;
};

struct BenchRun {
  std::uint64_t lines = 0;
  double fast_seconds = 0;
  double reference_seconds = 0;
  double fast_p95_ns = 0;
  double fast_max_ns = 0;
  double fast_cpu_p95_ns = 0;
  double fast_cpu_max_ns = 0;
  double fast_batch_p95_ns = 0;
  double fast_batch_max_ns = 0;
  double reference_p95_ns = 0;
  double reference_max_ns = 0;
  double reference_cpu_p95_ns = 0;
  double reference_cpu_max_ns = 0;
  double reference_batch_p95_ns = 0;
  double reference_batch_max_ns = 0;
  double throughput_ratio = 0;
  double p95_ratio = 0;
  double max_ratio = 0;
  double cpu_p95_ratio = 0;
  double cpu_max_ratio = 0;
  double batch_p95_ratio = 0;
  double batch_max_ratio = 0;
  std::string fast_digest;
  std::string reference_digest;
  bool output_match = false;
};

struct BenchReport {
  std::uint64_t lines = 0;
  std::uint64_t repeats = 0;
  BenchRun median;
  std::vector<BenchRun> runs;
  std::uint64_t peak_rss_kib = 0;
};

BenchReport run_bench(const BenchOptions& options);
std::string bench_report_json(const BenchReport& report, const FormatSpec& spec);

std::string json_escape(std::string_view text);
std::string hex_string(std::string_view bytes);

}  // namespace nightwatch
