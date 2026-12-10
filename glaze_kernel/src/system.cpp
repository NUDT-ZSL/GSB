#include "glaze/kernel.hpp"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <fstream>
#include <sstream>
#include <string>

namespace glaze {

double monotonic_milliseconds() {
    const auto now = std::chrono::steady_clock::now().time_since_epoch();
    return std::chrono::duration<double, std::milli>(now).count();
}

double percentile_nearest_rank(std::vector<double> values, double fraction) {
    if (values.empty()) {
        return 0.0;
    }
    std::sort(values.begin(), values.end());
    fraction = std::max(0.0, std::min(1.0, fraction));
    const std::size_t rank =
        static_cast<std::size_t>(std::ceil(fraction * static_cast<double>(values.size())));
    const std::size_t index = rank == 0 ? 0 : rank - 1;
    return values[std::min(index, values.size() - 1)];
}

u64 current_peak_rss_kib() {
    std::ifstream input("/proc/self/status");
    std::string line;
    while (std::getline(input, line)) {
        if (line.rfind("VmHWM:", 0) != 0) {
            continue;
        }
        std::istringstream parser(line.substr(6));
        u64 value = 0;
        parser >> value;
        return value;
    }
    return 0;
}

u64 current_rss_kib() {
    std::ifstream input("/proc/self/status");
    std::string line;
    while (std::getline(input, line)) {
        if (line.rfind("VmRSS:", 0) != 0) {
            continue;
        }
        std::istringstream parser(line.substr(6));
        u64 value = 0;
        parser >> value;
        return value;
    }
    return 0;
}

}  // namespace glaze
