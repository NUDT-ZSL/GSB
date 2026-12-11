#pragma once

#include <cstdint>
#include <string>
#include <vector>

namespace gsb {

struct GenerateOptions {
    std::string output_dir = ".";
    std::string prefix = "samples";
    std::uint64_t samples = 1000;
    std::uint32_t points_per_sample = 64;
    std::uint8_t point_width = 1;
    std::uint32_t label_count = 16;
    std::uint32_t shards = 1;
    std::uint64_t seed = 0x9e3779b97f4a7c15ULL;
    bool write_manifest = true;
    bool write_expected = true;
    std::uint64_t duplicate_every = 997;
    std::uint64_t invalid_label_every = 20011;
    std::uint64_t empty_every = 10007;
};

struct GenerateFile {
    std::string path;
    std::uint64_t samples = 0;
    std::uint64_t bytes = 0;
};

struct GenerateResult {
    bool ok = false;
    std::string error;
    std::vector<GenerateFile> files;
    std::string manifest_path;
    std::string expected_path;
    std::uint64_t accepted = 0;
    std::uint64_t rejected = 0;
    std::uint64_t padding_points_ignored = 0;
    std::vector<std::uint64_t> frequency;
    std::uint64_t label_out_of_range = 0;
    std::uint64_t empty_points = 0;
};

GenerateResult generate_samples(const GenerateOptions& options);

}  // namespace gsb
