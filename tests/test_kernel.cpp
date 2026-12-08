#include "puppet_archive/puppet_archive.hpp"

#include <cstring>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <string>
#include <vector>

using namespace puppet_archive;

namespace {

int failures = 0;
int checks = 0;

void check(bool condition, const std::string& message) {
    ++checks;
    if (!condition) {
        ++failures;
        std::cerr << "CHECK FAILED: " << message << '\n';
    }
}

void put_u16(std::vector<uint8_t>& out, uint16_t value) {
    out.push_back(static_cast<uint8_t>(value & 0xFFU));
    out.push_back(static_cast<uint8_t>((value >> 8) & 0xFFU));
}

void put_varint(std::vector<uint8_t>& out, uint64_t value) {
    while (value >= 0x80U) {
        out.push_back(static_cast<uint8_t>((value & 0x7FU) | 0x80U));
        value >>= 7;
    }
    out.push_back(static_cast<uint8_t>(value));
}

void append_bytes(std::vector<uint8_t>& out, const std::string& value) {
    out.insert(out.end(), value.begin(), value.end());
}

std::vector<uint8_t> tlv(uint16_t tag, const std::vector<uint8_t>& value) {
    std::vector<uint8_t> result;
    put_u16(result, tag);
    put_varint(result, value.size());
    result.insert(result.end(), value.begin(), value.end());
    return result;
}

std::vector<uint8_t> make_block(uint32_t index, uint32_t encoding,
                                 const std::vector<uint8_t>& payload,
                                 uint64_t decoded_length) {
    std::vector<uint8_t> header(kBlockHeaderSize, 0);
    std::memcpy(header.data(), kBlockMagic, 4);
    header[4] = 1;
    header[6] = static_cast<uint8_t>(kBlockHeaderSize);
    {
        uint8_t* p = header.data() + 8;
        p[0] = static_cast<uint8_t>(index);
        p[1] = static_cast<uint8_t>(index >> 8);
        p[2] = static_cast<uint8_t>(index >> 16);
        p[3] = static_cast<uint8_t>(index >> 24);
    }
    {
        uint8_t* p = header.data() + 12;
        for (int i = 0; i < 4; ++i) p[i] = static_cast<uint8_t>((encoding >> (8 * i)) & 0xFFU);
    }
    {
        uint8_t* p = header.data() + 24;
        uint64_t payload_length = payload.size();
        for (int i = 0; i < 8; ++i) p[i] = static_cast<uint8_t>((payload_length >> (8 * i)) & 0xFFU);
    }
    {
        uint8_t* p = header.data() + 32;
        for (int i = 0; i < 8; ++i) p[i] = static_cast<uint8_t>((decoded_length >> (8 * i)) & 0xFFU);
    }
    uint32_t payload_crc = crc32_ieee(payload.data(), payload.size());
    std::memcpy(header.data() + 40, &payload_crc, 4);
    uint32_t header_crc = crc32_ieee(header.data(), 44);
    std::memcpy(header.data() + 44, &header_crc, 4);
    std::vector<uint8_t> result = header;
    result.insert(result.end(), payload.begin(), payload.end());
    return result;
}

std::vector<uint8_t> make_member(uint32_t ordinal, const std::string& member_id,
                                 int64_t program_time, const std::vector<uint8_t>& body,
                                 uint64_t declared_size, uint32_t block_count) {
    std::vector<uint8_t> header(kMemberHeaderSize, 0);
    std::memcpy(header.data(), kMemberMagic, 8);
    header[8] = 1;
    header[10] = static_cast<uint8_t>(kMemberHeaderSize);
    std::memcpy(header.data() + 12, &ordinal, 4);
    uint64_t time_bits = static_cast<uint64_t>(program_time);
    std::memcpy(header.data() + 16, &time_bits, 8);
    uint32_t tool_version = 1;
    std::memcpy(header.data() + 24, &tool_version, 4);
    uint64_t body_length = body.size();
    std::memcpy(header.data() + 32, &body_length, 8);
    std::memcpy(header.data() + 40, &declared_size, 8);
    std::memcpy(header.data() + 48, &block_count, 4);
    uint32_t id_length = static_cast<uint32_t>(member_id.size());
    std::memcpy(header.data() + 52, &id_length, 4);
    uint32_t header_crc = crc32_ieee(header.data(), 56);
    std::memcpy(header.data() + 56, &header_crc, 4);
    std::vector<uint8_t> result = header;
    append_bytes(result, member_id);
    result.insert(result.end(), body.begin(), body.end());
    return result;
}

std::vector<uint8_t> make_archive(const std::vector<std::vector<uint8_t>>& members) {
    std::vector<uint8_t> header(kArchiveHeaderSize, 0);
    std::memcpy(header.data(), kArchiveMagic, 8);
    header[8] = 1;
    header[10] = static_cast<uint8_t>(kArchiveHeaderSize);
    uint32_t count = static_cast<uint32_t>(members.size());
    std::memcpy(header.data() + 24, &count, 4);
    std::vector<uint8_t> result = header;
    for (const auto& member : members) result.insert(result.end(), member.begin(), member.end());
    std::vector<uint8_t> marker(kEndMarkerSize, 0);
    std::memcpy(marker.data(), kEndMagic, 8);
    marker[8] = 1;
    marker[10] = static_cast<uint8_t>(kEndMarkerSize);
    std::memcpy(marker.data() + 12, &count, 4);
    uint32_t prefix_crc = crc32_ieee(result.data(), result.size());
    std::memcpy(marker.data() + 20, &prefix_crc, 4);
    uint64_t prefix_length = result.size();
    std::memcpy(marker.data() + 24, &prefix_length, 8);
    uint32_t marker_crc = crc32_ieee(marker.data(), 32);
    std::memcpy(marker.data() + 32, &marker_crc, 4);
    result.insert(result.end(), marker.begin(), marker.end());
    return result;
}

std::vector<uint8_t> raw_recipe(const std::vector<uint8_t>& data) {
    std::vector<uint8_t> recipe{0x01};
    put_varint(recipe, data.size());
    recipe.insert(recipe.end(), data.begin(), data.end());
    return recipe;
}

std::vector<uint8_t> ref_recipe(uint64_t target, uint64_t offset, uint64_t length) {
    std::vector<uint8_t> recipe{0x02};
    put_varint(recipe, target);
    put_varint(recipe, offset);
    put_varint(recipe, length);
    return recipe;
}

std::vector<uint8_t> update_op(uint64_t order, uint64_t id, uint64_t offset,
                               uint64_t length, const std::vector<uint8_t>& recipe) {
    std::vector<uint8_t> op{0x30};
    put_varint(op, order);
    put_varint(op, id);
    put_varint(op, offset);
    put_varint(op, length);
    put_varint(op, recipe.size());
    op.insert(op.end(), recipe.begin(), recipe.end());
    return op;
}

void test_crc_and_basic_fields() {
    check(crc32_ieee(std::string("123456789")) == 0xCBF43926U, "IEEE CRC32 known vector");

    std::vector<uint8_t> length_value;
    put_varint(length_value, 2);
    put_varint(length_value, 1200);
    put_varint(length_value, 3400);
    std::vector<uint8_t> field_blob = tlv(1, std::vector<uint8_t>({'s', 't', 'a', 'g', 'e', '-', 'l', 'e', 'f', 't'}));
    std::vector<uint8_t> length_field = tlv(2, length_value);
    field_blob.insert(field_blob.end(), length_field.begin(), length_field.end());

    std::vector<uint8_t> payload{0x10};
    put_varint(payload, field_blob.size());
    payload.insert(payload.end(), field_blob.begin(), field_blob.end());
    std::vector<uint8_t> block = make_block(0, 1, payload, field_blob.size());
    std::string member_id = "unit-normal";
    std::vector<uint8_t> member = make_member(0, member_id, 1796745600000LL, block,
                                              field_blob.size(), 1);

    PuppetDecoder decoder;
    MemberResult result = decoder.decode_member(member, 0, 32);
    check(result.error == ErrorCode::None, "normal member decodes without error: " + result.reason);
    check(result.verdict == "ok", "normal verdict ok");
    check(result.fields.size() == 2, "two semantic fields parsed");
    if (result.fields.size() == 2) {
        check(result.fields[0].name == "cue_name" && result.fields[0].text == "stage-left",
              "string field restored");
        check(result.fields[1].name == "string_lengths_mm" &&
              result.fields[1].uints == std::vector<uint64_t>{1200, 3400},
              "varint business list restored");
    }
    check(result.blocks.size() == 1 && result.blocks[0].actual_decoded_length == field_blob.size(),
          "block declared and actual lengths restored");
}

void test_cycle_chain_locations() {
    std::vector<uint8_t> payload;
    std::vector<uint8_t> first_update = update_op(11, 101, 0, 8, ref_recipe(102, 0, 8));
    std::vector<uint8_t> second_update = update_op(12, 102, 64, 8, ref_recipe(101, 0, 8));
    payload.insert(payload.end(), first_update.begin(), first_update.end());
    payload.insert(payload.end(), second_update.begin(), second_update.end());
    payload.push_back(0x20);
    put_varint(payload, 8);
    put_varint(payload, 0);

    std::vector<uint8_t> block = make_block(0, 1, payload, 64);
    std::string member_id = "unit-cycle";
    uint64_t expected_offset = kMemberHeaderSize + member_id.size();
    std::vector<uint8_t> member = make_member(7, member_id, 1, block, 64, 1);
    PuppetDecoder decoder;
    MemberResult result = decoder.decode_member(member, 7, 32);
    check(result.error == ErrorCode::DictionaryCycle, "cycle classified");
    check(result.verdict == "rejected_cycle", "cycle verdict");
    check(result.cycles.size() == 1, "one cycle report");
    if (result.cycles.size() == 1) {
        const CycleInfo& cycle = result.cycles[0];
        check(cycle.block_offset == expected_offset, "cycle block offset");
        check(cycle.update_order == 11 && cycle.entry_id == 101, "cycle start update order/id");
        std::vector<uint64_t> ids;
        std::vector<uint64_t> orders;
        for (const CycleNode& node : cycle.chain) {
            ids.push_back(node.entry_id);
            orders.push_back(node.update_order);
        }
        check(ids == std::vector<uint64_t>{101, 102, 101}, "cycle entry chain");
        check(orders == std::vector<uint64_t>{11, 12, 11}, "cycle update-order chain");
        check(cycle.chain.back().closing, "closing chain node marked");
    }
    check(result.decode_ns < 2'000'000'000ULL, "cycle member returns under two seconds");
}

void test_budget_rejection() {
    std::vector<uint8_t> dictionary(64, 0x5A);
    std::vector<uint8_t> payload = update_op(1, 701, 0, 64, raw_recipe(dictionary));
    for (int i = 0; i < 200; ++i) {
        payload.push_back(0x20);
        put_varint(payload, 64);
        put_varint(payload, 0);
    }
    std::vector<uint8_t> block = make_block(0, 2, payload, 12800);
    std::vector<uint8_t> member = make_member(8, "unit-budget", 1, block, 2048, 1);
    PuppetDecoder decoder;
    MemberResult result = decoder.decode_member(member, 8, 32);
    check(result.error == ErrorCode::ExpansionBudget, "budget violation classified");
    check(result.verdict == "rejected_budget", "budget verdict");
    check(result.location.expected == 2150 && result.location.actual == 2176,
          "budget limit and attempted bytes located");
}

void test_archive_member_isolation() {
    std::vector<uint8_t> good_field = tlv(1, std::vector<uint8_t>({'a', 'b', 'c'}));
    std::vector<uint8_t> good_payload{0x10};
    put_varint(good_payload, good_field.size());
    good_payload.insert(good_payload.end(), good_field.begin(), good_field.end());
    std::vector<uint8_t> good_block = make_block(0, 1, good_payload, good_field.size());
    std::vector<uint8_t> good_one = make_member(0, "good-0", 1, good_block, good_field.size(), 1);

    std::vector<uint8_t> bad_block = make_block(0, 1, good_payload, good_field.size());
    std::string bad_id = "bad-crc";
    uint64_t bad_block_offset = kMemberHeaderSize + bad_id.size();
    std::vector<uint8_t> bad_member = make_member(1, bad_id, 2, bad_block, good_field.size(), 1);
    size_t flip_position = static_cast<size_t>(bad_block_offset + kBlockHeaderSize + 3);
    bad_member[flip_position] ^= 0xFFU;

    std::vector<uint8_t> good_two = make_member(2, "good-2", 3, good_block, good_field.size(), 1);
    std::vector<uint8_t> archive = make_archive({good_one, bad_member, good_two});
    std::filesystem::path temp = std::filesystem::temp_directory_path() / "puppet_kernel_unit.paf";
    {
        std::ofstream out(temp, std::ios::binary | std::ios::trunc);
        out.write(reinterpret_cast<const char*>(archive.data()), static_cast<std::streamsize>(archive.size()));
    }

    PuppetDecoder decoder;
    std::vector<MemberResult> results;
    ArchiveSummary summary = decoder.decode_file(temp.string(),
                                                [&](const MemberResult& result) { results.push_back(result); });
    check(!summary.archive_error.has_value(), "valid end marker accepted");
    check(results.size() == 3, "all three members emitted after corruption");
    if (results.size() == 3) {
        check(results[0].error == ErrorCode::None && results[0].member_id == "good-0", "first good");
        check(results[1].error == ErrorCode::ChecksumMismatch && results[1].member_id == "bad-crc",
              "corrupt member isolated and classified");
        check(results[2].error == ErrorCode::None && results[2].member_id == "good-2" &&
              results[2].fields.size() == 1 && results[2].fields[0].text == "abc",
              "later member independently decoded");
    }
    std::filesystem::remove(temp);

    std::vector<uint8_t> bad_archive(kArchiveHeaderSize, 0);
    std::memcpy(bad_archive.data(), "BADMAGIC", 8);
    std::filesystem::path bad_temp = std::filesystem::temp_directory_path() / "puppet_kernel_bad.paf";
    {
        std::ofstream out(bad_temp, std::ios::binary | std::ios::trunc);
        out.write(reinterpret_cast<const char*>(bad_archive.data()),
                  static_cast<std::streamsize>(bad_archive.size()));
    }
    ArchiveSummary bad_summary = decoder.decode_file(bad_temp.string(),
                                                     [](const MemberResult&) {});
    check(bad_summary.archive_error.has_value() &&
          bad_summary.archive_error->code == ErrorCode::BadArchiveMagic,
          "bad archive magic distinguished at container level");
    std::filesystem::remove(bad_temp);
}

}  // namespace

int main() {
    test_crc_and_basic_fields();
    test_cycle_chain_locations();
    test_budget_rejection();
    test_archive_member_isolation();
    std::cout << "puppet kernel unit checks: " << checks << " checks, " << failures
              << " failures\n";
    return failures == 0 ? 0 : 1;
}
