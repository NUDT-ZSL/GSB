#include "fish_review/model.hpp"

#include <filesystem>
#include <fstream>
#include <iomanip>
#include <ostream>
#include <sstream>
#include <string_view>

namespace fish {

namespace {

std::string json_escape(std::string_view value) {
    std::string result;
    result.reserve(value.size() + 8);
    for (const unsigned char ch : value) {
        switch (ch) {
            case '"':
                result += "\\\"";
                break;
            case '\\':
                result += "\\\\";
                break;
            case '\b':
                result += "\\b";
                break;
            case '\f':
                result += "\\f";
                break;
            case '\n':
                result += "\\n";
                break;
            case '\r':
                result += "\\r";
                break;
            case '\t':
                result += "\\t";
                break;
            default:
                if (ch < 0x20) {
                    std::ostringstream escaped;
                    escaped << "\\u" << std::hex << std::setw(4)
                            << std::setfill('0') << static_cast<int>(ch);
                    result += escaped.str();
                } else {
                    result.push_back(static_cast<char>(ch));
                }
                break;
        }
    }
    return result;
}

std::string quote(std::string_view value) {
    return "\"" + json_escape(value) + "\"";
}

void json_bool(std::ostream& stream, bool value) {
    stream << (value ? "true" : "false");
}

void json_counts(std::ostream& stream, const CountSet& counts) {
    stream << "{\"total_fish\":" << counts.total_fish
           << ",\"active_fish\":" << counts.active_fish
           << ",\"ratio\":" << std::setprecision(12) << counts.ratio << "}";
}

std::string csv_escape(std::string_view value) {
    if (value.find_first_of(",\"\n\r") == std::string_view::npos) {
        return std::string(value);
    }
    std::string result = "\"";
    for (const char ch : value) {
        if (ch == '"') {
            result += "\"\"";
        } else {
            result.push_back(ch);
        }
    }
    result += "\"";
    return result;
}

void ensure_parent(const std::string& path) {
    if (path.empty()) {
        return;
    }
    const std::filesystem::path file_path(path);
    const std::filesystem::path parent = file_path.parent_path();
    if (!parent.empty()) {
        std::filesystem::create_directories(parent);
    }
}

void write_text(const std::string& path, const std::string& content) {
    if (path.empty()) {
        return;
    }
    ensure_parent(path);
    std::ofstream stream(path, std::ios::binary);
    stream << content;
}

std::string percent(double ratio) {
    std::ostringstream stream;
    stream << std::fixed << std::setprecision(2) << (ratio * 100.0) << "%";
    return stream.str();
}

std::string fixed(double value, int precision) {
    std::ostringstream stream;
    stream << std::fixed << std::setprecision(precision) << value;
    return stream.str();
}

}  // namespace

std::string result_to_json(const ReviewResult& result) {
    std::ostringstream stream;
    stream << std::setprecision(12);
    stream << "{\n";
    stream << "  \"schema\":" << quote(result.schema) << ",\n";
    stream << "  \"input_dir\":" << quote(result.input_dir) << ",\n";
    stream << "  \"ledger_path\":" << quote(result.ledger_path) << ",\n";
    stream << "  \"config\":{\"active_share_threshold\":"
           << result.config.active_share_threshold << ",\"archive_cutoff\":"
           << result.config.archive_cutoff << ",\"boundary_band\":"
           << result.config.boundary_band << ",\"dispute_delta_pp\":"
           << result.config.dispute_delta_pp << "},\n";
    stream << "  \"timing\":{\"wall_ms\":" << result.timing.wall_ms
           << ",\"process_ms\":" << result.timing.process_ms
           << ",\"rows\":" << result.timing.rows
           << ",\"rows_per_second\":" << result.timing.rows_per_second
           << ",\"peak_rss_kib\":" << result.timing.peak_rss_kib
           << ",\"peak_rss_mib\":" << result.timing.peak_rss_mib
           << ",\"threads\":" << result.timing.threads
           << ",\"parse_errors\":" << result.timing.parse_errors
           << ",\"iterations\":" << result.timing.iterations
           << ",\"mean_batch_ms\":" << result.timing.mean_batch_ms
           << ",\"p95_batch_ms\":" << result.timing.p95_batch_ms
           << ",\"max_batch_ms\":" << result.timing.max_batch_ms
           << ",\"min_batch_ms\":" << result.timing.min_batch_ms
           << ",\"avg_rows_per_second\":" << result.timing.avg_rows_per_second
           << "},\n";
    const Validation& validation = result.validation;
    stream << "  \"validation\":{\"cells_total\":" << validation.cells_total
           << ",\"cells_admissible\":" << validation.cells_admissible
           << ",\"cells_inadmissible\":" << validation.cells_inadmissible
           << ",\"inadmissible_share\":" << validation.inadmissible_share
           << ",\"fact_active_difference\":"
           << validation.fact_active_difference
           << ",\"fact_total_difference\":"
           << validation.fact_total_difference
           << ",\"cells_count_mismatch\":" << validation.cells_count_mismatch
           << ",\"max_grouping_delta_pp\":"
           << validation.max_grouping_delta_pp
           << ",\"order_inversions_cell\":"
           << validation.order_inversions_cell
           << ",\"order_inversions_pool\":"
           << validation.order_inversions_pool << ",\"modes_not_flattened\":";
    json_bool(stream, validation.modes_not_flattened);
    stream << ",\"zero_active_fish\":" << validation.zero_active_fish
           << ",\"single_segment_fish\":" << validation.single_segment_fish
           << ",\"retained_fish_total\":" << validation.retained_fish_total
           << ",\"duplicate_rows\":" << validation.duplicate_rows
           << ",\"bad_completeness_segments\":"
           << validation.bad_completeness_segments
           << ",\"missing_slots\":" << validation.missing_slots
           << ",\"global_pool_fish\":" << validation.global_pool_fish
           << ",\"global_zero_active_fish\":"
           << validation.global_zero_active_fish
           << ",\"global_single_segment_fish\":"
           << validation.global_single_segment_fish << "},\n";
    stream << "  \"drift\":{\"any_detected\":";
    json_bool(stream, result.drift.any_detected);
    stream << ",\"first_pool\":" << quote(result.drift.first_pool)
           << ",\"start_seg\":" << result.drift.start_segment
           << ",\"first_effect_score\":" << result.drift.first_effect_score
           << ",\"pools\":[";
    for (std::size_t index = 0; index < result.drift.pools.size(); ++index) {
        if (index != 0) {
            stream << ",";
        }
        const DriftPoolResult& pool = result.drift.pools[index];
        stream << "{\"pool_id\":" << quote(pool.pool_id)
               << ",\"detected\":";
        json_bool(stream, pool.detected);
        stream << ",\"start_seg\":" << pool.start_segment
               << ",\"effect\":" << pool.effect << ",\"score\":" << pool.score
               << ",\"bins\":" << pool.bins << "}";
    }
    stream << "]},\n";
    stream << "  \"archive_pools\":[";
    for (std::size_t index = 0; index < result.archive_pools.size(); ++index) {
        if (index != 0) {
            stream << ",";
        }
        stream << quote(result.archive_pools[index]);
    }
    stream << "],\n  \"recheck_pools\":[";
    for (std::size_t index = 0; index < result.recheck_pools.size(); ++index) {
        if (index != 0) {
            stream << ",";
        }
        stream << quote(result.recheck_pools[index]);
    }
    stream << "],\n  \"inadmissible_pools\":[";
    for (std::size_t index = 0; index < result.inadmissible_pools.size();
         ++index) {
        if (index != 0) {
            stream << ",";
        }
        stream << quote(result.inadmissible_pools[index]);
    }
    stream << "],\n  \"cells\":[\n";
    for (std::size_t index = 0; index < result.cells.size(); ++index) {
        const CellResult& cell = result.cells[index];
        if (index != 0) {
            stream << ",\n";
        }
        stream << "    {\"pool_id\":" << quote(cell.pool_id)
               << ",\"slot_id\":" << quote(cell.slot_id)
               << ",\"in_dimension\":";
        json_bool(stream, cell.in_dimension);
        stream << ",\"has_records\":";
        json_bool(stream, cell.has_records);
        stream << ",\"raw_rows\":" << cell.raw_rows
               << ",\"duplicate_rows\":" << cell.duplicate_rows
               << ",\"declared_missing_rows\":" << cell.declared_missing_rows
               << ",\"padding_rows\":" << cell.padding_rows
               << ",\"invalid_mask_rows\":" << cell.invalid_mask_rows
               << ",\"distinct_fish\":" << cell.distinct_fish
               << ",\"seg_range\":[" << cell.segment_min << ","
               << cell.segment_max << "],\"canonical\":";
        json_counts(stream, cell.canonical);
        stream << ",\"fish_mask\":";
        json_counts(stream, cell.fish_mask);
        stream << ",\"fish_strict\":";
        json_counts(stream, cell.fish_strict);
        stream << ",\"pool_mask\":";
        json_counts(stream, cell.pool_mask);
        stream << ",\"pool_strict\":";
        json_counts(stream, cell.pool_strict);
        stream << ",\"fact\":{\"has_fact\":";
        json_bool(stream, cell.fact.has_fact);
        stream << ",\"total_fish\":" << cell.fact.total_fish
               << ",\"active_fish\":" << cell.fact.active_fish
               << ",\"ratio\":" << cell.fact.ratio << ",\"admissible\":";
        json_bool(stream, cell.fact.admissible);
        stream << ",\"reason\":" << quote(cell.fact.reason)
               << ",\"count_diff\":"
               << (cell.fact.total_fish >= cell.canonical.total_fish
                       ? cell.fact.total_fish - cell.canonical.total_fish
                       : cell.canonical.total_fish - cell.fact.total_fish) +
                      (cell.fact.active_fish >= cell.canonical.active_fish
                           ? cell.fact.active_fish - cell.canonical.active_fish
                           : cell.canonical.active_fish - cell.fact.active_fish)
               << "},\"admissible\":";
        json_bool(stream, cell.admissible);
        stream << ",\"inadmissible_reason\":"
               << quote(cell.inadmissible_reason)
               << ",\"max_mode_delta_pp\":" << cell.max_mode_delta_pp
               << ",\"verdict\":" << quote(cell.verdict)
               << ",\"action\":" << quote(cell.action)
               << ",\"review_seg_range\":[" << cell.review_segment_min << ","
               << cell.review_segment_max << "],\"basis\":[";
        for (std::size_t basis_index = 0; basis_index < cell.basis.size();
             ++basis_index) {
            if (basis_index != 0) {
                stream << ",";
            }
            stream << quote(cell.basis[basis_index]);
        }
        stream << "],\"bad_segments\":[";
        for (std::size_t bad_index = 0; bad_index < cell.bad_segments.size();
             ++bad_index) {
            if (bad_index != 0) {
                stream << ",";
            }
            const BadSegment& bad = cell.bad_segments[bad_index];
            stream << "{\"line_no\":" << bad.line_no
                   << ",\"pool_id\":" << quote(bad.pool_id)
                   << ",\"slot_id\":" << quote(bad.slot_id)
                   << ",\"fish_id\":" << quote(bad.fish_id)
                   << ",\"seg_no\":" << bad.segment_no
                   << ",\"marker\":" << quote(bad.marker)
                   << ",\"reason\":" << quote(bad.reason) << "}";
        }
        stream << "]}";
    }
    stream << "\n  ]\n}\n";
    return stream.str();
}

std::string result_to_csv(const ReviewResult& result) {
    std::ostringstream stream;
    stream << "pool_id,slot_id,raw_rows,duplicate_rows,distinct_fish,"
              "canonical_total,canonical_active,canonical_ratio,"
              "fish_mask_ratio,fish_strict_ratio,pool_mask_ratio,"
              "pool_strict_ratio,fact_total,fact_active,fact_ratio,count_diff,"
              "max_mode_delta_pp,admissible,inadmissible_reason,verdict,action,"
              "review_seg_min,review_seg_max\n";
    for (const CellResult& cell : result.cells) {
        const std::uint64_t total_difference =
            cell.fact.total_fish >= cell.canonical.total_fish
                ? cell.fact.total_fish - cell.canonical.total_fish
                : cell.canonical.total_fish - cell.fact.total_fish;
        const std::uint64_t active_difference =
            cell.fact.active_fish >= cell.canonical.active_fish
                ? cell.fact.active_fish - cell.canonical.active_fish
                : cell.canonical.active_fish - cell.fact.active_fish;
        stream << csv_escape(cell.pool_id) << "," << csv_escape(cell.slot_id)
               << "," << cell.raw_rows << "," << cell.duplicate_rows << ","
               << cell.distinct_fish << "," << cell.canonical.total_fish << ","
               << cell.canonical.active_fish << ","
               << fixed(cell.canonical.ratio, 12) << ","
               << fixed(cell.fish_mask.ratio, 12) << ","
               << fixed(cell.fish_strict.ratio, 12) << ","
               << fixed(cell.pool_mask.ratio, 12) << ","
               << fixed(cell.pool_strict.ratio, 12) << ","
               << cell.fact.total_fish << "," << cell.fact.active_fish << ","
               << fixed(cell.fact.ratio, 12) << ","
               << (total_difference + active_difference) << ","
               << fixed(cell.max_mode_delta_pp, 6) << ","
               << (cell.admissible ? 1 : 0) << ","
               << csv_escape(cell.inadmissible_reason) << ","
               << csv_escape(cell.verdict) << "," << csv_escape(cell.action)
               << "," << cell.review_segment_min << ","
               << cell.review_segment_max << "\n";
    }
    return stream.str();
}

std::string result_to_markdown(const ReviewResult& result) {
    std::ostringstream stream;
    stream << "# 鱼苗短轨迹活动比例复核报告\n\n";
    stream << "- 台账：`" << result.ledger_path << "`\n";
    stream << "- 记录行数：" << result.timing.rows << "；处理耗时："
           << fixed(result.timing.wall_ms, 2) << " ms；吞吐："
           << fixed(result.timing.rows_per_second, 0) << " 行/秒；峰值 RSS："
           << fixed(result.timing.peak_rss_mib, 1) << " MiB\n\n";
    stream << "## 一致性底线\n\n";
    stream << "- 与逐池活动个体计数事实的活动数差合计："
           << result.validation.fact_active_difference
           << "；鱼只总数差合计：" << result.validation.fact_total_difference
           << "；不一致池次：" << result.validation.cells_count_mismatch
           << "\n";
    stream << "- 两口径最大逐池差值：" << fixed(result.validation.max_grouping_delta_pp, 3)
           << " 个百分点（界限 1.5）\n";
    stream << "- 四种口径/处置组合的次序反转：池时段 "
           << result.validation.order_inversions_cell << "、池级 "
           << result.validation.order_inversions_pool << "（均须为 0）\n";
    stream << "- 保留的全程零活动池-鱼个体："
           << result.validation.zero_active_fish << "；单轨迹池-鱼个体："
           << result.validation.single_segment_fish << "；分母鱼只-池次合计："
           << result.validation.retained_fish_total << "\n";
    stream << "- 去重重复行：" << result.validation.duplicate_rows
           << "；不可采信完整性异常段："
           << result.validation.bad_completeness_segments
           << "；整段缺测时段：" << result.validation.missing_slots
           << "；不可采信池时段占比："
           << fixed(result.validation.inadmissible_share * 100.0, 2)
           << "%（上限 20%）\n\n";
    stream << "## 漂移归属\n\n";
    if (result.drift.any_detected) {
        stream << "- 首现池：`" << result.drift.first_pool
               << "`；起始轨迹段序号：" << result.drift.start_segment << "\n";
        stream << "- 检出池：";
        for (const DriftPoolResult& pool : result.drift.pools) {
            if (pool.detected) {
                stream << pool.pool_id << "(seg≥" << pool.start_segment
                       << ",Δ=" << fixed(pool.effect, 3) << ") ";
            }
        }
        stream << "\n\n";
    } else {
        stream << "- 未检出显著漂移（误报池次为 0）。\n\n";
    }
    stream << "## 逐池逐时段裁定\n\n";
    stream << "| 池 | 时段 | 鱼总数 | 活动数 | 规范比例 | fish/mask | "
              "fish/strict | pool/mask | pool/strict | 最大口径差pp | 裁定 | 处置 |\n";
    stream << "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---|\n";
    for (const CellResult& cell : result.cells) {
        stream << "| " << cell.pool_id << " | " << cell.slot_id << " | "
               << cell.canonical.total_fish << " | "
               << cell.canonical.active_fish << " | "
               << percent(cell.canonical.ratio) << " | "
               << percent(cell.fish_mask.ratio) << " | "
               << percent(cell.fish_strict.ratio) << " | "
               << percent(cell.pool_mask.ratio) << " | "
               << percent(cell.pool_strict.ratio) << " | "
               << fixed(cell.max_mode_delta_pp, 2) << " | " << cell.verdict
               << " | " << cell.action << " |\n";
    }
    stream << "\n## 重采/复核范围清单\n\n";
    bool any = false;
    for (const CellResult& cell : result.cells) {
        if (cell.verdict == "ARCHIVE_OK") {
            continue;
        }
        any = true;
        stream << "- `" << cell.pool_id << "` / `" << cell.slot_id << "` ["
               << cell.verdict << "] 参与比较比例 "
               << percent(cell.canonical.ratio) << "（活动 "
               << cell.canonical.active_fish << "/" << cell.canonical.total_fish
               << "）；需复核轨迹段序号范围 [" << cell.review_segment_min << ", "
               << cell.review_segment_max << "]\n";
        for (const std::string& basis : cell.basis) {
            stream << "    - 依据：" << basis << "\n";
        }
        if (!cell.bad_segments.empty()) {
            stream << "    - 异常段：";
            for (const BadSegment& bad : cell.bad_segments) {
                stream << "行" << bad.line_no << " 鱼 " << bad.fish_id
                       << " seg=" << bad.segment_no << " 标记=`" << bad.marker
                       << "` " << bad.reason << "；";
            }
            stream << "\n";
        }
    }
    if (!any) {
        stream << "- 无。\n";
    }
    stream << "\n可入档池：";
    for (const std::string& pool : result.archive_pools) {
        stream << pool << " ";
    }
    stream << "\n\n需重采/复核池：";
    for (const std::string& pool : result.recheck_pools) {
        stream << pool << " ";
    }
    stream << "\n";
    return stream.str();
}

void write_outputs(const ReviewResult& result, const ReviewOptions& options) {
    const std::string json_path =
        options.json_path.empty()
            ? (options.out_dir.empty() ? std::string()
                                       : options.out_dir + "/result.json")
            : options.json_path;
    const std::string csv_path =
        options.csv_path.empty()
            ? (options.out_dir.empty()
                   ? std::string()
                   : options.out_dir + "/pool_slot_report.csv")
            : options.csv_path;
    const std::string bad_path =
        options.bad_segments_path.empty()
            ? (options.out_dir.empty()
                   ? std::string()
                   : options.out_dir + "/bad_segments.csv")
            : options.bad_segments_path;
    const std::string recheck_path =
        options.recheck_csv_path.empty()
            ? (options.out_dir.empty()
                   ? std::string()
                   : options.out_dir + "/recheck_list.csv")
            : options.recheck_csv_path;
    const std::string markdown_path =
        options.markdown_path.empty()
            ? (options.out_dir.empty() ? std::string()
                                       : options.out_dir + "/report.md")
            : options.markdown_path;
    if (options.skip_outputs) {
        return;
    }
    write_text(json_path, result_to_json(result));
    write_text(csv_path, result_to_csv(result));
    {
        std::ostringstream stream;
        stream << "line_no,pool_id,slot_id,fish_id,seg_no,marker,reason\n";
        for (const CellResult& cell : result.cells) {
            for (const BadSegment& bad : cell.bad_segments) {
                stream << bad.line_no << "," << csv_escape(bad.pool_id) << ","
                       << csv_escape(bad.slot_id) << ","
                       << csv_escape(bad.fish_id) << "," << bad.segment_no << ","
                       << csv_escape(bad.marker) << ","
                       << csv_escape(bad.reason) << "\n";
            }
        }
        write_text(bad_path, stream.str());
    }
    {
        std::ostringstream stream;
        stream << "pool_id,slot_id,verdict,action,canonical_ratio,active_fish,"
                  "total_fish,compared_ratio_fish_mask,compared_ratio_pool_mask,"
                  "max_mode_delta_pp,review_seg_min,review_seg_max,basis\n";
        for (const CellResult& cell : result.cells) {
            if (cell.verdict == "ARCHIVE_OK") {
                continue;
            }
            std::string basis;
            for (std::size_t index = 0; index < cell.basis.size(); ++index) {
                if (index != 0) {
                    basis += "；";
                }
                basis += cell.basis[index];
            }
            stream << csv_escape(cell.pool_id) << ","
                   << csv_escape(cell.slot_id) << "," << csv_escape(cell.verdict)
                   << "," << csv_escape(cell.action) << ","
                   << fixed(cell.canonical.ratio, 12) << ","
                   << cell.canonical.active_fish << ","
                   << cell.canonical.total_fish << ","
                   << fixed(cell.fish_mask.ratio, 12) << ","
                   << fixed(cell.pool_mask.ratio, 12) << ","
                   << fixed(cell.max_mode_delta_pp, 6) << ","
                   << cell.review_segment_min << "," << cell.review_segment_max
                   << "," << csv_escape(basis) << "\n";
        }
        write_text(recheck_path, stream.str());
    }
    write_text(markdown_path, result_to_markdown(result));
}

}  // namespace fish
