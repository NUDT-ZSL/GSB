#include "tvstep/parser.hpp"
#include "tvstep/protocol.hpp"

#include <algorithm>
#include <cstdint>
#include <cstring>
#include <functional>
#include <iostream>
#include <string>
#include <vector>

#ifndef TVSTEP_MINIMAL_TEST_MAIN
#include <gtest/gtest.h>
#else
#include <stdexcept>

namespace minimal_test {

struct Case {
  const char* suite;
  const char* name;
  std::function<void()> function;
};

std::vector<Case>& cases() {
  static std::vector<Case> value;
  return value;
}

struct Registrar {
  Registrar(const char* suite, const char* name, std::function<void()> fn) {
    cases().push_back({suite, name, std::move(fn)});
  }
};

}  // namespace minimal_test

#define TEST(suite, name)                                                   \
  void test_##suite##_##name();                                             \
  static ::minimal_test::Registrar registrar_##suite##_##name(              \
      #suite, #name, &test_##suite##_##name);                               \
  void test_##suite##_##name()

#define EXPECT_TRUE(condition)                                              \
  do {                                                                      \
    if (!(condition)) {                                                     \
      throw std::runtime_error(std::string("expectation failed: ") +        \
                               #condition);                                 \
    }                                                                       \
  } while (false)

#define EXPECT_EQ(left, right)                                              \
  do {                                                                      \
    if (!((left) == (right))) {                                             \
      throw std::runtime_error(std::string("expectation failed: ") +        \
                               #left " == " #right);                        \
    }                                                                       \
  } while (false)

int run_all() {
  int failed = 0;
  for (const auto& item : minimal_test::cases()) {
    try {
      item.function();
      std::cout << "[PASS] " << item.suite << "." << item.name << "\n";
    } catch (const std::exception& error) {
      ++failed;
      std::cerr << "[FAIL] " << item.suite << "." << item.name << ": "
                << error.what() << "\n";
    }
  }
  return failed == 0 ? 0 : 1;
}

int main() {
  return run_all();
}
#endif

namespace {

struct Ext {
  std::uint8_t id = 0;
  tvstep::ExtensionType type = tvstep::ExtensionType::u32;
  std::uint32_t value = 0;
  std::string text;
};

struct BuildOptions {
  std::uint32_t length_delta = 0;
  std::uint16_t extension_count_override = 0xFFFFU;
  std::uint32_t extension_length_override = 0xFFFFFFFFU;
  bool break_trailer = false;
};

std::vector<std::uint8_t> encode_extension(const Ext& extension) {
  std::vector<std::uint8_t> bytes;
  std::uint32_t length = 0;
  switch (extension.type) {
    case tvstep::ExtensionType::u32:
    case tvstep::ExtensionType::i32:
      length = 4;
      break;
    case tvstep::ExtensionType::u64:
      length = 8;
      break;
    case tvstep::ExtensionType::text:
      length = static_cast<std::uint32_t>(extension.text.size());
      break;
  }
  bytes.resize(8U + length);
  bytes[0] = extension.id;
  bytes[1] = static_cast<std::uint8_t>(extension.type);
  tvstep::write_u16(bytes.data() + 2, 0);
  tvstep::write_u32(bytes.data() + 4, length);
  switch (extension.type) {
    case tvstep::ExtensionType::u32:
      tvstep::write_u32(bytes.data() + 8, extension.value);
      break;
    case tvstep::ExtensionType::i32:
      tvstep::write_i32(bytes.data() + 8,
                       static_cast<std::int32_t>(extension.value));
      break;
    case tvstep::ExtensionType::u64:
      tvstep::write_u64(bytes.data() + 8, extension.value);
      break;
    case tvstep::ExtensionType::text:
      std::memcpy(bytes.data() + 8, extension.text.data(), length);
      break;
  }
  return bytes;
}

std::vector<std::uint8_t> make_record(
    std::string device, std::uint32_t step, std::int32_t load,
    std::int32_t vacuum, std::int32_t temperature, std::uint32_t hold,
    std::uint32_t presence, const std::vector<Ext>& extensions,
    const BuildOptions& options = {}) {
  std::vector<std::uint8_t> extension_bytes;
  for (const Ext& extension : extensions) {
    const auto encoded = encode_extension(extension);
    extension_bytes.insert(extension_bytes.end(), encoded.begin(),
                           encoded.end());
  }
  std::uint32_t extension_length =
      static_cast<std::uint32_t>(extension_bytes.size());
  if (options.extension_length_override != 0xFFFFFFFFU) {
    extension_length = options.extension_length_override;
  }
  std::uint16_t extension_count =
      static_cast<std::uint16_t>(extensions.size());
  if (options.extension_count_override != 0xFFFFU) {
    extension_count = options.extension_count_override;
  }

  std::uint32_t record_length =
      static_cast<std::uint32_t>(tvstep::kHeaderSize + device.size() +
                                 tvstep::kCoreSize + extension_bytes.size() +
                                 tvstep::kTrailerSize + options.length_delta);
  std::vector<std::uint8_t> bytes(record_length, 0);
  tvstep::write_u32(bytes.data(), tvstep::kRecordMagic);
  tvstep::write_u16(bytes.data() + 4, tvstep::kProtocolVersion);
  tvstep::write_u16(bytes.data() + 6, tvstep::kHeaderSize);
  tvstep::write_u32(bytes.data() + 8, record_length);
  tvstep::write_u16(bytes.data() + 16,
                    static_cast<std::uint16_t>(device.size()));
  tvstep::write_u16(bytes.data() + 18, extension_count);
  tvstep::write_u32(bytes.data() + 20, step);
  tvstep::write_u32(bytes.data() + 28, extension_length);
  tvstep::write_u32(bytes.data() + 32, presence);
  tvstep::write_u64(bytes.data() + 40, step + 1000);

  std::size_t position = tvstep::kHeaderSize;
  std::memcpy(bytes.data() + position, device.data(), device.size());
  position += device.size();
  tvstep::write_i32(bytes.data() + position, load);
  tvstep::write_i32(bytes.data() + position + 4, vacuum);
  tvstep::write_i32(bytes.data() + position + 8, temperature);
  tvstep::write_u32(bytes.data() + position + 12, hold);
  position += tvstep::kCoreSize;
  if (!extension_bytes.empty()) {
    std::memcpy(bytes.data() + position, extension_bytes.data(),
                extension_bytes.size());
    position += extension_bytes.size();
  }

  const std::uint32_t payload_crc =
      tvstep::crc32_ieee(bytes.data() + tvstep::kHeaderSize,
                         position - tvstep::kHeaderSize);
  tvstep::write_u32(bytes.data() + 24, payload_crc);
  tvstep::write_u32(bytes.data() + 48, tvstep::crc32_ieee(bytes.data(), 48));

  const std::uint32_t trailer_position =
      static_cast<std::uint32_t>(record_length - tvstep::kTrailerSize);
  tvstep::write_u32(bytes.data() + trailer_position,
                    options.break_trailer ? 0U : tvstep::kTrailerMagic);
  tvstep::write_u32(
      bytes.data() + trailer_position + 4,
      tvstep::crc32_ieee(bytes.data(), trailer_position));
  return bytes;
}

struct Capture final : public tvstep::RecordSink {
  std::vector<tvstep::AcceptedRecord> accepted;
  std::vector<tvstep::RejectedRecord> rejected;
  std::vector<tvstep::RetransmitItem> retransmit;

  void on_accept(const tvstep::AcceptedRecord& record) override {
    accepted.push_back(record);
  }
  void on_reject(const tvstep::RejectedRecord& record) override {
    rejected.push_back(record);
  }
  void on_retransmit(const tvstep::RetransmitItem& item) override {
    retransmit.push_back(item);
  }
};

tvstep::ParserSummary parse_bytes(
    const std::vector<std::uint8_t>& bytes, std::size_t chunk_size,
    Capture& capture) {
  tvstep::StreamParser parser;
  parser.set_sink(&capture);
  if (chunk_size == 0) {
    parser.feed(bytes.data(), bytes.size());
  } else {
    for (std::size_t i = 0; i < bytes.size(); i += chunk_size) {
      const std::size_t count = std::min(chunk_size, bytes.size() - i);
      parser.feed(bytes.data() + i, count);
    }
  }
  parser.finish();
  return parser.summary();
}

}  // namespace

TEST(StreamParser, accepted_fields_are_independent_of_chunk_boundaries) {
  const std::string device = "DEV-01-真空舱";
  std::vector<std::uint8_t> bytes;
  const auto first = make_record(
      device, 7, 12345, 250, -19600, 3600, tvstep::kParamAll,
      {{1, tvstep::ExtensionType::u32, 17, ""},
       {2, tvstep::ExtensionType::text, 0, "multi-byte-设备-扩展"}});
  const auto second = make_record(
      "DEV-02-低温泵", 8, -250, 900, 2350, 120, tvstep::kParamAll, {});
  bytes.insert(bytes.end(), first.begin(), first.end());
  bytes.insert(bytes.end(), second.begin(), second.end());

  Capture whole;
  const auto whole_summary = parse_bytes(bytes, 0, whole);
  Capture bytewise;
  const auto byte_summary = parse_bytes(bytes, 1, bytewise);
  Capture uneven;
  const auto uneven_summary = parse_bytes(bytes, 5, uneven);

  EXPECT_EQ(whole.accepted.size(), 2U);
  EXPECT_EQ(bytewise.accepted.size(), 2U);
  EXPECT_EQ(uneven.accepted.size(), 2U);
  EXPECT_EQ(whole_summary.accepted_digest, byte_summary.accepted_digest);
  EXPECT_EQ(whole_summary.accepted_digest, uneven_summary.accepted_digest);
  EXPECT_EQ(whole.accepted[0].device_id, device);
  EXPECT_EQ(whole.accepted[0].step_no, 7U);
  EXPECT_EQ(whole.accepted[0].load_rate_milli, 12345);
  EXPECT_EQ(whole.accepted[0].vacuum_milli_pa, 250);
  EXPECT_EQ(whole.accepted[0].temperature_centi_c, -19600);
  EXPECT_EQ(whole.accepted[0].hold_seconds, 3600U);
  EXPECT_EQ(whole.accepted[0].extensions.size(), 2U);
  EXPECT_EQ(whole.accepted[1].device_id, "DEV-02-低温泵");
  EXPECT_EQ(whole.accepted[1].step_no, 8U);
}

TEST(StreamParser, header_length_conflict_does_not_swallow_next_record) {
  BuildOptions bad_options;
  bad_options.length_delta = 19;
  const auto bad = make_record(
      "BAD-HEADER-设备", 11, 1, 2, 3, 4, tvstep::kParamAll, {},
      bad_options);
  const auto good = make_record(
      "GOOD-AFTER-HEADER", 12, 5, 6, 7, 8, tvstep::kParamAll, {});
  std::vector<std::uint8_t> bytes = bad;
  bytes.insert(bytes.end(), good.begin(), good.end());

  Capture capture;
  const auto summary = parse_bytes(bytes, 13, capture);
  EXPECT_EQ(summary.record_candidates, 2U);
  EXPECT_EQ(summary.accepted_records, 1U);
  EXPECT_EQ(summary.rejected_header_length_conflict, 1U);
  EXPECT_EQ(capture.rejected[0].category,
            tvstep::RejectCategory::header_length_conflict);
  EXPECT_TRUE(capture.rejected[0].start_offset == 0U);
  EXPECT_EQ(capture.accepted[0].device_id, "GOOD-AFTER-HEADER");
  EXPECT_EQ(capture.accepted[0].step_no, 12U);
  EXPECT_TRUE(capture.accepted[0].start_offset == bad.size());
  EXPECT_EQ(capture.accepted[0].record_index, 1U);
}

TEST(StreamParser, extension_missing_and_overrun_are_explicit_and_recoverable) {
  BuildOptions missing_options;
  missing_options.extension_count_override = 2;
  missing_options.extension_length_override = 0;
  const auto missing = make_record(
      "EXT-MISSING-设备", 21, 10, 20, 30, 40, tvstep::kParamAll, {},
      missing_options);
  const auto overrun = make_record(
      "EXT-OVERRUN-设备", 22, 50, 60, 70, 80, tvstep::kParamAll,
      {{1, tvstep::ExtensionType::u32, 9, ""}});
  std::vector<std::uint8_t> overrun_bytes = overrun;
  const std::size_t extension_start =
      tvstep::kHeaderSize + std::strlen("EXT-OVERRUN-设备") +
      tvstep::kCoreSize;
  tvstep::write_u32(overrun_bytes.data() + extension_start + 4, 400);
  const std::uint32_t overrun_trailer =
      static_cast<std::uint32_t>(overrun_bytes.size() -
                                 tvstep::kTrailerSize);
  tvstep::write_u32(
      overrun_bytes.data() + 24,
      tvstep::crc32_ieee(overrun_bytes.data() + tvstep::kHeaderSize,
                         overrun_trailer - tvstep::kHeaderSize));
  tvstep::write_u32(overrun_bytes.data() + 48,
                    tvstep::crc32_ieee(overrun_bytes.data(), 48));
  tvstep::write_u32(
      overrun_bytes.data() + overrun_trailer + 4,
      tvstep::crc32_ieee(overrun_bytes.data(), overrun_trailer));
  const auto good = make_record(
      "GOOD-AFTER-EXT", 23, 100, 200, 300, 400, tvstep::kParamAll, {});

  std::vector<std::uint8_t> bytes = missing;
  bytes.insert(bytes.end(), overrun_bytes.begin(), overrun_bytes.end());
  bytes.insert(bytes.end(), good.begin(), good.end());

  Capture capture;
  const auto summary = parse_bytes(bytes, 7, capture);
  EXPECT_EQ(summary.accepted_records, 1U);
  EXPECT_EQ(summary.rejected_extension_block_error, 2U);
  EXPECT_EQ(capture.rejected[0].detail, "extension_block_missing");
  EXPECT_EQ(capture.rejected[1].detail,
            "extension_field_payload_overruns_declared_length");
  EXPECT_EQ(capture.accepted[0].device_id, "GOOD-AFTER-EXT");
  EXPECT_EQ(capture.accepted[0].record_index, 2U);
}

TEST(StreamParser, truncated_tail_is_never_accepted_and_following_records_survive) {
  const auto first = make_record(
      "TAIL-A", 31, 1, 1, 1, 1, tvstep::kParamAll, {});
  const auto second = make_record(
      "TAIL-B", 32, 2, 2, 2, 2, tvstep::kParamAll, {});
  std::vector<std::uint8_t> bytes = first;
  bytes.insert(bytes.end(), second.begin(), second.end() - 9);

  Capture capture;
  const auto summary = parse_bytes(bytes, 3, capture);
  EXPECT_EQ(summary.accepted_records, 1U);
  EXPECT_EQ(summary.rejected_tail_truncated, 1U);
  EXPECT_EQ(summary.rejected_header_length_conflict, 0U);
  EXPECT_EQ(summary.rejected_extension_block_error, 0U);
  EXPECT_EQ(capture.rejected[0].category,
            tvstep::RejectCategory::tail_truncated);
  EXPECT_TRUE(capture.rejected[0].start_offset == first.size());
}

TEST(StreamParser, empty_single_and_padding_only_batches_have_explicit_summaries) {
  Capture empty_capture;
  const auto empty = parse_bytes({}, 1, empty_capture);
  EXPECT_EQ(empty.empty_batch, 1U);
  EXPECT_EQ(empty.padding_only, 0U);
  EXPECT_EQ(empty.record_candidates, 0U);

  Capture one_capture;
  const auto one = make_record(
      "SINGLE-设备", 41, 1, 2, 3, 4, tvstep::kParamAll, {});
  const auto one_summary = parse_bytes(one, 1, one_capture);
  EXPECT_EQ(one_summary.empty_batch, 0U);
  EXPECT_EQ(one_summary.accepted_records, 1U);
  EXPECT_EQ(one_summary.record_candidates, 1U);

  const std::vector<std::uint8_t> padding = {
      0, 0, '\n', '\r', ' ', '\t', 0, 0, '\n', 0x7F, 0};
  Capture padding_capture;
  const auto padding_summary =
      parse_bytes(padding, 1, padding_capture);
  EXPECT_EQ(padding_summary.empty_batch, 0U);
  EXPECT_EQ(padding_summary.padding_only, 1U);
  EXPECT_EQ(padding_summary.record_candidates, 0U);
  EXPECT_EQ(padding_summary.filler_bytes,
            static_cast<std::uint64_t>(padding.size()));
}

TEST(StreamParser, retransmit_is_limited_to_one_entry_per_record) {
  BuildOptions missing_options;
  missing_options.extension_count_override = 1;
  missing_options.extension_length_override = 0;
  Capture capture;
  std::vector<std::uint8_t> bytes;
  const auto full = make_record(
      "FULL-设备", 51, 1, 2, 3, 4, tvstep::kParamAll, {});
  const auto partial = make_record(
      "PARTIAL-设备", 52, 7, 0, 9, 0,
      tvstep::kParamLoadRate | tvstep::kParamTemperature, {});
  const auto bad = make_record(
      "BAD-EXT-设备", 53, 1, 2, 3, 4, tvstep::kParamAll, {},
      missing_options);
  bytes.insert(bytes.end(), full.begin(), full.end());
  bytes.insert(bytes.end(), partial.begin(), partial.end());
  bytes.insert(bytes.end(), bad.begin(), bad.end());

  const auto summary = parse_bytes(bytes, 3, capture);
  EXPECT_EQ(summary.accepted_records, 2U);
  EXPECT_EQ(summary.rejected_extension_block_error, 1U);
  EXPECT_EQ(summary.accepted_with_missing_parameters, 1U);
  EXPECT_EQ(summary.retransmit_entries, 2U);
  EXPECT_TRUE(summary.retransmit_entries <= summary.record_candidates);
  EXPECT_EQ(capture.retransmit[0].missing_fields.size(), 2U);
  EXPECT_EQ(capture.retransmit[0].missing_fields[0], "vacuum");
  EXPECT_EQ(capture.retransmit[0].missing_fields[1], "hold_duration");
  EXPECT_EQ(capture.retransmit[1].scope, "rejected_record");
  EXPECT_EQ(capture.retransmit[1].conflicting_fields.size(), 1U);
}

#ifndef TVSTEP_MINIMAL_TEST_MAIN
int main(int argc, char** argv) {
  ::testing::InitGoogleTest(&argc, argv);
  return RUN_ALL_TESTS();
}
#endif
