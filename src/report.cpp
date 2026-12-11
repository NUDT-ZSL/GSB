#include "ink/report.hpp"

#include <algorithm>
#include <ostream>
#include <string>

namespace ink {

std::string json_escape(std::string_view value) {
    static constexpr char hex[] = "0123456789abcdef";
    std::string out;
    out.reserve(value.size() + 8);
    for (unsigned char c : value) {
        switch (c) {
            case '"':
                out += "\\\"";
                break;
            case '\\':
                out += "\\\\";
                break;
            case '\b':
                out += "\\b";
                break;
            case '\f':
                out += "\\f";
                break;
            case '\n':
                out += "\\n";
                break;
            case '\r':
                out += "\\r";
                break;
            case '\t':
                out += "\\t";
                break;
            default:
                if (c < 0x20) {
                    out += "\\u00";
                    out.push_back(hex[c >> 4]);
                    out.push_back(hex[c & 0x0f]);
                } else {
                    out.push_back(static_cast<char>(c));
                }
                break;
        }
    }
    return out;
}

namespace {

void write_quoted(std::ostream& out, std::string_view value) {
    out << '"' << json_escape(value) << '"';
}

void write_budget_hit(std::ostream& out, const BudgetHit& hit) {
    out << "{\"category\":";
    write_quoted(out, hit.category);
    out << ",\"level\":" << hit.level << ",\"byte_position\":"
        << hit.byte_position << '}';
}

void write_reason(std::ostream& out, const Reason& reason) {
    out << "{\"category\":";
    write_quoted(out, reason.category);
    out << ",\"level\":" << reason.level << ",\"byte_range\":["
        << reason.byte_range.begin << ',' << reason.byte_range.end
        << "],\"detail\":";
    write_quoted(out, reason.detail);
    out << '}';
}

void write_string_array(std::ostream& out,
                        const std::vector<std::string>& values) {
    out << '[';
    for (std::size_t i = 0; i < values.size(); ++i) {
        if (i != 0) {
            out << ',';
        }
        write_quoted(out, values[i]);
    }
    out << ']';
}

void write_notification(std::ostream& out, const Notification& notification,
                        bool compact) {
    out << "{\"sequence\":" << notification.sequence << ",\"message_id\":";
    write_quoted(out, notification.message_id);
    out << ",\"print_id\":";
    write_quoted(out, notification.print_id);
    out << ",\"order_id\":";
    write_quoted(out, notification.order_id);
    out << ",\"byte_start\":" << notification.bytes.begin
        << ",\"byte_end\":" << notification.bytes.end
        << ",\"declared_depth\":" << notification.declared_depth
        << ",\"actual_depth\":" << notification.actual_depth
        << ",\"member_count\":" << notification.member_count
        << ",\"max_members_per_object\":"
        << notification.max_members_per_object << ",\"expanded_value\":";
    write_quoted(out, notification.expanded_value);
    out << ",\"expanded_bytes\":" << notification.expanded_bytes
        << ",\"marker\":";
    write_quoted(out, notification.marker);
    out << ",\"ref\":";
    if (notification.has_ref) {
        write_quoted(out, notification.ref);
    } else {
        out << "null";
    }
    out << ",\"shape\":";
    write_quoted(out, shape_name(notification.shape));
    out << ",\"budget_hits\":[";
    for (std::size_t i = 0; i < notification.budget_hits.size(); ++i) {
        if (i != 0) {
            out << ',';
        }
        write_budget_hit(out, notification.budget_hits[i]);
    }
    out << "],\"cycle\":{\"on_cycle\":"
        << (notification.on_cycle ? "true" : "false")
        << ",\"reaches_cycle\":"
        << (notification.reaches_cycle ? "true" : "false") << ",\"path\":";
    write_string_array(out, notification.cycle_path);
    out << "},\"duplicate_id\":"
        << (notification.duplicate_id ? "true" : "false")
        << ",\"truncated\":" << (notification.truncated ? "true" : "false")
        << ",\"malformed\":" << (notification.malformed ? "true" : "false")
        << ",\"verdict\":";
    write_quoted(out, verdict_name(notification.verdict));
    out << ",\"reasons\":[";
    for (std::size_t i = 0; i < notification.reasons.size(); ++i) {
        if (i != 0) {
            out << ',';
        }
        write_reason(out, notification.reasons[i]);
    }
    out << "]}";
    if (!compact) {
        out << '\n';
    }
}

}  // namespace

void write_ledger_json(std::ostream& out, const SessionResult& result,
                       std::string_view source_name, bool include_chunks) {
    out << "{\"schema\":";
    write_quoted(out, kSchema);
    out << ",\"source\":";
    write_quoted(out, source_name);
    out << ",\"budgets\":{\"max_depth\":" << result.budgets.max_depth
        << ",\"max_members_per_object\":"
        << result.budgets.max_members_per_object
        << ",\"max_expanded_bytes\":" << result.budgets.max_expanded_bytes
        << ",\"max_frame_bytes\":" << result.budgets.max_frame_bytes << "},";
    out << "\"summary\":{\"stream_bytes\":" << result.summary.stream_bytes
        << ",\"notification_count\":" << result.summary.notification_count
        << ",\"direct_ingest\":" << result.summary.direct_ingest
        << ",\"return_for_resend\":" << result.summary.return_for_resend
        << ",\"truncated\":" << result.summary.truncated
        << ",\"malformed\":" << result.summary.malformed
        << ",\"duplicate_id\":" << result.summary.duplicate_id
        << ",\"on_cycle\":" << result.summary.on_cycle
        << ",\"reaches_cycle\":" << result.summary.reaches_cycle
        << ",\"depth_budget_hits\":" << result.summary.depth_budget_hits
        << ",\"member_budget_hits\":" << result.summary.member_budget_hits
        << ",\"volume_budget_hits\":" << result.summary.volume_budget_hits
        << ",\"declared_depth_mismatch\":"
        << result.summary.declared_depth_mismatch
        << ",\"empty_params\":" << result.summary.empty_params
        << ",\"single_member\":" << result.summary.single_member << "},";
    out << "\"processing\":{\"elapsed_ns\":" << result.elapsed_ns
        << ",\"peak_rss_kib\":" << result.peak_rss_kib
        << ",\"chunks\":" << result.chunk_stats.chunks
        << ",\"chunk_p50_ns\":" << result.chunk_stats.p50_ns
        << ",\"chunk_p99_ns\":" << result.chunk_stats.p99_ns
        << ",\"chunk_max_ns\":" << result.chunk_stats.max_ns << "},";
    out << "\"notifications\":[";
    if (!result.notifications.empty()) {
        out << '\n';
    }
    for (std::size_t i = 0; i < result.notifications.size(); ++i) {
        if (i != 0) {
            out << ",\n";
        }
        write_notification(out, result.notifications[i], false);
    }
    out << "]";
    if (include_chunks) {
        out << ",\"chunk_metrics\":[";
        for (std::size_t i = 0; i < result.chunk_metrics.size(); ++i) {
            if (i != 0) {
                out << ',';
            }
            const ChunkMetric& metric = result.chunk_metrics[i];
            out << "{\"index\":" << metric.index << ",\"bytes\":"
                << metric.bytes << ",\"completed_notifications\":"
                << metric.completed_notifications << ",\"duration_ns\":"
                << metric.duration_ns << '}';
        }
        out << ']';
    }
    out << "}\n";
}

void write_return_jsonl(std::ostream& out, const SessionResult& result) {
    for (const Notification& notification : result.notifications) {
        if (notification.verdict == Verdict::DirectIngest) {
            continue;
        }
        out << "{\"sequence\":" << notification.sequence << ",\"message_id\":";
        write_quoted(out, notification.message_id);
        out << ",\"print_id\":";
        write_quoted(out, notification.print_id);
        out << ",\"order_id\":";
        write_quoted(out, notification.order_id);
        out << ",\"byte_range\":[" << notification.bytes.begin << ','
            << notification.bytes.end << "],\"stopped_level\":";
        std::uint32_t level = notification.actual_depth;
        if (!notification.reasons.empty()) {
            level = notification.reasons.front().level;
        }
        out << level << ",\"categories\":[";
        for (std::size_t i = 0; i < notification.reasons.size(); ++i) {
            if (i != 0) {
                out << ',';
            }
            write_quoted(out, notification.reasons[i].category);
        }
        out << "],\"cycle_path\":";
        write_string_array(out, notification.cycle_path);
        out << ",\"budget_hits\":[";
        for (std::size_t i = 0; i < notification.budget_hits.size(); ++i) {
            if (i != 0) {
                out << ',';
            }
            write_budget_hit(out, notification.budget_hits[i]);
        }
        out << "]}\n";
    }
}

void write_ingest_jsonl(std::ostream& out, const SessionResult& result) {
    for (const Notification& notification : result.notifications) {
        if (notification.verdict != Verdict::DirectIngest) {
            continue;
        }
        out << "{\"sequence\":" << notification.sequence << ",\"message_id\":";
        write_quoted(out, notification.message_id);
        out << ",\"print_id\":";
        write_quoted(out, notification.print_id);
        out << ",\"order_id\":";
        write_quoted(out, notification.order_id);
        out << ",\"byte_range\":[" << notification.bytes.begin << ','
            << notification.bytes.end << "]}\n";
    }
}

}  // namespace ink
