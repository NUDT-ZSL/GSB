#include "tvstep/parser.hpp"

#include <algorithm>
#include <atomic>
#include <chrono>
#include <condition_variable>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <deque>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <limits>
#include <map>
#include <memory>
#include <mutex>
#include <numeric>
#include <random>
#include <sstream>
#include <stdexcept>
#include <string>
#include <string_view>
#include <thread>
#include <vector>

namespace {

using Clock = std::chrono::steady_clock;

std::uint64_t now_ns() {
  return static_cast<std::uint64_t>(
      std::chrono::duration_cast<std::chrono::nanoseconds>(
          Clock::now().time_since_epoch())
          .count());
}

std::uint64_t peak_rss_kib() {
  std::ifstream status("/proc/self/status");
  std::string key;
  std::uint64_t value = 0;
  std::string unit;
  while (status >> key) {
    if (key == "VmHWM:") {
      status >> value >> unit;
      return value;
    }
    std::getline(status, unit);
  }
  return 0;
}

std::string hex64(std::uint64_t value) {
  std::ostringstream stream;
  stream << std::hex << std::setfill('0') << std::setw(16) << value;
  return stream.str();
}

void json_string(FILE* out, std::string_view value) {
  std::fputc('"', out);
  for (unsigned char ch : value) {
    switch (ch) {
      case '"':
        std::fputs("\\\"", out);
        break;
      case '\\':
        std::fputs("\\\\", out);
        break;
      case '\b':
        std::fputs("\\b", out);
        break;
      case '\f':
        std::fputs("\\f", out);
        break;
      case '\n':
        std::fputs("\\n", out);
        break;
      case '\r':
        std::fputs("\\r", out);
        break;
      case '\t':
        std::fputs("\\t", out);
        break;
      default:
        if (ch < 0x20U) {
          std::fprintf(out, "\\u%04x", static_cast<unsigned int>(ch));
        } else {
          std::fputc(static_cast<int>(ch), out);
        }
        break;
    }
  }
  std::fputc('"', out);
}

void append_json_string(std::string& out, std::string_view value) {
  out.push_back('"');
  for (unsigned char ch : value) {
    switch (ch) {
      case '"':
        out.append("\\\"");
        break;
      case '\\':
        out.append("\\\\");
        break;
      case '\b':
        out.append("\\b");
        break;
      case '\f':
        out.append("\\f");
        break;
      case '\n':
        out.append("\\n");
        break;
      case '\r':
        out.append("\\r");
        break;
      case '\t':
        out.append("\\t");
        break;
      default:
        if (ch < 0x20U) {
          char buffer[7];
          std::snprintf(buffer, sizeof(buffer), "\\u%04x",
                        static_cast<unsigned int>(ch));
          out.append(buffer);
        } else {
          out.push_back(static_cast<char>(ch));
        }
        break;
    }
  }
  out.push_back('"');
}

void append_scaled_decimal(std::string& out, std::int64_t value,
                           unsigned scale_digits) {
  out.push_back('"');
  if (value < 0) {
    out.push_back('-');
    value = -value;
  }
  if (scale_digits == 0) {
    out.append(std::to_string(value));
    out.push_back('"');
    return;
  }
  std::int64_t divisor = 1;
  for (unsigned i = 0; i < scale_digits; ++i) {
    divisor *= 10;
  }
  out.append(std::to_string(value / divisor));
  out.push_back('.');
  std::string fraction = std::to_string(value % divisor);
  if (fraction.size() < scale_digits) {
    out.append(scale_digits - fraction.size(), '0');
  }
  out.append(fraction);
  out.push_back('"');
}

void append_string_array(std::string& out,
                         const std::vector<std::string>& values) {
  out.push_back('[');
  for (std::size_t i = 0; i < values.size(); ++i) {
    if (i != 0) {
      out.push_back(',');
    }
    append_json_string(out, values[i]);
  }
  out.push_back(']');
}

std::string accepted_json_line(const tvstep::AcceptedRecord& record) {
  std::string out;
  out.reserve(128 + record.device_id.size());
  out.append("{\"schema\":\"tvstep-accepted/v1\",\"record_index\":");
  out.append(std::to_string(record.record_index));
  out.append(",\"start_offset\":");
  out.append(std::to_string(record.start_offset));
  out.append(",\"record_length\":");
  out.append(std::to_string(record.record_length));
  out.append(",\"record_sequence\":");
  out.append(std::to_string(record.record_sequence));
  out.append(",\"device_id\":");
  append_json_string(out, record.device_id);
  out.append(",\"step_no\":");
  out.append(std::to_string(record.step_no));
  out.append(",\"presence_mask\":");
  out.append(std::to_string(record.presence_mask));
  out.append(",\"missing_mask\":");
  out.append(std::to_string(record.missing_mask));

  if ((record.presence_mask & tvstep::kParamLoadRate) != 0U) {
    out.append(",\"load_rate_milli\":");
    out.append(std::to_string(record.load_rate_milli));
    out.append(",\"load_rate\":");
    append_scaled_decimal(out, record.load_rate_milli, 3);
  } else {
    out.append(",\"load_rate_milli\":null,\"load_rate\":null");
  }
  if ((record.presence_mask & tvstep::kParamVacuum) != 0U) {
    out.append(",\"vacuum_milli_pa\":");
    out.append(std::to_string(record.vacuum_milli_pa));
    out.append(",\"vacuum_pa\":");
    append_scaled_decimal(out, record.vacuum_milli_pa, 3);
  } else {
    out.append(",\"vacuum_milli_pa\":null,\"vacuum_pa\":null");
  }
  if ((record.presence_mask & tvstep::kParamTemperature) != 0U) {
    out.append(",\"temperature_centi_c\":");
    out.append(std::to_string(record.temperature_centi_c));
    out.append(",\"temperature_c\":");
    append_scaled_decimal(out, record.temperature_centi_c, 2);
  } else {
    out.append(",\"temperature_centi_c\":null,\"temperature_c\":null");
  }
  if ((record.presence_mask & tvstep::kParamHoldDuration) != 0U) {
    out.append(",\"hold_duration_seconds\":");
    out.append(std::to_string(record.hold_seconds));
    out.append(",\"hold_duration\":");
    out.append(std::to_string(record.hold_seconds));
  } else {
    out.append(",\"hold_duration_seconds\":null,\"hold_duration\":null");
  }

  out.append(",\"extensions\":[");
  for (std::size_t i = 0; i < record.extensions.size(); ++i) {
    const tvstep::ExtensionField& field = record.extensions[i];
    if (i != 0) {
      out.push_back(',');
    }
    out.append("{\"field_id\":");
    out.append(std::to_string(field.field_id));
    out.append(",\"type\":\"");
    out.append(field.type == tvstep::ExtensionType::u32
                   ? "u32"
                   : field.type == tvstep::ExtensionType::i32
                         ? "i32"
                         : field.type == tvstep::ExtensionType::u64 ? "u64"
                                                                    : "text");
    out.append("\",\"length\":");
    out.append(std::to_string(field.length));
    out.append(",\"value\":");
    switch (field.type) {
      case tvstep::ExtensionType::u32:
        out.append(std::to_string(field.unsigned_value));
        break;
      case tvstep::ExtensionType::i32:
        out.append(std::to_string(field.signed_value));
        break;
      case tvstep::ExtensionType::u64:
        out.append(std::to_string(field.unsigned_value));
        break;
      case tvstep::ExtensionType::text:
        append_json_string(out, field.text);
        break;
    }
    out.push_back('}');
  }
  out.append("]}\n");
  return out;
}

std::string rejected_json_line(const tvstep::RejectedRecord& record) {
  std::string out;
  out.append("{\"schema\":\"tvstep-rejected/v1\",\"record_index\":");
  out.append(std::to_string(record.record_index));
  out.append(",\"start_offset\":");
  out.append(std::to_string(record.start_offset));
  out.append(",\"declared_length\":");
  out.append(std::to_string(record.declared_length));
  out.append(",\"category\":\"");
  out.append(tvstep::reject_category_name(record.category));
  out.append("\",\"detail\":");
  append_json_string(out, record.detail);
  out.append(",\"device_id\":");
  append_json_string(out, record.device_id);
  out.append(",\"step_no\":");
  out.append(std::to_string(record.step_no));
  out.append("}\n");
  return out;
}

std::string retransmit_json_line(const tvstep::RetransmitItem& item) {
  std::string out;
  out.append("{\"schema\":\"tvstep-retransmit/v1\",\"record_index\":");
  out.append(std::to_string(item.record_index));
  out.append(",\"start_offset\":");
  out.append(std::to_string(item.start_offset));
  out.append(",\"device_id\":");
  append_json_string(out, item.device_id);
  out.append(",\"step_no\":");
  out.append(std::to_string(item.step_no));
  out.append(",\"scope\":");
  append_json_string(out, item.scope);
  out.append(",\"reason\":");
  append_json_string(out, item.reason);
  out.append(",\"missing_fields\":");
  append_string_array(out, item.missing_fields);
  out.append(",\"conflicting_fields\":");
  append_string_array(out, item.conflicting_fields);
  out.append(",\"field_span\":");
  const std::vector<std::string>* span = &item.missing_fields;
  if (span->empty()) {
    span = &item.conflicting_fields;
  }
  if (span->empty()) {
    out.append("null");
  } else {
    out.append("{\"first\":");
    append_json_string(out, span->front());
    out.append(",\"last\":");
    append_json_string(out, span->back());
    out.push_back('}');
  }
  out.append("}\n");
  return out;
}

void json_string_array(FILE* out,
                       const std::vector<std::string>& values) {
  std::fputc('[', out);
  for (std::size_t i = 0; i < values.size(); ++i) {
    if (i != 0) {
      std::fputc(',', out);
    }
    json_string(out, values[i]);
  }
  std::fputc(']', out);
}

void scaled_decimal(FILE* out, std::int64_t value, unsigned scale_digits) {
  std::fputc('"', out);
  if (value < 0) {
    std::fputc('-', out);
    value = -value;
  }
  if (scale_digits == 0) {
    std::fprintf(out, "%lld", static_cast<long long>(value));
    std::fputc('"', out);
    return;
  }
  std::int64_t divisor = 1;
  for (unsigned i = 0; i < scale_digits; ++i) {
    divisor *= 10;
  }
  std::fprintf(out, "%lld.%0*lld", static_cast<long long>(value / divisor),
               static_cast<int>(scale_digits),
               static_cast<long long>(value % divisor));
  std::fputc('"', out);
}

class JsonWriter final : public tvstep::RecordSink {
 public:
  JsonWriter(const std::string& accepted_path,
             const std::string& rejected_path,
             const std::string& retransmit_path)
      : accepted_(std::fopen(accepted_path.c_str(), "wb")),
        rejected_(std::fopen(rejected_path.c_str(), "wb")),
        retransmit_(std::fopen(retransmit_path.c_str(), "wb")) {
    if (accepted_ == nullptr || rejected_ == nullptr ||
        retransmit_ == nullptr) {
      throw std::runtime_error("failed to create output JSONL files");
    }
  }

  ~JsonWriter() override {
    if (accepted_ != nullptr) {
      std::fclose(accepted_);
    }
    if (rejected_ != nullptr) {
      std::fclose(rejected_);
    }
    if (retransmit_ != nullptr) {
      std::fclose(retransmit_);
    }
  }

  void on_accept(const tvstep::AcceptedRecord& record) override {
    std::fputs(
        "{\"schema\":\"tvstep-accepted/v1\",\"record_index\":",
        accepted_);
    std::fprintf(
        accepted_,
        "%llu,\"start_offset\":%llu,\"record_length\":%u,"
        "\"record_sequence\":%llu,\"device_id\":",
        static_cast<unsigned long long>(record.record_index),
        static_cast<unsigned long long>(record.start_offset),
        static_cast<unsigned int>(record.record_length),
        static_cast<unsigned long long>(record.record_sequence));
    json_string(accepted_, record.device_id);
    std::fprintf(
        accepted_,
        ",\"step_no\":%u,\"presence_mask\":%u,\"missing_mask\":%u",
        static_cast<unsigned int>(record.step_no),
        static_cast<unsigned int>(record.presence_mask),
        static_cast<unsigned int>(record.missing_mask));

    std::fputs(",\"load_rate_milli\":", accepted_);
    if ((record.presence_mask & tvstep::kParamLoadRate) != 0U) {
      std::fprintf(accepted_, "%d,\"load_rate\":",
                   static_cast<int>(record.load_rate_milli));
      scaled_decimal(accepted_, record.load_rate_milli, 3);
    } else {
      std::fputs("null,\"load_rate\":null", accepted_);
    }

    std::fputs(",\"vacuum_milli_pa\":", accepted_);
    if ((record.presence_mask & tvstep::kParamVacuum) != 0U) {
      std::fprintf(accepted_, "%d,\"vacuum_pa\":",
                   static_cast<int>(record.vacuum_milli_pa));
      scaled_decimal(accepted_, record.vacuum_milli_pa, 3);
    } else {
      std::fputs("null,\"vacuum_pa\":null", accepted_);
    }

    std::fputs(",\"temperature_centi_c\":", accepted_);
    if ((record.presence_mask & tvstep::kParamTemperature) != 0U) {
      std::fprintf(accepted_, "%d,\"temperature_c\":",
                   static_cast<int>(record.temperature_centi_c));
      scaled_decimal(accepted_, record.temperature_centi_c, 2);
    } else {
      std::fputs("null,\"temperature_c\":null", accepted_);
    }

    std::fputs(",\"hold_duration_seconds\":", accepted_);
    if ((record.presence_mask & tvstep::kParamHoldDuration) != 0U) {
      std::fprintf(accepted_, "%u,\"hold_duration\":%u",
                   static_cast<unsigned int>(record.hold_seconds),
                   static_cast<unsigned int>(record.hold_seconds));
    } else {
      std::fputs("null,\"hold_duration\":null", accepted_);
    }

    std::fputs(",\"extensions\":[", accepted_);
    for (std::size_t i = 0; i < record.extensions.size(); ++i) {
      const tvstep::ExtensionField& field = record.extensions[i];
      if (i != 0) {
        std::fputc(',', accepted_);
      }
      std::fprintf(
          accepted_,
          "{\"field_id\":%u,\"type\":\"%s\",\"length\":%u,\"value\":",
          static_cast<unsigned int>(field.field_id),
          field.type == tvstep::ExtensionType::u32
              ? "u32"
              : field.type == tvstep::ExtensionType::i32
                    ? "i32"
                    : field.type == tvstep::ExtensionType::u64 ? "u64"
                                                               : "text",
          static_cast<unsigned int>(field.length));
      switch (field.type) {
        case tvstep::ExtensionType::u32:
          std::fprintf(accepted_, "%llu",
                       static_cast<unsigned long long>(field.unsigned_value));
          break;
        case tvstep::ExtensionType::i32:
          std::fprintf(accepted_, "%lld",
                       static_cast<long long>(field.signed_value));
          break;
        case tvstep::ExtensionType::u64:
          std::fprintf(accepted_, "%llu",
                       static_cast<unsigned long long>(field.unsigned_value));
          break;
        case tvstep::ExtensionType::text:
          json_string(accepted_, field.text);
          break;
      }
      std::fputc('}', accepted_);
    }
    std::fputs("]}\n", accepted_);
  }

  void on_reject(const tvstep::RejectedRecord& record) override {
    std::fprintf(
        rejected_,
        "{\"schema\":\"tvstep-rejected/v1\",\"record_index\":%llu,"
        "\"start_offset\":%llu,\"declared_length\":%u,\"category\":\"%s\","
        "\"detail\":",
        static_cast<unsigned long long>(record.record_index),
        static_cast<unsigned long long>(record.start_offset),
        static_cast<unsigned int>(record.declared_length),
        tvstep::reject_category_name(record.category));
    json_string(rejected_, record.detail);
    std::fputs(",\"device_id\":", rejected_);
    json_string(rejected_, record.device_id);
    std::fprintf(rejected_, ",\"step_no\":%u}\n",
                 static_cast<unsigned int>(record.step_no));
  }

  void on_retransmit(const tvstep::RetransmitItem& item) override {
    std::fprintf(
        retransmit_,
        "{\"schema\":\"tvstep-retransmit/v1\",\"record_index\":%llu,"
        "\"start_offset\":%llu,\"device_id\":",
        static_cast<unsigned long long>(item.record_index),
        static_cast<unsigned long long>(item.start_offset));
    json_string(retransmit_, item.device_id);
    std::fprintf(retransmit_, ",\"step_no\":%u,\"scope\":",
                 static_cast<unsigned int>(item.step_no));
    json_string(retransmit_, item.scope);
    std::fputs(",\"reason\":", retransmit_);
    json_string(retransmit_, item.reason);
    std::fputs(",\"missing_fields\":", retransmit_);
    json_string_array(retransmit_, item.missing_fields);
    std::fputs(",\"conflicting_fields\":", retransmit_);
    json_string_array(retransmit_, item.conflicting_fields);

    std::fputs(",\"field_span\":", retransmit_);
    const std::vector<std::string>* span = &item.missing_fields;
    if (span->empty()) {
      span = &item.conflicting_fields;
    }
    if (span->empty()) {
      std::fputs("null", retransmit_);
    } else {
      std::fputc('{', retransmit_);
      std::fputs("\"first\":", retransmit_);
      json_string(retransmit_, span->front());
      std::fputs(",\"last\":", retransmit_);
      json_string(retransmit_, span->back());
      std::fputc('}', retransmit_);
    }
    std::fputs("}\n", retransmit_);
  }

  void flush() {
    std::fflush(accepted_);
    std::fflush(rejected_);
    std::fflush(retransmit_);
  }

 private:
  FILE* accepted_ = nullptr;
  FILE* rejected_ = nullptr;
  FILE* retransmit_ = nullptr;
};

enum class ChunkMode {
  sequential,
  byte,
  header,
  payload,
  burst,
  fixed,
  whole,
};

ChunkMode parse_chunk_mode(const std::string& value) {
  if (value == "sequential") {
    return ChunkMode::sequential;
  }
  if (value == "byte") {
    return ChunkMode::byte;
  }
  if (value == "header") {
    return ChunkMode::header;
  }
  if (value == "payload") {
    return ChunkMode::payload;
  }
  if (value == "burst") {
    return ChunkMode::burst;
  }
  if (value == "fixed") {
    return ChunkMode::fixed;
  }
  if (value == "whole") {
    return ChunkMode::whole;
  }
  throw std::invalid_argument("unknown chunk mode: " + value);
}

const char* chunk_mode_name(ChunkMode mode) {
  switch (mode) {
    case ChunkMode::sequential:
      return "sequential";
    case ChunkMode::byte:
      return "byte";
    case ChunkMode::header:
      return "header";
    case ChunkMode::payload:
      return "payload";
    case ChunkMode::burst:
      return "burst";
    case ChunkMode::fixed:
      return "fixed";
    case ChunkMode::whole:
      return "whole";
  }
  return "unknown";
}

void write_summary(
    const std::string& path, const std::string& input_path,
    ChunkMode mode, std::uint64_t configured_chunk_size,
    const tvstep::ParserSummary& summary,
    const tvstep::FeedLatencySummary& latency, std::uint64_t elapsed_ns,
    std::uint64_t rss_kib,
    const std::vector<std::string>& output_paths) {
  FILE* out = std::fopen(path.c_str(), "wb");
  if (out == nullptr) {
    throw std::runtime_error("cannot create summary: " + path);
  }
  const double seconds =
      static_cast<double>(elapsed_ns) / 1'000'000'000.0;
  const double records_per_second =
      seconds > 0.0
          ? static_cast<double>(summary.record_candidates) / seconds
          : 0.0;
  const double bytes_per_second =
      seconds > 0.0 ? static_cast<double>(summary.batch_bytes) / seconds : 0.0;
  std::fprintf(
      out,
      "{\"schema\":\"tvstep-summary/v1\",\"input\":");
  json_string(out, input_path);
  std::fputs(",\"chunk_mode\":", out);
  json_string(out, chunk_mode_name(mode));
  std::fprintf(
      out,
      ",\"configured_chunk_size\":%llu,\"batch_bytes\":%llu,"
      "\"record_candidates\":%llu,\"accepted_records\":%llu,"
      "\"rejected_records\":%llu,\"rejected_by_category\":{"
      "\"header_length_conflict\":%llu,\"extension_block_error\":%llu,"
      "\"tail_truncated\":%llu},\"accepted_with_missing_parameters\":%llu,"
      "\"retransmit_entries\":%llu,\"filler_bytes\":%llu,"
      "\"extension_fields\":%llu,\"empty_batch\":%s,\"padding_only\":%s,"
      "\"cross_chunk_records\":%llu,\"accepted_digest\":\"%s\","
      "\"rejected_digest\":\"%s\",\"elapsed_ns\":%llu,"
      "\"elapsed_seconds\":%.9f,\"records_per_second\":%.3f,"
      "\"bytes_per_second\":%.3f,\"peak_rss_kib\":%llu,"
      "\"feed_latency\":{\"count\":%llu,\"p50_ns\":%llu,\"p95_ns\":%llu,"
      "\"max_ns\":%llu,\"total_ns\":%llu},\"outputs\":{"
      "\"accepted\":",
      static_cast<unsigned long long>(configured_chunk_size),
      static_cast<unsigned long long>(summary.batch_bytes),
      static_cast<unsigned long long>(summary.record_candidates),
      static_cast<unsigned long long>(summary.accepted_records),
      static_cast<unsigned long long>(summary.rejected_records),
      static_cast<unsigned long long>(
          summary.rejected_header_length_conflict),
      static_cast<unsigned long long>(summary.rejected_extension_block_error),
      static_cast<unsigned long long>(summary.rejected_tail_truncated),
      static_cast<unsigned long long>(
          summary.accepted_with_missing_parameters),
      static_cast<unsigned long long>(summary.retransmit_entries),
      static_cast<unsigned long long>(summary.filler_bytes),
      static_cast<unsigned long long>(summary.extension_fields),
      summary.empty_batch != 0 ? "true" : "false",
      summary.padding_only != 0 ? "true" : "false",
      static_cast<unsigned long long>(summary.cross_chunk_records),
      hex64(summary.accepted_digest).c_str(),
      hex64(summary.rejected_digest).c_str(),
      static_cast<unsigned long long>(elapsed_ns),
      seconds, records_per_second, bytes_per_second,
      static_cast<unsigned long long>(rss_kib),
      static_cast<unsigned long long>(latency.count),
      static_cast<unsigned long long>(latency.p50_ns),
      static_cast<unsigned long long>(latency.p95_ns),
      static_cast<unsigned long long>(latency.max_ns),
      static_cast<unsigned long long>(latency.total_ns));
  json_string(out, output_paths.size() > 0 ? output_paths[0] : "");
  std::fputs(",\"rejected\":", out);
  json_string(out, output_paths.size() > 1 ? output_paths[1] : "");
  std::fputs(",\"retransmit\":", out);
  json_string(out, output_paths.size() > 2 ? output_paths[2] : "");
  std::fputs("}}\n", out);
  std::fclose(out);
}

void usage() {
  std::cerr
      << "usage: tvstep process --input FILE --out-dir DIR --prefix NAME "
         "[--chunk-mode sequential|byte|header|payload|burst|fixed|whole] "
         "[--chunk-size BYTES] [--seed N] [--max-record-bytes N] "
         "[--threads N]\n"
      << "chunk-mode defaults to sequential; sequential uses 256 KiB chunks; "
         "burst uses >=64 KiB random chunks.\n";
}

struct Arguments {
  std::string input;
  std::string out_dir;
  std::string prefix = "batch";
  ChunkMode mode = ChunkMode::sequential;
  std::uint64_t chunk_size = 0;
  std::uint64_t seed = 20261211;
  std::size_t max_record_bytes = 16U << 20;
  int threads = 0;
};

Arguments parse_args(int argc, char** argv) {
  Arguments args;
  for (int i = 2; i < argc; ++i) {
    const std::string arg = argv[i];
    auto value = [&](const char* name) -> std::string {
      if (i + 1 >= argc) {
        throw std::invalid_argument(std::string("missing value for ") + name);
      }
      return argv[++i];
    };
    if (arg == "--input") {
      args.input = value("--input");
    } else if (arg == "--out-dir") {
      args.out_dir = value("--out-dir");
    } else if (arg == "--prefix") {
      args.prefix = value("--prefix");
    } else if (arg == "--chunk-mode") {
      args.mode = parse_chunk_mode(value("--chunk-mode"));
    } else if (arg == "--chunk-size") {
      args.chunk_size =
          static_cast<std::uint64_t>(std::stoull(value("--chunk-size")));
    } else if (arg == "--seed") {
      args.seed =
          static_cast<std::uint64_t>(std::stoull(value("--seed")));
    } else if (arg == "--max-record-bytes") {
      args.max_record_bytes = static_cast<std::size_t>(
          std::stoull(value("--max-record-bytes")));
    } else if (arg == "--threads") {
      args.threads = std::stoi(value("--threads"));
    } else {
      throw std::invalid_argument("unknown argument: " + arg);
    }
  }
  if (args.input.empty() || args.out_dir.empty()) {
    throw std::invalid_argument("--input and --out-dir are required");
  }
  return args;
}

std::string path_join(const std::string& directory,
                      const std::string& name) {
  return directory + (directory.empty() || directory.back() == '/' ? "" : "/") +
         name;
}

void ensure_directory(const std::string& path) {
  const std::string command = "mkdir -p -- '" + path + "'";
  if (std::system(command.c_str()) != 0) {
    throw std::runtime_error("cannot create output directory: " + path);
  }
}

std::size_t next_chunk_size(ChunkMode mode, std::uint64_t configured,
                            std::mt19937_64& rng) {
  switch (mode) {
    case ChunkMode::byte:
      return 1;
    case ChunkMode::header:
      return static_cast<std::size_t>(1U + (rng() % 63U));
    case ChunkMode::payload:
      return static_cast<std::size_t>(64U + (rng() % 2049U));
    case ChunkMode::burst:
      return static_cast<std::size_t>((64U << 10U) + (rng() % 4097U));
    case ChunkMode::sequential:
      return configured != 0
                 ? static_cast<std::size_t>(configured)
                 : static_cast<std::size_t>(256U << 10U);
    case ChunkMode::fixed:
      if (configured == 0) {
        throw std::invalid_argument("fixed chunk mode requires --chunk-size");
      }
      return static_cast<std::size_t>(configured);
    case ChunkMode::whole:
      return std::numeric_limits<std::size_t>::max();
  }
  return static_cast<std::size_t>(configured);
}

void process_stream(std::ifstream& input, ChunkMode mode,
                    std::uint64_t configured_chunk_size,
                    std::uint64_t seed, tvstep::StreamParser& parser);

std::vector<std::uint8_t> read_file_for_stream(std::ifstream& input);

void process_stream(std::ifstream& input, ChunkMode mode,
                    std::uint64_t configured_chunk_size,
                    std::uint64_t seed, tvstep::StreamParser& parser) {
  if (mode == ChunkMode::whole) {
    const std::vector<std::uint8_t> data = read_file_for_stream(input);
    if (!data.empty()) {
      parser.feed(data.data(), data.size());
    }
    return;
  }

  std::mt19937_64 rng(seed);
  std::vector<std::uint8_t> buffer;
  while (true) {
    const std::size_t requested = next_chunk_size(mode, configured_chunk_size,
                                                  rng);
    buffer.resize(requested);
    input.read(reinterpret_cast<char*>(buffer.data()),
               static_cast<std::streamsize>(requested));
    const std::streamsize read = input.gcount();
    if (read <= 0) {
      break;
    }
    const auto* begin = buffer.data();
    const std::size_t size = static_cast<std::size_t>(read);
    if (mode == ChunkMode::byte) {
      for (std::size_t i = 0; i < size; ++i) {
        parser.feed(begin + i, 1);
      }
    } else {
      parser.feed(begin, size);
    }
    if (read < static_cast<std::streamsize>(requested)) {
      break;
    }
  }
}

std::vector<std::uint8_t> read_file_for_stream(std::ifstream& input) {
  std::vector<std::uint8_t> data;
  std::vector<std::uint8_t> buffer(1U << 20);
  while (input) {
    input.read(reinterpret_cast<char*>(buffer.data()),
               static_cast<std::streamsize>(buffer.size()));
    const std::streamsize read = input.gcount();
    if (read > 0) {
      data.insert(data.end(), buffer.begin(),
                  buffer.begin() + static_cast<std::ptrdiff_t>(read));
    }
  }
  return data;
}

struct RawHeader {
  std::uint32_t record_length = 0;
  std::uint16_t device_length = 0;
  std::uint16_t extension_count = 0;
  std::uint32_t step_no = 0;
  std::uint32_t payload_crc = 0;
  std::uint32_t extension_length = 0;
  std::uint32_t presence_mask = 0;
  std::uint64_t record_sequence = 0;
};

bool decode_raw_header(const std::uint8_t* bytes, RawHeader& header) {
  if (std::memcmp(bytes, "TVR1", 4) != 0 ||
      tvstep::read_u16(bytes + 4) != tvstep::kProtocolVersion ||
      tvstep::read_u16(bytes + 6) != tvstep::kHeaderSize ||
      tvstep::crc32_ieee(bytes, 48) != tvstep::read_u32(bytes + 48)) {
    return false;
  }
  header.record_length = tvstep::read_u32(bytes + 8);
  header.device_length = tvstep::read_u16(bytes + 16);
  header.extension_count = tvstep::read_u16(bytes + 18);
  header.step_no = tvstep::read_u32(bytes + 20);
  header.payload_crc = tvstep::read_u32(bytes + 24);
  header.extension_length = tvstep::read_u32(bytes + 28);
  header.presence_mask = tvstep::read_u32(bytes + 32);
  header.record_sequence = tvstep::read_u64(bytes + 40);
  return true;
}

std::uint64_t structural_length(const RawHeader& header) {
  return static_cast<std::uint64_t>(tvstep::kHeaderSize) +
         static_cast<std::uint64_t>(header.device_length) +
         static_cast<std::uint64_t>(tvstep::kCoreSize) +
         static_cast<std::uint64_t>(header.extension_length) +
         static_cast<std::uint64_t>(tvstep::kTrailerSize);
}

bool parse_worker_extensions(const std::vector<std::uint8_t>& bytes,
                             const RawHeader& header,
                             std::vector<tvstep::ExtensionField>& fields,
                             std::string& detail) {
  fields.clear();
  if (header.extension_count == 0 && header.extension_length == 0) {
    return true;
  }
  if (header.extension_count == 0 && header.extension_length != 0) {
    detail = "extension_bytes_without_declared_fields";
    return false;
  }
  if (header.extension_count != 0 && header.extension_length == 0) {
    detail = "extension_block_missing";
    return false;
  }
  const std::size_t begin =
      tvstep::kHeaderSize + header.device_length + tvstep::kCoreSize;
  const std::size_t end = begin + header.extension_length;
  if (end > bytes.size()) {
    detail = "extension_block_outside_record";
    return false;
  }
  std::size_t position = begin;
  fields.reserve(std::min<std::size_t>(header.extension_count, 256));
  while (position < end) {
    if (end - position < 8U) {
      detail = "extension_field_header_overruns_declared_length";
      return false;
    }
    const std::uint8_t* tlv = bytes.data() + position;
    tvstep::ExtensionField field;
    field.field_id = tlv[0];
    const std::uint8_t type_code = tlv[1];
    field.reserved = tvstep::read_u16(tlv + 2);
    field.length = tvstep::read_u32(tlv + 4);
    if (field.length > end - position - 8U) {
      detail = "extension_field_payload_overruns_declared_length";
      return false;
    }
    if (fields.size() >= header.extension_count) {
      detail = "extension_field_count_exceeds_declared_count";
      return false;
    }
    const std::uint8_t* value = tlv + 8;
    switch (static_cast<tvstep::ExtensionType>(type_code)) {
      case tvstep::ExtensionType::u32:
        if (field.length != 4U) {
          detail = "u32_extension_length_mismatch";
          return false;
        }
        field.type = tvstep::ExtensionType::u32;
        field.unsigned_value = tvstep::read_u32(value);
        break;
      case tvstep::ExtensionType::i32:
        if (field.length != 4U) {
          detail = "i32_extension_length_mismatch";
          return false;
        }
        field.type = tvstep::ExtensionType::i32;
        field.signed_value = tvstep::read_i32(value);
        break;
      case tvstep::ExtensionType::u64:
        if (field.length != 8U) {
          detail = "u64_extension_length_mismatch";
          return false;
        }
        field.type = tvstep::ExtensionType::u64;
        field.unsigned_value = tvstep::read_u64(value);
        break;
      case tvstep::ExtensionType::text:
        field.type = tvstep::ExtensionType::text;
        field.text.assign(reinterpret_cast<const char*>(value), field.length);
        break;
      default:
        detail = "unknown_extension_type";
        return false;
    }
    fields.push_back(std::move(field));
    position += 8U + static_cast<std::size_t>(field.length);
  }
  if (position != end) {
    detail = "extension_block_length_mismatch";
    return false;
  }
  if (fields.size() < header.extension_count) {
    detail = "extension_block_missing_fields";
    return false;
  }
  if (fields.size() > header.extension_count) {
    detail = "extension_block_extra_fields";
    return false;
  }
  return true;
}

std::uint64_t accepted_contribution(const tvstep::AcceptedRecord& record) {
  std::uint64_t digest = tvstep::StreamParser::initial_digest();
  tvstep::StreamParser::digest_u64(digest, record.record_index);
  tvstep::StreamParser::digest_u64(digest, record.start_offset);
  tvstep::StreamParser::digest_u32(digest, record.record_length);
  tvstep::StreamParser::digest_u64(digest, record.record_sequence);
  tvstep::StreamParser::digest_bytes(digest, record.device_id.data(),
                                     record.device_id.size());
  tvstep::StreamParser::digest_u32(digest, record.step_no);
  tvstep::StreamParser::digest_i32(digest, record.load_rate_milli);
  tvstep::StreamParser::digest_i32(digest, record.vacuum_milli_pa);
  tvstep::StreamParser::digest_i32(digest, record.temperature_centi_c);
  tvstep::StreamParser::digest_u32(digest, record.hold_seconds);
  tvstep::StreamParser::digest_u32(digest, record.presence_mask);
  tvstep::StreamParser::digest_u32(digest, record.missing_mask);
  tvstep::StreamParser::digest_u32(
      digest, static_cast<std::uint32_t>(record.extensions.size()));
  for (const tvstep::ExtensionField& field : record.extensions) {
    tvstep::StreamParser::digest_u8(digest, field.field_id);
    tvstep::StreamParser::digest_u8(
        digest, static_cast<std::uint8_t>(field.type));
    tvstep::StreamParser::digest_u32(digest, field.length);
    switch (field.type) {
      case tvstep::ExtensionType::u32:
        tvstep::StreamParser::digest_u32(
            digest, static_cast<std::uint32_t>(field.unsigned_value));
        break;
      case tvstep::ExtensionType::i32:
        tvstep::StreamParser::digest_i32(
            digest, static_cast<std::int32_t>(field.signed_value));
        break;
      case tvstep::ExtensionType::u64:
        tvstep::StreamParser::digest_u64(digest, field.unsigned_value);
        break;
      case tvstep::ExtensionType::text:
        tvstep::StreamParser::digest_bytes(digest, field.text.data(),
                                           field.text.size());
        break;
    }
  }
  return tvstep::StreamParser::finish_digest(digest);
}

std::uint64_t rejected_contribution(const tvstep::RejectedRecord& record) {
  std::uint64_t digest = tvstep::StreamParser::initial_digest();
  tvstep::StreamParser::digest_u64(digest, record.record_index);
  tvstep::StreamParser::digest_u64(digest, record.start_offset);
  tvstep::StreamParser::digest_u32(digest, record.declared_length);
  tvstep::StreamParser::digest_u8(
      digest, static_cast<std::uint8_t>(record.category));
  tvstep::StreamParser::digest_bytes(digest, record.detail.data(),
                                     record.detail.size());
  tvstep::StreamParser::digest_bytes(digest, record.device_id.data(),
                                     record.device_id.size());
  tvstep::StreamParser::digest_u32(digest, record.step_no);
  return tvstep::StreamParser::finish_digest(digest);
}

tvstep::RetransmitItem reject_retransmit(const tvstep::RejectedRecord& record) {
  tvstep::RetransmitItem item;
  item.record_index = record.record_index;
  item.start_offset = record.start_offset;
  item.device_id = record.device_id;
  item.step_no = record.step_no;
  item.scope = "rejected_record";
  item.reason = std::string("record_rejected:") +
                tvstep::reject_category_name(record.category) + ":" +
                record.detail;
  item.missing_fields = {"load_rate", "vacuum", "temperature",
                         "hold_duration"};
  if (record.category == tvstep::RejectCategory::extension_block_error) {
    item.conflicting_fields.push_back("extension_block");
  } else if (record.category ==
             tvstep::RejectCategory::header_length_conflict) {
    item.conflicting_fields.push_back("record_header");
  }
  return item;
}

enum class ParallelJobKind { record, producer_reject, marker };

struct ParallelJob {
  std::uint64_t sequence = 0;
  ParallelJobKind kind = ParallelJobKind::record;
  std::uint64_t record_index = 0;
  std::uint64_t start_offset = 0;
  std::uint32_t declared_length = 0;
  RawHeader header;
  std::vector<std::uint8_t> bytes;
  tvstep::RejectCategory reject_category =
      tvstep::RejectCategory::header_length_conflict;
  std::string reject_detail;
  std::string reject_device;
  std::uint32_t reject_step = 0;
  std::uint64_t enqueue_ns = 0;
};

struct CompletedJob {
  std::shared_ptr<ParallelJob> job;
  bool fallback = false;
  bool accepted = false;
  std::string accepted_line;
  std::string rejected_line;
  std::string retransmit_line;
  bool has_retransmit = false;
  std::uint64_t digest_contribution = 0;
  std::uint32_t extension_fields = 0;
  bool missing_parameters = false;
  tvstep::RejectCategory reject_category =
      tvstep::RejectCategory::header_length_conflict;
};

struct ParallelState {
  std::mutex queue_mutex;
  std::condition_variable queue_cv;
  std::deque<std::shared_ptr<ParallelJob>> queue;
  std::atomic<bool> producer_done{false};
  std::atomic<std::uint64_t> total_jobs{0};

  std::mutex capacity_mutex;
  std::condition_variable capacity_cv;
  std::size_t outstanding = 0;
  std::size_t max_outstanding = 96;

  std::mutex ready_mutex;
  std::condition_variable ready_cv;
  std::map<std::uint64_t, CompletedJob> ready;
  bool fallback_required = false;
};

CompletedJob complete_producer_reject(const std::shared_ptr<ParallelJob>& job) {
  CompletedJob completed;
  completed.job = job;
  tvstep::RejectedRecord record;
  record.record_index = job->record_index;
  record.start_offset = job->start_offset;
  record.declared_length = job->declared_length;
  record.category = job->reject_category;
  record.detail = job->reject_detail;
  record.device_id = job->reject_device;
  record.step_no = job->reject_step;
  completed.rejected_line = rejected_json_line(record);
  completed.retransmit_line =
      retransmit_json_line(reject_retransmit(record));
  completed.has_retransmit = true;
  completed.digest_contribution = rejected_contribution(record);
  completed.reject_category = record.category;
  return completed;
}

CompletedJob complete_record_job(const std::shared_ptr<ParallelJob>& job,
                                 std::atomic<bool>& fallback) {
  CompletedJob completed;
  completed.job = job;
  const std::vector<std::uint8_t>& bytes = job->bytes;
  const std::size_t trailer_position =
      static_cast<std::size_t>(job->header.record_length) -
      static_cast<std::size_t>(tvstep::kTrailerSize);
  const bool trailer_bad =
      bytes.size() != job->header.record_length ||
      tvstep::read_u32(bytes.data() + trailer_position) !=
          tvstep::kTrailerMagic ||
      tvstep::read_u32(bytes.data() + trailer_position + 4) !=
          tvstep::crc32_ieee(bytes.data(), trailer_position);
  if (trailer_bad) {
    fallback.store(true);
    tvstep::RejectedRecord record;
    record.record_index = job->record_index;
    record.start_offset = job->start_offset;
    record.declared_length = job->header.record_length;
    record.category = tvstep::RejectCategory::header_length_conflict;
    record.detail =
        "trailer_or_record_crc_does_not_match_declared_length";
    record.device_id.assign(
        reinterpret_cast<const char*>(bytes.data() + tvstep::kHeaderSize),
        job->header.device_length);
    record.step_no = job->header.step_no;
    completed.rejected_line = rejected_json_line(record);
    completed.retransmit_line =
        retransmit_json_line(reject_retransmit(record));
    completed.has_retransmit = true;
    completed.digest_contribution = rejected_contribution(record);
    completed.reject_category = record.category;
    return completed;
  }

  const std::uint32_t payload_crc = tvstep::crc32_ieee(
      bytes.data() + tvstep::kHeaderSize,
      trailer_position - tvstep::kHeaderSize);
  if (payload_crc != job->header.payload_crc) {
    fallback.store(true);
    tvstep::RejectedRecord record;
    record.record_index = job->record_index;
    record.start_offset = job->start_offset;
    record.declared_length = job->header.record_length;
    record.category = tvstep::RejectCategory::header_length_conflict;
    record.detail = "payload_crc_mismatch";
    record.device_id.assign(
        reinterpret_cast<const char*>(bytes.data() + tvstep::kHeaderSize),
        job->header.device_length);
    record.step_no = job->header.step_no;
    completed.rejected_line = rejected_json_line(record);
    completed.retransmit_line =
        retransmit_json_line(reject_retransmit(record));
    completed.has_retransmit = true;
    completed.digest_contribution = rejected_contribution(record);
    completed.reject_category = record.category;
    return completed;
  }

  std::vector<tvstep::ExtensionField> fields;
  std::string extension_detail;
  if (!parse_worker_extensions(bytes, job->header, fields,
                               extension_detail)) {
    tvstep::RejectedRecord record;
    record.record_index = job->record_index;
    record.start_offset = job->start_offset;
    record.declared_length = job->header.record_length;
    record.category = tvstep::RejectCategory::extension_block_error;
    record.detail = extension_detail;
    record.device_id.assign(
        reinterpret_cast<const char*>(bytes.data() + tvstep::kHeaderSize),
        job->header.device_length);
    record.step_no = job->header.step_no;
    completed.rejected_line = rejected_json_line(record);
    completed.retransmit_line =
        retransmit_json_line(reject_retransmit(record));
    completed.has_retransmit = true;
    completed.digest_contribution = rejected_contribution(record);
    completed.reject_category = record.category;
    return completed;
  }

  const std::size_t core_begin =
      tvstep::kHeaderSize + job->header.device_length;
  tvstep::AcceptedRecord record;
  record.record_index = job->record_index;
  record.start_offset = job->start_offset;
  record.record_length = job->header.record_length;
  record.record_sequence = job->header.record_sequence;
  record.device_id.assign(
      reinterpret_cast<const char*>(bytes.data() + tvstep::kHeaderSize),
      job->header.device_length);
  record.step_no = job->header.step_no;
  record.load_rate_milli = tvstep::read_i32(bytes.data() + core_begin);
  record.vacuum_milli_pa =
      tvstep::read_i32(bytes.data() + core_begin + 4);
  record.temperature_centi_c =
      tvstep::read_i32(bytes.data() + core_begin + 8);
  record.hold_seconds = tvstep::read_u32(bytes.data() + core_begin + 12);
  record.presence_mask = job->header.presence_mask & tvstep::kParamAll;
  record.missing_mask = tvstep::kParamAll & ~record.presence_mask;
  record.extensions = std::move(fields);
  completed.accepted = true;
  completed.accepted_line = accepted_json_line(record);
  completed.extension_fields =
      static_cast<std::uint32_t>(record.extensions.size());
  completed.missing_parameters = record.missing_mask != 0;
  completed.digest_contribution = accepted_contribution(record);
  if (record.missing_mask != 0) {
    tvstep::RetransmitItem item;
    item.record_index = record.record_index;
    item.start_offset = record.start_offset;
    item.device_id = record.device_id;
    item.step_no = record.step_no;
    item.scope = "missing_parameters";
    item.reason = "record_accepted_with_missing_parameters";
    for (std::uint8_t bit = 0; bit < 4; ++bit) {
      if ((record.missing_mask & (1U << bit)) != 0U) {
        item.missing_fields.push_back(
            tvstep::param_field_name(static_cast<tvstep::ParamField>(bit)));
      }
    }
    completed.retransmit_line = retransmit_json_line(item);
    completed.has_retransmit = true;
  }
  return completed;
}

struct ParallelResult {
  bool fallback = false;
  tvstep::ParserSummary summary;
  tvstep::FeedLatencySummary latency;
};

ParallelResult run_parallel(
    const Arguments& args, const std::string& accepted_path,
    const std::string& rejected_path, const std::string& retransmit_path,
    int worker_threads, ChunkMode mode, std::uint64_t chunk_size) {
  FILE* accepted = std::fopen(accepted_path.c_str(), "wb");
  FILE* rejected = std::fopen(rejected_path.c_str(), "wb");
  FILE* retransmit = std::fopen(retransmit_path.c_str(), "wb");
  if (accepted == nullptr || rejected == nullptr || retransmit == nullptr) {
    throw std::runtime_error("failed to create parallel output files");
  }

  ParallelState state;
  std::atomic<bool> fallback{false};
  ParallelResult result;
  std::vector<std::uint8_t> pending;
  std::size_t pending_cursor = 0;
  std::uint64_t pending_base = 0;
  std::uint64_t total_read = 0;
  std::uint64_t next_record_index = 0;
  std::uint64_t next_sequence = 0;
  std::vector<std::uint64_t> chunk_boundaries;
  bool after_reject = false;
  std::size_t filler_bytes = 0;
  std::size_t cross_chunk_records = 0;

  auto reserve_slot = [&] {
    std::unique_lock<std::mutex> lock(state.capacity_mutex);
    state.capacity_cv.wait(lock, [&] {
      return state.outstanding < state.max_outstanding;
    });
    ++state.outstanding;
  };
  auto release_slot = [&] {
    std::lock_guard<std::mutex> lock(state.capacity_mutex);
    if (state.outstanding > 0) {
      --state.outstanding;
    }
    state.capacity_cv.notify_one();
  };
  auto publish = [&](CompletedJob completed) {
    const std::uint64_t sequence = completed.job->sequence;
    {
      std::lock_guard<std::mutex> lock(state.ready_mutex);
      state.ready.emplace(sequence, std::move(completed));
      if (state.fallback_required) {
        fallback.store(true);
      }
    }
    state.ready_cv.notify_all();
  };
  auto submit_record = [&](std::shared_ptr<ParallelJob> job) {
    reserve_slot();
    {
      std::lock_guard<std::mutex> lock(state.queue_mutex);
      state.queue.push_back(std::move(job));
    }
    state.queue_cv.notify_one();
  };
  auto publish_marker = [&](std::uint64_t enqueue_ns) {
    reserve_slot();
    auto job = std::make_shared<ParallelJob>();
    job->sequence = next_sequence++;
    job->kind = ParallelJobKind::marker;
    job->enqueue_ns = enqueue_ns;
    CompletedJob completed;
    completed.job = job;
    publish(std::move(completed));
  };
  auto publish_reject = [&](tvstep::RejectCategory category,
                            const std::string& detail,
                            const RawHeader* header,
                            std::uint32_t declared_length,
                            uint64_t start_offset) {
    reserve_slot();
    auto job = std::make_shared<ParallelJob>();
    job->sequence = next_sequence++;
    job->kind = ParallelJobKind::producer_reject;
    job->record_index = next_record_index++;
    job->start_offset = start_offset;
    job->declared_length = declared_length;
    job->reject_category = category;
    job->reject_detail = detail;
    if (header != nullptr) {
      job->reject_step = header->step_no;
      if (pending_cursor + tvstep::kHeaderSize + header->device_length <=
          pending.size()) {
        job->reject_device.assign(
            reinterpret_cast<const char*>(pending.data() + pending_cursor +
                                          tvstep::kHeaderSize),
            header->device_length);
      }
    }
    publish(complete_producer_reject(job));
  };
  auto note_cross = [&](std::uint64_t start, std::uint64_t end) {
    auto it = std::upper_bound(chunk_boundaries.begin(),
                               chunk_boundaries.end(), start);
    if (it != chunk_boundaries.end() && *it < end) {
      ++cross_chunk_records;
    }
  };
  auto discard_pending = [&](std::size_t count) {
    if (!after_reject) {
      filler_bytes += count;
    }
    pending_cursor += count;
  };

  auto process_pending = [&](bool at_eof) {
    while (pending_cursor < pending.size()) {
      std::size_t magic = pending.size();
      for (std::size_t i = pending_cursor; i + 4 <= pending.size(); ++i) {
        if (pending[i] == 'T' && pending[i + 1] == 'V' &&
            pending[i + 2] == 'R' && pending[i + 3] == '1') {
          magic = i;
          break;
        }
      }
      if (magic == pending.size()) {
        const std::size_t remaining = pending.size() - pending_cursor;
        const std::size_t keep =
            at_eof ? 0 : std::min<std::size_t>(remaining, 3);
        discard_pending(remaining - keep);
        return;
      }
      if (magic > pending_cursor) {
        discard_pending(magic - pending_cursor);
      }
      const std::size_t remaining = pending.size() - pending_cursor;
      if (remaining < tvstep::kHeaderSize) {
        if (!at_eof) {
          return;
        }
        if (remaining >= 4 && pending[pending_cursor] == 'T' &&
            pending[pending_cursor + 1] == 'V' &&
            pending[pending_cursor + 2] == 'R' &&
            pending[pending_cursor + 3] == '1') {
          publish_reject(tvstep::RejectCategory::tail_truncated,
                         "header_incomplete_at_eof", nullptr, 0,
                         pending_base + pending_cursor);
        } else {
          discard_pending(remaining);
        }
        return;
      }
      RawHeader header;
      if (!decode_raw_header(pending.data() + pending_cursor, header)) {
        discard_pending(1);
        continue;
      }
      const std::uint64_t structural = structural_length(header);
      if (structural > 0xFFFFFFFFULL ||
          header.record_length > args.max_record_bytes) {
        const std::uint64_t start = pending_base + pending_cursor;
        note_cross(start, start + header.record_length);
        publish_reject(
            tvstep::RejectCategory::header_length_conflict,
            "declared_record_length_exceeds_cap_or_overflows", &header,
            header.record_length, start);
        after_reject = true;
        discard_pending(1);
        continue;
      }
      if (structural != static_cast<std::uint64_t>(header.record_length)) {
        if (at_eof &&
            remaining < static_cast<std::size_t>(header.record_length)) {
          const std::uint64_t start = pending_base + pending_cursor;
          note_cross(start, start + header.record_length);
          publish_reject(tvstep::RejectCategory::tail_truncated,
                         "record_incomplete_at_eof", &header,
                         header.record_length, start);
          after_reject = true;
          discard_pending(remaining);
          return;
        }
        if (remaining < static_cast<std::size_t>(header.record_length)) {
          return;
        }
        const std::uint64_t start = pending_base + pending_cursor;
        note_cross(start, start + header.record_length);
        publish_reject(
            tvstep::RejectCategory::header_length_conflict,
            "declared_length_differs_from_structural_length", &header,
            header.record_length, start);
        after_reject = true;
        discard_pending(1);
        continue;
      }
      if (remaining < static_cast<std::size_t>(header.record_length)) {
        if (!at_eof) {
          return;
        }
        const std::uint64_t start = pending_base + pending_cursor;
        note_cross(start, start + header.record_length);
        publish_reject(tvstep::RejectCategory::tail_truncated,
                       "record_incomplete_at_eof", &header,
                       header.record_length, start);
        after_reject = true;
        discard_pending(remaining);
        return;
      }

      auto job = std::make_shared<ParallelJob>();
      job->sequence = next_sequence++;
      job->kind = ParallelJobKind::record;
      job->record_index = next_record_index++;
      job->start_offset = pending_base + pending_cursor;
      job->declared_length = header.record_length;
      job->header = header;
      job->bytes.assign(
          pending.begin() +
              static_cast<std::ptrdiff_t>(pending_cursor),
          pending.begin() +
              static_cast<std::ptrdiff_t>(pending_cursor + header.record_length));
      note_cross(job->start_offset,
                 job->start_offset + job->header.record_length);
      pending_cursor += header.record_length;
      after_reject = false;
      submit_record(std::move(job));
    }
  };

  auto producer = [&] {
    std::ifstream input(args.input, std::ios::binary);
    if (!input) {
      throw std::runtime_error("cannot open input: " + args.input);
    }
    std::mt19937_64 rng(args.seed);
    std::vector<std::uint8_t> buffer;
    bool saw_chunk = false;
    while (true) {
      const std::size_t requested =
          next_chunk_size(mode, chunk_size, rng);
      const auto chunk_start_time = Clock::now();
      buffer.resize(requested);
      input.read(reinterpret_cast<char*>(buffer.data()),
                 static_cast<std::streamsize>(requested));
      const std::streamsize read = input.gcount();
      if (read <= 0) {
        break;
      }
      saw_chunk = true;
      const std::size_t actual = static_cast<std::size_t>(read);
      const auto old_size = pending.size();
      pending.resize(old_size + actual);
      std::memcpy(pending.data() + old_size, buffer.data(), actual);
      total_read += actual;
      chunk_boundaries.push_back(total_read);
      process_pending(false);
      const auto enqueue_ns = static_cast<std::uint64_t>(
          std::chrono::duration_cast<std::chrono::nanoseconds>(
              chunk_start_time.time_since_epoch())
              .count());
      publish_marker(enqueue_ns);
      if (pending_cursor > (64U << 10U) &&
          pending_cursor > pending.size() / 2U) {
        pending.erase(
            pending.begin(),
            pending.begin() + static_cast<std::ptrdiff_t>(pending_cursor));
        pending_base += pending_cursor;
        pending_cursor = 0;
      }
      if (read < static_cast<std::streamsize>(requested)) {
        break;
      }
    }
    process_pending(true);
    if (saw_chunk) {
      const auto enqueue_ns = static_cast<std::uint64_t>(
          std::chrono::duration_cast<std::chrono::nanoseconds>(
              Clock::now().time_since_epoch())
              .count());
      publish_marker(enqueue_ns);
    }
    {
      std::lock_guard<std::mutex> lock(state.queue_mutex);
      state.producer_done.store(true);
      state.total_jobs.store(next_sequence);
    }
    state.queue_cv.notify_all();
    state.ready_cv.notify_all();
  };

  std::thread producer_thread(producer);
  std::vector<std::thread> workers;
  const int worker_count = std::max(1, worker_threads);
  workers.reserve(static_cast<std::size_t>(worker_count));
  for (int i = 0; i < worker_count; ++i) {
    workers.emplace_back([&] {
      while (true) {
        std::shared_ptr<ParallelJob> job;
        {
          std::unique_lock<std::mutex> lock(state.queue_mutex);
          state.queue_cv.wait(lock, [&] {
            return !state.queue.empty() || state.producer_done.load();
          });
          if (state.queue.empty()) {
            return;
          }
          job = std::move(state.queue.front());
          state.queue.pop_front();
        }
        publish(complete_record_job(job, fallback));
      }
    });
  }

  std::uint64_t next_sequence_to_write = 0;
  std::vector<std::uint64_t> latencies;
  std::uint64_t accepted_digest_xor = 0;
  std::uint64_t rejected_digest_xor = 0;
  while (true) {
    CompletedJob completed;
    {
      std::unique_lock<std::mutex> lock(state.ready_mutex);
      state.ready_cv.wait(lock, [&] {
        return state.ready.find(next_sequence_to_write) != state.ready.end() ||
               (state.producer_done.load() &&
                next_sequence_to_write >= state.total_jobs.load());
      });
      auto found = state.ready.find(next_sequence_to_write);
      if (found == state.ready.end()) {
        break;
      }
      completed = std::move(found->second);
      state.ready.erase(found);
    }
    release_slot();
    ++next_sequence_to_write;
    if (completed.job->kind == ParallelJobKind::marker) {
      const auto now = static_cast<std::uint64_t>(
          std::chrono::duration_cast<std::chrono::nanoseconds>(
              Clock::now().time_since_epoch())
              .count());
      if (latencies.size() < 1'000'000U) {
        latencies.push_back(now > completed.job->enqueue_ns
                                ? now - completed.job->enqueue_ns
                                : 0);
      }
      continue;
    }
    ++result.summary.record_candidates;
    if (completed.accepted) {
      ++result.summary.accepted_records;
      result.summary.extension_fields += completed.extension_fields;
      if (completed.missing_parameters) {
        ++result.summary.accepted_with_missing_parameters;
      }
      accepted_digest_xor ^= completed.digest_contribution;
      std::fwrite(completed.accepted_line.data(), 1,
                  completed.accepted_line.size(), accepted);
    } else {
      ++result.summary.rejected_records;
      switch (completed.reject_category) {
        case tvstep::RejectCategory::header_length_conflict:
          ++result.summary.rejected_header_length_conflict;
          break;
        case tvstep::RejectCategory::extension_block_error:
          ++result.summary.rejected_extension_block_error;
          break;
        case tvstep::RejectCategory::tail_truncated:
          ++result.summary.rejected_tail_truncated;
          break;
      }
      rejected_digest_xor ^= completed.digest_contribution;
      std::fwrite(completed.rejected_line.data(), 1,
                  completed.rejected_line.size(), rejected);
    }
    if (completed.has_retransmit) {
      ++result.summary.retransmit_entries;
      std::fwrite(completed.retransmit_line.data(), 1,
                  completed.retransmit_line.size(), retransmit);
    }
  }

  producer_thread.join();
  for (std::thread& worker : workers) {
    worker.join();
  }
  std::fflush(accepted);
  std::fflush(rejected);
  std::fflush(retransmit);
  std::fclose(accepted);
  std::fclose(rejected);
  std::fclose(retransmit);

  result.fallback = fallback.load();
  result.summary.batch_bytes = total_read;
  result.summary.record_candidates =
      static_cast<std::uint64_t>(next_record_index);
  result.summary.filler_bytes = filler_bytes;
  result.summary.cross_chunk_records = cross_chunk_records;
  result.summary.empty_batch = total_read == 0 ? 1 : 0;
  result.summary.padding_only =
      (total_read != 0 && next_record_index == 0 &&
       filler_bytes == total_read)
          ? 1
          : 0;
  result.summary.accepted_digest =
      tvstep::StreamParser::finish_aggregate(accepted_digest_xor);
  result.summary.rejected_digest =
      tvstep::StreamParser::finish_aggregate(rejected_digest_xor);

  std::sort(latencies.begin(), latencies.end());
  result.latency.count = static_cast<std::uint64_t>(latencies.size());
  if (!latencies.empty()) {
    const std::uint64_t count =
        static_cast<std::uint64_t>(latencies.size());
    auto percentile = [&](std::uint64_t numerator) {
      const std::uint64_t rank =
          (count * numerator + 99U) / 100U;
      return latencies[rank == 0 ? 0 : rank - 1];
    };
    result.latency.p50_ns = percentile(50);
    result.latency.p95_ns = percentile(95);
    result.latency.max_ns = latencies.back();
    result.latency.total_ns =
        std::accumulate(latencies.begin(), latencies.end(), std::uint64_t{0});
  }
  return result;
}

struct SequentialResult {
  tvstep::ParserSummary summary;
  tvstep::FeedLatencySummary latency;
};

SequentialResult run_sequential(
    const Arguments& args, const std::string& accepted_path,
    const std::string& rejected_path,
    const std::string& retransmit_path) {
  JsonWriter writer(accepted_path, rejected_path, retransmit_path);
  tvstep::ParserOptions options;
  options.max_record_bytes = args.max_record_bytes;
  tvstep::StreamParser parser(options);
  parser.set_sink(&writer);
  std::ifstream input(args.input, std::ios::binary);
  if (!input) {
    throw std::runtime_error("cannot open input: " + args.input);
  }
  process_stream(input, args.mode, args.chunk_size, args.seed, parser);
  parser.finish();
  writer.flush();
  return {parser.summary(), parser.feed_latency()};
}

}  // namespace

int main(int argc, char** argv) {
  if (argc < 2 || std::string(argv[1]) != "process") {
    usage();
    return 2;
  }
  try {
    const Arguments args = parse_args(argc, argv);
    ensure_directory(args.out_dir);
    const std::string accepted_path =
        path_join(args.out_dir, args.prefix + ".accepted.jsonl");
    const std::string rejected_path =
        path_join(args.out_dir, args.prefix + ".rejected.jsonl");
    const std::string retransmit_path =
        path_join(args.out_dir, args.prefix + ".retransmit.jsonl");
    const std::string summary_path =
        path_join(args.out_dir, args.prefix + ".summary.json");

    int threads = args.threads;
    const bool parallel_capable =
        args.mode == ChunkMode::fixed || args.mode == ChunkMode::burst ||
        args.mode == ChunkMode::sequential;
    if (threads == 0 && parallel_capable) {
      const std::uint64_t input_bytes =
          std::filesystem::file_size(args.input);
      if (input_bytes >= (512ULL << 20ULL)) {
        const unsigned hardware = std::thread::hardware_concurrency();
        threads = static_cast<int>(std::min<unsigned>(4, hardware == 0 ? 1 : hardware));
      }
    }
    if (threads <= 1 || !parallel_capable) {
      const std::uint64_t start = now_ns();
      const SequentialResult result =
          run_sequential(args, accepted_path, rejected_path,
                         retransmit_path);
      write_summary(summary_path, args.input, args.mode, args.chunk_size,
                    result.summary, result.latency, now_ns() - start,
                    peak_rss_kib(),
                    {accepted_path, rejected_path, retransmit_path});
    } else {
      const std::uint64_t start = now_ns();
      ParallelResult result = run_parallel(
          args, accepted_path, rejected_path, retransmit_path, threads,
          args.mode, args.chunk_size);
      if (result.fallback) {
        std::error_code ignored;
        std::filesystem::remove(accepted_path, ignored);
        std::filesystem::remove(rejected_path, ignored);
        std::filesystem::remove(retransmit_path, ignored);
        const std::uint64_t retry_start = now_ns();
        const SequentialResult sequential =
            run_sequential(args, accepted_path, rejected_path,
                           retransmit_path);
        write_summary(summary_path, args.input, args.mode, args.chunk_size,
                      sequential.summary, sequential.latency,
                      now_ns() - retry_start, peak_rss_kib(),
                      {accepted_path, rejected_path, retransmit_path});
      } else {
        write_summary(summary_path, args.input, args.mode, args.chunk_size,
                      result.summary, result.latency, now_ns() - start,
                      peak_rss_kib(),
                      {accepted_path, rejected_path, retransmit_path});
      }
    }
    return 0;
  } catch (const std::exception& error) {
    std::cerr << "tvstep: " << error.what() << "\n";
    return 2;
  }
}
