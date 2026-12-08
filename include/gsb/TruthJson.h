#pragma once

#include <string>
#include <vector>

#include "gsb/AccountJson.h"

namespace gsb {

inline TruthManifest loadTruthManifest(const std::string& path) {
    const JsonValue root = JsonValue::parse(readTextFile(path));
    TruthManifest truth;
    truth.seed = root.at("seed").asU64();
    truth.profile = root.at("profile").asString();
    truth.frame_count = static_cast<std::uint32_t>(root.at("frame_count").asU64());
    truth.header_block_length = static_cast<std::uint32_t>(root.at("header_block_length").asU64());
    truth.global_palette_sha256 = root.at("global_palette_sha256").asString();
    for (const JsonValue& color : root.at("global_palette").asArray()) {
        truth.global_palette.push_back(static_cast<std::uint32_t>(color.asU64()));
    }
    for (const JsonValue& frame : root.at("frames").asArray()) {
        truth.frames.push_back(frameAccountFromJson(frame));
    }
    if (root.contains("damage_segments")) {
        for (const JsonValue& segmentJson : root.at("damage_segments").asArray()) {
            DamageSegmentTruth segment;
            segment.index = static_cast<std::uint32_t>(segmentJson.at("index").asU64());
            segment.start_byte = segmentJson.at("start_byte").asU64();
            segment.end_byte_exclusive = segmentJson.at("end_byte_exclusive").asU64();
            for (const JsonValue& sequence : segmentJson.at("affected_sequences").asArray()) {
                segment.affected_sequences.push_back(static_cast<std::uint32_t>(sequence.asU64()));
            }
            segment.has_expected_boundary = segmentJson.at("has_expected_boundary").asBool();
            segment.expected_boundary_offset = segmentJson.at("expected_boundary_offset").asU64();
            truth.damage_segments.push_back(segment);
        }
    }
    return truth;
}

inline JsonValue damageSegmentToJson(const DamageSegmentTruth& segment) {
    JsonValue value = JsonValue::object();
    value["index"] = segment.index;
    value["start_byte"] = segment.start_byte;
    value["end_byte_exclusive"] = segment.end_byte_exclusive;
    JsonValue sequences = JsonValue::array();
    for (std::uint32_t sequence : segment.affected_sequences) sequences.push(JsonValue(sequence));
    value["affected_sequences"] = std::move(sequences);
    value["has_expected_boundary"] = segment.has_expected_boundary;
    value["expected_boundary_offset"] = segment.expected_boundary_offset;
    return value;
}

inline JsonValue truthManifestToJson(const TruthManifest& truth) {
    JsonValue root = JsonValue::object();
    root["format"] = "gsb-truth/1";
    root["seed"] = truth.seed;
    root["profile"] = truth.profile;
    root["frame_count"] = truth.frame_count;
    root["header_block_length"] = truth.header_block_length;
    root["global_palette_sha256"] = truth.global_palette_sha256;
    JsonValue palette = JsonValue::array();
    for (std::uint32_t color : truth.global_palette) palette.push(JsonValue(color));
    root["global_palette"] = std::move(palette);
    JsonValue frames = JsonValue::array();
    for (const FrameAccount& frame : truth.frames) {
        FrameAccount finalized = frame;
        if (finalized.content_hash.empty()) finalizeAccountHash(finalized);
        frames.push(frameAccountToJson(finalized, true));
    }
    root["frames"] = std::move(frames);
    JsonValue segments = JsonValue::array();
    for (const DamageSegmentTruth& segment : truth.damage_segments) segments.push(damageSegmentToJson(segment));
    root["damage_segments"] = std::move(segments);
    return root;
}

}  // namespace gsb
