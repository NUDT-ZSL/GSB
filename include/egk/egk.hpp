#pragma once

#include <cstddef>
#include <cstdint>
#include <string>
#include <string_view>
#include <vector>

namespace egk {

enum class Value : uint8_t { Loss = 0, Draw = 1, Win = 2 };

enum class Kind : uint8_t { Normal, Terminal, Cutoff };

enum class Reason : uint8_t {
  NotExpandedTerminal = 0,
  NotExpandedCutoff = 1,
  CutoffStop = 2,
  Cycle = 3,
  Duplicate = 4,
  Inferior = 5,
  BestKept = 6,
};

const char* valueName(Value v) noexcept;
Value parseValue(std::string_view s);
const char* reasonName(Reason r) noexcept;

struct Move {
  uint32_t child = 0;
  std::string_view san;
  bool cycleSeen = false;
  Reason reason = Reason::BestKept;
  Value childValue = Value::Draw;
  uint32_t childDist = 0;
  uint8_t childCutoff = 0;
  uint8_t inCalc = 0;
};

struct Position {
  std::string_view id;
  std::string_view enc;
  uint32_t depth = 0;
  uint8_t side = 0;
  Kind kind = Kind::Normal;
  Value fixed = Value::Draw;
  uint32_t moveBegin = 0, moveCount = 0;
};

struct ProblemMeta {
  std::string_view pid;
  std::string_view difficulty;
  std::string_view widthTier;
  std::string_view depthTier;
  uint32_t horizon = 0;
};

struct Problem {
  ProblemMeta meta;
  std::vector<Position> positions;
  std::vector<uint32_t> order;
  std::vector<Move> moves;

  std::string_view idOf(const Position& p) const noexcept {
    return p.id;
  }
  std::string_view encOf(const Position& p) const noexcept {
    return p.enc;
  }
  std::string_view sanOf(const Move& m) const noexcept {
    return m.san;
  }
  std::string_view pid() const noexcept {
    return meta.pid;
  }
  std::string_view difficulty() const noexcept {
    return meta.difficulty;
  }
  std::string_view widthTier() const noexcept {
    return meta.widthTier;
  }
  std::string_view depthTier() const noexcept {
    return meta.depthTier;
  }
};

struct NodeResult {
  Value value = Value::Draw;
  uint32_t dist = 0;
  uint8_t cutoff = 0;
};

struct ProblemResult {
  std::vector<NodeResult> nodes;
};

uint64_t fnv1a(std::string_view s) noexcept;

class NodeMap {
 public:
  NodeMap() = default;
  explicit NodeMap(size_t expected) { reserve(expected); }

  void reserve(size_t expected);
  void clear();

  // id 已存在返回既有节点下标（inserted=false），否则登记 index。
  uint32_t upsert(std::string_view id, uint32_t index,
                  const std::vector<Position>& pool, bool* inserted);
  uint32_t find(std::string_view id,
                const std::vector<Position>& pool) const;

 private:
  std::vector<uint64_t> hashes_;
  std::vector<uint32_t> indices_;
  size_t mask_ = 0;
  size_t size_ = 0;
};

// 键值均为拥有字符串的扁平哈希表（用于跨题 LRU 备忘键）。
class StringMap {
 public:
  struct Entry {
    std::string key;
    uint32_t value = 0;
  };

  void reserve(size_t expected);
  void clear();
  bool upsert(std::string_view key, uint32_t value);  // 已存在返回 false
  uint32_t find(std::string_view key) const;          // 未命中 UINT32_MAX
  const std::vector<Entry>& entries() const noexcept { return entries_; }

 private:
  std::vector<uint64_t> hashes_;
  std::vector<Entry> entries_;
  size_t mask_ = 0;
  size_t size_ = 0;
};

class CorpusReader {
 public:
  explicit CorpusReader(const std::string& path);
  ~CorpusReader();
  CorpusReader(const CorpusReader&) = delete;
  CorpusReader& operator=(const CorpusReader&) = delete;

  bool next(Problem& out);

  // 建立题目块偏移索引（pid -> 字节起点），支持乱序按 pid 取题，
  // 语料本体始终留在 mmap 页缓存，不复制进堆。
  struct IndexEntry {
    std::string pid;
    uint64_t offset = 0;
  };
  std::vector<IndexEntry> buildIndex();
  bool readAt(uint64_t offset, Problem& out);

 private:
  int fd_ = -1;
  char* data_ = nullptr;
  size_t length_ = 0;
  size_t cursor_ = 0;
  // 跨题目复用的解析 scratch，避免每轮重新分配。
  struct RawMoveRec {
    std::string_view parent;
    std::string_view san;
    std::string_view child;
  };
  struct ResolvedRec {
    uint32_t parent;
    uint32_t child;
    std::string_view san;
  };
  std::vector<RawMoveRec> rawScratch_;
  std::vector<ResolvedRec> resolvedScratch_;
  std::vector<uint32_t> fillScratch_;
};

struct EvalConfig {
  uint64_t cacheBytes = 0;
};

class Evaluator {
 public:
  explicit Evaluator(EvalConfig cfg) : cfg_(cfg) {}

  ProblemResult evaluate(Problem& problem);
  uint64_t cacheHits() const noexcept { return cacheHits_; }
  uint64_t cacheMisses() const noexcept { return cacheMisses_; }

 private:
  EvalConfig cfg_;
  uint64_t cacheHits_ = 0;
  uint64_t cacheMisses_ = 0;
};

class ResultSink {
 public:
  explicit ResultSink(const std::string& path);
  ~ResultSink();
  ResultSink(const ResultSink&) = delete;
  ResultSink& operator=(const ResultSink&) = delete;

  void writeProblem(const Problem& problem, const ProblemResult& result);
  void flush() noexcept;
  std::string renderProblem(const Problem& problem,
                            const ProblemResult& result);
  void renderInto(std::string& out, const Problem& problem,
                  const ProblemResult& result);

 private:
  int fd_ = -1;
  std::string buf_;
};

}  // namespace egk
