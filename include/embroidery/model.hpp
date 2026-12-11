#pragma once

#include <cstdint>
#include <climits>
#include <stdexcept>
#include <string>
#include <unordered_map>
#include <vector>

namespace embroidery {

inline constexpr uint32_t kWireRecordSize = 40;
inline constexpr uint16_t kDefaultScaleCode = 0;

class ReviewError : public std::runtime_error {
public:
    ReviewError(std::string code, std::string message)
        : std::runtime_error(code + ": " + message), code_(std::move(code)) {}

    const std::string& code() const noexcept { return code_; }

private:
    std::string code_;
};

struct StitchRecord {
    int32_t station_id = 0;
    uint32_t color_id = 0;
    uint32_t stitch_index = 0;
    int32_t x = 0;
    int32_t y = 0;
    uint16_t scale_code = 0;
    uint16_t flags = 0;
    uint64_t timestamp = 0;
};

struct Stitch {
    int32_t station_id = 0;
    uint32_t color_id = 0;
    uint32_t stitch_index = 0;
    int32_t x = 0;
    int32_t y = 0;
    uint16_t scale_code = 0;
    uint16_t flags = 0;
    uint64_t timestamp = 0;
};

struct Boundary {
    int64_t x_min = INT64_MIN;
    int64_t x_max = INT64_MAX;
    int64_t y_min = INT64_MIN;
    int64_t y_max = INT64_MAX;

    bool Contains(int32_t x, int32_t y) const noexcept {
        return static_cast<int64_t>(x) >= x_min &&
               static_cast<int64_t>(x) <= x_max &&
               static_cast<int64_t>(y) >= y_min &&
               static_cast<int64_t>(y) <= y_max;
    }
};

struct BoundarySet {
    Boundary global{};
    std::unordered_map<int32_t, Boundary> by_station;

    const Boundary& ForStation(int32_t station_id) const {
        auto found = by_station.find(station_id);
        return found == by_station.end() ? global : found->second;
    }
};

struct ReviewConfig {
    std::vector<int32_t> stations;
    std::vector<uint32_t> colors;
    BoundarySet boundary;
    std::unordered_map<uint16_t, long double> scale_mm_per_tick;
    long double default_mm_per_tick = 0.001L;

    long double ScaleFactor(uint16_t scale_code) const {
        auto found = scale_mm_per_tick.find(scale_code);
        return found == scale_mm_per_tick.end() ? default_mm_per_tick : found->second;
    }
};

struct CellStats {
    int32_t station_id = 0;
    uint32_t color_id = 0;
    uint64_t stitch_count = 0;
    uint64_t out_of_bounds_count = 0;
    uint64_t color_segment_count = 0;
    uint64_t distance_gap_count = 0;
    long double distance_sum_mm = 0.0L;
    long double distance_compensation_mm = 0.0L;
    bool has_average_distance = false;
    long double average_stitch_distance_mm = 0.0L;
    std::string average_status;
    bool blocked = false;
};

struct ReturnUnit {
    int32_t station_id = 0;
    uint32_t color_id = 0;
    uint64_t stitch_count = 0;
    uint64_t out_of_bounds_count = 0;
    uint64_t color_segment_count = 0;
    uint64_t distance_gap_count = 0;
    long double average_stitch_distance_mm = 0.0L;
    std::string average_status;
};

struct BatchVerdict {
    std::string decision_code = "SENDABLE";
    std::string decision = "can_send_to_machine";
    std::vector<std::string> reason_codes;
    std::vector<ReturnUnit> return_units;
};

struct BatchTotals {
    uint64_t input_records = 0;
    uint64_t unique_stitches = 0;
    uint64_t duplicate_records = 0;
    uint64_t unknown_identifier_records = 0;
    size_t unit_count = 0;
    size_t nonempty_unit_count = 0;
    size_t empty_unit_count = 0;
    uint64_t out_of_bounds_stitches = 0;
    uint64_t color_segments = 0;
};

struct AnalysisResult {
    std::string batch_id = "batch";
    ReviewConfig config;
    std::vector<CellStats> cells;
    BatchTotals totals;
    BatchVerdict verdict;
    uint64_t elapsed_ns = 0;
    int64_t peak_rss_kib = 0;
};

struct AnalyzeOptions {
    std::string batch_id = "batch";
    std::vector<std::string> record_paths;
    std::string stations_path;
    std::string colors_path;
    std::string boundary_path;
    std::string scales_path;
};

ReviewConfig LoadReviewConfig(const AnalyzeOptions& options);
AnalysisResult Analyze(const AnalyzeOptions& options);

}  // namespace embroidery
