#pragma once

#include <cstddef>
#include <cstdint>
#include <limits>
#include <span>
#include <string>
#include <vector>

namespace gsb::network {

struct PointInput {
    std::string id;
    std::int64_t coordinate = 0;
    std::string type;
    bool valid = true;
};

struct EdgeInput {
    std::string from;
    std::string to;
    std::string band;
    std::int64_t observation = 0;
    double weight = 1.0;
    bool voided = false;
};

struct BuildOptions {
    // A point whose largest per-band correction exceeds this value is retained
    // in the ledgers but rejected from the trusted point list.
    double correction_limit = 1.0e6;
    std::uint32_t long_chain_threshold = 1024;
    bool mark_long_chain_ends = true;
};

enum class PointReason : std::uint8_t {
    accepted = 0,
    invalid_flag,
    isolated,
    self_loop_only,
    all_edges_void,
    correction_out_of_range,
    no_accepted_edge,
};

const char* point_reason_name(PointReason reason) noexcept;

enum EdgeIssueReason : std::uint32_t {
    edge_duplicate = 1u << 0,
    edge_voided = 1u << 1,
    edge_self_loop = 1u << 2,
    edge_long_chain_end = 1u << 3,
    edge_unknown_endpoint = 1u << 4,
    edge_invalid_endpoint = 1u << 5,
    edge_invalid_weight = 1u << 6,
    edge_conflicting_duplicate = 1u << 7,
};

std::string edge_issue_reasons(std::uint32_t mask);

struct BandAccount {
    double correction = 0.0;
    double numerator = 0.0;
    double normal_diag = 0.0;
    double normal_rhs = 0.0;
};

struct PointOutcome {
    std::string id;
    std::string type;
    std::int64_t coordinate = 0;
    bool source_valid = true;
    bool accepted = false;
    PointReason reason = PointReason::accepted;
    std::uint32_t raw_incident_edges = 0;
    std::uint32_t accepted_incident_edges = 0;
    std::uint32_t void_incident_edges = 0;
    std::uint32_t self_loop_incident_edges = 0;
    std::uint32_t duplicate_incident_edges = 0;
    double correction_total = 0.0;
};

struct CsrEntry {
    std::uint16_t band = 0;
    std::uint32_t col = 0;
    double value = 0.0;
};

struct EdgeIssue {
    std::string from;
    std::string to;
    std::string band;
    std::int64_t observation = 0;
    double weight = 1.0;
    bool voided = false;
    std::uint32_t reasons = 0;
    std::uint32_t occurrence_rank = 0;
    std::uint32_t group_occurrences = 1;
};

struct Stats {
    std::uint64_t input_point_rows = 0;
    std::uint64_t unique_points = 0;
    std::uint64_t duplicate_point_rows = 0;
    std::uint64_t input_edges = 0;
    std::uint64_t accepted_edges = 0;
    std::uint64_t duplicate_edge_records = 0;
    std::uint64_t voided_edge_records = 0;
    std::uint64_t self_loop_edges = 0;
    std::uint64_t invalid_endpoint_edges = 0;
    std::uint64_t unknown_endpoint_edges = 0;
    std::uint64_t retest_edges = 0;
    std::uint64_t csr_nonzeros = 0;
    std::uint64_t band_count = 0;
    std::uint64_t accepted_points = 0;
    std::uint64_t rejected_points = 0;
    std::uint64_t isolated_points = 0;
    std::uint64_t self_loop_only_points = 0;
    std::uint64_t all_void_points = 0;
    std::uint64_t correction_out_of_range_points = 0;
};

class Result {
public:
    Result();
    Result(const Result&) = delete;
    Result& operator=(const Result&) = delete;
    Result(Result&&) noexcept;
    Result& operator=(Result&&) noexcept;
    ~Result();

    // Re-runs the sparse normal-equation multiply and point correction pass.
    // The CSR topology and normal-equation coefficients do not change.
    bool recompute();
    bool recompute_rows(std::size_t row_begin, std::size_t row_end,
                        bool update_global_stats = false);

    const BandAccount& account(std::size_t point_index,
                               std::size_t band_index) const noexcept;
    BandAccount& account(std::size_t point_index,
                         std::size_t band_index) noexcept;

    const std::vector<std::string>& bands() const noexcept { return bands_; }
    const std::vector<PointOutcome>& points() const noexcept { return points_; }
    const std::vector<BandAccount>& accounts() const noexcept { return accounts_; }
    const std::vector<std::uint64_t>& row_offsets() const noexcept {
        return row_offsets_;
    }
    const std::vector<std::uint64_t>& band_offsets() const noexcept {
        return band_offsets_;
    }
    const std::vector<CsrEntry>& entries() const noexcept { return entries_; }
    const std::vector<EdgeIssue>& retest_edges() const noexcept {
        return retest_edges_;
    }
    const Stats& stats() const noexcept { return stats_; }
    const BuildOptions& options() const noexcept { return options_; }

    double elapsed_compute_ms() const noexcept { return elapsed_compute_ms_; }

private:
    friend class NetworkKernel;

    std::vector<std::string> bands_;
    std::vector<PointOutcome> points_;
    std::vector<double> coordinates_;
    std::vector<BandAccount> accounts_;
    std::vector<std::uint64_t> row_offsets_;
    // n * (bands + 1).  band_offsets[i*(B+1)+b] is the first CSR entry for
    // (row i, band b); the final slot of each row is the row end.
    std::vector<std::uint64_t> band_offsets_;
    std::vector<CsrEntry> entries_;
    std::vector<EdgeIssue> retest_edges_;
    Stats stats_;
    BuildOptions options_;
    double elapsed_compute_ms_ = 0.0;
};

class NetworkKernel {
public:
    NetworkKernel();
    NetworkKernel(const NetworkKernel&) = delete;
    NetworkKernel& operator=(const NetworkKernel&) = delete;
    NetworkKernel(NetworkKernel&&) noexcept;
    NetworkKernel& operator=(NetworkKernel&&) noexcept;
    ~NetworkKernel();

    void clear();
    void reserve(std::size_t point_count, std::size_t edge_count);

    void add_point(PointInput point);
    void add_points(std::span<const PointInput> points);
    void add_edge(EdgeInput edge);
    void add_edges(std::span<const EdgeInput> edges);

    // Test and replay hook: changing the submission order must not change any
    // canonical result.  The kernel sorts the complete normalized relation
    // before building the CSR.
    void shuffle_submission_order(std::uint64_t seed);

    Result build(const BuildOptions& options = {});

    std::size_t point_input_count() const noexcept;
    std::size_t edge_input_count() const noexcept;

private:
    class Impl;
    Impl* impl_;
};

}  // namespace gsb::network
