#include "report.hpp"

#include <algorithm>
#include <cctype>
#include <fstream>
#include <iomanip>
#include <map>
#include <sstream>
#include <stdexcept>
#include <unordered_map>

namespace gsk {
namespace {

std::string batches_display(const QueryGroup& group) {
    std::string out;
    for (const BatchAudit& audit : group.batches) {
        if (!out.empty()) {
            out.push_back('|');
        }
        out += escape_field(audit.batch_id);
        out.push_back(':');
        out += std::to_string(audit.occurrences);
    }
    return out;
}

std::string ids_display(const std::vector<u64>& ids) {
    std::string out;
    for (u64 id : ids) {
        if (!out.empty()) {
            out.push_back(',');
        }
        out += std::to_string(id);
    }
    return out;
}

std::string trim(std::string value) {
    while (!value.empty() &&
           std::isspace(static_cast<unsigned char>(value.back())) != 0) {
        value.pop_back();
    }
    std::size_t begin = 0;
    while (begin < value.size() &&
           std::isspace(static_cast<unsigned char>(value[begin])) != 0) {
        ++begin;
    }
    return value.substr(begin);
}

std::string normalize(std::string value) {
    value = trim(std::move(value));
    std::string out;
    for (char ch : value) {
        if (ch == ' ' || ch == '-') {
            out.push_back('_');
        } else {
            out.push_back(static_cast<char>(
                std::tolower(static_cast<unsigned char>(ch))));
        }
    }
    return out;
}

std::vector<std::string> split_line(const std::string& line) {
    const char delimiter = line.find('\t') != std::string::npos ? '\t' : ',';
    std::vector<std::string> fields;
    std::string field;
    bool quoted = false;
    for (std::size_t i = 0; i < line.size(); ++i) {
        const char ch = line[i];
        if (delimiter == ',' && quoted) {
            if (ch == '"' && i + 1 < line.size() && line[i + 1] == '"') {
                field.push_back('"');
                ++i;
            } else if (ch == '"') {
                quoted = false;
            } else {
                field.push_back(ch);
            }
        } else if (delimiter == ',' && ch == '"') {
            quoted = true;
        } else if (ch == delimiter) {
            fields.push_back(field);
            field.clear();
        } else {
            field.push_back(ch);
        }
    }
    fields.push_back(field);
    return fields;
}

u64 parse_u64(const std::string& raw, const std::string& path, std::size_t line,
              const char* what) {
    const std::string text = trim(raw);
    std::size_t used = 0;
    unsigned long long value = 0;
    try {
        value = std::stoull(text, &used, 10);
    } catch (const std::exception&) {
        throw std::runtime_error(path + ":" + std::to_string(line) +
                                 ": invalid " + what);
    }
    if (used != text.size()) {
        throw std::runtime_error(path + ":" + std::to_string(line) +
                                 ": trailing text in " + what);
    }
    return static_cast<u64>(value);
}

u128 parse_u128(const std::string& raw, const std::string& path, std::size_t line,
                const char* what) {
    const std::string text = trim(raw);
    if (text.empty()) {
        throw std::runtime_error(path + ":" + std::to_string(line) + ": empty " + what);
    }
    u128 value = 0;
    for (char ch : text) {
        if (ch < '0' || ch > '9') {
            throw std::runtime_error(path + ":" + std::to_string(line) +
                                     ": invalid " + what);
        }
        value = value * 10 + static_cast<unsigned>(ch - '0');
    }
    return value;
}

std::size_t find_column(const std::vector<std::string>& header,
                        const std::vector<std::string>& aliases) {
    for (std::size_t i = 0; i < header.size(); ++i) {
        if (std::find(aliases.begin(), aliases.end(), normalize(header[i])) !=
            aliases.end()) {
            return i;
        }
    }
    return std::string::npos;
}

struct ExpectedRow {
    u64 query_id = 0;
    bool has_fragment = false;
    bool has_batch = false;
    bool has_occurrences = false;
    bool has_hit_count = false;
    bool has_matching_count = false;
    bool has_record_count = false;
    bool has_weighted_sum = false;
    bool has_merged_weighted_sum = false;
    bool has_min = false;
    bool has_max = false;
    bool has_excluded_count = false;
    std::string fragment;
    std::string batch_id;
    u64 occurrences = 0;
    GroupResult result;
    u128 own_weighted_sum = 0;
    std::size_t line_no = 0;
};

std::map<u64, ExpectedRow> read_expected(const std::string& path) {
    std::ifstream input(path, std::ios::binary);
    if (!input) {
        throw std::runtime_error("cannot open expected file: " + path);
    }
    std::string header_line;
    if (!std::getline(input, header_line)) {
        throw std::runtime_error(path + ": empty expected file");
    }
    if (!header_line.empty() && header_line.back() == '\r') {
        header_line.pop_back();
    }
    const std::vector<std::string> header = split_line(header_line);
    const std::size_t col_qid =
        find_column(header, {"query_id", "qid", "id", "查询编号"});
    if (col_qid == std::string::npos) {
        throw std::runtime_error(path + ": expected file needs query_id column");
    }
    const std::size_t col_fragment =
        find_column(header, {"fragment", "query", "glyph_fragment", "片段", "查询片段"});
    const std::size_t col_batch =
        find_column(header, {"batch_id", "batch", "batch_no", "批号"});
    const std::size_t col_occurrences =
        find_column(header, {"occurrence_count", "occurrences"});
    const std::size_t col_hit =
        find_column(header, {"hit_count", "hits", "命中条目数"});
    const std::size_t col_matching =
        find_column(header, {"matching_count", "all_matching_count"});
    const std::size_t col_records =
        find_column(header, {"record_count", "records", "校勘记录条数"});
    const std::size_t col_weighted =
        find_column(header, {"weighted_sum", "own_weighted_sum"});
    const std::size_t col_merged =
        find_column(header, {"merged_weighted_sum", "group_weighted_sum"});
    const std::size_t col_min =
        find_column(header, {"min_entry_id", "min_id", "最小命中条目编号"});
    const std::size_t col_max =
        find_column(header, {"max_entry_id", "max_id", "最大命中条目编号"});
    const std::size_t col_excluded =
        find_column(header, {"excluded_count", "void_count"});

    std::map<u64, ExpectedRow> rows;
    std::size_t line_no = 1;
    std::string line;
    while (std::getline(input, line)) {
        ++line_no;
        if (!line.empty() && line.back() == '\r') {
            line.pop_back();
        }
        if (line.empty()) {
            continue;
        }
        const std::vector<std::string> fields = split_line(line);
        if (col_qid >= fields.size()) {
            throw std::runtime_error(path + ":" + std::to_string(line_no) +
                                     ": missing query_id");
        }
        ExpectedRow row;
        row.line_no = line_no;
        row.query_id = parse_u64(fields[col_qid], path, line_no, "query_id");
        if (col_fragment != std::string::npos && col_fragment < fields.size()) {
            row.has_fragment = true;
            row.fragment = unescape_field(fields[col_fragment]);
        }
        if (col_batch != std::string::npos && col_batch < fields.size()) {
            row.has_batch = true;
            row.batch_id = unescape_field(fields[col_batch]);
        }
        if (col_occurrences != std::string::npos && col_occurrences < fields.size()) {
            row.has_occurrences = true;
            row.occurrences = parse_u64(fields[col_occurrences], path, line_no,
                                        "occurrence_count");
        }
        if (col_hit != std::string::npos && col_hit < fields.size()) {
            row.has_hit_count = true;
            row.result.hit_count = parse_u64(fields[col_hit], path, line_no, "hit_count");
        }
        if (col_matching != std::string::npos && col_matching < fields.size()) {
            row.has_matching_count = true;
            row.result.matching_count =
                parse_u64(fields[col_matching], path, line_no, "matching_count");
        }
        if (col_records != std::string::npos && col_records < fields.size()) {
            row.has_record_count = true;
            row.result.record_count =
                parse_u64(fields[col_records], path, line_no, "record_count");
        }
        if (col_weighted != std::string::npos && col_weighted < fields.size()) {
            row.has_weighted_sum = true;
            row.own_weighted_sum =
                parse_u128(fields[col_weighted], path, line_no, "weighted_sum");
        }
        if (col_merged != std::string::npos && col_merged < fields.size()) {
            row.has_merged_weighted_sum = true;
            row.result.merged_weighted_sum =
                parse_u128(fields[col_merged], path, line_no, "merged_weighted_sum");
        }
        if (col_min != std::string::npos && col_min < fields.size()) {
            row.has_min = true;
            row.result.min_entry_id = parse_u64(fields[col_min], path, line_no,
                                                "min_entry_id");
        }
        if (col_max != std::string::npos && col_max < fields.size()) {
            row.has_max = true;
            row.result.max_entry_id = parse_u64(fields[col_max], path, line_no,
                                                "max_entry_id");
        }
        if (col_excluded != std::string::npos && col_excluded < fields.size()) {
            row.has_excluded_count = true;
            row.result.excluded_count =
                parse_u64(fields[col_excluded], path, line_no, "excluded_count");
        }
        if (!rows.emplace(row.query_id, std::move(row)).second) {
            throw std::runtime_error(path + ":" + std::to_string(line_no) +
                                     ": duplicate expected query_id");
        }
    }
    return rows;
}

void add_rerun_batch(ComparisonResult& comparison, const std::string& batch) {
    if (std::find(comparison.rerun_batches.begin(), comparison.rerun_batches.end(),
                  batch) == comparison.rerun_batches.end()) {
        comparison.rerun_batches.push_back(batch);
    }
}

std::string classify(bool hit_diff, bool record_diff, bool excluded_diff,
                     bool boundary_diff, bool merged_diff, u64 occurrences) {
    if (hit_diff || record_diff || excluded_diff) {
        return "invalid_exclusion_or_count";
    }
    if (boundary_diff) {
        return "boundary";
    }
    if (merged_diff && occurrences > 1) {
        return "merge";
    }
    return "aggregate";
}

} // namespace

std::vector<std::size_t> sorted_group_order(const QueryBatch& batch) {
    std::vector<std::size_t> order(batch.groups.size());
    for (std::size_t i = 0; i < order.size(); ++i) {
        order[i] = i;
    }
    std::sort(order.begin(), order.end(), [&](std::size_t lhs, std::size_t rhs) {
        const QueryGroup& a = batch.groups[lhs];
        const QueryGroup& b = batch.groups[rhs];
        if (a.fragment != b.fragment) {
            return a.fragment < b.fragment;
        }
        return a.group_no < b.group_no;
    });
    return order;
}

std::string group_batches_display(const QueryGroup& group) {
    return batches_display(group);
}

void write_result_files(const SuffixIndex& index, const QueryBatch& batch,
                        const RunResult& result, const std::string& output_dir) {
    const std::string results_path = output_dir + "/results.tsv";
    std::ofstream results(results_path, std::ios::binary);
    if (!results) {
        throw std::runtime_error("cannot write " + results_path);
    }
    results << "query_id\tbatch_id\tfragment\toccurrence_count\tbatches\t"
               "occurrence_weight\tgroup_weight\thit_count\tmatching_count\t"
               "record_count\tweighted_sum\tmerged_weighted_sum\t"
               "min_entry_id\tmax_entry_id\texcluded_count\n";
    for (const QueryRow& row : batch.rows) {
        const QueryGroup& group = batch.groups[row.group_index];
        const GroupResult& group_result = result.groups[row.group_index];
        const u128 own_weighted =
            static_cast<u128>(row.weight) * static_cast<u128>(group_result.record_count);
        results << row.query_id << '\t' << escape_field(row.batch_id) << '\t'
                << escape_field(group.fragment) << '\t' << group.query_ids.size() << '\t'
                << batches_display(group) << '\t' << row.weight << '\t'
                << format_u128(group.weight_sum) << '\t' << group_result.hit_count << '\t'
                << group_result.matching_count << '\t' << group_result.record_count << '\t'
                << format_u128(own_weighted) << '\t'
                << format_u128(group_result.merged_weighted_sum) << '\t'
                << group_result.min_entry_id << '\t' << group_result.max_entry_id << '\t'
                << group_result.excluded_count << '\n';
    }

    const std::string groups_path = output_dir + "/groups.tsv";
    std::ofstream groups(groups_path, std::ios::binary);
    if (!groups) {
        throw std::runtime_error("cannot write " + groups_path);
    }
    groups << "group_no\tfragment\tquery_ids\toccurrences\tbatch_breakdown\t"
              "group_weight\thit_count\tmatching_count\trecord_count\t"
              "weighted_sum\tmin_entry_id\tmax_entry_id\texcluded_count\n";
    const std::vector<std::size_t> order = sorted_group_order(batch);
    for (std::size_t output_no = 0; output_no < order.size(); ++output_no) {
        const std::size_t group_index = order[output_no];
        const QueryGroup& group = batch.groups[group_index];
        const GroupResult& group_result = result.groups[group_index];
        groups << (output_no + 1) << '\t' << escape_field(group.fragment) << '\t'
               << ids_display(group.query_ids) << '\t' << group.query_ids.size() << '\t'
               << batches_display(group) << '\t' << format_u128(group.weight_sum)
               << '\t' << group_result.hit_count << '\t'
               << group_result.matching_count << '\t' << group_result.record_count
               << '\t' << format_u128(group_result.merged_weighted_sum) << '\t'
               << group_result.min_entry_id << '\t' << group_result.max_entry_id
               << '\t' << group_result.excluded_count << '\n';
    }

    const std::string global_path = output_dir + "/global.tsv";
    std::ofstream global(global_path, std::ios::binary);
    if (!global) {
        throw std::runtime_error("cannot write " + global_path);
    }
    u128 matching_count_sum = 0;
    for (const GroupResult& group_result : result.groups) {
        matching_count_sum += static_cast<u128>(group_result.matching_count);
    }
    global << "query_count\tunique_fragments\toccurrences\thit_count_sum\t"
              "matching_count_sum\trecord_count_sum\town_weighted_sum\t"
              "merged_weighted_sum\texcluded_count_sum\tduplicate_ratio\n";
    const double duplicate_ratio =
        batch.rows.empty()
            ? 0.0
            : 1.0 - static_cast<double>(batch.groups.size()) /
                        static_cast<double>(batch.rows.size());
    global << batch.rows.size() << '\t' << batch.groups.size() << '\t'
           << batch.rows.size() << '\t' << result.hit_count_sum << '\t'
           << format_u128(matching_count_sum) << '\t'
           << format_u128(result.record_count_sum) << '\t'
           << format_u128(result.own_weighted_sum) << '\t'
           << format_u128(result.merged_weighted_sum) << '\t'
           << result.excluded_count_sum << '\t' << std::setprecision(12)
           << duplicate_ratio << '\n';

    const std::string excluded_path = output_dir + "/excluded.tsv";
    std::ofstream excluded(excluded_path, std::ios::binary);
    if (!excluded) {
        throw std::runtime_error("cannot write " + excluded_path);
    }
    excluded << "group_no\tquery_ids\tbatches\tfragment\tentry_id\tvolume\t"
                "sorted_position\tactive_min_entry_id\tactive_max_entry_id\t"
                "matching_min_entry_id\tmatching_max_entry_id\n";
    for (std::size_t output_no = 0; output_no < order.size(); ++output_no) {
        const std::size_t group_index = order[output_no];
        const QueryGroup& group = batch.groups[group_index];
        const GroupResult& group_result = result.groups[group_index];
        const auto [lo, hi] = index.match_range(group.reverse_fragment);
        for (std::size_t pos = lo; pos < hi; ++pos) {
            const Entry& entry = index.entries()[pos];
            if (entry.active) {
                continue;
            }
            excluded << (output_no + 1) << '\t' << ids_display(group.query_ids)
                     << '\t' << batches_display(group) << '\t'
                     << escape_field(group.fragment) << '\t' << entry.id << '\t'
                     << escape_field(entry.volume) << '\t' << pos << '\t'
                     << group_result.min_entry_id << '\t'
                     << group_result.max_entry_id << '\t'
                     << group_result.matching_min_entry_id << '\t'
                     << group_result.matching_max_entry_id << '\n';
        }
    }
}

ComparisonResult compare_expected_file(const std::string& expected_path,
                                       const QueryBatch& batch,
                                       const RunResult& result,
                                       const std::string& output_dir) {
    const std::map<u64, ExpectedRow> expected = read_expected(expected_path);
    ComparisonResult comparison;
    std::unordered_map<u64, bool> seen;
    seen.reserve(batch.rows.size());
    const std::string diff_path = output_dir + "/diff.tsv";
    std::ofstream diff(diff_path, std::ios::binary);
    if (!diff) {
        throw std::runtime_error("cannot write " + diff_path);
    }
    diff << "classification\tquery_id\tbatch_id\tbatches\tfragment\t"
            "expected_min\tactual_min\texpected_max\tactual_max\t"
            "expected_hit_count\tactual_hit_count\texpected_matching_count\t"
            "actual_matching_count\texpected_record_count\tactual_record_count\t"
            "expected_weighted_sum\tactual_weighted_sum\texpected_merged_weighted_sum\t"
            "actual_merged_weighted_sum\texpected_excluded_count\t"
            "actual_excluded_count\toccurrence_count\n";

    for (const QueryRow& row : batch.rows) {
        seen[row.query_id] = true;
        const QueryGroup& group = batch.groups[row.group_index];
        const GroupResult& actual = result.groups[row.group_index];
        const u128 actual_weighted =
            static_cast<u128>(row.weight) * static_cast<u128>(actual.record_count);
        auto expected_it = expected.find(row.query_id);
        if (expected_it == expected.end()) {
            ++comparison.missing_expected;
            ++comparison.diff_queries;
            add_rerun_batch(comparison, row.batch_id);
            diff << "missing_expected\t" << row.query_id << '\t'
                 << escape_field(row.batch_id) << '\t' << batches_display(group)
                 << '\t' << escape_field(group.fragment) << "\tNA\t"
                 << actual.min_entry_id << "\tNA\t" << actual.max_entry_id << "\tNA\t"
                 << actual.hit_count << "\tNA\t" << actual.matching_count << "\tNA\t"
                 << actual.record_count << "\tNA\t" << format_u128(actual_weighted)
                 << "\tNA\t" << format_u128(actual.merged_weighted_sum) << "\tNA\t"
                 << actual.excluded_count << '\t' << group.query_ids.size() << '\n';
            continue;
        }
        const ExpectedRow& exp = expected_it->second;
        bool mismatch = false;
        bool boundary_diff = false;
        bool hit_diff = false;
        bool record_diff = false;
        bool excluded_diff = false;
        bool merged_diff = false;
        if (exp.has_fragment && exp.fragment != group.fragment) {
            mismatch = true;
        }
        if (exp.has_batch && exp.batch_id != row.batch_id) {
            mismatch = true;
        }
        if (exp.has_min && exp.result.min_entry_id != actual.min_entry_id) {
            mismatch = true;
            boundary_diff = true;
        }
        if (exp.has_max && exp.result.max_entry_id != actual.max_entry_id) {
            mismatch = true;
            boundary_diff = true;
        }
        if (exp.has_hit_count && exp.result.hit_count != actual.hit_count) {
            mismatch = true;
            hit_diff = true;
        }
        if (exp.has_matching_count &&
            exp.result.matching_count != actual.matching_count) {
            mismatch = true;
            hit_diff = true;
        }
        if (exp.has_record_count && exp.result.record_count != actual.record_count) {
            mismatch = true;
            record_diff = true;
        }
        if (exp.has_weighted_sum && exp.own_weighted_sum != actual_weighted) {
            mismatch = true;
        }
        if (exp.has_merged_weighted_sum &&
            exp.result.merged_weighted_sum != actual.merged_weighted_sum) {
            mismatch = true;
            merged_diff = true;
            ++comparison.weighted_bias_entries;
        }
        if (exp.has_excluded_count &&
            exp.result.excluded_count != actual.excluded_count) {
            mismatch = true;
            excluded_diff = true;
        }
        if (exp.has_occurrences && exp.occurrences != group.query_ids.size()) {
            mismatch = true;
        }
        if (!mismatch) {
            continue;
        }
        ++comparison.diff_queries;
        add_rerun_batch(comparison, row.batch_id);
        diff << classify(hit_diff, record_diff, excluded_diff, boundary_diff,
                         merged_diff, group.query_ids.size())
             << '\t' << row.query_id << '\t' << escape_field(row.batch_id) << '\t'
             << batches_display(group) << '\t' << escape_field(group.fragment) << '\t'
             << (exp.has_min ? format_u128(exp.result.min_entry_id) : "NA") << '\t'
             << actual.min_entry_id << '\t'
             << (exp.has_max ? format_u128(exp.result.max_entry_id) : "NA") << '\t'
             << actual.max_entry_id << '\t'
             << (exp.has_hit_count ? format_u128(exp.result.hit_count) : "NA") << '\t'
             << actual.hit_count << '\t'
             << (exp.has_matching_count ? format_u128(exp.result.matching_count) : "NA")
             << '\t' << actual.matching_count << '\t'
             << (exp.has_record_count ? format_u128(exp.result.record_count) : "NA")
             << '\t' << actual.record_count << '\t'
             << (exp.has_weighted_sum ? format_u128(exp.own_weighted_sum) : "NA")
             << '\t' << format_u128(actual_weighted) << '\t'
             << (exp.has_merged_weighted_sum
                     ? format_u128(exp.result.merged_weighted_sum)
                     : "NA")
             << '\t' << format_u128(actual.merged_weighted_sum) << '\t'
             << (exp.has_excluded_count ? format_u128(exp.result.excluded_count) : "NA")
             << '\t' << actual.excluded_count << '\t' << group.query_ids.size()
             << '\n';
    }

    for (const auto& [query_id, exp] : expected) {
        if (seen.find(query_id) != seen.end()) {
            continue;
        }
        ++comparison.extra_expected;
        ++comparison.diff_queries;
        diff << "extra_expected\t" << query_id << "\tNA\tNA\t"
             << (exp.has_fragment ? escape_field(exp.fragment) : "NA") << '\t'
             << (exp.has_min ? format_u128(exp.result.min_entry_id) : "NA")
             << "\tNA\t"
             << (exp.has_max ? format_u128(exp.result.max_entry_id) : "NA")
             << "\tNA\t"
             << (exp.has_hit_count ? format_u128(exp.result.hit_count) : "NA")
             << "\tNA\t"
             << (exp.has_matching_count ? format_u128(exp.result.matching_count) : "NA")
             << "\tNA\t"
             << (exp.has_record_count ? format_u128(exp.result.record_count) : "NA")
             << "\tNA\t"
             << (exp.has_weighted_sum ? format_u128(exp.own_weighted_sum) : "NA")
             << "\tNA\t"
             << (exp.has_merged_weighted_sum
                     ? format_u128(exp.result.merged_weighted_sum)
                     : "NA")
             << "\tNA\t"
             << (exp.has_excluded_count ? format_u128(exp.result.excluded_count) : "NA")
             << "\tNA\t"
             << (exp.has_occurrences ? std::to_string(exp.occurrences) : "NA") << '\n';
    }
    std::sort(comparison.rerun_batches.begin(), comparison.rerun_batches.end());
    return comparison;
}

} // namespace gsk
