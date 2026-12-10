#include "ivk/reconcile.hpp"
#include "ivk/kernel.hpp"
#include "ivk/util.hpp"

#include <fstream>
#include <map>
#include <set>
#include <unordered_set>

namespace ivk {

namespace {

struct SelectionReferenceRow {
    std::size_t declaration_index = 0;
    std::string view;
    std::string interval_id;
    std::vector<std::string> sample_ids;
    std::vector<std::uint8_t> mask;
    bool has_mask = false;
    bool has_offsets = false;
    std::int64_t byte_offset = 0;
    std::int64_t bit_offset = 0;
};

struct CoverageReferenceRow {
    std::size_t declaration_index = 0;
    std::string view;
    std::uint64_t selected_samples = 0;
    std::uint64_t covered_sites = 0;
    std::uint64_t depth_sum = 0;
    double mean_depth = 0.0;
    bool has_mean = false;
};

std::string normalize_view_name(const std::string& raw) {
    std::string view = util::trim_copy(raw);
    if (view == "coordinate" || view == "coordinate_membership") {
        return "coordinate";
    }
    if (view.rfind("depth_ge_", 0) == 0) {
        return view;
    }
    if (view.empty()) {
        return view;
    }
    std::int64_t value = 0;
    const char* begin = view.data();
    const char* end = view.data() + view.size();
    auto [ptr, error] = std::from_chars(begin, end, value);
    if (error == std::errc() && ptr == end) {
        return "depth_ge_" + std::to_string(value);
    }
    return view;
}

std::vector<std::string> parse_id_list(const std::string& value) {
    std::vector<std::string> ids;
    for (const std::string& item : util::split_delimited(value, ',')) {
        std::string id = util::trim_copy(item);
        if (!id.empty() && id != "-" && id != "[]") {
            ids.push_back(id);
        }
    }
    return ids;
}

std::uint64_t parse_u64(const std::string& value, const std::string& context) {
    const std::string text = util::trim_copy(value);
    if (text.empty() || text == "-") {
        throw FormatError("invalid unsigned integer in " + context);
    }
    try {
        return std::stoull(text);
    } catch (const std::exception&) {
        throw FormatError("invalid unsigned integer '" + text + "' in " + context);
    }
}

}  // namespace

std::string render_mismatch_jsonl(const ReconcileMismatch& mismatch) {
    std::ostringstream out;
    out << "{\"schema\":\"ivk-mismatch/v1\",";
    out << "\"kind\":" << util::json_quote(mismatch.kind) << ',';
    out << "\"declaration_index\":" << mismatch.declaration_index << ',';
    out << "\"declaration_uid\":" << util::json_quote(mismatch.declaration_uid)
        << ',';
    out << "\"interval_id\":" << util::json_quote(mismatch.interval_id) << ',';
    out << "\"view\":" << util::json_quote(mismatch.view) << ',';
    out << "\"sample_id\":" << util::json_quote(mismatch.sample_id) << ',';
    out << "\"position\":";
    if (mismatch.position >= 0) {
        out << mismatch.position;
    } else {
        out << "null";
    }
    out << ',';
    out << "\"expected\":" << util::json_quote(mismatch.expected) << ',';
    out << "\"actual\":" << util::json_quote(mismatch.actual) << '}';
    return out.str();
}

ReconcileReport reconcile_against_reference(
    const BatchResult& result,
    const std::vector<SampleRecord>& samples,
    const ReconcileOptions& options) {
    std::map<std::pair<std::size_t, std::string>, SelectionReferenceRow> selections;
    std::map<std::pair<std::size_t, std::string>, CoverageReferenceRow> coverage;

    if (!options.selection_reference_path.empty()) {
        std::ifstream input(options.selection_reference_path);
        if (!input) {
            throw FormatError("cannot open selection reference: " +
                              options.selection_reference_path);
        }
        std::string line;
        std::size_t line_number = 0;
        while (std::getline(input, line)) {
            ++line_number;
            if (!line.empty() && line.back() == '\r') line.pop_back();
            if (util::trim_copy(line).empty() || line[0] == '#') continue;
            std::vector<std::string> fields = util::split_delimited(line, '\t');
            if (fields.size() < 5) {
                throw FormatError(options.selection_reference_path + ":" +
                                  std::to_string(line_number) +
                                  ": expected declaration_index, view, interval_id, "
                                  "selected_ids, mask_hex");
            }
            if (util::trim_copy(fields[0]) == "declaration_index") continue;
            SelectionReferenceRow row;
            row.declaration_index = util::parse_size(
                fields[0], "selection reference declaration_index");
            row.view = normalize_view_name(fields[1]);
            row.interval_id = util::trim_copy(fields[2]);
            row.sample_ids = parse_id_list(fields[3]);
            const std::string mask_text = util::trim_copy(fields[4]);
            if (!mask_text.empty() && mask_text != "-") {
                row.mask = util::hex_decode(mask_text);
                row.has_mask = true;
            }
            if (fields.size() >= 7) {
                row.has_offsets = true;
                row.byte_offset = util::parse_i64(fields[5], "mask byte offset");
                row.bit_offset = util::parse_i64(fields[6], "mask bit offset");
            }
            selections[{row.declaration_index, row.view}] = std::move(row);
        }
    }

    if (!options.coverage_reference_path.empty()) {
        std::ifstream input(options.coverage_reference_path);
        if (!input) {
            throw FormatError("cannot open coverage reference: " +
                              options.coverage_reference_path);
        }
        std::string line;
        std::size_t line_number = 0;
        while (std::getline(input, line)) {
            ++line_number;
            if (!line.empty() && line.back() == '\r') line.pop_back();
            if (util::trim_copy(line).empty() || line[0] == '#') continue;
            std::vector<std::string> fields = util::split_delimited(line, '\t');
            if (fields.size() < 6) {
                throw FormatError(options.coverage_reference_path + ":" +
                                  std::to_string(line_number) +
                                  ": expected declaration_index, view, "
                                  "selected_samples, covered_sites, depth_sum, "
                                  "mean_depth");
            }
            if (util::trim_copy(fields[0]) == "declaration_index") continue;
            CoverageReferenceRow row;
            row.declaration_index = util::parse_size(
                fields[0], "coverage reference declaration_index");
            row.view = normalize_view_name(fields[1]);
            row.selected_samples = parse_u64(fields[2], "selected_samples");
            row.covered_sites = parse_u64(fields[3], "covered_sites");
            row.depth_sum = parse_u64(fields[4], "depth_sum");
            const std::string mean_text = util::trim_copy(fields[5]);
            if (!mean_text.empty() && mean_text != "-") {
                row.mean_depth = std::stod(mean_text);
                row.has_mean = true;
            }
            coverage[{row.declaration_index, row.view}] = row;
        }
    }

    std::ofstream mismatch_output;
    if (!options.mismatch_output_path.empty()) {
        mismatch_output.open(options.mismatch_output_path, std::ios::trunc);
        if (!mismatch_output) {
            throw FormatError("cannot write mismatch file: " +
                              options.mismatch_output_path);
        }
    }

    ReconcileReport report;
    std::set<std::pair<std::size_t, std::string>> consumed_selections;
    std::set<std::pair<std::size_t, std::string>> consumed_coverage;

    auto emit = [&](const std::string& kind,
                    const IntervalResult& interval,
                    const ViewSpec& view,
                    const std::string& sample_id,
                    const std::string& expected,
                    const std::string& actual,
                    std::int64_t position = -1) {
        ReconcileMismatch mismatch;
        mismatch.kind = kind;
        mismatch.declaration_index = interval.declaration->row_index;
        mismatch.declaration_uid = interval.declaration->declaration_uid;
        mismatch.interval_id = interval.declaration->interval_id;
        mismatch.view = view.name;
        mismatch.sample_id = sample_id;
        mismatch.expected = expected;
        mismatch.actual = actual;
        mismatch.position = position;
        if (mismatch_output) {
            mismatch_output << render_mismatch_jsonl(mismatch) << '\n';
        }
        ++report.mismatch_count;
    };

    auto identifier_key = [&](const std::string& identifier) {
        return options.normalize_sample_identifiers
                   ? util::normalize_sample_identifier(identifier)
                   : identifier;
    };

    for (const IntervalResult& interval : result.intervals) {
        for (std::size_t view_index = 0; view_index < result.views.size();
             ++view_index) {
            const ViewSpec& view = result.views[view_index];
            const auto key = std::make_pair(interval.declaration->row_index,
                                            view.name);
            const std::vector<std::uint32_t>& indices =
                interval.selected_indices[view_index];
            std::vector<std::string> actual_ids;
            actual_ids.reserve(indices.size());
            for (std::uint32_t index : indices) {
                actual_ids.push_back(samples[index].sample_id);
            }

            auto selection_it = selections.find(key);
            if (selection_it != selections.end()) {
                consumed_selections.insert(key);
                const SelectionReferenceRow& expected = selection_it->second;

                std::unordered_set<std::string> expected_keys;
                std::unordered_set<std::string> actual_keys;
                expected_keys.reserve(expected.sample_ids.size() * 2 + 1);
                actual_keys.reserve(actual_ids.size() * 2 + 1);
                for (const std::string& id : expected.sample_ids) {
                    expected_keys.insert(identifier_key(id));
                }
                for (const std::string& id : actual_ids) {
                    actual_keys.insert(identifier_key(id));
                }

                for (std::size_t i = 0; i < expected.sample_ids.size(); ++i) {
                    const std::string& id = expected.sample_ids[i];
                    if (!actual_keys.count(identifier_key(id))) {
                        emit("missing_in_kernel", interval, view, id, id, "",
                             static_cast<std::int64_t>(i));
                    }
                }
                for (std::size_t i = 0; i < actual_ids.size(); ++i) {
                    const std::string& id = actual_ids[i];
                    if (!expected_keys.count(identifier_key(id))) {
                        emit("unexpected_in_kernel", interval, view, id, "", id,
                             static_cast<std::int64_t>(i));
                    }
                }

                const std::size_t sequence_length =
                    std::min(expected.sample_ids.size(), actual_ids.size());
                for (std::size_t i = 0; i < sequence_length; ++i) {
                    if (identifier_key(expected.sample_ids[i]) !=
                        identifier_key(actual_ids[i])) {
                        emit("sequence_position_mismatch", interval, view,
                             actual_ids[i], expected.sample_ids[i], actual_ids[i],
                             static_cast<std::int64_t>(i));
                    }
                }
                if (expected.sample_ids.size() != actual_ids.size()) {
                    emit("sequence_length_mismatch", interval, view, "",
                         std::to_string(expected.sample_ids.size()),
                         std::to_string(actual_ids.size()));
                }

                if (expected.has_mask) {
                    const std::vector<std::uint8_t>& actual_mask =
                        interval.packed_masks[view_index];
                    if (expected.mask.size() != actual_mask.size() ||
                        expected.mask != actual_mask) {
                        emit("mask_bits_mismatch", interval, view, "",
                             util::hex_encode(expected.mask),
                             util::hex_encode(actual_mask));
                    }
                }
                if (expected.has_offsets &&
                    (expected.byte_offset != 0 || expected.bit_offset != 0)) {
                    emit("mask_offset_mismatch", interval, view, "",
                         std::to_string(expected.byte_offset) + ":" +
                             std::to_string(expected.bit_offset),
                         "0:0");
                }
            } else if (!options.selection_reference_path.empty()) {
                emit("reference_selection_row_missing", interval, view, "", "",
                     "no reference row");
            }

            auto coverage_it = coverage.find(key);
            if (coverage_it != coverage.end()) {
                consumed_coverage.insert(key);
                const CoverageReferenceRow& expected = coverage_it->second;
                const CoverageLedger& actual = interval.coverage[view_index];
                if (expected.selected_samples != actual.selected_samples) {
                    emit("coverage_sample_count_mismatch", interval, view, "",
                         std::to_string(expected.selected_samples),
                         std::to_string(actual.selected_samples));
                }
                if (expected.covered_sites != actual.covered_sites) {
                    emit("coverage_site_count_mismatch", interval, view, "",
                         std::to_string(expected.covered_sites),
                         std::to_string(actual.covered_sites));
                }
                if (expected.depth_sum != actual.depth_sum) {
                    emit("coverage_depth_sum_mismatch", interval, view, "",
                         std::to_string(expected.depth_sum),
                         std::to_string(actual.depth_sum));
                }
                if (expected.has_mean) {
                    const double denominator =
                        std::max(1.0, std::abs(expected.mean_depth));
                    if (std::abs(actual.mean_depth - expected.mean_depth) >
                        options.coverage_relative_tolerance * denominator) {
                        emit("coverage_mean_depth_mismatch", interval, view, "",
                             std::to_string(expected.mean_depth),
                             std::to_string(actual.mean_depth));
                    }
                }
            } else if (!options.coverage_reference_path.empty()) {
                emit("reference_coverage_row_missing", interval, view, "", "",
                     "no reference row");
            }
        }
    }

    for (const auto& [key, row] : selections) {
        if (!consumed_selections.count(key)) {
            ReconcileMismatch mismatch;
            mismatch.kind = "reference_selection_row_unmatched";
            mismatch.declaration_index = key.first;
            mismatch.view = key.second;
            mismatch.interval_id = row.interval_id;
            mismatch.expected = "reference row";
            mismatch.actual = "no declaration/view in batch result";
            if (mismatch_output) mismatch_output << render_mismatch_jsonl(mismatch) << '\n';
            ++report.mismatch_count;
        }
    }
    for (const auto& [key, row] : coverage) {
        if (!consumed_coverage.count(key)) {
            ReconcileMismatch mismatch;
            mismatch.kind = "reference_coverage_row_unmatched";
            mismatch.declaration_index = key.first;
            mismatch.view = key.second;
            mismatch.expected = "reference row";
            mismatch.actual = "no declaration/view in batch result";
            if (mismatch_output) mismatch_output << render_mismatch_jsonl(mismatch) << '\n';
            ++report.mismatch_count;
        }
    }

    if (mismatch_output) {
        mismatch_output.close();
        if (!mismatch_output) {
            throw FormatError("failed closing mismatch file: " +
                              options.mismatch_output_path);
        }
    }
    report.ok = report.mismatch_count == 0;
    return report;
}

}  // namespace ivk
