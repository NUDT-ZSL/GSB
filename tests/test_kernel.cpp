#include "ivk/kernel.hpp"
#include "ivk/parser.hpp"
#include "ivk/reconcile.hpp"
#include "ivk/util.hpp"

#include <cstdlib>
#include <cmath>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <string>
#include <vector>

namespace {

int g_checks = 0;
int g_failures = 0;

#define CHECK(...)                                                               \
    do {                                                                         \
        ++g_checks;                                                              \
        if (!(__VA_ARGS__)) {                                                    \
            ++g_failures;                                                        \
            std::cerr << "CHECK FAILED " << __FILE__ << ':' << __LINE__ << "  "  \
                      << #__VA_ARGS__ << '\n';                                     \
        }                                                                        \
    } while (0)

ivk::SampleRecord make_sample(
    const std::string& id,
    const std::string& group,
    const std::vector<std::pair<std::int64_t, std::int64_t>>& sites) {
    ivk::SampleRecord sample;
    sample.sample_id = id;
    sample.group_label = group;
    sample.labels.push_back(group);
    for (const auto& [position, depth] : sites) {
        sample.positions.push_back(position);
        sample.depths.push_back(depth);
    }
    return sample;
}

ivk::IntervalDeclaration make_interval(const std::string& id,
                                       std::int64_t start,
                                       std::int64_t end,
                                       std::size_t row) {
    ivk::IntervalDeclaration interval;
    interval.row_index = row;
    interval.interval_id = id;
    interval.declaration_uid = id + "#" + std::to_string(row + 1);
    interval.start = start;
    interval.end = end;
    interval.target_labels.push_back("G");
    return interval;
}

std::vector<std::string> selected_ids(const ivk::IntervalResult& interval,
                                      std::size_t view,
                                      const std::vector<ivk::SampleRecord>& samples) {
    std::vector<std::string> ids;
    for (std::uint32_t index : interval.selected_indices[view]) {
        ids.push_back(samples[index].sample_id);
    }
    return ids;
}

bool equals_ids(const std::vector<std::string>& actual,
                const std::vector<std::string>& expected) {
    return actual == expected;
}

std::vector<ivk::IntervalDeclaration> endpoint_panel(bool with_duplicate) {
    std::vector<ivk::IntervalDeclaration> panel;
    panel.push_back(make_interval("A", 10, 20, panel.size()));
    panel.push_back(make_interval("B", 20, 30, panel.size()));
    panel.push_back(make_interval("C", 30, 40, panel.size()));
    panel.push_back(make_interval("D", 40, 50, panel.size()));
    panel.push_back(make_interval("E", 50, 60, panel.size()));
    if (with_duplicate) {
        ivk::IntervalDeclaration duplicate = panel[1];
        duplicate.row_index = panel.size();
        duplicate.declaration_uid = "B#duplicate";
        panel.push_back(duplicate);
    }
    return panel;
}

void test_endpoints_and_duplicates() {
    std::vector<ivk::SampleRecord> samples = {
        make_sample("S10", "G", {{10, 10}}),
        make_sample("S15", "G", {{15, 10}}),
        make_sample("S20", "G", {{20, 10}}),
        make_sample("S30", "G", {{30, 10}}),
        make_sample("S40", "G", {{40, 10}}),
        make_sample("S50", "G", {{50, 10}}),
        make_sample("S_ZERO", "G", {}),
    };
    std::vector<ivk::IntervalDeclaration> panel = endpoint_panel(true);
    std::vector<ivk::ViewSpec> views = ivk::make_depth_views({10});
    ivk::BatchResult result = ivk::process_batch(samples, panel, views);

    CHECK(result.sample_count == 7);
    CHECK(result.intervals.size() == 6);
    CHECK(result.duplicate_declaration_rows == 1);

    CHECK(equals_ids(selected_ids(result.intervals[0], 0, samples),
                     {"S10", "S15"}));
    CHECK(equals_ids(selected_ids(result.intervals[1], 0, samples), {"S20"}));
    CHECK(equals_ids(selected_ids(result.intervals[2], 0, samples), {"S30"}));
    CHECK(equals_ids(selected_ids(result.intervals[3], 0, samples), {"S40"}));
    CHECK(equals_ids(selected_ids(result.intervals[4], 0, samples), {"S50"}));
    CHECK(equals_ids(selected_ids(result.intervals[5], 0, samples), {"S20"}));

    CHECK(result.intervals[0].packed_masks[0][0] == 0x03);
    CHECK(result.intervals[1].packed_masks[0][0] == 0x04);
    CHECK(result.intervals[5].packed_masks[0][0] == 0x04);
    CHECK(result.intervals[6 - 1].coverage[0].covered_sites == 1);
    CHECK(result.intervals[5].coverage[0].depth_sum == 10);
    CHECK(result.intervals[1].coverage[1].selected_samples == 1);
    CHECK(result.intervals[1].coverage[1].covered_sites == 1);

    std::uint64_t coordinate_site_rows = 0;
    std::uint64_t coordinate_selected_rows = 0;
    for (const auto& interval : result.intervals) {
        coordinate_site_rows += interval.coverage[0].covered_sites;
        coordinate_selected_rows += interval.coverage[0].selected_samples;
        CHECK(interval.packed_masks[0].size() == 1);
        CHECK(interval.packed_masks[0][0] != 0xff ||
              interval.declaration->interval_id == "A");
    }
    CHECK(coordinate_site_rows == 7);
    CHECK(coordinate_selected_rows == 7);

    for (const auto& interval : result.intervals) {
        for (std::size_t view = 0; view < views.size(); ++view) {
            CHECK(std::isfinite(interval.coverage[view].mean_depth));
        }
    }
}

void test_depth_equality_and_mask_offsets() {
    std::vector<ivk::SampleRecord> samples = {
        make_sample("MULTI", "G", {{10, 8}, {20, 24}, {30, 1}}),
        make_sample("LOW", "G", {{10, 7}}),
    };
    std::vector<ivk::IntervalDeclaration> panel;
    panel.push_back(make_interval("WIDE", 0, 100, 0));
    std::vector<ivk::ViewSpec> views = ivk::make_depth_views({8, 24});
    ivk::BatchResult result = ivk::process_batch(samples, panel, views);

    const auto& interval = result.intervals[0];
    CHECK(views.size() == 3);
    CHECK(interval.selected_indices[0] == std::vector<std::uint32_t>{0, 1});
    CHECK(interval.coverage[0].covered_sites == 4);
    CHECK(interval.coverage[0].depth_sum == 40);
    CHECK(interval.packed_masks[0][0] == 0x03);

    CHECK(interval.selected_indices[1] == std::vector<std::uint32_t>{0});
    CHECK(interval.coverage[1].selected_samples == 1);
    CHECK(interval.coverage[1].covered_sites == 2);
    CHECK(interval.coverage[1].depth_sum == 32);
    CHECK(interval.packed_masks[1][0] == 0x01);

    CHECK(interval.selected_indices[2] == std::vector<std::uint32_t>{0});
    CHECK(interval.coverage[2].covered_sites == 1);
    CHECK(interval.coverage[2].depth_sum == 24);
    CHECK(interval.packed_masks[2][0] == 0x01);
}

void test_panel_order_independence() {
    std::vector<ivk::SampleRecord> samples = {
        make_sample("S10", "G", {{10, 10}}),
        make_sample("S15", "G", {{15, 10}}),
        make_sample("S20", "G", {{20, 10}}),
        make_sample("S30", "G", {{30, 10}}),
    };
    std::vector<ivk::IntervalDeclaration> forward = endpoint_panel(false);
    forward.resize(4);  // A..D; E is not needed for this sample set
    std::vector<ivk::IntervalDeclaration> reversed = forward;
    std::reverse(reversed.begin(), reversed.end());
    for (std::size_t i = 0; i < reversed.size(); ++i) {
        reversed[i].row_index = i;
        reversed[i].declaration_uid =
            reversed[i].interval_id + "#rev" + std::to_string(i + 1);
    }
    std::vector<ivk::ViewSpec> views = ivk::make_depth_views({10});
    ivk::BatchResult first = ivk::process_batch(samples, forward, views);
    ivk::BatchResult second = ivk::process_batch(samples, reversed, views);

    for (const std::string id : {"A", "B", "C", "D"}) {
        const ivk::IntervalResult* left = nullptr;
        const ivk::IntervalResult* right = nullptr;
        for (const auto& interval : first.intervals) {
            if (interval.declaration->interval_id == id) left = &interval;
        }
        for (const auto& interval : second.intervals) {
            if (interval.declaration->interval_id == id) right = &interval;
        }
        CHECK(left != nullptr);
        CHECK(right != nullptr);
        if (left && right) {
            CHECK(selected_ids(*left, 0, samples) ==
                  selected_ids(*right, 0, samples));
            CHECK(left->packed_masks[0] == right->packed_masks[0]);
        }
    }
}

void test_parser_and_reconcile() {
    const std::string sample_text =
        "# comment\n"
        "S1\tG1\t2\t10,20\t3,4\tG1;tag\n"
        "S2\tG2\t0\t-\t-\n";
    std::vector<ivk::SampleRecord> samples =
        ivk::parse_samples_text(sample_text, "unit-samples");
    CHECK(samples.size() == 2);
    CHECK(samples[0].sample_id == "S1");
    CHECK(samples[0].positions == std::vector<std::int64_t>{10, 20});
    CHECK(samples[0].depths == std::vector<std::int64_t>{3, 4});
    CHECK(samples[0].labels.size() == 2);
    CHECK(samples[1].positions.empty());

    const std::string interval_text = "I1\t10\t30\tG1;G2\n";
    std::vector<ivk::IntervalDeclaration> intervals =
        ivk::parse_intervals_text(interval_text, "unit-intervals");
    CHECK(intervals.size() == 1);
    CHECK(intervals[0].row_index == 0);
    CHECK(intervals[0].target_labels.size() == 2);

    const std::filesystem::path directory =
        std::filesystem::temp_directory_path() / "ivk_unit_reconcile";
    std::filesystem::create_directories(directory);
    const std::string selection_path = (directory / "selection.tsv").string();
    const std::string coverage_path = (directory / "coverage.tsv").string();
    const std::string mismatch_path = (directory / "mismatches.jsonl").string();

    std::ofstream selection(selection_path);
    selection << "declaration_index\tview\tinterval_id\tselected_ids\tmask_hex\n";
    selection << "0\tcoordinate\tI1\tS1\t01\n";
    selection.close();
    std::ofstream coverage(coverage_path);
    coverage << "declaration_index\tview\tselected_samples\tcovered_sites\tdepth_sum\tmean_depth\n";
    coverage << "0\tcoordinate\t1\t2\t7\t3.5\n";
    coverage.close();

    std::vector<ivk::ViewSpec> views = ivk::make_depth_views({});
    CHECK(views.size() == 1);
    ivk::BatchResult result = ivk::process_batch(samples, intervals, views);
    ivk::ReconcileOptions options;
    options.selection_reference_path = selection_path;
    options.coverage_reference_path = coverage_path;
    options.mismatch_output_path = mismatch_path;
    ivk::ReconcileReport report =
        ivk::reconcile_against_reference(result, samples, options);
    CHECK(report.mismatch_count == 0);
    CHECK(report.ok);
    std::filesystem::remove_all(directory);
}

}  // namespace

int main() {
    test_endpoints_and_duplicates();
    test_depth_equality_and_mask_offsets();
    test_panel_order_independence();
    test_parser_and_reconcile();
    std::cout << "interval-tests: " << g_checks << " checks, " << g_failures
              << " failures\n";
    return g_failures == 0 ? 0 : 1;
}
