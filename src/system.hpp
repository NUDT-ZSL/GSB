#ifndef GS_SYSTEM_HPP
#define GS_SYSTEM_HPP

#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

namespace gsk {

struct MemorySnapshot {
    std::uint64_t rss_kib = 0;
    std::uint64_t peak_kib = 0;
    bool peak_was_reset = false;
};

MemorySnapshot read_memory_snapshot();
bool reset_peak_rss();

double monotonic_ms();
double percentile(std::vector<double> values, double fraction);
std::string local_timestamp_iso();

} // namespace gsk

#endif
