#include "ldf/adjudicator.hpp"
#include "ldf/json_output.hpp"

#include <algorithm>
#include <chrono>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <random>
#include <stdexcept>
#include <string>
#include <vector>

namespace fs = std::filesystem;
using ldf::ChunkInfo;
using ldf::StreamAdjudicator;

namespace {

struct Options {
  std::string command = "process";
  std::string input;
  std::string out_dir;
  std::string label;
  std::string chunk_mode = "whole";
  std::int64_t chunk_size = 65536;
  std::string chunks_dir;
};

std::vector<char> read_file(const fs::path& path) {
  std::ifstream input(path, std::ios::binary);
  if (!input) throw std::runtime_error("cannot open input file: " + path.string());
  const std::streamoff size = fs::file_size(path);
  std::vector<char> data(static_cast<std::size_t>(size));
  if (size > 0) {
    input.read(data.data(), size);
    if (!input) throw std::runtime_error("cannot read input file: " + path.string());
  }
  return data;
}

void write_file(const fs::path& path, const std::string& content) {
  std::ofstream output(path, std::ios::binary | std::ios::trunc);
  if (!output) throw std::runtime_error("cannot write output file: " + path.string());
  output.write(content.data(), static_cast<std::streamsize>(content.size()));
  if (!output) throw std::runtime_error("failed writing output file: " + path.string());
}

void write_jsonl(const fs::path& path, const std::vector<std::string>& lines) {
  std::ofstream output(path, std::ios::binary | std::ios::trunc);
  if (!output) throw std::runtime_error("cannot write output file: " + path.string());
  for (const std::string& line : lines) {
    output << line << '\n';
  }
  if (!output) throw std::runtime_error("failed writing output file: " + path.string());
}

std::int64_t peak_rss_kib() {
  std::ifstream status("/proc/self/status");
  std::string line;
  while (std::getline(status, line)) {
    if (line.rfind("VmHWM:", 0) == 0) {
      const std::size_t colon = line.find(':');
      std::string value = line.substr(colon + 1);
      try {
        return static_cast<std::int64_t>(std::stoll(value));
      } catch (...) {
        return 0;
      }
    }
  }
  return 0;
}

long long numeric_chunk_key(const fs::path& path) {
  const std::string stem = path.stem().string();
  const std::size_t underscore = stem.rfind('_');
  if (underscore == std::string::npos || underscore + 1 >= stem.size()) return -1;
  for (std::size_t i = underscore + 1; i < stem.size(); ++i) {
    if (stem[i] < '0' || stem[i] > '9') return -1;
  }
  try {
    return std::stoll(stem.substr(underscore + 1));
  } catch (...) {
    return -1;
  }
}

std::vector<fs::path> list_chunk_files(const std::string& directory) {
  std::vector<fs::path> files;
  for (const fs::directory_entry& entry : fs::directory_iterator(directory)) {
    if (entry.is_regular_file() && entry.path().extension() == ".bin") {
      files.push_back(entry.path());
    }
  }
  std::sort(files.begin(), files.end(), [](const fs::path& left, const fs::path& right) {
    const long long left_key = numeric_chunk_key(left);
    const long long right_key = numeric_chunk_key(right);
    if (left_key >= 0 && right_key >= 0 && left_key != right_key) return left_key < right_key;
    return left.filename().string() < right.filename().string();
  });
  return files;
}

Options parse_args(int argc, char** argv) {
  Options options;
  int index = 1;
  if (index < argc && std::string(argv[index]) == "process") ++index;

  for (; index < argc; ++index) {
    const std::string arg = argv[index];
    auto need_value = [&](const std::string& name) -> std::string {
      if (index + 1 >= argc) throw std::runtime_error("missing value for " + name);
      return argv[++index];
    };
    if (arg == "--input") options.input = need_value(arg);
    else if (arg == "--out-dir") options.out_dir = need_value(arg);
    else if (arg == "--label") options.label = need_value(arg);
    else if (arg == "--chunk-mode") options.chunk_mode = need_value(arg);
    else if (arg == "--chunk-size") options.chunk_size = std::stoll(need_value(arg));
    else if (arg == "--chunks-dir") options.chunks_dir = need_value(arg);
    else if (arg == "--help" || arg == "-h") {
      std::cout << "Usage: ldf_cli process --input FILE --out-dir DIR "
                   "[--label LABEL] [--chunk-mode whole|byte|fixed|burst|chunk-dir] "
                   "[--chunk-size N] [--chunks-dir DIR]\n";
      std::exit(0);
    } else {
      throw std::runtime_error("unknown argument: " + arg);
    }
  }

  if (options.out_dir.empty()) throw std::runtime_error("--out-dir is required");
  if (options.chunk_mode == "chunk-dir") {
    if (options.chunks_dir.empty()) throw std::runtime_error("--chunks-dir is required");
  } else if (options.input.empty()) {
    throw std::runtime_error("--input is required unless --chunk-mode chunk-dir is used");
  }
  if (options.label.empty()) {
    if (!options.chunks_dir.empty()) options.label = fs::path(options.chunks_dir).filename().string();
    else options.label = fs::path(options.input).stem().string();
  }
  return options;
}

void feed_file_in_fixed_chunks(StreamAdjudicator& adjudicator, const fs::path& input,
                              std::int64_t chunk_size, bool byte_mode) {
  std::ifstream stream(input, std::ios::binary);
  if (!stream) throw std::runtime_error("cannot open input file: " + input.string());
  const std::size_t wanted = byte_mode ? 1 : static_cast<std::size_t>(chunk_size);
  std::vector<char> buffer(wanted);
  std::int64_t offset = 0;
  std::int64_t index = 0;
  while (stream) {
    stream.read(buffer.data(), static_cast<std::streamsize>(wanted));
    const std::streamsize count = stream.gcount();
    if (count <= 0) break;
    const ChunkInfo chunk{index, offset, offset + count};
    adjudicator.feed(std::string_view(buffer.data(), static_cast<std::size_t>(count)), chunk);
    offset += count;
    ++index;
  }
}

void feed_burst_chunks(StreamAdjudicator& adjudicator, const fs::path& input) {
  std::ifstream stream(input, std::ios::binary);
  if (!stream) throw std::runtime_error("cannot open input file: " + input.string());
  std::mt19937 random(0x4C444631U);
  std::int64_t offset = 0;
  std::int64_t index = 0;
  while (stream) {
    std::size_t wanted = static_cast<std::size_t>(4096 + random() % 131072);
    if (index == 0) wanted = 4096;
    std::vector<char> buffer(wanted);
    stream.read(buffer.data(), static_cast<std::streamsize>(wanted));
    const std::streamsize count = stream.gcount();
    if (count <= 0) break;
    const ChunkInfo chunk{index, offset, offset + count};
    adjudicator.feed(std::string_view(buffer.data(), static_cast<std::size_t>(count)), chunk);
    offset += count;
    ++index;
  }
}

}  // namespace

int main(int argc, char** argv) {
  try {
    const Options options = parse_args(argc, argv);
    fs::create_directories(options.out_dir);

    const auto started = std::chrono::steady_clock::now();
    StreamAdjudicator adjudicator;

    if (options.chunk_mode == "whole") {
      const std::vector<char> data = read_file(options.input);
      const ChunkInfo chunk{0, 0, static_cast<std::int64_t>(data.size())};
      adjudicator.feed(std::string_view(data.data(), data.size()), chunk);
    } else if (options.chunk_mode == "byte") {
      feed_file_in_fixed_chunks(adjudicator, options.input, 1, true);
    } else if (options.chunk_mode == "fixed") {
      if (options.chunk_size <= 0) throw std::runtime_error("--chunk-size must be positive");
      feed_file_in_fixed_chunks(adjudicator, options.input, options.chunk_size, false);
    } else if (options.chunk_mode == "burst") {
      feed_burst_chunks(adjudicator, options.input);
    } else if (options.chunk_mode == "chunk-dir") {
      const std::vector<fs::path> files = list_chunk_files(options.chunks_dir);
      std::int64_t offset = 0;
      for (std::int64_t index = 0; index < static_cast<std::int64_t>(files.size()); ++index) {
        const std::vector<char> data = read_file(files[static_cast<std::size_t>(index)]);
        const ChunkInfo chunk{index, offset, offset + static_cast<std::int64_t>(data.size())};
        adjudicator.feed(std::string_view(data.data(), data.size()), chunk);
        offset += static_cast<std::int64_t>(data.size());
      }
    } else {
      throw std::runtime_error("unsupported chunk mode: " + options.chunk_mode);
    }

    ldf::AdjudicationResult result = adjudicator.finish();
    const auto finished = std::chrono::steady_clock::now();
    const double wall_ms =
        std::chrono::duration<double, std::milli>(finished - started).count();

    const fs::path out_dir(options.out_dir);
    std::vector<std::string> ledger_lines;
    ledger_lines.reserve(result.calls.size());
    for (const ldf::CallRecord& call : result.calls) {
      ledger_lines.push_back(ldf::render_ledger_line(call));
    }
    std::vector<std::string> dispatch_lines;
    dispatch_lines.reserve(result.dispatch.size());
    for (const ldf::DispatchEntry& entry : result.dispatch) {
      dispatch_lines.push_back(ldf::render_dispatch_line(entry));
    }
    std::vector<std::string> rejected_lines;
    rejected_lines.reserve(result.rejected.size());
    for (const ldf::RejectedFragment& fragment : result.rejected) {
      rejected_lines.push_back(ldf::render_rejected_line(fragment));
    }

    const fs::path ledger_path = out_dir / "ledger.jsonl";
    const fs::path dispatch_path = out_dir / "dispatch.jsonl";
    const fs::path rejected_path = out_dir / "rejected-fragments.jsonl";
    write_jsonl(ledger_path, ledger_lines);
    write_jsonl(dispatch_path, dispatch_lines);
    write_jsonl(rejected_path, rejected_lines);

    const std::int64_t ledger_bytes = static_cast<std::int64_t>(fs::file_size(ledger_path));
    const std::int64_t dispatch_bytes = static_cast<std::int64_t>(fs::file_size(dispatch_path));
    const std::int64_t rejected_bytes =
        static_cast<std::int64_t>(fs::file_size(rejected_path));
    const std::int64_t rss_kib = peak_rss_kib();

    const std::string summary = ldf::render_summary_json(
        result, options.label, options.chunk_mode,
        options.input.empty() ? std::string() : fs::path(options.input).string(),
        options.chunks_dir, ledger_bytes, dispatch_bytes, rejected_bytes, rss_kib, wall_ms);
    write_file(out_dir / "summary.json", summary + "\n");

    std::cout << "{\"ok\":true,\"label\":\"" << ldf::json_escape(options.label) << "\","
              << "\"calls\":" << result.calls.size()
              << ",\"dispatch\":" << result.dispatch.size()
              << ",\"rejected\":" << result.rejected.size()
              << ",\"out_dir\":\"" << ldf::json_escape(options.out_dir) << "\"}\n";
    return 0;
  } catch (const std::exception& error) {
    std::cerr << "ldf_cli: " << error.what() << '\n';
    return 1;
  }
}
