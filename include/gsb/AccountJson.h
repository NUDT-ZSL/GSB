#pragma once

#include <cstdint>
#include <fstream>
#include <sstream>
#include <string>
#include <vector>

#include "gsb/Json.h"
#include "gsb/Model.h"
#include "gsb/Sha256.h"

namespace gsb {

inline std::string readTextFile(const std::string& path) {
    std::ifstream input(path, std::ios::binary);
    if (!input) throw std::runtime_error("cannot open file: " + path);
    std::ostringstream buffer;
    buffer << input.rdbuf();
    return buffer.str();
}

inline JsonValue bitFaultToJson(const BitFaultRecord& fault) {
    JsonValue value = JsonValue::object();
    value["category"] = fault.category;
    value["segment_id"] = fault.segment_id;
    value["bit_offset"] = fault.bit_offset;
    value["canonical_bit_offset"] = fault.canonical_bit_offset;
    value["ecc_block"] = fault.ecc_block;
    value["wire_block_bit_offset"] = fault.wire_block_bit_offset;
    value["wire_frame_bit_offset"] = fault.wire_frame_bit_offset;
    value["syndrome"] = fault.syndrome;
    value["corrected"] = fault.corrected;
    return value;
}

inline JsonValue frameAccountToJson(const FrameAccount& account, bool include_content_hash) {
    JsonValue root = JsonValue::object();
    root["sequence"] = account.sequence;
    root["frame_id"] = account.frame_id;
    root["start_offset"] = account.start_offset;
    root["end_offset_exclusive"] = account.end_offset_exclusive;
    root["byte_length"] = account.byte_length;

    JsonValue organization = JsonValue::object();
    organization["warp_count"] = account.organization.warp_count;
    organization["weft_count"] = account.organization.weft_count;
    organization["tie_up_count"] = account.organization.tie_up_count;
    organization["draft_width"] = account.organization.draft_width;
    organization["draft_height"] = account.organization.draft_height;
    organization["draft_style"] = account.organization.draft_style;
    organization["index_width_bits"] = account.organization.index_width_bits;
    organization["matrix_width"] = account.organization.matrix_width;
    organization["matrix_height"] = account.organization.matrix_height;
    organization["matrix_bit_count"] = account.organization.matrix_bit_count;
    organization["matrix_byte_count"] = account.organization.matrix_byte_count;
    organization["matrix_sha256"] = account.organization.matrix_sha256;
    root["organization"] = std::move(organization);

    JsonValue flags = JsonValue::object();
    flags["warp_face"] = account.flags.warp_face;
    flags["weft_face"] = account.flags.weft_face;
    flags["reinforced_edge"] = account.flags.reinforced_edge;
    flags["has_tie_up"] = account.flags.has_tie_up;
    flags["has_extension"] = account.flags.has_extension;
    flags["local_index_override"] = account.flags.local_index_override;
    flags["padding_bits"] = static_cast<std::uint32_t>(account.flags.padding_bits);
    root["flags"] = std::move(flags);

    root["context_mode"] = static_cast<std::uint32_t>(account.context_mode);
    root["context_source"] = account.context_source;
    root["context_id"] = account.context_id;
    root["palette_sha256"] = account.palette_sha256;
    root["local_palette_count"] = account.local_palette_count;

    JsonValue localPalette = JsonValue::array();
    for (std::uint32_t color : account.local_palette) localPalette.push(JsonValue(color));
    root["local_palette"] = std::move(localPalette);

    root["index_count"] = account.index_count;
    JsonValue indices = JsonValue::array();
    for (std::uint32_t index : account.indices) indices.push(JsonValue(index));
    root["indices"] = std::move(indices);
    root["indices_sha256"] = account.indices_sha256;

    JsonValue resolved = JsonValue::array();
    for (const std::string& color : account.resolved_colors) resolved.push(JsonValue(color));
    root["resolved_colors"] = std::move(resolved);
    root["resolved_sha256"] = account.resolved_sha256;

    JsonValue extension = JsonValue::object();
    extension["present"] = account.extension.present;
    extension["tag"] = account.extension.tag;
    extension["type"] = static_cast<std::uint32_t>(account.extension.type);
    extension["declared_length"] = account.extension.declared_length;
    extension["actual_length"] = account.extension.actual_length;
    extension["length_mismatch"] = account.extension.length_mismatch;
    extension["payload_sha256"] = account.extension.payload_sha256;
    root["extension"] = std::move(extension);

    JsonValue faults = JsonValue::array();
    for (const BitFaultRecord& fault : account.bit_errors) faults.push(bitFaultToJson(fault));
    root["bit_errors"] = std::move(faults);

    JsonValue anomalies = JsonValue::array();
    for (const std::string& anomaly : account.anomalies) anomalies.push(JsonValue(anomaly));
    root["anomalies"] = std::move(anomalies);

    root["resync_start_byte"] = account.resync_start_byte;
    root["recoverable"] = account.recoverable;
    root["needs_reexport"] = account.needs_reexport;
    root["status"] = account.status;
    if (include_content_hash && !account.content_hash.empty()) root["content_hash"] = account.content_hash;
    return root;
}

inline void finalizeAccountHash(FrameAccount& account) {
    const std::string canonical = frameAccountToJson(account, false).dump(-1);
    account.content_hash = Sha256::hashString(canonical);
}

inline std::string accountJsonLine(FrameAccount& account) {
    finalizeAccountHash(account);
    return frameAccountToJson(account, true).dump(-1) + "\n";
}

inline FrameAccount frameAccountFromJson(const JsonValue& root) {
    FrameAccount account;
    account.sequence = static_cast<std::uint32_t>(root.at("sequence").asU64());
    account.frame_id = static_cast<std::uint32_t>(root.at("frame_id").asU64());
    account.start_offset = root.at("start_offset").asU64();
    account.end_offset_exclusive = root.at("end_offset_exclusive").asU64();
    account.byte_length = root.at("byte_length").asU64();

    const JsonValue& organization = root.at("organization");
    account.organization.warp_count = static_cast<std::uint32_t>(organization.at("warp_count").asU64());
    account.organization.weft_count = static_cast<std::uint32_t>(organization.at("weft_count").asU64());
    account.organization.tie_up_count = static_cast<std::uint32_t>(organization.at("tie_up_count").asU64());
    account.organization.draft_width = static_cast<std::uint32_t>(organization.at("draft_width").asU64());
    account.organization.draft_height = static_cast<std::uint32_t>(organization.at("draft_height").asU64());
    account.organization.draft_style = static_cast<std::uint32_t>(organization.at("draft_style").asU64());
    account.organization.index_width_bits = static_cast<std::uint32_t>(organization.at("index_width_bits").asU64());
    account.organization.matrix_width = static_cast<std::uint32_t>(organization.at("matrix_width").asU64());
    account.organization.matrix_height = static_cast<std::uint32_t>(organization.at("matrix_height").asU64());
    account.organization.matrix_bit_count = organization.at("matrix_bit_count").asU64();
    account.organization.matrix_byte_count = organization.at("matrix_byte_count").asU64();
    account.organization.matrix_sha256 = organization.at("matrix_sha256").asString();

    const JsonValue& flags = root.at("flags");
    account.flags.warp_face = flags.at("warp_face").asBool();
    account.flags.weft_face = flags.at("weft_face").asBool();
    account.flags.reinforced_edge = flags.at("reinforced_edge").asBool();
    account.flags.has_tie_up = flags.at("has_tie_up").asBool();
    account.flags.has_extension = flags.at("has_extension").asBool();
    account.flags.local_index_override = flags.at("local_index_override").asBool();
    account.flags.padding_bits = static_cast<std::uint8_t>(flags.at("padding_bits").asU64());

    account.context_mode = static_cast<std::uint8_t>(root.at("context_mode").asU64());
    account.context_source = root.at("context_source").asString();
    account.context_id = root.at("context_id").asString();
    account.palette_sha256 = root.at("palette_sha256").asString();
    account.local_palette_count = static_cast<std::uint32_t>(root.at("local_palette_count").asU64());
    for (const JsonValue& color : root.at("local_palette").asArray()) {
        account.local_palette.push_back(static_cast<std::uint32_t>(color.asU64()));
    }

    account.index_count = static_cast<std::uint32_t>(root.at("index_count").asU64());
    for (const JsonValue& index : root.at("indices").asArray()) {
        account.indices.push_back(static_cast<std::uint32_t>(index.asU64()));
    }
    account.indices_sha256 = root.at("indices_sha256").asString();
    for (const JsonValue& color : root.at("resolved_colors").asArray()) {
        account.resolved_colors.push_back(color.asString());
    }
    account.resolved_sha256 = root.at("resolved_sha256").asString();

    const JsonValue& extension = root.at("extension");
    account.extension.present = extension.at("present").asBool();
    account.extension.tag = static_cast<std::uint16_t>(extension.at("tag").asU64());
    account.extension.type = static_cast<std::uint8_t>(extension.at("type").asU64());
    account.extension.declared_length = static_cast<std::uint32_t>(extension.at("declared_length").asU64());
    account.extension.actual_length = static_cast<std::uint32_t>(extension.at("actual_length").asU64());
    account.extension.length_mismatch = extension.at("length_mismatch").asBool();
    account.extension.payload_sha256 = extension.at("payload_sha256").asString();

    for (const JsonValue& faultJson : root.at("bit_errors").asArray()) {
        BitFaultRecord fault;
        fault.category = faultJson.at("category").asString();
        fault.segment_id = faultJson.at("segment_id").asString();
        fault.bit_offset = static_cast<int>(faultJson.at("bit_offset").asInt());
        fault.canonical_bit_offset = faultJson.at("canonical_bit_offset").asU64();
        fault.ecc_block = static_cast<int>(faultJson.at("ecc_block").asInt());
        fault.wire_block_bit_offset = static_cast<int>(faultJson.at("wire_block_bit_offset").asInt());
        fault.wire_frame_bit_offset = faultJson.at("wire_frame_bit_offset").asU64();
        fault.syndrome = static_cast<int>(faultJson.at("syndrome").asInt());
        fault.corrected = faultJson.at("corrected").asBool();
        account.bit_errors.push_back(fault);
    }
    for (const JsonValue& anomaly : root.at("anomalies").asArray()) {
        account.anomalies.push_back(anomaly.asString());
    }

    account.resync_start_byte = root.at("resync_start_byte").asU64();
    account.recoverable = root.at("recoverable").asBool();
    account.needs_reexport = root.at("needs_reexport").asBool();
    account.status = root.at("status").asString();
    if (root.contains("content_hash")) account.content_hash = root.at("content_hash").asString();
    return account;
}

inline std::vector<FrameAccount> loadAccountJsonl(const std::string& path) {
    std::ifstream input(path, std::ios::binary);
    if (!input) throw std::runtime_error("cannot open account file: " + path);
    std::vector<FrameAccount> accounts;
    std::string line;
    std::size_t lineNumber = 0;
    while (std::getline(input, line)) {
        ++lineNumber;
        if (line.find_first_not_of(" \t\r\n") == std::string::npos) continue;
        try {
            accounts.push_back(frameAccountFromJson(JsonValue::parse(line)));
        } catch (const std::exception& error) {
            throw std::runtime_error("bad account JSONL line " + std::to_string(lineNumber) + ": " + error.what());
        }
    }
    return accounts;
}

}  // namespace gsb
