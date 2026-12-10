#pragma once

#include <cstddef>
#include <string>

#include "chessstream/receiver.hpp"

namespace chessstream {

constexpr std::size_t kLedgerByteLimit = 256 * 1024;  // 账目总量上限

struct LedgerWriteResult {
  std::size_t records = 0;
  std::size_t bytes = 0;
};

// 配送账目：每分支一条，仅含推送决策所需字段（标识/最终态/祖先路径根）。
// 紧凑 JSONL；满规模语料下总量显著低于 256 KiB。
LedgerWriteResult writeDeliveryLedger(const Receiver& receiver,
                                        const std::string& path);

// 固定长度二进制账目（44 字节/分支 + 16 字节头），作为有界账目的机器口径。
LedgerWriteResult writeBinaryLedger(const Receiver& receiver,
                                      const std::string& path);

// 逐分支回查记录 JSONL：终态、原因类别、字节区间、最后已交付节点。
LedgerWriteResult writeBranchAudit(const Receiver& receiver,
                                    const std::string& path);

// 孤立帧/畸形片段事件 JSONL。
LedgerWriteResult writeIncidentLog(const Receiver& receiver,
                                    const std::string& path);

std::string renderLedgerLine(const BranchOutcome& outcome,
                             const std::string& rootId);
std::string renderOutcomeAuditJson(const BranchOutcome& outcome);
std::string renderIncidentJson(const IncidentRecord& incident);

// 解析某分支在已提交树中的祖先路径根标识；无法解析时返回空串。
std::string resolveRootId(const Receiver& receiver,
                            const BranchOutcome& outcome);

}  // namespace chessstream
