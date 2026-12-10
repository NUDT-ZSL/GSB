#pragma once

#include <cstdint>
#include <string>

namespace aerowx {

struct GenerateOptions {
    std::string data_path;
    std::string reference_path;
    std::uint64_t count = 4800;
    bool dense = false;
    bool corrupt = false;
    std::uint32_t seed = 0xA37E2026U;
};

struct GenerateResult {
    bool ok = false;
    std::uint64_t records = 0;
    std::uint64_t bytes = 0;
    std::uint64_t accepted = 0;
    std::uint64_t duplicates = 0;
    std::uint64_t rejected = 0;
    std::string error;
};

GenerateResult generate_corpus(const GenerateOptions& options);

} // namespace aerowx
