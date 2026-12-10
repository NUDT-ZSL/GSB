#pragma once

#include "dfk/json.hpp"

#include <cstdint>
#include <string>
#include <vector>

namespace dfk {

struct ManifestEntry {
    std::string id;
    std::string mask_path;
    std::string reference_path;
    int32_t width = 0;
    int32_t height = 0;
    int64_t clearance_squared = 4;
};

struct Manifest {
    std::string path;
    std::string batch_id;
    int64_t default_clearance_squared = 4;
    std::vector<ManifestEntry> entries;
};

std::string resolve_relative(const std::string& base_file, const std::string& relative);
Manifest load_manifest(const std::string& path);

}  // namespace dfk
