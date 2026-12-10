#pragma once

#include <cstdint>
#include <filesystem>
#include <optional>
#include <string>
#include <vector>

namespace wxarchive {

constexpr std::uint32_t kWxFrameMagic = 0x31465857U;   // "WXF1"
constexpr std::uint32_t kWxIndexMagic = 0x31584957U;   // "WIX1"
constexpr std::uint32_t kWxFrameIndexMagic = 0x31465846U; // "FXF1"
constexpr std::uint16_t kWxFormatVersion = 1;
constexpr std::uint16_t kWxFrameHeaderSize = 64;
constexpr std::uint32_t kWxIndexHeaderSize = 32;
constexpr std::uint32_t kWxIndexRecordSize = 80;

enum class MessageType : std::uint16_t {
  unknown = 0,
  metar = 1,
  speci = 2,
};

enum class Decision : std::uint8_t {
  archived = 0,
  pending_continuation = 1,
  rejected_uncodable = 2,
};

enum class IndexStatus : std::uint32_t {
  archived = 0,
  pending_continuation = 1,
  rejected_uncodable = 2,
};

enum class Reason : std::uint32_t {
  ok = 0,
  truncated_at_boundary = 1,
  boundary_length_mismatch = 2,
  empty_body = 3,
  invalid_message_type = 4,
  message_type_mismatch = 5,
  station_mismatch = 6,
  nonstandard_time = 7,
  time_out_of_range = 8,
  duplicate_time = 9,
  nonstandard_wind = 10,
  wind_out_of_range = 11,
  duplicate_wind = 12,
  nonstandard_visibility = 13,
  visibility_out_of_range = 14,
  duplicate_visibility = 15,
  nonstandard_qnh = 16,
  qnh_out_of_range = 17,
  duplicate_qnh = 18,
  unit_mismatch = 19,
  body_too_large = 20,
  io_error = 21,
  internal_error = 22,
};

enum FieldPresence : std::uint32_t {
  kFieldTime = 1U << 0,
  kFieldWindDirection = 1U << 1,
  kFieldWindSpeed = 1U << 2,
  kFieldWindGust = 1U << 3,
  kFieldVisibility = 1U << 4,
  kFieldQnh = 1U << 5,
};

enum FrameFlag : std::uint32_t {
  kFlagVisibilityUnitMask = 0x3U << 0,
  kFlagVisibilityUnitMeters = 0U << 0,
  kFlagVisibilityUnitStatuteMilesCenti = 1U << 0,
  kFlagVisibilityUnitKilometersTenths = 2U << 0,
  kFlagSpeedUnitMask = 0x3U << 2,
  kFlagSpeedUnitKnots = 0U << 2,
  kFlagSpeedUnitMetersPerSecond = 1U << 2,
  kFlagQnhUnitHpaTenths = 0U << 4,
  kFlagQnhUnitInHgHundredths = 1U << 4,
  kFlagVisibilityGreaterThan = 1U << 5,
  kFlagVisibilityLessThan = 1U << 6,
};

struct UnitHints {
  std::string wind_speed;
  std::string visibility;
  std::string qnh;
};

struct Arrival {
  std::string arrival_id;
  std::string message_type;
  std::string message_id;
  std::string station;
  std::string revision;
  std::string body;
  std::optional<std::uint64_t> source_start;
  std::optional<std::uint64_t> source_end;
  bool complete = true;
  UnitHints units;
};

struct FieldIssue {
  std::string field;
  std::string raw;
  std::string detail;
};

struct MetarFields {
  std::optional<std::int32_t> time_ddhhmm;
  std::optional<std::int32_t> wind_direction_deg;
  std::optional<std::int32_t> wind_speed_x10;
  std::optional<std::int32_t> wind_gust_x10;
  std::optional<std::int32_t> visibility_scaled;
  std::optional<std::int32_t> qnh_scaled;
  std::uint32_t flags = 0;
};

struct ParseResult {
  bool ok = false;
  Reason reason = Reason::ok;
  MessageType message_type = MessageType::unknown;
  std::string station;
  std::string message_id;
  MetarFields fields;
  std::vector<FieldIssue> issues;
};

struct AppendReceipt {
  std::uint64_t arrival_seq = 0;
  std::uint64_t frame_ordinal = 0;
  Decision decision = Decision::rejected_uncodable;
  Reason reason = Reason::internal_error;
  std::optional<std::uint64_t> offset;
  std::optional<std::uint64_t> length;
  std::optional<std::uint32_t> payload_length;
  std::optional<std::uint32_t> payload_crc32;
  std::optional<std::int32_t> time_ddhhmm;
  std::optional<std::int32_t> wind_direction_deg;
  std::optional<std::int32_t> wind_speed_x10;
  std::optional<std::int32_t> wind_gust_x10;
  std::optional<std::int32_t> visibility_scaled;
  std::optional<std::int32_t> qnh_scaled;
  std::uint32_t field_presence = 0;
  std::uint32_t flags = 0;
  std::vector<FieldIssue> issues;
};

struct ArchiveOptions {
  std::filesystem::path archive_path;
  std::filesystem::path arrival_index_path;
  std::filesystem::path frame_index_path;
  std::filesystem::path offsets_path;
  std::filesystem::path dispositions_path;
  std::filesystem::path revisions_path;
  std::filesystem::path summary_path;
  std::filesystem::path work_dir;
  std::size_t write_buffer_bytes = 256U << 10;
  std::size_t writer_queue_bytes = 64U << 20;
  std::size_t revision_sort_chunk_bytes = 8U << 20;
  bool write_offsets_jsonl = false;
  bool write_frame_index = false;
  bool durable_finalize = true;
  bool keep_revision_work_files = false;
};

struct ArchiveSummary {
  std::uint64_t arrival_count = 0;
  std::uint64_t archived_count = 0;
  std::uint64_t pending_count = 0;
  std::uint64_t rejected_count = 0;
  std::uint64_t distinct_message_count = 0;
  std::uint64_t archive_bytes = 0;
  std::uint64_t elapsed_ns = 0;
  std::uint64_t max_append_ns = 0;
  std::uint64_t max_append_wall_ns = 0;
  std::uint64_t p95_append_ns = 0;
  double completed_per_second = 0.0;
  double archive_bytes_per_second = 0.0;
  std::uint64_t peak_rss_kib = 0;
};

struct FrameHeader {
  std::uint16_t version = kWxFormatVersion;
  std::uint16_t header_size = kWxFrameHeaderSize;
  std::uint64_t arrival_seq = 0;
  std::uint32_t payload_length = 0;
  MessageType message_type = MessageType::unknown;
  std::uint32_t flags = 0;
  std::uint32_t field_presence = 0;
  std::int32_t time_ddhhmm = 0;
  std::int32_t wind_direction_deg = 0;
  std::int32_t wind_speed_x10 = 0;
  std::int32_t wind_gust_x10 = 0;
  std::int32_t visibility_scaled = 0;
  std::int32_t qnh_scaled = 0;
  std::uint32_t payload_crc32 = 0;
  std::uint32_t header_crc32 = 0;
};

struct IndexRecord {
  IndexStatus status = IndexStatus::rejected_uncodable;
  Reason reason = Reason::internal_error;
  std::uint64_t arrival_seq = 0;
  std::uint64_t frame_ordinal = 0;
  std::uint64_t offset = 0;
  std::uint64_t length = 0;
  std::uint32_t payload_crc32 = 0;
  std::uint32_t field_presence = 0;
  std::int32_t time_ddhhmm = 0;
  std::int32_t wind_direction_deg = 0;
  std::int32_t wind_speed_x10 = 0;
  std::int32_t wind_gust_x10 = 0;
  std::int32_t visibility_scaled = 0;
  std::int32_t qnh_scaled = 0;
  std::uint32_t flags = 0;
  MessageType message_type = MessageType::unknown;
};

const char* to_string(Decision value);
const char* to_string(Reason value);
const char* to_string(MessageType value);
const char* reason_detail(Reason value);

}  // namespace wxarchive
