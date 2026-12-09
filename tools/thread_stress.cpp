#include "facility_kernel/facility_kernel.h"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <pthread.h>
#include <sstream>
#include <string>
#include <vector>

namespace {

uint64_t now_ns() {
  timespec ts{};
  clock_gettime(CLOCK_MONOTONIC, &ts);
  return static_cast<uint64_t>(ts.tv_sec) * 1000000000ULL +
         static_cast<uint64_t>(ts.tv_nsec);
}

std::string read_file(const std::string &path) {
  std::ifstream input(path, std::ios::binary);
  if (!input) throw std::runtime_error("cannot read " + path);
  std::ostringstream buffer;
  buffer << input.rdbuf();
  return buffer.str();
}

void write_file(const std::string &path, const std::string &contents) {
  std::filesystem::path file_path(path);
  if (file_path.has_parent_path()) {
    std::filesystem::create_directories(file_path.parent_path());
  }
  std::ofstream output(path, std::ios::binary | std::ios::trunc);
  if (!output) throw std::runtime_error("cannot write " + path);
  output.write(contents.data(), static_cast<std::streamsize>(contents.size()));
}

uint64_t fnv1a_64(const char *data, size_t length) {
  uint64_t hash = 0xcbf29ce484222325ULL;
  for (size_t i = 0; i < length; ++i) {
    hash ^= static_cast<unsigned char>(data[i]);
    hash *= 0x100000001b3ULL;
  }
  return hash;
}

uint64_t percentile_sorted(const std::vector<uint64_t> &samples,
                           double percentile) {
  if (samples.empty()) return 0;
  const size_t rank = static_cast<size_t>(
      std::ceil(percentile * static_cast<double>(samples.size())));
  const size_t index = std::max<size_t>(1, rank) - 1;
  return samples[std::min(index, samples.size() - 1)];
}

struct ThreadArgument {
  const char *data = nullptr;
  size_t length = 0;
  uint32_t calls = 0;
  std::vector<uint64_t> latencies;
  uint64_t output_hash = 0;
  int error = 0;
};

void *worker_main(void *raw_argument) {
  ThreadArgument *argument = static_cast<ThreadArgument *>(raw_argument);
  argument->latencies.reserve(argument->calls);

  fk_options options;
  fk_options_init(&options);
  uint64_t combined_hash = 0;

  for (uint32_t call = 0; call < argument->calls; ++call) {
    fk_result *result = nullptr;
    const uint64_t start = now_ns();
    const fk_status status = fk_process_snapshot(
        argument->data, argument->length, &options, &result);
    const uint64_t stop = now_ns();
    argument->latencies.push_back(stop - start);

    if (status != FK_OK || result == nullptr || result->json == nullptr) {
      argument->error = static_cast<int>(status);
      if (result != nullptr) fk_result_free(result);
      return nullptr;
    }
    combined_hash ^= fnv1a_64(result->json, std::strlen(result->json));
    fk_result_free(result);
  }
  argument->output_hash = combined_hash;
  return nullptr;
}

std::string json_quote(const std::string &value) {
  std::string result = "\"";
  for (char byte : value) {
    if (byte == '"') result += "\\\"";
    else if (byte == '\\') result += "\\\\";
    else result.push_back(byte);
  }
  result += "\"";
  return result;
}

int run(int argc, char **argv) {
  std::string payload_path = "generated/crosstalk/a.bin";
  std::string out_path = "reports/thread_stress.json";
  uint32_t total_calls = 50000;
  uint32_t thread_count = 4;

  for (int i = 1; i < argc; ++i) {
    const std::string argument = argv[i];
    if (argument == "--payload" && i + 1 < argc) payload_path = argv[++i];
    else if (argument == "--out" && i + 1 < argc) out_path = argv[++i];
    else if (argument == "--calls" && i + 1 < argc)
      total_calls = static_cast<uint32_t>(std::stoul(argv[++i]));
    else if (argument == "--threads" && i + 1 < argc)
      thread_count = static_cast<uint32_t>(std::stoul(argv[++i]));
    else if (argument == "--help" || argument == "-h") {
      std::cout << "Usage: fk-thread-stress [--payload FILE] "
                   "[--calls 50000] [--threads 4] [--out FILE]\n";
      return 0;
    } else {
      std::cerr << "Unknown argument: " << argument << "\n";
      return 2;
    }
  }

  if (thread_count == 0) thread_count = 1;
  const std::string payload = read_file(payload_path);
  const uint32_t base_calls = total_calls / thread_count;
  const uint32_t remainder = total_calls % thread_count;

  std::vector<ThreadArgument> arguments(thread_count);
  std::vector<pthread_t> threads(thread_count);
  for (uint32_t thread = 0; thread < thread_count; ++thread) {
    arguments[thread].data = payload.data();
    arguments[thread].length = payload.size();
    arguments[thread].calls = base_calls + (thread < remainder ? 1u : 0u);
    const int created = pthread_create(&threads[thread], nullptr,
                                       worker_main, &arguments[thread]);
    if (created != 0) throw std::runtime_error("pthread_create failed");
  }
  for (uint32_t thread = 0; thread < thread_count; ++thread) {
    pthread_join(threads[thread], nullptr);
  }

  std::vector<uint64_t> all_latencies;
  all_latencies.reserve(total_calls);
  bool all_hashes_equal = true;
  uint64_t reference_hash = arguments[0].output_hash;
  uint32_t successful_calls = 0;
  int worker_error = 0;
  std::string per_thread_json;
  for (uint32_t thread = 0; thread < thread_count; ++thread) {
    if (arguments[thread].error != 0) worker_error = arguments[thread].error;
    successful_calls += arguments[thread].latencies.size();
    all_latencies.insert(all_latencies.end(),
                         arguments[thread].latencies.begin(),
                         arguments[thread].latencies.end());
    if (arguments[thread].output_hash != reference_hash) {
      all_hashes_equal = false;
    }
    std::vector<uint64_t> sorted = arguments[thread].latencies;
    std::sort(sorted.begin(), sorted.end());
    if (thread) per_thread_json += ",\n";
    per_thread_json += "    {\"thread\": " + std::to_string(thread) +
        ", \"calls\": " + std::to_string(sorted.size()) +
        ", \"p95_ns\": " + std::to_string(percentile_sorted(sorted, 0.95)) +
        ", \"max_ns\": " + std::to_string(sorted.empty() ? 0 : sorted.back()) +
        ", \"output_hash\": \"" + std::to_string(arguments[thread].output_hash) + "\"}";
  }
  std::sort(all_latencies.begin(), all_latencies.end());

  std::string json = "{\n";
  json += "  \"schema\": \"fk-thread-stress/1\",\n";
  json += "  \"driver\": \"pthread\",\n";
  json += "  \"kernel_version\": " + json_quote(fk_version()) + ",\n";
  json += "  \"payload\": " + json_quote(payload_path) + ",\n";
  json += "  \"payload_bytes\": " + std::to_string(payload.size()) + ",\n";
  json += "  \"threads\": " + std::to_string(thread_count) + ",\n";
  json += "  \"requested_calls\": " + std::to_string(total_calls) + ",\n";
  json += "  \"successful_calls\": " + std::to_string(successful_calls) + ",\n";
  json += "  \"worker_error\": " + std::to_string(worker_error) + ",\n";
  json += "  \"all_output_hashes_equal\": " +
          std::string(all_hashes_equal ? "true" : "false") + ",\n";
  json += "  \"latency_ns\": {\n";
  json += "    \"min\": " + std::to_string(all_latencies.empty() ? 0 : all_latencies.front()) + ",\n";
  json += "    \"p50\": " + std::to_string(percentile_sorted(all_latencies, 0.50)) + ",\n";
  json += "    \"p95\": " + std::to_string(percentile_sorted(all_latencies, 0.95)) + ",\n";
  json += "    \"p99\": " + std::to_string(percentile_sorted(all_latencies, 0.99)) + ",\n";
  json += "    \"max\": " + std::to_string(all_latencies.empty() ? 0 : all_latencies.back()) + "\n";
  json += "  },\n";
  json += "  \"per_thread\": [\n" + per_thread_json + "\n  ],\n";
  json += "  \"pass\": " + std::string(worker_error == 0 &&
          successful_calls >= 50000 && all_hashes_equal &&
          percentile_sorted(all_latencies, 0.95) <= 2000000 &&
          (all_latencies.empty() ? 0 : all_latencies.back()) <= 20000000
          ? "true" : "false") + "\n";
  json += "}\n";
  write_file(out_path, json);
  std::cout << "thread stress calls=" << successful_calls
            << " p95_ns=" << percentile_sorted(all_latencies, 0.95)
            << " max_ns=" << (all_latencies.empty() ? 0 : all_latencies.back())
            << " pass=" << (json.find("\"pass\": true") != std::string::npos)
            << " -> " << out_path << "\n";
  return worker_error == 0 ? 0 : 1;
}

} // namespace

int main(int argc, char **argv) {
  try {
    return run(argc, argv);
  } catch (const std::exception &error) {
    std::cerr << "fk-thread-stress failed: " << error.what() << "\n";
    return 1;
  }
}
