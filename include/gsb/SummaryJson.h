#pragma once

#include <string>

#include "gsb/AccountJson.h"

namespace gsb {

inline JsonValue resyncEventToJson(const ResyncEvent& event) {
    JsonValue value = JsonValue::object();
    value["segment_index"] = event.segment_index;
    value["gap_start_byte"] = event.gap_start_byte;
    value["boundary_offset"] = event.boundary_offset;
    value["boundary_end_offset"] = event.boundary_end_offset;
    value["boundary_sequence"] = event.boundary_sequence;
    value["boundary_frame_id"] = event.boundary_frame_id;
    return value;
}

inline JsonValue decodeSummaryToJson(const DecodeSummary& summary) {
    JsonValue root = JsonValue::object();
    root["file_bytes"] = summary.file_bytes;
    root["frame_count"] = summary.frame_count;
    root["recovered_frames"] = summary.recovered_frames;
    root["unrecoverable_frames"] = summary.unrecoverable_frames;
    root["bit_corrected_frames"] = summary.bit_corrected_frames;
    root["extension_mismatch_frames"] = summary.extension_mismatch_frames;
    root["elapsed_ns"] = summary.elapsed_ns;
    root["elapsed_ms"] = static_cast<double>(summary.elapsed_ns) / 1'000'000.0;
    root["peak_rss_kb"] = summary.peak_rss_kb;
    JsonValue events = JsonValue::array();
    for (const ResyncEvent& event : summary.resync_events) events.push(resyncEventToJson(event));
    root["resync_events"] = std::move(events);
    return root;
}

inline DecodeSummary loadDecodeSummary(const std::string& path) {
    const JsonValue root = JsonValue::parse(readTextFile(path));
    DecodeSummary summary;
    summary.file_bytes = root.at("file_bytes").asU64();
    summary.frame_count = static_cast<std::uint32_t>(root.at("frame_count").asU64());
    summary.recovered_frames = static_cast<std::uint32_t>(root.at("recovered_frames").asU64());
    summary.unrecoverable_frames = static_cast<std::uint32_t>(root.at("unrecoverable_frames").asU64());
    summary.bit_corrected_frames = static_cast<std::uint32_t>(root.at("bit_corrected_frames").asU64());
    summary.extension_mismatch_frames =
        static_cast<std::uint32_t>(root.at("extension_mismatch_frames").asU64());
    summary.elapsed_ns = root.at("elapsed_ns").asU64();
    summary.peak_rss_kb = static_cast<long>(root.at("peak_rss_kb").asInt());
    for (const JsonValue& eventJson : root.at("resync_events").asArray()) {
        ResyncEvent event;
        event.segment_index = static_cast<std::uint32_t>(eventJson.at("segment_index").asU64());
        event.gap_start_byte = eventJson.at("gap_start_byte").asU64();
        event.boundary_offset = eventJson.at("boundary_offset").asU64();
        event.boundary_end_offset = eventJson.at("boundary_end_offset").asU64();
        event.boundary_sequence = static_cast<std::uint32_t>(eventJson.at("boundary_sequence").asU64());
        event.boundary_frame_id = static_cast<std::uint32_t>(eventJson.at("boundary_frame_id").asU64());
        summary.resync_events.push_back(event);
    }
    return summary;
}

}  // namespace gsb
