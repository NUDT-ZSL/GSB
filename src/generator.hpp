#pragma once

#include <cstdint>
#include <filesystem>
#include <string>

namespace gsb::network {

struct GenerateOptions {
    std::filesystem::path output_directory;
    std::string profile = "base";
    std::uint64_t seed = 20261211;
};

struct GenerateSummary {
    std::uint64_t points = 0;
    std::uint64_t edges = 0;
    std::uint64_t bands = 0;
    std::uint64_t dense_row_neighbors = 0;
    std::uint64_t long_chain_vertices = 0;
    std::uint64_t duplicate_records = 0;
    std::uint64_t voided_records = 0;
    std::uint64_t self_loop_records = 0;
    std::uint64_t isolated_points = 0;
};

GenerateSummary generate_corpus(const GenerateOptions& options);

}  // namespace gsb::network
