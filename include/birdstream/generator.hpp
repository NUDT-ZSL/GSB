#pragma once

#include <cstdint>
#include <string>

namespace birdstream {

struct GenConfig {
  std::size_t targetBytes = 800 * 1024;
  std::uint64_t seed = 0x20261210ULL;
  // 边界场景开关（主样本默认全开，edge 样本单独小批量构造）。
  bool includeTruncation = true;
  bool includeCancel = true;
  bool includeDuplicateId = true;
  bool includeMalformed = true;
  bool includeEmptyCall = true;
  bool includeMissingParam = true;
  bool includeOrphan = true;
};

// 生成声学识别工具调用事件流字节样本（确定性，同配置输出逐字节一致）。
std::string generateStream(const GenConfig& config);

// 小型边界样本：空调用、仅取消、开始即取消、全畸形块、重复 ID、孤立片段、
// 缺结束标记、中文/转义/跨行备注切分素材，全部集中在数十个调用内。
std::string generateEdgeStream();

// 压力样本：在正常调用之间高密度注入畸形片段、缺参数、取消、空槽与全畸形块，
// 用于验证隔离性与健壮性（不参与 1%/5% 比例口径）。
std::string generateStressStream();

}  // namespace birdstream
