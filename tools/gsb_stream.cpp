#include "gsb/kernel.h"

#include <sys/resource.h>

#include <chrono>
#include <algorithm>
#include <cstdlib>
#include <filesystem>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <string>
#include <string_view>
#include <vector>

#include "audit.h"
#include "json.h"

namespace {

struct Options {
  std::string input = "-";
  std::string output = "-";
  std::string audit_dir = ".gsb-audit";
  bool audit = true;
  bool readback = false;
  bool evidence = false;
  bool no_output = false;
  bool pretty = true;
  std::uint64_t chunk_size = 64 * 1024;
  std::vector<std::size_t> chunk_pattern;
};

std::uint64_t peakRssKib() {
  struct rusage usage {};
  if (getrusage(RUSAGE_SELF, &usage) == 0) {
    return static_cast<std::uint64_t>(usage.ru_maxrss);
  }
  return 0;
}

void usage() {
  std::cout
      << "gsb_stream - streaming maintenance-progress kernel\n\n"
      << "Usage: gsb_stream [options] [input-file]\n"
      << "  --input PATH             input file, or - for stdin (default -)\n"
      << "  --output PATH            snapshot JSON path, or - for stdout\n"
      << "  --audit-dir PATH         evidence directory (default .gsb-audit)\n"
      << "  --no-audit               disable evidence persistence\n"
      << "  --chunk-size N           fixed incoming chunk size (default 65536)\n"
      << "  --chunk-pattern A,B,C    cyclic chunk sizes; overrides chunk-size\n"
      << "  --readback DIR           print the final snapshot retained in DIR\n"
      << "  --evidence DIR           print retained cancellation/reject history\n"
      << "  --no-output              process without serializing stdout/output\n"
      << "  --compact                emit compact JSON\n"
      << "  --help                   show this text\n";
}

bool parseSizeList(std::string_view text, std::vector<std::size_t>* out) {
  out->clear();
  std::size_t pos = 0;
  while (pos < text.size()) {
    const std::size_t comma = text.find(',', pos);
    const std::size_t end = comma == std::string_view::npos ? text.size() : comma;
    std::string part(text.substr(pos, end - pos));
    if (part.empty()) {
      return false;
    }
    char* parse_end = nullptr;
    const unsigned long long value = std::strtoull(part.c_str(), &parse_end, 10);
    if (*parse_end != '\0' || value == 0) {
      return false;
    }
    out->push_back(static_cast<std::size_t>(value));
    if (comma == std::string_view::npos) {
      break;
    }
    pos = comma + 1;
  }
  return !out->empty();
}

bool parseOptions(int argc, char** argv, Options* options) {
  for (int i = 1; i < argc; ++i) {
    const std::string arg = argv[i];
    auto next = [&](std::string* value) -> bool {
      if (i + 1 >= argc) {
        return false;
      }
      *value = argv[++i];
      return true;
    };
    if (arg == "--help" || arg == "-h") {
      usage();
      std::exit(0);
    } else if (arg == "--input") {
      if (!next(&options->input)) {
        return false;
      }
    } else if (arg == "--output") {
      if (!next(&options->output)) {
        return false;
      }
    } else if (arg == "--audit-dir") {
      if (!next(&options->audit_dir)) {
        return false;
      }
    } else if (arg == "--no-audit") {
      options->audit = false;
    } else if (arg == "--chunk-size") {
      std::string value;
      if (!next(&value)) {
        return false;
      }
      char* end = nullptr;
      const unsigned long long parsed = std::strtoull(value.c_str(), &end, 10);
      if (*end != '\0' || parsed == 0) {
        return false;
      }
      options->chunk_size = parsed;
    } else if (arg == "--chunk-pattern") {
      std::string value;
      if (!next(&value) ||
          !parseSizeList(value, &options->chunk_pattern)) {
        return false;
      }
    } else if (arg == "--readback") {
      if (!next(&options->audit_dir)) {
        return false;
      }
      options->readback = true;
    } else if (arg == "--evidence") {
      if (!next(&options->audit_dir)) {
        return false;
      }
      options->evidence = true;
    } else if (arg == "--compact") {
      options->pretty = false;
    } else if (arg == "--no-output") {
      options->no_output = true;
    } else if (!arg.empty() && arg.front() == '-') {
      return false;
    } else {
      options->input = arg;
    }
  }
  return true;
}

}  // namespace

int main(int argc, char** argv) {
  Options options;
  if (!parseOptions(argc, argv, &options)) {
    usage();
    return 2;
  }

  try {
    if (options.evidence) {
      namespace fs = std::filesystem;
      const fs::path directory(options.audit_dir);
      std::vector<std::pair<unsigned long long, fs::path>> events;
      std::error_code ec;
      for (const auto& entry : fs::directory_iterator(directory, ec)) {
        if (!entry.is_regular_file()) {
          continue;
        }
        const std::string name = entry.path().filename().string();
        if (name.rfind("events-", 0) != 0) {
          continue;
        }
        const std::size_t dot = name.find('.');
        if (dot == std::string::npos || dot <= 7) {
          continue;
        }
        const std::string number = name.substr(7, dot - 7);
        char* end = nullptr;
        const unsigned long long index =
            std::strtoull(number.c_str(), &end, 10);
        if (*end == '\0') {
          events.emplace_back(index, entry.path());
        }
      }
      std::sort(events.begin(), events.end());
      auto emit = [](const fs::path& path) {
        std::ifstream input(path, std::ios::binary);
        std::cout << input.rdbuf();
      };
      for (const auto& [index, path] : events) {
        (void)index;
        emit(path);
      }
      return 0;
    }
    if (options.readback) {
      const std::string snapshot =
          gsb::detail::AuditLog::readFinalSnapshot(options.audit_dir);
      std::cout << snapshot;
      if (snapshot.empty() || snapshot.back() != '\n') {
        std::cout << '\n';
      }
      return 0;
    }

    gsb::KernelOptions kernel_options;
    kernel_options.audit.enabled = options.audit;
    kernel_options.audit.directory = options.audit_dir;
    gsb::Kernel kernel(kernel_options);

    std::ifstream file;
    std::istream* input = &std::cin;
    if (options.input != "-") {
      file.open(options.input, std::ios::binary);
      if (!file) {
        std::cerr << "cannot open input: " << options.input << '\n';
        return 2;
      }
      input = &file;
    }

    std::size_t max_chunk = options.chunk_size;
    for (std::size_t value : options.chunk_pattern) {
      max_chunk = std::max(max_chunk, value);
    }
    std::vector<char> buffer(max_chunk);
    std::uint64_t total = 0;
    std::size_t pattern_index = 0;
    const auto begin = std::chrono::steady_clock::now();
    for (;;) {
      std::size_t requested = options.chunk_size;
      if (!options.chunk_pattern.empty()) {
        requested =
            options.chunk_pattern[pattern_index % options.chunk_pattern.size()];
        ++pattern_index;
      }
      input->read(buffer.data(), static_cast<std::streamsize>(requested));
      const std::streamsize got = input->gcount();
      if (got <= 0) {
        break;
      }
      kernel.feed(buffer.data(), static_cast<std::size_t>(got));
      total += static_cast<std::uint64_t>(got);
    }
    kernel.finish();
    const auto end = std::chrono::steady_clock::now();

    const double seconds =
        std::chrono::duration<double>(end - begin).count();
    const std::uint64_t rss = peakRssKib();

    if (options.no_output) {
      std::cout << "processed_bytes=" << total
                << " elapsed_ms=" << seconds * 1000.0
                << " throughput_mib_s="
                << (seconds > 0.0
                        ? static_cast<double>(total) / (1024.0 * 1024.0) /
                              seconds
                        : 0.0)
                << " peak_rss_kib=" << rss << '\n';
      return 0;
    }

    std::string perf;
    perf.append("\"performance\":{\"elapsed_ms\":");
    perf.append(std::to_string(seconds * 1000.0));
    perf.append(",\"throughput_mib_s\":");
    perf.append(gsb::detail::jsonNumber(
        seconds > 0.0 ? static_cast<double>(total) / (1024.0 * 1024.0) / seconds
                      : 0.0));
    perf.append(",\"peak_rss_kib\":");
    perf.append(std::to_string(rss));
    perf.append("}");

    if (options.output == "-") {
      kernel.writeSnapshotJson(std::cout, options.pretty, perf);
      std::cout.flush();
    } else {
      std::ofstream out(options.output, std::ios::binary | std::ios::trunc);
      if (!out) {
        std::cerr << "cannot open output: " << options.output << '\n';
        return 2;
      }
      kernel.writeSnapshotJson(out, options.pretty, perf);
    }
    return 0;
  } catch (const std::exception& error) {
    std::cerr << "gsb_stream: " << error.what() << '\n';
    return 1;
  }
}
