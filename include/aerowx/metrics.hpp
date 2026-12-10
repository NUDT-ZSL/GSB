#pragma once

#include <array>
#include <cstddef>
#include <cstdint>
#include <vector>

namespace aerowx {

class DurationHistogram {
public:
    static constexpr std::uint64_t kFineLimitNs = 30'000'000ULL;
    static constexpr std::uint64_t kBucketNs = 1'000ULL;
    static constexpr std::size_t kFineBuckets =
        static_cast<std::size_t>(kFineLimitNs / kBucketNs);
    static constexpr std::size_t kCoarseBuckets = 512U;

    DurationHistogram();

    void add(std::uint64_t duration_ns);
    void add_repeated(std::uint64_t per_item_ns, std::uint64_t item_count);
    std::uint64_t count() const;
    std::uint64_t max_ns() const;
    std::uint64_t quantile_ns(double quantile) const;
    std::uint64_t bucket_count() const;

private:
    std::vector<std::uint64_t> fine_;
    std::array<std::uint64_t, kCoarseBuckets> coarse_{};
    std::uint64_t count_ = 0;
    std::uint64_t max_ns_ = 0;
};

double process_peak_rss_mib();
std::uint64_t process_peak_rss_kib();

class TscClock {
public:
    TscClock();
    std::uint64_t ticks() const;
    std::uint64_t ns_since(std::uint64_t start_ticks) const;
    std::uint64_t ns_between(std::uint64_t start_ticks,
                             std::uint64_t end_ticks) const;
    double nanoseconds_per_tick() const;

private:
    double ns_per_tick_ = 1.0;
};

} // namespace aerowx
