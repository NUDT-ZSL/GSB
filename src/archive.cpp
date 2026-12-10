#include "wxarchive/archive.hpp"

#include "json.hpp"
#include "wxarchive/frame.hpp"
#include "wxarchive/metar.hpp"

#include <algorithm>
#include <array>
#include <atomic>
#include <cerrno>
#include <chrono>
#include <cinttypes>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <condition_variable>
#include <cstring>
#include <ctime>
#include <filesystem>
#include <limits>
#include <mutex>
#include <queue>
#include <stdexcept>
#include <string>
#include <string_view>
#include <thread>
#include <utility>
#include <vector>

#include <fcntl.h>
#include <sys/types.h>
#include <unistd.h>

namespace wxarchive {
namespace {

using Clock = std::chrono::steady_clock;

constexpr std::uint32_t kRevisionRecordMagic = 0x52564552U;  // "REVR"
constexpr std::uint32_t kJournalRecordMagic = 0x314A5857U;  // "WXJ1"
constexpr std::size_t kLatencyBucketNs = 1000;
constexpr std::size_t kLatencyBucketCount = 4097;

std::uint64_t thread_cpu_ns() {
  timespec value{};
  if (::clock_gettime(CLOCK_THREAD_CPUTIME_ID, &value) != 0) {
    return 0;
  }
  return static_cast<std::uint64_t>(value.tv_sec) * 1000000000ULL +
         static_cast<std::uint64_t>(value.tv_nsec);
}

struct ArchiveError : std::runtime_error {
  using std::runtime_error::runtime_error;
};

std::uint64_t fnv1a64(std::string_view data) {
  std::uint64_t hash = 1469598103934665603ULL;
  for (unsigned char ch : data) {
    hash ^= ch;
    hash *= 1099511628211ULL;
  }
  return hash;
}

std::string trim_copy(std::string_view value) {
  std::size_t begin = 0;
  while (begin < value.size() &&
         (value[begin] == ' ' || value[begin] == '\t' ||
          value[begin] == '\r' || value[begin] == '\n')) {
    ++begin;
  }
  std::size_t end = value.size();
  while (end > begin &&
         (value[end - 1] == ' ' || value[end - 1] == '\t' ||
          value[end - 1] == '\r' || value[end - 1] == '\n')) {
    --end;
  }
  return std::string(value.substr(begin, end - begin));
}

std::string normalize_revision(std::string_view raw) {
  std::string value = trim_copy(raw);
  for (char& ch : value) {
    if (ch >= 'a' && ch <= 'z') {
      ch = static_cast<char>(ch - 'a' + 'A');
    }
  }
  if (value.size() > 3 && value.rfind("REV", 0) == 0 &&
      value.find_first_not_of("0123456789", 3) == std::string::npos) {
    value.erase(0, 3);
  } else if (value.size() > 1 && value.front() == 'R' &&
             value.find_first_not_of("0123456789", 1) == std::string::npos) {
    value.erase(0, 1);
  }
  if (!value.empty() &&
      value.find_first_not_of("0123456789") == std::string::npos) {
    const std::size_t first_nonzero = value.find_first_not_of('0');
    if (first_nonzero == std::string::npos) {
      value = "0";
    } else if (first_nonzero > 0) {
      value.erase(0, first_nonzero);
    }
  }
  return value;
}

enum class RevisionClass : std::uint32_t {
  ordered = 0,
  unorderable = 1,
  missing = 2,
};

const char* revision_class_name(RevisionClass value) {
  switch (value) {
    case RevisionClass::ordered:
      return "ordered";
    case RevisionClass::unorderable:
      return "unorderable";
    case RevisionClass::missing:
      return "missing";
  }
  return "unknown";
}

struct RevisionInfo {
  std::string display;
  RevisionClass kind = RevisionClass::missing;
  std::int64_t rank = 0;
};

RevisionInfo classify_revision(std::string_view raw) {
  RevisionInfo info;
  info.display = normalize_revision(raw);
  if (info.display.empty()) {
    info.kind = RevisionClass::missing;
    return info;
  }
  if (info.display.find_first_not_of("0123456789") == std::string::npos) {
    try {
      info.rank = std::stoll(info.display);
      info.kind = RevisionClass::ordered;
    } catch (const std::exception&) {
      info.kind = RevisionClass::unorderable;
    }
    return info;
  }
  if (info.display.size() <= 6 &&
      std::all_of(info.display.begin(), info.display.end(),
                  [](char ch) { return ch >= 'A' && ch <= 'Z'; })) {
    std::int64_t rank = 0;
    for (char ch : info.display) {
      rank = rank * 26 + (ch - 'A' + 1);
    }
    info.rank = rank;
    info.kind = RevisionClass::ordered;
    return info;
  }
  info.kind = RevisionClass::unorderable;
  return info;
}

struct RevisionRecord {
  std::uint64_t arrival_seq = 0;
  std::uint64_t frame_ordinal = 0;
  std::uint64_t offset = 0;
  std::uint64_t length = 0;
  std::uint64_t body_hash = 0;
  std::uint32_t payload_length = 0;
  std::uint32_t payload_crc32 = 0;
  RevisionClass revision_class = RevisionClass::missing;
  std::int64_t revision_rank = 0;
  std::string message_id;
  std::string revision;
};

struct JournalRecord {
  std::uint64_t arrival_seq = 0;
  std::uint64_t frame_ordinal = 0;
  std::uint64_t offset = 0;
  std::uint64_t length = 0;
  std::uint64_t body_size = 0;
  std::uint64_t body_hash = 0;
  std::uint64_t source_start = std::numeric_limits<std::uint64_t>::max();
  std::uint64_t source_end = std::numeric_limits<std::uint64_t>::max();
  std::uint32_t payload_length = 0;
  std::uint32_t payload_crc32 = 0;
  std::uint32_t field_presence = 0;
  std::uint32_t flags = 0;
  std::uint32_t message_type = 0;
  std::uint32_t reason = 0;
  std::int32_t values[6] = {0, 0, 0, 0, 0, 0};
  std::uint8_t decision = 2;
  bool complete = true;
  bool parsed_known = false;
  std::string arrival_id;
  std::string message_id;
  std::string revision;
  std::vector<FieldIssue> issues;
};

struct WriteJob {
  std::string archive_bytes;
  JournalRecord journal;
  std::size_t accounted_bytes = 0;
};

bool revision_order_less(const RevisionRecord& left,
                         const RevisionRecord& right) {
  if (left.message_id != right.message_id) {
    return left.message_id < right.message_id;
  }
  if (left.revision_class != right.revision_class) {
    return static_cast<std::uint32_t>(left.revision_class) <
           static_cast<std::uint32_t>(right.revision_class);
  }
  if (left.revision_class == RevisionClass::ordered &&
      left.revision_rank != right.revision_rank) {
    return left.revision_rank > right.revision_rank;
  }
  return left.arrival_seq < right.arrival_seq;
}

bool same_revision(const RevisionRecord& left, const RevisionRecord& right) {
  if (left.revision_class != right.revision_class) {
    return false;
  }
  if (left.revision_class == RevisionClass::ordered) {
    return left.revision_rank == right.revision_rank;
  }
  if (left.revision_class == RevisionClass::missing) {
    return true;
  }
  return left.revision == right.revision;
}

bool same_payload(const RevisionRecord& left, const RevisionRecord& right) {
  return left.body_hash == right.body_hash &&
         left.payload_length == right.payload_length &&
         left.payload_crc32 == right.payload_crc32;
}

bool write_exact(FILE* file, const void* data, std::size_t size) {
  return size == 0 || std::fwrite(data, 1, size, file) == size;
}

bool read_exact(FILE* file, void* data, std::size_t size) {
  return size == 0 || std::fread(data, 1, size, file) == size;
}

void write_u32(FILE* file, std::uint32_t value) {
  if (!write_exact(file, &value, sizeof(value))) {
    throw ArchiveError("temporary revision file write failed");
  }
}

void write_u64(FILE* file, std::uint64_t value) {
  if (!write_exact(file, &value, sizeof(value))) {
    throw ArchiveError("temporary revision file write failed");
  }
}

void write_i64(FILE* file, std::int64_t value) {
  if (!write_exact(file, &value, sizeof(value))) {
    throw ArchiveError("temporary revision file write failed");
  }
}

bool read_u32(FILE* file, std::uint32_t& value) {
  return read_exact(file, &value, sizeof(value));
}

bool read_u64(FILE* file, std::uint64_t& value) {
  return read_exact(file, &value, sizeof(value));
}

bool read_i64(FILE* file, std::int64_t& value) {
  return read_exact(file, &value, sizeof(value));
}

void write_revision_record(FILE* file, const RevisionRecord& record) {
  write_u32(file, kRevisionRecordMagic);
  write_u64(file, record.arrival_seq);
  write_u64(file, record.frame_ordinal);
  write_u64(file, record.offset);
  write_u64(file, record.length);
  write_u64(file, record.body_hash);
  write_u32(file, record.payload_length);
  write_u32(file, record.payload_crc32);
  write_u32(file, static_cast<std::uint32_t>(record.revision_class));
  write_i64(file, record.revision_rank);
  write_u32(file, static_cast<std::uint32_t>(record.message_id.size()));
  write_u32(file, static_cast<std::uint32_t>(record.revision.size()));
  if (!write_exact(file, record.message_id.data(), record.message_id.size()) ||
      !write_exact(file, record.revision.data(), record.revision.size())) {
    throw ArchiveError("temporary revision file write failed");
  }
}

bool read_revision_record(FILE* file, RevisionRecord& record) {
  std::uint32_t magic = 0;
  const std::size_t got = std::fread(&magic, 1, sizeof(magic), file);
  if (got == 0 && std::feof(file)) {
    return false;
  }
  if (got != sizeof(magic) || magic != kRevisionRecordMagic) {
    throw ArchiveError("temporary revision file is corrupt");
  }
  std::uint32_t revision_class = 0;
  std::uint32_t message_id_size = 0;
  std::uint32_t revision_size = 0;
  if (!read_u64(file, record.arrival_seq) ||
      !read_u64(file, record.frame_ordinal) ||
      !read_u64(file, record.offset) || !read_u64(file, record.length) ||
      !read_u64(file, record.body_hash) ||
      !read_u32(file, record.payload_length) ||
      !read_u32(file, record.payload_crc32) ||
      !read_u32(file, revision_class) ||
      !read_i64(file, record.revision_rank) ||
      !read_u32(file, message_id_size) ||
      !read_u32(file, revision_size)) {
    throw ArchiveError("temporary revision file is truncated");
  }
  if (revision_class > static_cast<std::uint32_t>(RevisionClass::missing) ||
      message_id_size > (1U << 24U) || revision_size > (1U << 20U)) {
    throw ArchiveError("temporary revision record has invalid lengths");
  }
  record.revision_class = static_cast<RevisionClass>(revision_class);
  record.message_id.resize(message_id_size);
  record.revision.resize(revision_size);
  if (!read_exact(file, record.message_id.data(), record.message_id.size()) ||
      !read_exact(file, record.revision.data(), record.revision.size())) {
    throw ArchiveError("temporary revision file is truncated");
  }
  return true;
}

void write_journal_record(FILE* file, const JournalRecord& record) {
  write_u32(file, kJournalRecordMagic);
  write_u64(file, record.arrival_seq);
  write_u64(file, record.frame_ordinal);
  write_u64(file, record.offset);
  write_u64(file, record.length);
  write_u64(file, record.body_size);
  write_u64(file, record.body_hash);
  write_u64(file, record.source_start);
  write_u64(file, record.source_end);
  write_u32(file, record.payload_length);
  write_u32(file, record.payload_crc32);
  write_u32(file, record.field_presence);
  write_u32(file, record.flags);
  write_u32(file, record.message_type);
  write_u32(file, record.reason);
  for (std::int32_t value : record.values) {
    write_u32(file, static_cast<std::uint32_t>(value));
  }
  write_u32(file, record.decision);
  write_u32(file, record.complete ? 1U : 0U);
  write_u32(file, record.parsed_known ? 1U : 0U);
  write_u32(file, static_cast<std::uint32_t>(record.arrival_id.size()));
  write_u32(file, static_cast<std::uint32_t>(record.message_id.size()));
  write_u32(file, static_cast<std::uint32_t>(record.revision.size()));
  write_u32(file, static_cast<std::uint32_t>(record.issues.size()));
  if (!write_exact(file, record.arrival_id.data(), record.arrival_id.size()) ||
      !write_exact(file, record.message_id.data(), record.message_id.size()) ||
      !write_exact(file, record.revision.data(), record.revision.size())) {
    throw ArchiveError("temporary journal write failed");
  }
  for (const auto& issue : record.issues) {
    write_u32(file, static_cast<std::uint32_t>(issue.field.size()));
    write_u32(file, static_cast<std::uint32_t>(issue.raw.size()));
    write_u32(file, static_cast<std::uint32_t>(issue.detail.size()));
    if (!write_exact(file, issue.field.data(), issue.field.size()) ||
        !write_exact(file, issue.raw.data(), issue.raw.size()) ||
        !write_exact(file, issue.detail.data(), issue.detail.size())) {
      throw ArchiveError("temporary journal write failed");
    }
  }
}

bool read_journal_record(FILE* file, JournalRecord& record) {
  std::uint32_t magic = 0;
  const std::size_t got = std::fread(&magic, 1, sizeof(magic), file);
  if (got == 0 && std::feof(file)) {
    return false;
  }
  if (got != sizeof(magic) || magic != kJournalRecordMagic) {
    throw ArchiveError("temporary journal is corrupt");
  }
  std::uint32_t decision = 0;
  std::uint32_t complete = 0;
  std::uint32_t parsed_known = 0;
  std::uint32_t arrival_id_size = 0;
  std::uint32_t message_id_size = 0;
  std::uint32_t revision_size = 0;
  std::uint32_t issue_count = 0;
  if (!read_u64(file, record.arrival_seq) ||
      !read_u64(file, record.frame_ordinal) ||
      !read_u64(file, record.offset) || !read_u64(file, record.length) ||
      !read_u64(file, record.body_size) ||
      !read_u64(file, record.body_hash) ||
      !read_u64(file, record.source_start) ||
      !read_u64(file, record.source_end) ||
      !read_u32(file, record.payload_length) ||
      !read_u32(file, record.payload_crc32) ||
      !read_u32(file, record.field_presence) ||
      !read_u32(file, record.flags) ||
      !read_u32(file, record.message_type) ||
      !read_u32(file, record.reason)) {
    throw ArchiveError("temporary journal is truncated");
  }
  for (std::int32_t& value : record.values) {
    std::uint32_t raw = 0;
    if (!read_u32(file, raw)) {
      throw ArchiveError("temporary journal is truncated");
    }
    value = static_cast<std::int32_t>(raw);
  }
  if (!read_u32(file, decision) || !read_u32(file, complete) ||
      !read_u32(file, parsed_known) || !read_u32(file, arrival_id_size) ||
      !read_u32(file, message_id_size) || !read_u32(file, revision_size) ||
      !read_u32(file, issue_count)) {
    throw ArchiveError("temporary journal is truncated");
  }
  if (decision > 2 || arrival_id_size > (1U << 24U) ||
      message_id_size > (1U << 24U) || revision_size > (1U << 20U) ||
      issue_count > (1U << 20U)) {
    throw ArchiveError("temporary journal record has invalid lengths");
  }
  record.decision = static_cast<std::uint8_t>(decision);
  record.complete = complete != 0;
  record.parsed_known = parsed_known != 0;
  record.arrival_id.resize(arrival_id_size);
  record.message_id.resize(message_id_size);
  record.revision.resize(revision_size);
  if (!read_exact(file, record.arrival_id.data(), record.arrival_id.size()) ||
      !read_exact(file, record.message_id.data(), record.message_id.size()) ||
      !read_exact(file, record.revision.data(), record.revision.size())) {
    throw ArchiveError("temporary journal is truncated");
  }
  record.issues.clear();
  record.issues.reserve(issue_count);
  for (std::uint32_t i = 0; i < issue_count; ++i) {
    std::uint32_t field_size = 0;
    std::uint32_t raw_size = 0;
    std::uint32_t detail_size = 0;
    if (!read_u32(file, field_size) || !read_u32(file, raw_size) ||
        !read_u32(file, detail_size) ||
        field_size > (1U << 20U) || raw_size > (1U << 24U) ||
        detail_size > (1U << 24U)) {
      throw ArchiveError("temporary journal issue is invalid");
    }
    FieldIssue issue;
    issue.field.resize(field_size);
    issue.raw.resize(raw_size);
    issue.detail.resize(detail_size);
    if (!read_exact(file, issue.field.data(), issue.field.size()) ||
        !read_exact(file, issue.raw.data(), issue.raw.size()) ||
        !read_exact(file, issue.detail.data(), issue.detail.size())) {
      throw ArchiveError("temporary journal issue is truncated");
    }
    record.issues.push_back(std::move(issue));
  }
  return true;
}

std::string visibility_unit_name(std::uint32_t flags) {
  switch (flags & kFlagVisibilityUnitMask) {
    case kFlagVisibilityUnitMeters:
      return "m";
    case kFlagVisibilityUnitStatuteMilesCenti:
      return "SM_x100";
    case kFlagVisibilityUnitKilometersTenths:
      return "KM_x10";
    default:
      return "unknown";
  }
}

std::string speed_unit_name(std::uint32_t flags) {
  return (flags & kFlagSpeedUnitMask) == kFlagSpeedUnitMetersPerSecond ? "MPS"
                                                                       : "KT";
}

std::string qnh_unit_name(std::uint32_t flags) {
  return (flags & kFlagQnhUnitInHgHundredths) != 0 ? "inHg_x100" : "hPa_x10";
}

std::string optional_int_json(const std::optional<std::int32_t>& value) {
  return value.has_value() ? std::to_string(*value) : "null";
}

std::string revision_json(const RevisionInfo& revision) {
  if (revision.kind == RevisionClass::missing) {
    return "null";
  }
  return "\"" + json::escape(revision.display) + "\"";
}

void append_issue_json(std::string& out, const std::vector<FieldIssue>& issues) {
  out += "[";
  for (std::size_t i = 0; i < issues.size(); ++i) {
    if (i != 0) {
      out += ",";
    }
    out += "{\"field\":\"";
    out += json::escape(issues[i].field);
    out += "\",\"raw\":\"";
    out += json::escape(issues[i].raw);
    out += "\",\"detail\":\"";
    out += json::escape(issues[i].detail);
    out += "\"}";
  }
  out += "]";
}

std::string disposition_json(const Arrival& arrival, std::uint64_t sequence,
                             const std::string& message_id,
                             const RevisionInfo& revision, Decision decision,
                             Reason reason, const ParseResult* parsed,
                             const AppendReceipt& receipt,
                             std::uint64_t body_size) {
  std::string out;
  const bool has_fields = parsed != nullptr;
  out.reserve(512 + arrival.arrival_id.size() + message_id.size());
  out += "{\"schema\":\"wx-disposition/v1\",\"arrival_seq\":";
  out += std::to_string(sequence);
  out += ",\"arrival_id\":\"";
  out += json::escape(arrival.arrival_id);
  out += "\",\"message_id\":\"";
  out += json::escape(message_id);
  out += "\",\"message_type\":\"";
  out += parsed != nullptr ? to_string(parsed->message_type)
                           : (arrival.message_type.empty()
                                  ? "UNKNOWN"
                                  : arrival.message_type.c_str());
  out += "\",\"revision\":";
  out += revision_json(revision);
  out += ",\"decision\":\"";
  out += to_string(decision);
  out += "\",\"reason\":\"";
  out += to_string(reason);
  out += "\",\"reason_detail\":\"";
  out += reason_detail(reason);
  out += "\",\"frame_ordinal\":";
  out += decision == Decision::archived
             ? std::to_string(receipt.frame_ordinal)
             : "null";
  out += ",\"offset\":";
  out += receipt.offset.has_value() ? std::to_string(*receipt.offset) : "null";
  out += ",\"length\":";
  out += receipt.length.has_value() ? std::to_string(*receipt.length) : "null";
  out += ",\"body_bytes\":";
  out += std::to_string(body_size);
  out += ",\"boundary\":{\"source_start\":";
  out += arrival.source_start.has_value()
             ? std::to_string(*arrival.source_start)
             : "null";
  out += ",\"source_end\":";
  out +=
      arrival.source_end.has_value() ? std::to_string(*arrival.source_end) : "null";
  out += ",\"complete\":";
  out += arrival.complete ? "true" : "false";
  out += "},\"fields\":{";

  const std::uint32_t presence = has_fields ? receipt.field_presence : 0;
  bool first = true;
  const auto append_field = [&](const char* name,
                                const std::optional<std::int32_t>& value) {
    if (!first) {
      out += ",";
    }
    first = false;
    out += "\"";
    out += name;
    out += "\":";
    out += optional_int_json(value);
  };
  append_field("time_ddhhmm", has_fields && (presence & kFieldTime) != 0
                                  ? receipt.time_ddhhmm
                                  : std::nullopt);
  append_field("wind_direction_deg",
               has_fields && (presence & kFieldWindDirection) != 0
                   ? receipt.wind_direction_deg
                   : std::nullopt);
  append_field("wind_speed_x10",
               has_fields && (presence & kFieldWindSpeed) != 0
                   ? receipt.wind_speed_x10
                   : std::nullopt);
  append_field("wind_gust_x10",
               has_fields && (presence & kFieldWindGust) != 0
                   ? receipt.wind_gust_x10
                   : std::nullopt);
  append_field("visibility_scaled",
               has_fields && (presence & kFieldVisibility) != 0
                   ? receipt.visibility_scaled
                   : std::nullopt);
  append_field("qnh_scaled", has_fields && (presence & kFieldQnh) != 0
                                 ? receipt.qnh_scaled
                                 : std::nullopt);
  out += "},\"units\":{\"wind_speed\":\"";
  out += speed_unit_name(receipt.flags);
  out += "\",\"visibility\":\"";
  out += visibility_unit_name(receipt.flags);
  out += "\",\"qnh\":\"";
  out += qnh_unit_name(receipt.flags);
  out += "\"},\"issues\":";
  append_issue_json(out, receipt.issues);
  out += "}\n";
  return out;
}

std::string offsets_json(std::uint64_t sequence, std::uint64_t frame_ordinal,
                         std::uint64_t offset, std::uint64_t length) {
  std::string out;
  out.reserve(96);
  out += "{\"f\":";
  out += std::to_string(frame_ordinal);
  out += ",\"a\":";
  out += std::to_string(sequence);
  out += ",\"o\":";
  out += std::to_string(offset);
  out += ",\"l\":";
  out += std::to_string(length);
  out += "}\n";
  return out;
}

std::uint64_t peak_rss_kib() {
  std::FILE* file = std::fopen("/proc/self/status", "r");
  if (file == nullptr) {
    return 0;
  }
  char line[256];
  std::uint64_t value = 0;
  while (std::fgets(line, sizeof(line), file) != nullptr) {
    if (std::strncmp(line, "VmHWM:", 6) == 0) {
      char* end = nullptr;
      const unsigned long long parsed = std::strtoull(line + 6, &end, 10);
      value = static_cast<std::uint64_t>(parsed);
      break;
    }
  }
  std::fclose(file);
  return value;
}

void ensure_parent(const std::filesystem::path& path) {
  const auto parent = path.parent_path();
  if (!parent.empty()) {
    std::filesystem::create_directories(parent);
  }
}

std::FILE* open_file_or_throw(const std::filesystem::path& path,
                              const char* mode) {
  ensure_parent(path);
  std::FILE* file = std::fopen(path.string().c_str(), mode);
  if (file == nullptr) {
    throw ArchiveError("cannot open " + path.string() + ": " +
                       std::strerror(errno));
  }
  return file;
}

void close_file(std::FILE*& file) noexcept {
  if (file != nullptr) {
    std::fclose(file);
    file = nullptr;
  }
}

}  // namespace

struct ArchiveWriter::Impl {
  ArchiveOptions options;
  std::FILE* archive = nullptr;
  std::FILE* revisions = nullptr;
  std::vector<char> archive_buffer;
  std::vector<char> revisions_buffer;

  std::uint64_t archive_offset = 0;
  std::uint64_t frame_count = 0;
  std::uint64_t arrival_count = 0;
  std::uint64_t pending_count = 0;
  std::uint64_t rejected_count = 0;
  std::uint64_t distinct_message_count = 0;
  std::uint64_t max_append_ns = 0;
  std::uint64_t max_append_wall_ns = 0;
  std::uint64_t append_wall_total_ns = 0;
  std::array<std::uint64_t, kLatencyBucketCount> latency_buckets{};
  std::uint64_t append_samples = 0;
  Clock::time_point started = Clock::now();
  Clock::time_point ended{};
  bool finished = false;
  ArchiveSummary final_summary;

  std::vector<RevisionRecord> revision_chunk;
  std::size_t revision_chunk_bytes = 0;
  std::vector<std::filesystem::path> revision_runs;
  std::FILE* journal = nullptr;
  std::filesystem::path journal_path;
  std::vector<char> journal_buffer;

  static constexpr std::size_t kWriterRingCapacity = 262144;
  std::vector<std::unique_ptr<WriteJob>> writer_ring;
  std::atomic<std::uint64_t> writer_head{0};
  std::atomic<std::uint64_t> writer_tail{0};
  std::atomic<std::size_t> writer_queue_bytes{0};
  std::atomic<bool> writer_stopping{false};
  std::atomic<bool> writer_failed{false};
  std::atomic<std::size_t> writer_waiters{0};
  std::mutex writer_space_mutex;
  std::condition_variable writer_space_cv;
  std::string writer_error;
  std::thread writer_thread;
  std::uint64_t writer_queue_waits = 0;

  explicit Impl(ArchiveOptions input) : options(std::move(input)) {
    if (options.archive_path.empty() ||
        options.arrival_index_path.empty() ||
        (options.write_frame_index && options.frame_index_path.empty()) ||
        (options.write_offsets_jsonl && options.offsets_path.empty()) ||
        options.dispositions_path.empty() || options.revisions_path.empty() ||
        options.summary_path.empty()) {
      throw ArchiveError("all archive output paths must be set");
    }
    if (options.write_buffer_bytes < 4096) {
      options.write_buffer_bytes = 4096;
    }
    if (options.revision_sort_chunk_bytes < 4096) {
      options.revision_sort_chunk_bytes = 4096;
    }
    if (options.writer_queue_bytes < (1U << 20U)) {
      options.writer_queue_bytes = 1U << 20U;
    }
    if (options.work_dir.empty()) {
      const std::filesystem::path shared_memory = "/dev/shm";
      if (std::filesystem::is_directory(shared_memory) &&
          ::access(shared_memory.string().c_str(), W_OK) == 0) {
        options.work_dir = shared_memory;
      } else {
        std::error_code error;
        options.work_dir = std::filesystem::temp_directory_path(error);
        if (error || options.work_dir.empty()) {
          options.work_dir = options.archive_path.parent_path();
          if (options.work_dir.empty()) {
            options.work_dir = ".";
          }
        }
      }
    }
    std::filesystem::create_directories(options.work_dir);

    journal_path =
        options.work_dir /
        ("wxarchive-journal-" +
         std::to_string(static_cast<long long>(::getpid())) + ".tmp");
    journal = open_file_or_throw(journal_path, "wb+");
    journal_buffer.resize(256U << 10U);
    std::setvbuf(journal, journal_buffer.data(), _IOFBF,
                 journal_buffer.size());

    archive = open_file_or_throw(options.archive_path, "wb+");

    archive_buffer.resize(options.write_buffer_bytes);
    std::setvbuf(archive, archive_buffer.data(), _IOFBF,
                 archive_buffer.size());
    writer_ring.resize(kWriterRingCapacity);
    writer_thread = std::thread([this] { run_writer(); });
  }

  ~Impl() {
    join_writer(false);
    close_file(archive);
    close_file(revisions);
    close_file(journal);
    for (const auto& path : revision_runs) {
      std::error_code error;
      std::filesystem::remove(path, error);
    }
    {
      std::error_code error;
      std::filesystem::remove(journal_path, error);
    }
  }

  void run_writer() {
    while (true) {
      const std::uint64_t head = writer_head.load(std::memory_order_acquire);
      const std::uint64_t tail = writer_tail.load(std::memory_order_acquire);
      if (head == tail) {
        if (writer_stopping.load(std::memory_order_acquire)) {
          return;
        }
        std::this_thread::sleep_for(std::chrono::microseconds(20));
        continue;
      }
      std::unique_ptr<WriteJob> job = std::move(writer_ring[head]);
      writer_head.store((head + 1) % kWriterRingCapacity,
                        std::memory_order_release);
      writer_queue_bytes.fetch_sub(job->accounted_bytes,
                                   std::memory_order_acq_rel);
      if (writer_waiters.load(std::memory_order_acquire) != 0) {
        std::lock_guard lock(writer_space_mutex);
        writer_space_cv.notify_all();
      }
      try {
        if (!job->archive_bytes.empty() &&
            !write_exact(archive, job->archive_bytes.data(),
                         job->archive_bytes.size())) {
          throw ArchiveError("archive write failed");
        }
        write_journal_record(journal, job->journal);
      } catch (const std::exception& error) {
        writer_error = error.what();
        writer_failed.store(true, std::memory_order_release);
        writer_stopping.store(true, std::memory_order_release);
        std::lock_guard lock(writer_space_mutex);
        writer_space_cv.notify_all();
        return;
      }
    }
  }

  void submit_job(std::string archive_bytes, JournalRecord journal_record) {
    auto job = std::make_unique<WriteJob>();
    job->accounted_bytes =
        archive_bytes.size() + journal_record.arrival_id.size() +
        journal_record.message_id.size() + journal_record.revision.size() + 192;
    size_t issue_bytes = 0;
    for (const auto& issue : journal_record.issues) {
      issue_bytes += issue.field.size() + issue.raw.size() +
                     issue.detail.size() + 32;
    }
    job->accounted_bytes += issue_bytes;
    job->archive_bytes = std::move(archive_bytes);
    job->journal = std::move(journal_record);
    if (writer_failed.load(std::memory_order_acquire)) {
      throw ArchiveError("background writer failed: " + writer_error);
    }
    const auto has_capacity = [this, &job] {
      const std::uint64_t head =
          writer_head.load(std::memory_order_acquire);
      const std::uint64_t tail =
          writer_tail.load(std::memory_order_relaxed);
      const std::uint64_t next = (tail + 1) % kWriterRingCapacity;
      return next != head &&
             writer_queue_bytes.load(std::memory_order_relaxed) +
                     job->accounted_bytes <=
                 options.writer_queue_bytes;
    };
    if (!has_capacity()) {
      ++writer_queue_waits;
      writer_waiters.fetch_add(1, std::memory_order_acq_rel);
      std::unique_lock lock(writer_space_mutex);
      writer_space_cv.wait(lock, [this, &has_capacity] {
        return writer_failed.load(std::memory_order_acquire) ||
               has_capacity();
      });
      writer_waiters.fetch_sub(1, std::memory_order_acq_rel);
    }
    if (writer_failed.load(std::memory_order_acquire)) {
      throw ArchiveError("background writer failed: " + writer_error);
    }
    const std::uint64_t tail =
        writer_tail.load(std::memory_order_relaxed);
    writer_queue_bytes.fetch_add(job->accounted_bytes,
                                 std::memory_order_acq_rel);
    writer_ring[tail] = std::move(job);
    writer_tail.store((tail + 1) % kWriterRingCapacity,
                      std::memory_order_release);
  }

  void join_writer(bool propagate_error) {
    writer_stopping.store(true, std::memory_order_release);
    {
      std::lock_guard lock(writer_space_mutex);
      writer_space_cv.notify_all();
    }
    if (writer_thread.joinable()) {
      writer_thread.join();
    }
    if (propagate_error && writer_failed.load(std::memory_order_acquire)) {
      throw ArchiveError("background writer failed: " + writer_error);
    }
  }

  void record_latency(std::uint64_t cpu_ns, std::uint64_t wall_ns) {
    ++append_samples;
    if (cpu_ns > max_append_ns) {
      max_append_ns = cpu_ns;
    }
    if (wall_ns > max_append_wall_ns) {
      max_append_wall_ns = wall_ns;
    }
    append_wall_total_ns += wall_ns;
    std::size_t bucket = static_cast<std::size_t>(cpu_ns / kLatencyBucketNs);
    if (bucket >= kLatencyBucketCount) {
      bucket = kLatencyBucketCount - 1;
    }
    ++latency_buckets[bucket];
  }

  std::uint64_t percentile_latency(double percentile) const {
    if (append_samples == 0) {
      return 0;
    }
    const std::uint64_t target = static_cast<std::uint64_t>(
        std::ceil(percentile * static_cast<double>(append_samples)));
    std::uint64_t seen = 0;
    for (std::size_t i = 0; i < latency_buckets.size(); ++i) {
      seen += latency_buckets[i];
      if (seen >= target) {
        return static_cast<std::uint64_t>(i) * kLatencyBucketNs;
      }
    }
    return max_append_ns;
  }

  void write_text(FILE* file, std::string_view text,
                  const char* error_message) {
    if (!write_exact(file, text.data(), text.size())) {
      throw ArchiveError(error_message);
    }
  }

  std::string effective_message_id(const Arrival& arrival,
                                   const ParseResult* parsed,
                                   std::uint64_t sequence) const {
    if (!arrival.message_id.empty()) {
      return arrival.message_id;
    }
    if (parsed != nullptr && !parsed->message_id.empty() &&
        parsed->fields.time_ddhhmm.has_value()) {
      return parsed->message_id;
    }
    if (!arrival.arrival_id.empty()) {
      return arrival.arrival_id;
    }
    return "AUTO:" + std::to_string(sequence);
  }

  void flush_revision_run() {
    if (revision_chunk.empty()) {
      return;
    }
    std::sort(revision_chunk.begin(), revision_chunk.end(),
              revision_order_less);
    const auto path =
        options.work_dir /
        ("wxarchive-rev-" + std::to_string(static_cast<long long>(::getpid())) +
         "-" + std::to_string(revision_runs.size()) + ".tmp");
    std::FILE* file = open_file_or_throw(path, "wb");
    try {
      std::vector<char> buffer(64U << 10U);
      std::setvbuf(file, buffer.data(), _IOFBF, buffer.size());
      for (const auto& record : revision_chunk) {
        write_revision_record(file, record);
      }
      if (std::fflush(file) != 0) {
        throw ArchiveError("cannot flush revision run");
      }
      std::fclose(file);
      file = nullptr;
    } catch (...) {
      close_file(file);
      throw;
    }
    revision_runs.push_back(path);
    revision_chunk.clear();
    revision_chunk_bytes = 0;
  }

  void build_revision_runs() {
    if (journal == nullptr) {
      return;
    }
    if (std::fflush(journal) != 0 || std::fseek(journal, 0, SEEK_SET) != 0) {
      throw ArchiveError("cannot rewind arrival journal");
    }
    while (true) {
      JournalRecord source;
      if (!read_journal_record(journal, source)) {
        break;
      }
      if (static_cast<Decision>(source.decision) != Decision::archived) {
        continue;
      }
      const RevisionInfo info = classify_revision(source.revision);
      RevisionRecord record;
      record.arrival_seq = source.arrival_seq;
      record.frame_ordinal = source.frame_ordinal;
      record.offset = source.offset;
      record.length = source.length;
      record.body_hash = source.body_hash;
      record.payload_length = source.payload_length;
      record.payload_crc32 = source.payload_crc32;
      record.revision_class = info.kind;
      record.revision_rank = info.rank;
      record.message_id = source.message_id;
      record.revision = info.display;
      revision_chunk_bytes += sizeof(RevisionRecord) +
                              record.message_id.size() +
                              record.revision.size() + 128;
      revision_chunk.push_back(std::move(record));
      if (revision_chunk_bytes >= options.revision_sort_chunk_bytes) {
        flush_revision_run();
      }
    }
    if (!revision_chunk.empty()) {
      flush_revision_run();
    }
  }

  void write_text_reports() {
    if (journal == nullptr) {
      return;
    }
    if (std::fflush(journal) != 0 || std::fseek(journal, 0, SEEK_SET) != 0) {
      throw ArchiveError("cannot rewind arrival journal");
    }
    std::FILE* offsets =
        options.write_offsets_jsonl
            ? open_file_or_throw(options.offsets_path, "wb")
            : nullptr;
    std::FILE* dispositions =
        open_file_or_throw(options.dispositions_path, "wb");
    std::FILE* arrival_index =
        open_file_or_throw(options.arrival_index_path, "wb+");
    std::FILE* frame_index =
        options.write_frame_index
            ? open_file_or_throw(options.frame_index_path, "wb+")
            : nullptr;
    std::vector<char> offsets_buffer;
    std::vector<char> dispositions_buffer(1U << 20U);
    std::vector<char> arrival_index_buffer(1U << 20U);
    std::vector<char> frame_index_buffer;
    if (offsets != nullptr) {
      offsets_buffer.resize(1U << 20U);
      std::setvbuf(offsets, offsets_buffer.data(), _IOFBF,
                   offsets_buffer.size());
    }
    std::setvbuf(dispositions, dispositions_buffer.data(), _IOFBF,
                 dispositions_buffer.size());
    std::setvbuf(arrival_index, arrival_index_buffer.data(), _IOFBF,
                 arrival_index_buffer.size());
    if (frame_index != nullptr) {
      frame_index_buffer.resize(1U << 20U);
      std::setvbuf(frame_index, frame_index_buffer.data(), _IOFBF,
                   frame_index_buffer.size());
    }
    const auto arrival_header = encode_index_header(kWxIndexMagic, 0);
    const auto frame_header = encode_index_header(kWxFrameIndexMagic, 0);
    if (!write_exact(arrival_index, arrival_header.data(),
                     arrival_header.size()) ||
        (frame_index != nullptr &&
         !write_exact(frame_index, frame_header.data(),
                      frame_header.size()))) {
      throw ArchiveError("cannot initialize output index headers");
    }
    std::uint64_t indexed_arrivals = 0;
    std::uint64_t indexed_frames = 0;
    try {
      while (true) {
        JournalRecord record;
        if (!read_journal_record(journal, record)) {
          break;
        }
        const RevisionInfo revision = classify_revision(record.revision);
        const Decision decision = static_cast<Decision>(record.decision);
        const Reason reason = static_cast<Reason>(record.reason);

        Arrival arrival;
        arrival.arrival_id = record.arrival_id;
        arrival.message_id = record.message_id;
        arrival.revision = record.revision;
        arrival.complete = record.complete;
        if (record.source_start != std::numeric_limits<std::uint64_t>::max()) {
          arrival.source_start = record.source_start;
        }
        if (record.source_end != std::numeric_limits<std::uint64_t>::max()) {
          arrival.source_end = record.source_end;
        }
        ParseResult parsed;
        parsed.ok = true;
        parsed.message_type = static_cast<MessageType>(record.message_type);
        arrival.message_type = to_string(parsed.message_type);

        AppendReceipt receipt;
        receipt.arrival_seq = record.arrival_seq;
        receipt.frame_ordinal = record.frame_ordinal;
        receipt.decision = decision;
        receipt.reason = reason;
        receipt.field_presence = record.field_presence;
        receipt.flags = record.flags;
        receipt.issues = record.issues;
        receipt.payload_length = record.payload_length;
        receipt.payload_crc32 = record.payload_crc32;
        if (decision == Decision::archived) {
          receipt.offset = record.offset;
          receipt.length = record.length;
          const auto set_optional = [&](std::uint32_t bit,
                                        std::int32_t value) {
            return (record.field_presence & bit) != 0
                       ? std::optional<std::int32_t>(value)
                       : std::nullopt;
          };
          receipt.time_ddhhmm =
              set_optional(kFieldTime, record.values[0]);
          receipt.wind_direction_deg =
              set_optional(kFieldWindDirection, record.values[1]);
          receipt.wind_speed_x10 =
              set_optional(kFieldWindSpeed, record.values[2]);
          receipt.wind_gust_x10 =
              set_optional(kFieldWindGust, record.values[3]);
          receipt.visibility_scaled =
              set_optional(kFieldVisibility, record.values[4]);
          receipt.qnh_scaled = set_optional(kFieldQnh, record.values[5]);

          if (offsets != nullptr) {
            write_text(
                offsets,
                offsets_json(record.arrival_seq, record.frame_ordinal,
                             record.offset, record.length),
                "offset report write failed");
          }
        }
        if (decision != Decision::archived) {
          write_text(
              dispositions,
              disposition_json(arrival, record.arrival_seq, record.message_id,
                               revision, decision, reason,
                               record.parsed_known ? &parsed : nullptr,
                               receipt, record.body_size),
              "disposition report write failed");
        }

        IndexRecord index_record;
        index_record.status =
            decision == Decision::archived
                ? IndexStatus::archived
                : (decision == Decision::pending_continuation
                       ? IndexStatus::pending_continuation
                       : IndexStatus::rejected_uncodable);
        index_record.reason = reason;
        index_record.arrival_seq = record.arrival_seq;
        index_record.frame_ordinal =
            decision == Decision::archived
                ? record.frame_ordinal
                : std::numeric_limits<std::uint64_t>::max();
        index_record.offset =
            decision == Decision::archived
                ? record.offset
                : std::numeric_limits<std::uint64_t>::max();
        index_record.length =
            decision == Decision::archived ? record.length : 0;
        index_record.payload_crc32 = record.payload_crc32;
        index_record.field_presence = record.field_presence;
        index_record.time_ddhhmm = record.values[0];
        index_record.wind_direction_deg = record.values[1];
        index_record.wind_speed_x10 = record.values[2];
        index_record.wind_gust_x10 = record.values[3];
        index_record.visibility_scaled = record.values[4];
        index_record.qnh_scaled = record.values[5];
        index_record.flags = record.flags;
        index_record.message_type =
            record.parsed_known
                ? static_cast<MessageType>(record.message_type)
                : MessageType::unknown;
        const auto encoded_index = encode_index_record(index_record);
        if (!write_exact(arrival_index, encoded_index.data(),
                         encoded_index.size())) {
          throw ArchiveError("arrival index write failed");
        }
        ++indexed_arrivals;
        if (decision == Decision::archived) {
          if (frame_index != nullptr &&
              !write_exact(frame_index, encoded_index.data(),
                           encoded_index.size())) {
            throw ArchiveError("frame index write failed");
          }
          ++indexed_frames;
        }
      }
      if (indexed_arrivals != arrival_count || indexed_frames != frame_count) {
        throw ArchiveError("journal/index count mismatch");
      }
      if ((offsets != nullptr && std::fflush(offsets) != 0) ||
          std::fflush(dispositions) != 0 ||
          std::fflush(arrival_index) != 0 ||
          (frame_index != nullptr && std::fflush(frame_index) != 0)) {
        throw ArchiveError("cannot flush text reports");
      }
      const auto final_arrival_header =
          encode_index_header(kWxIndexMagic, indexed_arrivals);
      const auto final_frame_header =
          encode_index_header(kWxFrameIndexMagic, indexed_frames);
      if (std::fseek(arrival_index, 0, SEEK_SET) != 0 ||
          !write_exact(arrival_index, final_arrival_header.data(),
                       final_arrival_header.size()) ||
          (frame_index != nullptr &&
           (std::fseek(frame_index, 0, SEEK_SET) != 0 ||
            !write_exact(frame_index, final_frame_header.data(),
                         final_frame_header.size()))) ||
          std::fflush(arrival_index) != 0 ||
          (frame_index != nullptr && std::fflush(frame_index) != 0)) {
        throw ArchiveError("cannot finalize output indexes");
      }
      if (options.durable_finalize) {
        if ((offsets != nullptr && ::fsync(::fileno(offsets)) != 0) ||
            ::fsync(::fileno(dispositions)) != 0 ||
            ::fsync(::fileno(arrival_index)) != 0 ||
            (frame_index != nullptr && ::fsync(::fileno(frame_index)) != 0)) {
          throw ArchiveError("cannot make output files durable");
        }
      }
      close_file(offsets);
      std::fclose(dispositions);
      dispositions = nullptr;
      std::fclose(arrival_index);
      arrival_index = nullptr;
      close_file(frame_index);
    } catch (...) {
      close_file(offsets);
      close_file(dispositions);
      close_file(arrival_index);
      close_file(frame_index);
      throw;
    }
    close_file(journal);
    std::error_code error;
    std::filesystem::remove(journal_path, error);
  }

  const char* ownership_for(const RevisionRecord& accepted,
                            const RevisionRecord& current) const {
    if (current.arrival_seq == accepted.arrival_seq) {
      return accepted.revision_class == RevisionClass::missing
                 ? "accepted_missing_revision"
                 : (accepted.revision_class == RevisionClass::unorderable
                        ? "accepted_unorderable_revision"
                        : "accepted");
    }
    const bool identical = same_payload(accepted, current);
    if (accepted.revision_class == RevisionClass::ordered) {
      if (current.revision_class == RevisionClass::ordered &&
          current.revision_rank == accepted.revision_rank) {
        return identical ? "duplicate_revision_identical"
                         : "duplicate_revision_conflict_first_wins";
      }
      if (current.revision_class == RevisionClass::ordered) {
        return current.arrival_seq < accepted.arrival_seq
                   ? "superseded_by_higher_revision"
                   : "stale_lower_revision_ignored";
      }
      if (current.revision_class == RevisionClass::unorderable) {
        return "unorderable_revision_ignored";
      }
      return "unversioned_superseded";
    }
    if (accepted.revision_class == RevisionClass::unorderable) {
      if (current.revision_class == RevisionClass::unorderable) {
        if (same_revision(accepted, current)) {
          return identical ? "duplicate_unorderable_revision_identical"
                           : "duplicate_unorderable_revision_conflict_first_wins";
        }
        return "other_unorderable_revision_ignored";
      }
      return "unversioned_superseded";
    }
    return identical ? "duplicate_missing_revision_identical"
                     : "duplicate_missing_revision_conflict_first_wins";
  }

  static int ownership_code(std::string_view ownership) {
    static constexpr std::string_view kNames[] = {
        "accepted",
        "accepted_missing_revision",
        "accepted_unorderable_revision",
        "duplicate_revision_identical",
        "duplicate_revision_conflict_first_wins",
        "superseded_by_higher_revision",
        "stale_lower_revision_ignored",
        "unorderable_revision_ignored",
        "unversioned_superseded",
        "duplicate_unorderable_revision_identical",
        "duplicate_unorderable_revision_conflict_first_wins",
        "other_unorderable_revision_ignored",
        "duplicate_missing_revision_identical",
        "duplicate_missing_revision_conflict_first_wins",
    };
    for (std::size_t i = 0; i < std::size(kNames); ++i) {
      if (kNames[i] == ownership) {
        return static_cast<int>(i);
      }
    }
    return -1;
  }

  void process_group(const std::vector<RevisionRecord>& group) {
    if (group.empty()) {
      return;
    }
    ++distinct_message_count;
    const RevisionRecord& accepted = group.front();
    std::uint64_t first_seq = std::numeric_limits<std::uint64_t>::max();
    bool has_missing = false;
    bool has_present = false;
    for (const auto& record : group) {
      first_seq = std::min(first_seq, record.arrival_seq);
      has_missing = has_missing || record.revision_class == RevisionClass::missing;
      has_present = has_present || record.revision_class != RevisionClass::missing;
    }

    std::string out;
    out.reserve(384 + group.front().message_id.size() +
                group.size() * 192);
    out += "{\"schema\":\"wx-revision-group/v1\",\"message_id\":\"";
    out += json::escape(group.front().message_id);
    out += "\",\"arrival_count\":";
    out += std::to_string(group.size());
    out += ",\"first_arrival_seq\":";
    out += std::to_string(first_seq);
    out += ",\"accepted_arrival_seq\":";
    out += std::to_string(accepted.arrival_seq);
    out += ",\"accepted_frame_ordinal\":";
    out += std::to_string(accepted.frame_ordinal);
    out += ",\"accepted_revision\":";
    out += accepted.revision_class == RevisionClass::missing
               ? "null"
               : "\"" + json::escape(accepted.revision) + "\"";
    out += ",\"accepted_revision_class\":\"";
    out += revision_class_name(accepted.revision_class);
    out += "\",\"revision_presence\":\"";
    out += has_missing && has_present ? "mixed"
                                     : (has_missing ? "missing" : "present");
    out += "\",\"arrivals\":[";
    for (std::size_t i = 0; i < group.size(); ++i) {
      if (i != 0) {
        out += ",";
      }
      const auto& record = group[i];
      out += "[";
      out += std::to_string(record.arrival_seq);
      out += ",";
      out += record.revision_class == RevisionClass::missing
                 ? "null"
                 : "\"" + json::escape(record.revision) + "\"";
      out += ",";
      out += std::to_string(
          ownership_code(ownership_for(accepted, record)));
      out += ",";
      out += record.arrival_seq == accepted.arrival_seq ? "1" : "0";
      out += "]";
    }
    out += "]}\n";
    write_text(revisions, out, "revision report write failed");
  }

  void process_sorted_record(const RevisionRecord& record,
                             std::vector<RevisionRecord>& group) {
    if (!group.empty() && group.front().message_id != record.message_id) {
      process_group(group);
      group.clear();
    }
    group.push_back(record);
  }

  void process_revisions() {
    revisions = open_file_or_throw(options.revisions_path, "wb");
    revisions_buffer.resize(1U << 20U);
    std::setvbuf(revisions, revisions_buffer.data(), _IOFBF,
                 revisions_buffer.size());

    std::vector<RevisionRecord> group;
    if (revision_runs.empty()) {
      std::sort(revision_chunk.begin(), revision_chunk.end(),
                revision_order_less);
      for (const auto& record : revision_chunk) {
        process_sorted_record(record, group);
      }
    } else {
      flush_revision_run();
      struct Item {
        RevisionRecord record;
        std::size_t run = 0;
      };
      struct Greater {
        bool operator()(const Item& left, const Item& right) const {
          return revision_order_less(right.record, left.record);
        }
      };
      struct RunReader {
        std::FILE* file = nullptr;
        std::vector<char> buffer;
      };
      std::vector<RunReader> readers(revision_runs.size());
      try {
        for (std::size_t i = 0; i < revision_runs.size(); ++i) {
          readers[i].file =
              std::fopen(revision_runs[i].string().c_str(), "rb");
          if (readers[i].file == nullptr) {
            throw ArchiveError("cannot reopen revision run");
          }
          readers[i].buffer.resize(64U << 10U);
          std::setvbuf(readers[i].file, readers[i].buffer.data(), _IOFBF,
                       readers[i].buffer.size());
        }
        std::priority_queue<Item, std::vector<Item>, Greater> queue;
        for (std::size_t i = 0; i < readers.size(); ++i) {
          RevisionRecord record;
          if (read_revision_record(readers[i].file, record)) {
            queue.push(Item{std::move(record), i});
          }
        }
        while (!queue.empty()) {
          Item item = queue.top();
          queue.pop();
          process_sorted_record(item.record, group);
          RevisionRecord next;
          if (read_revision_record(readers[item.run].file, next)) {
            item.record = std::move(next);
            queue.push(std::move(item));
          }
        }
      } catch (...) {
        for (auto& reader : readers) {
          close_file(reader.file);
        }
        throw;
      }
      for (auto& reader : readers) {
        close_file(reader.file);
      }
    }
    process_group(group);
    if (std::fflush(revisions) != 0) {
      throw ArchiveError("cannot flush revision report");
    }
    for (const auto& path : revision_runs) {
      std::error_code error;
      std::filesystem::remove(path, error);
    }
    revision_runs.clear();
    revision_chunk.clear();
  }

  void sync_if_requested(std::FILE* file) {
    if (!options.durable_finalize) {
      return;
    }
    if (std::fflush(file) != 0 || ::fsync(::fileno(file)) != 0) {
      throw ArchiveError("fsync failed");
    }
  }

  ArchiveSummary finish() {
    if (finished) {
      return final_summary;
    }
    join_writer(true);
    if (std::fflush(archive) != 0) {
      throw ArchiveError("archive flush failed");
    }
    const auto revision_partition_start = Clock::now();
    build_revision_runs();
    const auto revision_partition_end = Clock::now();
    sync_if_requested(archive);
    const auto materialize_start = Clock::now();
    write_text_reports();
    const auto materialize_end = Clock::now();
    const auto revision_process_start = Clock::now();
    process_revisions();
    const auto revision_process_end = Clock::now();
    sync_if_requested(revisions);

    ended = Clock::now();
    const auto elapsed =
        std::chrono::duration_cast<std::chrono::nanoseconds>(ended - started)
            .count();
    final_summary.arrival_count = arrival_count;
    final_summary.archived_count = frame_count;
    final_summary.pending_count = pending_count;
    final_summary.rejected_count = rejected_count;
    final_summary.distinct_message_count = distinct_message_count;
    final_summary.archive_bytes = archive_offset;
    final_summary.elapsed_ns = static_cast<std::uint64_t>(elapsed);
    final_summary.max_append_ns = max_append_ns;
    final_summary.max_append_wall_ns = max_append_wall_ns;
    final_summary.p95_append_ns = percentile_latency(0.95);
    const double seconds =
        static_cast<double>(std::max<std::int64_t>(elapsed, 1)) / 1.0e9;
    final_summary.completed_per_second =
        static_cast<double>(arrival_count) / seconds;
    final_summary.archive_bytes_per_second =
        static_cast<double>(archive_offset) / seconds;
    final_summary.peak_rss_kib = peak_rss_kib();

    std::string summary;
    summary.reserve(768);
    summary += "{\"schema\":\"wx-archive-summary/v1\",\"arrivals\":";
    summary += std::to_string(final_summary.arrival_count);
    summary += ",\"archived\":";
    summary += std::to_string(final_summary.archived_count);
    summary += ",\"pending_continuation\":";
    summary += std::to_string(final_summary.pending_count);
    summary += ",\"rejected_uncodable\":";
    summary += std::to_string(final_summary.rejected_count);
    summary += ",\"distinct_messages\":";
    summary += std::to_string(final_summary.distinct_message_count);
    summary += ",\"archive_bytes\":";
    summary += std::to_string(final_summary.archive_bytes);
    summary += ",\"elapsed_ns\":";
    summary += std::to_string(final_summary.elapsed_ns);
    summary += ",\"completed_per_second\":";
    summary += std::to_string(final_summary.completed_per_second);
    summary += ",\"archive_bytes_per_second\":";
    summary += std::to_string(final_summary.archive_bytes_per_second);
    summary += ",\"max_append_ns\":";
    summary += std::to_string(final_summary.max_append_ns);
    summary += ",\"max_append_wall_ns\":";
    summary += std::to_string(final_summary.max_append_wall_ns);
    summary += ",\"latency_clock\":\"thread_cpu_time\"";
    summary += ",\"append_wall_total_ns\":";
    summary += std::to_string(append_wall_total_ns);
    summary += ",\"revision_partition_ns\":";
    summary += std::to_string(
        std::chrono::duration_cast<std::chrono::nanoseconds>(
            revision_partition_end - revision_partition_start)
            .count());
    summary += ",\"materialize_ns\":";
    summary += std::to_string(
        std::chrono::duration_cast<std::chrono::nanoseconds>(
            materialize_end - materialize_start)
            .count());
    summary += ",\"revision_report_ns\":";
    summary += std::to_string(
        std::chrono::duration_cast<std::chrono::nanoseconds>(
            revision_process_end - revision_process_start)
            .count());
    summary += ",\"p95_append_ns\":";
    summary += std::to_string(final_summary.p95_append_ns);
    summary += ",\"peak_rss_kib\":";
    summary += std::to_string(final_summary.peak_rss_kib);
    summary += ",\"write_offsets_jsonl\":";
    summary += options.write_offsets_jsonl ? "true" : "false";
    summary += ",\"write_frame_index\":";
    summary += options.write_frame_index ? "true" : "false";
    summary += ",\"writer_queue_waits\":";
    summary += std::to_string(writer_queue_waits);
    summary += ",\"outputs\":{\"archive\":\"";
    summary += json::escape(options.archive_path.string());
    summary += "\",\"arrival_index\":\"";
    summary += json::escape(options.arrival_index_path.string());
    summary += "\",\"frame_index\":\"";
    summary += json::escape(options.frame_index_path.string());
    summary += "\",\"offsets\":\"";
    summary += json::escape(options.offsets_path.string());
    summary += "\",\"dispositions\":\"";
    summary += json::escape(options.dispositions_path.string());
    summary += "\",\"revisions\":\"";
    summary += json::escape(options.revisions_path.string());
    summary += "\"}}\n";
    std::FILE* summary_file = open_file_or_throw(options.summary_path, "wb");
    try {
      write_text(summary_file, summary, "summary write failed");
      if (std::fflush(summary_file) != 0) {
        throw ArchiveError("summary flush failed");
      }
      std::fclose(summary_file);
      summary_file = nullptr;
    } catch (...) {
      close_file(summary_file);
      throw;
    }

    finished = true;
    return final_summary;
  }

  AppendReceipt append(const Arrival& arrival) {
    if (finished) {
      throw ArchiveError("append called after finish");
    }
    const auto begin = Clock::now();
    const std::uint64_t cpu_begin = thread_cpu_ns();
    AppendReceipt receipt;
    receipt.arrival_seq = arrival_count++;
    const std::uint64_t sequence = receipt.arrival_seq;
    const RevisionInfo revision = classify_revision(arrival.revision);

    ParseResult parsed;
    bool parsed_attempted = false;
    const bool complete = arrival.complete;
    bool archived = false;
    Reason reason = Reason::ok;
    std::vector<FieldIssue> issues;
    std::string message_id = effective_message_id(arrival, nullptr, sequence);

    if (!complete) {
      reason = Reason::truncated_at_boundary;
      issues.push_back(FieldIssue{
          "boundary", "", "message boundary marks the report incomplete"});
    } else if (arrival.body.empty()) {
      reason = Reason::empty_body;
      issues.push_back(FieldIssue{"body", "", "report body is empty"});
    } else if (arrival.source_start.has_value() ||
               arrival.source_end.has_value()) {
      if (!arrival.source_start.has_value() ||
          !arrival.source_end.has_value() ||
          *arrival.source_end < *arrival.source_start ||
          *arrival.source_end - *arrival.source_start != arrival.body.size()) {
        reason = Reason::boundary_length_mismatch;
        issues.push_back(FieldIssue{
            "boundary", "",
            "source_start/source_end must span exactly body.size() bytes"});
      }
    }

    if (reason == Reason::ok) {
      parsed = parse_metar(arrival.body, arrival.message_type, arrival.station,
                           arrival.units);
      parsed_attempted = true;
      message_id = effective_message_id(arrival, &parsed, sequence);
      if (!parsed.ok) {
        reason = parsed.reason;
        issues = parsed.issues;
      } else if (arrival.body.size() >
                 static_cast<std::size_t>(
                     std::numeric_limits<std::uint32_t>::max() - 64U)) {
        reason = Reason::body_too_large;
        issues.push_back(
            FieldIssue{"body", "", "body exceeds 32-bit frame payload limit"});
      } else {
        archived = true;
      }
    }
    FrameHeader header;
    std::uint64_t frame_length = 0;
    std::uint32_t payload_crc = 0;
    std::uint32_t field_presence = 0;
    std::string frame_bytes;

    if (archived) {
      header.arrival_seq = sequence;
      header.payload_length = static_cast<std::uint32_t>(arrival.body.size());
      header.message_type = parsed.message_type;
      header.flags = parsed.fields.flags;
      const auto set_if = [&](std::uint32_t bit,
                              const std::optional<std::int32_t>& value,
                              std::int32_t& destination) {
        if (value.has_value()) {
          field_presence |= bit;
          destination = *value;
        }
      };
      set_if(kFieldTime, parsed.fields.time_ddhhmm, header.time_ddhhmm);
      set_if(kFieldWindDirection, parsed.fields.wind_direction_deg,
             header.wind_direction_deg);
      set_if(kFieldWindSpeed, parsed.fields.wind_speed_x10,
             header.wind_speed_x10);
      set_if(kFieldWindGust, parsed.fields.wind_gust_x10,
             header.wind_gust_x10);
      set_if(kFieldVisibility, parsed.fields.visibility_scaled,
             header.visibility_scaled);
      set_if(kFieldQnh, parsed.fields.qnh_scaled, header.qnh_scaled);
      header.field_presence = field_presence;
      header.payload_crc32 = crc32(arrival.body);
      payload_crc = header.payload_crc32;
      const auto encoded = encode_frame_header(header);
      const std::uint64_t offset = archive_offset;
      frame_bytes.reserve(encoded.size() + arrival.body.size());
      frame_bytes.append(reinterpret_cast<const char*>(encoded.data()),
                         encoded.size());
      frame_bytes.append(arrival.body);
      archive_offset += frame_bytes.size();
      frame_length = frame_bytes.size();

      receipt.decision = Decision::archived;
      receipt.frame_ordinal = frame_count++;
      receipt.offset = offset;
      receipt.length = frame_length;
      receipt.payload_length = header.payload_length;
      receipt.payload_crc32 = payload_crc;
      receipt.time_ddhhmm = header.field_presence & kFieldTime
                                ? std::optional<std::int32_t>(header.time_ddhhmm)
                                : std::nullopt;
      receipt.wind_direction_deg =
          header.field_presence & kFieldWindDirection
              ? std::optional<std::int32_t>(header.wind_direction_deg)
              : std::nullopt;
      receipt.wind_speed_x10 =
          header.field_presence & kFieldWindSpeed
              ? std::optional<std::int32_t>(header.wind_speed_x10)
              : std::nullopt;
      receipt.wind_gust_x10 =
          header.field_presence & kFieldWindGust
              ? std::optional<std::int32_t>(header.wind_gust_x10)
              : std::nullopt;
      receipt.visibility_scaled =
          header.field_presence & kFieldVisibility
              ? std::optional<std::int32_t>(header.visibility_scaled)
              : std::nullopt;
      receipt.qnh_scaled =
          header.field_presence & kFieldQnh
              ? std::optional<std::int32_t>(header.qnh_scaled)
              : std::nullopt;
    } else {
      const bool pending = reason == Reason::truncated_at_boundary;
      receipt.decision = pending ? Decision::pending_continuation
                                 : Decision::rejected_uncodable;
      if (pending) {
        ++pending_count;
      } else {
        ++rejected_count;
      }
      receipt.reason = reason;
      receipt.field_presence = field_presence;
      receipt.issues = issues;

    }
    receipt.reason = reason;
    receipt.field_presence = field_presence;
    receipt.flags = header.flags;
    if (archived) {
      receipt.issues.clear();
    } else {
      receipt.issues = std::move(issues);
    }

    JournalRecord journal_record;
    journal_record.arrival_seq = sequence;
    journal_record.frame_ordinal =
        receipt.decision == Decision::archived
            ? receipt.frame_ordinal
            : std::numeric_limits<std::uint64_t>::max();
    journal_record.offset = receipt.offset.value_or(
        std::numeric_limits<std::uint64_t>::max());
    journal_record.length = receipt.length.value_or(0);
    journal_record.body_size = arrival.body.size();
    journal_record.body_hash =
        receipt.decision == Decision::archived ? fnv1a64(arrival.body) : 0;
    journal_record.source_start = arrival.source_start.value_or(
        std::numeric_limits<std::uint64_t>::max());
    journal_record.source_end = arrival.source_end.value_or(
        std::numeric_limits<std::uint64_t>::max());
    journal_record.payload_length = receipt.payload_length.value_or(0);
    journal_record.payload_crc32 = receipt.payload_crc32.value_or(0);
    journal_record.field_presence = field_presence;
    journal_record.flags = header.flags;
    journal_record.message_type = parsed_attempted
                                      ? static_cast<std::uint32_t>(
                                            parsed.message_type)
                                      : 0;
    journal_record.reason = static_cast<std::uint32_t>(reason);
    journal_record.values[0] = receipt.time_ddhhmm.value_or(0);
    journal_record.values[1] = receipt.wind_direction_deg.value_or(0);
    journal_record.values[2] = receipt.wind_speed_x10.value_or(0);
    journal_record.values[3] = receipt.wind_gust_x10.value_or(0);
    journal_record.values[4] = receipt.visibility_scaled.value_or(0);
    journal_record.values[5] = receipt.qnh_scaled.value_or(0);
    journal_record.decision = static_cast<std::uint8_t>(receipt.decision);
    journal_record.complete = arrival.complete;
    journal_record.parsed_known = parsed_attempted;
    journal_record.arrival_id = arrival.arrival_id;
    journal_record.message_id = message_id;
    journal_record.revision = revision.display;
    journal_record.issues = receipt.issues;
    submit_job(std::move(frame_bytes), std::move(journal_record));

    const std::uint64_t wall_ns = static_cast<std::uint64_t>(
        std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now() -
                                                            begin)
            .count());
    const std::uint64_t cpu_end = thread_cpu_ns();
    record_latency(cpu_end >= cpu_begin ? cpu_end - cpu_begin : 0, wall_ns);
    return receipt;
  }
};

ArchiveWriter::ArchiveWriter(ArchiveOptions options)
    : impl_(std::make_unique<Impl>(std::move(options))) {}

ArchiveWriter::~ArchiveWriter() = default;
ArchiveWriter::ArchiveWriter(ArchiveWriter&&) noexcept = default;
ArchiveWriter& ArchiveWriter::operator=(ArchiveWriter&&) noexcept = default;

AppendReceipt ArchiveWriter::append(const Arrival& arrival) {
  return impl_->append(arrival);
}

ArchiveSummary ArchiveWriter::finish() { return impl_->finish(); }

struct ArchiveReader::Impl {
  int archive_fd = -1;
  int arrival_index_fd = -1;
  int frame_index_fd = -1;
  std::uint64_t arrivals = 0;
  mutable std::uint64_t frames = 0;
  mutable bool frames_known = false;

  Impl(const std::filesystem::path& archive_path,
       const std::filesystem::path& arrival_index_path,
       const std::filesystem::path& frame_index_path) {
    archive_fd = ::open(archive_path.string().c_str(), O_RDONLY);
    arrival_index_fd =
        ::open(arrival_index_path.string().c_str(), O_RDONLY);
    if (!frame_index_path.empty()) {
      frame_index_fd = ::open(frame_index_path.string().c_str(), O_RDONLY);
    }
    if (archive_fd < 0 || arrival_index_fd < 0 ||
        (!frame_index_path.empty() && frame_index_fd < 0)) {
      close_all();
      throw ArchiveError("cannot open archive for reading");
    }
    std::array<std::uint8_t, kWxIndexHeaderSize> arrival_header{};
    if (!pread_exact(arrival_index_fd, arrival_header.data(),
                     arrival_header.size(), 0) ||
        !decode_index_header(arrival_header, kWxIndexMagic, arrivals)) {
      close_all();
      throw ArchiveError("invalid archive index header");
    }
    if (frame_index_fd >= 0) {
      std::array<std::uint8_t, kWxIndexHeaderSize> frame_header{};
      if (!pread_exact(frame_index_fd, frame_header.data(),
                       frame_header.size(), 0) ||
          !decode_index_header(frame_header, kWxFrameIndexMagic, frames)) {
        close_all();
        throw ArchiveError("invalid frame index header");
      }
      frames_known = true;
    }
  }

  ~Impl() { close_all(); }

  void close_all() noexcept {
    if (archive_fd >= 0) {
      ::close(archive_fd);
      archive_fd = -1;
    }
    if (arrival_index_fd >= 0) {
      ::close(arrival_index_fd);
      arrival_index_fd = -1;
    }
    if (frame_index_fd >= 0) {
      ::close(frame_index_fd);
      frame_index_fd = -1;
    }
  }

  static bool pread_exact(int fd, void* data, std::size_t size,
                          std::uint64_t offset) {
    auto* cursor = static_cast<std::uint8_t*>(data);
    std::size_t remaining = size;
    while (remaining > 0) {
      const ssize_t got =
          ::pread(fd, cursor, remaining, static_cast<off_t>(offset));
      if (got <= 0) {
        return false;
      }
      cursor += got;
      remaining -= static_cast<std::size_t>(got);
      offset += static_cast<std::uint64_t>(got);
    }
    return true;
  }

  void ensure_frame_count() const {
    if (frames_known) {
      return;
    }
    frames = 0;
    std::array<std::uint8_t, kWxIndexRecordSize> bytes{};
    for (std::uint64_t i = 0; i < arrivals; ++i) {
      const std::uint64_t offset =
          kWxIndexHeaderSize + i * kWxIndexRecordSize;
      if (!pread_exact(arrival_index_fd, bytes.data(), bytes.size(), offset)) {
        throw ArchiveError("arrival index is truncated");
      }
      IndexRecord record;
      if (!decode_index_record(bytes, record)) {
        throw ArchiveError("arrival index record is invalid");
      }
      if (record.status == IndexStatus::archived) {
        ++frames;
      }
    }
    frames_known = true;
  }

  IndexRecord read_record(int fd, std::uint64_t ordinal,
                          std::uint64_t count) const {
    if (ordinal >= count) {
      throw ArchiveError("index ordinal out of range");
    }
    const std::uint64_t offset =
        kWxIndexHeaderSize + ordinal * kWxIndexRecordSize;
    if (offset < kWxIndexHeaderSize ||
        offset > static_cast<std::uint64_t>(
                     std::numeric_limits<off_t>::max())) {
      throw ArchiveError("index offset overflow");
    }
    std::array<std::uint8_t, kWxIndexRecordSize> bytes{};
    if (!pread_exact(fd, bytes.data(), bytes.size(), offset)) {
      throw ArchiveError("index record read failed");
    }
    IndexRecord record;
    std::string error;
    if (!decode_index_record(bytes, record, &error)) {
      throw ArchiveError(error);
    }
    return record;
  }

  ReadResult read(const IndexRecord& record,
                  std::uint64_t expected_seq) const {
    if (record.status != IndexStatus::archived) {
      throw ArchiveError(std::string("arrival is not archived: ") +
                         to_string(record.reason));
    }
    if (record.arrival_seq != expected_seq) {
      throw ArchiveError("index arrival sequence mismatch");
    }
    if (record.length < kWxFrameHeaderSize ||
        record.offset > std::numeric_limits<std::uint64_t>::max() -
                            record.length ||
        record.offset + record.length >
            static_cast<std::uint64_t>(
                std::numeric_limits<off_t>::max())) {
      throw ArchiveError("archive interval is invalid");
    }
    std::array<std::uint8_t, kWxFrameHeaderSize> header_bytes{};
    if (!pread_exact(archive_fd, header_bytes.data(), header_bytes.size(),
                     record.offset)) {
      throw ArchiveError("frame header read failed");
    }
    FrameHeader header;
    std::string error;
    if (!decode_frame_header(header_bytes, header, &error)) {
      throw ArchiveError(error);
    }
    if (header.arrival_seq != expected_seq ||
        header.payload_length + kWxFrameHeaderSize != record.length) {
      throw ArchiveError("frame header and index disagree");
    }
    std::string body(header.payload_length, '\0');
    if (!pread_exact(archive_fd, body.data(), body.size(),
                     record.offset + kWxFrameHeaderSize)) {
      throw ArchiveError("frame payload read failed");
    }
    if (crc32(body) != header.payload_crc32) {
      throw ArchiveError("frame payload CRC mismatch");
    }
    ReadResult result;
    result.index = record;
    result.header = header;
    result.body = std::move(body);
    return result;
  }
};

ArchiveReader::ArchiveReader(std::filesystem::path archive_path,
                             std::filesystem::path arrival_index_path,
                             std::filesystem::path frame_index_path)
    : impl_(std::make_unique<Impl>(archive_path, arrival_index_path,
                                   frame_index_path)) {}

ArchiveReader::~ArchiveReader() = default;
ArchiveReader::ArchiveReader(ArchiveReader&&) noexcept = default;
ArchiveReader& ArchiveReader::operator=(ArchiveReader&&) noexcept = default;

ReadResult ArchiveReader::read_arrival(std::uint64_t arrival_seq) const {
  const IndexRecord record =
      impl_->read_record(impl_->arrival_index_fd, arrival_seq,
                         impl_->arrivals);
  if (record.arrival_seq != arrival_seq) {
    throw ArchiveError("arrival index sequence mismatch");
  }
  return impl_->read(record, arrival_seq);
}

ReadResult ArchiveReader::read_frame(std::uint64_t frame_ordinal) const {
  if (impl_->frame_index_fd < 0) {
    std::array<std::uint8_t, kWxIndexRecordSize> bytes{};
    for (std::uint64_t i = 0; i < impl_->arrivals; ++i) {
      const std::uint64_t offset =
          kWxIndexHeaderSize + i * kWxIndexRecordSize;
      if (!Impl::pread_exact(impl_->arrival_index_fd, bytes.data(),
                             bytes.size(), offset)) {
        throw ArchiveError("arrival index is truncated");
      }
      IndexRecord record;
      if (!decode_index_record(bytes, record)) {
        throw ArchiveError("arrival index record is invalid");
      }
      if (record.status == IndexStatus::archived &&
          record.frame_ordinal == frame_ordinal) {
        return impl_->read(record, record.arrival_seq);
      }
    }
    throw ArchiveError("frame ordinal out of range");
  }
  const IndexRecord record =
      impl_->read_record(impl_->frame_index_fd, frame_ordinal,
                         impl_->frames);
  return impl_->read(record, record.arrival_seq);
}

std::uint64_t ArchiveReader::arrival_count() const { return impl_->arrivals; }

std::uint64_t ArchiveReader::frame_count() const {
  impl_->ensure_frame_count();
  return impl_->frames;
}

}  // namespace wxarchive
