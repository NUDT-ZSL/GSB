#include "egk/egk.hpp"

#include <algorithm>
#include <cstdint>
#include <limits>

namespace egk {
namespace {

constexpr uint8_t kWhite = 0;
constexpr uint8_t kGray = 1;
constexpr uint8_t kBlack = 2;

inline Value combine(uint8_t side, Value acc, Value child) {
  return side == 0 ? std::max(acc, child) : std::min(acc, child);
}

inline Value neutral(uint8_t side) {
  return side == 0 ? Value::Loss : Value::Win;
}

inline Move& moveAt(Problem& problem, const Position& pos, uint32_t k) {
  return problem.moves[pos.moveBegin + k];
}

}  // namespace

ProblemResult Evaluator::evaluate(Problem& problem) {
  const size_t n = problem.positions.size();
  ProblemResult res;
  res.nodes.resize(n);
  std::vector<uint8_t> color(n, kWhite);
  std::vector<uint32_t> edgeIdx(n, 0);
  std::vector<uint8_t> seenChild(n, 0);
  std::vector<uint32_t> stack;
  stack.reserve(n);

  for (uint32_t root : problem.order) {
    if (color[root] != kWhite) continue;
    color[root] = kGray;
    stack.push_back(root);

    while (!stack.empty()) {
      uint32_t u = stack.back();
      Position& pos = problem.positions[u];
      NodeResult& nr = res.nodes[u];

      if (pos.kind != Kind::Normal) {
        nr.value = pos.fixed;
        nr.dist = 0;
        nr.cutoff = pos.kind == Kind::Cutoff ? 1 : 0;
        color[u] = kBlack;
        stack.pop_back();
        continue;
      }

      if (edgeIdx[u] < pos.moveCount) {
        Move& mv = moveAt(problem, pos, edgeIdx[u]);
        uint32_t v = mv.child;
        if (color[v] == kWhite) {
          color[v] = kGray;
          stack.push_back(v);
        } else if (color[v] == kGray) {
          mv.cycleSeen = true;
          mv.childValue = Value::Draw;
          mv.childDist = 0;
          mv.childCutoff = 0;
          ++edgeIdx[u];
        } else {
          const NodeResult& cr = res.nodes[v];
          mv.childValue = cr.value;
          mv.childDist = cr.dist;
          mv.childCutoff = cr.cutoff;
          ++edgeIdx[u];
        }
        continue;
      }

      if (pos.moveCount == 0) {
        nr.value = Value::Draw;
        nr.dist = 0;
        nr.cutoff = 0;
      } else {
        Value best = neutral(pos.side);
        for (uint32_t k = 0; k < pos.moveCount; ++k) {
          const Move& mv = moveAt(problem, pos, k);
          best = combine(pos.side, best, mv.childValue);
        }
        nr.value = best;

        bool forcing = (pos.side == 0 && best == Value::Win) ||
                       (pos.side == 1 && best == Value::Loss);
        uint32_t extremum =
            forcing ? std::numeric_limits<uint32_t>::max() : 0;
        uint8_t cutFlag = 0;
        for (uint32_t k = 0; k < pos.moveCount; ++k) {
          const Move& mv = moveAt(problem, pos, k);
          if (mv.childValue != best) continue;
          cutFlag = static_cast<uint8_t>(cutFlag | mv.childCutoff);
          if (forcing)
            extremum = std::min(extremum, mv.childDist);
          else
            extremum = std::max(extremum, mv.childDist);
        }
        nr.dist = extremum + 1;
        nr.cutoff = cutFlag;

        for (uint32_t k = 0; k < pos.moveCount; ++k)
          seenChild[moveAt(problem, pos, k).child] = 0;
        for (uint32_t k = 0; k < pos.moveCount; ++k) {
          Move& mv = moveAt(problem, pos, k);
          const Position& child = problem.positions[mv.child];
          if (mv.cycleSeen) {
            mv.reason = Reason::Cycle;
          } else if (child.kind == Kind::Cutoff) {
            mv.reason = Reason::CutoffStop;
          } else if (seenChild[mv.child]) {
            mv.reason = Reason::Duplicate;
          } else if (mv.childValue != nr.value) {
            mv.reason = Reason::Inferior;
          } else {
            mv.reason = Reason::BestKept;
          }
          mv.inCalc = mv.reason == Reason::BestKept ? 1 : 0;
          seenChild[mv.child] = 1;
        }
      }

      color[u] = kBlack;
      stack.pop_back();
    }
  }

  // 终局/截止局面挂载的着法：统一不展开理由。
  for (uint32_t u : problem.order) {
    Position& pos = problem.positions[u];
    if (pos.kind == Kind::Normal) continue;
    NodeResult& nr = res.nodes[u];
    nr.value = pos.fixed;
    nr.dist = 0;
    nr.cutoff = pos.kind == Kind::Cutoff ? 1 : 0;
    Reason r = pos.kind == Kind::Terminal
                   ? Reason::NotExpandedTerminal
                   : Reason::NotExpandedCutoff;
    for (uint32_t k = 0; k < pos.moveCount; ++k) {
      Move& mv = moveAt(problem, pos, k);
      mv.reason = r;
      mv.inCalc = 0;
    }
  }

  ++cacheMisses_;
  return res;
}

}  // namespace egk
