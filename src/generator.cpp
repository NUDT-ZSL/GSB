#include "chessstream/generator.hpp"

#include <array>
#include <cstdio>
#include <sstream>

#include "chessstream/protocol.hpp"

namespace chessstream {

namespace {

struct Rng {
  std::uint64_t state;
  explicit Rng(std::uint64_t seed) : state(seed != 0 ? seed : 1ULL) {}
  std::uint64_t next() {
    state ^= state << 13;
    state ^= state >> 7;
    state ^= state << 17;
    return state;
  }
  std::size_t pick(std::size_t count) {
    return static_cast<std::size_t>(next() % count);
  }
  std::uint32_t between(std::uint32_t low, std::uint32_t high) {
    return low + static_cast<std::uint32_t>(next() % (high - low + 1));
  }
};

std::string hex8(std::uint32_t value) {
  char buffer[9];
  std::snprintf(buffer, sizeof(buffer), "%08x", value);
  return buffer;
}

// 线上转义：真实文本中的引号/反斜杠等按协议转义。
std::string wireEscape(const std::string& text) {
  std::string out;
  out.reserve(text.size() + 8);
  for (char c : text) {
    switch (c) {
      case '"': out += "\\\""; break;
      case '\\': out += "\\\\"; break;
      case '\n': out += "\\n"; break;
      case '\t': out += "\\t"; break;
      case '|': out += "\\|"; break;
      default: out.push_back(c);
    }
  }
  return out;
}

const std::array<const char*, 30> kMoveNames = {
    "炮二平五", "马八进七", "车一进一", "兵七进一", "相三进五",
    "仕四进五", "帅五进一", "炮八平六", "马二进三", "车九平八",
    "兵三进一", "卒7进1", "马8进7", "车1平2", "炮2平5",
    "士6进5", "象7进5", "车九进二", "炮五进四", "马七进六",
    "车二进六", "炮八进四", "兵五进一", "马三进四", "车一平四",
    "炮五平二", "相七进九", "仕六进五", "帅五平四", "卒3进1"};

// 含中文与转义引号语义的长篇评注（PlannedNode.move 保存真实引号）。
const std::array<const char*, 18> kClauses = {
    "红方先发制人布下\"当头炮\"，棋谱评注称之为\"中炮开局\"，意在控制中路要津",
    "黑方应以\"屏风马\"阵势，双马互保扎根，暗含\"反宫马\"的反弹变化",
    "此着是\"弃马陷车\"的关键手，工程师复盘时标注为\"妙手\"，胜负由此逆转",
    "局面进入\"马炮争雄\"阶段，双方在河沿反复争夺，注释提醒\"勿贪小利\"",
    "红方兑车简化局面，评注写着\"兑子取势\"，残棋阶段强调兵卒速度",
    "黑方一记\"担子炮\"守住底线，棋评称其\"守中带攻\"，留有余味",
    "此处出现\"双线牵制\"，着法名称后附评：\"牵住车炮，等待时机\"",
    "红方挺兵活马，对应\"仙人指路\"开局体系，后续可转\"兵底炮\"",
    "黑方冲卒过河形成\"光棍卒\"，注释强调\"卒子过河顶大车\"",
    "这步\"飞相局\"稳健厚实，棋谱批注\"以柔克刚\"，考验残局功力",
    "红方出横车占肋，配合\"肋道炮\"形成夹击，评注用了\"疾风骤雨\"",
    "黑方补士固防，属于\"顺炮\"体系中的常规应手，注解标注\"稳正\"",
    "双方展开\"连环马\"防御，评注提醒注意背面\\路径标记，防止误判",
    "此手\"炮打边卒\"谋取实利，棋评称之为\"炮打双灯\"的雏形",
    "红方弃兵封锁将门，制造\"铁门栓\"杀势，注释连写两个\"紧\"字",
    "黑方回马窝心化解\"空头炮\"威胁，评注称\"退马解围\"，颇具巧思",
    "残局\"马兵胜单士\"的标准形状，注释给出\"先控将、再运马\"的次序",
    "红方动帅借力，属于\"将帅助战\"的精细手法，棋评标注\"毫厘之间\""};

// 更长的局面分析句，保证满规模语料落在 24–32 MiB，且含大量中文与转义引号。
const std::array<const char*, 12> kAnalysis = {
    "综合子力位置、子力活跃度与先手效率评估，当前局面双方得分接近，"
    "但红方在肋道与兵线同时保有压力，后续应优先考虑交换关键大子以简化残棋",
    "黑方防线虽显被动，却凭借士象完整与车炮呼应保留反弹，"
    "评注建议\"先固后反\"，避免在对方节奏中勉强求变",
    "此变化在专业对局中出现过多次，主流结论认为先手方略优，"
    "关键在于第三回合前后对中路制高点的争夺是否成功",
    "从引擎评估曲线看，这一步之后评估值小幅向红方倾斜，"
    "但黑方若能及时挺起边卒，仍可把局面拖入均势残棋",
    "注释特别提示\"勿以子力多寡论胜负\"：本例中某方虽少一兵，"
    "却因结构优势与牵制关系掌握绝对先手",
    "拆解此后十二回合可见，所有分支都围绕将门控制展开，"
    "接入侧必须保留完整着法序列与父分支引用，才能还原祖先路径",
    "评注把这一着归入\"次序敏感型\"手法：先动车与先动兵的差异，"
    "会在三手之后演变为完全不同的分支形态",
    "黑方此时面临\"保马还是保卒\"的两难，两种选择对应不同评估，"
    "上游推理因此产出多个候选分支供展示端并列呈现",
    "红方的战术组合包含弃子、顿挫与连续叫将，"
    "棋谱用\"一气呵成\"形容，引号中的术语在字节流里以转义形式保存",
    "残局阶段的每一步都可能改变胜负归属，"
    "工程师要求节点级到达时点与字节偏移可核对，正是为了此类分支追踪",
    "该分支与主线在第二十个节点附近分叉，分叉锚点之前的公共路径"
    "必须在树中唯一确定，避免分块接收时错挂到相邻父分支",
    "评估值从早期的均势逐步走向胜负分明，"
    "数据中同时记录 mate 分值与普通 centipawn 分值两种形态"};

const std::array<const char*, 14> kEvals = {
    "+0.32", "-0.18", "+0.05", "+1.27", "-0.84", "0.00", "+2.10",
    "-1.45", "+0.61", "-0.07", "M7", "-M3", "M11", "-M5"};

std::string makeMoveText(Rng& rng) {
  std::string move = kMoveNames[rng.pick(kMoveNames.size())];
  move += "（";
  move += kClauses[rng.pick(kClauses.size())];
  if (rng.next() % 100 < 55) {
    move += "；";
    move += kClauses[rng.pick(kClauses.size())];
  }
  move += "；";
  move += kAnalysis[rng.pick(kAnalysis.size())];
  move += "）";
  return move;
}

std::string makePositionId(Rng& rng, std::uint32_t ordinal,
                            std::uint32_t seq) {
  char buffer[48];
  std::snprintf(buffer, sizeof(buffer), "P%06u-N%02u-%08x", ordinal, seq,
                static_cast<unsigned>(rng.next() & 0xFFFFFFFFULL));
  return buffer;
}

std::string makeEval(Rng& rng) {
  return kEvals[rng.pick(kEvals.size())];
}

// 构建无故障计划；faultTargets 非空时为指定 ordinal 注入故障。
std::vector<PlannedBranch> buildPlan(const GenConfig& config,
                                       const std::vector<FaultKind>& faults,
                                       bool appendPending) {
  Rng rng(config.seed);
  std::vector<PlannedBranch> plan;
  plan.reserve(config.branchCount + (appendPending ? 1 : 0));

  std::vector<std::uint32_t> depth(config.branchCount, 0);
  std::vector<std::uint32_t> nodeCounts(config.branchCount, 0);

  for (std::uint32_t i = 0; i < config.branchCount; ++i) {
    PlannedBranch branch;
    branch.ordinal = i;
    char idBuffer[16];
    std::snprintf(idBuffer, sizeof(idBuffer), "b%06u", i);
    branch.id = idBuffer;
    branch.branchEval = makeEval(rng);
    std::uint32_t count = rng.between(config.minNodes, config.maxNodes);
    nodeCounts[i] = count;

    if (i == 0) {
      branch.parentId = "ROOT";
      branch.forkSeq = 0;
      depth[i] = 0;
    } else {
      // 从深度 < 6 的更早分支中选父，形成有层次的变体树。
      std::vector<std::uint32_t> eligible;
      for (std::uint32_t p = 0; p < i; ++p) {
        if (depth[p] < 6) eligible.push_back(p);
      }
      std::uint32_t parent = eligible.empty() ? 0
                                            : eligible[rng.pick(eligible.size())];
      char parentBuffer[16];
      std::snprintf(parentBuffer, sizeof(parentBuffer), "b%06u", parent);
      branch.parentId = parentBuffer;
      branch.forkSeq = static_cast<std::int32_t>(
          rng.between(1, nodeCounts[parent]));
      depth[i] = depth[parent] + 1;
    }

    branch.nodes.reserve(count);
    for (std::uint32_t seq = 1; seq <= count; ++seq) {
      PlannedNode node;
      node.seq = seq;
      node.positionId = makePositionId(rng, i, seq);
      node.move = makeMoveText(rng);
      node.eval = makeEval(rng);
      node.crc = crc32(canonicalNodeText(seq, node.positionId, node.move,
                                           node.eval));
      branch.nodes.push_back(std::move(node));
    }
    plan.push_back(std::move(branch));
  }

  if (!faults.empty()) {
    // 选择叶子分支（没有任何子分支引用）作为故障载体，保证相邻干净分支的
    // 祖先链不引用被拒父分支。
    std::vector<bool> hasChild(config.branchCount, false);
    for (std::uint32_t i = 1; i < config.branchCount; ++i) {
      const std::string& parent = plan[i].parentId;
      if (parent.size() == 7 && parent[0] == 'b') {
        std::uint32_t p = static_cast<std::uint32_t>(
            std::stoul(parent.substr(1)));
        if (p < config.branchCount) hasChild[p] = true;
      }
    }
    std::vector<std::uint32_t> leaves;
    for (std::uint32_t i = 1; i < config.branchCount; ++i) {
      if (!hasChild[i]) leaves.push_back(i);
    }
    Rng faultRng(config.seed ^ 0xF1A7);
    std::vector<bool> used(plan.size(), false);
    std::size_t leafCursor = 0;
    for (std::size_t k = 0; k < faults.size() && leafCursor < leaves.size(); ++k) {
      while (leafCursor < leaves.size() && used[leaves[leafCursor]]) ++leafCursor;
      if (leafCursor >= leaves.size()) break;
      std::uint32_t ordinal = leaves[leafCursor++];
      used[ordinal] = true;
      PlannedBranch& target = plan[ordinal];
      target.fault = faults[k];
      target.expectedReason = expectedReasonFor(faults[k]);
      if (faults[k] == FaultKind::BadHeader) {
        target.id = "b!bad id";
        target.parentId = "ROOT";
        target.forkSeq = 0;
      } else if (faults[k] == FaultKind::ParentUnresolved) {
        target.parentId = "b999999";
        target.forkSeq = 1;
      } else if (faults[k] != FaultKind::BadEndCount &&
                 faults[k] != FaultKind::BadEndCrc) {
        if (target.nodes.size() >= 3) {
          target.faultNodeIndex = faultRng.between(
              1, static_cast<std::uint32_t>(target.nodes.size() - 2));
        }
      }
    }
  }

  if (appendPending) {
    PlannedBranch pending;
    pending.ordinal = config.branchCount;
    char idBuffer[16];
    std::snprintf(idBuffer, sizeof(idBuffer), "b%06u", config.branchCount);
    pending.id = idBuffer;
    pending.parentId = "ROOT";
    pending.forkSeq = 0;
    pending.branchEval = "+0.44";
    pending.pending = true;
    std::uint32_t count = 24;
    Rng pendingRng(config.seed ^ 0x50454E44ULL);
    for (std::uint32_t seq = 1; seq <= count; ++seq) {
      PlannedNode node;
      node.seq = seq;
      node.positionId = makePositionId(pendingRng, pending.ordinal, seq);
      node.move = makeMoveText(pendingRng);
      node.eval = makeEval(pendingRng);
      node.crc = crc32(canonicalNodeText(seq, node.positionId, node.move,
                                           node.eval));
      pending.nodes.push_back(std::move(node));
    }
    plan.push_back(std::move(pending));
  }

  return plan;
}

void appendLine(std::string& out, const std::string& line,
                std::size_t& begin, std::size_t& end) {
  begin = out.size();
  out += line;
  out.push_back('\n');
  end = out.size();
}

std::string renderNodeLine(const PlannedNode& node,
                            const std::string& moveOverride,
                            const std::string& evalOverride,
                            const std::string& crcOverride,
                            std::uint32_t seqOverride) {
  std::ostringstream line;
  line << "N|" << (seqOverride == 0 ? node.seq : seqOverride) << '|'
       << node.positionId << '|' << wireEscape(moveOverride) << '|'
       << evalOverride << '|'
       << (crcOverride.empty() ? hex8(node.crc) : crcOverride);
  return line.str();
}

}  // namespace

RejectReason expectedReasonFor(FaultKind kind) {
  switch (kind) {
    case FaultKind::None: return RejectReason::None;
    case FaultKind::BadEscape: return RejectReason::BadEscape;
    case FaultKind::BadUtf8: return RejectReason::InvalidUtf8;
    case FaultKind::BadEval: return RejectReason::BadEval;
    case FaultKind::BadFieldCount: return RejectReason::BadFieldCount;
    case FaultKind::BadSeq: return RejectReason::BadNodeSequence;
    case FaultKind::BadNodeCrc: return RejectReason::NodeChecksumMismatch;
    case FaultKind::UnknownFrame: return RejectReason::UnknownFrame;
    case FaultKind::BadEndCount: return RejectReason::EndCountMismatch;
    case FaultKind::BadEndCrc: return RejectReason::EndChecksumMismatch;
    case FaultKind::BadHeader: return RejectReason::BadBranchHeader;
    case FaultKind::ParentUnresolved: return RejectReason::ParentUnresolved;
  }
  return RejectReason::None;
}

const char* toString(FaultKind kind) {
  switch (kind) {
    case FaultKind::None: return "none";
    case FaultKind::BadEscape: return "bad_escape";
    case FaultKind::BadUtf8: return "bad_utf8";
    case FaultKind::BadEval: return "bad_eval";
    case FaultKind::BadFieldCount: return "bad_field_count";
    case FaultKind::BadSeq: return "bad_seq";
    case FaultKind::BadNodeCrc: return "bad_node_crc";
    case FaultKind::UnknownFrame: return "unknown_frame";
    case FaultKind::BadEndCount: return "bad_end_count";
    case FaultKind::BadEndCrc: return "bad_end_crc";
    case FaultKind::BadHeader: return "bad_header";
    case FaultKind::ParentUnresolved: return "parent_unresolved";
  }
  return "unknown";
}

std::string serializePlan(std::vector<PlannedBranch>& branches,
                           std::uint64_t seed, bool header) {
  std::string out;
  out.reserve(32u * 1024 * 1024);
  if (header) {
    std::string headerLine =
        "GSBSTREAM|" + std::to_string(kProtocolVersion) + "|" +
        std::to_string(seed);
    std::size_t b = 0, e = 0;
    appendLine(out, headerLine, b, e);
  }

  for (PlannedBranch& branch : branches) {
    branch.branchBegin = out.size();
    std::size_t brBegin = 0, brEnd = 0;
    appendLine(out, "BR|" + branch.id + "|" + branch.parentId + "|" +
                         std::to_string(branch.forkSeq) + "|" +
                         branch.branchEval,
               brBegin, brEnd);
    if (branch.fault == FaultKind::BadHeader ||
        branch.fault == FaultKind::ParentUnresolved) {
      // 头部/引用类畸形的故障片段就是 BR 行本身。
      branch.faultBegin = brBegin;
      branch.faultEnd = brEnd;
    }

    const FaultKind fault = branch.fault;
    const bool nodeLevelFault =
        fault == FaultKind::BadEscape || fault == FaultKind::BadUtf8 ||
        fault == FaultKind::BadEval || fault == FaultKind::BadFieldCount ||
        fault == FaultKind::BadSeq || fault == FaultKind::BadNodeCrc ||
        fault == FaultKind::UnknownFrame;

    std::string canonicalBranch;
    for (std::size_t i = 0; i < branch.nodes.size(); ++i) {
      const PlannedNode& node = branch.nodes[i];
      const bool injectHere =
          nodeLevelFault && static_cast<std::uint32_t>(i) ==
                                branch.faultNodeIndex;

      if (injectHere && fault == FaultKind::UnknownFrame) {
        std::size_t fb = 0, fe = 0;
        appendLine(out, "ZZZ|unrecognized|frame|" + std::to_string(i), fb, fe);
        branch.faultBegin = fb;
        branch.faultEnd = fe;
        continue;
      }

      std::string moveOverride = node.move;
      std::string evalOverride = node.eval;
      std::string crcOverride;
      std::uint32_t seqOverride = 0;
      FaultKind mutation = FaultKind::None;

      if (injectHere) mutation = fault;
      if (mutation == FaultKind::BadEval) evalOverride = "+x9";
      if (mutation == FaultKind::BadSeq) seqOverride = node.seq + 100;
      if (mutation == FaultKind::BadNodeCrc) crcOverride = "00000000";

      std::string line = renderNodeLine(node, moveOverride, evalOverride,
                                        crcOverride, seqOverride);

      // 定位五个字段分隔符 p0..p4；move 字段位于 p2 与 p3 之间。
      std::size_t pipes[5];
      std::size_t searchFrom = 0;
      for (int p = 0; p < 5; ++p) {
        pipes[p] = line.find('|', searchFrom);
        searchFrom = pipes[p] + 1;
      }
      if (mutation == FaultKind::BadEscape) {
        line.insert(pipes[2] + 1, "\\q");  // move 字段开头插入非法转义
      } else if (mutation == FaultKind::BadUtf8) {
        line.insert(pipes[2] + 1, 1, '\xff');  // move 字段内插入非法 UTF-8
      } else if (mutation == FaultKind::BadFieldCount) {
        line.insert(pipes[2] + 1, "EXTRA|");  // 制造一个未转义分隔符
      }

      std::size_t lb = 0, le = 0;
      appendLine(out, line, lb, le);
      if (injectHere) {
        branch.faultBegin = lb;
        branch.faultEnd = le;
      }

      // 分支 E 校验和按计划中的规范节点累积（故障行不影响干净分支口径）。
      if (!canonicalBranch.empty()) canonicalBranch.push_back('\n');
      canonicalBranch += canonicalNodeText(node.seq, node.positionId,
                                            node.move, node.eval);
    }

    if (branch.pending) {
      branch.branchEnd = out.size();
      continue;  // 故意不写 E
    }

    std::string endLine;
    if (fault == FaultKind::BadEndCount) {
      endLine = "E|" + branch.id + "|" +
                std::to_string(branch.nodes.size() + 1) + "|" +
                hex8(crc32(canonicalBranch));
      std::size_t fb = 0, fe = 0;
      appendLine(out, endLine, fb, fe);
      branch.faultBegin = fb;
      branch.faultEnd = fe;
    } else if (fault == FaultKind::BadEndCrc) {
      endLine = "E|" + branch.id + "|" +
                std::to_string(branch.nodes.size()) + "|deadbeef";
      std::size_t fb = 0, fe = 0;
      appendLine(out, endLine, fb, fe);
      branch.faultBegin = fb;
      branch.faultEnd = fe;
    } else {
      endLine = "E|" + branch.id + "|" +
                std::to_string(branch.nodes.size()) + "|" +
                hex8(crc32(canonicalBranch));
      std::size_t eb = 0, ee = 0;
      appendLine(out, endLine, eb, ee);
    }
    branch.branchEnd = out.size();
  }

  return out;
}

Corpus generateScaleCorpus(const GenConfig& config) {
  Corpus corpus;
  corpus.branches = buildPlan(config, {}, false);
  corpus.bytes = serializePlan(corpus.branches, config.seed, config.header);
  corpus.headerBytes = config.header ? corpus.bytes.find('\n') + 1 : 0;
  return corpus;
}

Corpus generateFaultCorpus(const GenConfig& config) {
  static const FaultKind faults[] = {
      FaultKind::BadEscape, FaultKind::BadUtf8, FaultKind::BadEval,
      FaultKind::BadFieldCount, FaultKind::BadSeq, FaultKind::BadNodeCrc,
      FaultKind::UnknownFrame, FaultKind::BadEndCount, FaultKind::BadEndCrc,
      FaultKind::BadHeader, FaultKind::ParentUnresolved,
      FaultKind::BadEscape, FaultKind::BadUtf8, FaultKind::BadEval,
      FaultKind::BadFieldCount, FaultKind::BadSeq, FaultKind::BadNodeCrc,
      FaultKind::UnknownFrame, FaultKind::BadEndCount, FaultKind::BadEndCrc,
      FaultKind::BadEscape, FaultKind::BadUtf8, FaultKind::BadEval,
      FaultKind::BadFieldCount, FaultKind::BadSeq, FaultKind::BadNodeCrc,
      FaultKind::UnknownFrame};
  Corpus corpus;
  std::vector<FaultKind> faultList(faults, faults + sizeof(faults) / sizeof(faults[0]));
  corpus.branches = buildPlan(config, faultList, true);
  corpus.bytes = serializePlan(corpus.branches, config.seed, config.header);
  corpus.headerBytes = config.header ? 64 : 0;
  return corpus;
}

std::string generateEmptyStream() { return {}; }

Corpus generateSingleBranchCorpus() {
  GenConfig config;
  config.branchCount = 1;
  config.minNodes = 25;
  config.maxNodes = 25;
  config.seed = 101;
  Corpus corpus;
  corpus.branches = buildPlan(config, {}, false);
  corpus.bytes = serializePlan(corpus.branches, config.seed, true);
  return corpus;
}

Corpus generateSamePositionIdCorpus() {
  GenConfig config;
  config.branchCount = 30;
  config.minNodes = 25;
  config.maxNodes = 25;
  config.seed = 202;
  Corpus corpus;
  corpus.branches = buildPlan(config, {}, false);
  for (PlannedBranch& branch : corpus.branches) {
    for (PlannedNode& node : branch.nodes) {
      node.positionId = "POS-SAME-ALL-NODES-0000";
      node.crc = crc32(canonicalNodeText(node.seq, node.positionId, node.move,
                                           node.eval));
    }
  }
  corpus.bytes = serializePlan(corpus.branches, config.seed, true);
  return corpus;
}

std::string generateBlockMalformedStream() {
  std::string out;
  Rng rng(777);
  out += "### 整块畸形资料：无任何合法分支帧\n";
  out += "UNKNOWN|alpha|beta|gamma\n";
  out += "foo|bar|baz|qux\n";
  out += "N|1|no-active-branch|炮二平五|+0.10|00000000\n";
  out += "E|ghost|3|deadbeef\n";
  for (int i = 0; i < 64; ++i) {
    std::string line = "garbage-line-" + std::to_string(i) + "|";
    for (int j = 0; j < 16; ++j) {
      line.push_back(static_cast<char>(0x80 + (rng.next() % 64)));
    }
    out += line;
    out.push_back('\n');
  }
  out += std::string(256, '\xff');
  out.push_back('\n');
  return out;
}

std::string generateMiniStream() {
  // 手工构造：两个根分支 + 一个带 fork 锚的子分支；中文、转义引号、转义竖线。
  std::string s;
  s += "GSBSTREAM|1|42\n";
  s += "BR|rootA|ROOT|0|+0.20\n";
  auto node = [&](std::uint32_t seq, const std::string& pid,
                  const std::string& move, const std::string& eval) {
    std::uint32_t crc = crc32(canonicalNodeText(seq, pid, move, eval));
    char hex[9];
    std::snprintf(hex, sizeof(hex), "%08x", crc);
    s += "N|" + std::to_string(seq) + "|" + pid + "|" + wireEscape(move) +
         "|" + eval + "|" + hex + "\n";
  };
  node(1, "PA-1", "炮二平五（\"当头炮\"）", "+0.30");
  node(2, "PA-2", "马八进七（含\\反斜杠与\\|竖线）", "+0.25");
  node(3, "PA-3", "车一进一", "+0.10");
  std::string canonicalA =
      canonicalNodeText(1, "PA-1", "炮二平五（\"当头炮\"）", "+0.30") + "\n" +
      canonicalNodeText(2, "PA-2", "马八进七（含\\反斜杠与\\|竖线）", "+0.25") +
      "\n" + canonicalNodeText(3, "PA-3", "车一进一", "+0.10");
  s += "E|rootA|3|";
  char ecrc[9];
  std::snprintf(ecrc, sizeof(ecrc), "%08x", crc32(canonicalA));
  s += ecrc;
  s += "\n";

  s += "BR|childA|rootA|2|-0.40\n";
  node(1, "CA-1", "卒7进1（\"弃卒\"）", "-0.35");
  node(2, "CA-2", "马8进7", "-0.42");
  std::string canonicalC =
      canonicalNodeText(1, "CA-1", "卒7进1（\"弃卒\"）", "-0.35") + "\n" +
      canonicalNodeText(2, "CA-2", "马8进7", "-0.42");
  s += "E|childA|2|";
  std::snprintf(ecrc, sizeof(ecrc), "%08x", crc32(canonicalC));
  s += ecrc;
  s += "\n";

  s += "BR|rootB|ROOT|0|0.00\n";
  node(1, "PB-1", "兵七进一", "0.00");
  std::string canonicalB = canonicalNodeText(1, "PB-1", "兵七进一", "0.00");
  s += "E|rootB|1|";
  std::snprintf(ecrc, sizeof(ecrc), "%08x", crc32(canonicalB));
  s += ecrc;
  s += "\n";
  return s;
}

}  // namespace chessstream
