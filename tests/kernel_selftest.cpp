#include "gsb/kernel.h"

#include <chrono>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iterator>
#include <iostream>
#include <string>
#include <vector>

namespace {

int failures = 0;

#define CHECK(condition)                                                     \
  do {                                                                       \
    if (!(condition)) {                                                      \
      std::cerr << __FILE__ << ":" << __LINE__ << ": CHECK failed: "        \
                << #condition << '\n';                                       \
      ++failures;                                                            \
    }                                                                        \
  } while (false)

gsb::Snapshot run(const std::string& input, const std::vector<std::size_t>& chunks) {
  gsb::Kernel kernel;
  std::size_t offset = 0;
  std::size_t index = 0;
  while (offset < input.size()) {
    const std::size_t size = std::min(chunks[index % chunks.size()],
                                      input.size() - offset);
    kernel.feed(input.data() + offset, size);
    offset += size;
    ++index;
  }
  kernel.finish();
  return kernel.snapshot();
}

std::string basicDocument() {
  return
      "<?xml version=\"1.0\" encoding=\"GB18030\"?>\n"
      "<progress document-id=\"d1\">\n"
      "  <station name=\"东站\">\n"
      "    <interval id=\"I-1\">\n"
      "      <work-section id=\"S1\" station=\"东站\" interval=\"I-1\" "
      "start=\"01:00\" end=\"02:00\" status=\"planned\" budget=\"12\"/>\n"
      "      <work-section id=\"S2\" station=\"东站\" interval=\"I-1\" "
      "start=\"02:00\" end=\"03:00\" status=\"planned\" budget=\"8\"/>\n"
      "    </interval>\n"
      "  </station>\n"
      "  <cancel section-id=\"S2\"/>\n"
      "  <correction section-id=\"S2\" start=\"02:30\" end=\"03:30\" "
      "budget=\"99\"/>\n"
      "</progress>\n";
}

std::string fingerprint(const gsb::Snapshot& snapshot) {
  std::string out;
  for (const auto& section : snapshot.active_sections) {
    out += section.id + "|" + section.station + "|" + section.interval + "|" +
           section.start + "|" + section.end + "|" + section.status + "|" +
           std::to_string(section.budget) + "\n";
  }
  for (const auto& interval : snapshot.interval_budgets) {
    out += "I|" + interval.station + "|" + interval.interval + "|" +
           std::to_string(interval.occupied) + "|" +
           std::to_string(interval.sections) + "\n";
  }
  for (const auto& reject : snapshot.rejects) {
    out += "R|" + std::string(gsb::rejectCategoryToken(reject.category)) +
           "|" + std::to_string(reject.document) + "|" +
           std::to_string(reject.offset) + "|" +
           std::to_string(reject.fault_offset) + "\n";
  }
  return out;
}

std::string complexDocument() {
  std::string input =
      "<?xml version=\"1.0\" encoding=\"GB18030\"?><progress document-id=\"c\">"
      "<station name=\"";
  input.push_back(static_cast<char>(0xB6));
  input.push_back(static_cast<char>(0xAB));
  input.push_back(static_cast<char>(0xD5));
  input.push_back(static_cast<char>(0xBE));
  input += "\"><interval id=\"I-X\">"
           "<!-- comment across a split boundary -->"
           "<work-section id=\"a\" start=\"01:00\" end=\"02:00\" "
           "status=\"planned\" budget=\"3\"/>"
           "<work-section id=\"bad-length\" length=\"4\" station=\"B\" "
           "start=\"1\" end=\"2\" status=\"p\">payload</work-section>"
           "<work-section id=\"b\" station=\"京\" interval=\"I-Y\" "
           "start=\"03:00\" end=\"04:00\" status=\"planned\" budget=\"5\"/>"
           "</interval></station>"
           "<cancel id=\"b\"/><correction id=\"b\" start=\"05:00\"/>"
           "<cancel id=\"never\"/>"
           "</progress>";
  return input;
}

void testBasicAndCorrectionAfterCancel() {
  const auto snapshot = run(basicDocument(), {1, 2, 3, 7, 65536});
  CHECK(snapshot.active_sections.size() == 1);
  CHECK(snapshot.active_sections[0].id == "S1");
  CHECK(snapshot.active_sections[0].station == "东站");
  CHECK(snapshot.interval_budgets.size() == 1);
  CHECK(snapshot.interval_budgets[0].occupied == 12.0);
  CHECK(snapshot.rejects.empty());
}

void testChunkInvariance() {
  const std::string input = basicDocument() + basicDocument();
  const auto baseline = run(input, {input.size()});
  for (const auto& pattern :
       std::vector<std::vector<std::size_t>>{{1}, {2}, {3, 5, 11},
                                             {17, 1, 4096}}) {
    const auto current = run(input, pattern);
    CHECK(current.active_sections.size() == baseline.active_sections.size());
    CHECK(current.interval_budgets.size() ==
          baseline.interval_budgets.size());
    CHECK(current.rejects.size() == baseline.rejects.size());
    if (!baseline.active_sections.empty() && !current.active_sections.empty()) {
      CHECK(current.active_sections[0].station ==
            baseline.active_sections[0].station);
    }
  }
}

void testComplexDocumentAllChunkSizes() {
  const std::string input = complexDocument();
  const std::string baseline = fingerprint(run(input, {input.size()}));
  for (std::size_t chunk = 1; chunk <= 97; ++chunk) {
    CHECK(fingerprint(run(input, {chunk})) == baseline);
  }
  CHECK(fingerprint(run(input, {1, 31, 2, 64, 7, 4096})) == baseline);
}

void testLengthMismatchIsLocal() {
  const std::string input =
      "<?xml version=\"1.0\" encoding=\"GB18030\"?><progress>"
      "<work-section id=\"bad\" length=\"1\" station=\"A\" start=\"1\" "
      "end=\"2\" status=\"p\">payload</work-section>"
      "<work-section id=\"good\" station=\"B\" start=\"3\" end=\"4\" "
      "status=\"p\" budget=\"5\"/>"
      "</progress>";
  const auto snapshot = run(input, {1});
  CHECK(snapshot.active_sections.size() == 1);
  CHECK(snapshot.active_sections[0].id == "good");
  CHECK(snapshot.rejects.size() == 1);
  CHECK(snapshot.rejects[0].category == gsb::RejectCategory::LengthMismatch);
  CHECK(snapshot.rejects[0].offset == input.find("<work-section id=\"bad\""));
}

void testCancelTargetMissing() {
  const std::string input =
      "<progress><cancel id=\"missing\"/></progress>";
  const auto snapshot = run(input, {1});
  CHECK(snapshot.active_sections.empty());
  CHECK(snapshot.rejects.size() == 1);
  CHECK(snapshot.rejects[0].category ==
        gsb::RejectCategory::CancelTargetMissing);
}

void testUnclosedAtEof() {
  const std::string input =
      "<progress><work-section id=\"open\" station=\"A\" start=\"1\" "
      "end=\"2\" status=\"p\">";
  const auto snapshot = run(input, {2});
  CHECK(snapshot.active_sections.empty());
  CHECK(snapshot.rejects.size() == 1);
  CHECK(snapshot.rejects[0].category ==
        gsb::RejectCategory::StructureUnclosed);
}

void testEmptyStream() {
  const auto snapshot = run("", {1});
  CHECK(snapshot.active_sections.empty());
  CHECK(snapshot.rejects.empty());
  CHECK(snapshot.stats.documents == 0);
}

void testUtf8UnderGbDeclaration() {
  const std::string station = "京";
  const std::string input =
      "<?xml version=\"1.0\" encoding=\"GB18030\"?><progress>"
      "<work-section id=\"u\" station=\"" + station +
      "\" interval=\"I\" start=\"1\" end=\"2\" status=\"p\" budget=\"1\"/>"
      "</progress>";
  const auto snapshot = run(input, {1});
  CHECK(snapshot.active_sections.size() == 1);
  CHECK(snapshot.active_sections[0].station == station);
  CHECK(snapshot.rejects.empty());
  CHECK(snapshot.stats.recovered_charset_values > 0);
}

void testBrokenContinuationRejectsOneSection() {
  std::string input =
      "<?xml version=\"1.0\" encoding=\"GB18030\"?><progress>"
      "<work-section id=\"bad\" station=\"";
  input.push_back(static_cast<char>(0xC2));
  input += "\" start=\"1\" end=\"2\" status=\"p\"/>"
           "<work-section id=\"ok\" station=\"B\" start=\"1\" end=\"2\" "
           "status=\"p\"/>"
           "</progress>";
  const auto snapshot = run(input, {1, 2, 3});
  CHECK(snapshot.active_sections.size() == 1);
  if (!snapshot.active_sections.empty()) {
    CHECK(snapshot.active_sections[0].id == "ok");
  }
  CHECK(snapshot.rejects.size() == 1);
  if (!snapshot.rejects.empty()) {
    CHECK(snapshot.rejects[0].category ==
              gsb::RejectCategory::BrokenContinuation ||
          snapshot.rejects[0].category ==
              gsb::RejectCategory::CharsetMismatch);
  }
}

void testCommentAcrossChunks() {
  const std::string input =
      "<progress><!-- a comment crossing a boundary -->"
      "<work-section id=\"s\" station=\"A\" start=\"1\" end=\"2\" "
      "status=\"p\"/></progress>";
  const auto snapshot = run(input, {7});
  CHECK(snapshot.active_sections.size() == 1);
  CHECK(snapshot.rejects.empty());
}

void testNestedStationIntervalInheritance() {
  const std::string input =
      "<?xml version=\"1.0\" encoding=\"GB18030\"?><progress>"
      "<station name=\"西站\"><interval id=\"I-9\">"
      "<work-section id=\"nested\" start=\"1\" end=\"2\" status=\"p\" "
      "budget=\"4\"/>"
      "</interval></station></progress>";
  const auto snapshot = run(input, {1, 4, 9});
  CHECK(snapshot.active_sections.size() == 1);
  if (!snapshot.active_sections.empty()) {
    CHECK(snapshot.active_sections[0].station == "西站");
    CHECK(snapshot.active_sections[0].interval == "I-9");
  }
  CHECK(snapshot.interval_budgets.size() == 1);
  if (!snapshot.interval_budgets.empty()) {
    CHECK(snapshot.interval_budgets[0].occupied == 4.0);
  }
}

void testActualGb18030AndMixedValues() {
  // 东站 in GB18030, 京 in UTF-8, in the same GB18030-declared document.
  std::string input =
      "<?xml version=\"1.0\" encoding=\"GB18030\"?><progress>"
      "<work-section id=\"gb\" station=\"";
  input.push_back(static_cast<char>(0xB6));
  input.push_back(static_cast<char>(0xAB));
  input.push_back(static_cast<char>(0xD5));
  input.push_back(static_cast<char>(0xBE));
  input += "\" interval=\"I\" start=\"1\" end=\"2\" status=\"p\"/>"
           "<work-section id=\"utf\" station=\"京\" interval=\"I\" "
           "start=\"1\" end=\"2\" status=\"p\"/>"
           "</progress>";
  const auto snapshot = run(input, {1, 3, 5});
  CHECK(snapshot.active_sections.size() == 2);
  if (snapshot.active_sections.size() == 2) {
    CHECK(snapshot.active_sections[0].station == "东站");
    CHECK(snapshot.active_sections[1].station == "京");
  }
  CHECK(snapshot.rejects.empty());
}

void testMissingDocumentCloseStillKeepsCompletedSections() {
  const std::string input =
      "<progress><work-section id=\"complete\" station=\"A\" start=\"1\" "
      "end=\"2\" status=\"p\"/><station name=\"B\">";
  const auto snapshot = run(input, {2});
  CHECK(snapshot.active_sections.size() == 1);
  CHECK(snapshot.rejects.size() == 1);
  if (!snapshot.rejects.empty()) {
    CHECK(snapshot.rejects[0].category ==
          gsb::RejectCategory::StructureUnclosed);
  }
}

void testBomOffsetsSurviveSingleByteChunks() {
  std::string input("\xEF\xBB\xBF", 3);
  input +=
      "<?xml version=\"1.0\" encoding=\"GB18030\"?><progress>"
      "<work-section id=\"bad\" length=\"1\" station=\"A\" start=\"1\" "
      "end=\"2\" status=\"p\">payload</work-section>"
      "</progress>";
  const auto snapshot = run(input, {1});
  CHECK(snapshot.rejects.size() == 1);
  if (!snapshot.rejects.empty()) {
    CHECK(snapshot.rejects[0].offset ==
          input.find("<work-section id=\"bad\""));
  }
}

void testChildFieldFormAndDeclarationResync() {
  const std::string input =
      "<?xml version=\"1.0\" encoding=\"GB18030\"?><progress>"
      "<work-section><id>child-fields</id><station>京</station>"
      "<interval>I-2</interval><start>05:00</start><end>06:00</end>"
      "<status>planned</status><budget>7</budget></work-section>"
      "<work-section id=\"truncated\" station=\"A\" start=\"1\">"
      "<?xml version=\"1.0\" encoding=\"GB18030\"?><progress>"
      "<work-section id=\"after\" station=\"B\" start=\"2\" end=\"3\" "
      "status=\"p\"/></progress>";
  const auto snapshot = run(input, {1, 5, 13});
  CHECK(snapshot.active_sections.size() == 2);
  CHECK(snapshot.rejects.size() == 1);
  if (snapshot.active_sections.size() == 2) {
    CHECK(snapshot.active_sections[0].id == "child-fields");
    CHECK(snapshot.active_sections[1].id == "after");
  }
}

void testAuditCapKeepsActiveEvidence() {
  const auto nonce =
      std::chrono::steady_clock::now().time_since_epoch().count();
  const std::filesystem::path directory =
      std::filesystem::temp_directory_path() /
      ("gsb-selftest-audit-" + std::to_string(nonce));
  gsb::KernelOptions options;
  options.audit.enabled = true;
  options.audit.directory = directory.string();
  options.audit.max_bytes = 1024 * 1024;
  options.audit.segment_bytes = 64 * 1024;
  gsb::Kernel kernel(options);
  std::string input = "<?xml version=\"1.0\" encoding=\"GB18030\"?><progress>";
  for (int i = 0; i < 120; ++i) {
    input += "<work-section id=\"keep-" + std::to_string(i) +
             "\" station=\"A\" interval=\"I\" start=\"1\" end=\"2\" "
             "status=\"p\" budget=\"1\"/>";
  }
  for (int i = 0; i < 2000; ++i) {
    input += "<cancel id=\"missing-" + std::to_string(i) + "\"/>";
  }
  input += "</progress>";
  kernel.feed(input);
  kernel.finish();
  const auto snapshot = kernel.snapshot();
  CHECK(snapshot.active_sections.size() == 120);
  CHECK(snapshot.rejects.size() == 2000);

  std::uint64_t total = 0;
  for (const auto& entry : std::filesystem::directory_iterator(directory)) {
    if (entry.is_regular_file()) {
      total += entry.file_size();
      if (total > options.audit.max_bytes) {
        std::cerr << "audit file " << entry.path().filename().string()
                  << " size=" << entry.file_size() << '\n';
      }
    }
  }
  CHECK(total <= options.audit.max_bytes);

  std::ifstream snapshot_file(directory / "final-snapshot.json",
                              std::ios::binary);
  const std::string snapshot_text(
      (std::istreambuf_iterator<char>(snapshot_file)),
      std::istreambuf_iterator<char>());
  CHECK(snapshot_text.find("\"id\":\"keep-0\"") != std::string::npos);
  CHECK(snapshot_text.find("\"id\":\"keep-119\"") != std::string::npos);
  std::error_code ignored;
  std::filesystem::remove_all(directory, ignored);
}

void testCancelAndCorrectionChildFields() {
  const std::string input =
      "<progress>"
      "<work-section id=\"A\" station=\"S\" start=\"1\" end=\"2\" "
      "status=\"p\"/><cancel><id>A</id></cancel>"
      "<work-section id=\"B\" station=\"S\" start=\"1\" end=\"2\" "
      "status=\"p\"/><correction><id>B</id><end>9</end></correction>"
      "</progress>";
  const auto snapshot = run(input, {1, 3, 11});
  CHECK(snapshot.active_sections.size() == 1);
  if (!snapshot.active_sections.empty()) {
    CHECK(snapshot.active_sections[0].id == "B");
    CHECK(snapshot.active_sections[0].end == "9");
  }
  CHECK(snapshot.rejects.empty());
}

}  // namespace

int main() {
  testBasicAndCorrectionAfterCancel();
  testChunkInvariance();
  testComplexDocumentAllChunkSizes();
  testLengthMismatchIsLocal();
  testCancelTargetMissing();
  testUnclosedAtEof();
  testEmptyStream();
  testUtf8UnderGbDeclaration();
  testBrokenContinuationRejectsOneSection();
  testCommentAcrossChunks();
  testNestedStationIntervalInheritance();
  testActualGb18030AndMixedValues();
  testMissingDocumentCloseStillKeepsCompletedSections();
  testBomOffsetsSurviveSingleByteChunks();
  testChildFieldFormAndDeclarationResync();
  testAuditCapKeepsActiveEvidence();
  testCancelAndCorrectionChildFields();
  if (failures != 0) {
    std::cerr << failures << " test(s) failed\n";
    return 1;
  }
  std::cout << "all self-tests passed\n";
  return 0;
}
