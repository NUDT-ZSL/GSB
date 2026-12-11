#pragma once

#include <cstdint>
#include <string>

namespace brm {

struct GenerateOptions {
    std::string profile = "base";
    std::string output_path;
    std::string manifest_path;
    std::uint64_t seed = 20261211ULL;
    int record_count = 0;
};

int generateCorpus(const GenerateOptions& options);

} // namespace brm
