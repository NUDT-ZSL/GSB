#include "aerowx/metrics.hpp"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <fstream>
#include <string>
#include <sys/resource.h>
#include <thread>

namespace aerowx {
namespace {

std::uint64_t read_tsc() {
#if defined(__x86_64__) || defined(__i386__)
    unsigned lo = 0U;
    unsigned hi = 0U;
    unsigned aux = 0U;
    asm volatile("rdtscp" : "=a"(lo), "=d"(hi), "=c"(aux) : : );
    return (static_cast<std::uint64_t>(hi) << 32U) |
           static_cast<std::uint64_t>(lo);
#else
    return static_cast<std::uint64_t>(
        std::chrono::steady_clock::now().time_since_epoch().count());
#endif
}

}

DurationHistogram::DurationHistogram() : fine_(kFineBuckets, 0U) {}

void DurationHistogram::add(std::uint64_t duration_ns) {
    ++count_;
    if (duration_ns > max_ns_) {
        max_ns_ = duration_ns;
    }
    if (duration_ns < kFineLimitNs) {
        const std::size_t bucket =
            static_cast<std::size_t>(duration_ns / kBucketNs);
        ++fine_[bucket];
        return;
    }

    const std::uint64_t excess = duration_ns - kFineLimitNs;
    std::uint64_t log = 0U;
    std::uint64_t shifted = excess;
    while (shifted > 1U) {
        shifted >>= 1U;
        ++log;
    }
    const std::uint64_t resolution = 1ULL << (log > 0U ? log - 1U : 0U);
    const std::uint64_t index =
        std::min<std::uint64_t>(log, kCoarseBuckets - 1U);
    static_cast<void>(resolution);
    ++coarse_[static_cast<std::size_t>(index)];
}

void DurationHistogram::add_repeated(std::uint64_t per_item_ns,
                                    std::uint64_t item_count) {
    if (item_count == 0U) {
        return;
    }
    const std::uint64_t rounded = per_item_ns == 0U ? 1U : per_item_ns;
    if (rounded > max_ns_) {
        max_ns_ = rounded;
    }
    if (rounded < kFineLimitNs) {
        const std::size_t bucket =
            static_cast<std::size_t>(rounded / kBucketNs);
        fine_[bucket] += item_count;
    } else {
        const std::uint64_t excess = rounded - kFineLimitNs;
        std::uint64_t log = 0U;
        std::uint64_t shifted = excess;
        while (shifted > 1U) {
            shifted >>= 1U;
            ++log;
        }
        const std::uint64_t index =
            std::min<std::uint64_t>(log, kCoarseBuckets - 1U);
        coarse_[static_cast<std::size_t>(index)] += item_count;
    }
    count_ += item_count;
}

std::uint64_t DurationHistogram::count() const {
    return count_;
}

std::uint64_t DurationHistogram::max_ns() const {
    return max_ns_;
}

std::uint64_t DurationHistogram::quantile_ns(double quantile) const {
    if (count_ == 0U) {
        return 0U;
    }
    const double bounded = std::clamp(quantile, 0.0, 1.0);
    const std::uint64_t target = std::max<std::uint64_t>(
        1U, static_cast<std::uint64_t>(
                std::floor(bounded * static_cast<double>(count_))));
    std::uint64_t cumulative = 0U;

    for (std::size_t bucket = 0; bucket < fine_.size(); ++bucket) {
        cumulative += fine_[bucket];
        if (cumulative >= target) {
            return (static_cast<std::uint64_t>(bucket) + 1U) * kBucketNs;
        }
    }
    for (std::size_t bucket = 0; bucket < coarse_.size(); ++bucket) {
        cumulative += coarse_[bucket];
        if (cumulative >= target) {
            if (bucket == 0U) {
                return kFineLimitNs;
            }
            return kFineLimitNs + (1ULL << (bucket - 1U));
        }
    }
    return max_ns_;
}

std::uint64_t DurationHistogram::bucket_count() const {
    return static_cast<std::uint64_t>(fine_.size() + coarse_.size());
}

std::uint64_t process_peak_rss_kib() {
    std::ifstream status("/proc/self/status");
    std::string key;
    while (status >> key) {
        if (key == "VmHWM:") {
            std::uint64_t value = 0U;
            status >> value;
            return value;
        }
    }

    struct rusage usage {};
    if (getrusage(RUSAGE_SELF, &usage) == 0) {
        return static_cast<std::uint64_t>(usage.ru_maxrss);
    }
    return 0U;
}

double process_peak_rss_mib() {
    return static_cast<double>(process_peak_rss_kib()) / 1024.0;
}

TscClock::TscClock() {
#if defined(__x86_64__) || defined(__i386__)
    const std::uint64_t start = read_tsc();
    const auto wall_start = std::chrono::steady_clock::now();
    std::this_thread::sleep_for(std::chrono::milliseconds(20));
    const auto wall_end = std::chrono::steady_clock::now();
    const std::uint64_t end = read_tsc();
    const long double elapsed_ns =
        std::chrono::duration<long double, std::nano>(wall_end - wall_start)
            .count();
    const long double ticks =
        static_cast<long double>(end - start);
    if (ticks > 0.0L && elapsed_ns > 0.0L) {
        ns_per_tick_ = static_cast<double>(elapsed_ns / ticks);
    }
#else
    ns_per_tick_ = 1.0;
#endif
}

std::uint64_t TscClock::ticks() const {
    return read_tsc();
}

std::uint64_t TscClock::ns_since(std::uint64_t start_ticks) const {
    return ns_between(start_ticks, ticks());
}

std::uint64_t TscClock::ns_between(std::uint64_t start_ticks,
                                   std::uint64_t end_ticks) const {
    const std::uint64_t delta = end_ticks - start_ticks;
    const long double ns =
        static_cast<long double>(delta) * static_cast<long double>(ns_per_tick_);
    return static_cast<std::uint64_t>(std::max<long double>(0.0L, ns));
}

double TscClock::nanoseconds_per_tick() const {
    return ns_per_tick_;
}

} // namespace aerowx
