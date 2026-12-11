#include "cnnet/generator.hpp"

#include <algorithm>
#include <cstdint>
#include <fstream>
#include <iomanip>
#include <random>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>

#include "cnnet/json_writer.hpp"

namespace cnnet {

namespace {

constexpr const char* kControlNs = "urn:gsb:control:network";
constexpr const char* kLegacyNs = "urn:gsb:control:network:legacy";
constexpr const char* kStationNs = "urn:gsb:control:station";
constexpr const char* kAuxNs = "urn:gsb:control:station:aux";

struct ManifestDoc {
  std::uint64_t document = 0;
  std::uint64_t offset = 0;
  std::uint64_t length = 0;
  std::string status;
  std::string shape;
};

std::string station_name(std::uint64_t index) {
  static constexpr const char* kNames[] = {
      "沪宁控制网·一号站", "长江北岸·二号站", "岭南联测·三号站",
      "河西走廊·四号站", "松花江畔·五号站", "昆仑基线·六号站",
      "东海潮位·七号站", "川西高原·八号站", "闽江口·九号站",
      "天山北麓·十号站"};
  return kNames[index % (sizeof(kNames) / sizeof(kNames[0]))];
}

std::string point_code(std::uint64_t doc, std::uint64_t point) {
  std::ostringstream out;
  out << "CP-" << std::setw(5) << std::setfill('0') << doc << '-'
      << std::setw(4) << std::setfill('0') << point;
  return out.str();
}

std::string edge_element_name(std::uint64_t doc, std::uint64_t edge) {
  static constexpr const char* kNames[] = {"edge", "measurementEdge", "连边",
                                            "测量连边"};
  return kNames[(doc + edge) % (sizeof(kNames) / sizeof(kNames[0]))];
}

std::string point_element_name(std::uint64_t doc, std::uint64_t point) {
  static constexpr const char* kNames[] = {"controlPoint", "point", "控制点"};
  return kNames[(doc + point) % (sizeof(kNames) / sizeof(kNames[0]))];
}

void append_common_metadata(std::ostringstream& out, std::uint64_t doc,
                            std::uint64_t station_index,
                            const std::string& prefix,
                            const std::string& station_prefix) {
  const std::string p = prefix.empty() ? "" : prefix + ":";
  const std::string sp =
      station_prefix.empty() ? "" : station_prefix + ":";
  out << "<" << sp << "测站 " << sp << "站号=\"" << (station_index + 1)
      << "\">";
  out << "<" << sp << "站名>" << station_name(station_index)
      << "&amp;复核点</" << sp << "站名>";
  out << "<" << p << "批次号>" << doc << "</" << p << "批次号>";
  out << "<" << sp << "备注><![CDATA[沪宁&#x5B81;原始字节不展开]]></"
      << sp << "备注>";
  out << "</" << sp << "测站>";
}

std::string normal_document(std::uint64_t doc, std::uint64_t station_index,
                            std::uint64_t shape_index, std::mt19937_64& rng,
                            std::uint64_t& element_count,
                            std::uint64_t& point_count,
                            std::uint64_t& edge_count) {
  const std::uint64_t points = 22 + (rng() % 25);
  const std::uint64_t edges = points + 5 + (rng() % 22);
  const std::string station = station_name(station_index);
  const std::uint64_t scenario = shape_index % 6;
  std::ostringstream out;

  out << "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n";
  if (scenario == 2) {
    out << "<controlNetwork xmlns=\"" << kControlNs
        << "\" xmlns:st=\"" << kStationNs << "\" 站=\"" << station
        << "\" 文档号=\"" << doc << "\">\n";
  } else if (scenario == 3) {
    out << "<controlNetwork xmlns=\"" << kControlNs
        << "\" xmlns:cn=\"" << kControlNs << "\" xmlns:st=\"" << kStationNs
        << "\" 站=\"" << station << "\" 文档号=\"" << doc << "\">\n";
  } else if (scenario == 4) {
    out << "<cn:controlNetwork xmlns:cn=\"" << kControlNs
        << "\" xmlns:x=\"" << kControlNs << "\" xmlns:st=\"" << kStationNs
        << "\" 站=\"" << station << "\" 文档号=\"" << doc << "\">\n";
  } else if (scenario == 5) {
    out << "<网:controlNetwork xmlns:网=\"" << kControlNs
        << "\" xmlns:站=\"" << kStationNs << "\" 站=\"" << station
        << "\" 文档号=\"" << doc << "\">\n";
  } else if (scenario == 1) {
    out << "<n:controlNetwork xmlns:n=\"" << kControlNs
        << "\" xmlns:s=\"" << kStationNs << "\" 站=\"" << station
        << "\" 文档号=\"" << doc << "\">\n";
  } else {
    out << "<cn:controlNetwork xmlns:cn=\"" << kControlNs
        << "\" xmlns:st=\"" << kStationNs << "\" 站=\"" << station
        << "\" 文档号=\"" << doc << "\">\n";
  }

  std::string prefix = "cn";
  std::string station_prefix = "st";
  if (scenario == 1) {
    prefix = "n";
    station_prefix = "s";
  } else if (scenario == 2) {
    prefix.clear();
  } else if (scenario == 4) {
    prefix = "x";
  } else if (scenario == 5) {
    prefix = "网";
    station_prefix = "站";
  }

  append_common_metadata(out, doc, station_index, prefix, station_prefix);
  element_count += 6;

  if (scenario == 3) {
    out << "<group xmlns=\"\"><meta 来源=\"无默认命名空间\"/></group>\n";
    element_count += 2;
  }

  for (std::uint64_t i = 0; i < points; ++i) {
    const std::string code = point_code(doc, i + 1);
    const std::string name = point_element_name(doc, i + 1);
    const std::string p = prefix.empty() ? "" : prefix + ":";
    out << '<' << p << name << " code=\"" << code << "\" 点号=\"" << code
        << "\" x=\"" << (100000 + (rng() % 900000)) << "\" y=\""
        << (200000 + (rng() % 900000)) << "\" z=\""
        << (rng() % 8000) << "\" 类型=\"导线点\" 有效=\"1\"/>\n";
    ++element_count;
    ++point_count;
  }

  for (std::uint64_t i = 0; i < edges; ++i) {
    const std::uint64_t a = 1 + (rng() % points);
    std::uint64_t b = 1 + (rng() % points);
    if (b == a) b = 1 + (b % points);
    const std::string name = edge_element_name(doc, i + 1);
    const std::string p = prefix.empty() ? "" : prefix + ":";
    out << '<' << p << name << " from=\"" << point_code(doc, a)
        << "\" to=\"" << point_code(doc, b) << "\" 起点=\""
        << point_code(doc, a) << "\" 终点=\"" << point_code(doc, b)
        << "\" observation=\"" << (rng() % 1000000)
        << "\" 观测值=\"" << (rng() % 1000000) << "\" weight=\""
        << (1 + (rng() % 20)) << "\"/>\n";
    ++element_count;
    ++edge_count;
  }

  // Same local name, deliberately different namespace.  It must not merge with
  // the control-network edge identity.
  out << "<lg:edge xmlns:lg=\"" << kLegacyNs
      << "\" from=\"LEGACY\" to=\"ARCHIVE\" observation=\"0\"/>\n";
  ++element_count;
  out << "<aux:leaf xmlns:aux=\"" << kAuxNs
      << "\" 说明=\"辅助命名空间叶节点\"/>\n";
  ++element_count;

  if (scenario == 4) {
    out << "<x:rebound xmlns:x=\"" << kLegacyNs
        << "\" 说明=\"同前缀在子作用域改名绑定\"/>\n";
    ++element_count;
  }

  if (scenario == 5) {
    out << "<站:中文叶 值=\"沪&#x5B81;&amp;控制\"/>\n";
    ++element_count;
  }

  if (scenario == 2) {
    out << "</controlNetwork>\n";
  } else if (scenario == 3) {
    out << "</controlNetwork>\n";
  } else if (scenario == 4) {
    out << "</cn:controlNetwork>\n";
  } else if (scenario == 5) {
    out << "</网:controlNetwork>\n";
  } else if (scenario == 1) {
    out << "</n:controlNetwork>\n";
  } else {
    out << "</cn:controlNetwork>\n";
  }
  return out.str();
}

std::string boundary_document(std::uint64_t doc, std::uint64_t station_index,
                              std::uint64_t kind) {
  const std::string station = station_name(station_index);
  std::ostringstream out;
  out << "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n";
  if (kind == 0) {
    out << "<cn:controlNetwork xmlns:cn=\"" << kControlNs
        << "\" xmlns:st=\"" << kStationNs << "\" 站=\"" << station
        << "\" 文档号=\"" << doc << "\">";
    out << "<st:测站 st:站名=\"零控制点站\"/><st:空清单/>";
    out << "</cn:controlNetwork>\n";
  } else if (kind == 1) {
    out << "<cn:controlNetwork xmlns:cn=\"" << kControlNs
        << "\" xmlns=\"\" 站=\"" << station << "\" 文档号=\"" << doc
        << "\"/>\n";
  } else {
    out << "<cn:controlNetwork xmlns:cn=\"" << kControlNs
        << "\" xmlns=\"\" 站=\"" << station << "\" 文档号=\"" << doc
        << "\">\n";
    for (int i = 0; i < 4; ++i) {
      out << "<cn:controlPoint code=\"" << point_code(doc, i + 1)
          << "\" 点号=\"" << point_code(doc, i + 1) << "\"/>\n";
    }
    out << "</cn:controlNetwork>\n";
  }
  return out.str();
}

std::string faulty_document(std::uint64_t doc, std::uint64_t station_index,
                            std::uint64_t fault) {
  const std::string station = station_name(station_index);
  std::ostringstream out;
  out << "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n";
  out << "<cn:controlNetwork xmlns:cn=\"" << kControlNs
      << "\" xmlns:st=\"" << kStationNs << "\" 站=\"" << station
      << "\" 文档号=\"" << doc << "\">\n";
  out << "<cn:controlPoint code=\"" << point_code(doc, 1)
      << "\" 点号=\"" << point_code(doc, 1) << "\"/>\n";
  switch (fault % 5) {
    case 0:
      out << "<cn:controlPoint code=\"UNTERMINATED-QUOTE 点号=\""
          << point_code(doc, 2) << "\"/>\n";
      break;
    case 1:
      out << "<cn:controlPoint code=\"" << point_code(doc, 2)
          << "\"/></cn:wrongClose>\n";
      break;
    case 2:
      out << "<cn:edge from=\"&missingEntity;\" to=\"" << point_code(doc, 1)
          << "\" observation=\"1\"/>\n";
      break;
    case 3:
      out << "<cn:edge from=\"" << point_code(doc, 1)
          << "\" to=\"CP-UNFINISHED\" observation=\"1\">\n";
      break;
    default:
      out << "<cn:edge from=@ to=\"" << point_code(doc, 1)
          << "\" observation=\"1\"/>\n";
      break;
  }
  return out.str();
}

}  // namespace

GeneratorResult generate_corpus(const GeneratorOptions& options) {
  if (options.output_path.empty()) {
    throw std::runtime_error("generator output path is empty");
  }
  const int scale = std::max(1, options.scale);
  const std::uint64_t minimum_documents =
      std::max<std::uint64_t>(options.minimum_documents,
                              static_cast<std::uint64_t>(900) *
                                  static_cast<std::uint64_t>(scale));
  const std::uint64_t minimum_bytes =
      std::max<std::uint64_t>(options.minimum_bytes,
                              static_cast<std::uint64_t>(17) * 1024ULL *
                                  1024ULL * static_cast<std::uint64_t>(scale));

  std::ofstream output(options.output_path, std::ios::binary);
  if (!output) {
    throw std::runtime_error("cannot create corpus: " + options.output_path);
  }

  std::mt19937_64 rng(options.seed);
  GeneratorResult result;
  std::vector<ManifestDoc> manifest;
  manifest.reserve(static_cast<std::size_t>(minimum_documents));
  std::uint64_t document = 0;

  while (document < minimum_documents || result.bytes < minimum_bytes ||
         result.elements < options.minimum_elements) {
    ++document;
    std::uint64_t local_elements = 0;
    std::uint64_t local_points = 0;
    std::uint64_t local_edges = 0;
    std::string doc;
    std::string status = "accepted";
    std::string shape = "normal";

    if (options.include_faults && document > 20 && document % 97 == 0) {
      doc = faulty_document(document, document / 3, document / 97);
      status = "rejected";
      shape = "malformed";
      ++result.faults;
    } else if (document > 20 && document % 61 == 0) {
      doc = boundary_document(document, document / 5, 0);
      shape = "zero_point";
      local_elements = 3;
    } else if (document > 20 && document % 67 == 0) {
      doc = boundary_document(document, document / 7, 1);
      shape = "single_marker";
      local_elements = 1;
    } else if (document > 20 && document % 71 == 0) {
      doc = boundary_document(document, document / 11, 2);
      shape = "leaf_only";
      local_elements = 5;
      local_points = 4;
    } else {
      doc = normal_document(document, document / 2, document / 7, rng,
                            local_elements, local_points, local_edges);
    }

    ManifestDoc item;
    item.document = document;
    item.offset = result.bytes;
    item.length = doc.size();
    item.status = status;
    item.shape = shape;
    manifest.push_back(std::move(item));

    output.write(doc.data(), static_cast<std::streamsize>(doc.size()));
    output.put('\n');
    if (!output) {
      throw std::runtime_error("failed while writing corpus");
    }
    result.bytes += doc.size() + 1;
    ++result.documents;
    result.elements += local_elements;
    result.points += local_points;
    result.edges += local_edges;
  }
  output.close();

  if (!options.manifest_path.empty()) {
    std::ofstream manifest_out(options.manifest_path, std::ios::binary);
    if (!manifest_out) {
      throw std::runtime_error("cannot create manifest: " +
                               options.manifest_path);
    }
    manifest_out << "{\"schema\":\"controlnet-corpus-v1\",\"seed\":"
                 << options.seed << ",\"scale\":" << options.scale
                 << ",\"bytes\":" << result.bytes
                 << ",\"documents\":" << result.documents
                 << ",\"elements\":" << result.elements
                 << ",\"points\":" << result.points
                 << ",\"edges\":" << result.edges
                 << ",\"faults\":" << result.faults << ",\"manifest\":[";
    for (std::size_t i = 0; i < manifest.size(); ++i) {
      if (i != 0) manifest_out << ',';
      const auto& item = manifest[i];
      manifest_out << "{\"document\":" << item.document
                   << ",\"offset\":" << item.offset
                   << ",\"length\":" << item.length << ",\"status\":"
                   << json_quote(item.status) << ",\"shape\":"
                   << json_quote(item.shape) << '}';
    }
    manifest_out << "]}\n";
  }
  return result;
}

}  // namespace cnnet
