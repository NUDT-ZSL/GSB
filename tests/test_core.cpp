#include "gsb/stream_parser.h"

#include <cstdint>
#include <iostream>
#include <string>
#include <vector>

namespace {

int failures = 0;

#define CHECK(condition)                                                     \
  do {                                                                       \
    if (!(condition)) {                                                      \
      std::cerr << __FILE__ << ':' << __LINE__ << ": CHECK failed: "         \
                << #condition << '\n';                                       \
      ++failures;                                                            \
    }                                                                        \
  } while (false)

bool same_element(const gsb::Element& left, const gsb::Element& right) {
  if (left.doc_index != right.doc_index || left.path != right.path ||
      left.name != right.name || left.id != right.id ||
      left.duplicate_id != right.duplicate_id ||
      left.id_occurrence != right.id_occurrence || left.empty != right.empty ||
      left.self_closing != right.self_closing ||
      left.range.begin != right.range.begin ||
      left.range.end != right.range.end || left.text != right.text ||
      left.tail != right.tail ||
      left.attributes.size() != right.attributes.size() ||
      left.text_segments.size() != right.text_segments.size() ||
      left.tail_segments.size() != right.tail_segments.size()) {
    return false;
  }
  for (std::size_t i = 0; i < left.attributes.size(); ++i) {
    if (left.attributes[i].name != right.attributes[i].name ||
        left.attributes[i].value != right.attributes[i].value ||
        left.attributes[i].value_range.begin !=
            right.attributes[i].value_range.begin ||
        left.attributes[i].value_range.end !=
            right.attributes[i].value_range.end) {
      return false;
    }
  }
  for (std::size_t i = 0; i < left.text_segments.size(); ++i) {
    if (left.text_segments[i].category != right.text_segments[i].category ||
        left.text_segments[i].content != right.text_segments[i].content ||
        left.text_segments[i].range.begin !=
            right.text_segments[i].range.begin ||
        left.text_segments[i].range.end !=
            right.text_segments[i].range.end) {
      return false;
    }
  }
  for (std::size_t i = 0; i < left.tail_segments.size(); ++i) {
    if (left.tail_segments[i].category != right.tail_segments[i].category ||
        left.tail_segments[i].content != right.tail_segments[i].content ||
        left.tail_segments[i].range.begin !=
            right.tail_segments[i].range.begin ||
        left.tail_segments[i].range.end !=
            right.tail_segments[i].range.end) {
      return false;
    }
  }
  return true;
}

void check_same_result(const gsb::ParseResult& reference,
                       const gsb::ParseResult& candidate,
                       std::size_t chunk_size) {
  CHECK(reference.elements.size() == candidate.elements.size());
  CHECK(reference.rejects.size() == candidate.rejects.size());
  CHECK(reference.documents.size() == candidate.documents.size());
  const std::size_t elements =
      std::min(reference.elements.size(), candidate.elements.size());
  for (std::size_t i = 0; i < elements; ++i) {
    if (!same_element(reference.elements[i], candidate.elements[i])) {
      std::cerr << "element mismatch at chunk " << chunk_size << " index " << i
                << " path=" << reference.elements[i].path << '\n';
      ++failures;
      break;
    }
  }
  const std::size_t rejects =
      std::min(reference.rejects.size(), candidate.rejects.size());
  for (std::size_t i = 0; i < rejects; ++i) {
    CHECK(reference.rejects[i].path == candidate.rejects[i].path);
    CHECK(reference.rejects[i].reason == candidate.rejects[i].reason);
    CHECK(reference.rejects[i].stopped.begin ==
          candidate.rejects[i].stopped.begin);
    CHECK(reference.rejects[i].stopped.end == candidate.rejects[i].stopped.end);
  }
  const std::size_t documents =
      std::min(reference.documents.size(), candidate.documents.size());
  for (std::size_t i = 0; i < documents; ++i) {
    CHECK(reference.documents[i].status == candidate.documents[i].status);
    CHECK(reference.documents[i].range.begin ==
          candidate.documents[i].range.begin);
    CHECK(reference.documents[i].range.end == candidate.documents[i].range.end);
    CHECK(reference.documents[i].resume_doc_index ==
          candidate.documents[i].resume_doc_index);
    CHECK(reference.documents[i].resume_path ==
          candidate.documents[i].resume_path);
  }
}

void test_basic_text_tail_and_attributes() {
  const std::string xml =
      "<?xml version=\"1.0\"?><root id=\"r\">A<item id=\"1\" "
      "mask=\"x<y>z\" escaped=\"&lt;&amp;&gt;\"/>T<!--c--><empty></empty>U"
      "<item id=\"1\">in<sub/>tail</item></root>";
  const gsb::ParseResult result = gsb::parse_stream(xml, 1);
  CHECK(result.rejects.empty());
  CHECK(result.documents.size() == 1);
  CHECK(result.elements.size() == 5);
  CHECK(result.elements[0].path == "/root");
  CHECK(result.elements[0].text == "A");
  CHECK(result.elements[1].path == "/root/item[1]");
  CHECK(result.elements[1].empty);
  CHECK(result.elements[1].self_closing);
  CHECK(result.elements[1].text.empty());
  CHECK(result.elements[1].tail == "T");
  CHECK(result.elements[1].attributes.size() == 3);
  CHECK(result.elements[1].attributes[1].value == "x<y>z");
  CHECK(result.elements[1].attributes[2].value == "<&>");
  CHECK(result.elements[1].duplicate_id);
  CHECK(result.elements[2].path == "/root/empty[1]");
  CHECK(result.elements[2].empty);
  CHECK(result.elements[2].tail == "U");
  CHECK(result.elements[3].path == "/root/item[2]");
  CHECK(result.elements[3].text == "in");
  CHECK(result.elements[3].duplicate_id);
  CHECK(result.elements[4].path == "/root/item[2]/sub[1]");
  CHECK(result.elements[4].text.empty());
  CHECK(result.elements[4].tail == "tail");
}

void test_chunk_invariance() {
  std::string xml;
  xml.reserve(20000);
  xml += "<?xml version=\"1.0\" encoding=\"UTF-8\"?>";
  for (int doc = 0; doc < 3; ++doc) {
    xml += "<channelGeometry id=\"D";
    xml += std::to_string(doc);
    xml += "\" glyph=\"\xF0\x9F\x9B\xB6\" combining=\"e\xCC\x81\">";
    for (int segment = 0; segment < 8; ++segment) {
      xml += "<segment id=\"S";
      xml += std::to_string(segment);
      xml += "\" mask=\"a<b>c\" text=\"&lt;上行&gt;\">前";
      xml += "<point id=\"P";
      xml += std::to_string(segment);
      xml += "\"/>";
      xml += "后\xF0\x9F\x9B\xB6";
      xml += "<![CDATA[<raw>&data;]]>";
      xml += "</segment>";
    }
    xml += "<empty/><tail>e\xCC\x81</tail></channelGeometry>";
  }

  const gsb::ParseResult reference = gsb::parse_stream(xml, xml.size());
  CHECK(reference.elements.size() == 57);
  CHECK(reference.rejects.empty());
  for (std::size_t chunk : {std::size_t(1), std::size_t(2), std::size_t(3),
                            std::size_t(5), std::size_t(17), std::size_t(257),
                            std::size_t(4096)}) {
    const gsb::ParseResult candidate = gsb::parse_stream(xml, chunk);
    check_same_result(reference, candidate, chunk);
  }
}

void test_error_isolation_and_resume() {
  const std::string xml =
      "<?xml version=\"1.0\"?><root><bad attr=\"oops><ok id=\"x\"/>"
      "<after/></root>"
      "<?xml version=\"1.0\"?><root><1illegal><ok2/></1illegal><keep/>"
      "</root>"
      "<?xml version=\"1.0\"?><root><seg>abc\x01"
      "def</seg><keep2/></root>"
      "<?xml version=\"1.0\"?><root><seg><inner/></root>"
      "<?xml version=\"1.0\"?><root><keep3/></root>";
  const gsb::ParseResult result = gsb::parse_stream(xml, 1);
  CHECK(result.documents.size() == 5);
  CHECK(result.rejects.size() == 4);
  CHECK(result.rejects[0].reason ==
        gsb::RejectReason::attribute_quote_unclosed);
  CHECK(result.rejects[1].reason == gsb::RejectReason::illegal_element_name);
  CHECK(result.rejects[2].reason == gsb::RejectReason::illegal_text_character);
  CHECK(result.rejects[3].reason == gsb::RejectReason::element_unclosed);

  bool saw_ok = false;
  bool saw_after = false;
  bool saw_keep = false;
  bool saw_keep2 = false;
  bool saw_keep3 = false;
  for (const auto& element : result.elements) {
    saw_ok = saw_ok || element.path == "/root/ok[1]";
    saw_after = saw_after || element.path == "/root/after[1]";
    saw_keep = saw_keep || element.path == "/root/keep[1]";
    saw_keep2 = saw_keep2 || element.path == "/root/keep2[1]";
    saw_keep3 = saw_keep3 || element.path == "/root/keep3[1]";
  }
  CHECK(saw_ok);
  CHECK(saw_after);
  CHECK(saw_keep);
  CHECK(saw_keep2);
  CHECK(saw_keep3);
  CHECK(result.documents[0].resume_doc_index == 2);
  CHECK(result.documents[0].resume_path == "/root");
  CHECK(result.documents[3].resume_doc_index == 5);
  CHECK(result.documents[3].resume_path == "/root");
}

void test_root_only_and_empty() {
  const std::string xml =
      "<?xml version=\"1.0\"?><root/>"
      "<?xml version=\"1.0\"?><root></root>"
      "<?xml version=\"1.0\"?><root><empty id=\"a\"/><empty id=\"a\"/></root>";
  const gsb::ParseResult result = gsb::parse_stream(xml, 2);
  CHECK(result.documents.size() == 3);
  CHECK(result.documents[0].root_only);
  CHECK(result.documents[1].root_only);
  CHECK(!result.documents[2].root_only);
  CHECK(result.elements.size() == 5);
  CHECK(result.elements[0].empty);
  CHECK(result.elements[1].empty);
  CHECK(result.elements[3].empty);
  CHECK(result.elements[4].empty);
  CHECK(result.elements[3].duplicate_id);
  CHECK(result.elements[4].duplicate_id);
}

void test_pending_and_unclosed() {
  gsb::StreamParser parser({}, {});
  const std::string prefix = "<?xml version=\"1.0\"?><root><segment id=\"x";
  parser.feed(prefix);
  const auto pending = parser.pending();
  CHECK(!pending.empty());
  if (!pending.empty()) {
    CHECK(pending[0].doc_index == 1);
    CHECK(pending[0].phase == "attribute_value");
    CHECK(pending[0].path == "/root/segment[1]");
    CHECK(pending[0].reason_if_stream_ends ==
          gsb::RejectReason::attribute_quote_unclosed);
  }
  parser.feed(">text");
  parser.finish();
  CHECK(parser.documents().size() == 1);
  CHECK(parser.documents()[0].status == gsb::DocumentStatus::rejected);
  CHECK(!parser.rejects().empty());
  CHECK(parser.rejects().back().reason ==
        gsb::RejectReason::element_unclosed);
}

void test_empty_attribute_and_comment_ownership() {
  const std::string xml =
      "<root>a<!--first-->b<empty/>c<!--second-->d<child/>e</root>";
  const gsb::ParseResult result = gsb::parse_stream(xml, xml.size());
  CHECK(result.rejects.empty());
  CHECK(result.elements.size() == 3);
  CHECK(result.elements[0].text == "ab");
  CHECK(result.elements[1].text.empty());
  CHECK(result.elements[1].tail == "cd");
  CHECK(result.elements[2].tail == "e");
  CHECK(result.elements[0].text_segments.size() == 3);
  CHECK(result.elements[0].text_segments[1].category ==
        gsb::TextCategory::comment);
}

void test_concatenated_without_declaration_and_cdata_markup() {
  const std::string xml =
      "<root><a/></root><root><x><![CDATA[</root><root>]]></x><y/></root>";
  const gsb::ParseResult result = gsb::parse_stream(xml, 3);
  CHECK(result.rejects.empty());
  CHECK(result.documents.size() == 2);
  CHECK(result.elements.size() == 5);
  CHECK(result.elements[0].path == "/root");
  CHECK(result.elements[1].path == "/root/a[1]");
  CHECK(result.elements[3].path == "/root/x[1]");
  CHECK(result.elements[3].text == "</root><root>");
  CHECK(result.elements[3].text_segments.size() == 1);
  CHECK(result.elements[3].text_segments[0].cdata);
  CHECK(result.elements[4].path == "/root/y[1]");
}

void test_numeric_surrogate_is_rejected_without_collateral() {
  const std::string xml = "<root><bad>&#xD800;</bad><keep/></root>";
  const gsb::ParseResult result = gsb::parse_stream(xml, 1);
  CHECK(result.documents.size() == 1);
  CHECK(result.rejects.size() == 1);
  CHECK(result.rejects[0].reason == gsb::RejectReason::illegal_text_character);
  CHECK(result.elements.size() == 2);
  CHECK(result.elements[1].path == "/root/keep[1]");
}

}  // namespace

int main() {
  test_basic_text_tail_and_attributes();
  test_chunk_invariance();
  test_error_isolation_and_resume();
  test_root_only_and_empty();
  test_pending_and_unclosed();
  test_empty_attribute_and_comment_ownership();
  test_concatenated_without_declaration_and_cdata_markup();
  test_numeric_surrogate_is_rejected_without_collateral();
  if (failures != 0) {
    std::cerr << failures << " checks failed\n";
    return 1;
  }
  std::cout << "all core checks passed\n";
  return 0;
}
