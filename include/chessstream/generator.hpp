#pragma once

#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

#include "chessstream/model.hpp"

namespace chessstream {

struct GenConfig {
  std::uint64_t seed = 20261210ULL;
  std::uint32_t branchCount = 2700;  // 业务区间 2000–3000
  std::uint32_t minNodes = 20;      // 每分支节点区间 20–40
  std::uint32_t maxNodes = 40;
  bool header = true;
};

enum class FaultKind {
  None,
  BadEscape,
  BadUtf8,
  BadEval,
  BadFieldCount,
  BadSeq,
  BadNodeCrc,
  UnknownFrame,
  BadEndCount,
  BadEndCrc,
  BadHeader,
  ParentUnresolved
};

RejectReason expectedReasonFor(FaultKind kind);
const char* toString(FaultKind kind);

struct PlannedNode {
  std::uint32_t seq = 0;
  std::string positionId;
  std::string move;  // 真实着法文本（含真实引号），序列化时转义
  std::string eval;
  std::uint32_t crc = 0;
};

struct PlannedBranch {
  std::uint32_t ordinal = 0;
  std::string id;
  std::string parentId = "ROOT";
  std::int32_t forkSeq = 0;
  std::string branchEval;
  std::vector<PlannedNode> nodes;
  bool pending = false;
  FaultKind fault = FaultKind::None;
  std::uint32_t faultNodeIndex = 0;  // 0-based 被替换的节点
  std::size_t faultBegin = 0;        // 注入帧字节区间（生成后回填）
  std::size_t faultEnd = 0;
  std::size_t branchBegin = 0;
  std::size_t branchEnd = 0;
  RejectReason expectedReason = RejectReason::None;
};

struct Corpus {
  std::string bytes;
  std::vector<PlannedBranch> branches;
  std::size_t headerBytes = 0;
};

// 干净的满规模候选流（默认落在 24–32 MiB）。
Corpus generateScaleCorpus(const GenConfig& config = {});

// 满规模故障流：约 26 个叶子分支注入各类局部畸形，末尾追加 1 个缺 E 挂起分支。
Corpus generateFaultCorpus(const GenConfig& config = {});

// 四类边界资料。
std::string generateEmptyStream();
Corpus generateSingleBranchCorpus();
Corpus generateSamePositionIdCorpus();
std::string generateBlockMalformedStream();

// 供单元测试使用的小型确定性语料（含中文、转义引号、转义竖线与父子分叉）。
std::string generateMiniStream();

// 把 PlannedBranch 计划序列化为线上字节；会回填 faultBegin/faultEnd 与
// branchBegin/branchEnd（供验收对照字节区间）。
std::string serializePlan(std::vector<PlannedBranch>& branches,
                           std::uint64_t seed, bool header);

}  // namespace chessstream
