#include "ivk/parser.hpp"
#include "ivk/util.hpp"

#include <fstream>
#include <sstream>

namespace ivk {

namespace {

std::string read_text_file(const std::string& path) {
    std::ifstream input(path, std::ios::binary);
    if (!input) {
        throw FormatError("cannot open input file: " + path);
    }
    std::ostringstream buffer;
    buffer << input.rdbuf();
    if (!input.good() && !input.eof()) {
        throw FormatError("cannot read input file: " + path);
    }
    return buffer.str();
}

bool looks_like_comment_or_blank(const std::string& line) {
    const std::string trimmed = util::trim_copy(line);
    return trimmed.empty() || trimmed[0] == '#';
}

bool is_integer_text(const std::string& value) {
    const std::string text = util::trim_copy(value);
    if (text.empty()) {
        return false;
    }
    std::int64_t ignored = 0;
    const char* begin = text.data();
    const char* end = text.data() + text.size();
    auto [ptr, error] = std::from_chars(begin, end, ignored);
    return error == std::errc() && ptr == end;
}

std::vector<std::string> split_labels(const std::string& value) {
    std::vector<std::string> labels;
    std::string current;
    auto flush = [&]() {
        std::string label = util::trim_copy(current);
        if (!label.empty()) {
            labels.push_back(label);
        }
        current.clear();
    };
    for (char ch : value) {
        if (ch == ';' || ch == ',') {
            flush();
        } else {
            current.push_back(ch);
        }
    }
    flush();
    return labels;
}

}  // namespace

std::vector<SampleRecord> parse_samples_text(const std::string& text,
                                             const std::string& source_name) {
    std::vector<SampleRecord> samples;
    std::istringstream input(text);
    std::string line;
    while (std::getline(input, line)) {
        if (!line.empty() && line.back() == '\r') {
            line.pop_back();
        }
        if (looks_like_comment_or_blank(line)) {
            continue;
        }

        SampleRecord sample;
        if (line.find('\t') != std::string::npos) {
            std::vector<std::string> fields = util::split_delimited(line, '\t');
            if (fields.size() < 5) {
                throw FormatError(source_name +
                                  ": sample TSV requires at least 5 columns: id, group, "
                                  "site_count, positions, depths");
            }
            if (!is_integer_text(fields[2])) {
                const std::string lowered = util::trim_copy(fields[0]);
                if (lowered == "sample_id" || lowered == "id" ||
                    lowered == "sample" || lowered.find("sample") != std::string::npos) {
                    continue;
                }
                throw FormatError(source_name + ": invalid site_count '" + fields[2] + "'");
            }
            sample.sample_id = util::trim_copy(fields[0]);
            sample.group_label = util::trim_copy(fields[1]);
            const std::size_t site_count = util::parse_size(
                fields[2], source_name + ": site_count");
            sample.positions = util::parse_integer_list(
                fields[3], source_name + ": positions");
            sample.depths = util::parse_integer_list(
                fields[4], source_name + ": depths");
            if (fields.size() >= 6) {
                sample.labels = split_labels(fields[5]);
            }
            if (sample.sample_id.empty() || sample.group_label.empty()) {
                throw FormatError(source_name + ": sample id and group must be non-empty");
            }
            if (sample.positions.size() != site_count ||
                sample.depths.size() != site_count) {
                throw FormatError(source_name + ": sample " + sample.sample_id +
                                  " declares " + std::to_string(site_count) +
                                  " sites but lists " +
                                  std::to_string(sample.positions.size()) +
                                  " positions and " +
                                  std::to_string(sample.depths.size()) + " depths");
            }
            for (std::size_t i = 1; i < sample.positions.size(); ++i) {
                if (sample.positions[i - 1] > sample.positions[i]) {
                    throw FormatError(source_name + ": sample " + sample.sample_id +
                                      " positions are not ascending");
                }
                if (sample.depths[i] < 0) {
                    throw FormatError(source_name + ": negative read depth for sample " +
                                      sample.sample_id);
                }
            }
            if (!sample.depths.empty() && sample.depths[0] < 0) {
                throw FormatError(source_name + ": negative read depth for sample " +
                                  sample.sample_id);
            }
        } else {
            std::vector<std::string> tokens = util::split_whitespace(line);
            if (tokens.size() < 3 || !is_integer_text(tokens[2])) {
                throw FormatError(source_name +
                                  ": expected sample id, group, site count, then positions "
                                  "and depths");
            }
            sample.sample_id = tokens[0];
            sample.group_label = tokens[1];
            const std::size_t site_count = util::parse_size(tokens[2],
                                                            source_name + ": site count");
            if (tokens.size() != 3 + 2 * site_count) {
                throw FormatError(source_name + ": legacy sample line for " +
                                  sample.sample_id + " has wrong number of integers");
            }
            sample.positions.reserve(site_count);
            sample.depths.reserve(site_count);
            for (std::size_t i = 0; i < site_count; ++i) {
                sample.positions.push_back(util::parse_i64(
                    tokens[3 + i], source_name + ": position"));
                sample.depths.push_back(util::parse_i64(
                    tokens[3 + site_count + i], source_name + ": depth"));
            }
            for (std::size_t i = 1; i < sample.positions.size(); ++i) {
                if (sample.positions[i - 1] > sample.positions[i]) {
                    throw FormatError(source_name + ": sample " + sample.sample_id +
                                      " positions are not ascending");
                }
            }
        }
        if (sample.labels.empty()) {
            sample.labels.push_back(sample.group_label);
        } else if (std::find(sample.labels.begin(), sample.labels.end(),
                              sample.group_label) == sample.labels.end()) {
            sample.labels.insert(sample.labels.begin(), sample.group_label);
        }
        samples.push_back(std::move(sample));
    }
    return samples;
}

std::vector<IntervalDeclaration> parse_intervals_text(
    const std::string& text, const std::string& source_name) {
    std::vector<IntervalDeclaration> intervals;
    std::istringstream input(text);
    std::string line;
    while (std::getline(input, line)) {
        if (!line.empty() && line.back() == '\r') {
            line.pop_back();
        }
        if (looks_like_comment_or_blank(line)) {
            continue;
        }
        if (line.find('\t') == std::string::npos) {
            throw FormatError(source_name +
                              ": interval panel must be tab-separated: id, start, end, "
                              "target labels");
        }
        std::vector<std::string> fields = util::split_delimited(line, '\t');
        if (fields.size() < 4) {
            throw FormatError(source_name + ": interval row requires id, start, end, labels");
        }

        IntervalDeclaration interval;
        std::string labels_text;
        if (is_integer_text(fields[1])) {
            interval.interval_id = util::trim_copy(fields[0]);
            interval.start = util::parse_i64(fields[1], source_name + ": interval start");
            interval.end = util::parse_i64(fields[2], source_name + ": interval end");
            labels_text = fields[3];
        } else if (fields.size() >= 5 && is_integer_text(fields[2])) {
            interval.declaration_uid = util::trim_copy(fields[0]);
            interval.interval_id = util::trim_copy(fields[1]);
            interval.start = util::parse_i64(fields[2], source_name + ": interval start");
            interval.end = util::parse_i64(fields[3], source_name + ": interval end");
            labels_text = fields[4];
        } else {
            const std::string lowered = util::trim_copy(fields[0]);
            if (lowered == "interval_id" || lowered == "id" ||
                lowered.find("interval") != std::string::npos) {
                continue;
            }
            throw FormatError(source_name + ": cannot parse interval row: " + line);
        }

        if (interval.interval_id.empty()) {
            throw FormatError(source_name + ": interval id must be non-empty");
        }
        if (interval.start >= interval.end) {
            throw FormatError(source_name + ": interval " + interval.interval_id +
                              " must satisfy start < end for [start, end)");
        }
        interval.target_labels = split_labels(labels_text);
        interval.row_index = intervals.size();
        if (interval.declaration_uid.empty()) {
            interval.declaration_uid = interval.interval_id + "#" +
                                       std::to_string(interval.row_index + 1);
        }
        intervals.push_back(std::move(interval));
    }
    return intervals;
}

std::vector<SampleRecord> parse_samples_file(const std::string& path) {
    return parse_samples_text(read_text_file(path), path);
}

std::vector<IntervalDeclaration> parse_intervals_file(const std::string& path) {
    return parse_intervals_text(read_text_file(path), path);
}

std::vector<ViewSpec> make_depth_views(const std::vector<std::int64_t>& thresholds) {
    std::vector<ViewSpec> views;
    views.push_back({"coordinate", ViewKind::CoordinateMembership, 0});
    for (std::int64_t threshold : thresholds) {
        if (threshold < 0) {
            throw FormatError("read-depth threshold must be non-negative");
        }
        views.push_back({"depth_ge_" + std::to_string(threshold),
                         ViewKind::DepthAtLeast, threshold});
    }
    return views;
}

}  // namespace ivk
