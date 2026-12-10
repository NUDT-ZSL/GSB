#pragma once

#include "aerowx/gateway.hpp"
#include "aerowx/metrics.hpp"

#include <cstdint>
#include <string>
#include <string_view>

namespace aerowx {

enum class ChunkProfile : std::uint8_t {
    Byte,
    Escape,
    Utf8,
    Burst,
    Junction
};

std::string_view profile_name(ChunkProfile profile);
bool parse_profile(std::string_view name, ChunkProfile& out);

struct ProfileResult {
    ChunkProfile profile = ChunkProfile::Burst;
    bool ok = false;
    std::uint64_t file_bytes = 0;
    std::uint64_t chunks = 0;
    double elapsed_seconds = 0.0;
    double throughput_mib_s = 0.0;
    std::uint64_t p99_ns = 0;
    std::uint64_t max_chunk_ns = 0;
    double peak_rss_mib = 0.0;
    double ns_per_tick = 1.0;
    RunStats stats;
    std::string error;
};

ProfileResult run_profile(const std::string& input_path, ChunkProfile profile,
                          const std::string& reference_path,
                          GatewayOptions gateway_options, RecordSink* sink);

} // namespace aerowx
