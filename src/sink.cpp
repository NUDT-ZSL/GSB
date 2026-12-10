#include "egk/egk.hpp"

#include <fcntl.h>
#include <unistd.h>

#include <cstdint>
#include <stdexcept>

namespace egk {
namespace {

inline void putView(std::string& out, std::string_view v) {
  out.append(v.data(), v.size());
}

inline void putChar(std::string& out, char c) { out.push_back(c); }

inline void putU32(std::string& out, uint32_t v) {
  char tmp[10];
  int len = 0;
  do {
    tmp[len++] = static_cast<char>('0' + v % 10);
    v /= 10;
  } while (v);
  for (int i = len - 1; i >= 0; --i) out.push_back(tmp[i]);
}

}  // namespace

ResultSink::ResultSink(const std::string& path) {
  if (path.empty()) {
    fd_ = -1;
    return;
  }
  fd_ = ::open(path.c_str(), O_WRONLY | O_CREAT | O_TRUNC, 0644);
  if (fd_ < 0) throw std::runtime_error("cannot open output: " + path);
  buf_.reserve(1u << 20);
}

ResultSink::~ResultSink() {
  if (fd_ >= 0) {
    flush();
    ::close(fd_);
  }
}

void ResultSink::flush() noexcept {
  if (fd_ >= 0 && !buf_.empty()) {
    size_t off = 0;
    while (off < buf_.size()) {
      ssize_t w = ::write(fd_, buf_.data() + off, buf_.size() - off);
      if (w <= 0) break;
      off += static_cast<size_t>(w);
    }
    buf_.clear();
  }
}

std::string ResultSink::renderProblem(const Problem& problem,
                                      const ProblemResult& result) {
  std::string out;
  out.reserve(256 + problem.positions.size() * 40 + problem.moves.size() * 64);
  renderInto(out, problem, result);
  return out;
}

void ResultSink::renderInto(std::string& out, const Problem& problem,
                            const ProblemResult& result) {
  out.clear();
  putView(out, "#meta|");
  putView(out, problem.pid());
  putView(out, "|difficulty=");
  putView(out, problem.difficulty());
  putView(out, "|width=");
  putView(out, problem.widthTier());
  putView(out, "|depth=");
  putView(out, problem.depthTier());
  putView(out, "|horizon=");
  putU32(out, problem.meta.horizon);
  putView(out, "|size=");
  putU32(out, static_cast<uint32_t>(problem.positions.size()));
  putChar(out, '\n');

  for (uint32_t u : problem.order) {
    const Position& pos = problem.positions[u];
    const NodeResult& nr = result.nodes[u];
    putView(out, problem.idOf(pos));
    putChar(out, '|');
    putView(out, problem.encOf(pos));
    putView(out, "|node|verdict=");
    putView(out, valueName(nr.value));
    putView(out, "|dist=");
    putU32(out, nr.dist);
    putView(out, "|cutoff=");
    putChar(out, nr.cutoff ? '1' : '0');
    putChar(out, '\n');

    for (uint32_t k = 0; k < pos.moveCount; ++k) {
      const Move& mv = problem.moves[pos.moveBegin + k];
      const Position& child = problem.positions[mv.child];
      putView(out, problem.idOf(pos));
      putChar(out, '|');
      putView(out, problem.encOf(pos));
      putChar(out, '|');
      putView(out, problem.sanOf(mv));
      putView(out, "|move|reason=");
      putView(out, reasonName(mv.reason));
      putView(out, "|first=");
      if (mv.reason != Reason::BestKept)
        putView(out, problem.idOf(child));
      putView(out, "|incalc=");
      putChar(out, mv.inCalc ? '1' : '0');
      putView(out, "|child=");
      putView(out, problem.encOf(child));
      putView(out, "|cverdict=");
      putView(out, valueName(mv.childValue));
      putView(out, "|cdist=");
      putU32(out, mv.childDist);
      putView(out, "|ccutoff=");
      putChar(out, mv.childCutoff ? '1' : '0');
      putChar(out, '\n');
    }
  }
  putView(out, "END\n");
}

void ResultSink::writeProblem(const Problem& problem,
                              const ProblemResult& result) {
  if (fd_ < 0) return;
  buf_ += renderProblem(problem, result);
  if (buf_.size() >= (1u << 20)) flush();
}

}  // namespace egk
