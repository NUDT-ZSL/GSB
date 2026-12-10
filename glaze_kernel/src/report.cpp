#include "glaze/report.hpp"

#include <fstream>
#include <iomanip>
#include <sstream>
#include <stdexcept>

namespace glaze {
namespace {

std::string csv_escape(const std::string& value) {
    if (value.find_first_of(",\"\n\r;") == std::string::npos) {
        return value;
    }
    std::string output = "\"";
    for (char ch : value) {
        if (ch == '"') {
            output.push_back('"');
        }
        output.push_back(ch);
    }
    output.push_back('"');
    return output;
}

std::string join_u64(const std::vector<u64>& values, char separator) {
    std::ostringstream out;
    for (std::size_t i = 0; i < values.size(); ++i) {
        if (i != 0) {
            out << separator;
        }
        out << values[i];
    }
    return out.str();
}

std::string join_u32(const std::vector<u32>& values, char separator) {
    std::ostringstream out;
    for (std::size_t i = 0; i < values.size(); ++i) {
        if (i != 0) {
            out << separator;
        }
        out << values[i];
    }
    return out.str();
}

void write_code_state_json(std::ostream& out, const CodeState& state) {
    if (state.ended) {
        out << "{\"state\":\"end\",\"code\":null}";
    } else {
        out << "{\"state\":\"code\",\"code\":" << state.code << "}";
    }
}

void write_batch_conflict_json(std::ostream& out, const BatchAccount& batch) {
    if (!batch.conflict.present) {
        out << "null";
        return;
    }
    out << "{"
        << "\"kind\":" << json_escape(batch.conflict.kind) << ','
        << "\"first_position_zero_based\":" << batch.conflict.position << ','
        << "\"first_ordinal_one_based\":" << batch.conflict.ordinal << ','
        << "\"batch_state\":" << (batch.conflict.batch_state.ended ? "\"end\"" : "\"code\"")
        << ',';
    if (batch.conflict.batch_state.ended) {
        out << "\"batch_code\":null,";
    } else {
        out << "\"batch_code\":" << batch.conflict.batch_state.code << ',';
    }
    out << "\"anchor_batch_id\":" << batch.conflict.anchor_batch_id << ','
        << "\"anchor_state\":" << (batch.conflict.anchor_state.ended ? "\"end\"" : "\"code\"")
        << ',';
    if (batch.conflict.anchor_state.ended) {
        out << "\"anchor_code\":null";
    } else {
        out << "\"anchor_code\":" << batch.conflict.anchor_state.code;
    }
    out << '}';
}

void write_group_conflict_json(std::ostream& out, const GroupConflict& conflict) {
    if (!conflict.present) {
        out << "null";
        return;
    }
    out << '{'
        << "\"position_zero_based\":" << conflict.position << ','
        << "\"ordinal_one_based\":" << conflict.ordinal << ','
        << "\"sides\":[";
    for (std::size_t i = 0; i < conflict.sides.size(); ++i) {
        const ConflictSide& side = conflict.sides[i];
        if (i != 0) {
            out << ',';
        }
        out << '{'
            << "\"state\":" << (side.ended ? "\"end\"" : "\"code\"") << ','
            << "\"code\":" << (side.ended ? std::string("null") : std::to_string(side.code))
            << ",\"batch_ids\":[" << join_u64(side.batch_ids, ',') << "]}";
    }
    out << "],\"involved_batch_ids\":[" << join_u64(conflict.involved_batch_ids, ',')
        << "]}";
}

void open_output(std::ofstream& out, const std::string& path) {
    out.open(path, std::ios::binary | std::ios::trunc);
    if (!out) {
        throw std::runtime_error("cannot write output file " + path);
    }
}

}  // namespace

std::string json_escape(std::string_view value) {
    std::string output;
    output.reserve(value.size() + 8);
    output.push_back('"');
    for (char raw : value) {
        const unsigned char ch = static_cast<unsigned char>(raw);
        switch (ch) {
            case '"': output += "\\\""; break;
            case '\\': output += "\\\\"; break;
            case '\b': output += "\\b"; break;
            case '\f': output += "\\f"; break;
            case '\n': output += "\\n"; break;
            case '\r': output += "\\r"; break;
            case '\t': output += "\\t"; break;
            default:
                if (ch < 0x20) {
                    char buffer[7];
                    std::snprintf(buffer, sizeof(buffer), "\\u%04x", ch);
                    output += buffer;
                } else {
                    output.push_back(raw);
                }
                break;
        }
    }
    output.push_back('"');
    return output;
}

void write_canonical_json(const AnalysisResult& result, const std::string& path) {
    std::ofstream out;
    open_output(out, path);
    out << "{\n"
        << "  \"schema\": \"glaze-prefix-family-canonical/v1\",\n"
        << "  \"policy\": {\"name\": " << json_escape(result.summary.policy)
        << ", \"cutoff\": " << result.summary.cutoff << "},\n"
        << "  \"corpus\": {\"input_paths\": [";
    for (std::size_t i = 0; i < result.input_paths.size(); ++i) {
        if (i != 0) {
            out << ',';
        }
        out << json_escape(result.input_paths[i]);
    }
    out << "], \"batch_count\": " << result.summary.batch_count
        << ", \"total_codes\": " << result.summary.total_codes << "},\n"
        << "  \"batches\": [\n";

    for (std::size_t i = 0; i < result.batches.size(); ++i) {
        const BatchAccount& batch = result.batches[i];
        out << "    {\n"
            << "      \"sort_position\": " << batch.sort_position << ",\n"
            << "      \"batch_id\": " << batch.batch_id << ",\n"
            << "      \"batch_label\": " << json_escape(batch_label(batch.batch_id)) << ",\n"
            << "      \"group_id\": " << json_escape(group_label(batch.group_index)) << ",\n"
            << "      \"group_lcp\": " << batch.group_lcp << ",\n"
            << "      \"length\": " << batch.reduction.length << ",\n"
            << "      \"reductions\": {\"code_sum\": " << format_u128(batch.reduction.sum)
            << ", \"min_code\": " << batch.reduction.min_code
            << ", \"max_code\": " << batch.reduction.max_code
            << ", \"distinct_codes\": " << batch.reduction.distinct_codes
            << ", \"duplicate_excess\": " << batch.reduction.duplicate_excess
            << ", \"duplicate_value_count\": " << batch.reduction.duplicate_value_count
            << "},\n"
            << "      \"lcp_with_group_anchor\": " << batch.anchor_lcp << ",\n"
            << "      \"first_conflict\": ";
        write_batch_conflict_json(out, batch);
        out << ",\n"
            << "      \"group_common_conflict_position\": ";
        if (batch.group_conflict_position == kInvalidIndex) {
            out << "null";
        } else {
            out << batch.group_conflict_position;
        }
        out << ",\n      \"group_conflict_state\": ";
        write_code_state_json(out, batch.group_conflict_state);
        out << "\n    }";
        if (i + 1 != result.batches.size()) {
            out << ',';
        }
        out << '\n';
    }

    out << "  ],\n  \"groups\": [\n";
    for (std::size_t i = 0; i < result.groups.size(); ++i) {
        const GroupAccount& group = result.groups[i];
        out << "    {\n"
            << "      \"group_index\": " << group.index << ",\n"
            << "      \"group_id\": " << json_escape(group.group_id) << ",\n"
            << "      \"lcp\": " << group.lcp << ",\n"
            << "      \"batch_count\": " << group.batch_ids.size() << ",\n"
            << "      \"batch_ids\": [" << join_u64(group.batch_ids, ',') << "],\n"
            << "      \"common_prefix\": [" << join_u32(group.common_prefix, ',') << "],\n"
            << "      \"length_min\": " << group.length_min << ",\n"
            << "      \"length_max\": " << group.length_max << ",\n"
            << "      \"length_sum\": " << group.length_sum << ",\n"
            << "      \"reductions\": {\"code_count\": " << group.reduction.length
            << ", \"code_sum\": " << format_u128(group.reduction.sum)
            << ", \"min_code\": " << group.reduction.min_code
            << ", \"max_code\": " << group.reduction.max_code
            << ", \"within_batch_distinct_code_sum\": " << group.reduction.distinct_codes
            << ", \"within_batch_duplicate_excess_sum\": "
            << group.reduction.duplicate_excess
            << ", \"within_batch_duplicate_value_count_sum\": "
            << group.reduction.duplicate_value_count
            << "},\n"
            << "      \"duplicate_excess\": " << group.duplicate_excess << ",\n"
            << "      \"exact_sequence_count\": " << group.exact_sequence_count << ",\n"
            << "      \"duplicate_sequence_extra\": " << group.duplicate_sequence_extra
            << ",\n      \"conflict\": ";
        write_group_conflict_json(out, group.conflict);
        out << "\n    }";
        if (i + 1 != result.groups.size()) {
            out << ',';
        }
        out << '\n';
    }

    out << "  ],\n  \"batch_conflicts\": [\n";
    bool first_conflict = true;
    for (const BatchAccount& batch : result.batches) {
        if (!batch.conflict.present) {
            continue;
        }
        if (!first_conflict) {
            out << ",\n";
        }
        first_conflict = false;
        out << "    {\"batch_id\": " << batch.batch_id
            << ", \"batch_label\": " << json_escape(batch_label(batch.batch_id))
            << ", \"group_id\": " << json_escape(group_label(batch.group_index))
            << ", \"conflict\": ";
        write_batch_conflict_json(out, batch);
        out << '}';
    }
    if (!first_conflict) {
        out << '\n';
    }
    out << "  ],\n"
        << "  \"summary\": {\"batch_count\": " << result.summary.batch_count
        << ", \"group_count\": " << result.summary.group_count
        << ", \"total_codes\": " << result.summary.total_codes
        << ", \"batch_conflict_count\": " << result.summary.batch_conflict_count
        << ", \"group_conflict_count\": " << result.summary.group_conflict_count
        << ", \"duplicate_sequence_extra\": " << result.summary.duplicate_sequence_extra
        << "}\n}\n";
    if (!out) {
        throw std::runtime_error("failed writing canonical JSON " + path);
    }
}

void write_batch_accounts_jsonl(const AnalysisResult& result, const std::string& path) {
    std::ofstream out;
    open_output(out, path);
    for (const BatchAccount& batch : result.batches) {
        out << '{'
            << "\"sort_position\":" << batch.sort_position
            << ",\"batch_id\":" << batch.batch_id
            << ",\"batch_label\":" << json_escape(batch_label(batch.batch_id))
            << ",\"group_id\":" << json_escape(group_label(batch.group_index))
            << ",\"group_lcp\":" << batch.group_lcp
            << ",\"length\":" << batch.reduction.length
            << ",\"code_sum\":" << format_u128(batch.reduction.sum)
            << ",\"min_code\":" << batch.reduction.min_code
            << ",\"max_code\":" << batch.reduction.max_code
            << ",\"distinct_codes\":" << batch.reduction.distinct_codes
            << ",\"duplicate_excess\":" << batch.reduction.duplicate_excess
            << ",\"lcp_with_anchor\":" << batch.anchor_lcp
            << ",\"first_conflict\":";
        write_batch_conflict_json(out, batch);
        out << "}\n";
    }
}

void write_batches_csv(const AnalysisResult& result, const std::string& path) {
    std::ofstream out;
    open_output(out, path);
    out << "sort_position,batch_id,batch_label,group_id,group_lcp,length,code_sum,"
           "min_code,max_code,distinct_codes,duplicate_excess,duplicate_value_count,"
           "lcp_with_anchor,first_conflict_position,first_ordinal,conflict_kind,"
           "batch_state,batch_code,anchor_batch_id,anchor_state,anchor_code,"
           "group_common_conflict_position\n";
    for (const BatchAccount& batch : result.batches) {
        const BatchConflict& conflict = batch.conflict;
        std::vector<std::string> fields;
        fields.reserve(22);
        fields.push_back(std::to_string(batch.sort_position));
        fields.push_back(std::to_string(batch.batch_id));
        fields.push_back(batch_label(batch.batch_id));
        fields.push_back(group_label(batch.group_index));
        fields.push_back(std::to_string(batch.group_lcp));
        fields.push_back(std::to_string(batch.reduction.length));
        fields.push_back(format_u128(batch.reduction.sum));
        fields.push_back(std::to_string(batch.reduction.min_code));
        fields.push_back(std::to_string(batch.reduction.max_code));
        fields.push_back(std::to_string(batch.reduction.distinct_codes));
        fields.push_back(std::to_string(batch.reduction.duplicate_excess));
        fields.push_back(std::to_string(batch.reduction.duplicate_value_count));
        fields.push_back(std::to_string(batch.anchor_lcp));
        if (conflict.present) {
            fields.push_back(std::to_string(conflict.position));
            fields.push_back(std::to_string(conflict.ordinal));
            fields.push_back(conflict.kind);
            fields.push_back(conflict.batch_state.ended ? "end" : "code");
            fields.push_back(conflict.batch_state.ended
                                 ? std::string()
                                 : std::to_string(conflict.batch_state.code));
            fields.push_back(std::to_string(conflict.anchor_batch_id));
            fields.push_back(conflict.anchor_state.ended ? "end" : "code");
            fields.push_back(conflict.anchor_state.ended
                                 ? std::string()
                                 : std::to_string(conflict.anchor_state.code));
        } else {
            for (int i = 0; i < 8; ++i) {
                fields.emplace_back();
            }
        }
        fields.push_back(batch.group_conflict_position == kInvalidIndex
                             ? std::string()
                             : std::to_string(batch.group_conflict_position));
        for (std::size_t i = 0; i < fields.size(); ++i) {
            if (i != 0) {
                out << ',';
            }
            out << csv_escape(fields[i]);
        }
        out << '\n';
    }
}

void write_groups_csv(const AnalysisResult& result, const std::string& path) {
    std::ofstream out;
    open_output(out, path);
    out << "group_id,group_index,lcp,batch_count,batch_ids,common_prefix,"
           "length_min,length_max,length_sum,code_count,code_sum,min_code,max_code,"
           "within_batch_distinct_sum,duplicate_excess,exact_sequence_count,"
           "duplicate_sequence_extra,group_conflict_position,conflict_sides\n";
    for (const GroupAccount& group : result.groups) {
        std::string sides;
        for (const ConflictSide& side : group.conflict.sides) {
            if (!sides.empty()) {
                sides += '|';
            }
            sides += side.ended ? "end" : ("code:" + std::to_string(side.code));
            sides += ":[" + join_u64(side.batch_ids, ',') + ']';
        }
        out << csv_escape(group.group_id) << ','
            << group.index << ','
            << group.lcp << ','
            << group.batch_ids.size() << ','
            << csv_escape(join_u64(group.batch_ids, '|')) << ','
            << csv_escape(join_u32(group.common_prefix, '|')) << ','
            << group.length_min << ','
            << group.length_max << ','
            << group.length_sum << ','
            << group.reduction.length << ','
            << format_u128(group.reduction.sum) << ','
            << group.reduction.min_code << ','
            << group.reduction.max_code << ','
            << group.reduction.distinct_codes << ','
            << group.duplicate_excess << ','
            << group.exact_sequence_count << ','
            << group.duplicate_sequence_extra << ',';
        if (group.conflict.present) {
            out << group.conflict.position << ',' << csv_escape(sides) << '\n';
        } else {
            out << ",\n";
        }
    }
}

void write_batch_conflicts_csv(const AnalysisResult& result, const std::string& path) {
    std::ofstream out;
    open_output(out, path);
    out << "batch_id,batch_label,group_id,position_zero_based,ordinal_one_based,kind,"
           "batch_state,batch_code,anchor_batch_id,anchor_state,anchor_code\n";
    for (const BatchAccount& batch : result.batches) {
        const BatchConflict& conflict = batch.conflict;
        if (!conflict.present) {
            continue;
        }
        out << batch.batch_id << ','
            << csv_escape(batch_label(batch.batch_id)) << ','
            << csv_escape(group_label(batch.group_index)) << ','
            << conflict.position << ','
            << conflict.ordinal << ','
            << csv_escape(conflict.kind) << ','
            << (conflict.batch_state.ended ? "end" : "code") << ',';
        if (conflict.batch_state.ended) {
            out << ',';
        } else {
            out << conflict.batch_state.code << ',';
        }
        out << conflict.anchor_batch_id << ','
            << (conflict.anchor_state.ended ? "end" : "code") << ',';
        if (conflict.anchor_state.ended) {
            out << '\n';
        } else {
            out << conflict.anchor_state.code << '\n';
        }
    }
}

void write_group_conflicts_csv(const AnalysisResult& result, const std::string& path) {
    std::ofstream out;
    open_output(out, path);
    out << "group_id,group_lcp,position_zero_based,ordinal_one_based,side_index,"
           "conflict_state,conflict_code,batch_ids\n";
    for (const GroupAccount& group : result.groups) {
        if (!group.conflict.present) {
            continue;
        }
        for (std::size_t side_index = 0; side_index < group.conflict.sides.size();
             ++side_index) {
            const ConflictSide& side = group.conflict.sides[side_index];
            out << csv_escape(group.group_id) << ','
                << group.lcp << ','
                << group.conflict.position << ','
                << group.conflict.ordinal << ','
                << side_index << ','
                << (side.ended ? "end" : "code") << ',';
            if (side.ended) {
                out << ',';
            } else {
                out << side.code << ',';
            }
            out << csv_escape(join_u64(side.batch_ids, '|')) << '\n';
        }
    }
}

void write_batch_observations_csv(const AnalysisResult& result, const std::string& path) {
    std::ofstream out;
    open_output(out, path);
    out << "batch_id,batch_label,length,processing_elapsed_ns,rss_kib_after_batch\n";
    for (const BatchObservation& observation : result.observations) {
        out << observation.batch_id << ','
            << csv_escape(batch_label(observation.batch_id)) << ','
            << observation.length << ','
            << observation.processing_elapsed_ns << ','
            << observation.rss_kib_after_batch << '\n';
    }
}

}  // namespace glaze
