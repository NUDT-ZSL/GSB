#pragma once

#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

namespace chessstream {

// Wire protocol version implemented by this kernel.
inline constexpr int kProtocolVersion = 1;

// Final delivery state of one branch, uniquely determined at terminal time and
// never regressed afterwards (append-only account).
enum class BranchState : std::uint8_t {
  Complete = 0,  // 收到合法 E 结束标记且全部校验通过：完整可推送
  Rejected = 1, // 片段/结构/引用/完整性畸形：已拒收，不可推送
  Pending = 2    // 流结束仍缺 E 结束标记：挂起，唯一终态，不可推送
};

// Stable rejection reason codes. Each code maps to a human-readable category
// used by the audit trail and the delivery ledger.
enum class RejectReason : std::uint8_t {
  None = 0,
  EmptyBranch = 1,          // BR 后没有任何节点即 E
  BadBranchHeader = 2,      // BR 字段数/标识/评估值非法
  ParentUnresolved = 3,     // 父分支引用在已提交树中不存在
  BadForkAnchor = 4,        // fork 序号超出父分支节点范围
  DuplicateBranch = 5,      // 分支标识与已完整提交分支重复
  BadFieldCount = 6,        // 物理字段数错误（含未转义分隔符）
  BadEscape = 7,            // 转义序列非法（含字符中部被切后拼装仍非法）
  InvalidUtf8 = 8,          // 反转义后不是严格 UTF-8
  BadEval = 9,              // 评估值不符合文法
  BadNodeSequence = 10,     // 节点序号不连续/重复/回退
  UnknownFrame = 11,        // 分支内出现无法识别的帧
  EndCountMismatch = 12,     // E 声明节点数与实际不符
  EndChecksumMismatch = 13,  // E 分支校验和不符
  NodeChecksumMismatch = 14, // 节点校验和不符
  OrphanEnd = 15,           // E 找不到对应活跃分支
  OrphanFrame = 16,         // 无法归属任何分支的帧/片段
  TruncatedMissingEnd = 17, // 流结束仍缺少 E
  BadPositionId = 18        // 局面标识字符集非法
};

const char* toString(BranchState state);
const char* toString(RejectReason reason);

// Coarse cause category required by the回查记录.
const char* reasonCategory(RejectReason reason);

// One parsed position node (局面节点) inside a branch. All offsets are absolute
// byte positions in the canonical concatenated stream and are invariant across
// chunking shapes.
struct NodeData {
  std::uint32_t seq = 0;        // 1-based sequence within its branch
  std::string positionId;       // 局面标识（允许全部同值，树不以此去重）
  std::string move;             // 反转义后的中文着法名（含引号等真实字符）
  std::string eval;             // 评估值原文
  std::uint32_t crc = 0;       // 节点校验和（解析值）
  std::size_t lineBegin = 0;    // 该物理行在流中的 [begin,end)
  std::size_t lineEnd = 0;
};

// Terminal outcome for one branch-start attempt (one ledger row).
struct BranchOutcome {
  std::uint32_t ordinal = 0;          // 第几个 BR 尝试（0 起，流内顺序）
  std::string id;                     // 分支标识（非法时保留原始字段）
  std::string parentId;               // 父分支引用原文（ROOT 表示根）
  std::int32_t forkSeq = 0;           // 在父分支中的分叉节点序号（0=分支起点）
  std::string branchEval;             // 分支级评估值

  BranchState state = BranchState::Pending;
  RejectReason reason = RejectReason::None;
  std::string detail;                 // 可读诊断

  std::uint32_t nodeCount = 0;        // 已成功解析的节点数
  std::uint32_t expectedNodeCount = 0;// E 声明的节点数
  std::uint32_t crcExpected = 0;
  std::uint32_t crcActual = 0;

  std::size_t beginOffset = 0;        // BR 行起点
  std::size_t endOffset = 0;         // 分支帧收束位置（E 行末或 EOF）
  std::size_t confirmOffset = 0;      // 首次可查询/终态确定的相对字节位置

  // 被拒/挂起前最后一个已交付节点；无任何合法节点时 hasLast=false。
  bool hasLastDelivered = false;
  NodeData lastDelivered;

  // 畸形片段字节区间（拒绝原因直接指向的帧）；整分支区间由
  // [beginOffset,endOffset) 给出。
  std::size_t faultBegin = 0;
  std::size_t faultEnd = 0;
  bool hasFaultRange = false;

  // 该分支解析出的全部合法节点（完整分支即树节点；拒收分支用于回查）。
  std::vector<NodeData> nodes;
};

// A single auditable incident (rejected fragment or orphan frame).
struct IncidentRecord {
  std::uint64_t serial = 0;
  std::uint32_t branchOrdinal = UINT32_MAX; // UINT32_MAX => 不属于任何分支
  std::string branchId;
  RejectReason reason = RejectReason::OrphanFrame;
  std::string category;
  std::string detail;
  std::size_t begin = 0;
  std::size_t end = 0;
  std::string rawPreview; // 截断的原始行，便于定位
  bool hasLastDelivered = false;
  NodeData lastDelivered;
};

struct ReceiverStats {
  std::uint64_t totalBytes = 0;
  std::uint64_t physicalLines = 0;
  std::uint64_t branchStarts = 0;
  std::uint64_t completeBranches = 0;
  std::uint64_t rejectedBranches = 0;
  std::uint64_t pendingBranches = 0;
  std::uint64_t totalNodes = 0;       // 成功解析的节点行
  std::uint64_t orphanFrames = 0;
  std::uint64_t malformedLines = 0;
};

}  // namespace chessstream
