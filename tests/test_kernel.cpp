#include "ocean/attribution.hpp"
#include "ocean/reference.hpp"
#include "ocean/types.hpp"

#include <cstdlib>
#include <iostream>
#include <string>
#include <vector>

using namespace ocean;

namespace {

int failures = 0;

void check(bool condition, const std::string& message) {
  if (!condition) {
    ++failures;
    std::cerr << "FAIL: " << message << '\n';
  }
}

class VectorSink final : public AccountSink {
 public:
  std::vector<ObjectRecord> records;
  void emit(const ObjectRecord& record) override { records.push_back(record); }
};

bool sameRequired(const ObjectRecord& a, const ObjectRecord& b) {
  return a.doc_index == b.doc_index && a.depth == b.depth &&
         a.key_token.start == b.key_token.start && a.key_token.end == b.key_token.end &&
         a.key_content.start == b.key_content.start &&
         a.key_content.end == b.key_content.end && a.open_offset == b.open_offset &&
         a.end_type == b.end_type &&
         (a.end_type != EndType::MatchedBrace || a.close_offset == b.close_offset) &&
         a.key_path == b.key_path && a.key_role == b.key_role;
}

void compareWithReference(const std::string& input, const std::string& label) {
  ReferenceResult truth = parseWholeStream(input);
  VectorSink sink;
  StreamingAttributor kernel(sink);
  kernel.feed(input.data(), input.size());
  kernel.finish();
  check(!kernel.hasError(), label + ": kernel error " + kernel.error());
  check(sink.records.size() == truth.records.size(),
        label + ": record count kernel=" + std::to_string(sink.records.size()) +
                " truth=" + std::to_string(truth.records.size()));
  std::size_t common = std::min(sink.records.size(), truth.records.size());
  for (std::size_t i = 0; i < common; ++i) {
    check(sameRequired(sink.records[i], truth.records[i]),
          label + ": record mismatch at " + std::to_string(i));
  }
}

void testEveryTwoWayCut() {
  const std::string input =
      "{\"ns:键\":\"海洋\",\"meta\":{\"多字节\":\"a\\u6d77\\\"x\\n\"},\"arr\":[{\"id\":1},"
      "[2,\"中\"]]}@@OCEAN_DOC_END@@\n\n"
      "{\"param\":{\"depth\":7000}}@@OCEAN_DOC_END@@\n";
  ReferenceResult truth = parseWholeStream(input);
  for (std::size_t cut = 0; cut <= input.size(); ++cut) {
    VectorSink sink;
    StreamingAttributor kernel(sink);
    kernel.feed(input.data(), cut);
    kernel.feed(input.data() + cut, input.size() - cut);
    kernel.feed(nullptr, 0);
    kernel.finish();
    check(!kernel.hasError(), "two-way cut " + std::to_string(cut) + " error");
    check(sink.records.size() == truth.records.size(),
          "two-way cut " + std::to_string(cut) + " count " + std::to_string(sink.records.size()) +
              "/" + std::to_string(truth.records.size()));
    std::size_t common = std::min(sink.records.size(), truth.records.size());
    for (std::size_t i = 0; i < common; ++i) {
      check(sameRequired(sink.records[i], truth.records[i]),
            "two-way cut " + std::to_string(cut) + " record " + std::to_string(i));
    }
  }
}

void testBytewiseAndZeros() {
  const std::string input = "{\"a\":{\"b\":\"多\\\"\\n\"},\"c\":[1,{\"d\":2}]}@@OCEAN_DOC_END@@\n";
  ReferenceResult truth = parseWholeStream(input);
  VectorSink sink;
  StreamingAttributor kernel(sink);
  kernel.feed(nullptr, 0);
  for (std::size_t i = 0; i < input.size(); ++i) {
    kernel.feed(input.data() + i, 1);
    if (i % 5 == 0) kernel.feed("", 0);
  }
  kernel.feed("", 0);
  kernel.finish();
  check(sink.records.size() == truth.records.size(), "bytewise count");
  for (std::size_t i = 0; i < std::min(sink.records.size(), truth.records.size()); ++i) {
    check(sameRequired(sink.records[i], truth.records[i]), "bytewise record " + std::to_string(i));
  }
}

void testTruncatedPending() {
  const std::string truncated = "{\"a\":{\"b\":\"abc";
  VectorSink sink;
  StreamingAttributor kernel(sink);
  kernel.feed(truncated.data(), truncated.size());
  std::vector<PendingIdentity> pending;
  kernel.collectPendingIdentities(pending);
  check(pending.size() == 2, "truncated pending count=" + std::to_string(pending.size()));
  if (pending.size() == 2) {
    check(pending[0].doc_index == 0 && pending[0].depth == 1 && pending[0].open_offset == 0,
          "root pending identity");
    check(pending[1].doc_index == 0 && pending[1].depth == 2 && pending[1].open_offset == 5,
          "child pending identity");
    check(pending[1].key_token.start == 1 && pending[1].key_token.end == 4,
          "child key exact range");
  }
  kernel.finish();
  check(sink.records.size() == 2, "eof records count");
  check(sink.records[0].end_type == EndType::UnexpectedEof &&
            sink.records[1].end_type == EndType::UnexpectedEof,
        "eof end types");
  check(sink.records[0].depth == 1 && sink.records[1].depth == 2, "eof depths");
}

void testMarkerBoundaryAttribution() {
  const std::string stream =
      "{\"outer\":{\"x\":1}}@@OCEAN_DOC_END@@\n{\"outer\":{\"x\":2}}@@OCEAN_DOC_END@@\n";
  VectorSink sink;
  StreamingAttributor kernel(sink);
  const std::size_t marker_pos = stream.find(kDocumentEndMarker);
  kernel.feed(stream.data(), marker_pos + 3);
  kernel.feed(stream.data() + marker_pos + 3, stream.size() - marker_pos - 3);
  kernel.finish();
  check(sink.records.size() == 4, "marker stream object count");
  if (sink.records.size() == 4) {
    // Emission order: nested outer doc0, root doc0, nested outer doc1, root doc1.
    check(sink.records[0].doc_index == 0 && sink.records[0].depth == 2 &&
              sink.records[0].key_token.start == 1 && sink.records[0].key_token.end == 8,
          "first nested object stays doc0");
    check(sink.records[1].doc_index == 0 && sink.records[1].depth == 1, "first root doc0");
    check(sink.records[2].doc_index == 1 && sink.records[2].depth == 2 &&
              sink.records[2].key_token.start > marker_pos,
          "second nested object belongs doc1");
    check(sink.records[3].doc_index == 1 && sink.records[3].depth == 1, "second root doc1");
  }
}

void testMultibyteKeySpan() {
  const std::string input = "{\"海洋深度\":{\"x\":1}}";
  const std::size_t key_quote = input.find('"');
  const std::size_t key_close = input.find('"', key_quote + 1);
  VectorSink sink;
  StreamingAttributor kernel(sink);
  // Cut after the first byte of the first multibyte character.
  kernel.feed(input.data(), key_quote + 4);
  kernel.feed(input.data() + key_quote + 4, input.size() - key_quote - 4);
  kernel.finish();
  ReferenceResult truth = parseWholeStream(input);
  check(sink.records.size() == truth.records.size(), "multibyte count");
  for (const auto& record : sink.records) {
    if (record.key_role == "member") {
      check(record.key_token.start == key_quote && record.key_token.end == key_close + 1,
            "multibyte key range exact");
      check(record.key_text == "海洋深度", "multibyte decoded key");
    }
  }
}

}  // namespace

int main() {
  compareWithReference(R"({"a":{"b":[1,{"c":"x"}]},"s":"\u4e2d\"\\n"})", "basic");
  testEveryTwoWayCut();
  testBytewiseAndZeros();
  testTruncatedPending();
  testMarkerBoundaryAttribution();
  testMultibyteKeySpan();

  if (failures == 0) {
    std::cout << "all kernel tests passed\n";
    return 0;
  }
  std::cerr << failures << " kernel test failure(s)\n";
  return 1;
}
