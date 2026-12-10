#include <algorithm>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <map>
#include <set>
#include <sstream>
#include <stdexcept>
#include <string>
#include <string_view>
#include <vector>

namespace {

using u64 = std::uint64_t;
using u128 = unsigned __int128;

struct Entry {
    u64 id = 0;
    std::string volume;
    std::string text;
    u64 records = 0;
    bool active = true;
};

struct Row {
    u64 query_id = 0;
    std::string batch_id;
    std::string fragment;
    u64 weight = 0;
    std::size_t group = 0;
};

struct BatchAudit {
    std::string batch_id;
    u64 occurrences = 0;
};

struct Group {
    std::string fragment;
    std::vector<u64> query_ids;
    std::vector<BatchAudit> batches;
    u128 weight_sum = 0;
    u64 hits = 0;
    u64 matching = 0;
    u64 records = 0;
    u64 excluded = 0;
    u64 min_id = 0;
    u64 max_id = 0;
    u64 matching_min = 0;
    u64 matching_max = 0;
};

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

std::string lower_normalize(std::string value) {
    value = trim(std::move(value));
    for (char& ch : value) {
        if (ch == ' ' || ch == '-') {
            ch = '_';
        } else {
            ch = static_cast<char>(std::tolower(static_cast<unsigned char>(ch)));
        }
    }
    return value;
}

std::vector<std::string> split_tsv(const std::string& line) {
    std::vector<std::string> fields;
    std::size_t begin = 0;
    while (true) {
        const std::size_t tab = line.find('\t', begin);
        if (tab == std::string::npos) {
            fields.push_back(line.substr(begin));
            break;
        }
        fields.push_back(line.substr(begin, tab - begin));
        begin = tab + 1;
    }
    return fields;
}

std::string unescape(std::string_view value) {
    std::string out;
    for (std::size_t i = 0; i < value.size(); ++i) {
        if (value[i] != '\\') {
            out.push_back(value[i]);
            continue;
        }
        if (i + 1 >= value.size()) {
            throw std::runtime_error("dangling escape");
        }
        switch (value[++i]) {
        case '\\': out.push_back('\\'); break;
        case 't': out.push_back('\t'); break;
        case 'n': out.push_back('\n'); break;
        case 'r': out.push_back('\r'); break;
        default: throw std::runtime_error("bad escape");
        }
    }
    return out;
}

std::string escape(std::string_view value) {
    std::string out;
    for (char ch : value) {
        if (ch == '\\') {
            out += "\\\\";
        } else if (ch == '\t') {
            out += "\\t";
        } else if (ch == '\n') {
            out += "\\n";
        } else if (ch == '\r') {
            out += "\\r";
        } else {
            out.push_back(ch);
        }
    }
    return out;
}

u64 parse_u64(const std::string& raw, const std::string& path, std::size_t line) {
    const std::string text = trim(raw);
    std::size_t used = 0;
    unsigned long long value = 0;
    try {
        value = std::stoull(text, &used, 10);
    } catch (const std::exception&) {
        throw std::runtime_error(path + ":" + std::to_string(line) + ": invalid integer");
    }
    if (used != text.size()) {
        throw std::runtime_error(path + ":" + std::to_string(line) +
                                 ": trailing integer text");
    }
    return static_cast<u64>(value);
}

std::size_t column(const std::vector<std::string>& header,
                   const std::vector<std::string>& aliases) {
    for (std::size_t i = 0; i < header.size(); ++i) {
        const std::string normalized = lower_normalize(header[i]);
        if (std::find(aliases.begin(), aliases.end(), normalized) != aliases.end()) {
            return i;
        }
    }
    throw std::runtime_error("missing expected column");
}

std::vector<Entry> read_entries(const std::string& path) {
    std::ifstream input(path, std::ios::binary);
    if (!input) {
        throw std::runtime_error("cannot open " + path);
    }
    std::string line;
    std::getline(input, line);
    if (!line.empty() && line.back() == '\r') {
        line.pop_back();
    }
    const std::vector<std::string> header = split_tsv(line);
    const std::size_t id_col = column(header, {"entry_id", "id", "编号", "条目编号"});
    const std::size_t volume_col =
        column(header, {"volume", "juan", "scroll", "卷次", "卷号"});
    const std::size_t text_col =
        column(header, {"text", "glyph", "string", "字形", "字形串"});
    const std::size_t record_col =
        column(header, {"records", "record_count", "count", "校勘记录条数", "记录数"});
    const std::size_t active_col =
        column(header, {"active", "status", "valid", "状态", "作废标记"});
    std::vector<Entry> entries;
    std::size_t line_no = 1;
    std::set<u64> ids;
    while (std::getline(input, line)) {
        ++line_no;
        if (!line.empty() && line.back() == '\r') {
            line.pop_back();
        }
        if (line.empty()) {
            continue;
        }
        const std::vector<std::string> fields = split_tsv(line);
        Entry entry;
        entry.id = parse_u64(fields.at(id_col), path, line_no);
        if (!ids.insert(entry.id).second) {
            throw std::runtime_error(path + ": duplicate id");
        }
        entry.volume = unescape(fields.at(volume_col));
        entry.text = unescape(fields.at(text_col));
        entry.records = parse_u64(fields.at(record_col), path, line_no);
        const std::string status = lower_normalize(fields.at(active_col));
        entry.active = status == "active" || status == "1" || status == "true" ||
                       status == "valid" || status == "有效";
        if (!entry.active && !(status == "void" || status == "0" ||
                               status == "false" || status == "invalid" ||
                               status == "作废" || status == "已作废")) {
            throw std::runtime_error(path + ":" + std::to_string(line_no) +
                                     ": invalid status");
        }
        entries.push_back(std::move(entry));
    }
    return entries;
}

struct LoadedQueries {
    std::vector<Row> rows;
    std::vector<Group> groups;
};

LoadedQueries read_queries(const std::string& path) {
    std::ifstream input(path, std::ios::binary);
    if (!input) {
        throw std::runtime_error("cannot open " + path);
    }
    std::string line;
    std::getline(input, line);
    if (!line.empty() && line.back() == '\r') {
        line.pop_back();
    }
    const std::vector<std::string> header = split_tsv(line);
    const std::size_t qid_col = column(header, {"query_id", "qid", "id", "查询编号"});
    const std::size_t batch_col =
        column(header, {"batch_id", "batch", "batch_no", "批号"});
    const std::size_t fragment_col =
        column(header, {"fragment", "query", "glyph_fragment", "片段", "查询片段"});
    const std::size_t weight_col =
        column(header, {"weight", "query_weight", "权重", "查询权重"});

    LoadedQueries result;
    std::map<std::string, std::size_t> group_map;
    std::set<u64> query_ids;
    std::size_t line_no = 1;
    while (std::getline(input, line)) {
        ++line_no;
        if (!line.empty() && line.back() == '\r') {
            line.pop_back();
        }
        if (line.empty()) {
            continue;
        }
        const std::vector<std::string> fields = split_tsv(line);
        Row row;
        row.query_id = parse_u64(fields.at(qid_col), path, line_no);
        if (!query_ids.insert(row.query_id).second) {
            throw std::runtime_error(path + ": duplicate query_id");
        }
        row.batch_id = unescape(fields.at(batch_col));
        row.fragment = unescape(fields.at(fragment_col));
        row.weight = parse_u64(fields.at(weight_col), path, line_no);
        auto found = group_map.find(row.fragment);
        if (found == group_map.end()) {
            row.group = result.groups.size();
            group_map.emplace(row.fragment, row.group);
            Group group;
            group.fragment = row.fragment;
            result.groups.push_back(std::move(group));
        } else {
            row.group = found->second;
        }
        result.groups[row.group].weight_sum += static_cast<u128>(row.weight);
        result.rows.push_back(std::move(row));
    }

    for (const Row& row : result.rows) {
        Group& group = result.groups[row.group];
        group.query_ids.push_back(row.query_id);
        auto batch_it = std::find_if(
            group.batches.begin(), group.batches.end(),
            [&](const BatchAudit& audit) { return audit.batch_id == row.batch_id; });
        if (batch_it == group.batches.end()) {
            group.batches.push_back(BatchAudit{row.batch_id, 1});
        } else {
            ++batch_it->occurrences;
        }
    }
    for (Group& group : result.groups) {
        std::sort(group.query_ids.begin(), group.query_ids.end());
        std::sort(group.batches.begin(), group.batches.end(),
                  [](const BatchAudit& lhs, const BatchAudit& rhs) {
                      return lhs.batch_id < rhs.batch_id;
                  });
    }
    std::sort(result.rows.begin(), result.rows.end(), [](const Row& lhs, const Row& rhs) {
        return lhs.query_id < rhs.query_id;
    });
    return result;
}

bool suffix_hit(const std::string& text, const std::string& fragment) {
    if (fragment.size() > text.size()) {
        return false;
    }
    return std::memcmp(text.data() + text.size() - fragment.size(), fragment.data(),
                       fragment.size()) == 0;
}

void check(const std::vector<Entry>& entries, LoadedQueries& queries) {
    for (Group& group : queries.groups) {
        for (const Entry& entry : entries) {
            if (!suffix_hit(entry.text, group.fragment)) {
                continue;
            }
            ++group.matching;
            if (group.matching_min == 0 || entry.id < group.matching_min) {
                group.matching_min = entry.id;
            }
            if (entry.id > group.matching_max) {
                group.matching_max = entry.id;
            }
            if (!entry.active) {
                ++group.excluded;
                continue;
            }
            ++group.hits;
            group.records += entry.records;
            if (group.min_id == 0 || entry.id < group.min_id) {
                group.min_id = entry.id;
            }
            if (entry.id > group.max_id) {
                group.max_id = entry.id;
            }
        }
    }
}

std::string format_u128(u128 value) {
    if (value == 0) {
        return "0";
    }
    std::string out;
    while (value != 0) {
        out.push_back(static_cast<char>('0' + static_cast<unsigned>(value % 10)));
        value /= 10;
    }
    std::reverse(out.begin(), out.end());
    return out;
}

std::string batches_display(const Group& group) {
    std::string out;
    for (const BatchAudit& audit : group.batches) {
        if (!out.empty()) {
            out.push_back('|');
        }
        out += escape(audit.batch_id) + ":" + std::to_string(audit.occurrences);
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

void write_results(const std::string& path, const LoadedQueries& queries) {
    std::ofstream out(path, std::ios::binary);
    if (!out) {
        throw std::runtime_error("cannot write " + path);
    }
    out << "query_id\tbatch_id\tfragment\toccurrence_count\tbatches\t"
           "occurrence_weight\tgroup_weight\thit_count\tmatching_count\t"
           "record_count\tweighted_sum\tmerged_weighted_sum\tmin_entry_id\t"
           "max_entry_id\texcluded_count\n";
    for (const Row& row : queries.rows) {
        const Group& group = queries.groups[row.group];
        const u128 weighted =
            static_cast<u128>(row.weight) * static_cast<u128>(group.records);
        out << row.query_id << '\t' << escape(row.batch_id) << '\t'
            << escape(group.fragment) << '\t' << group.query_ids.size() << '\t'
            << batches_display(group) << '\t' << row.weight << '\t'
            << format_u128(group.weight_sum) << '\t' << group.hits << '\t'
            << group.matching << '\t' << group.records << '\t'
            << format_u128(weighted) << '\t'
            << format_u128(group.weight_sum * static_cast<u128>(group.records))
            << '\t' << group.min_id << '\t' << group.max_id << '\t'
            << group.excluded << '\n';
    }
}

void write_groups(const std::string& path, const LoadedQueries& queries) {
    std::vector<std::size_t> order(queries.groups.size());
    for (std::size_t i = 0; i < order.size(); ++i) {
        order[i] = i;
    }
    std::sort(order.begin(), order.end(), [&](std::size_t lhs, std::size_t rhs) {
        return queries.groups[lhs].fragment < queries.groups[rhs].fragment;
    });
    std::ofstream out(path, std::ios::binary);
    out << "group_no\tfragment\tquery_ids\toccurrences\tbatch_breakdown\t"
           "group_weight\thit_count\tmatching_count\trecord_count\tweighted_sum\t"
           "min_entry_id\tmax_entry_id\texcluded_count\n";
    for (std::size_t i = 0; i < order.size(); ++i) {
        const Group& group = queries.groups[order[i]];
        out << (i + 1) << '\t' << escape(group.fragment) << '\t'
            << ids_display(group.query_ids) << '\t' << group.query_ids.size() << '\t'
            << batches_display(group) << '\t' << format_u128(group.weight_sum) << '\t'
            << group.hits << '\t' << group.matching << '\t' << group.records << '\t'
            << format_u128(group.weight_sum * static_cast<u128>(group.records)) << '\t'
            << group.min_id << '\t' << group.max_id << '\t' << group.excluded << '\n';
    }
}

void write_global(const std::string& path, const LoadedQueries& queries) {
    u128 own = 0;
    u128 merged = 0;
    u128 records = 0;
    u128 matching = 0;
    u64 hits = 0;
    u64 excluded = 0;
    for (const Row& row : queries.rows) {
        const Group& group = queries.groups[row.group];
        own += static_cast<u128>(row.weight) * static_cast<u128>(group.records);
    }
    for (const Group& group : queries.groups) {
        merged += group.weight_sum * static_cast<u128>(group.records);
        records += static_cast<u128>(group.records);
        matching += static_cast<u128>(group.matching);
        hits += group.hits;
        excluded += group.excluded;
    }
    const double ratio =
        queries.rows.empty()
            ? 0.0
            : 1.0 - static_cast<double>(queries.groups.size()) /
                        static_cast<double>(queries.rows.size());
    std::ofstream out(path, std::ios::binary);
    out << "query_count\tunique_fragments\toccurrences\thit_count_sum\t"
           "matching_count_sum\trecord_count_sum\town_weighted_sum\t"
           "merged_weighted_sum\texcluded_count_sum\tduplicate_ratio\n"
        << queries.rows.size() << '\t' << queries.groups.size() << '\t'
        << queries.rows.size() << '\t' << hits << '\t' << format_u128(matching)
        << '\t' << format_u128(records) << '\t' << format_u128(own) << '\t'
        << format_u128(merged) << '\t' << excluded << '\t' << std::setprecision(12)
        << ratio << '\n';
}

void write_excluded(const std::string& path, const std::vector<Entry>& entries,
                    const LoadedQueries& queries) {
    std::vector<std::size_t> order(queries.groups.size());
    for (std::size_t i = 0; i < order.size(); ++i) {
        order[i] = i;
    }
    std::sort(order.begin(), order.end(), [&](std::size_t lhs, std::size_t rhs) {
        return queries.groups[lhs].fragment < queries.groups[rhs].fragment;
    });
    std::ofstream out(path, std::ios::binary);
    out << "group_no\tquery_ids\tbatches\tfragment\tentry_id\tvolume\t"
           "sorted_position\tactive_min_entry_id\tactive_max_entry_id\t"
           "matching_min_entry_id\tmatching_max_entry_id\n";
    for (std::size_t i = 0; i < order.size(); ++i) {
        const Group& group = queries.groups[order[i]];
        for (std::size_t pos = 0; pos < entries.size(); ++pos) {
            const Entry& entry = entries[pos];
            if (entry.active || !suffix_hit(entry.text, group.fragment)) {
                continue;
            }
            out << (i + 1) << '\t' << ids_display(group.query_ids) << '\t'
                << batches_display(group) << '\t' << escape(group.fragment) << '\t'
                << entry.id << '\t' << escape(entry.volume) << '\t' << pos << '\t'
                << group.min_id << '\t' << group.max_id << '\t' << group.matching_min
                << '\t' << group.matching_max << '\n';
        }
    }
}

struct Options {
    std::string entries;
    std::string queries;
    std::string out;
    std::string out_dir;
};

Options parse(int argc, char** argv) {
    Options options;
    for (int i = 1; i < argc; ++i) {
        const std::string arg = argv[i];
        if (i + 1 >= argc) {
            throw std::runtime_error("missing value for " + arg);
        }
        const std::string value = argv[++i];
        if (arg == "--entries") {
            options.entries = value;
        } else if (arg == "--queries") {
            options.queries = value;
        } else if (arg == "--out") {
            options.out = value;
        } else if (arg == "--out-dir") {
            options.out_dir = value;
        } else {
            throw std::runtime_error("unknown option " + arg);
        }
    }
    if (options.entries.empty() || options.queries.empty()) {
        throw std::runtime_error("--entries and --queries are required");
    }
    if (options.out.empty() && options.out_dir.empty()) {
        throw std::runtime_error("--out or --out-dir is required");
    }
    return options;
}

} // namespace

int main(int argc, char** argv) {
    try {
        const Options options = parse(argc, argv);
        std::vector<Entry> entries = read_entries(options.entries);
        LoadedQueries queries = read_queries(options.queries);
        check(entries, queries);
        if (!options.out.empty()) {
            write_results(options.out, queries);
        }
        if (!options.out_dir.empty()) {
            std::filesystem::create_directories(options.out_dir);
            write_results(options.out_dir + "/results.tsv", queries);
            write_groups(options.out_dir + "/groups.tsv", queries);
            write_global(options.out_dir + "/global.tsv", queries);
            write_excluded(options.out_dir + "/excluded.tsv", entries, queries);
        }
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "naive_checker: " << error.what() << '\n';
        return 1;
    }
}
