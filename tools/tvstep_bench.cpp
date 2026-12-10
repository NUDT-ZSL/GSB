#include "tvstep/parser.hpp"

#include <algorithm>
#include <chrono>
#include <cstdint>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <numeric>
#include <string>
#include <vector>

namespace {

using Clock = std::chrono::steady_clock;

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

}  // namespace

int main(int argc, char** argv) {
  std::string input;
  std::uint64_t chunk_size = 64U << 10U;
  int rounds = 5;
  int warmup = 1;
  for (int i = 1; i < argc; ++i) {
    const std::string arg = argv[i];
    if (arg == "--input" && i + 1 < argc) {
      input = argv[++i];
    } else if (arg == "--chunk-size" && i + 1 < argc) {
      chunk_size = static_cast<std::uint64_t>(std::stoull(argv[++i]));
    } else if (arg == "--rounds" && i + 1 < argc) {
      rounds = std::stoi(argv[++i]);
    } else if (arg == "--warmup" && i + 1 < argc) {
      warmup = std::stoi(argv[++i]);
    }
  }
  if (input.empty()) {
    std::cerr << "usage: tvstep_bench --input FILE [--chunk-size N] "
                 "[--rounds N] [--warmup N]\n";
    return 2;
  }

  std::vector<double> seconds;
  for (int round = 0; round < warmup + rounds; ++round) {
    std::ifstream stream(input, std::ios::binary);
    if (!stream) {
      std::cerr << "cannot open input\n";
      return 2;
    }
    tvstep::StreamParser parser;
    std::vector<std::uint8_t> buffer(static_cast<std::size_t>(chunk_size));
    const auto begin = Clock::now();
    while (stream) {
      stream.read(reinterpret_cast<char*>(buffer.data()),
                  static_cast<std::streamsize>(buffer.size()));
      const std::streamsize read = stream.gcount();
      if (read > 0) {
        parser.feed(buffer.data(), static_cast<std::size_t>(read));
      }
    }
    parser.finish();
    const auto elapsed = Clock::now() - begin;
    if (round >= warmup) {
      seconds.push_back(
          std::chrono::duration<double>(elapsed).count());
    }
  }
  std::sort(seconds.begin(), seconds.end());
  const double median = seconds.empty() ? 0.0 : seconds[seconds.size() / 2];
  std::cout << std::fixed << std::setprecision(9)
            << "{\"rounds\":" << seconds.size()
            << ",\"median_seconds\":" << median
            << ",\"min_seconds\":"
            << (seconds.empty() ? 0.0 : seconds.front())
            << ",\"max_seconds\":"
            << (seconds.empty() ? 0.0 : seconds.back())
            << ",\"peak_rss_kib\":" << peak_rss_kib() << "}\n";
  return 0;
}
