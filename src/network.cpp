#include "gsb/network.hpp"

#include <algorithm>
#include <array>
#include <chrono>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <limits>
#include <numeric>
#include <random>
#include <stdexcept>
#include <string>
#include <thread>
#include <tuple>
#include <unordered_map>
#include <utility>
#include <vector>

namespace gsb::network {

namespace {

constexpr std::uint32_t kInvalidIndex = std::numeric_limits<std::uint32_t>::max();

constexpr std::uint8_t kRawVoided = 1u << 0;
constexpr std::uint8_t kRawUnknown = 1u << 1;
constexpr std::uint8_t kRawInvalidEndpoint = 1u << 2;
constexpr std::uint8_t kRawInvalidWeight = 1u << 3;

struct RawEdge {
    std::uint32_t from_name = kInvalidIndex;
    std::uint32_t to_name = kInvalidIndex;
    std::uint32_t from_point = kInvalidIndex;
    std::uint32_t to_point = kInvalidIndex;
    std::uint32_t band = 0;
    std::int64_t observation = 0;
    double weight = 1.0;
    std::uint8_t flags = 0;
    std::uint8_t reserved[7] = {};
};

static_assert(sizeof(RawEdge) <= 48);

bool is_known(const RawEdge& edge) noexcept {
    return edge.from_point != kInvalidIndex && edge.to_point != kInvalidIndex;
}

bool point_input_less(const PointInput& lhs, const PointInput& rhs) noexcept {
    return std::tie(lhs.id, lhs.coordinate, lhs.type, lhs.valid) <
           std::tie(rhs.id, rhs.coordinate, rhs.type, rhs.valid);
}

bool edge_content_equal(const RawEdge& lhs, const RawEdge& rhs) noexcept {
    return lhs.band == rhs.band && lhs.from_point == rhs.from_point &&
           lhs.to_point == rhs.to_point && lhs.from_name == rhs.from_name &&
           lhs.to_name == rhs.to_name && lhs.observation == rhs.observation &&
           lhs.weight == rhs.weight && lhs.flags == rhs.flags;
}

bool edge_less(const RawEdge& lhs, const RawEdge& rhs) noexcept {
    if (lhs.band != rhs.band) {
        return lhs.band < rhs.band;
    }
    const bool lhs_known = is_known(lhs);
    const bool rhs_known = is_known(rhs);
    if (lhs_known != rhs_known) {
        return lhs_known;
    }
    if (lhs_known) {
        if (lhs.from_point != rhs.from_point) {
            return lhs.from_point < rhs.from_point;
        }
        if (lhs.to_point != rhs.to_point) {
            return lhs.to_point < rhs.to_point;
        }
    } else {
        if (lhs.from_name != rhs.from_name) {
            return lhs.from_name < rhs.from_name;
        }
        if (lhs.to_name != rhs.to_name) {
            return lhs.to_name < rhs.to_name;
        }
    }
    const bool lhs_void = (lhs.flags & kRawVoided) != 0;
    const bool rhs_void = (rhs.flags & kRawVoided) != 0;
    if (lhs_void != rhs_void) {
        return !lhs_void;
    }
    if (lhs.observation != rhs.observation) {
        return lhs.observation < rhs.observation;
    }
    if (lhs.weight != rhs.weight) {
        return lhs.weight < rhs.weight;
    }
    return lhs.flags < rhs.flags;
}

class DisjointSet {
public:
    explicit DisjointSet(std::size_t n) : parent_(n), size_(n, 1) {
        std::iota(parent_.begin(), parent_.end(), std::uint32_t{0});
    }

    std::uint32_t find(std::uint32_t value) noexcept {
        std::uint32_t root = value;
        while (parent_[root] != root) {
            root = parent_[root];
        }
        while (parent_[value] != value) {
            const std::uint32_t next = parent_[value];
            parent_[value] = root;
            value = next;
        }
        return root;
    }

    void unite(std::uint32_t lhs, std::uint32_t rhs) noexcept {
        lhs = find(lhs);
        rhs = find(rhs);
        if (lhs == rhs) {
            return;
        }
        if (size_[lhs] < size_[rhs]) {
            std::swap(lhs, rhs);
        }
        parent_[rhs] = lhs;
        size_[lhs] += size_[rhs];
    }

private:
    std::vector<std::uint32_t> parent_;
    std::vector<std::uint32_t> size_;
};

}  // namespace

const char* point_reason_name(PointReason reason) noexcept {
    switch (reason) {
        case PointReason::accepted:
            return "accepted";
        case PointReason::invalid_flag:
            return "invalid_flag";
        case PointReason::isolated:
            return "isolated";
        case PointReason::self_loop_only:
            return "self_loop_only";
        case PointReason::all_edges_void:
            return "all_edges_void";
        case PointReason::correction_out_of_range:
            return "correction_out_of_range";
        case PointReason::no_accepted_edge:
            return "no_accepted_edge";
    }
    return "unknown";
}

std::string edge_issue_reasons(std::uint32_t mask) {
    if (mask == 0) {
        return {};
    }
    std::string result;
    const auto append = [&result](const char* name) {
        if (!result.empty()) {
            result.push_back('|');
        }
        result += name;
    };
    if ((mask & edge_duplicate) != 0) {
        append("duplicate");
    }
    if ((mask & edge_voided) != 0) {
        append("voided");
    }
    if ((mask & edge_self_loop) != 0) {
        append("self_loop");
    }
    if ((mask & edge_long_chain_end) != 0) {
        append("long_chain_end");
    }
    if ((mask & edge_unknown_endpoint) != 0) {
        append("unknown_endpoint");
    }
    if ((mask & edge_invalid_endpoint) != 0) {
        append("invalid_endpoint");
    }
    if ((mask & edge_invalid_weight) != 0) {
        append("invalid_weight");
    }
    if ((mask & edge_conflicting_duplicate) != 0) {
        append("conflicting_duplicate");
    }
    return result;
}

Result::Result() = default;
Result::Result(Result&&) noexcept = default;
Result& Result::operator=(Result&&) noexcept = default;
Result::~Result() = default;

const BandAccount& Result::account(std::size_t point_index,
                                   std::size_t band_index) const noexcept {
    return accounts_[point_index * bands_.size() + band_index];
}

BandAccount& Result::account(std::size_t point_index,
                             std::size_t band_index) noexcept {
    return accounts_[point_index * bands_.size() + band_index];
}

bool Result::recompute() {
    if (bands_.empty()) {
        return false;
    }
    const auto started = std::chrono::steady_clock::now();
    const bool ok = recompute_rows(0, points_.size(), true);
    const auto finished = std::chrono::steady_clock::now();
    elapsed_compute_ms_ =
        std::chrono::duration<double, std::milli>(finished - started).count();
    return ok;
}

bool Result::recompute_rows(std::size_t row_begin, std::size_t row_end,
                            bool update_global_stats) {
    if (bands_.empty() || row_begin > row_end || row_end > points_.size()) {
        return false;
    }
    const auto started = std::chrono::steady_clock::now();
    const std::size_t band_count = bands_.size();
    const std::size_t stride = band_count + 1;

    const auto process_rows = [this, band_count, stride](std::size_t begin,
                                                        std::size_t end) {
        const double* coordinates = coordinates_.data();
        const CsrEntry* entries = entries_.data();
        for (std::size_t row = begin; row < end; ++row) {
            double total = 0.0;
            const std::size_t base = row * stride;
            for (std::size_t band = 0; band < band_count; ++band) {
                const std::uint64_t first = band_offsets_[base + band];
                const std::uint64_t last = band_offsets_[base + band + 1];
                double sum0 = 0.0;
                double sum1 = 0.0;
                double sum2 = 0.0;
                double sum3 = 0.0;
                std::uint64_t index = first;
                for (; index + 3 < last; index += 4) {
                    sum0 += entries[index].value *
                            coordinates[entries[index].col];
                    sum1 += entries[index + 1].value *
                            coordinates[entries[index + 1].col];
                    sum2 += entries[index + 2].value *
                            coordinates[entries[index + 2].col];
                    sum3 += entries[index + 3].value *
                            coordinates[entries[index + 3].col];
                }
                double sum = (sum0 + sum1) + (sum2 + sum3);
                for (; index < last; ++index) {
                    sum += entries[index].value *
                           coordinates[entries[index].col];
                }
                BandAccount& item = account(row, band);
                item.numerator = item.normal_rhs - sum;
                if (item.normal_diag != 0.0) {
                    item.correction = item.numerator / item.normal_diag;
                } else {
                    item.correction = 0.0;
                }
                total += item.correction;
            }

            PointOutcome& point = points_[row];
            point.correction_total = total;
            if (point.source_valid && point.accepted_incident_edges > 0) {
                double max_abs = 0.0;
                for (std::size_t band = 0; band < band_count; ++band) {
                    max_abs = std::max(
                        max_abs, std::abs(account(row, band).correction));
                }
                if (max_abs > options_.correction_limit) {
                    point.reason = PointReason::correction_out_of_range;
                    point.accepted = false;
                } else {
                    point.reason = PointReason::accepted;
                    point.accepted = true;
                }
            }
        }
    };

    const std::uint64_t range_nonzeros =
        row_offsets_[row_end] - row_offsets_[row_begin];
    const unsigned hardware_threads = std::thread::hardware_concurrency();
    const std::size_t thread_count =
        range_nonzeros >= 1'500'000 && row_end > row_begin + 1
            ? std::min<std::size_t>(
                  4, std::max<std::size_t>(1, hardware_threads))
            : 1;
    if (thread_count <= 1) {
        process_rows(row_begin, row_end);
    } else {
        std::vector<std::thread> workers;
        workers.reserve(thread_count);
        const std::uint64_t first_nonzero = row_offsets_[row_begin];
        const std::uint64_t total_nonzeros =
            row_offsets_[row_end] - first_nonzero;
        std::size_t chunk_begin = row_begin;
        for (std::size_t worker = 0; worker < thread_count; ++worker) {
            std::size_t chunk_end = row_end;
            if (worker + 1 < thread_count) {
                const std::uint64_t target =
                    first_nonzero +
                    total_nonzeros * (worker + 1) / thread_count;
                const auto found = std::lower_bound(
                    row_offsets_.begin() +
                        static_cast<std::ptrdiff_t>(row_begin + 1),
                    row_offsets_.begin() +
                        static_cast<std::ptrdiff_t>(row_end),
                    target);
                chunk_end = static_cast<std::size_t>(
                    found - row_offsets_.begin());
                chunk_end = std::max(chunk_end, chunk_begin + 1);
                chunk_end = std::min(chunk_end, row_end);
            }
            if (chunk_begin < chunk_end) {
                workers.emplace_back(process_rows, chunk_begin, chunk_end);
            }
            chunk_begin = chunk_end;
        }
        for (std::thread& worker : workers) {
            worker.join();
        }
    }

    if (update_global_stats) {
        stats_.accepted_points = 0;
        stats_.rejected_points = 0;
        stats_.isolated_points = 0;
        stats_.self_loop_only_points = 0;
        stats_.all_void_points = 0;
        stats_.correction_out_of_range_points = 0;
        for (const PointOutcome& point : points_) {
            if (point.accepted) {
                ++stats_.accepted_points;
            } else {
                ++stats_.rejected_points;
            }
            switch (point.reason) {
                case PointReason::isolated:
                    ++stats_.isolated_points;
                    break;
                case PointReason::self_loop_only:
                    ++stats_.self_loop_only_points;
                    break;
                case PointReason::all_edges_void:
                    ++stats_.all_void_points;
                    break;
                case PointReason::correction_out_of_range:
                    ++stats_.correction_out_of_range_points;
                    break;
                default:
                    break;
            }
        }
    }
    const auto finished = std::chrono::steady_clock::now();
    elapsed_compute_ms_ =
        std::chrono::duration<double, std::milli>(finished - started).count();
    return true;
}

class NetworkKernel::Impl {
public:
    void clear() {
        points_.clear();
        edges_.clear();
        names_.clear();
        band_labels_.clear();
        name_ids_.clear();
        band_ids_.clear();
    }

    std::uint32_t intern_name(const std::string& value) {
        const auto found = name_ids_.find(value);
        if (found != name_ids_.end()) {
            return found->second;
        }
        if (names_.size() >= kInvalidIndex) {
            throw std::length_error("too many distinct point identifiers");
        }
        const std::uint32_t id = static_cast<std::uint32_t>(names_.size());
        names_.push_back(value);
        name_ids_.emplace(value, id);
        return id;
    }

    std::uint32_t intern_band(const std::string& value) {
        const auto found = band_ids_.find(value);
        if (found != band_ids_.end()) {
            return found->second;
        }
        if (band_labels_.size() >= 65535u) {
            throw std::length_error("too many observation bands");
        }
        const std::uint32_t id = static_cast<std::uint32_t>(band_labels_.size());
        band_labels_.push_back(value);
        band_ids_.emplace(value, id);
        return id;
    }

    Result build(const BuildOptions& options) {
        if (options.correction_limit < 0.0 || std::isnan(options.correction_limit)) {
            throw std::invalid_argument("correction_limit must be non-negative");
        }

        Result result;
        result.options_ = options;
        result.stats_.input_point_rows = points_.size();
        result.stats_.input_edges = edges_.size();

        std::sort(points_.begin(), points_.end(), point_input_less);
        std::vector<PointInput> unique_points;
        unique_points.reserve(points_.size());
        for (const PointInput& point : points_) {
            if (!unique_points.empty() && unique_points.back().id == point.id) {
                ++result.stats_.duplicate_point_rows;
                continue;
            }
            unique_points.push_back(point);
        }
        result.stats_.unique_points = unique_points.size();

        std::unordered_map<std::string, std::uint32_t> point_row_by_id;
        point_row_by_id.reserve(unique_points.size() * 2 + 1);
        for (std::size_t index = 0; index < unique_points.size(); ++index) {
            point_row_by_id.emplace(unique_points[index].id,
                                    static_cast<std::uint32_t>(index));
        }

        std::vector<std::string> sorted_bands = band_labels_;
        std::sort(sorted_bands.begin(), sorted_bands.end());
        sorted_bands.erase(std::unique(sorted_bands.begin(), sorted_bands.end()),
                           sorted_bands.end());
        if (sorted_bands.empty()) {
            sorted_bands.emplace_back("0");
        }
        result.bands_ = sorted_bands;
        result.stats_.band_count = sorted_bands.size();
        std::unordered_map<std::string, std::uint32_t> sorted_band_index;
        sorted_band_index.reserve(sorted_bands.size() * 2 + 1);
        for (std::size_t index = 0; index < sorted_bands.size(); ++index) {
            sorted_band_index.emplace(sorted_bands[index],
                                      static_cast<std::uint32_t>(index));
        }
        std::vector<std::uint32_t> band_remap(band_labels_.size(), 0);
        for (std::size_t index = 0; index < band_labels_.size(); ++index) {
            band_remap[index] = sorted_band_index.at(band_labels_[index]);
        }

        result.points_.resize(unique_points.size());
        result.coordinates_.resize(unique_points.size());
        for (std::size_t index = 0; index < unique_points.size(); ++index) {
            PointOutcome& out = result.points_[index];
            const PointInput& input = unique_points[index];
            out.id = input.id;
            out.type = input.type;
            out.coordinate = input.coordinate;
            result.coordinates_[index] = static_cast<double>(input.coordinate);
            out.source_valid = input.valid;
        }

        for (RawEdge& edge : edges_) {
            edge.band = band_remap.at(edge.band);
            const auto from_point = point_row_by_id.find(names_[edge.from_name]);
            const auto to_point = point_row_by_id.find(names_[edge.to_name]);
            if (from_point == point_row_by_id.end() ||
                to_point == point_row_by_id.end()) {
                edge.flags |= kRawUnknown;
                if (!is_known(edge) &&
                    edge.from_name > edge.to_name) {
                    std::swap(edge.from_name, edge.to_name);
                }
            } else {
                edge.from_point = from_point->second;
                edge.to_point = to_point->second;
                if (edge.from_point > edge.to_point) {
                    std::swap(edge.from_point, edge.to_point);
                    std::swap(edge.from_name, edge.to_name);
                    edge.observation = -edge.observation;
                }
                if (!result.points_[edge.from_point].source_valid ||
                    !result.points_[edge.to_point].source_valid) {
                    edge.flags |= kRawInvalidEndpoint;
                }
            }
            if ((edge.flags & kRawVoided) != 0) {
                edge.flags |= kRawVoided;
            }
            if (!(edge.weight > 0.0) || std::isnan(edge.weight)) {
                edge.flags |= kRawInvalidWeight;
            }
        }

        std::sort(edges_.begin(), edges_.end(), edge_less);

        const std::size_t n = result.points_.size();
        const std::size_t bands = result.bands_.size();
        const std::size_t account_count = n * bands;
        result.accounts_.assign(account_count, BandAccount{});
        std::vector<double> diag(account_count, 0.0);
        std::vector<double> rhs(account_count, 0.0);

        std::vector<std::uint32_t> raw_incident(n, 0);
        std::vector<std::uint32_t> accepted_incident(n, 0);
        std::vector<std::uint32_t> void_incident(n, 0);
        std::vector<std::uint32_t> self_loop_incident(n, 0);
        std::vector<std::uint32_t> duplicate_incident(n, 0);

        std::vector<std::uint32_t> reasons(edges_.size(), 0);
        std::vector<std::uint32_t> occurrence_rank(edges_.size(), 0);
        std::vector<std::uint32_t> group_occurrences(edges_.size(), 1);
        std::vector<std::uint32_t> accepted_raw;
        accepted_raw.reserve(edges_.size() / 2 + 1);

        std::size_t group_begin = 0;
        while (group_begin < edges_.size()) {
            std::size_t group_end = group_begin + 1;
            const RawEdge& first = edges_[group_begin];
            while (group_end < edges_.size()) {
                const RawEdge& candidate = edges_[group_end];
                if (candidate.band != first.band) {
                    break;
                }
                if (is_known(candidate) != is_known(first)) {
                    break;
                }
                if (is_known(first)) {
                    if (candidate.from_point != first.from_point ||
                        candidate.to_point != first.to_point) {
                        break;
                    }
                } else if (candidate.from_name != first.from_name ||
                           candidate.to_name != first.to_name) {
                    break;
                }
                ++group_end;
            }

            const std::size_t group_size = group_end - group_begin;
            const bool known = is_known(first);
            const bool self_loop =
                known && first.from_point == first.to_point;
            std::size_t canonical = kInvalidIndex;
            if (!self_loop) {
                for (std::size_t index = group_begin; index < group_end; ++index) {
                    const RawEdge& edge = edges_[index];
                    if ((edge.flags & (kRawVoided | kRawUnknown |
                                       kRawInvalidEndpoint | kRawInvalidWeight)) ==
                        0) {
                        canonical = index;
                        break;
                    }
                }
            }

            bool conflicting = false;
            if (canonical != kInvalidIndex) {
                for (std::size_t index = canonical + 1; index < group_end;
                     ++index) {
                    const RawEdge& edge = edges_[index];
                    if ((edge.flags & (kRawVoided | kRawUnknown |
                                       kRawInvalidEndpoint | kRawInvalidWeight)) ==
                        0 &&
                        !edge_content_equal(edges_[canonical], edge)) {
                        conflicting = true;
                        break;
                    }
                }
            }

            std::uint32_t rank = 0;
            for (std::size_t index = group_begin; index < group_end; ++index) {
                if (index > group_begin &&
                    !edge_content_equal(edges_[index - 1], edges_[index])) {
                    rank = 0;
                } else if (index > group_begin) {
                    ++rank;
                }
                occurrence_rank[index] = rank;
                group_occurrences[index] =
                    static_cast<std::uint32_t>(group_size);
            }

            if (group_size > 1) {
                result.stats_.duplicate_edge_records += group_size - 1;
            }

            for (std::size_t index = group_begin; index < group_end; ++index) {
                const RawEdge& edge = edges_[index];
                std::uint32_t mask = reasons[index];
                if (group_size > 1) {
                    mask |= edge_duplicate;
                }
                if ((edge.flags & kRawVoided) != 0) {
                    mask |= edge_voided;
                    ++result.stats_.voided_edge_records;
                }
                if (self_loop) {
                    mask |= edge_self_loop;
                    ++result.stats_.self_loop_edges;
                }
                if ((edge.flags & kRawUnknown) != 0) {
                    mask |= edge_unknown_endpoint;
                    ++result.stats_.unknown_endpoint_edges;
                }
                if ((edge.flags & kRawInvalidEndpoint) != 0) {
                    mask |= edge_invalid_endpoint;
                    ++result.stats_.invalid_endpoint_edges;
                }
                if ((edge.flags & kRawInvalidWeight) != 0) {
                    mask |= edge_invalid_weight;
                }
                if (conflicting && index != canonical &&
                    (edge.flags & (kRawVoided | kRawUnknown |
                                   kRawInvalidEndpoint | kRawInvalidWeight)) ==
                        0) {
                    mask |= edge_conflicting_duplicate;
                }
                reasons[index] = mask;

                if (known) {
                    ++raw_incident[edge.from_point];
                    if (!self_loop) {
                        ++raw_incident[edge.to_point];
                    }
                    if ((edge.flags & kRawVoided) != 0) {
                        ++void_incident[edge.from_point];
                        if (!self_loop) {
                            ++void_incident[edge.to_point];
                        }
                    }
                    if (self_loop) {
                        ++self_loop_incident[edge.from_point];
                    }
                }
            }

            if (known && group_size > 1) {
                duplicate_incident[first.from_point] +=
                    static_cast<std::uint32_t>(group_size - 1);
                if (!self_loop) {
                    duplicate_incident[first.to_point] +=
                        static_cast<std::uint32_t>(group_size - 1);
                }
            }

            if (canonical != kInvalidIndex) {
                const RawEdge& edge = edges_[canonical];
                accepted_raw.push_back(static_cast<std::uint32_t>(canonical));
                ++accepted_incident[edge.from_point];
                ++accepted_incident[edge.to_point];
                const std::size_t from_account =
                    static_cast<std::size_t>(edge.from_point) * bands + edge.band;
                const std::size_t to_account =
                    static_cast<std::size_t>(edge.to_point) * bands + edge.band;
                diag[from_account] += edge.weight;
                diag[to_account] += edge.weight;
                rhs[from_account] -= edge.weight *
                                     static_cast<double>(edge.observation);
                rhs[to_account] += edge.weight *
                                   static_cast<double>(edge.observation);
            }

            group_begin = group_end;
        }

        result.stats_.accepted_edges = accepted_raw.size();

        std::vector<std::uint32_t> degree(n, 0);
        for (const std::uint32_t raw_index : accepted_raw) {
            const RawEdge& edge = edges_[raw_index];
            ++degree[edge.from_point];
            ++degree[edge.to_point];
        }

        if (options.mark_long_chain_ends && options.long_chain_threshold > 0) {
            DisjointSet sets(n);
            for (const std::uint32_t raw_index : accepted_raw) {
                const RawEdge& edge = edges_[raw_index];
                sets.unite(edge.from_point, edge.to_point);
            }
            std::vector<std::uint32_t> component_vertices(n, 0);
            std::vector<std::uint32_t> component_edges(n, 0);
            std::vector<std::uint32_t> component_max_degree(n, 0);
            for (std::size_t index = 0; index < n; ++index) {
                if (degree[index] == 0) {
                    continue;
                }
                const std::uint32_t root = sets.find(static_cast<std::uint32_t>(index));
                ++component_vertices[root];
                component_max_degree[root] =
                    std::max(component_max_degree[root], degree[index]);
            }
            for (const std::uint32_t raw_index : accepted_raw) {
                const RawEdge& edge = edges_[raw_index];
                ++component_edges[sets.find(edge.from_point)];
            }

            std::vector<std::uint8_t> chain_root(n, 0);
            for (std::size_t index = 0; index < n; ++index) {
                if (component_edges[index] < options.long_chain_threshold) {
                    continue;
                }
                if (component_max_degree[index] <= 2 &&
                    component_edges[index] + 1 == component_vertices[index]) {
                    chain_root[index] = 1;
                }
            }

            std::vector<std::uint32_t> incident_count(n, 0);
            for (const std::uint32_t raw_index : accepted_raw) {
                const RawEdge& edge = edges_[raw_index];
                ++incident_count[edge.from_point];
                ++incident_count[edge.to_point];
            }
            std::vector<std::uint32_t> incident_offsets(n + 1, 0);
            for (std::size_t index = 0; index < n; ++index) {
                incident_offsets[index + 1] =
                    incident_offsets[index] + incident_count[index];
            }
            std::vector<std::uint32_t> incident_edges(
                incident_offsets.back(), kInvalidIndex);
            std::vector<std::uint32_t> cursor(incident_offsets.begin(),
                                              incident_offsets.end() - 1);
            for (const std::uint32_t raw_index : accepted_raw) {
                const RawEdge& edge = edges_[raw_index];
                incident_edges[cursor[edge.from_point]++] = raw_index;
                incident_edges[cursor[edge.to_point]++] = raw_index;
            }

            for (std::size_t point = 0; point < n; ++point) {
                if (degree[point] != 1 || !chain_root[sets.find(
                                               static_cast<std::uint32_t>(point))]) {
                    continue;
                }
                for (std::uint32_t offset = incident_offsets[point];
                     offset < incident_offsets[point + 1]; ++offset) {
                    reasons[incident_edges[offset]] |= edge_long_chain_end;
                }
            }
        }

        for (std::size_t index = 0; index < edges_.size(); ++index) {
            if (reasons[index] == 0) {
                continue;
            }
            const RawEdge& edge = edges_[index];
            EdgeIssue issue;
            if (is_known(edge)) {
                issue.from = result.points_[edge.from_point].id;
                issue.to = result.points_[edge.to_point].id;
            } else {
                issue.from = names_[edge.from_name];
                issue.to = names_[edge.to_name];
            }
            issue.band = result.bands_[edge.band];
            issue.observation = edge.observation;
            issue.weight = edge.weight;
            issue.voided = (edge.flags & kRawVoided) != 0;
            issue.reasons = reasons[index];
            issue.occurrence_rank = occurrence_rank[index];
            issue.group_occurrences = group_occurrences[index];
            result.retest_edges_.push_back(std::move(issue));
        }
        result.stats_.retest_edges = result.retest_edges_.size();

        std::vector<std::uint32_t> band_counts(n * bands, 0);
        for (const std::uint32_t raw_index : accepted_raw) {
            const RawEdge& edge = edges_[raw_index];
            ++band_counts[static_cast<std::size_t>(edge.from_point) * bands +
                          edge.band];
            ++band_counts[static_cast<std::size_t>(edge.to_point) * bands +
                          edge.band];
        }
        for (std::size_t point = 0; point < n; ++point) {
            for (std::size_t band = 0; band < bands; ++band) {
                if (diag[point * bands + band] != 0.0) {
                    ++band_counts[point * bands + band];
                }
            }
        }

        const std::size_t stride = bands + 1;
        result.band_offsets_.resize(n * stride, 0);
        result.row_offsets_.resize(n + 1, 0);
        std::uint64_t total_nonzeros = 0;
        for (std::size_t point = 0; point < n; ++point) {
            const std::size_t base = point * stride;
            result.row_offsets_[point] = total_nonzeros;
            for (std::size_t band = 0; band < bands; ++band) {
                result.band_offsets_[base + band] = total_nonzeros;
                total_nonzeros += band_counts[point * bands + band];
            }
            result.band_offsets_[base + bands] = total_nonzeros;
        }
        result.row_offsets_[n] = total_nonzeros;
        result.stats_.csr_nonzeros = total_nonzeros;

        result.entries_.resize(total_nonzeros);
        std::vector<std::uint64_t> cursor = result.band_offsets_;
        for (std::size_t point = 0; point < n; ++point) {
            const std::size_t base = point * stride;
            for (std::size_t band = 0; band < bands; ++band) {
                const double value = diag[point * bands + band];
                if (value != 0.0) {
                    result.entries_[cursor[base + band]++] =
                        CsrEntry{static_cast<std::uint16_t>(band),
                                 static_cast<std::uint32_t>(point), value};
                }
            }
        }
        for (const std::uint32_t raw_index : accepted_raw) {
            const RawEdge& edge = edges_[raw_index];
            const std::size_t from_base =
                static_cast<std::size_t>(edge.from_point) * stride;
            const std::size_t to_base =
                static_cast<std::size_t>(edge.to_point) * stride;
            result.entries_[cursor[from_base + edge.band]++] =
                CsrEntry{static_cast<std::uint16_t>(edge.band), edge.to_point,
                         -edge.weight};
            result.entries_[cursor[to_base + edge.band]++] =
                CsrEntry{static_cast<std::uint16_t>(edge.band), edge.from_point,
                         -edge.weight};
        }

        for (std::size_t point = 0; point < n; ++point) {
            const std::size_t base = point * stride;
            for (std::size_t band = 0; band < bands; ++band) {
                const std::uint64_t begin = result.band_offsets_[base + band];
                const std::uint64_t end = result.band_offsets_[base + band + 1];
                std::sort(result.entries_.begin() +
                              static_cast<std::ptrdiff_t>(begin),
                          result.entries_.begin() +
                              static_cast<std::ptrdiff_t>(end),
                          [](const CsrEntry& left, const CsrEntry& right) {
                              return left.col < right.col;
                          });
            }
        }

        for (std::size_t point = 0; point < n; ++point) {
            PointOutcome& out = result.points_[point];
            out.raw_incident_edges = raw_incident[point];
            out.accepted_incident_edges = accepted_incident[point];
            out.void_incident_edges = void_incident[point];
            out.self_loop_incident_edges = self_loop_incident[point];
            out.duplicate_incident_edges = duplicate_incident[point];

            if (!out.source_valid) {
                out.reason = PointReason::invalid_flag;
            } else if (accepted_incident[point] > 0) {
                out.reason = PointReason::accepted;
                out.accepted = true;
            } else if (raw_incident[point] == 0) {
                out.reason = PointReason::isolated;
            } else if (self_loop_incident[point] == raw_incident[point]) {
                out.reason = PointReason::self_loop_only;
            } else if (void_incident[point] == raw_incident[point]) {
                out.reason = PointReason::all_edges_void;
            } else {
                out.reason = PointReason::no_accepted_edge;
            }

            for (std::size_t band = 0; band < bands; ++band) {
                BandAccount& item = result.account(point, band);
                item.normal_diag = diag[point * bands + band];
                item.normal_rhs = rhs[point * bands + band];
            }
        }

        edges_.clear();
        edges_.shrink_to_fit();
        names_.clear();
        names_.shrink_to_fit();
        name_ids_.clear();
        band_labels_.clear();
        band_ids_.clear();
        points_.clear();
        points_.shrink_to_fit();

        if (!result.recompute()) {
            throw std::runtime_error("failed to compute point corrections");
        }
        return result;
    }

    std::vector<PointInput> points_;
    std::vector<RawEdge> edges_;
    std::vector<std::string> names_;
    std::unordered_map<std::string, std::uint32_t> name_ids_;
    std::vector<std::string> band_labels_;
    std::unordered_map<std::string, std::uint32_t> band_ids_;
};

NetworkKernel::NetworkKernel() : impl_(new Impl()) {}
NetworkKernel::NetworkKernel(NetworkKernel&&) noexcept = default;
NetworkKernel& NetworkKernel::operator=(NetworkKernel&&) noexcept = default;
NetworkKernel::~NetworkKernel() { delete impl_; }

void NetworkKernel::clear() { impl_->clear(); }

void NetworkKernel::reserve(std::size_t point_count, std::size_t edge_count) {
    impl_->points_.reserve(point_count);
    impl_->edges_.reserve(edge_count);
    impl_->names_.reserve(point_count + point_count / 4 + 16);
    impl_->name_ids_.reserve(point_count * 2 + 16);
}

void NetworkKernel::add_point(PointInput point) {
    const std::uint32_t name = impl_->intern_name(point.id);
    (void)name;
    impl_->points_.push_back(std::move(point));
}

void NetworkKernel::add_points(std::span<const PointInput> points) {
    for (const PointInput& point : points) {
        add_point(point);
    }
}

void NetworkKernel::add_edge(EdgeInput edge) {
    RawEdge raw;
    raw.from_name = impl_->intern_name(edge.from);
    raw.to_name = impl_->intern_name(edge.to);
    raw.band = impl_->intern_band(edge.band);
    raw.observation = edge.observation;
    raw.weight = edge.weight;
    if (edge.voided) {
        raw.flags |= kRawVoided;
    }
    impl_->edges_.push_back(raw);
}

void NetworkKernel::add_edges(std::span<const EdgeInput> edges) {
    for (const EdgeInput& edge : edges) {
        add_edge(edge);
    }
}

void NetworkKernel::shuffle_submission_order(std::uint64_t seed) {
    std::mt19937_64 generator(seed);
    std::shuffle(impl_->edges_.begin(), impl_->edges_.end(), generator);
    std::shuffle(impl_->points_.begin(), impl_->points_.end(), generator);
}

Result NetworkKernel::build(const BuildOptions& options) {
    return impl_->build(options);
}

std::size_t NetworkKernel::point_input_count() const noexcept {
    return impl_->points_.size();
}

std::size_t NetworkKernel::edge_input_count() const noexcept {
    return impl_->edges_.size();
}

}  // namespace gsb::network
