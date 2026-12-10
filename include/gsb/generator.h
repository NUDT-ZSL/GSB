#pragma once

#include <cstdint>
#include <string>
#include <vector>

namespace gsb {

struct GeneratorOptions {
  std::string output_path;
  std::string audit_path;
  std::uint64_t seed = 20261211;
  int scale = 1;
  std::uint64_t minimum_bytes = 8ull * 1024ull * 1024ull;
  std::uint64_t minimum_documents = 1500;
  std::uint64_t minimum_elements = 60000;
  bool include_syntax_faults = false;
};

struct GeneratorResult {
  std::uint64_t bytes = 0;
  std::uint64_t documents = 0;
  std::uint64_t elements = 0;
  std::uint64_t inject_faults = 0;
};

GeneratorResult generate_corpus(const GeneratorOptions& options);

}  // namespace gsb
