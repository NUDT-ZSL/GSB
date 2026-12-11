#pragma once

#include "gsb/format.hpp"

#include <array>
#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

namespace gsb {

inline constexpr std::uint8_t kStatusCounted = 0;
inline constexpr std::uint8_t kStatusLabelOutOfRange = 1;
inline constexpr std::uint8_t kStatusEmptyPoints = 2;
inline constexpr std::uint8_t kStatusPaddingNonzero = 3;
inline constexpr std::uint8_t kStatusInvalidPointLength = 4;

struct ReducerConfig {
    std::uint32_t max_label_count = 1'000'000;
    std::size_t io_buffer_bytes = 4U * 1024U * 1024U;
};

struct FileInfo {
    std::string path;
    std::uint64_t bytes = 0;
    std::uint64_t records = 0;
    std::uint32_t label_count = 0;
    std::uint32_t points_per_sample = 0;
    std::uint8_t point_width = 0;
};

struct LabelFrequency {
    std::uint32_t label = 0;
    std::uint64_t samples = 0;
};

struct Diagnostic {
    std::uint32_t file_index = 0;
    std::uint64_t record_index = 0;
    std::uint64_t sample_id = 0;
    std::uint32_t label = 0;
    std::uint32_t point_index = 0;
    std::uint32_t valid_points = 0;
    std::uint8_t status = 0;
};

struct BatchInfo {
    bool ok = false;
    std::string error;
    std::uint64_t batch_seq = 0;
    std::string mode;
    std::string load_tier;
    std::vector<FileInfo> files;
    std::uint64_t records = 0;
    std::uint64_t accepted = 0;
    std::uint64_t rejected = 0;
    std::uint64_t encoded_points = 0;
    std::uint64_t padding_points_ignored = 0;
    std::uint64_t label_contributions_from_padding = 0;
    std::array<std::uint64_t, 5> rejected_by_reason{};
    std::vector<LabelFrequency> frequency;
    std::vector<Diagnostic> diagnostics;
    std::uint64_t elapsed_us = 0;
    std::uint64_t rss_kib = 0;
    std::uint64_t peak_rss_kib = 0;
};

struct Snapshot {
    std::uint64_t batch_seq = 0;
    std::uint64_t batches = 0;
    std::uint32_t label_count = 0;
    std::uint64_t records = 0;
    std::uint64_t accepted = 0;
    std::uint64_t rejected = 0;
    std::uint64_t padding_points_ignored = 0;
    std::uint64_t label_contributions_from_padding = 0;
    std::array<std::uint64_t, 5> rejected_by_reason{};
    std::vector<std::uint64_t> frequency;
    std::uint64_t rss_kib = 0;
    std::uint64_t peak_rss_kib = 0;
};

struct HistogramSummary {
    std::uint64_t count = 0;
    std::uint64_t min_us = 0;
    std::uint64_t p50_us = 0;
    std::uint64_t p95_us = 0;
    std::uint64_t p99_us = 0;
    std::uint64_t max_us = 0;
    double mean_us = 0.0;
};

struct DistributionSummary {
    HistogramSummary latency;
    std::uint64_t peak_rss_kib = 0;
};

struct Summary {
    std::uint64_t batch_seq = 0;
    std::uint64_t batches = 0;
    std::uint64_t retained_location_entries = 0;
    DistributionSummary overall;
    std::array<DistributionSummary, 3> by_mode{};
    std::array<DistributionSummary, 3> by_tier{};
    std::uint64_t rss_kib = 0;
    std::uint64_t peak_rss_kib = 0;
};

struct LocatedSample {
    std::uint64_t batch_seq = 0;
    std::uint32_t file_index = 0;
    std::string path;
    std::uint64_t record_index = 0;
    std::uint64_t sample_id = 0;
    std::uint32_t label = 0;
    std::uint32_t valid_points = 0;
    std::uint32_t point_index = 0;
    std::uint8_t status = 0;
    bool counted = false;
};

struct LocateResult {
    std::uint64_t batch_seq = 0;
    std::uint64_t sample_id = 0;
    std::uint64_t total_found = 0;
    bool truncated = false;
    std::vector<LocatedSample> items;
};

class Reducer {
public:
    explicit Reducer(ReducerConfig config = {});

    BatchInfo submit(const std::vector<std::string>& paths);
    Snapshot snapshot() const;
    Summary summary() const;
    LocateResult locate(std::uint64_t sample_id, std::size_t limit) const;
    void reset();

private:
    struct Histogram {
        static constexpr std::uint64_t kLinearBuckets = 65'536;
        static constexpr std::size_t kBucketCount = 65'600;

        std::uint64_t count = 0;
        std::uint64_t sum_us = 0;
        std::uint64_t min_us = UINT64_MAX;
        std::uint64_t max_us = 0;
        std::array<std::uint64_t, kBucketCount> buckets{};

        void add(std::uint64_t us) noexcept;
        HistogramSummary summarize() const;
    };

    struct LocatorEntry {
        std::uint64_t sample_id = 0;
        std::uint64_t record_index = 0;
        std::uint32_t label = 0;
        std::uint32_t valid_points = 0;
        std::uint32_t point_index = 0;
        std::uint16_t file_index = 0;
        std::uint8_t status = 0;
        std::uint8_t reserved = 0;
    };

    struct MemoryReading {
        std::uint64_t rss_kib = 0;
        std::uint64_t peak_kib = 0;
    };

    static std::uint64_t steady_now_us() noexcept;
    static MemoryReading read_memory() noexcept;
    static std::size_t mode_index(std::uint64_t records) noexcept;
    static std::size_t tier_index(std::uint64_t records, std::uint64_t bytes) noexcept;
    static const char* mode_name(std::size_t index) noexcept;
    static const char* tier_name(std::size_t index) noexcept;

    void clear_batch_counts() noexcept;
    void finish_batch(BatchInfo& info, std::uint64_t started_us);

    ReducerConfig config_;
    std::vector<std::uint8_t> io_buffer_;
    std::vector<std::uint64_t> cumulative_;
    std::vector<std::uint64_t> batch_counts_;
    std::vector<std::uint32_t> touched_labels_;
    std::vector<LocatorEntry> locator_;
    std::vector<std::string> last_files_;

    std::uint64_t batch_seq_ = 0;
    std::uint64_t completed_batches_ = 0;
    std::uint32_t label_count_ = 0;
    std::uint64_t total_records_ = 0;
    std::uint64_t total_accepted_ = 0;
    std::uint64_t total_rejected_ = 0;
    std::uint64_t total_padding_points_ignored_ = 0;
    std::array<std::uint64_t, 5> total_rejected_by_reason_{};
    std::uint64_t last_batch_seq_ = 0;

    Histogram overall_latency_;
    std::array<Histogram, 3> mode_latency_{};
    std::array<Histogram, 3> tier_latency_{};
    std::array<std::uint64_t, 3> mode_peak_rss_{};
    std::array<std::uint64_t, 3> tier_peak_rss_{};
};

}  // namespace gsb
