#include "aerowx/runner.hpp"

#include "aerowx/reference.hpp"

#include <algorithm>
#include <cerrno>
#include <chrono>
#include <cstring>
#include <fcntl.h>
#include <string_view>
#include <sys/stat.h>
#include <unistd.h>
#include <vector>

namespace aerowx {

std::string_view profile_name(ChunkProfile profile) {
    switch (profile) {
    case ChunkProfile::Byte:
        return "byte";
    case ChunkProfile::Escape:
        return "escape";
    case ChunkProfile::Utf8:
        return "utf8";
    case ChunkProfile::Burst:
        return "burst";
    case ChunkProfile::Junction:
        return "junction";
    }
    return "unknown";
}

bool parse_profile(std::string_view name, ChunkProfile& out) {
    if (name == "byte") {
        out = ChunkProfile::Byte;
        return true;
    }
    if (name == "escape") {
        out = ChunkProfile::Escape;
        return true;
    }
    if (name == "utf8") {
        out = ChunkProfile::Utf8;
        return true;
    }
    if (name == "burst") {
        out = ChunkProfile::Burst;
        return true;
    }
    if (name == "junction") {
        out = ChunkProfile::Junction;
        return true;
    }
    return false;
}

namespace {

constexpr std::size_t kMaxChunk = 512U * 1024U;

bool utf8_lead(std::uint8_t value) {
    return value >= 0xC2U && value <= 0xF4U;
}

} // namespace

ProfileResult run_profile(const std::string& input_path, ChunkProfile profile,
                          const std::string& reference_path,
                          GatewayOptions gateway_options, RecordSink* sink) {
    ProfileResult result;
    result.profile = profile;

    std::vector<std::uint64_t> boundaries;
    if (profile == ChunkProfile::Junction) {
        std::string boundary_error;
        if (!read_reference_boundaries(reference_path, boundaries,
                                       &boundary_error)) {
            result.error = "junction profile needs a readable reference: " +
                           boundary_error;
            return result;
        }
    }

    const int fd = open(input_path.c_str(), O_RDONLY);
    if (fd < 0) {
        result.error = "unable to open input: " + std::string(std::strerror(errno));
        return result;
    }
    struct stat info {};
    if (fstat(fd, &info) != 0 || info.st_size < 0) {
        result.error = "unable to stat input";
        close(fd);
        return result;
    }
    result.file_bytes = static_cast<std::uint64_t>(info.st_size);

    TscClock clock;
    result.ns_per_tick = clock.nanoseconds_per_tick();
    DurationHistogram histogram;
    Gateway gateway(gateway_options, sink);

    std::uint64_t read_offset = 0U;
    std::size_t next_boundary = 0U;
    std::uint8_t last_input_byte = 0U;
    bool saw_input_byte = false;
    const std::size_t read_window_size = kMaxChunk;
    std::vector<std::uint8_t> window(read_window_size);

    const auto wall_start = std::chrono::steady_clock::now();
    bool continue_reading = true;
    while (continue_reading) {
        ssize_t got = pread(fd, window.data(), window.size(),
                            static_cast<off_t>(read_offset));
        if (got < 0) {
            result.error = "read failure: " + std::string(std::strerror(errno));
            close(fd);
            return result;
        }
        if (got == 0) {
            break;
        }
        const std::size_t count = static_cast<std::size_t>(got);
        last_input_byte = window[count - 1U];
        saw_input_byte = true;

        if (profile == ChunkProfile::Byte) {
            const std::uint64_t start_tick = clock.ticks();
            gateway.receive_byte_run_in_order(window.data(), count);
            const std::uint64_t end_tick = clock.ticks();
            const std::uint64_t duration = clock.ns_between(start_tick, end_tick);
            histogram.add_repeated(
                std::max<std::uint64_t>(1U, duration / count), count);
            result.chunks += count;
        } else if (profile == ChunkProfile::Escape ||
                   profile == ChunkProfile::Utf8) {
            std::uint64_t logical_chunks = 0U;
            for (std::size_t i = 0; i < count; ++i) {
                if ((profile == ChunkProfile::Escape && window[i] == '\\') ||
                    (profile == ChunkProfile::Utf8 && utf8_lead(window[i]))) {
                    ++logical_chunks;
                }
            }
            const std::uint64_t start_tick = clock.ticks();
            gateway.receive_in_order(window.data(), count);
            const std::uint64_t end_tick = clock.ticks();
            const std::uint64_t duration = clock.ns_between(start_tick, end_tick);
            if (logical_chunks != 0U) {
                histogram.add_repeated(
                    std::max<std::uint64_t>(1U, duration / logical_chunks),
                    logical_chunks);
            }
            result.chunks += logical_chunks;
        } else if (profile == ChunkProfile::Burst) {
            const std::uint64_t start_tick = clock.ticks();
            gateway.receive_in_order(window.data(), count);
            const std::uint64_t end_tick = clock.ticks();
            histogram.add(clock.ns_between(start_tick, end_tick));
            ++result.chunks;
        } else if (profile == ChunkProfile::Junction) {
            const std::uint64_t window_start = read_offset;
            const std::uint64_t window_end = window_start + count;
            std::size_t local = 0U;
            std::uint64_t cursor = window_start;
            std::uint64_t window_duration = 0U;
            std::uint64_t window_chunks = 0U;
            while (local < count) {
                while (next_boundary < boundaries.size() &&
                       boundaries[next_boundary] <= cursor) {
                    ++next_boundary;
                }
                std::uint64_t cut = window_end;
                bool ends_at_boundary = false;
                if (next_boundary < boundaries.size() &&
                    boundaries[next_boundary] <= window_end) {
                    cut = boundaries[next_boundary];
                    ends_at_boundary = true;
                }
                const std::size_t segment =
                    static_cast<std::size_t>(cut - cursor);
                if (segment == 0U) {
                    if (ends_at_boundary) {
                        if (cut != 0U && cursor == cut) {
                            ++window_chunks;
                        }
                        ++next_boundary;
                        continue;
                    }
                    break;
                }
                const std::uint64_t start_tick = clock.ticks();
                gateway.receive_in_order(window.data() + local, segment);
                const std::uint64_t end_tick = clock.ticks();
                window_duration += clock.ns_between(start_tick, end_tick);
                local += segment;
                cursor = cut;
                if (ends_at_boundary) {
                    if (cut != 0U) {
                        ++window_chunks;
                    }
                    ++next_boundary;
                }
            }
            result.chunks += window_chunks;
            if (window_chunks != 0U && window_duration != 0U) {
                histogram.add_repeated(
                    std::max<std::uint64_t>(1U,
                                            window_duration / window_chunks),
                    window_chunks);
            }
        }
        read_offset += count;
    }
    close(fd);

    if (saw_input_byte &&
        (profile == ChunkProfile::Escape || profile == ChunkProfile::Utf8)) {
        const bool ends_at_boundary =
            (profile == ChunkProfile::Escape && last_input_byte == '\\') ||
            (profile == ChunkProfile::Utf8 && utf8_lead(last_input_byte));
        if (!ends_at_boundary) {
            ++result.chunks;
        }
    }
    if (profile == ChunkProfile::Junction && saw_input_byte) {
        const std::uint64_t consumed =
            static_cast<std::uint64_t>(result.file_bytes);
        if (boundaries.empty() || boundaries.back() < consumed) {
            ++result.chunks;
        }
    }
    if (profile == ChunkProfile::Junction &&
        next_boundary < boundaries.size()) {
        result.error = "reference boundary exceeds input length";
        return result;
    }

    gateway.finish();
    const auto wall_end = std::chrono::steady_clock::now();
    result.elapsed_seconds =
        std::chrono::duration<double>(wall_end - wall_start).count();
    result.stats = gateway.stats();
    result.p99_ns = histogram.quantile_ns(0.99);
    result.max_chunk_ns = histogram.max_ns();
    result.peak_rss_mib = process_peak_rss_mib();
    result.ok = !gateway.failed();
    if (!result.ok) {
        result.error = gateway.failure_reason();
    }
    if (result.elapsed_seconds > 0.0) {
        result.throughput_mib_s =
            static_cast<double>(result.file_bytes) /
            (1024.0 * 1024.0) / result.elapsed_seconds;
    }
    if (result.stats.stream_bytes != result.file_bytes) {
        result.ok = false;
        if (result.error.empty()) {
            result.error = "not all input bytes reached the parser";
        }
    }
    return result;
}

} // namespace aerowx
