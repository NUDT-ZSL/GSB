#include "gsb/generator.h"

#include <cstdint>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <random>
#include <sstream>
#include <stdexcept>
#include <string>

namespace gsb {
namespace {

constexpr const char* kEmoji = "\xF0\x9F\x9B\xB6";
constexpr const char* kCombining = "e\xCC\x81";

std::uint64_t mix(std::uint64_t value) {
  value ^= value >> 30;
  value *= 0xbf58476d1ce4e5b9ull;
  value ^= value >> 27;
  value *= 0x94d049bb133111ebull;
  value ^= value >> 31;
  return value;
}

void append(std::string& out, std::string_view value) {
  out.append(value.data(), value.size());
}

void append_uint(std::string& out, std::uint64_t value) {
  out += std::to_string(value);
}

std::uint64_t append_common_document(std::string& out, std::uint64_t index,
                                     std::uint64_t seed, bool large,
                                     bool duplicate_ids) {
  std::uint64_t elements = 1;
  append(out, "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n");
  append(out, "<channelGeometry version=\"1.0\" doc=\"");
  append_uint(out, index);
  append(out, "\" surveyor=\"测量员&amp;审核员\" glyph=\"");
  append(out, kEmoji);
  append(out, kCombining);
  append(out, "\">\n");

  const int segment_count = large ? 18 : 7;
  const int point_count = large ? 14 : 5;
  for (int segment = 0; segment < segment_count; ++segment) {
    const std::uint64_t noise =
        mix(seed ^ (index << 16) ^ static_cast<std::uint64_t>(segment));
    append(out, "  <segment id=\"S-");
    append_uint(out, index);
    append(out, "-");
    append_uint(out, static_cast<std::uint64_t>(segment));
    append(out, "\" name=\"主航道&lt;上行&gt; &amp; 支线 ");
    append(out, kEmoji);
    append(out, "\" mask=\"a<b>c\" lane=\"");
    append(out, (segment % 2) == 0 ? "north" : "south");
    append(out, "\">\n");
    ++elements;
    append(out, "    <label>航段 ");
    append_uint(out, static_cast<std::uint64_t>(segment));
    append(out, " &amp; 几何</label>\n");
    ++elements;
    for (int point = 0; point < point_count; ++point) {
      const std::uint64_t pnoise =
          mix(noise ^ static_cast<std::uint64_t>(point + 1));
      append(out, "    <point id=\"P-");
      append_uint(out, index);
      append(out, "-");
      append_uint(out, static_cast<std::uint64_t>(segment));
      append(out, "-");
      append_uint(out, static_cast<std::uint64_t>(point));
      append(out, "\" x=\"");
      append_uint(out, pnoise % 1000000);
      append(out, "\" y=\"");
      append_uint(out, (pnoise >> 20) % 1000000);
      append(out, "\"/>\n");
      ++elements;
    }
    append(out, "    <note>前");
    append(out, kCombining);
    append(out, "<emptyFlag/>后&lt;保留&gt;</note>\n");
    elements += 2;
    append(out, "  </segment>\n");
  }

  for (int area = 0; area < 3; ++area) {
    append(out, "  <noGoArea id=\"N-");
    append_uint(out, index);
    append(out, "-");
    append_uint(out, static_cast<std::uint64_t>(area));
    append(out, "\" name=\"禁行区&lt;");
    append_uint(out, static_cast<std::uint64_t>(area));
    append(out, "&gt; ");
    append(out, kEmoji);
    append(out, "\">\n    <polygon>");
    for (int vertex = 0; vertex < 4; ++vertex) {
      if (vertex) append(out, " ");
      append_uint(out, static_cast<std::uint64_t>(vertex * 1000 + area));
      append(out, ",");
      append_uint(out, static_cast<std::uint64_t>(vertex * 600 + area * 17));
    }
    append(out, "</polygon>\n");
    append(out, "    <!-- 区域边界 ");
    append_uint(out, index);
    append(out, " --><marker id=\"M-");
    append_uint(out, index);
    append(out, "-");
    append_uint(out, static_cast<std::uint64_t>(area));
    append(out, "\"/>\n  </noGoArea>\n");
    elements += 3;
  }

  if (duplicate_ids && index > 0) {
    append(out, "  <duplicate id=\"DUP-");
    append_uint(out, index);
    append(out, "\"/>\n  <duplicate id=\"DUP-");
    append_uint(out, index);
    append(out, "\"/>\n");
    elements += 2;
  }

  if (large) {
    append(out, "  <bulk><![CDATA[");
    std::string block;
    block.reserve(1024);
    for (int i = 0; i < 1024; ++i) {
      block.push_back(static_cast<char>('A' + (i + index) % 26));
      if (i % 127 == 0) block.push_back('\n');
    }
    for (int repeat = 0; repeat < 144; ++repeat) append(out, block);
    append(out, "]]></bulk>\n");
    elements += 1;
  }

  append(out, "  <tailText>尾部 ");
  append(out, kCombining);
  append(out, " &lt;安全&gt;</tailText>\n");
  ++elements;
  append(out, "</channelGeometry>\n");
  return elements;
}

std::uint64_t append_root_only(std::string& out, std::uint64_t index,
                               std::uint64_t seed) {
  append(out, "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n");
  append(out, "<channelGeometry doc=\"");
  append_uint(out, index);
  append(out, "\" surveyor=\"root-only\"");
  if ((mix(seed ^ index) & 1) == 0) {
    append(out, "/>\n");
  } else {
    append(out, "></channelGeometry>\n");
  }
  return 1;
}

std::uint64_t append_fault_document(std::string& out, std::uint64_t index,
                                    std::uint64_t seed) {
  std::uint64_t elements = 0;
  append(out, "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n");
  append(out, "<channelGeometry doc=\"");
  append_uint(out, index);
  append(out, "\">\n");
  append(out, "  <goodBefore id=\"GB-");
  append_uint(out, index);
  append(out, "\"><point id=\"P-BEFORE\"/></goodBefore>\n");
  elements += 2;

  const unsigned fault = static_cast<unsigned>((index / 31) % 4);
  auto append_good_after = [&]() {
    append(out, "  <goodAfter id=\"GA-");
    append_uint(out, index);
    append(out, "\"><point id=\"P-AFTER\"/></goodAfter>\n");
    elements += 2;
    append(out, "  <tailAfter>可定稿尾部</tailAfter>\n");
    ++elements;
  };
  if (fault == 3) append_good_after();

  if (fault == 0) {
    append(out, "  <badAttribute id=\"x\" payload=\"oops><point id=\"PB\"/>"
                "</badAttribute>\n");
  } else if (fault == 1) {
    append(out, "  <1illegal><point id=\"PB\"/></1illegal>\n");
  } else if (fault == 2) {
    append(out, "  <badText>ok\x01"
                "bad</badText>\n");
  } else {
    append(out, "  <badUnclosed><point id=\"PB\"/>\n");
  }

  if (fault != 3) append_good_after();
  append(out, "</channelGeometry>\n");
  return elements;
}

std::uint64_t append_padding_document(std::string& out, std::uint64_t index,
                                      std::uint64_t bytes) {
  append(out, "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n");
  append(out, "<channelGeometry doc=\"");
  append_uint(out, index);
  append(out, "\">\n  <padding><![CDATA[");
  for (std::uint64_t i = 0; i < bytes; ++i) {
    out.push_back(static_cast<char>('a' + (i + index) % 26));
  }
  append(out, "]]></padding>\n</channelGeometry>\n");
  return 1;
}

}  // namespace

GeneratorResult generate_corpus(const GeneratorOptions& options) {
  if (options.output_path.empty()) {
    throw std::invalid_argument("generator output path is required");
  }
  if (options.scale <= 0) {
    throw std::invalid_argument("generator scale must be positive");
  }

  const std::filesystem::path output_path(options.output_path);
  if (output_path.has_parent_path()) {
    std::filesystem::create_directories(output_path.parent_path());
  }
  std::ofstream output(options.output_path, std::ios::binary | std::ios::trunc);
  if (!output) {
    throw std::runtime_error("cannot open output corpus: " +
                             options.output_path);
  }

  GeneratorResult result;
  const std::uint64_t requested_documents =
      options.minimum_documents * static_cast<std::uint64_t>(options.scale);
  const std::uint64_t requested_bytes =
      options.minimum_bytes * static_cast<std::uint64_t>(options.scale);
  const std::uint64_t requested_elements =
      options.minimum_elements * static_cast<std::uint64_t>(options.scale);
  std::uint64_t index = 0;
  std::string document;

  while (result.documents < requested_documents ||
         result.bytes < requested_bytes ||
         result.elements < requested_elements) {
    document.clear();
    std::uint64_t elements = 0;
    const bool root_only = index > 0 && index % 113 == 0;
    const bool large = index > 0 && index % 257 == 0;
    const bool duplicate_ids = index > 0 && index % 50 == 0;
    const bool fault = options.include_syntax_faults && index > 0 &&
                       index % 31 == 5;
    if (fault) {
      elements = append_fault_document(document, index, options.seed);
      ++result.inject_faults;
    } else if (root_only) {
      elements = append_root_only(document, index, options.seed);
    } else {
      elements = append_common_document(document, index, options.seed, large,
                                        duplicate_ids);
    }
    output.write(document.data(), static_cast<std::streamsize>(document.size()));
    if (!output) {
      throw std::runtime_error("failed while writing output corpus");
    }
    result.bytes += document.size();
    result.elements += elements;
    ++result.documents;
    ++index;
  }

  if (result.bytes < requested_bytes) {
    document.clear();
    const std::uint64_t padding =
        requested_bytes - result.bytes + 4096;
    result.elements += append_padding_document(document, index, padding);
    output.write(document.data(), static_cast<std::streamsize>(document.size()));
    result.bytes += document.size();
    ++result.documents;
  }
  output.close();
  if (!output) throw std::runtime_error("failed to close output corpus");

  if (!options.audit_path.empty()) {
    const std::filesystem::path audit_path(options.audit_path);
    if (audit_path.has_parent_path()) {
      std::filesystem::create_directories(audit_path.parent_path());
    }
    std::ofstream audit(options.audit_path, std::ios::binary | std::ios::trunc);
    if (!audit) {
      throw std::runtime_error("cannot open audit path: " + options.audit_path);
    }
    audit << "{\n"
          << "  \"seed\": " << options.seed << ",\n"
          << "  \"scale\": " << options.scale << ",\n"
          << "  \"bytes\": " << result.bytes << ",\n"
          << "  \"documents\": " << result.documents << ",\n"
          << "  \"elements\": " << result.elements << ",\n"
          << "  \"inject_faults\": " << result.inject_faults << "\n"
          << "}\n";
    if (!audit) throw std::runtime_error("failed to write audit manifest");
  }
  return result;
}

}  // namespace gsb
