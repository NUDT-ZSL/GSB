#include "egk/egk.hpp"

#include <cassert>
#include <cstdio>
#include <string>
#include <string_view>

using namespace egk;

namespace {

// 测试内字符串保存在稳定的 std::string 中，string_view 在整个用例期间有效。
struct Builder {
  Problem p;
  std::string store;

  Builder() {
    p.meta.horizon = 4;
    p.meta.pid = sv("unit");
    p.meta.difficulty = sv("A");
    p.meta.widthTier = sv("narrow");
    p.meta.depthTier = sv("shallow");
  }

  std::string_view sv(const std::string& s) {
    size_t pos = store.size();
    store += s;
    store.push_back('\0');
    return std::string_view(store.data() + pos, s.size());
  }

  uint32_t node(const std::string& id, uint8_t side, Kind kind,
                Value fixed = Value::Draw) {
    Position pos;
    pos.id = sv(id);
    pos.enc = sv("enc_" + id);
    pos.side = side;
    pos.kind = kind;
    pos.fixed = fixed;
    pos.moveBegin = static_cast<uint32_t>(p.moves.size());
    p.positions.push_back(pos);
    p.order.push_back(static_cast<uint32_t>(p.positions.size() - 1));
    return p.order.back();
  }

  void edge(uint32_t from, const std::string& san, uint32_t to) {
    Move mv;
    mv.child = to;
    mv.san = sv(san);
    p.moves.push_back(mv);
    ++p.positions[from].moveCount;
  }
};

void testEmptyCandidate() {
  Builder b;
  b.node("r", 0, Kind::Normal);
  Evaluator ev(EvalConfig{});
  ProblemResult res = ev.evaluate(b.p);
  assert(res.nodes[0].value == Value::Draw);
  assert(res.nodes[0].dist == 0);
  assert(b.p.positions[0].moveCount == 0);
}

void testSingleMoveWin() {
  Builder b;
  uint32_t r = b.node("r", 0, Kind::Normal);
  uint32_t t = b.node("t", 1, Kind::Terminal, Value::Win);
  b.edge(r, "a1", t);
  Evaluator ev(EvalConfig{});
  ProblemResult res = ev.evaluate(b.p);
  assert(res.nodes[r].value == Value::Win);
  assert(res.nodes[r].dist == 1);
  assert(b.p.moves[0].reason == Reason::BestKept);
  assert(b.p.moves[0].inCalc == 1);
}

void testAllEqualKept() {
  Builder b;
  uint32_t r = b.node("r", 0, Kind::Normal);
  uint32_t a = b.node("a", 1, Kind::Terminal, Value::Draw);
  uint32_t c = b.node("c", 1, Kind::Terminal, Value::Draw);
  b.edge(r, "m1", a);
  b.edge(r, "m2", c);
  Evaluator ev(EvalConfig{});
  ProblemResult res = ev.evaluate(b.p);
  assert(res.nodes[r].value == Value::Draw);
  assert(b.p.moves[0].reason == Reason::BestKept);
  assert(b.p.moves[1].reason == Reason::BestKept);
}

void testCutoffEdge() {
  Builder b;
  b.p.meta.horizon = 2;
  uint32_t r = b.node("r", 0, Kind::Normal);
  uint32_t cut = b.node("c", 1, Kind::Cutoff, Value::Loss);
  uint32_t win = b.node("t", 1, Kind::Terminal, Value::Win);
  b.edge(r, "cut", cut);
  b.edge(r, "win", win);
  Evaluator ev(EvalConfig{});
  ProblemResult res = ev.evaluate(b.p);
  assert(res.nodes[r].value == Value::Win);
  assert(res.nodes[r].dist == 1);
  assert(res.nodes[r].cutoff == 0);
  assert(b.p.moves[0].reason == Reason::CutoffStop);
  assert(b.p.moves[1].reason == Reason::BestKept);
}

void testDuplicateAndInferior() {
  Builder b;
  uint32_t r = b.node("r", 0, Kind::Normal);
  uint32_t w = b.node("w", 1, Kind::Terminal, Value::Win);
  uint32_t l = b.node("l", 1, Kind::Terminal, Value::Loss);
  b.edge(r, "w1", w);
  b.edge(r, "w2dup", w);
  b.edge(r, "lose", l);
  Evaluator ev(EvalConfig{});
  ProblemResult res = ev.evaluate(b.p);
  assert(res.nodes[r].value == Value::Win);
  assert(b.p.moves[0].reason == Reason::BestKept);
  assert(b.p.moves[1].reason == Reason::Duplicate);
  assert(b.p.moves[2].reason == Reason::Inferior);
  assert(b.p.moves[1].inCalc == 0);
}

void testCycleDraw() {
  Builder b;
  b.p.meta.horizon = 6;
  uint32_t a = b.node("a", 0, Kind::Normal);
  uint32_t c = b.node("b", 1, Kind::Normal);
  uint32_t d = b.node("d", 0, Kind::Terminal, Value::Draw);
  b.edge(a, "to_b", c);
  b.edge(c, "back_a", a);
  b.edge(c, "to_draw", d);
  Evaluator ev(EvalConfig{});
  ProblemResult res = ev.evaluate(b.p);
  assert(res.nodes[a].value == Value::Draw);
  assert(res.nodes[c].value == Value::Draw);
  assert(b.p.moves[1].reason == Reason::Cycle);
  assert(b.p.moves[2].reason == Reason::BestKept);
}

void testMinMaxDistance() {
  Builder b;
  b.p.meta.horizon = 8;
  uint32_t r = b.node("r", 0, Kind::Normal);
  uint32_t m = b.node("m", 1, Kind::Normal);
  uint32_t l1 = b.node("l1", 0, Kind::Terminal, Value::Loss);
  uint32_t mid = b.node("mid", 0, Kind::Normal);
  uint32_t l2 = b.node("l2", 1, Kind::Terminal, Value::Loss);
  b.edge(r, "into", m);
  b.edge(m, "quick", l1);
  b.edge(m, "slow", mid);
  b.edge(mid, "x", l2);
  Evaluator ev(EvalConfig{});
  ProblemResult res = ev.evaluate(b.p);
  assert(res.nodes[m].value == Value::Loss);
  assert(res.nodes[m].dist == 3);
  assert(res.nodes[r].value == Value::Win);
  assert(res.nodes[r].dist == 4);
}

}  // namespace

int main() {
  testEmptyCandidate();
  testSingleMoveWin();
  testAllEqualKept();
  testCutoffEdge();
  testDuplicateAndInferior();
  testCycleDraw();
  testMinMaxDistance();
  std::puts("all unit tests passed");
  return 0;
}
