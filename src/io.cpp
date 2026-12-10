#include "io.hpp"

#include <algorithm>
#include <cctype>
#include <fstream>
#include <limits>
#include <sstream>
#include <stdexcept>
#include <unordered_set>

namespace gsk {
namespace {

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

std::string normalize_header(std::string value) {
    value = trim(std::move(value));
    if (value.size() >= 3 &&
        static_cast<unsigned char>(value[0]) == 0xef &&
        static_cast<unsigned char>(value[1]) == 0xbb &&
        static_cast<unsigned char>(value[2]) == 0xbf) {
        value.erase(0, 3);
    }
    std::string out;
    out.reserve(value.size());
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

std::vector<std::string> split_csv(const std::string& line) {
    std::vector<std::string> fields;
    std::string field;
    bool quoted = false;
    for (std::size_t i = 0; i < line.size(); ++i) {
        const char ch = line[i];
        if (quoted) {
            if (ch == '"' && i + 1 < line.size() && line[i + 1] == '"') {
                field.push_back('"');
                ++i;
            } else if (ch == '"') {
                quoted = false;
            } else {
                field.push_back(ch);
            }
        } else if (ch == '"') {
            quoted = true;
        } else if (ch == ',') {
            fields.push_back(field);
            field.clear();
        } else {
            field.push_back(ch);
        }
    }
    fields.push_back(field);
    return fields;
}

enum class Delimiter { Tab, Comma };

Delimiter detect_delimiter(const std::string& line) {
    return line.find('\t') != std::string::npos ? Delimiter::Tab
                                                : Delimiter::Comma;
}

std::vector<std::string> split_line(const std::string& line, Delimiter delimiter) {
    return delimiter == Delimiter::Tab ? split_tsv(line) : split_csv(line);
}

u64 parse_u64(const std::string& text, const std::string& path, std::size_t line,
              const char* what, bool allow_zero) {
    if (text.empty()) {
        throw std::runtime_error(path + ":" + std::to_string(line) +
                                 ": empty integer for " + what);
    }
    std::size_t consumed = 0;
    unsigned long long value = 0;
    try {
        value = std::stoull(text, &consumed, 10);
    } catch (const std::exception&) {
        throw std::runtime_error(path + ":" + std::to_string(line) +
                                 ": invalid integer for " + what);
    }
    if (consumed != text.size()) {
        throw std::runtime_error(path + ":" + std::to_string(line) +
                                 ": trailing characters for " + what);
    }
    if (!allow_zero && value == 0) {
        throw std::runtime_error(path + ":" + std::to_string(line) +
                                 ": " + what + " must be positive");
    }
    return static_cast<u64>(value);
}

bool parse_active(const std::string& raw, const std::string& path, std::size_t line) {
    const std::string value = normalize_header(raw);
    if (value == "active" || value == "1" || value == "true" || value == "valid" ||
        value == "ok" || value == "enabled" || value == "有效" || value == "启用") {
        return true;
    }
    if (value == "void" || value == "0" || value == "false" || value == "invalid" ||
        value == "inactive" || value == "disabled" || value == "deleted" ||
        value == "作废" || value == "已作废") {
        return false;
    }
    throw std::runtime_error(path + ":" + std::to_string(line) +
                             ": invalid active/void marker '" + raw + "'");
}

bool is_entry_header(const std::vector<std::string>& fields) {
    bool id = false;
    bool text = false;
    bool volume = false;
    bool records = false;
    bool active = false;
    for (const std::string& raw : fields) {
        const std::string field = normalize_header(raw);
        id = id || field == "entry_id" || field == "id" || field == "entry" ||
             field == "编号" || field == "条目编号";
        text = text || field == "text" || field == "glyph" || field == "string" ||
               field == "form" || field == "字形" || field == "字形串";
        volume = volume || field == "volume" || field == "juan" || field == "scroll" ||
                 field == "volume_id" || field == "卷次" || field == "卷号";
        records = records || field == "records" || field == "record_count" ||
                  field == "correction_records" || field == "count" ||
                  field == "校勘记录条数" || field == "记录数";
        active = active || field == "active" || field == "status" ||
                 field == "valid" || field == "state" || field == "状态" ||
                 field == "作废标记";
    }
    return id && text && records && active && volume;
}

bool is_query_header(const std::vector<std::string>& fields) {
    bool qid = false;
    bool batch = false;
    bool fragment = false;
    bool weight = false;
    for (const std::string& raw : fields) {
        const std::string field = normalize_header(raw);
        qid = qid || field == "query_id" || field == "qid" || field == "id" ||
              field == "查询编号";
        batch = batch || field == "batch_id" || field == "batch" ||
                field == "batch_no" || field == "批号";
        fragment = fragment || field == "fragment" || field == "query" ||
                   field == "glyph_fragment" || field == "片段" || field == "查询片段";
        weight = weight || field == "weight" || field == "query_weight" ||
                 field == "权重" || field == "查询权重";
    }
    return qid && batch && fragment && weight;
}

std::size_t find_column(const std::vector<std::string>& header,
                        const std::vector<std::string>& aliases,
                        const std::string& path) {
    for (std::size_t i = 0; i < header.size(); ++i) {
        const std::string normalized = normalize_header(header[i]);
        if (std::find(aliases.begin(), aliases.end(), normalized) != aliases.end()) {
            return i;
        }
    }
    std::string joined;
    for (const std::string& alias : aliases) {
        if (!joined.empty()) {
            joined += "/";
        }
        joined += alias;
    }
    throw std::runtime_error(path + ": missing required column " + joined);
}

std::string field_or_empty(const std::vector<std::string>& fields, std::size_t index) {
    return index < fields.size() ? fields[index] : std::string();
}

} // namespace

std::vector<Entry> read_entries_file(const std::string& path) {
    std::ifstream input(path, std::ios::binary);
    if (!input) {
        throw std::runtime_error("cannot open entries file: " + path);
    }
    std::string first_line;
    if (!std::getline(input, first_line)) {
        throw std::runtime_error(path + ": empty entries file");
    }
    if (!first_line.empty() && first_line.back() == '\r') {
        first_line.pop_back();
    }
    const Delimiter delimiter = detect_delimiter(first_line);
    std::vector<std::string> first_fields = split_line(first_line, delimiter);
    const bool has_header = is_entry_header(first_fields);
    const std::vector<std::string> header =
        has_header ? first_fields : std::vector<std::string>{};

    std::size_t idx_id = 0;
    std::size_t idx_volume = 1;
    std::size_t idx_text = 2;
    std::size_t idx_records = 3;
    std::size_t idx_active = 4;
    if (has_header) {
        idx_id = find_column(header, {"entry_id", "id", "entry", "编号", "条目编号"}, path);
        idx_volume =
            find_column(header, {"volume", "juan", "scroll", "volume_id", "卷次", "卷号"}, path);
        idx_text = find_column(header, {"text", "glyph", "string", "form", "字形", "字形串"}, path);
        idx_records =
            find_column(header, {"records", "record_count", "correction_records", "count",
                                 "校勘记录条数", "记录数"}, path);
        idx_active =
            find_column(header, {"active", "status", "valid", "state", "状态", "作废标记"}, path);
    }

    std::vector<Entry> entries;
    entries.reserve(1024);
    std::size_t line_no = has_header ? 1 : 0;
    std::string line;
    while (std::getline(input, line)) {
        ++line_no;
        if (!line.empty() && line.back() == '\r') {
            line.pop_back();
        }
        if (line.empty()) {
            continue;
        }
        std::vector<std::string> fields = split_line(line, delimiter);
        const std::size_t needed =
            std::max({idx_id, idx_volume, idx_text, idx_records, idx_active}) + 1;
        if (fields.size() < needed) {
            throw std::runtime_error(path + ":" + std::to_string(line_no) +
                                     ": expected at least " + std::to_string(needed) +
                                     " fields");
        }
        Entry entry;
        entry.id =
            parse_u64(trim(unescape_field(fields[idx_id])), path, line_no, "entry_id", false);
        entry.volume = unescape_field(trim(field_or_empty(fields, idx_volume)));
        std::string text = unescape_field(trim(field_or_empty(fields, idx_text)));
        entry.reverse_text.assign(text.rbegin(), text.rend());
        entry.records =
            parse_u64(trim(unescape_field(field_or_empty(fields, idx_records))), path, line_no,
                      "record_count", true);
        entry.active =
            parse_active(trim(unescape_field(field_or_empty(fields, idx_active))), path, line_no);
        entries.push_back(std::move(entry));
    }

    std::vector<u64> ids;
    ids.reserve(entries.size());
    for (const Entry& entry : entries) {
        ids.push_back(entry.id);
    }
    std::sort(ids.begin(), ids.end());
    for (std::size_t i = 1; i < ids.size(); ++i) {
        if (ids[i] == ids[i - 1]) {
            throw std::runtime_error(path + ": duplicate entry_id " + std::to_string(ids[i]));
        }
    }
    return entries;
}

QueryBatch read_queries_file(const std::string& path) {
    std::ifstream input(path, std::ios::binary);
    if (!input) {
        throw std::runtime_error("cannot open queries file: " + path);
    }
    std::string first_line;
    if (!std::getline(input, first_line)) {
        throw std::runtime_error(path + ": empty queries file");
    }
    if (!first_line.empty() && first_line.back() == '\r') {
        first_line.pop_back();
    }
    const Delimiter delimiter = detect_delimiter(first_line);
    std::vector<std::string> first_fields = split_line(first_line, delimiter);
    const bool has_header = is_query_header(first_fields);
    const std::vector<std::string> header =
        has_header ? first_fields : std::vector<std::string>{};

    std::size_t idx_qid = 0;
    std::size_t idx_batch = 1;
    std::size_t idx_fragment = 2;
    std::size_t idx_weight = 3;
    if (has_header) {
        idx_qid = find_column(header, {"query_id", "qid", "id", "查询编号"}, path);
        idx_batch =
            find_column(header, {"batch_id", "batch", "batch_no", "批号"}, path);
        idx_fragment =
            find_column(header, {"fragment", "query", "glyph_fragment", "片段", "查询片段"}, path);
        idx_weight =
            find_column(header, {"weight", "query_weight", "权重", "查询权重"}, path);
    }

    QueryBatch batch;
    batch.rows.reserve(1024);
    std::unordered_set<u64> query_ids;
    query_ids.reserve(4096);
    std::size_t line_no = has_header ? 1 : 0;
    std::string line;
    while (std::getline(input, line)) {
        ++line_no;
        if (!line.empty() && line.back() == '\r') {
            line.pop_back();
        }
        if (line.empty()) {
            continue;
        }
        std::vector<std::string> fields = split_line(line, delimiter);
        const std::size_t needed =
            std::max({idx_qid, idx_batch, idx_fragment, idx_weight}) + 1;
        if (fields.size() < needed) {
            throw std::runtime_error(path + ":" + std::to_string(line_no) +
                                     ": expected at least " + std::to_string(needed) +
                                     " fields");
        }
        QueryRow row;
        row.query_id = parse_u64(trim(unescape_field(fields[idx_qid])), path, line_no,
                                 "query_id", false);
        if (!query_ids.insert(row.query_id).second) {
            throw std::runtime_error(path + ":" + std::to_string(line_no) +
                                     ": duplicate query_id " +
                                     std::to_string(row.query_id));
        }
        row.batch_id = unescape_field(trim(field_or_empty(fields, idx_batch)));
        if (row.batch_id.empty()) {
            throw std::runtime_error(path + ":" + std::to_string(line_no) +
                                     ": batch_id must not be empty");
        }
        row.fragment = unescape_field(field_or_empty(fields, idx_fragment));
        row.weight = parse_u64(
            trim(unescape_field(field_or_empty(fields, idx_weight))), path, line_no, "weight",
            true);
        batch.rows.push_back(std::move(row));
    }
    group_queries(batch);
    return batch;
}

} // namespace gsk
