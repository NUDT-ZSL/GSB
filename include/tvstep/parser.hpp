#pragma once

#include "tvstep/protocol.hpp"

#include <cstddef>
#include <cstdint>
#include <deque>
#include <functional>
#include <ostream>
#include <string>
#include <vector>

namespace tvstep {

enum class RejectCategory : std::uint8_t {
  header_length_conflict = 1,
  extension_block_error = 2,
  tail_truncated = 3,
};

const char* reject_category_name(RejectCategory category);

struct AcceptedRecord {
  std::uint64_t record_index = 0;
  std::uint64_t start_offset = 0;
  std::uint32_t record_length = 0;
  std::uint64_t record_sequence = 0;
  std::string device_id;
  std::uint32_t step_no = 0;
  std::int32_t load_rate_milli = 0;
  std::int32_t vacuum_milli_pa = 0;
  std::int32_t temperature_centi_c = 0;
  std::uint32_t hold_seconds = 0;
  std::uint32_t presence_mask = 0;
  std::uint32_t missing_mask = 0;
  std::vector<ExtensionField> extensions;
};

struct RejectedRecord {
  std::uint64_t record_index = 0;
  std::uint64_t start_offset = 0;
  std::uint32_t declared_length = 0;
  RejectCategory category = RejectCategory::header_length_conflict;
  std::string detail;
  std::string device_id;
  std::uint32_t step_no = 0;
};

struct RetransmitItem {
  std::uint64_t record_index = 0;
  std::uint64_t start_offset = 0;
  std::string device_id;
  std::uint32_t step_no = 0;
  std::vector<std::string> missing_fields;
  std::vector<std::string> conflicting_fields;
  std::string scope;
  std::string reason;
};

struct ParserOptions {
  std::size_t max_record_bytes = 16U << 20;
  std::size_t compact_threshold_bytes = 64U << 10;
};

struct FeedLatencySummary {
  std::uint64_t count = 0;
  std::uint64_t p50_ns = 0;
  std::uint64_t p95_ns = 0;
  std::uint64_t max_ns = 0;
  std::uint64_t total_ns = 0;
};

struct ParserSummary {
  std::uint64_t batch_bytes = 0;
  std::uint64_t record_candidates = 0;
  std::uint64_t accepted_records = 0;
  std::uint64_t rejected_records = 0;
  std::uint64_t rejected_header_length_conflict = 0;
  std::uint64_t rejected_extension_block_error = 0;
  std::uint64_t rejected_tail_truncated = 0;
  std::uint64_t accepted_with_missing_parameters = 0;
  std::uint64_t retransmit_entries = 0;
  std::uint64_t filler_bytes = 0;
  std::uint64_t extension_fields = 0;
  std::uint64_t empty_batch = 0;
  std::uint64_t padding_only = 0;
  std::uint64_t cross_chunk_records = 0;
  std::uint64_t accepted_digest = 0;
  std::uint64_t rejected_digest = 0;
};

class RecordSink {
 public:
  virtual ~RecordSink() = default;
  virtual void on_accept(const AcceptedRecord& record) = 0;
  virtual void on_reject(const RejectedRecord& record) = 0;
  virtual void on_retransmit(const RetransmitItem& item) = 0;
};

class StreamParser {
 public:
  explicit StreamParser(ParserOptions options = {});
  StreamParser(const StreamParser&) = delete;
  StreamParser& operator=(const StreamParser&) = delete;

  void feed(const void* data, std::size_t size);
  void finish();

  const ParserSummary& summary() const { return summary_; }
  const FeedLatencySummary& feed_latency() const { return feed_latency_; }
  bool finished() const { return finished_; }

  static void reset_digest(std::uint64_t& digest, std::uint64_t seed);
  static std::uint64_t initial_digest();
  static void digest_bytes(std::uint64_t& digest, const void* data,
                           std::size_t size);
  static void digest_u8(std::uint64_t& digest, std::uint8_t value);
  static void digest_u32(std::uint64_t& digest, std::uint32_t value);
  static void digest_i32(std::uint64_t& digest, std::int32_t value);
  static void digest_u64(std::uint64_t& digest, std::uint64_t value);
  static std::uint64_t finish_digest(std::uint64_t digest);
  static std::uint64_t finish_aggregate(std::uint64_t digest);

 private:
  enum class ScanMode : std::uint8_t { normal, after_reject };

  struct Header {
    std::uint32_t record_length = 0;
    std::uint32_t flags = 0;
    std::uint16_t device_length = 0;
    std::uint16_t extension_count = 0;
    std::uint32_t step_no = 0;
    std::uint32_t payload_crc32 = 0;
    std::uint32_t extension_length = 0;
    std::uint32_t presence_mask = 0;
    std::uint64_t record_sequence = 0;
  };

  void drain(bool at_eof);
  void compact_if_needed();
  std::uint64_t absolute_offset() const;
  bool find_magic(std::size_t& relative_index) const;
  void discard_prefix(std::size_t count, ScanMode mode);
  bool decode_header(Header& header) const;
  std::uint64_t structural_length(const Header& header) const;
  bool parse_extensions(const Header& header, std::size_t record_relative,
                        std::vector<ExtensionField>& fields,
                        std::string& detail) const;
  void emit_reject(ScanMode& mode, RejectCategory category,
                   const std::string& detail, const Header* header,
                   std::uint32_t declared_length);
  void emit_accept(const Header& header, std::size_t record_relative,
                   std::vector<ExtensionField> fields);
  void maybe_emit_retransmit(const AcceptedRecord& record);
  void emit_reject_retransmit(const RejectedRecord& record);
  void note_cross_chunk(std::uint64_t start, std::uint32_t length);
  void consume_bytes(std::size_t count);

  ParserOptions options_;
  RecordSink* sink_ = nullptr;
  std::vector<std::uint8_t> buffer_;
  std::size_t cursor_ = 0;
  std::uint64_t buffer_base_offset_ = 0;
  std::uint64_t total_fed_ = 0;
  std::uint64_t next_record_index_ = 0;
  std::uint64_t current_feed_start_ = 0;
  std::uint64_t pending_chunk_record_start_ = 0;
  bool pending_chunk_has_record_ = false;
  bool finished_ = false;
  ScanMode scan_mode_ = ScanMode::normal;
  ParserSummary summary_;
  FeedLatencySummary feed_latency_;
  std::vector<std::uint64_t> feed_latencies_;

 public:
  void set_sink(RecordSink* sink) { sink_ = sink; }
};

}  // namespace tvstep
