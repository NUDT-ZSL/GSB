#include "system.hpp"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <ctime>
#include <fstream>
#include <iomanip>
#include <sstream>
#include <string>

#include <fcntl.h>
#include <unistd.h>

namespace gsk {
namespace {

std::uint64_t read_status_kib(const char* key) {
    std::ifstream input("/proc/self/status");
    std::string line;
    while (std::getline(input, line)) {
        if (line.rfind(key, 0) != 0) {
            continue;
        }
        std::istringstream parser(line.substr(std::string(key).size()));
        std::uint64_t value = 0;
        parser >> value;
        return value;
    }
    return 0;
}

} // namespace

MemorySnapshot read_memory_snapshot() {
    MemorySnapshot snapshot;
    snapshot.rss_kib = read_status_kib("VmRSS:");
    snapshot.peak_kib = read_status_kib("VmHWM:");
    return snapshot;
}

bool reset_peak_rss() {
    const int fd = ::open("/proc/self/clear_refs", O_WRONLY);
    if (fd < 0) {
        return false;
    }
    const char command[] = "5\n";
    const ssize_t written = ::write(fd, command, sizeof(command) - 1);
    ::close(fd);
    return written == static_cast<ssize_t>(sizeof(command) - 1);
}

double monotonic_ms() {
    const auto now = std::chrono::steady_clock::now().time_since_epoch();
    return std::chrono::duration<double, std::milli>(now).count();
}

double percentile(std::vector<double> values, double fraction) {
    if (values.empty()) {
        return 0.0;
    }
    std::sort(values.begin(), values.end());
    fraction = std::max(0.0, std::min(1.0, fraction));
    const std::size_t rank =
        static_cast<std::size_t>(std::ceil(fraction * values.size()));
    const std::size_t index = rank == 0 ? 0 : rank - 1;
    return values[std::min(index, values.size() - 1)];
}

std::string local_timestamp_iso() {
    const std::time_t now = std::time(nullptr);
    std::tm local{};
    localtime_r(&now, &local);
    std::ostringstream out;
    out << std::put_time(&local, "%Y-%m-%dT%H:%M:%S%z");
    return out.str();
}

} // namespace gsk
