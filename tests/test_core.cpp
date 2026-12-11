#include <algorithm>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <string>
#include <vector>

#include "cnnet/parser.hpp"

namespace {

using cnnet::ArrivalMode;
using cnnet::DocumentOutcome;
using cnnet::DocumentStatus;
using cnnet::ParserOptions;

struct Run {
  cnnet::FileRunResult result;
  std::vector<DocumentOutcome> outcomes;
};

Run run(const std::filesystem::path& path, const char* mode) {
  Run out;
  ParserOptions options;
  options.track_pending = true;
  options.keep_partial_elements = true;
  out.result = cnnet::run_file(
      path.string(), cnnet::parse_arrival_mode(mode), options,
      [&](DocumentOutcome&& outcome) {
        out.outcomes.push_back(std::move(outcome));
      },
      {});
  return out;
}

std::string identity(const cnnet::ElementRecord& element) {
  return element.identity.canonical_name + "|" +
         std::to_string(element.open_range.begin) + ":" +
         std::to_string(element.open_range.end) + "|" +
         std::to_string(element.whole_range.begin) + ":" +
         std::to_string(element.whole_range.end);
}

std::vector<std::string> accepted_markers(const Run& run) {
  std::vector<std::string> result;
  for (const auto& outcome : run.outcomes) {
    if (outcome.document.status != DocumentStatus::Accepted) continue;
    for (const auto& element : outcome.elements) {
      result.push_back(std::to_string(outcome.document.document) + "|" +
                       identity(element));
    }
  }
  return result;
}

void require(bool condition, const char* message) {
  if (!condition) {
    std::cerr << "FAIL: " << message << "\n";
    std::exit(1);
  }
}

}  // namespace

int main() {
  const std::string xml =
      "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n"
      "<a:controlNetwork xmlns:a=\"urn:gsb:control:network\" "
      "xmlns:st=\"urn:gsb:control:station\" 站=\"沪宁&amp;一站\">"
      "<st:测站 st:站名=\"沪&#x5B81;&amp;一站\"/>"
      "<a:控制点 code=\"CP-1\" 点号=\"CP-1\" x=\"1\" y=\"2\"/>"
      "<a:连边 from=\"CP-1\" to=\"CP-1\" observation=\"123\"/>"
      "</a:controlNetwork>\n"
      "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n"
      "<b:controlNetwork xmlns:b=\"urn:gsb:control:network\">"
      "<b:controlPoint code=\"CP-2\" 点号=\"CP-2\"/>"
      "</b:controlNetwork>\n"
      "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n"
      "<c:controlNetwork xmlns:c=\"urn:gsb:control:network\">"
      "<c:controlPoint code=\"BROKEN\" 点号=\"BROKEN\">\n"
      "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n"
      "<controlNetwork xmlns=\"urn:gsb:control:network\">"
      "<组 xmlns=\"\"><meta 来源=\"取消默认命名空间\"/></组>"
      "<controlPoint code=\"CP-3\" 点号=\"CP-3\"/>"
      "</controlNetwork>\n";
  const auto path = std::filesystem::temp_directory_path() /
                    "controlnet-core-test.xml";
  {
    std::ofstream out(path, std::ios::binary);
    out << xml;
  }

  const char* modes[] = {"whole", "byte", "name", "utf8",
                         "attribute", "entity", "burst"};
  Run reference = run(path, "whole");
  require(reference.result.summary.documents == 4,
          "four document segments must be isolated");
  require(reference.result.summary.accepted_documents == 3,
          "three documents accepted");
  require(reference.result.summary.rejected_documents == 1,
          "malformed document rejected");
  require(reference.outcomes[2].document.status == DocumentStatus::Rejected,
          "third document rejected");
  require(reference.outcomes[3].document.status == DocumentStatus::Accepted,
          "document after malformed one accepted");
  require(reference.outcomes[3].document.next_accepted_document == 0,
          "no phantom continuation");
  require(reference.result.summary.zero_point_documents == 0,
          "no zero point document in fixture");
  require(reference.result.summary.single_marker_documents == 0,
          "no single marker document in fixture");

  const auto expected = accepted_markers(reference);
  for (const char* mode : modes) {
    Run actual = run(path, mode);
    require(accepted_markers(actual) == expected,
            "marker identities and byte ranges differ across arrival mode");
    require(actual.result.summary.accepted_documents ==
                reference.result.summary.accepted_documents,
            "accepted document count differs across arrival mode");
    require(actual.result.summary.rejected_documents ==
                reference.result.summary.rejected_documents,
            "rejected document count differs across arrival mode");
    require(actual.result.pending.opened ==
                actual.result.pending.resolved +
                    actual.result.pending.unresolved,
            "pending fragments do not have one-to-one outcomes");
    require(actual.result.pending.duplicate_finalizations == 0,
            "pending fragment finalized twice");
    require(actual.result.pending.lost == 0, "pending fragment lost");
  }

  const auto& first = reference.outcomes[0].elements;
  require(first.size() == 4, "first document has four elements");
  require(first[1].identity.canonical_name ==
              "{urn:gsb:control:station}测站",
          "Chinese station identity");
  require(first[2].identity.canonical_name ==
              "{urn:gsb:control:network}控制点",
          "Chinese point identity");
  require(first[3].identity.canonical_name ==
              "{urn:gsb:control:network}连边",
          "Chinese edge identity");

  const auto& fourth = reference.outcomes[3].elements;
  require(fourth.size() == 4, "default namespace cancellation fixture size");
  require(fourth[1].identity.canonical_name == "组",
          "default namespace cancellation yields no namespace");
  require(fourth[2].identity.canonical_name == "meta",
          "nested default cancellation remains in scope");
  require(fourth[3].identity.canonical_name ==
              "{urn:gsb:control:network}controlPoint",
          "expanded name after default namespace declaration");

  const auto rejected = reference.outcomes[2].document;
  require(rejected.range.begin < rejected.range.end,
          "rejection range is source-addressable");
  require(rejected.range.end <= reference.outcomes[3].document.range.begin,
          "rejection range does not consume next document");
  require(!rejected.open_fragments.empty(),
          "truncated document reports unclosed fragments");

  const auto eof_path = std::filesystem::temp_directory_path() /
                        "controlnet-core-eof-test.xml";
  {
    std::ofstream out(eof_path, std::ios::binary);
    out << "<?xml version=\"1.0\"?>\n"
           "<a:controlNetwork xmlns:a=\"urn:gsb:control:network\">"
           "<a:controlPoint code=\"P-4\" 点号=\"P-4";
  }
  Run eof = run(eof_path, "byte");
  require(eof.result.pending.unresolved == 1,
          "mid-attribute EOF leaves exactly one pending fragment");
  require(eof.result.pending.duplicate_finalizations == 0,
          "EOF pending fragment is not finalized twice");
  require(!eof.result.pending.unresolved_at_eof.empty(),
          "EOF pending fragment has a source range");
  const auto& fragment = eof.result.pending.unresolved_at_eof.front();
  require(fragment.kind == "attr_value" &&
              fragment.range.begin <= fragment.range.end,
          "EOF pending fragment identifies the missing attribute tail");
  require(!eof.outcomes.empty() &&
              eof.outcomes.front().document.missing_range.valid(),
          "truncated document carries a missing byte range");

  std::filesystem::remove(path);
  std::filesystem::remove(eof_path);
  std::cout << "controlnet core tests passed\n";
  return 0;
}
