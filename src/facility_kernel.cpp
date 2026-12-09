#include "facility_kernel/facility_kernel.h"

#include <algorithm>
#include <charconv>
#include <cstdio>
#include <cstdlib>
#include <cstdint>
#include <cstring>
#include <ctime>
#include <memory>
#include <new>
#include <string>
#include <string_view>
#include <unordered_map>
#include <vector>

namespace {

constexpr const char *kSchema = "facility-kernel-result/1";
constexpr size_t kMaxStoredParseErrors = 16;

bool take_segment(std::string_view &rest, std::string_view &segment) {
  if (rest.empty()) {
    return false;
  }
  const size_t separator = rest.find('|');
  if (separator == std::string_view::npos) {
    segment = rest;
    rest = {};
  } else {
    segment = rest.substr(0, separator);
    rest.remove_prefix(separator + 1);
  }
  return true;
}

bool take_field(std::string_view &rest, std::string_view key,
                std::string_view &value) {
  std::string_view segment;
  if (!take_segment(rest, segment)) {
    return false;
  }
  if (segment.size() < key.size() ||
      segment.compare(0, key.size(), key) != 0) {
    return false;
  }
  value = segment.substr(key.size());
  return !value.empty();
}

bool parse_capacity(std::string_view text, uint64_t &capacity) {
  if (text.empty()) {
    return false;
  }
  uint64_t value = 0;
  const char *begin = text.data();
  const char *end = begin + text.size();
  const auto result = std::from_chars(begin, end, value);
  if (result.ec != std::errc{} || result.ptr != end) {
    return false;
  }
  capacity = value;
  return true;
}

void append_json_string(std::string &output, std::string_view value) {
  output.push_back('"');
  size_t segment_start = 0;
  for (size_t index = 0; index < value.size(); ++index) {
    const unsigned char byte = static_cast<unsigned char>(value[index]);
    if (byte != '"' && byte != '\\' && byte >= 0x20) {
      continue;
    }
    output.append(value.data() + segment_start, index - segment_start);
    switch (byte) {
    case '"':
      output += "\\\"";
      break;
    case '\\':
      output += "\\\\";
      break;
    case '\b':
      output += "\\b";
      break;
    case '\f':
      output += "\\f";
      break;
    case '\n':
      output += "\\n";
      break;
    case '\r':
      output += "\\r";
      break;
    case '\t':
      output += "\\t";
      break;
    default:
      char escaped[7];
      std::snprintf(escaped, sizeof(escaped), "\\u%04x",
                     static_cast<unsigned>(byte));
      output += escaped;
      break;
    }
    segment_start = index + 1;
  }
  output.append(value.data() + segment_start, value.size() - segment_start);
  output.push_back('"');
}

void append_u64(std::string &output, uint64_t value) {
  output += std::to_string(value);
}

struct FacilityRecord {
  std::string id;
  std::string district;
  std::string open_hours;
  uint64_t capacity = 0;
  std::string status;
  std::string name;
};

bool same_facility(const FacilityRecord &left, const FacilityRecord &right) {
  return left.id == right.id && left.district == right.district &&
         left.open_hours == right.open_hours &&
         left.capacity == right.capacity &&
         left.status == right.status && left.name == right.name;
}

struct DistrictAggregate {
  std::string district;
  uint64_t all_facility_count = 0;
  uint64_t total_capacity = 0;
  uint64_t candidate_facility_count = 0;
  uint64_t available_slots = 0;
};

struct StatusAggregate {
  std::string status;
  uint64_t unique_facility_count = 0;
};

} // namespace

struct fk_session {
  fk_options options{};
  std::string status_filter;

  std::string buffer;

  uint64_t bytes_processed = 0;
  uint64_t physical_records = 0;
  uint64_t valid_records = 0;
  uint64_t unique_facilities = 0;
  uint64_t duplicate_records = 0;
  uint64_t invalid_records = 0;
  uint64_t conflicting_duplicates = 0;

  std::vector<FacilityRecord> facilities;
  std::unordered_map<std::string, uint32_t> id_index;
  std::unordered_map<std::string, uint32_t> district_index;
  std::vector<DistrictAggregate> districts;
  std::unordered_map<std::string, uint32_t> status_index;
  std::vector<StatusAggregate> statuses;
  std::vector<std::string> parse_errors;

  bool finished = false;
};

struct fk_owned_result {
  fk_result result;
  std::string json_storage;
};

namespace {

bool parse_snapshot_line(std::string_view line, FacilityRecord &record,
                         std::string &error) {
  std::string_view rest = line;
  std::string_view magic;
  if (!take_segment(rest, magic) || magic != "FAC/1") {
    error = "missing FAC/1 record marker";
    return false;
  }

  std::string_view id;
  std::string_view district;
  std::string_view open_hours;
  std::string_view capacity_text;
  std::string_view status;
  std::string_view name;

  if (!take_field(rest, "ID=", id) ||
      !take_field(rest, "D=", district) ||
      !take_field(rest, "H=", open_hours) ||
      !take_field(rest, "C=", capacity_text) ||
      !take_field(rest, "S=", status) ||
      !take_field(rest, "N=", name)) {
    error = "missing or misordered field label";
    return false;
  }
  if (!rest.empty()) {
    error = "unexpected bytes after name field";
    return false;
  }

  uint64_t capacity = 0;
  if (!parse_capacity(capacity_text, capacity)) {
    error = "invalid capacity";
    return false;
  }

  record.id.assign(id);
  record.district.assign(district);
  record.open_hours.assign(open_hours);
  record.capacity = capacity;
  record.status.assign(status);
  record.name.assign(name);
  return true;
}

void store_parse_error(fk_session *session, const std::string &message,
                       std::string_view line) {
  ++session->invalid_records;
  if (session->parse_errors.size() < kMaxStoredParseErrors) {
    std::string preview(line.substr(0, std::min<size_t>(line.size(), 128)));
    session->parse_errors.push_back(message + ": " + preview);
  }
}

void accept_valid_record(fk_session *session, FacilityRecord &record) {
  ++session->valid_records;

  const auto id_insert =
      session->id_index.emplace(record.id,
                                static_cast<uint32_t>(session->facilities.size()));
  if (!id_insert.second) {
    ++session->duplicate_records;
    const FacilityRecord &first =
        session->facilities[id_insert.first->second];
    if (!same_facility(first, record)) {
      ++session->conflicting_duplicates;
    }
    return;
  }

  session->facilities.push_back(std::move(record));
  const FacilityRecord &stored = session->facilities.back();
  session->unique_facilities = session->facilities.size();

  const auto district_insert = session->district_index.emplace(
      stored.district, static_cast<uint32_t>(session->districts.size()));
  if (district_insert.second) {
    session->districts.push_back(DistrictAggregate{stored.district, 0, 0, 0, 0});
  }
  DistrictAggregate &district =
      session->districts[district_insert.first->second];
  ++district.all_facility_count;
  district.total_capacity += stored.capacity;
  if (session->status_filter.empty() ||
      stored.status == session->status_filter) {
    ++district.candidate_facility_count;
    district.available_slots += stored.capacity;
  }

  const auto status_insert = session->status_index.emplace(
      stored.status, static_cast<uint32_t>(session->statuses.size()));
  if (status_insert.second) {
    session->statuses.push_back(StatusAggregate{stored.status, 0});
  }
  ++session->statuses[status_insert.first->second].unique_facility_count;
}

void process_complete_line(fk_session *session, std::string_view line) {
  ++session->physical_records;
  FacilityRecord record;
  std::string error;
  if (!parse_snapshot_line(line, record, error)) {
    store_parse_error(session, error, line);
    return;
  }
  accept_valid_record(session, record);
}

std::string build_result_json(const fk_session *session) {
  std::vector<const FacilityRecord *> candidates;
  candidates.reserve(session->facilities.size());
  for (const FacilityRecord &facility : session->facilities) {
    if (session->status_filter.empty() ||
        facility.status == session->status_filter) {
      candidates.push_back(&facility);
    }
  }
  std::sort(candidates.begin(), candidates.end(),
            [](const FacilityRecord *left, const FacilityRecord *right) {
              return left->id < right->id;
            });

  std::vector<DistrictAggregate> districts = session->districts;
  std::sort(districts.begin(), districts.end(),
            [](const DistrictAggregate &left, const DistrictAggregate &right) {
              return left.district < right.district;
            });

  std::vector<StatusAggregate> statuses = session->statuses;
  std::sort(statuses.begin(), statuses.end(),
            [](const StatusAggregate &left, const StatusAggregate &right) {
              return left.status < right.status;
            });

  std::string json;
  json.reserve(512 + candidates.size() * 190 + districts.size() * 160 +
               statuses.size() * 80 + session->parse_errors.size() * 200);

  json += "{\n";
  json += "  \"schema\": \"";
  json += kSchema;
  json += "\",\n";
  json += "  \"abi_version\": ";
  append_u64(json, FK_ABI_VERSION);
  json += ",\n";
  json += "  \"status_filter\": ";
  append_json_string(json, session->status_filter);
  json += ",\n";

  json += "  \"counts\": {\n";
  struct CountRow {
    const char *name;
    uint64_t value;
  };
  const CountRow counts[] = {
      {"bytes_processed", session->bytes_processed},
      {"physical_records", session->physical_records},
      {"valid_records", session->valid_records},
      {"unique_facilities", session->unique_facilities},
      {"duplicate_records", session->duplicate_records},
      {"invalid_records", session->invalid_records},
      {"conflicting_duplicates", session->conflicting_duplicates},
      {"candidate_facilities", static_cast<uint64_t>(candidates.size())},
      {"district_count", static_cast<uint64_t>(districts.size())},
      {"status_filter_matched", static_cast<uint64_t>(candidates.size())},
  };
  for (size_t i = 0; i < sizeof(counts) / sizeof(counts[0]); ++i) {
    json += "    \"";
    json += counts[i].name;
    json += "\": ";
    append_u64(json, counts[i].value);
    json += i + 1 == sizeof(counts) / sizeof(counts[0]) ? "\n" : ",\n";
  }
  json += "  },\n";

  json += "  \"candidates\": [\n";
  for (size_t i = 0; i < candidates.size(); ++i) {
    const FacilityRecord &facility = *candidates[i];
    json += "    {\"id\": ";
    append_json_string(json, facility.id);
    json += ", \"district\": ";
    append_json_string(json, facility.district);
    json += ", \"open_hours\": ";
    append_json_string(json, facility.open_hours);
    json += ", \"capacity\": ";
    append_u64(json, facility.capacity);
    json += ", \"status\": ";
    append_json_string(json, facility.status);
    json += ", \"name\": ";
    append_json_string(json, facility.name);
    json += i + 1 == candidates.size() ? "}\n" : "},\n";
  }
  json += "  ],\n";

  json += "  \"district_stats\": [\n";
  for (size_t i = 0; i < districts.size(); ++i) {
    const DistrictAggregate &district = districts[i];
    json += "    {\"district\": ";
    append_json_string(json, district.district);
    json += ", \"all_facility_count\": ";
    append_u64(json, district.all_facility_count);
    json += ", \"total_capacity\": ";
    append_u64(json, district.total_capacity);
    json += ", \"candidate_facility_count\": ";
    append_u64(json, district.candidate_facility_count);
    json += ", \"available_slots\": ";
    append_u64(json, district.available_slots);
    json += i + 1 == districts.size() ? "}\n" : "},\n";
  }
  json += "  ],\n";

  json += "  \"status_filter_result\": {\n";
  json += "    \"requested_status\": ";
  append_json_string(json, session->status_filter);
  json += ",\n";
  json += "    \"matched_count\": ";
  append_u64(json, candidates.size());
  json += ",\n";
  json += "    \"facility_ids\": [";
  for (size_t i = 0; i < candidates.size(); ++i) {
    if (i != 0) {
      json += ", ";
    }
    append_json_string(json, candidates[i]->id);
  }
  json += "]\n  },\n";

  json += "  \"status_counts\": [\n";
  for (size_t i = 0; i < statuses.size(); ++i) {
    json += "    {\"status\": ";
    append_json_string(json, statuses[i].status);
    json += ", \"unique_facility_count\": ";
    append_u64(json, statuses[i].unique_facility_count);
    json += i + 1 == statuses.size() ? "}\n" : "},\n";
  }
  json += "  ],\n";

  json += "  \"diagnostics\": {\n";
  json += "    \"parse_error_count\": ";
  append_u64(json, session->invalid_records);
  json += ",\n";
  json += "    \"parse_errors\": [";
  for (size_t i = 0; i < session->parse_errors.size(); ++i) {
    if (i != 0) {
      json += ", ";
    }
    append_json_string(json, session->parse_errors[i]);
  }
  json += "]\n  }\n}\n";
  return json;
}

} // namespace

extern "C" {

FK_API void fk_options_init(fk_options *options) {
  if (options == nullptr) {
    return;
  }
  options->abi_version = FK_ABI_VERSION;
  options->status_filter = "OPEN";
  options->reserved = 0;
}

FK_API fk_status fk_session_create(const fk_options *options,
                                   fk_session **session_out) {
  if (session_out == nullptr) {
    return FK_INVALID_ARGUMENT;
  }
  std::unique_ptr<fk_session> session(new (std::nothrow) fk_session());
  if (!session) {
    return FK_NOMEMORY;
  }

  if (options == nullptr) {
    fk_options_init(&session->options);
  } else {
    if (options->abi_version != FK_ABI_VERSION) {
      return FK_INVALID_ARGUMENT;
    }
    session->options = *options;
  }
  session->status_filter =
      session->options.status_filter != nullptr ? session->options.status_filter
                                               : "OPEN";
  session->options.status_filter = session->status_filter.c_str();

  session->id_index.reserve(65536);
  session->district_index.reserve(128);
  session->status_index.reserve(16);
  session->facilities.reserve(65536);

  *session_out = session.release();
  return FK_OK;
}

FK_API fk_status fk_session_feed(fk_session *session,
                                const void *data,
                                size_t length) {
  if (session == nullptr) {
    return FK_INVALID_ARGUMENT;
  }
  if (session->finished) {
    return FK_INVALID_ARGUMENT;
  }
  if (length != 0 && data == nullptr) {
    return FK_INVALID_ARGUMENT;
  }

  session->bytes_processed += length;
  if (length == 0) {
    return FK_OK;
  }

  const char *bytes = static_cast<const char *>(data);

  // Hot path for the required one-byte feeding scenario. The pending buffer
  // contains only the current unfinished record, so a non-newline byte is an
  // inline append and a newline completes that record.
  if (length == 1) {
    const char byte = bytes[0];
    if (byte != '\n') {
      session->buffer.push_back(byte);
      return FK_OK;
    }
    process_complete_line(
        session,
        std::string_view(session->buffer.data(), session->buffer.size()));
    session->buffer.clear();
    return FK_OK;
  }

  const char *cursor = bytes;
  size_t remaining = length;

  // Complete the record that was split by an earlier chunk boundary.
  if (!session->buffer.empty()) {
    const void *newline = std::memchr(cursor, '\n', remaining);
    if (newline == nullptr) {
      session->buffer.append(cursor, remaining);
      return FK_OK;
    }
    const size_t newline_offset =
        static_cast<const char *>(newline) - cursor;
    if (newline_offset != 0) {
      session->buffer.append(cursor, newline_offset);
    }
    process_complete_line(
        session,
        std::string_view(session->buffer.data(), session->buffer.size()));
    session->buffer.clear();
    cursor += newline_offset + 1;
    remaining -= newline_offset + 1;
  }

  // Complete lines inside this chunk are parsed directly from caller memory.
  while (remaining != 0) {
    const void *newline = std::memchr(cursor, '\n', remaining);
    if (newline == nullptr) {
      session->buffer.append(cursor, remaining);
      break;
    }
    const size_t newline_offset =
        static_cast<const char *>(newline) - cursor;
    process_complete_line(session,
                          std::string_view(cursor, newline_offset));
    cursor += newline_offset + 1;
    remaining -= newline_offset + 1;
  }

  return FK_OK;
}

FK_API fk_status fk_session_finish(fk_session *session,
                                   fk_result **result_out) {
  if (session == nullptr || result_out == nullptr) {
    return FK_INVALID_ARGUMENT;
  }
  if (session->finished) {
    return FK_INVALID_ARGUMENT;
  }
  session->finished = true;

  uint64_t candidate_count = 0;
  for (const FacilityRecord &facility : session->facilities) {
    if (session->status_filter.empty() ||
        facility.status == session->status_filter) {
      ++candidate_count;
    }
  }

  if (!session->buffer.empty()) {
    process_complete_line(session,
                          std::string_view(session->buffer.data(),
                                           session->buffer.size()));
    session->buffer.clear();
  }

  std::string json;
  try {
    json = build_result_json(session);
  } catch (const std::bad_alloc &) {
    return FK_NOMEMORY;
  } catch (...) {
    return FK_INTERNAL_ERROR;
  }

  std::unique_ptr<fk_owned_result> owned(
      new (std::nothrow) fk_owned_result());
  if (!owned) {
    return FK_NOMEMORY;
  }
  owned->json_storage = std::move(json);
  fk_result &result = owned->result;
  result.abi_version = FK_ABI_VERSION;
  result.struct_size = static_cast<uint32_t>(sizeof(fk_result));
  result.bytes_processed = session->bytes_processed;
  result.physical_records = session->physical_records;
  result.valid_records = session->valid_records;
  result.unique_facilities = session->unique_facilities;
  result.duplicate_records = session->duplicate_records;
  result.invalid_records = session->invalid_records;
  result.conflicting_duplicates = session->conflicting_duplicates;
  result.candidate_facilities = candidate_count;
  result.district_count = session->districts.size();
  result.status_filter_matched = candidate_count;
  result.json = owned->json_storage.c_str();

  *result_out = &owned->result;
  owned.release();
  return FK_OK;
}

FK_API void fk_result_free(fk_result *result) {
  if (result == nullptr) {
    return;
  }
  delete reinterpret_cast<fk_owned_result *>(result);
}

FK_API void fk_session_destroy(fk_session *session) {
  delete session;
}

FK_API fk_status fk_process_snapshot(const void *data,
                                     size_t length,
                                     const fk_options *options,
                                     fk_result **result_out) {
  if (result_out == nullptr || (length != 0 && data == nullptr)) {
    return FK_INVALID_ARGUMENT;
  }

  fk_options default_options;
  const fk_options *effective_options = options;
  if (effective_options == nullptr) {
    fk_options_init(&default_options);
    effective_options = &default_options;
  }

  fk_session *session = nullptr;
  fk_status status = fk_session_create(effective_options, &session);
  if (status != FK_OK) {
    return status;
  }

  status = fk_session_feed(session, data, length);
  if (status == FK_OK) {
    status = fk_session_finish(session, result_out);
  }
  fk_session_destroy(session);
  return status;
}

FK_API const char *fk_version(void) {
  return "facility-kernel 1.0.0; ABI=1; C++17; deterministic streaming";
}

FK_API const char *fk_status_string(fk_status status) {
  switch (status) {
  case FK_OK:
    return "OK";
  case FK_INVALID_ARGUMENT:
    return "INVALID_ARGUMENT";
  case FK_PARSE_ERROR:
    return "PARSE_ERROR";
  case FK_NOMEMORY:
    return "NO_MEMORY";
  case FK_INTERNAL_ERROR:
    return "INTERNAL_ERROR";
  }
  return "UNKNOWN";
}

} // extern "C"
