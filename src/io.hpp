#pragma once

#include "gsb/network.hpp"

#include <cstddef>
#include <filesystem>
#include <string>

namespace gsb::network::io {

void load_points_file(const std::filesystem::path& path,
                      NetworkKernel& kernel,
                      std::size_t batch_size);

void load_edges_file(const std::filesystem::path& path,
                     NetworkKernel& kernel,
                     std::size_t batch_size);

void write_result(const Result& result,
                  const std::filesystem::path& output_directory,
                  bool write_csr_entries);

void write_summary_json(const Result& result,
                        const std::filesystem::path& path,
                        double extra_compute_ms = -1.0);

}  // namespace gsb::network::io
