#include "ivk/output.hpp"
#include "ivk/util.hpp"

#include <fstream>
#include <iomanip>
#include <sstream>

namespace ivk {

namespace {

void require_open(const std::ofstream& stream, const std::string& path) {
    if (!stream) {
        throw FormatError("cannot write output file: " + path);
    }
}

std::string json_string_array(const std::vector<std::string>& values) {
    std::string result = "[";
    for (std::size_t i = 0; i < values.size(); ++i) {
        if (i) result.push_back(',');
        result += util::json_quote(values[i]);
    }
    result.push_back(']');
    return result;
}

std::string json_uint_array(const std::vector<std::uint32_t>& values) {
    std::string result = "[";
    for (std::size_t i = 0; i < values.size(); ++i) {
        if (i) result.push_back(',');
        result += std::to_string(values[i]);
    }
    result.push_back(']');
    return result;
}

std::string format_double(double value) {
    std::ostringstream out;
    out << std::setprecision(17) << value;
    return out.str();
}

std::string gap_candidate_json(const GapCandidate& candidate) {
    std::ostringstream out;
    out << '{';
    out << "\"sample_index\":" << candidate.sample_index << ',';
    out << "\"sample_id\":" << util::json_quote(candidate.sample_id) << ',';
    out << "\"group_label\":" << util::json_quote(candidate.group_label) << ',';
    out << "\"matched_labels\":" << json_string_array(candidate.matched_labels) << ',';
    out << "\"inside_interval\":" << (candidate.inside_interval ? "true" : "false") << ',';
    out << "\"selected_in_view\":" << (candidate.selected_in_view ? "true" : "false") << ',';
    out << "\"overlapping_sites\":" << candidate.overlapping_sites << ',';
    out << "\"best_depth\":" << candidate.best_depth << ',';
    out << "\"recommendation\":" << util::json_quote(candidate.recommendation);
    out << '}';
    return out.str();
}

std::string gap_json(const GapReport& gap) {
    std::ostringstream out;
    out << '{';
    out << "\"view\":" << util::json_quote(gap.view_name) << ',';
    out << "\"view_kind\":" << util::json_quote(
               gap.view_kind == ViewKind::CoordinateMembership
                   ? "coordinate_membership"
                   : "depth_at_least")
        << ',';
    out << "\"min_depth\":";
    if (gap.view_kind == ViewKind::DepthAtLeast) {
        out << gap.min_depth;
    } else {
        out << "null";
    }
    out << ',';
    out << "\"fulfilled\":" << (gap.fulfilled ? "true" : "false") << ',';
    out << "\"missing_labels\":" << json_string_array(gap.missing_labels) << ',';
    out << "\"gap_sample_count\":" << gap.gap_sample_count << ',';
    out << "\"candidates\":[";
    for (std::size_t i = 0; i < gap.candidates.size(); ++i) {
        if (i) out << ',';
        out << gap_candidate_json(gap.candidates[i]);
    }
    out << "]}";
    return out.str();
}

}  // namespace

void write_interval_results_jsonl(const std::string& path,
                                  const BatchResult& result,
                                  const std::vector<SampleRecord>& samples) {
    std::ofstream output(path, std::ios::trunc);
    require_open(output, path);

    for (const IntervalResult& interval : result.intervals) {
        const IntervalDeclaration& declaration = *interval.declaration;
        std::ostringstream line;
        line << "{\"schema\":\"ivk-interval-result/v1\",";
        line << "\"declaration_index\":" << declaration.row_index << ',';
        line << "\"declaration_uid\":"
             << util::json_quote(declaration.declaration_uid) << ',';
        line << "\"interval_id\":" << util::json_quote(declaration.interval_id) << ',';
        line << "\"start\":" << declaration.start << ',';
        line << "\"end\":" << declaration.end << ',';
        line << "\"interval_semantics\":\"[start,end)\",";
        line << "\"target_labels\":" << json_string_array(declaration.target_labels)
             << ',';
        line << "\"sample_count\":" << result.sample_count << ",\"views\":[";

        for (std::size_t view_index = 0; view_index < result.views.size();
             ++view_index) {
            const ViewSpec& view = result.views[view_index];
            const std::vector<std::uint32_t>& indices =
                interval.selected_indices[view_index];
            const std::vector<std::uint8_t>& mask =
                interval.packed_masks[view_index];
            const CoverageLedger& coverage = interval.coverage[view_index];
            const std::vector<util::RleRun> runs =
                util::rle_packed_mask(mask, result.sample_count);

            if (view_index) line << ',';
            line << '{';
            line << "\"name\":" << util::json_quote(view.name) << ',';
            line << "\"kind\":" << util::json_quote(
                       view.kind == ViewKind::CoordinateMembership
                           ? "coordinate_membership"
                           : "depth_at_least")
                << ',';
            line << "\"min_depth\":";
            if (view.kind == ViewKind::DepthAtLeast) {
                line << view.min_depth;
            } else {
                line << "null";
            }
            line << ',';
            line << "\"selected_indices\":" << json_uint_array(indices) << ',';
            line << "\"selected_sample_ids\":[";
            for (std::size_t i = 0; i < indices.size(); ++i) {
                if (i) line << ',';
                line << util::json_quote(samples[indices[i]].sample_id);
            }
            line << "],";
            line << "\"selection_mask\":{";
            line << "\"encoding\":\"packed-lsb-byte-hex\",";
            line << "\"bit_order\":\"lsb_in_byte\",";
            line << "\"byte_offset\":0,\"bit_offset\":0,";
            line << "\"bit_count\":" << result.sample_count << ',';
            line << "\"hex\":" << util::json_quote(util::hex_encode(mask));
            line << "},";
            line << "\"compressed_rle\":[";
            for (std::size_t i = 0; i < runs.size(); ++i) {
                if (i) line << ',';
                line << "{\"value\":" << runs[i].value
                     << ",\"length\":" << runs[i].length << '}';
            }
            line << "],";
            line << "\"coverage\":{";
            line << "\"selected_samples\":" << coverage.selected_samples << ',';
            line << "\"covered_sites\":" << coverage.covered_sites << ',';
            line << "\"depth_sum\":" << coverage.depth_sum << ',';
            line << "\"mean_depth\":" << format_double(coverage.mean_depth);
            line << "},";
            line << "\"gap\":" << gap_json(interval.gaps[view_index]);
            line << '}';
        }
        line << "]}";
        output << line.str() << '\n';
        if (!output) {
            throw FormatError("failed writing " + path);
        }
    }
}

void write_coverage_jsonl(const std::string& path, const BatchResult& result) {
    std::ofstream output(path, std::ios::trunc);
    require_open(output, path);
    for (const IntervalResult& interval : result.intervals) {
        const IntervalDeclaration& declaration = *interval.declaration;
        for (std::size_t view_index = 0; view_index < result.views.size();
             ++view_index) {
            const ViewSpec& view = result.views[view_index];
            const CoverageLedger& coverage = interval.coverage[view_index];
            std::ostringstream line;
            line << "{\"schema\":\"ivk-coverage/v1\",";
            line << "\"declaration_index\":" << declaration.row_index << ',';
            line << "\"declaration_uid\":"
                 << util::json_quote(declaration.declaration_uid) << ',';
            line << "\"interval_id\":" << util::json_quote(declaration.interval_id)
                 << ',';
            line << "\"start\":" << declaration.start << ',';
            line << "\"end\":" << declaration.end << ',';
            line << "\"view\":" << util::json_quote(view.name) << ',';
            line << "\"threshold_semantics\":\"depth >= min_depth; coordinate view "
                    "counts every site\",";
            line << "\"selected_samples\":" << coverage.selected_samples << ',';
            line << "\"covered_sites\":" << coverage.covered_sites << ',';
            line << "\"depth_sum\":" << coverage.depth_sum << ',';
            line << "\"mean_depth\":" << format_double(coverage.mean_depth);
            line << '}';
            output << line.str() << '\n';
        }
        if (!output) {
            throw FormatError("failed writing " + path);
        }
    }
}

void write_gaps_jsonl(const std::string& path, const BatchResult& result) {
    std::ofstream output(path, std::ios::trunc);
    require_open(output, path);
    for (const IntervalResult& interval : result.intervals) {
        const IntervalDeclaration& declaration = *interval.declaration;
        for (const GapReport& gap : interval.gaps) {
            if (gap.fulfilled) {
                continue;
            }
            std::ostringstream line;
            line << "{\"schema\":\"ivk-gap/v1\",";
            line << "\"declaration_index\":" << declaration.row_index << ',';
            line << "\"declaration_uid\":"
                 << util::json_quote(declaration.declaration_uid) << ',';
            line << "\"interval_id\":" << util::json_quote(declaration.interval_id)
                 << ',';
            line << "\"start\":" << declaration.start << ',';
            line << "\"end\":" << declaration.end << ',';
            line << "\"view\":" << util::json_quote(gap.view_name) << ',';
            line << "\"missing_labels\":" << json_string_array(gap.missing_labels)
                 << ',';
            line << "\"gap_sample_count\":" << gap.gap_sample_count << ',';
            line << "\"candidates\":[";
            for (std::size_t i = 0; i < gap.candidates.size(); ++i) {
                if (i) line << ',';
                line << gap_candidate_json(gap.candidates[i]);
            }
            line << "]}";
            output << line.str() << '\n';
            if (!output) {
                throw FormatError("failed writing " + path);
            }
        }
    }
}

void write_summary_json(const std::string& path,
                        const BatchResult& result,
                        const OutputPaths& paths,
                        std::int64_t elapsed_ns) {
    std::uint64_t selected_row_total = 0;
    std::uint64_t covered_site_total = 0;
    std::uint64_t depth_sum_total = 0;
    for (const IntervalResult& interval : result.intervals) {
        for (const CoverageLedger& ledger : interval.coverage) {
            selected_row_total += ledger.selected_samples;
            covered_site_total += ledger.covered_sites;
            depth_sum_total += ledger.depth_sum;
        }
    }

    std::ofstream output(path, std::ios::trunc);
    require_open(output, path);
    output << "{\n";
    output << "  \"schema\": \"ivk-summary/v1\",\n";
    output << "  \"sample_count\": " << result.sample_count << ",\n";
    output << "  \"interval_declaration_count\": " << result.intervals.size()
           << ",\n";
    output << "  \"duplicate_declaration_rows\": "
           << result.duplicate_declaration_rows << ",\n";
    output << "  \"elapsed_ns\": " << elapsed_ns << ",\n";
    output << "  \"views\": [";
    for (std::size_t i = 0; i < result.views.size(); ++i) {
        const ViewSpec& view = result.views[i];
        output << (i ? ", " : "") << '{';
        output << "\"name\": " << util::json_quote(view.name) << ", ";
        output << "\"kind\": " << util::json_quote(
                     view.kind == ViewKind::CoordinateMembership
                         ? "coordinate_membership"
                         : "depth_at_least")
               << ", ";
        output << "\"min_depth\": ";
        if (view.kind == ViewKind::DepthAtLeast) {
            output << view.min_depth;
        } else {
            output << "null";
        }
        output << '}';
    }
    output << "],\n";
    output << "  \"ledger_totals_across_declaration_rows\": {\n";
    output << "    \"selected_sample_rows\": " << selected_row_total << ",\n";
    output << "    \"covered_site_rows\": " << covered_site_total << ",\n";
    output << "    \"depth_sum_rows\": " << depth_sum_total << "\n";
    output << "  },\n";
    output << "  \"output_files\": {\n";
    output << "    \"interval_results\": "
           << util::json_quote(paths.interval_results) << ",\n";
    output << "    \"coverage\": " << util::json_quote(paths.coverage) << ",\n";
    output << "    \"gaps\": " << util::json_quote(paths.gaps) << ",\n";
    output << "    \"mismatches\": " << util::json_quote(paths.mismatches) << "\n";
    output << "  }\n";
    output << "}\n";
    if (!output) {
        throw FormatError("failed writing " + path);
    }
}

}  // namespace ivk
