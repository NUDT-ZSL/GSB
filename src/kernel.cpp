#include "ivk/kernel.hpp"
#include "ivk/util.hpp"

#include <algorithm>
#include <cstdint>
#include <thread>
#include <unordered_set>
#include <vector>

namespace ivk {

namespace {

struct SweepEvent {
    std::int64_t coordinate;
    int kind;  // 0 = right-end removal, 1 = left-end addition
    std::size_t declaration;
};

constexpr int kRemoveEvent = 0;
constexpr int kAddEvent = 1;

struct CoordinateIndex {
    std::vector<std::int64_t> cuts;
    std::vector<std::vector<int>> active_at_cut;
};

struct ViewAccumulator {
    std::vector<std::vector<std::uint8_t>> masks;
    std::vector<std::vector<std::uint32_t>> selected;
    std::vector<std::uint64_t> site_counts;
    std::vector<std::uint64_t> depth_sums;
};

struct BatchAccumulator {
    std::vector<ViewAccumulator> views;
};

struct SiteRangeStats {
    std::uint64_t site_count = 0;
    std::int64_t best_depth = 0;
};

bool target_contains(const std::vector<std::string>& targets,
                     const std::string& label) {
    return std::find(targets.begin(), targets.end(), label) != targets.end();
}

std::vector<std::string> unique_labels(const std::vector<std::string>& labels) {
    std::vector<std::string> result;
    result.reserve(labels.size());
    for (const std::string& label : labels) {
        if (!target_contains(result, label)) {
            result.push_back(label);
        }
    }
    return result;
}

CoordinateIndex build_coordinate_index(
    const std::vector<IntervalDeclaration>& intervals) {
    CoordinateIndex index;
    std::vector<SweepEvent> events;
    events.reserve(intervals.size() * 2);
    index.cuts.reserve(intervals.size() * 2);

    for (const IntervalDeclaration& interval : intervals) {
        index.cuts.push_back(interval.start);
        index.cuts.push_back(interval.end);
        events.push_back({interval.start, kAddEvent, interval.row_index});
        events.push_back({interval.end, kRemoveEvent, interval.row_index});
    }

    std::sort(index.cuts.begin(), index.cuts.end());
    index.cuts.erase(std::unique(index.cuts.begin(), index.cuts.end()),
                     index.cuts.end());
    std::sort(events.begin(), events.end(),
              [](const SweepEvent& left, const SweepEvent& right) {
                  if (left.coordinate != right.coordinate) {
                      return left.coordinate < right.coordinate;
                  }
                  if (left.kind != right.kind) {
                      return left.kind < right.kind;
                  }
                  return left.declaration < right.declaration;
              });

    index.active_at_cut.resize(index.cuts.size());
    std::vector<int> active;
    active.reserve(intervals.size());
    std::size_t event_pointer = 0;
    for (std::size_t cut_index = 0; cut_index < index.cuts.size();
         ++cut_index) {
        const std::int64_t coordinate = index.cuts[cut_index];
        while (event_pointer < events.size() &&
               events[event_pointer].coordinate == coordinate) {
            const SweepEvent& event = events[event_pointer];
            if (event.kind == kAddEvent) {
                active.push_back(static_cast<int>(event.declaration));
            } else {
                for (auto it = active.begin(); it != active.end(); ++it) {
                    if (*it == static_cast<int>(event.declaration)) {
                        *it = active.back();
                        active.pop_back();
                        break;
                    }
                }
            }
            ++event_pointer;
        }
        index.active_at_cut[cut_index] = active;
    }
    return index;
}

const std::vector<int>& active_intervals_at_cut(const CoordinateIndex& index,
                                               std::size_t upper_bound_index) {
    static const std::vector<int> empty;
    if (upper_bound_index == 0) {
        return empty;
    }
    return index.active_at_cut[upper_bound_index - 1];
}

BatchAccumulator make_accumulator(std::size_t view_count,
                                  std::size_t declaration_count,
                                  std::size_t mask_byte_count) {
    BatchAccumulator accumulator;
    accumulator.views.resize(view_count);
    for (ViewAccumulator& view : accumulator.views) {
        view.masks.assign(
            declaration_count, std::vector<std::uint8_t>(mask_byte_count, 0));
        view.selected.resize(declaration_count);
        view.site_counts.assign(declaration_count, 0);
        view.depth_sums.assign(declaration_count, 0);
    }
    return accumulator;
}

void sweep_sample_range(const std::vector<SampleRecord>& samples,
                         const CoordinateIndex& coordinate_index,
                         const std::vector<ViewSpec>& views,
                         std::uint32_t begin_sample,
                         std::uint32_t end_sample,
                         BatchAccumulator& accumulator) {
    for (std::uint32_t sample_index = begin_sample;
         sample_index < end_sample; ++sample_index) {
        const SampleRecord& sample = samples[sample_index];
        std::size_t cut_upper = 0;
        if (!sample.positions.empty()) {
            cut_upper = static_cast<std::size_t>(
                std::upper_bound(coordinate_index.cuts.begin(),
                                 coordinate_index.cuts.end(),
                                 sample.positions[0]) -
                coordinate_index.cuts.begin());
        }

        for (std::size_t site_index = 0; site_index < sample.positions.size();
             ++site_index) {
            const std::int64_t position = sample.positions[site_index];
            const std::int64_t depth =
                site_index < sample.depths.size() ? sample.depths[site_index] : 0;

            if (site_index > 0) {
                while (cut_upper < coordinate_index.cuts.size() &&
                       coordinate_index.cuts[cut_upper] <= position) {
                    ++cut_upper;
                }
            }
            const std::vector<int>& active =
                active_intervals_at_cut(coordinate_index, cut_upper);

            for (int active_declaration : active) {
                const std::size_t declaration =
                    static_cast<std::size_t>(active_declaration);
                for (std::size_t view_index = 0; view_index < views.size();
                     ++view_index) {
                    const ViewSpec& view = views[view_index];
                    const bool passes_depth =
                        view.kind == ViewKind::CoordinateMembership ||
                        depth >= view.min_depth;
                    if (!passes_depth) {
                        continue;
                    }

                    std::uint8_t& mask_byte =
                        accumulator.views[view_index].masks[declaration]
                                          [sample_index >> 3];
                    const std::uint8_t bit =
                        static_cast<std::uint8_t>(1U << (sample_index & 7U));
                    if ((mask_byte & bit) == 0) {
                        mask_byte |= bit;
                        accumulator.views[view_index]
                            .selected[declaration]
                            .push_back(sample_index);
                    }
                    ++accumulator.views[view_index].site_counts[declaration];
                    accumulator.views[view_index].depth_sums[declaration] +=
                        static_cast<std::uint64_t>(depth);
                }
            }
        }
    }
}

SiteRangeStats scan_site_range(const SampleRecord& sample,
                               std::int64_t start,
                               std::int64_t end) {
    SiteRangeStats stats;
    const auto begin = std::lower_bound(sample.positions.begin(),
                                         sample.positions.end(), start);
    const auto finish = std::lower_bound(sample.positions.begin(),
                                         sample.positions.end(), end);
    for (auto it = begin; it != finish; ++it) {
        const std::size_t index =
            static_cast<std::size_t>(it - sample.positions.begin());
        ++stats.site_count;
        if (index < sample.depths.size()) {
            stats.best_depth = std::max(stats.best_depth, sample.depths[index]);
        }
    }
    return stats;
}

void build_gap_report_for_view(GapReport& gap,
                               const IntervalDeclaration& declaration,
                               const ViewSpec& view,
                               const std::vector<std::uint32_t>& selected_indices,
                               const std::vector<std::uint8_t>& packed_mask,
                               const std::vector<SampleRecord>& samples) {
    gap.view_name = view.name;
    gap.view_kind = view.kind;
    gap.min_depth = view.min_depth;

    const std::vector<std::string> targets =
        unique_labels(declaration.target_labels);
    std::vector<bool> satisfied(targets.size(), false);
    for (std::uint32_t sample_index : selected_indices) {
        const SampleRecord& sample = samples[sample_index];
        for (std::size_t target_index = 0; target_index < targets.size();
             ++target_index) {
            if (util::label_matches(sample, targets[target_index])) {
                satisfied[target_index] = true;
            }
        }
    }
    for (std::size_t target_index = 0; target_index < targets.size();
         ++target_index) {
        if (!satisfied[target_index]) {
            gap.missing_labels.push_back(targets[target_index]);
        }
    }
    gap.fulfilled = gap.missing_labels.empty();
    if (gap.fulfilled) {
        return;
    }

    for (std::uint32_t sample_index = 0;
         sample_index < samples.size(); ++sample_index) {
        const SampleRecord& sample = samples[sample_index];
        std::vector<std::string> matched;
        for (const std::string& label : gap.missing_labels) {
            if (util::label_matches(sample, label)) {
                matched.push_back(label);
            }
        }
        if (matched.empty()) {
            continue;
        }

        const SiteRangeStats range_stats =
            scan_site_range(sample, declaration.start, declaration.end);
        GapCandidate candidate;
        candidate.sample_index = sample_index;
        candidate.sample_id = sample.sample_id;
        candidate.group_label = sample.group_label;
        candidate.matched_labels = std::move(matched);
        candidate.inside_interval = range_stats.site_count > 0;
        candidate.overlapping_sites = range_stats.site_count;
        candidate.best_depth = range_stats.best_depth;
        const std::uint8_t mask_bit =
            packed_mask[sample_index >> 3] &
            static_cast<std::uint8_t>(1U << (sample_index & 7U));
        candidate.selected_in_view = mask_bit != 0;

        if (!candidate.inside_interval) {
            candidate.recommendation =
                "candidate-label-sample-outside-interval;widen-or-review-panel";
        } else if (view.kind == ViewKind::DepthAtLeast &&
                   candidate.best_depth < view.min_depth) {
            candidate.recommendation =
                "inside-interval-but-below-depth-gate;lower-threshold-or-resequence";
        } else if (!candidate.selected_in_view) {
            candidate.recommendation =
                "inside-interval-not-selected;inspect-mask-and-offset";
        } else {
            candidate.recommendation =
                "already-selected-for-another-target-check-label-mapping";
        }
        gap.candidates.push_back(std::move(candidate));
    }
    gap.gap_sample_count =
        static_cast<std::uint64_t>(gap.candidates.size());
}

void finalize_interval(std::size_t declaration_index,
                       std::vector<BatchAccumulator>& workers,
                       unsigned worker_count,
                       const std::vector<SampleRecord>& samples,
                       const std::vector<IntervalDeclaration>& intervals,
                       const std::vector<ViewSpec>& views,
                       std::size_t mask_byte_count,
                       BatchResult& result) {
    IntervalResult& output = result.intervals[declaration_index];
    const IntervalDeclaration& declaration = intervals[declaration_index];
    output.declaration = &declaration;
    output.selected_indices.resize(views.size());
    output.packed_masks.resize(views.size());
    output.coverage.resize(views.size());
    output.gaps.resize(views.size());

    for (std::size_t view_index = 0; view_index < views.size();
         ++view_index) {
        CoverageLedger& ledger = output.coverage[view_index];
        std::uint64_t site_count = 0;
        std::uint64_t depth_sum = 0;

        if (worker_count == 1) {
            ViewAccumulator& source = workers[0].views[view_index];
            output.selected_indices[view_index] =
                std::move(source.selected[declaration_index]);
            output.packed_masks[view_index] =
                std::move(source.masks[declaration_index]);
            site_count = source.site_counts[declaration_index];
            depth_sum = source.depth_sums[declaration_index];
        } else {
            output.packed_masks[view_index].assign(mask_byte_count, 0);
            std::size_t selected_total = 0;
            for (const BatchAccumulator& worker : workers) {
                selected_total +=
                    worker.views[view_index].selected[declaration_index].size();
            }
            output.selected_indices[view_index].reserve(selected_total);
            for (const BatchAccumulator& worker : workers) {
                const ViewAccumulator& source = worker.views[view_index];
                for (std::size_t byte = 0; byte < mask_byte_count; ++byte) {
                    output.packed_masks[view_index][byte] |=
                        source.masks[declaration_index][byte];
                }
                const auto& chunk_selected =
                    source.selected[declaration_index];
                output.selected_indices[view_index].insert(
                    output.selected_indices[view_index].end(),
                    chunk_selected.begin(), chunk_selected.end());
                site_count += source.site_counts[declaration_index];
                depth_sum += source.depth_sums[declaration_index];
            }
        }

        ledger.selected_samples = static_cast<std::uint64_t>(
            output.selected_indices[view_index].size());
        ledger.covered_sites = site_count;
        ledger.depth_sum = depth_sum;
        ledger.mean_depth = ledger.covered_sites == 0
                                ? 0.0
                                : static_cast<double>(ledger.depth_sum) /
                                      static_cast<double>(ledger.covered_sites);
        build_gap_report_for_view(
            output.gaps[view_index], declaration, views[view_index],
            output.selected_indices[view_index], output.packed_masks[view_index],
            samples);
    }
}

std::uint64_t count_duplicate_declarations(
    const std::vector<IntervalDeclaration>& intervals) {
    std::unordered_set<std::string> keys;
    keys.reserve(intervals.size() * 2 + 1);
    std::uint64_t duplicates = 0;
    for (const IntervalDeclaration& interval : intervals) {
        std::string targets;
        for (const std::string& label : interval.target_labels) {
            targets += label;
            targets.push_back(';');
        }
        const std::string key =
            interval.interval_id + '\0' + std::to_string(interval.start) + '\0' +
            std::to_string(interval.end) + '\0' + targets;
        if (!keys.insert(key).second) {
            ++duplicates;
        }
    }
    return duplicates;
}

}  // namespace

BatchResult process_batch(const std::vector<SampleRecord>& samples,
                          const std::vector<IntervalDeclaration>& intervals,
                          const std::vector<ViewSpec>& views) {
    return process_batch_parallel(samples, intervals, views, 1);
}

BatchResult process_batch_parallel(
    const std::vector<SampleRecord>& samples,
    const std::vector<IntervalDeclaration>& intervals,
    const std::vector<ViewSpec>& views,
    unsigned requested_threads) {
    BatchResult result;
    result.sample_count = samples.size();
    result.views = views;
    result.intervals.resize(intervals.size());
    result.duplicate_declaration_rows = count_duplicate_declarations(intervals);

    const CoordinateIndex coordinate_index = build_coordinate_index(intervals);
    const std::size_t sample_count = samples.size();
    const std::size_t declaration_count = intervals.size();
    const std::size_t mask_byte_count = (sample_count + 7) / 8;
    const std::size_t view_count = views.size();

    unsigned worker_count = requested_threads == 0 ? 1u : requested_threads;
    worker_count = std::min<unsigned>(
        worker_count,
        static_cast<unsigned>(std::max<std::size_t>(1, sample_count)));

    std::vector<BatchAccumulator> workers;
    workers.reserve(worker_count);
    for (unsigned worker = 0; worker < worker_count; ++worker) {
        workers.push_back(
            make_accumulator(view_count, declaration_count, mask_byte_count));
    }

    const std::size_t sample_chunk =
        (sample_count + worker_count - 1) / worker_count;
    std::vector<std::thread> sample_threads;
    sample_threads.reserve(worker_count);
    for (unsigned worker = 0; worker < worker_count; ++worker) {
        const std::uint32_t begin = static_cast<std::uint32_t>(
            std::min<std::size_t>(sample_count,
                                  static_cast<std::size_t>(worker) * sample_chunk));
        const std::uint32_t end = static_cast<std::uint32_t>(
            std::min<std::size_t>(
                sample_count,
                (static_cast<std::size_t>(worker) + 1) * sample_chunk));
        if (begin >= end) {
            continue;
        }
        if (worker_count == 1) {
            sweep_sample_range(samples, coordinate_index, views, begin, end,
                               workers[worker]);
        } else {
            sample_threads.emplace_back([&, worker, begin, end]() {
                sweep_sample_range(samples, coordinate_index, views, begin, end,
                                   workers[worker]);
            });
        }
    }
    for (std::thread& thread : sample_threads) {
        thread.join();
    }

    std::vector<std::thread> final_threads;
    final_threads.reserve(worker_count);
    const std::size_t interval_chunk =
        (declaration_count + worker_count - 1) / worker_count;
    for (unsigned worker = 0; worker < worker_count; ++worker) {
        const std::size_t begin = std::min<std::size_t>(
            declaration_count,
            static_cast<std::size_t>(worker) * interval_chunk);
        const std::size_t end = std::min<std::size_t>(
            declaration_count,
            (static_cast<std::size_t>(worker) + 1) * interval_chunk);
        if (begin >= end) {
            continue;
        }
        auto finalize_range = [&, begin, end]() {
            for (std::size_t declaration_index = begin;
                 declaration_index < end; ++declaration_index) {
                finalize_interval(
                    declaration_index, workers, worker_count, samples,
                    intervals, views, mask_byte_count, result);
            }
        };
        if (worker_count == 1) {
            finalize_range();
        } else {
            final_threads.emplace_back(std::move(finalize_range));
        }
    }
    for (std::thread& thread : final_threads) {
        thread.join();
    }
    return result;
}

}  // namespace ivk
