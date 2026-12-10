#include "segmentledger/declaration.hpp"

#include "segmentledger/json.hpp"

#include <algorithm>
#include <set>

namespace segmentledger {

Declaration LoadDeclaration(const std::string& path) {
  json::Value root = json::Parse(ReadFileToString(path));
  Declaration declaration;
  declaration.source_path = path;
  declaration.schema = root.Find("schema") ? root.At("schema").AsString(declaration.schema)
                                          : declaration.schema;
  declaration.batch_set_id = root.Find("batch_set_id") ? root.At("batch_set_id").AsString() : "";
  declaration.record_format = root.Find("record_format")
                                  ? root.At("record_format").AsString(declaration.record_format)
                                  : declaration.record_format;
  declaration.record_size = static_cast<uint32_t>(
      root.Find("record_size") ? root.At("record_size").AsInt(kRecordSize) : kRecordSize);
  declaration.load_scale =
      root.Find("load_scale") ? root.At("load_scale").AsInt(kLoadScale) : kLoadScale;
  declaration.sort_rule =
      root.Find("sort_rule") ? root.At("sort_rule").AsString(declaration.sort_rule)
                             : declaration.sort_rule;

  if (declaration.record_size != kRecordSize) {
    throw SegmentLedgerError("UNSUPPORTED_RECORD_SIZE",
                              "SLR1 supports fixed record size 32, got " +
                                  std::to_string(declaration.record_size));
  }
  if (declaration.load_scale != kLoadScale) {
    throw SegmentLedgerError("UNSUPPORTED_LOAD_SCALE",
                             "SLR1 accumulation uses load_scale=1000, got " +
                                 std::to_string(declaration.load_scale));
  }
  if (declaration.sort_rule != "declaration" && declaration.sort_rule != "code_asc") {
    throw SegmentLedgerError("UNKNOWN_SORT_RULE",
                             "sort_rule must be declaration or code_asc, got " +
                                 declaration.sort_rule);
  }
  if (!root.Find("segments") || root.At("segments").type != json::Value::Type::Array) {
    throw SegmentLedgerError("DECLARATION_INVALID", "segments array is required");
  }

  std::set<uint32_t> seen_codes;
  size_t index = 0;
  for (const json::Value& item : root.At("segments").AsArray()) {
    if (item.type != json::Value::Type::Object) {
      throw SegmentLedgerError("DECLARATION_INVALID", "each segment must be an object");
    }
    uint32_t code = static_cast<uint32_t>(item.At("code").AsInt());
    if (!seen_codes.insert(code).second) {
      throw SegmentLedgerError("DUPLICATE_DECLARATION_CODE",
                               "duplicate segment code in declaration: " + std::to_string(code));
    }
    SegmentDeclaration segment;
    segment.code = code;
    segment.declaration_index = index++;
    segment.name = item.Find("name") ? item.At("name").AsString("SEG-" + std::to_string(code))
                                     : "SEG-" + std::to_string(code);
    segment.kind = item.Find("kind") ? item.At("kind").AsString("normal") : "normal";
    declaration.segments.push_back(std::move(segment));
  }

  if (declaration.segments.empty()) {
    throw SegmentLedgerError("DECLARATION_EMPTY", "segment declaration must contain at least one segment");
  }
  return declaration;
}

Manifest LoadManifest(const std::string& path) {
  json::Value root = json::Parse(ReadFileToString(path));
  Manifest manifest;
  manifest.source_path = path;
  manifest.schema = root.Find("schema") ? root.At("schema").AsString(manifest.schema) : "";
  manifest.batch_set_id = root.Find("batch_set_id") ? root.At("batch_set_id").AsString() : "";
  manifest.declaration_path =
      root.Find("declaration") ? root.At("declaration").AsString() : "";
  if (!manifest.declaration_path.empty()) {
    manifest.declaration_path = ResolveRelativePath(path, manifest.declaration_path);
  }
  if (!root.Find("batches") || root.At("batches").type != json::Value::Type::Array) {
    throw SegmentLedgerError("MANIFEST_INVALID", "batches array is required");
  }
  for (const json::Value& item : root.At("batches").AsArray()) {
    BatchInput batch;
    batch.id = item.At("id").AsString();
    std::string raw_path = item.At("path").AsString();
    batch.path = ResolveRelativePath(path, raw_path);
    batch.expected_records = static_cast<uint64_t>(
        item.Find("records") ? item.At("records").AsInt(0) : 0);
    manifest.batches.push_back(std::move(batch));
  }
  if (manifest.batches.empty()) {
    throw SegmentLedgerError("MANIFEST_EMPTY", "manifest contains no batches");
  }
  return manifest;
}

std::vector<size_t> OrderedSegmentIndices(const Declaration& declaration) {
  std::vector<size_t> order(declaration.segments.size());
  for (size_t i = 0; i < order.size(); ++i) order[i] = i;
  if (declaration.sort_rule == "code_asc") {
    std::sort(order.begin(), order.end(), [&](size_t left, size_t right) {
      return declaration.segments[left].code < declaration.segments[right].code;
    });
  }
  return order;
}

}  // namespace segmentledger
