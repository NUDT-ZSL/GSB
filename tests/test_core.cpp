#include "json.hpp"
#include "wxarchive/archive.hpp"
#include "wxarchive/frame.hpp"
#include "wxarchive/metar.hpp"

#include <cstdint>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>

#include <unistd.h>

namespace {

int failures = 0;
int checks = 0;

#define CHECK(condition)                                                     \
  do {                                                                       \
    ++checks;                                                                \
    if (!(condition)) {                                                      \
      ++failures;                                                            \
      std::cerr << __FILE__ << ":" << __LINE__                               \
                << ": CHECK failed: " #condition "\n";                       \
    }                                                                        \
  } while (false)

#define CHECK_EQ(left, right)                                                \
  do {                                                                       \
    ++checks;                                                                \
    const auto check_left = (left);                                           \
    const auto check_right = (right);                                         \
    if (!(check_left == check_right)) {                                       \
      ++failures;                                                            \
      std::cerr << __FILE__ << ":" << __LINE__                               \
                << ": CHECK_EQ failed: " #left " == " #right "\n";            \
    }                                                                        \
  } while (false)

void test_standard_fields() {
  const auto result = wxarchive::parse_metar(
      "METAR ZBAA 111200Z 18008G18MPS 9999 SCT030 12/05 Q1013 NOSIG=", "METAR",
      "ZBAA", {});
  CHECK(result.ok);
  CHECK(result.station == "ZBAA");
  CHECK_EQ(*result.fields.time_ddhhmm, 111200);
  CHECK_EQ(*result.fields.wind_direction_deg, 180);
  CHECK_EQ(*result.fields.wind_speed_x10, 80);
  CHECK_EQ(*result.fields.wind_gust_x10, 180);
  CHECK_EQ(*result.fields.visibility_scaled, 9999);
  CHECK_EQ(*result.fields.qnh_scaled, 10130);
  CHECK((result.fields.flags & wxarchive::kFlagSpeedUnitMetersPerSecond) != 0);
}

void test_fractional_and_missing() {
  const auto fractional = wxarchive::parse_metar(
      "SPECI ZBAA 111230Z VRB03KT 1 1/2SM BKN003 10/09 Q1012=", "SPECI",
      "", {});
  CHECK(fractional.ok);
  CHECK_EQ(fractional.message_type, wxarchive::MessageType::speci);
  CHECK(!fractional.fields.wind_direction_deg.has_value());
  CHECK_EQ(*fractional.fields.wind_speed_x10, 30);
  CHECK_EQ(*fractional.fields.visibility_scaled, 150);
  CHECK((fractional.fields.flags & wxarchive::kFlagVisibilityUnitMask) ==
        wxarchive::kFlagVisibilityUnitStatuteMilesCenti);
  CHECK_EQ(*fractional.fields.qnh_scaled, 10120);

  const auto single = wxarchive::parse_metar("METAR ZBAA 111200Z=", "", "", {});
  CHECK(single.ok);
  CHECK_EQ(*single.fields.time_ddhhmm, 111200);
  CHECK(!single.fields.wind_speed_x10.has_value());
  CHECK(!single.fields.visibility_scaled.has_value());
  CHECK(!single.fields.qnh_scaled.has_value());

  const auto empty_fields =
      wxarchive::parse_metar("METAR ZBAA=", "METAR", "ZBAA", {});
  CHECK(empty_fields.ok);
  CHECK(!empty_fields.fields.time_ddhhmm.has_value());
}

void test_out_of_range_and_nonstandard() {
  const auto time = wxarchive::parse_metar(
      "METAR ZBAA 321200Z 18008KT 9999 Q1013=", "", "", {});
  CHECK(!time.ok);
  CHECK_EQ(time.reason, wxarchive::Reason::time_out_of_range);

  const auto wind = wxarchive::parse_metar(
      "METAR ZBAA 111200Z 36108KT 9999 Q1013=", "", "", {});
  CHECK(!wind.ok);
  CHECK_EQ(wind.reason, wxarchive::Reason::wind_out_of_range);

  const auto visibility = wxarchive::parse_metar(
      "METAR ZBAA 111200Z 18008KT 10000 Q1013=", "", "", {});
  CHECK(!visibility.ok);
  CHECK_EQ(visibility.reason, wxarchive::Reason::nonstandard_visibility);

  const auto qnh = wxarchive::parse_metar(
      "METAR ZBAA 111200Z 18008KT 9999 Q1200=", "", "", {});
  CHECK(!qnh.ok);
  CHECK_EQ(qnh.reason, wxarchive::Reason::qnh_out_of_range);

  const auto malformed_qnh = wxarchive::parse_metar(
      "METAR ZBAA 111200Z 18008KT 9999 Q101=", "", "", {});
  CHECK(!malformed_qnh.ok);
  CHECK_EQ(malformed_qnh.reason, wxarchive::Reason::nonstandard_qnh);

  const auto unit = wxarchive::parse_metar(
      "METAR ZBAA 111200Z 18008KT 9999 Q1013=", "", "", {"MPS", "m", "hPa"});
  CHECK(!unit.ok);
  CHECK_EQ(unit.reason, wxarchive::Reason::unit_mismatch);
}

void test_frame_roundtrip() {
  wxarchive::FrameHeader header;
  header.arrival_seq = 42;
  header.payload_length = 5;
  header.message_type = wxarchive::MessageType::metar;
  header.flags = wxarchive::kFlagVisibilityUnitMeters;
  header.field_presence = wxarchive::kFieldTime | wxarchive::kFieldQnh;
  header.time_ddhhmm = 111200;
  header.qnh_scaled = 10130;
  header.payload_crc32 = wxarchive::crc32("hello");
  const auto bytes = wxarchive::encode_frame_header(header);
  wxarchive::FrameHeader decoded;
  CHECK(wxarchive::decode_frame_header(bytes, decoded));
  CHECK_EQ(decoded.arrival_seq, 42U);
  CHECK_EQ(decoded.payload_length, 5U);
  CHECK_EQ(decoded.time_ddhhmm, 111200);
  CHECK_EQ(decoded.payload_crc32, wxarchive::crc32("hello"));
}

void test_json_parser() {
  std::string error;
  const auto value = wxarchive::json::Parser(
                         R"({"a":"x\n\u4e2d","b":12,"c":true,"d":[1,null]})")
                         .parse(&error);
  CHECK(value.has_value());
  CHECK_EQ(value->find("a")->text, std::string("x\n中"));
  CHECK_EQ(*value->find("b")->as_int64(), 12);
  CHECK(value->find("c")->boolean);
  CHECK_EQ(value->find("d")->array.size(), 2U);
}

std::filesystem::path make_temp_dir() {
  const auto path = std::filesystem::temp_directory_path() /
                    ("wxarchive-test-" + std::to_string(::getpid()));
  std::filesystem::remove_all(path);
  std::filesystem::create_directories(path);
  return path;
}

std::string read_file_prefix(const std::filesystem::path& path,
                             std::size_t length) {
  std::ifstream input(path, std::ios::binary);
  std::string value(length, '\0');
  input.read(value.data(), static_cast<std::streamsize>(length));
  value.resize(static_cast<std::size_t>(input.gcount()));
  return value;
}

void test_archive_end_to_end() {
  const auto root = make_temp_dir();
  wxarchive::ArchiveOptions options;
  const auto prefix = root / "archive";
  options.archive_path = prefix;
  options.archive_path += ".wxa";
  options.arrival_index_path = prefix;
  options.arrival_index_path += ".wxi";
  options.frame_index_path = prefix;
  options.frame_index_path += ".wxf";
  options.offsets_path = prefix;
  options.offsets_path += ".offsets.jsonl";
  options.dispositions_path = prefix;
  options.dispositions_path += ".dispositions.jsonl";
  options.revisions_path = prefix;
  options.revisions_path += ".revisions.jsonl";
  options.summary_path = prefix;
  options.summary_path += ".summary.json";
  options.work_dir = root;
  options.write_frame_index = true;
  options.durable_finalize = false;

  const std::string body1 =
      "METAR ZBAA 111200Z 18008KT 9999 SCT030 Q1013=";
  const std::string body2 =
      "METAR ZBAA 111230Z 19010G16KT 0800 FG Q1009=";
  const std::string body3 =
      "SPECI ZBAA 111300Z VRB02KT 1/2SM FG Q1008=";

  wxarchive::AppendReceipt first;
  {
    wxarchive::ArchiveWriter writer(options);
    wxarchive::Arrival a;
    a.arrival_id = "a1";
    a.message_id = "M1";
    a.revision = "1";
    a.body = body1;
    a.complete = true;
    first = writer.append(a);

    wxarchive::Arrival a2 = a;
    a2.arrival_id = "a2";
    a2.revision = "2";
    a2.body = body2;
    const auto second = writer.append(a2);
    CHECK_EQ(second.decision, wxarchive::Decision::archived);
    CHECK_EQ(*second.offset, *first.length);

    wxarchive::Arrival pending = a;
    pending.arrival_id = "a3";
    pending.message_id = "M2";
    pending.revision.clear();
    pending.body = body3;
    pending.complete = false;
    const auto pending_receipt = writer.append(pending);
    CHECK_EQ(pending_receipt.decision,
             wxarchive::Decision::pending_continuation);

    wxarchive::Arrival bad = a;
    bad.arrival_id = "a4";
    bad.message_id = "M3";
    bad.body = "METAR ZBAA 111200Z 18008KT 9999 Q1200=";
    const auto bad_receipt = writer.append(bad);
    CHECK_EQ(bad_receipt.decision,
             wxarchive::Decision::rejected_uncodable);
    CHECK_EQ(bad_receipt.reason, wxarchive::Reason::qnh_out_of_range);

    const auto summary = writer.finish();
    CHECK_EQ(summary.arrival_count, 4U);
    CHECK_EQ(summary.archived_count, 2U);
    CHECK_EQ(summary.pending_count, 1U);
    CHECK_EQ(summary.rejected_count, 1U);
    CHECK(summary.max_append_ns < 2000000U);
  }

  CHECK_EQ(read_file_prefix(options.archive_path, 4), "WXF1");
  CHECK(std::filesystem::file_size(options.archive_path) ==
        *first.length + std::string(body2).size() + 64);

  wxarchive::ArchiveReader reader(options.archive_path,
                                  options.arrival_index_path,
                                  options.frame_index_path);
  CHECK_EQ(reader.arrival_count(), 4U);
  CHECK_EQ(reader.frame_count(), 2U);
  const auto read0 = reader.read_arrival(0);
  const auto read1 = reader.read_arrival(1);
  CHECK_EQ(read0.body, body1);
  CHECK_EQ(read1.body, body2);
  CHECK_EQ(read0.index.offset, 0U);
  CHECK_EQ(read1.index.offset, read0.index.offset + read0.index.length);
  CHECK((read0.header.field_presence & wxarchive::kFieldTime) != 0);
  CHECK_EQ(read0.header.time_ddhhmm, 111200);
  CHECK((read1.header.field_presence & wxarchive::kFieldWindGust) != 0);
  CHECK_EQ(read1.header.wind_gust_x10, 160);
  CHECK_EQ(reader.read_frame(1).body, body2);

  bool pending_threw = false;
  try {
    (void)reader.read_arrival(2);
  } catch (const std::exception&) {
    pending_threw = true;
  }
  CHECK(pending_threw);

  std::ifstream revisions(options.revisions_path);
  std::ostringstream revision_text;
  revision_text << revisions.rdbuf();
  const std::string revisions_value = revision_text.str();
  CHECK(revisions_value.find("\"accepted_revision\":\"2\"") !=
        std::string::npos);
  CHECK(revisions_value.find(",5,0]") != std::string::npos);
  CHECK(revisions_value.find(",0,1]") != std::string::npos);

  std::error_code error;
  std::filesystem::remove_all(root, error);
}

}  // namespace

int main() {
  test_standard_fields();
  test_fractional_and_missing();
  test_out_of_range_and_nonstandard();
  test_frame_roundtrip();
  test_json_parser();
  test_archive_end_to_end();
  std::cout << "wxarchive_tests: " << (checks - failures) << "/" << checks
            << " checks passed\n";
  return failures == 0 ? 0 : 1;
}
