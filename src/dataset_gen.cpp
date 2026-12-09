#include "ocean/dataset_gen.hpp"

#include "ocean/types.hpp"

#include <algorithm>
#include <cstdio>
#include <cstring>
#include <cmath>
#include <filesystem>
#include <fstream>
#include <string>
#include <vector>

namespace ocean {
namespace {

class Rng {
 public:
  explicit Rng(uint64_t seed) : state_(seed == 0 ? 0x9e3779b97f4a7c15ULL : seed) {}

  uint64_t next() {
    uint64_t z = (state_ += 0x9e3779b97f4a7c15ULL);
    z = (z ^ (z >> 30)) * 0xbf58476d1ce4e5b9ULL;
    z = (z ^ (z >> 27)) * 0x94d049bb133111ebULL;
    return z ^ (z >> 31);
  }

  uint64_t below(uint64_t bound) { return bound == 0 ? 0 : next() % bound; }

 private:
  uint64_t state_;
};

std::string number(double value) {
  char buffer[64];
  std::snprintf(buffer, sizeof(buffer), "%.3f", value);
  return buffer;
}

std::string timestamp(uint32_t doc, uint32_t sample) {
  uint32_t second = (sample * 17 + doc * 13) % 86400;
  uint32_t hour = second / 3600;
  uint32_t minute = (second % 3600) / 60;
  uint32_t sec = second % 60;
  char buffer[64];
  std::snprintf(buffer, sizeof(buffer), "2026-12-09T%02u:%02u:%02uZ", hour, minute, sec);
  return buffer;
}

void appendSample(std::string& out, uint32_t doc, uint32_t sample, Rng& rng) {
  out.push_back('{');
  bool first = true;
  auto key = [&](std::string_view name) {
    if (!first) out.push_back(',');
    first = false;
    out += jsonQuote(name);
    out.push_back(':');
  };

  key("sample:id");
  out += jsonQuote("S-" + std::to_string(doc) + "-" + std::to_string(sample));
  key("时刻:UTC");
  out += jsonQuote(timestamp(doc, sample));
  key("depth:m");
  out += number(8.0 + sample * 0.25 + static_cast<double>(rng.below(100)) / 100.0);
  key("temperature:°C");
  out += number(22.5 - sample * 0.002 + static_cast<double>(rng.below(40)) / 100.0);
  key("salinity:PSU");
  out += number(34.7 + static_cast<double>(rng.below(80)) / 100.0);
  key("namespace:device");
  out += jsonQuote("海翼-CTD-" + std::to_string(sample % 9));

  const std::string note =
      "多字节观测备注：温盐深剖面第 " + std::to_string(sample) +
      " 层；含引号\"、反斜杠\\、制表\t与换行\n，以及中文键值校准。";
  key("多字节:观测备注");
  out += jsonQuote(note);

  key("姿态");
  out.push_back('{');
  bool attitude_first = true;
  auto attitude_key = [&](std::string_view name) {
    if (!attitude_first) out.push_back(',');
    attitude_first = false;
    out += jsonQuote(name);
    out.push_back(':');
  };
  attitude_key("俯仰:°"); out += number(-1.2 + static_cast<double>(rng.below(240)) / 100.0);
  attitude_key("横滚:°"); out += number(0.4 + static_cast<double>(rng.below(120)) / 100.0);
  attitude_key("航向:°"); out += number(static_cast<double>(rng.below(36000)) / 100.0);
  attitude_key("姿态:中文状态"); out += jsonQuote(sample % 3 == 0 ? "下潜稳定" : "巡航正常");
  out.push_back('}');

  key("传感器校准");
  out.push_back('{');
  bool sensor_first = true;
  auto sensor_key = [&](std::string_view name) {
    if (!sensor_first) out.push_back(',');
    sensor_first = false;
    out += jsonQuote(name);
    out.push_back(':');
  };
  sensor_key("ctd:型号"); out += jsonQuote("SBE-911plus-海翼定制");
  sensor_key("calibration:coefficient"); out += number(0.998 + static_cast<double>(rng.below(40)) / 10000.0);
  sensor_key("校准备注");
  out += jsonQuote("校准序列\tA\nB\r\nC\"D\"\\E");
  sensor_key("unicode:转义文本");
  out += "\"\\u6d77\\u6d0b\\u6ed1\\u7fd4\\u673a\"";
  out.push_back('}');

  key("测量序列");
  out.push_back('[');
  for (uint32_t j = 0; j < 8; ++j) {
    if (j != 0) out.push_back(',');
    if (j == 3) {
      out += jsonQuote("多字节序列点-" + std::to_string(sample) + "-" + std::to_string(j));
    } else {
      out += number(static_cast<double>(rng.below(10000)) / 100.0);
    }
  }
  out.push_back(']');

  key("剖面层级");
  out += "[[12.5,13.1],[14.2,15.0],[\"浅层\",\"深层\"]]";
  out.push_back('}');
}

std::string generateDocument(uint32_t doc_index, bool parameter_document,
                            uint64_t target_bytes, Rng& rng) {
  std::string doc;
  doc.reserve(static_cast<std::size_t>(target_bytes + 4096));
  doc += "{\n";
  bool first = true;
  auto key = [&](std::string_view name) {
    if (!first) doc += ",\n";
    first = false;
    doc += "  ";
    doc += jsonQuote(name);
    doc += ": ";
  };

  key("doc:id");
  std::string doc_number = std::to_string(doc_index);
  std::string padded_number(4 - std::min<std::size_t>(4, doc_number.size()), '0');
  doc += jsonQuote((parameter_document ? "PAR-" : "OBS-") + padded_number + doc_number);
  key("文档类型");
  doc += jsonQuote(parameter_document ? "task_parameters" : "observation");
  key("mission:name");
  doc += jsonQuote("海洋滑翔机观测平台-第42航次");
  key("航次:编号");
  doc += jsonQuote("HX-2026-1209-042");
  key("namespace:owner");
  doc += jsonQuote("NUDT-海翼归档组");
  key("生成种子");
  doc += std::to_string(rng.next() % 1000000000ULL);

  key("任务参数");
  doc += "{\n";
  bool parameter_first = true;
  auto parameter_key = [&](std::string_view name) {
    if (!parameter_first) doc += ",\n";
    parameter_first = false;
    doc += "    ";
    doc += jsonQuote(name);
    doc += ": ";
  };
  parameter_key("parameter:mode");
  doc += jsonQuote(parameter_document ? "任务参数文档" : "观测文档附带参数");
  parameter_key("glider:model"); doc += jsonQuote("海翼-7000");
  parameter_key("depth:limit_m"); doc += "7000";
  parameter_key("sample:interval_s"); doc += "30";
  parameter_key("命名空间:负责人"); doc += jsonQuote("遥测归档工程师");
  parameter_key("多字节:参数备注");
  doc += jsonQuote("下潜任务结束后汇入；可选空行与结束标记不得改变对象层深。");
  parameter_key("\\u591a\\u5b57\\u8282\\u952e\\u8f6c\\u4e49");
  doc += jsonQuote("转义键真值");
  doc += "\n  }";

  key("导航信息");
  doc += "{\n";
  doc += "    \"position\": {\n";
  doc += "      \"coordinates\": {\"纬度:°\": 31.230456, \"经度:°\": 122.120345, \"深度:m\": 682.5},\n";
  doc += "      \"定位:质量\": \"GPS-水面校准\"\n";
  doc += "    },\n";
  doc += "    \"航速:kn\": 0.82,\n";
  doc += "    \"航向:°\": 137.5\n";
  doc += "  }";

  key("观测样本");
  doc += "[\n";
  uint32_t sample_count = 0;
  while (doc.size() + 1200 < target_bytes) {
    if (sample_count != 0) doc += ",\n";
    doc += "    ";
    appendSample(doc, doc_index, sample_count, rng);
    ++sample_count;
  }
  doc += "\n  ]";

  key("归档统计");
  doc += "{\"样本数\":" + std::to_string(sample_count) +
         ",\"对象口径\":\"all_json_objects\",\"层深口径\":\"container_stack\"}";

  doc += "\n}\n";
  return doc;
}

struct TierWriteResult {
  uint64_t bytes = 0;
  uint64_t max_document_bytes = 0;
  uint32_t documents = 0;
  std::string manifest_docs;
};

TierWriteResult writeTier(const std::string& path, uint32_t document_count,
                         uint64_t target_bytes, uint64_t seed) {
  std::ofstream output(path, std::ios::binary | std::ios::trunc);
  if (!output) throw std::runtime_error("cannot create dataset: " + path);

  Rng rng(seed);
  TierWriteResult result;
  result.manifest_docs = "[";
  uint64_t global_offset = 0;

  for (uint32_t index = 0; index < document_count; ++index) {
    bool parameter_document = (index % 3 == 1);
    std::string document = generateDocument(index, parameter_document, target_bytes, rng);
    uint64_t document_start = global_offset;
    output.write(document.data(), static_cast<std::streamsize>(document.size()));
    global_offset += document.size();
    result.max_document_bytes = std::max(result.max_document_bytes,
                                          static_cast<uint64_t>(document.size()));

    std::string separator_blank = (index % 2 == 0) ? "\n" : "\n\n";
    output.write(separator_blank.data(), static_cast<std::streamsize>(separator_blank.size()));
    global_offset += separator_blank.size();

    uint64_t marker_start = global_offset;
    output.write(kDocumentEndMarker, static_cast<std::streamsize>(std::strlen(kDocumentEndMarker)));
    global_offset += std::strlen(kDocumentEndMarker);
    output.put('\n');
    global_offset += 1;

    std::string trailing_blank = (index % 3 == 0) ? "\n" : "";
    if (!trailing_blank.empty()) {
      output.write(trailing_blank.data(), static_cast<std::streamsize>(trailing_blank.size()));
      global_offset += trailing_blank.size();
    }

    if (index != 0) result.manifest_docs.push_back(',');
    result.manifest_docs += "{";
    result.manifest_docs += "\"doc_index\":" + std::to_string(index) + ",";
    result.manifest_docs += "\"kind\":" + jsonQuote(parameter_document ? "task_parameters" : "observation") + ",";
    result.manifest_docs += "\"document_start\":" + std::to_string(document_start) + ",";
    result.manifest_docs += "\"document_end\":" + std::to_string(document_start + document.size()) + ",";
    result.manifest_docs += "\"document_bytes\":" + std::to_string(document.size()) + ",";
    result.manifest_docs += "\"marker_start\":" + std::to_string(marker_start) + ",";
    result.manifest_docs += "\"marker_end\":" + std::to_string(marker_start + std::strlen(kDocumentEndMarker)) + "}";
    ++result.documents;
  }
  result.manifest_docs += "]";
  result.bytes = global_offset;
  return result;
}

void writeEdgeCases(const std::string& edge_dir, uint64_t seed) {
  std::filesystem::create_directories(edge_dir);
  Rng rng(seed + 991);

  std::string missing = generateDocument(0, false, 16 * 1024, rng);
  missing += "\n";
  missing += kDocumentEndMarker;
  missing += "\n\n";
  missing += generateDocument(1, true, 24 * 1024, rng);
  missing += "\n";
  writeFileBinary(edge_dir + "/missing_marker.stream", missing);

  std::string one = generateDocument(0, false, 20 * 1024, rng);
  writeFileBinary(edge_dir + "/one_document.stream", one);

  std::string main_stream;
  Rng edge_rng(seed + 31337);
  for (uint32_t i = 0; i < 3; ++i) {
    std::string doc = generateDocument(i, i == 1, 20 * 1024, edge_rng);
    main_stream += doc;
    main_stream += "\n\n";
    main_stream += kDocumentEndMarker;
    main_stream += "\n";
  }
  writeFileBinary(edge_dir + "/zero_source.stream", main_stream);

  const std::string needle = "多字节:观测备注";
  std::size_t needle_position = main_stream.find(needle);
  std::string truncated;
  uint64_t cut_offset = 0;
  if (needle_position != std::string::npos && needle_position + 1 < main_stream.size()) {
    cut_offset = static_cast<uint64_t>(needle_position + 1);
    truncated.assign(main_stream, 0, cut_offset);
  } else {
    cut_offset = main_stream.size() / 2;
    truncated.assign(main_stream, 0, cut_offset);
  }
  writeFileBinary(edge_dir + "/unexpected_eof.stream", truncated);

  std::size_t last_marker = main_stream.rfind(kDocumentEndMarker);
  std::string marker_cut;
  uint64_t marker_cut_offset = 0;
  if (last_marker != std::string::npos && last_marker + 5 < main_stream.size()) {
    marker_cut_offset = last_marker + 5;
    marker_cut.assign(main_stream, 0, marker_cut_offset);
  } else {
    marker_cut = main_stream;
    marker_cut_offset = main_stream.size();
  }
  writeFileBinary(edge_dir + "/marker_prefix_eof.stream", marker_cut);

  std::string manifest = "{\n";
  manifest += "\"seed\":" + std::to_string(seed) + ",\n";
  manifest += "\"unexpected_eof_cut\":" + std::to_string(cut_offset) + ",\n";
  manifest += "\"unexpected_eof_cut_is_inside_multibyte\":true,\n";
  manifest += "\"marker_prefix_cut\":" + std::to_string(marker_cut_offset) + "\n";
  manifest += "}\n";
  writeFileBinary(edge_dir + "/edge_manifest.json", manifest);
}

}  // namespace

GeneratedCampaign generateCampaign(const CampaignConfig& config) {
  std::filesystem::create_directories(config.root + "/data");
  std::filesystem::create_directories(config.root + "/reports");

  GeneratedCampaign campaign;
  campaign.baseline_path = config.root + "/data/baseline.stream";
  campaign.triple_path = config.root + "/data/triple.stream";
  campaign.manifest_path = config.root + "/data/manifest.json";
  campaign.edge_dir = config.root + "/edge";

  TierWriteResult baseline = writeTier(campaign.baseline_path,
                                      config.baseline_documents,
                                      config.document_target_bytes, config.seed);
  uint32_t triple_count = config.baseline_documents * config.documents_per_tier_multiplier;
  TierWriteResult triple = writeTier(campaign.triple_path, triple_count,
                                    config.document_target_bytes, config.seed + 7919);

  campaign.baseline_bytes = baseline.bytes;
  campaign.triple_bytes = triple.bytes;
  campaign.baseline_max_doc_bytes = baseline.max_document_bytes;
  campaign.triple_max_doc_bytes = triple.max_document_bytes;
  campaign.baseline_documents = baseline.documents;
  campaign.triple_documents = triple.documents;

  writeEdgeCases(campaign.edge_dir, config.seed);

  std::string manifest;
  manifest += "{\n";
  manifest += "\"schema\":\"ocean-glider-campaign/v1\",\n";
  manifest += "\"seed\":" + std::to_string(config.seed) + ",\n";
  manifest += "\"marker\":" + jsonQuote(kDocumentEndMarker) + ",\n";
  manifest += "\"offset_convention\":\"zero-based half-open byte ranges; key ranges include quotes\",\n";
  manifest += "\"depth_convention\":\"container stack depth; root object is depth 1 and arrays count as layers\",\n";
  manifest += "\"baseline\":{\"path\":\"data/baseline.stream\",\"bytes\":" +
              std::to_string(baseline.bytes) + ",\"documents\":" + std::to_string(baseline.documents) +
              ",\"max_document_bytes\":" + std::to_string(baseline.max_document_bytes) +
              ",\"docs\":" + baseline.manifest_docs + "},\n";
  manifest += "\"triple\":{\"path\":\"data/triple.stream\",\"bytes\":" +
              std::to_string(triple.bytes) + ",\"documents\":" + std::to_string(triple.documents) +
              ",\"max_document_bytes\":" + std::to_string(triple.max_document_bytes) +
              ",\"docs\":" + triple.manifest_docs + "}\n";
  manifest += "}\n";
  writeFileBinary(campaign.manifest_path, manifest);
  return campaign;
}

}  // namespace ocean
