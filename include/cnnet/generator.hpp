#pragma once

#include <cstdint>
#include <string>

namespace cnnet {

struct GeneratorOptions {
  std::string output_path;
  std::string manifest_path;
  std::uint64_t seed = 20261211;
  int scale = 1;
  std::uint64_t minimum_bytes = 16ULL * 1024ULL * 1024ULL;
  std::uint64_t minimum_documents = 800;
  std::uint64_t minimum_elements = 0;
  bool include_faults = true;
};

struct GeneratorResult {
  std::uint64_t bytes = 0;
  std::uint64_t documents = 0;
  std::uint64_t elements = 0;
  std::uint64_t points = 0;
  std::uint64_t edges = 0;
  std::uint64_t faults = 0;
};

GeneratorResult generate_corpus(const GeneratorOptions& options);

}  // namespace cnnet
