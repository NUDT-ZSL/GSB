#include "json.hpp"
#include "wxarchive/archive.hpp"
#include "wxarchive/frame.hpp"

#include <array>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <optional>
#include <sstream>
#include <string>
#include <string_view>
#include <vector>

namespace {

using wxarchive::ArchiveOptions;
using wxarchive::ArchiveReader;
using wxarchive::ArchiveWriter;
using wxarchive::Arrival;
using wxarchive::ReadResult;
using wxarchive::json::Value;

struct Arguments {
  std::string command;
  std::vector<std::string> positional;
  std::vector<std::pair<std::string, std::string>> options;

  std::optional<std::string> get(std::string_view name) const {
    for (const auto& [key, value] : options) {
      if (key == name) {
        return value;
      }
    }
    return std::nullopt;
  }

  bool has(std::string_view name) const { return get(name).has_value(); }

  std::uint64_t get_u64(std::string_view name,
                        std::uint64_t fallback) const {
    const auto text = get(name);
    if (!text.has_value()) {
      return fallback;
    }
    try {
      std::size_t used = 0;
      const auto value = std::stoull(*text, &used);
      if (used != text->size()) {
        throw std::invalid_argument("trailing");
      }
      return value;
    } catch (const std::exception&) {
      throw std::runtime_error("invalid numeric value for --" +
                               std::string(name));
    }
  }
};

Arguments parse_arguments(int argc, char** argv) {
  Arguments result;
  if (argc > 1) {
    result.command = argv[1];
  }
  for (int i = 2; i < argc; ++i) {
    std::string arg = argv[i];
    if (arg.rfind("--", 0) == 0) {
      if (i + 1 < argc && std::string(argv[i + 1]).rfind("--", 0) != 0) {
        result.options.emplace_back(arg.substr(2), argv[++i]);
      } else {
        result.options.emplace_back(arg.substr(2), "true");
      }
    } else {
      result.positional.push_back(std::move(arg));
    }
  }
  return result;
}

void print_usage() {
  std::cout
      << "wxarchive - immutable METAR/SPECI archive writer and random reader\n\n"
      << "Usage:\n"
      << "  wxarchive ingest --input arrivals.jsonl --output run-prefix\n"
      << "      [--work-dir DIR] [--buffer-bytes N] [--sort-chunk-bytes N]\n"
      << "      [--writer-queue-bytes N]\n"
      << "      [--offsets-jsonl] [--frame-index-file] [--no-fsync] [--strict]\n"
      << "  wxarchive read --archive run.wxa --arrival-index run.wxi\n"
      << "      [--frame-index run.wxf] (--arrival N | --frame N)\n"
      << "      [--body-out FILE | --raw-body]\n"
      << "  wxarchive export-offsets --arrival-index run.wxi --output table.jsonl\n"
      << "  wxarchive version\n\n"
      << "ingest writes:\n"
      << "  PREFIX.wxa                 immutable frame archive\n"
      << "  PREFIX.wxi                 fixed-size index for every arrival\n"
      << "  PREFIX.wxf                 fixed-size index for archived frames\n"
      << "  PREFIX.offsets.jsonl       optional compact offset/length ledger\n"
      << "  PREFIX.dispositions.jsonl  every arrival decision and field readout\n"
      << "  PREFIX.revisions.jsonl     revision ownership by message id\n"
      << "  PREFIX.summary.json        throughput, latency and peak RSS\n";
}

const Value* find_any(const Value& object,
                      std::initializer_list<std::string_view> keys) {
  for (const auto key : keys) {
    const Value* value = object.find(key);
    if (value != nullptr) {
      return value;
    }
  }
  return nullptr;
}

std::optional<std::string> string_any(
    const Value& object, std::initializer_list<std::string_view> keys) {
  const Value* value = find_any(object, keys);
  if (value == nullptr || value->is_null()) {
    return std::nullopt;
  }
  if (value->is_string()) {
    return value->text;
  }
  if (value->is_number()) {
    return value->text;
  }
  return std::nullopt;
}

std::optional<std::uint64_t> uint_any(
    const Value& object, std::initializer_list<std::string_view> keys) {
  const Value* value = find_any(object, keys);
  if (value == nullptr || value->is_null()) {
    return std::nullopt;
  }
  return value->as_uint64();
}

bool bool_any(const Value& object, std::initializer_list<std::string_view> keys,
              bool fallback) {
  const Value* value = find_any(object, keys);
  if (value == nullptr || !value->is_bool()) {
    return fallback;
  }
  return value->boolean;
}

Arrival arrival_from_json(const Value& object, std::uint64_t line_number) {
  if (!object.is_object()) {
    throw std::runtime_error("arrival line must be a JSON object");
  }
  Arrival arrival;
  arrival.body = string_any(object, {"body", "message", "text", "raw"})
                     .value_or(std::string());
  arrival.message_type =
      string_any(object, {"message_type", "report_type", "type"})
          .value_or(std::string());
  arrival.message_id =
      string_any(object, {"message_id", "report_id"})
          .value_or(std::string());
  arrival.station = string_any(object, {"station", "station_id"})
                        .value_or(std::string());
  arrival.revision = string_any(object, {"revision", "revision_id", "rev"})
                         .value_or(std::string());
  arrival.arrival_id =
      string_any(object, {"arrival_id", "ingestion_id", "source_id"})
          .value_or("A" + std::to_string(line_number));

  arrival.source_start = uint_any(object, {"source_start", "start"});
  arrival.source_end = uint_any(object, {"source_end", "end"});
  if (const Value* boundary = object.find("boundary");
      boundary != nullptr && boundary->is_object()) {
    if (!arrival.source_start.has_value()) {
      arrival.source_start = uint_any(*boundary, {"start", "source_start"});
    }
    if (!arrival.source_end.has_value()) {
      arrival.source_end = uint_any(*boundary, {"end", "source_end"});
    }
    if (const Value* complete = boundary->find("complete");
        complete != nullptr && complete->is_bool()) {
      arrival.complete = complete->boolean;
    }
  }
  arrival.complete =
      bool_any(object, {"complete"}, arrival.complete) &&
      !bool_any(object, {"truncated", "incomplete"}, false);

  if (const Value* units = object.find("units");
      units != nullptr && units->is_object()) {
    arrival.units.wind_speed =
        string_any(*units, {"wind_speed", "speed"})
            .value_or(std::string());
    arrival.units.visibility =
        string_any(*units, {"visibility"}).value_or(std::string());
    arrival.units.qnh = string_any(*units, {"qnh", "pressure"})
                            .value_or(std::string());
  }
  if (arrival.units.wind_speed.empty()) {
    arrival.units.wind_speed =
        string_any(object, {"wind_speed_unit"}).value_or(std::string());
  }
  if (arrival.units.visibility.empty()) {
    arrival.units.visibility =
        string_any(object, {"visibility_unit"}).value_or(std::string());
  }
  if (arrival.units.qnh.empty()) {
    arrival.units.qnh =
        string_any(object, {"qnh_unit", "pressure_unit"})
            .value_or(std::string());
  }
  return arrival;
}

int command_ingest(const Arguments& args) {
  const auto input = args.get("input");
  const auto output = args.get("output");
  if (!input.has_value() || !output.has_value()) {
    std::cerr << "ingest requires --input and --output\n";
    return 2;
  }

  std::ifstream input_file(*input);
  if (!input_file) {
    std::cerr << "cannot open input: " << *input << "\n";
    return 2;
  }

  ArchiveOptions options;
  const std::filesystem::path prefix(*output);
  options.archive_path = prefix;
  options.archive_path += ".wxa";
  options.arrival_index_path = prefix;
  options.arrival_index_path += ".wxi";
  options.frame_index_path = prefix;
  options.frame_index_path += ".wxf";
  options.offsets_path = prefix;
  options.offsets_path += ".offsets.jsonl";
  options.dispositions_path = prefix;
  options.dispositions_path += ".dispositions.jsonl";
  options.revisions_path = prefix;
  options.revisions_path += ".revisions.jsonl";
  options.summary_path = prefix;
  options.summary_path += ".summary.json";
  if (const auto work = args.get("work-dir"); work.has_value()) {
    options.work_dir = *work;
  }
  options.write_buffer_bytes = static_cast<std::size_t>(
      args.get_u64("buffer-bytes", options.write_buffer_bytes));
  options.revision_sort_chunk_bytes = static_cast<std::size_t>(
      args.get_u64("sort-chunk-bytes", options.revision_sort_chunk_bytes));
  options.writer_queue_bytes = static_cast<std::size_t>(
      args.get_u64("writer-queue-bytes", options.writer_queue_bytes));
  options.write_offsets_jsonl = args.has("offsets-jsonl");
  options.write_frame_index = args.has("frame-index-file");
  options.durable_finalize = !args.has("no-fsync");

  const bool strict = args.has("strict");
  std::uint64_t malformed_lines = 0;
  try {
    ArchiveWriter writer(options);
    std::string line;
    std::uint64_t line_number = 0;
    while (std::getline(input_file, line)) {
      ++line_number;
      if (line.empty()) {
        continue;
      }
      std::string error;
      auto parsed = wxarchive::json::Parser(line).parse(&error);
      if (!parsed.has_value()) {
        ++malformed_lines;
        if (strict) {
          std::cerr << "line " << line_number << ": " << error << "\n";
          return 2;
        }
        Arrival rejected;
        rejected.arrival_id = "LINE:" + std::to_string(line_number);
        writer.append(rejected);
        continue;
      }
      try {
        writer.append(arrival_from_json(*parsed, line_number));
      } catch (const std::exception& error_value) {
        if (strict) {
          throw;
        }
        ++malformed_lines;
        Arrival rejected;
        rejected.arrival_id = "LINE:" + std::to_string(line_number);
        writer.append(rejected);
      }
    }
    const auto summary = writer.finish();
    std::ifstream summary_file(options.summary_path);
    if (summary_file) {
      std::ostringstream contents;
      contents << summary_file.rdbuf();
      std::cout << contents.str();
    } else {
      std::cout << "{\"arrivals\":" << summary.arrival_count
                << ",\"archived\":" << summary.archived_count
                << ",\"pending_continuation\":" << summary.pending_count
                << ",\"rejected_uncodable\":" << summary.rejected_count
                << "}\n";
    }
    if (malformed_lines != 0) {
      std::cerr << "warning: " << malformed_lines
                << " malformed input line(s) were recorded as rejected arrivals\n";
    }
    return 0;
  } catch (const std::exception& error_value) {
    std::cerr << "ingest failed: " << error_value.what() << "\n";
    return 2;
  }
}

std::string body_field_json(const ReadResult& result, bool include_body) {
  std::string out;
  out.reserve(384 + (include_body ? result.body.size() * 2 : 0));
  out += "{\"schema\":\"wx-read-result/v1\",\"arrival_seq\":";
  out += std::to_string(result.index.arrival_seq);
  out += ",\"frame_ordinal\":";
  out += std::to_string(result.index.frame_ordinal);
  out += ",\"offset\":";
  out += std::to_string(result.index.offset);
  out += ",\"length\":";
  out += std::to_string(result.index.length);
  out += ",\"payload_length\":";
  out += std::to_string(result.header.payload_length);
  out += ",\"payload_crc32\":";
  out += std::to_string(result.header.payload_crc32);
  out += ",\"message_type\":\"";
  out += wxarchive::to_string(result.header.message_type);
  out += "\",\"field_presence\":";
  out += std::to_string(result.header.field_presence);
  out += ",\"fields\":{";
  bool first = true;
  const auto append = [&](const char* name, std::uint32_t bit,
                          std::int32_t value) {
    if (!first) {
      out += ",";
    }
    first = false;
    out += "\"";
    out += name;
    out += "\":";
    out += (result.header.field_presence & bit) != 0
               ? std::to_string(value)
               : "null";
  };
  append("time_ddhhmm", wxarchive::kFieldTime, result.header.time_ddhhmm);
  append("wind_direction_deg", wxarchive::kFieldWindDirection,
         result.header.wind_direction_deg);
  append("wind_speed_x10", wxarchive::kFieldWindSpeed,
         result.header.wind_speed_x10);
  append("wind_gust_x10", wxarchive::kFieldWindGust,
         result.header.wind_gust_x10);
  append("visibility_scaled", wxarchive::kFieldVisibility,
         result.header.visibility_scaled);
  append("qnh_scaled", wxarchive::kFieldQnh, result.header.qnh_scaled);
  out += "},\"flags\":";
  out += std::to_string(result.header.flags);
  if (include_body) {
    out += ",\"body\":\"";
    out += wxarchive::json::escape(result.body);
    out += "\"";
  }
  out += "}\n";
  return out;
}

int command_read(const Arguments& args) {
  const auto archive = args.get("archive");
  const auto arrival_index = args.get("arrival-index");
  const auto frame_index = args.get("frame-index");
  if (!archive.has_value() || !arrival_index.has_value()) {
    std::cerr << "read requires --archive and --arrival-index\n";
    return 2;
  }
  try {
    ArchiveReader reader(*archive, *arrival_index,
                         frame_index.value_or(std::string()));
    ReadResult result;
    if (args.has("arrival")) {
      result = reader.read_arrival(args.get_u64("arrival", 0));
    } else if (args.has("frame")) {
      result = reader.read_frame(args.get_u64("frame", 0));
    } else {
      std::cerr << "read requires --arrival N or --frame N\n";
      return 2;
    }
    if (const auto body_out = args.get("body-out"); body_out.has_value()) {
      std::ofstream output(*body_out, std::ios::binary);
      if (!output) {
        std::cerr << "cannot open --body-out\n";
        return 2;
      }
      output.write(result.body.data(),
                   static_cast<std::streamsize>(result.body.size()));
    }
    if (args.has("raw-body")) {
      std::cout.write(result.body.data(),
                      static_cast<std::streamsize>(result.body.size()));
    } else {
      std::cout << body_field_json(result, !args.has("no-body"));
    }
    return 0;
  } catch (const std::exception& error_value) {
    std::cerr << "read failed: " << error_value.what() << "\n";
    return 2;
  }
}

int command_export_offsets(const Arguments& args) {
  const auto index_path = args.get("arrival-index");
  const auto output_path = args.get("output");
  if (!index_path.has_value() || !output_path.has_value()) {
    std::cerr << "export-offsets requires --arrival-index and --output\n";
    return 2;
  }
  try {
    std::ifstream input(*index_path, std::ios::binary);
    if (!input) {
      std::cerr << "cannot open arrival index\n";
      return 2;
    }
    std::array<std::uint8_t, wxarchive::kWxIndexHeaderSize> header{};
    input.read(reinterpret_cast<char*>(header.data()),
               static_cast<std::streamsize>(header.size()));
    std::uint64_t count = 0;
    std::string error;
    if (!wxarchive::decode_index_header(header, wxarchive::kWxIndexMagic, count,
                                        &error)) {
      std::cerr << "invalid arrival index: " << error << "\n";
      return 2;
    }
    std::size_t buffer_size = 1U << 20U;
    std::vector<char> buffer(buffer_size);
    std::ofstream output;
    output.rdbuf()->pubsetbuf(buffer.data(),
                              static_cast<std::streamsize>(buffer.size()));
    output.open(*output_path, std::ios::binary);
    if (!output) {
      std::cerr << "cannot open export output\n";
      return 2;
    }
    for (std::uint64_t sequence = 0; sequence < count; ++sequence) {
      std::array<std::uint8_t, wxarchive::kWxIndexRecordSize> bytes{};
      input.read(reinterpret_cast<char*>(bytes.data()),
                 static_cast<std::streamsize>(bytes.size()));
      if (input.gcount() != static_cast<std::streamsize>(bytes.size())) {
        std::cerr << "arrival index is truncated\n";
        return 2;
      }
      wxarchive::IndexRecord record;
      if (!wxarchive::decode_index_record(bytes, record, &error)) {
        std::cerr << "invalid arrival index record: " << error << "\n";
        return 2;
      }
      if (record.status != wxarchive::IndexStatus::archived) {
        continue;
      }
      output << "{\"f\":" << record.frame_ordinal << ",\"a\":"
             << record.arrival_seq << ",\"o\":" << record.offset
             << ",\"l\":" << record.length << "}\n";
    }
    return 0;
  } catch (const std::exception& error_value) {
    std::cerr << "export-offsets failed: " << error_value.what() << "\n";
    return 2;
  }
}

}  // namespace

int main(int argc, char** argv) {
  const Arguments args = parse_arguments(argc, argv);
  if (args.command == "ingest") {
    return command_ingest(args);
  }
  if (args.command == "read") {
    return command_read(args);
  }
  if (args.command == "export-offsets") {
    return command_export_offsets(args);
  }
  if (args.command == "version" || args.command == "--version") {
    std::cout << "wxarchive 1.0.0\n";
    return 0;
  }
  if (args.command.empty() || args.command == "help" ||
      args.command == "--help" || args.command == "-h") {
    print_usage();
    return args.command.empty() ? 2 : 0;
  }
  std::cerr << "unknown command: " << args.command << "\n\n";
  print_usage();
  return 2;
}
