#pragma once

#include <cstdint>
#include <map>
#include <string>
#include <string_view>
#include <unordered_map>
#include <vector>

namespace fish {

struct StringHash {
    using is_transparent = void;
    size_t operator()(std::string_view value) const noexcept;
    size_t operator()(const std::string& value) const noexcept {
        return (*this)(std::string_view(value));
    }
};

struct StringEqual {
    using is_transparent = void;
    bool operator()(std::string_view left, std::string_view right) const noexcept {
        return left == right;
    }
};

struct ParsedRow {
    std::string_view fish_id;
    std::string_view pool_id;
    std::string_view slot_id;
    std::string_view completeness;
    std::int64_t segment_no = 0;
    std::int64_t duration_ms = 0;
    std::int64_t displacement = 0;
    double speed = 0.0;
    std::int64_t activity = 0;
    bool valid_mask = false;
    std::int64_t tail_padding = 0;
};

enum class MarkerState : std::uint8_t {
    Valid = 0,
    Missing = 1,
    Contradictory = 2,
};

struct SegmentState {
    std::uint32_t segment_no = 0;
    std::int8_t activity = 0;
    bool valid_mask = false;
    bool padding = false;
    MarkerState marker = MarkerState::Valid;
};

struct FishAccumulator {
    std::vector<SegmentState> segments;
};

struct BadSegment {
    std::uint64_t line_no = 0;
    std::string pool_id;
    std::string slot_id;
    std::string fish_id;
    std::uint32_t segment_no = 0;
    std::string marker;
    std::string reason;
};

struct CellAccumulator {
    std::string pool_id;
    std::string slot_id;
    std::unordered_map<std::string, FishAccumulator, StringHash, StringEqual> fish;
    std::vector<BadSegment> bad_segments;
    std::uint64_t raw_rows = 0;
    std::uint64_t duplicate_rows = 0;
    std::uint64_t padding_rows = 0;
    std::uint64_t invalid_mask_rows = 0;
    std::uint64_t bad_marker_rows = 0;
    std::uint32_t min_segment = 0;
    std::uint32_t max_segment = 0;
};

using CellMap =
    std::unordered_map<std::string, CellAccumulator, StringHash, StringEqual>;

struct CountSet {
    std::uint64_t total_fish = 0;
    std::uint64_t active_fish = 0;
    double ratio = 0.0;
};

struct FactCell {
    bool has_fact = false;
    bool has_counts = false;
    bool admissible = true;
    std::uint64_t total_fish = 0;
    std::uint64_t active_fish = 0;
    double ratio = 0.0;
    std::string reason;
};

struct CellResult {
    std::string pool_id;
    std::string slot_id;
    bool in_dimension = true;
    bool has_records = false;
    std::uint64_t raw_rows = 0;
    std::uint64_t duplicate_rows = 0;
    std::uint64_t declared_missing_rows = 0;
    std::uint64_t padding_rows = 0;
    std::uint64_t invalid_mask_rows = 0;
    std::uint64_t distinct_fish = 0;
    std::uint32_t segment_min = 0;
    std::uint32_t segment_max = 0;
    CountSet canonical;
    CountSet fish_mask;
    CountSet fish_strict;
    CountSet pool_mask;
    CountSet pool_strict;
    FactCell fact;
    bool admissible = true;
    std::string inadmissible_reason;
    double max_mode_delta_pp = 0.0;
    std::string verdict;
    std::string action;
    std::uint32_t review_segment_min = 0;
    std::uint32_t review_segment_max = 0;
    std::vector<std::string> basis;
    std::vector<BadSegment> bad_segments;
    std::uint64_t zero_active_fish = 0;
    std::uint64_t single_segment_fish = 0;
};

struct DriftPoolResult {
    std::string pool_id;
    bool detected = false;
    std::int64_t start_segment = -1;
    double effect = 0.0;
    double score = 0.0;
    std::uint64_t bins = 0;
};

struct DriftResult {
    bool any_detected = false;
    std::string first_pool;
    std::int64_t start_segment = -1;
    double first_effect_score = 0.0;
    std::vector<DriftPoolResult> pools;
};

struct Timing {
    double wall_ms = 0.0;
    double process_ms = 0.0;
    std::uint64_t rows = 0;
    double rows_per_second = 0.0;
    std::uint64_t peak_rss_kib = 0;
    double peak_rss_mib = 0.0;
    int threads = 1;
    std::uint64_t parse_errors = 0;
    std::uint64_t iterations = 1;
    double mean_batch_ms = 0.0;
    double p95_batch_ms = 0.0;
    double max_batch_ms = 0.0;
    double min_batch_ms = 0.0;
    double avg_rows_per_second = 0.0;
};

struct Validation {
    std::uint64_t cells_total = 0;
    std::uint64_t cells_admissible = 0;
    std::uint64_t cells_inadmissible = 0;
    double inadmissible_share = 0.0;
    std::uint64_t fact_active_difference = 0;
    std::uint64_t fact_total_difference = 0;
    std::uint64_t cells_count_mismatch = 0;
    double max_grouping_delta_pp = 0.0;
    std::uint64_t order_inversions_cell = 0;
    std::uint64_t order_inversions_pool = 0;
    bool modes_not_flattened = false;
    std::uint64_t zero_active_fish = 0;
    std::uint64_t single_segment_fish = 0;
    std::uint64_t retained_fish_total = 0;
    std::uint64_t duplicate_rows = 0;
    std::uint64_t bad_completeness_segments = 0;
    std::uint64_t missing_slots = 0;
    std::uint64_t global_pool_fish = 0;
    std::uint64_t global_zero_active_fish = 0;
    std::uint64_t global_single_segment_fish = 0;
};

struct Config {
    double active_share_threshold = 0.30;
    double archive_cutoff = 0.45;
    double boundary_band = 0.025;
    double dispute_delta_pp = 0.35;
};

struct ReviewOptions {
    std::string input_path;
    std::string ledger_path;
    std::string facts_path;
    std::string dimensions_path;
    std::string out_dir;
    std::string json_path;
    std::string csv_path;
    std::string bad_segments_path;
    std::string recheck_csv_path;
    std::string markdown_path;
    std::string format = "json";
    int threads = 8;
    int repeats = 1;
    bool quiet = false;
    bool skip_outputs = false;
};

struct ReviewResult {
    std::string schema = "fish-review-result/v1";
    std::string input_dir;
    std::string ledger_path;
    Config config;
    Timing timing;
    Validation validation;
    DriftResult drift;
    std::vector<std::string> archive_pools;
    std::vector<std::string> recheck_pools;
    std::vector<std::string> inadmissible_pools;
    std::vector<CellResult> cells;
};

MarkerState classify_marker(std::string_view marker);
bool parse_row(const char* begin, const char* end, char delimiter, ParsedRow& row);
char detect_delimiter(std::string_view line);
bool is_header_line(std::string_view line);
std::string trim(std::string_view value);

ReviewResult run_review(const ReviewOptions& options);
void write_outputs(const ReviewResult& result, const ReviewOptions& options);
std::string result_to_json(const ReviewResult& result);
std::string result_to_csv(const ReviewResult& result);
std::string result_to_markdown(const ReviewResult& result);

}  // namespace fish

