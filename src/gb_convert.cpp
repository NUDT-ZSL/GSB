#include "gb_core.hpp"

#include <algorithm>
#include <cerrno>
#include <chrono>
#include <cmath>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <sstream>
#include <stdexcept>
#include <string>
#include <string_view>
#include <vector>

namespace {

struct Options {
  std::string input_path;
  std::string output_dir = "converted";
  std::uint64_t max_frames = 0;
  bool discard = false;
  bool quiet = false;
};

void printUsage(std::FILE* stream) {
  std::fprintf(
      stream,
      "Usage: gb_convert [--input FILE] [--out DIR] [--max-frames N]\n"
      "                  [--discard] [--quiet]\n"
      "\n"
      "Reads one escaped fixed-field frame per line. Without --input, reads\n"
      "stdin. The default output directory is ./converted.\n");
}

bool parseU64(std::string_view text, std::uint64_t& value) {
  if (text.empty()) {
    return false;
  }
  value = 0;
  for (const char ch : text) {
    if (ch < '0' || ch > '9') {
      return false;
    }
    const std::uint64_t digit = static_cast<std::uint64_t>(ch - '0');
    if (value > (UINT64_MAX - digit) / 10) {
      return false;
    }
    value = value * 10 + digit;
  }
  return true;
}

bool parseOptions(int argc, char** argv, Options& options,
                  std::string& error) {
  bool positional_input_used = false;
  bool positional_output_used = false;
  for (int i = 1; i < argc; ++i) {
    const std::string_view arg(argv[i]);
    if (arg == "--help" || arg == "-h") {
      printUsage(stdout);
      std::exit(0);
    }
    if (arg == "--quiet" || arg == "-q") {
      options.quiet = true;
      continue;
    }
    if (arg == "--discard") {
      options.discard = true;
      continue;
    }
    if (arg == "--input" || arg == "-i") {
      if (++i >= argc) {
        error = "missing value after --input";
        return false;
      }
      options.input_path = argv[i];
      continue;
    }
    if (arg == "--out" || arg == "-o") {
      if (++i >= argc) {
        error = "missing value after --out";
        return false;
      }
      options.output_dir = argv[i];
      continue;
    }
    if (arg == "--max-frames") {
      if (++i >= argc || !parseU64(argv[i], options.max_frames)) {
        error = "invalid value after --max-frames";
        return false;
      }
      continue;
    }
    if (!arg.empty() && arg.front() == '-') {
      error = "unknown option: " + std::string(arg);
      return false;
    }
    if (!positional_input_used) {
      options.input_path = arg;
      positional_input_used = true;
    } else if (!positional_output_used) {
      options.output_dir = arg;
      positional_output_used = true;
    } else {
      error = "too many positional arguments";
      return false;
    }
  }
  return true;
}

std::string valueOrMarker(const std::string& value) {
  return value.empty() ? std::string("(empty)") : value;
}

void appendCategoryCounts(std::string& row, const gb::CategoryCounts& counts) {
  row.push_back('\t');
  gb::appendUnsigned(row, counts.invalid_byte);
  row.push_back('\t');
  gb::appendUnsigned(row, counts.unconvertible);
  row.push_back('\t');
  gb::appendUnsigned(row, counts.truncated_sequence);
  row.push_back('\t');
  gb::appendUnsigned(row, counts.field_too_long);
  row.push_back('\t');
  gb::appendUnsigned(row, counts.field_too_short);
  row.push_back('\t');
  gb::appendUnsigned(row, counts.empty_frame);
  row.push_back('\t');
  gb::appendUnsigned(row, counts.too_few_fields);
  row.push_back('\t');
  gb::appendUnsigned(row, counts.too_many_fields);
  row.push_back('\t');
  gb::appendUnsigned(row, counts.unknown_encoding);
}

class FrameFailureSink {
 public:
  FrameFailureSink(std::uint64_t frame, gb::BufferedWriter* failures,
                   std::string& row)
      : frame_(frame), failures_(failures), row_(row) {}

  void emit(long long field_index, const std::string& name,
            const char* encoding, const gb::Failure& failure) {
    row_.clear();
    gb::appendUnsigned(row_, frame_);
    row_.push_back('\t');
    if (field_index >= 0) {
      gb::appendUnsigned(row_, static_cast<std::uint64_t>(field_index));
    } else {
      row_.append("-1");
    }
    row_.push_back('\t');
    row_.append(name);
    row_.push_back('\t');
    row_.append(encoding);
    row_.push_back('\t');
    gb::appendUnsigned(row_, failure.offset);
    row_.push_back('\t');
    gb::appendUnsigned(row_, failure.length);
    row_.push_back('\t');
    row_.append(gb::categoryName(failure.category));
    row_.push_back('\n');
    if (failures_ != nullptr) {
      failures_->append(row_);
    }
  }

 private:
  std::uint64_t frame_;
  gb::BufferedWriter* failures_;
  std::string& row_;
};

}  // namespace

int main(int argc, char** argv) {
  Options options;
  std::string option_error;
  if (!parseOptions(argc, argv, options, option_error)) {
    std::fprintf(stderr, "gb_convert: %s\n", option_error.c_str());
    printUsage(stderr);
    return 2;
  }

  std::FILE* input = stdin;
  if (!options.input_path.empty()) {
    input = std::fopen(options.input_path.c_str(), "rb");
    if (input == nullptr) {
      std::fprintf(stderr, "gb_convert: cannot open input %s: %s\n",
                   options.input_path.c_str(), std::strerror(errno));
      return 2;
    }
  }

  gb::BufferedWriter* values = nullptr;
  gb::BufferedWriter* failures = nullptr;
  gb::BufferedWriter* frames = nullptr;
  gb::BufferedWriter* batches = nullptr;
  gb::BufferedWriter* origins = nullptr;
  std::FILE* values_file = nullptr;
  std::FILE* failures_file = nullptr;
  std::FILE* frames_file = nullptr;
  std::FILE* batches_file = nullptr;
  std::FILE* origins_file = nullptr;

  auto closeOutputs = [&]() {
    if (values != nullptr) {
      values->flush();
    }
    if (failures != nullptr) {
      failures->flush();
    }
    if (frames != nullptr) {
      frames->flush();
    }
    if (batches != nullptr) {
      batches->flush();
    }
    if (origins != nullptr) {
      origins->flush();
    }
    if (values_file != nullptr) {
      std::fclose(values_file);
    }
    if (failures_file != nullptr) {
      std::fclose(failures_file);
    }
    if (frames_file != nullptr) {
      std::fclose(frames_file);
    }
    if (batches_file != nullptr) {
      std::fclose(batches_file);
    }
    if (origins_file != nullptr) {
      std::fclose(origins_file);
    }
  };

  try {
    if (!options.discard) {
      std::filesystem::create_directories(options.output_dir);
      const auto values_path =
          std::filesystem::path(options.output_dir) / "values.tsv";
      const auto failures_path =
          std::filesystem::path(options.output_dir) / "failures.tsv";
      const auto frames_path =
          std::filesystem::path(options.output_dir) / "frames.tsv";
      const auto batches_path =
          std::filesystem::path(options.output_dir) / "batches.tsv";
      const auto origins_path =
          std::filesystem::path(options.output_dir) / "origins.tsv";

      values_file = std::fopen(values_path.string().c_str(), "wb");
      failures_file = std::fopen(failures_path.string().c_str(), "wb");
      frames_file = std::fopen(frames_path.string().c_str(), "wb");
      batches_file = std::fopen(batches_path.string().c_str(), "wb");
      origins_file = std::fopen(origins_path.string().c_str(), "wb");
      if (values_file == nullptr || failures_file == nullptr ||
          frames_file == nullptr || batches_file == nullptr ||
          origins_file == nullptr) {
        throw std::runtime_error("cannot create output files in " +
                                 options.output_dir);
      }

      values = new gb::BufferedWriter(values_file);
      failures = new gb::BufferedWriter(failures_file, 1U << 16);
      frames = new gb::BufferedWriter(frames_file);
      batches = new gb::BufferedWriter(batches_file);
      origins = new gb::BufferedWriter(origins_file);
      values->append(gb::kValuesHeader);
      failures->append(gb::kFailuresHeader);
      frames->append(gb::kFramesHeader);
    }

    gb::LineReader reader(input);
    gb::Decoder decoder;
    gb::ParsedLine parsed;
    gb::DecodedField decoded;
    gb::LatencyHistogram latency;
    gb::BatchMap batch_map;
    gb::OriginMap origin_map;
    std::string line;
    std::string row;
    using Clock = std::chrono::steady_clock;
    const auto overall_start = Clock::now();

    std::uint64_t frame_count = 0;
    std::uint64_t field_count_total = 0;
    std::uint64_t failure_count_total = 0;
    std::uint64_t ok_field_total = 0;
    std::uint64_t failed_field_total = 0;

    while (reader.next(line)) {
      if (options.max_frames != 0 && frame_count >= options.max_frames) {
        break;
      }
      const auto frame_start = Clock::now();
      parsed.fields.clear();
      gb::parseLine(line, parsed);

      const std::size_t input_fields = parsed.fields.size();
      std::string batch_value;
      std::string origin_value;
      std::uint64_t frame_failures = 0;
      std::uint64_t ok_fields = 0;
      std::uint64_t failed_fields = 0;
      std::vector<gb::Failure> frame_failures_list;
      gb::CategoryCounts frame_categories;
      FrameFailureSink failure_sink(frame_count, failures, row);

      for (std::size_t field_index = 0; field_index < parsed.fields.size();
           ++field_index) {
        const gb::ParsedField& field = parsed.fields[field_index];
        decoder.decode(field, decoded);
        const bool field_ok = decoded.ok();
        const char* field_status =
            field_ok ? "ok" : (decoded.utf8.empty() ? "failed" : "partial");
        const std::string name = gb::fieldName(field_index);

        if (field_index == 0) {
          batch_value = decoded.utf8;
        } else if (field_index == 1) {
          origin_value = decoded.utf8;
        }

        if (values != nullptr) {
          row.clear();
          gb::appendUnsigned(row, frame_count);
          row.push_back('\t');
          gb::appendUnsigned(row, field_index);
          row.push_back('\t');
          row.append(name);
          row.push_back('\t');
          row.append(gb::encodingName(field.encoding));
          row.push_back('\t');
          row.append(field_status);
          row.push_back('\t');
          gb::appendTsvEscaped(row, decoded.utf8);
          row.push_back('\n');
          values->append(row);
        }

        if (field_ok) {
          ++ok_fields;
          ++ok_field_total;
        } else {
          ++failed_fields;
          ++failed_field_total;
          frame_failures += decoded.failureCount();
          failure_count_total += decoded.failureCount();
          for (const auto& failure : decoded.failures) {
            frame_categories.add(failure.category);
            failure_sink.emit(static_cast<long long>(field_index), name,
                              gb::encodingName(field.encoding), failure);
          }
        }
      }

      const char* frame_status = nullptr;
      if (parsed.fields.empty()) {
        frame_status = "empty_frame";
        gb::Failure synthetic{0, 0, gb::FailureCategory::EmptyFrame};
        frame_failures_list.push_back(synthetic);
        frame_categories.add(gb::FailureCategory::EmptyFrame);
        failure_sink.emit(-1, "frame", "-", synthetic);
      } else if (parsed.fields.size() < gb::kMinFields) {
        frame_status = "too_few_fields";
        gb::Failure synthetic{0, 0, gb::FailureCategory::TooFewFields};
        frame_failures_list.push_back(synthetic);
        frame_categories.add(gb::FailureCategory::TooFewFields);
        failure_sink.emit(-1, "frame", "-", synthetic);
      } else if (parsed.fields.size() > gb::kMaxFields) {
        frame_status = "too_many_fields";
        gb::Failure synthetic{0, 0, gb::FailureCategory::TooManyFields};
        frame_failures_list.push_back(synthetic);
        frame_categories.add(gb::FailureCategory::TooManyFields);
        failure_sink.emit(-1, "frame", "-", synthetic);
      } else {
        frame_status = frame_failures == 0 ? "ok" : "partial";
      }
      frame_failures += frame_failures_list.size();
      failure_count_total += frame_failures_list.size();

      if (frames != nullptr) {
        row.clear();
        gb::appendUnsigned(row, frame_count);
        row.push_back('\t');
        gb::appendUnsigned(row, input_fields);
        row.push_back('\t');
        gb::appendTsvEscaped(row, valueOrMarker(batch_value));
        row.push_back('\t');
        gb::appendTsvEscaped(row, valueOrMarker(origin_value));
        row.push_back('\t');
        row.append(frame_status);
        row.push_back('\t');
        gb::appendUnsigned(row, ok_fields);
        row.push_back('\t');
        gb::appendUnsigned(row, failed_fields);
        row.push_back('\t');
        gb::appendUnsigned(row, frame_failures);
        row.push_back('\n');
        frames->append(row);
      }

      const std::string batch_key = valueOrMarker(batch_value);
      const std::string origin_key = valueOrMarker(origin_value);
      auto& batch = batch_map[{origin_key, batch_key}];
      batch.origin = origin_key;
      batch.batch = batch_key;
      ++batch.frames;
      batch.fields_total += input_fields;
      batch.fields_ok += ok_fields;
      batch.failed_fields += failed_fields;
      batch.failures += frame_failures;
      batch.categories.invalid_byte += frame_categories.invalid_byte;
      batch.categories.unconvertible += frame_categories.unconvertible;
      batch.categories.truncated_sequence += frame_categories.truncated_sequence;
      batch.categories.field_too_long += frame_categories.field_too_long;
      batch.categories.field_too_short += frame_categories.field_too_short;
      batch.categories.empty_frame += frame_categories.empty_frame;
      batch.categories.too_few_fields += frame_categories.too_few_fields;
      batch.categories.too_many_fields += frame_categories.too_many_fields;
      batch.categories.unknown_encoding += frame_categories.unknown_encoding;
      if (std::string_view(frame_status) == "ok") {
        ++batch.trusted_frames;
      }

      ++frame_count;
      field_count_total += input_fields;
      const auto frame_end = Clock::now();
      latency.add(
          std::chrono::duration<double, std::micro>(frame_end - frame_start)
              .count());
    }

    for (const auto& entry : batch_map) {
      const auto& batch = entry.second;
      auto& origin = origin_map[batch.origin];
      origin.origin = batch.origin;
      ++origin.batches;
      origin.frames += batch.frames;
      origin.trusted_frames += batch.trusted_frames;
      origin.fields_total += batch.fields_total;
      origin.fields_ok += batch.fields_ok;
      origin.failed_fields += batch.failed_fields;
      origin.failures += batch.failures;
      origin.categories.invalid_byte += batch.categories.invalid_byte;
      origin.categories.unconvertible += batch.categories.unconvertible;
      origin.categories.truncated_sequence += batch.categories.truncated_sequence;
      origin.categories.field_too_long += batch.categories.field_too_long;
      origin.categories.field_too_short += batch.categories.field_too_short;
      origin.categories.empty_frame += batch.categories.empty_frame;
      origin.categories.too_few_fields += batch.categories.too_few_fields;
      origin.categories.too_many_fields += batch.categories.too_many_fields;
      origin.categories.unknown_encoding += batch.categories.unknown_encoding;
    }

    if (batches != nullptr) {
      batches->append(gb::kBatchesHeader);
      for (const auto& entry : batch_map) {
        const auto& batch = entry.second;
        row.clear();
        gb::appendTsvEscaped(row, batch.origin);
        row.push_back('\t');
        gb::appendTsvEscaped(row, batch.batch);
        row.push_back('\t');
        gb::appendUnsigned(row, batch.frames);
        row.push_back('\t');
        gb::appendUnsigned(row, batch.trusted_frames);
        row.push_back('\t');
        gb::appendUnsigned(row, batch.fields_total);
        row.push_back('\t');
        gb::appendUnsigned(row, batch.fields_ok);
        row.push_back('\t');
        gb::appendUnsigned(row, batch.failed_fields);
        row.push_back('\t');
        gb::appendUnsigned(row, batch.failures);
        row.push_back('\t');
        gb::appendRate(row, batch.fields_ok, batch.fields_total);
        row.push_back('\t');
        gb::appendRate(row, batch.trusted_frames, batch.frames);
        row.push_back('\t');
        row.append(batch.trusted_frames == batch.frames ? "yes" : "no");
        appendCategoryCounts(row, batch.categories);
        row.push_back('\n');
        batches->append(row);
      }
    }

    if (origins != nullptr) {
      origins->append(gb::kOriginsHeader);
      for (const auto& entry : origin_map) {
        const auto& origin = entry.second;
        row.clear();
        gb::appendTsvEscaped(row, origin.origin);
        row.push_back('\t');
        gb::appendUnsigned(row, origin.batches);
        row.push_back('\t');
        gb::appendUnsigned(row, origin.frames);
        row.push_back('\t');
        gb::appendUnsigned(row, origin.trusted_frames);
        row.push_back('\t');
        gb::appendUnsigned(row, origin.fields_total);
        row.push_back('\t');
        gb::appendUnsigned(row, origin.fields_ok);
        row.push_back('\t');
        gb::appendUnsigned(row, origin.failed_fields);
        row.push_back('\t');
        gb::appendUnsigned(row, origin.failures);
        row.push_back('\t');
        gb::appendRate(row, origin.fields_ok, origin.fields_total);
        row.push_back('\t');
        gb::appendRate(row, origin.trusted_frames, origin.frames);
        appendCategoryCounts(row, origin.categories);
        row.push_back('\n');
        origins->append(row);
      }
    }

    closeOutputs();
    if (input != stdin) {
      std::fclose(input);
      input = stdin;
    }
    const auto overall_end = Clock::now();
    const double elapsed_seconds =
        std::chrono::duration<double>(overall_end - overall_start).count();
    const std::uint64_t input_bytes = reader.bytesConsumed();
    const std::uint64_t output_bytes =
        (values != nullptr ? values->bytesWritten() : 0) +
        (failures != nullptr ? failures->bytesWritten() : 0) +
        (frames != nullptr ? frames->bytesWritten() : 0) +
        (batches != nullptr ? batches->bytesWritten() : 0) +
        (origins != nullptr ? origins->bytesWritten() : 0);
    const double throughput =
        elapsed_seconds > 0.0
            ? static_cast<double>(input_bytes) / (1024.0 * 1024.0) /
                  elapsed_seconds
            : 0.0;
    const double p99_ms = latency.percentile(0.99) / 1000.0;
    const std::uint64_t peak_rss = gb::currentPeakRssBytes();
    const std::uint64_t rss = gb::currentRssBytes();

    std::ostringstream metrics;
    metrics << "metric\tvalue\n";
    metrics << "frames\t" << frame_count << "\n";
    metrics << "fields\t" << field_count_total << "\n";
    metrics << "fields_ok\t" << ok_field_total << "\n";
    metrics << "failed_fields\t" << failed_field_total << "\n";
    metrics << "failures\t" << failure_count_total << "\n";
    metrics << "input_bytes\t" << input_bytes << "\n";
    metrics << "output_bytes\t" << output_bytes << "\n";
    metrics << "throughput_mbps\t" << std::fixed << std::setprecision(6)
            << throughput << "\n";
    metrics << "p99_latency_ms\t" << std::fixed << std::setprecision(6)
            << p99_ms << "\n";
    metrics << "max_latency_ms\t" << std::fixed << std::setprecision(6)
            << latency.maxMicros() / 1000.0 << "\n";
    metrics << "peak_rss_mb\t" << std::fixed << std::setprecision(6)
            << static_cast<double>(peak_rss) / (1024.0 * 1024.0) << "\n";
    metrics << "rss_mb\t" << std::fixed << std::setprecision(6)
            << static_cast<double>(rss) / (1024.0 * 1024.0) << "\n";
    metrics << "batches\t" << batch_map.size() << "\n";
    metrics << "origins\t" << origin_map.size() << "\n";
    metrics << "elapsed_seconds\t" << std::fixed << std::setprecision(6)
            << elapsed_seconds << "\n";

    if (!options.discard) {
      const auto metrics_path =
          std::filesystem::path(options.output_dir) / "metrics.tsv";
      std::FILE* metrics_file =
          std::fopen(metrics_path.string().c_str(), "wb");
      if (metrics_file == nullptr) {
        throw std::runtime_error("cannot create metrics.tsv");
      }
      const std::string text = metrics.str();
      std::fwrite(text.data(), 1, text.size(), metrics_file);
      std::fclose(metrics_file);
    }

    if (!options.quiet) {
      std::fprintf(
          stderr,
          "frames=%llu fields=%llu failures=%llu input_bytes=%llu "
          "throughput_mbps=%.3f p99_latency_ms=%.3f peak_rss_mb=%.2f\n",
          static_cast<unsigned long long>(frame_count),
          static_cast<unsigned long long>(field_count_total),
          static_cast<unsigned long long>(failure_count_total),
          static_cast<unsigned long long>(input_bytes), throughput, p99_ms,
          static_cast<double>(peak_rss) / (1024.0 * 1024.0));
    }
  } catch (const std::exception& exception) {
    closeOutputs();
    if (input != stdin) {
      std::fclose(input);
    }
    std::fprintf(stderr, "gb_convert: %s\n", exception.what());
    return 1;
  }

  return 0;
}
