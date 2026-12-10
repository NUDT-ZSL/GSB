#include "egk/egk.hpp"
#include "egk/binary.hpp"
#include "egk/lru_cache.hpp"

#include <sys/resource.h>
#include <time.h>
#include <unistd.h>

#include <algorithm>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <numeric>
#include <random>
#include <stdexcept>
#include <string>
#include <unordered_map>
#include <vector>

using namespace egk;

namespace {

uint64_t nowNanos() {
  timespec ts{};
  clock_gettime(CLOCK_MONOTONIC, &ts);
  return static_cast<uint64_t>(ts.tv_sec) * 1'000'000'000ULL + ts.tv_nsec;
}

uint64_t peakRssKiB() {
  rusage ru{};
  getrusage(RUSAGE_SELF, &ru);
  return static_cast<uint64_t>(ru.ru_maxrss);
}

// 当前常驻集（KiB）。ru_maxrss 只反映历史高水位，无法体现 madvise 回收，
// 因此内存封顶读数以 statm 的当前 RSS 为准，同时保留高水位作为对照。
uint64_t currentRssKiB() {
  FILE* f = std::fopen("/proc/self/statm", "r");
  if (!f) return peakRssKiB();
  long sizePages = 0, resPages = 0;
  int got = std::fscanf(f, "%ld %ld", &sizePages, &resPages);
  std::fclose(f);
  if (got != 2) return peakRssKiB();
  long pageSize = ::sysconf(_SC_PAGESIZE);
  return static_cast<uint64_t>(resPages) * static_cast<uint64_t>(pageSize) /
         1024;
}

// 逐行比较两个结果文件，返回差异行数。使用 getline 动态缓冲，
// 不受固定栈缓冲对超长行（极宽题）的截断影响。
uint64_t compareFiles(const char* actualPath, const char* expectPath) {
  FILE* a = std::fopen(actualPath, "r");
  FILE* e = std::fopen(expectPath, "r");
  if (!a || !e) return UINT64_MAX;
  char *la = nullptr, *le = nullptr;
  size_t ca = 0, ce = 0;
  uint64_t line = 0, diffs = 0;
  while (true) {
    ssize_t ra = ::getline(&la, &ca, a);
    ssize_t re = ::getline(&le, &ce, e);
    ++line;
    if (ra < 0 || re < 0) {
      if (ra != re) ++diffs;
      break;
    }
    if (std::strcmp(la, le) != 0) {
      ++diffs;
      if (diffs <= 5)
        std::fprintf(stderr, "diff line %llu:\n actual: %s expect: %s",
                     static_cast<unsigned long long>(line), la, le);
    }
  }
  std::free(la);
  std::free(le);
  std::fclose(a);
  std::fclose(e);
  return diffs;
}

// 轻量语料索引：只保留 pid 与字节偏移；题目内容按需从 mmap 流式读取，
// 不把整份语料复制进堆。
struct CorpusIndex {
  explicit CorpusIndex(const std::string& path)
      : reader(path), entries(reader.buildIndex()) {}

  CorpusReader reader;
  std::vector<CorpusReader::IndexEntry> entries;
  uint64_t nodes = 0;
  uint64_t moves = 0;
  size_t size() const noexcept { return entries.size(); }

  void computeTotals() {
    Problem probe;
    for (const auto& e : entries) {
      if (!reader.readAt(e.offset, probe))
        throw std::runtime_error("index read failed");
      nodes += probe.positions.size();
      for (const Position& pos : probe.positions)
        moves += pos.moveCount;
    }
  }
};

struct Histogram {
  static constexpr int kBuckets = 256;
  uint64_t bucket[kBuckets]{};
  uint64_t total = 0;

  void record(double v) {
    if (v <= 0) v = 1e-9;
    double x = std::log2(v);
    int b = static_cast<int>((x + 20.0) * 8.0);
    b = std::clamp(b, 0, kBuckets - 1);
    ++bucket[b];
    ++total;
  }

  double percentile(double q) const {
    uint64_t need = static_cast<uint64_t>(q * total + 0.9999);
    uint64_t acc = 0;
    for (int b = 0; b < kBuckets; ++b) {
      acc += bucket[b];
      if (acc >= need) {
        double x = static_cast<double>(b) / 8.0 - 20.0;
        return std::pow(2.0, x);
      }
    }
    return 0;
  }
};

std::vector<uint32_t> shuffledOrder(size_t count, uint64_t seed, bool shuffle) {
  std::vector<uint32_t> order(count);
  std::iota(order.begin(), order.end(), 0);
  if (shuffle) {
    std::mt19937_64 rng(seed);
    std::shuffle(order.begin(), order.end(), rng);
  }
  return order;
}

int cmdSolve(int argc, char** argv) {
  if (argc < 3) return 2;
  CorpusIndex index(argv[2]);
  auto order = shuffledOrder(index.size(), 1, false);
  std::sort(order.begin(), order.end(), [&](uint32_t a, uint32_t b) {
    return index.entries[a].pid < index.entries[b].pid;
  });
  ResultSink sink(argc >= 4 ? argv[3] : "");
  Evaluator evaluator(EvalConfig{});
  Problem p;
  for (uint32_t i : order) {
    index.reader.readAt(index.entries[i].offset, p);
    ProblemResult r = evaluator.evaluate(p);
    sink.writeProblem(p, r);
  }
  return 0;
}

int cmdVerify(int argc, char** argv) {
  if (argc < 4) return 2;
  CorpusIndex index(argv[2]);
  ResultSink actual("/tmp/egk_actual.txt");
  Evaluator evaluator(EvalConfig{});
  Problem p;
  uint64_t nodes = 0;
  for (const auto& e : index.entries) {
    index.reader.readAt(e.offset, p);
    nodes += p.positions.size();
    ProblemResult r = evaluator.evaluate(p);
    actual.writeProblem(p, r);
  }
  actual.flush();
  uint64_t diffs = compareFiles("/tmp/egk_actual.txt", argv[3]);
  if (diffs == UINT64_MAX) return 2;
  std::printf("verify problems=%zu nodes=%llu diffs=%llu\n",
              index.size(), (unsigned long long)nodes,
              (unsigned long long)diffs);
  return diffs == 0 ? 0 : 1;
}

struct LoadArgs {
  size_t batchSize = 100;
  size_t batches = 3000;
  uint64_t seed = 20261210;
  bool shuffle = true;
  uint64_t cacheBudget = 0;
  int renderMode = 2;  // 0=none(仅内核) 1=light(固定摘要) 2=full(逐着法行)
};

int cmdLoad(int argc, char** argv) {
  if (argc < 3) return 2;
  LoadArgs la;
  for (int i = 3; i + 1 < argc; i += 2) {
    std::string k = argv[i];
    if (k == "--batch") la.batchSize = std::strtoull(argv[i + 1], nullptr, 10);
    if (k == "--batches") la.batches = std::strtoull(argv[i + 1], nullptr, 10);
    if (k == "--seed") la.seed = std::strtoull(argv[i + 1], nullptr, 10);
    if (k == "--shuffle") la.shuffle = std::strcmp(argv[i + 1], "1") == 0;
    if (k == "--cache-bytes")
      la.cacheBudget = std::strtoull(argv[i + 1], nullptr, 10);
    if (k == "--render") {
      std::string mode = argv[i + 1];
      la.renderMode = mode == "none" ? 0 : mode == "light" ? 1 : 2;
    }
  }
  CorpusIndex index(argv[2]);
  index.computeTotals();
  std::vector<uint32_t> order =
      shuffledOrder(index.size(), la.seed, la.shuffle);

  Evaluator evaluator(EvalConfig{la.cacheBudget});
  ResultLru lru(la.cacheBudget);
  ResultSink sink("");
  Histogram hist;
  uint64_t totalNodes = 0, totalMoves = 0;
  uint64_t lightKept = 0;
  Problem p;
  const uint64_t t0 = nowNanos();

  for (size_t b = 0; b < la.batches; ++b) {
    size_t base = (b * la.batchSize) % index.size();
    const uint64_t tb = nowNanos();
    for (size_t j = 0; j < la.batchSize; ++j) {
      uint32_t oi = order[(base + j) % order.size()];
      const auto& entry = index.entries[oi];
      std::string cached;
      if (la.cacheBudget && lru.get(entry.pid, cached)) {
        lru.noteHit();
        continue;
      }
      lru.noteMiss();
      index.reader.readAt(entry.offset, p);
      ProblemResult r = evaluator.evaluate(p);
      totalNodes += p.positions.size();
      totalMoves += p.moves.size();
      if (la.renderMode == 2) {
        std::string rendered = sink.renderProblem(p, r);
        if (la.cacheBudget) lru.put(entry.pid, std::move(rendered));
      } else if (la.renderMode == 1) {
        // 轻量审计：仅聚合节点/裁剪计数，不生成逐着法明细。
        for (const Position& pos : p.positions)
          for (uint32_t k = 0; k < pos.moveCount; ++k)
            if (p.moves[pos.moveBegin + k].inCalc) ++lightKept;
      }
    }
    hist.record(static_cast<double>(nowNanos() - tb) / 1000.0);
  }
  const uint64_t elapsed = nowNanos() - t0;
  double seconds = static_cast<double>(elapsed) / 1e9;
  double nodeTput = totalNodes / seconds;
  double p95Us = hist.percentile(0.95);

  std::printf(
      "SUMMARY mode=load batch_size=%zu batches=%zu shuffle=%d seed=%llu "
      "problems=%zu corpus_nodes=%llu corpus_moves=%llu processed_nodes=%llu "
      "processed_moves=%llu elapsed_s=%.4f throughput_nodes_per_s=%.0f "
      "p95_batch_us=%.2f p95_batch_ms=%.3f peak_rss_mib=%.2f "
      "cache_budget=%llu cache_hits=%llu cache_misses=%llu render=%s "
      "light_kept=%llu\n",
      la.batchSize, la.batches, la.shuffle ? 1 : 0,
      (unsigned long long)la.seed, index.size(),
      (unsigned long long)index.nodes, (unsigned long long)index.moves,
      (unsigned long long)totalNodes, (unsigned long long)totalMoves, seconds,
      nodeTput, p95Us, p95Us / 1000.0, peakRssKiB() / 1024.0,
      (unsigned long long)la.cacheBudget, (unsigned long long)lru.hits(),
      (unsigned long long)lru.misses(),
      la.renderMode == 0 ? "none" : la.renderMode == 1 ? "light" : "full",
      (unsigned long long)lightKept);
  return 0;
}

int cmdMemscale(int argc, char** argv) {
  if (argc < 4) return 2;
  size_t small = std::strtoull(argv[2], nullptr, 10);
  size_t big = std::strtoull(argv[3], nullptr, 10);
  CorpusIndex index(argv[4]);
  Evaluator evaluator(EvalConfig{});
  ResultSink sink("");

  auto runScale = [&](size_t limit) -> uint64_t {
    Problem p;
    for (size_t i = 0; i < limit && i < index.size(); ++i) {
      index.reader.readAt(index.entries[i].offset, p);
      ProblemResult r = evaluator.evaluate(p);
      sink.renderProblem(p, r);
    }
    return peakRssKiB();
  };
  uint64_t rssSmall = runScale(small);
  uint64_t rssBig = runScale(big);
  double ratio = static_cast<double>(rssBig) / static_cast<double>(rssSmall);
  std::printf(
      "SUMMARY mode=memscale small=%zu big=%zu rss_small_mib=%.2f "
      "rss_big_mib=%.2f growth_ratio=%.3f limit_ratio=2.500 pass=%d\n",
      small, big, rssSmall / 1024.0, rssBig / 1024.0, ratio, ratio <= 2.5);
  return ratio <= 2.5 ? 0 : 1;
}

int cmdDeterminism(int argc, char** argv) {
  if (argc < 3) return 2;
  CorpusIndex index(argv[2]);
  Evaluator evaluator(EvalConfig{});
  ResultSink probe("");

  auto renderAll = [&](uint64_t seed, bool shuffle, size_t batchSize) {
    std::vector<uint32_t> order =
        shuffledOrder(index.size(), seed, shuffle);
    std::unordered_map<std::string, std::string> rendered;
    rendered.reserve(index.size());
    size_t batches = (order.size() + batchSize - 1) / batchSize;
    Problem p;
    for (size_t bth = 0; bth < batches; ++bth) {
      for (size_t j = 0; j < batchSize; ++j) {
        size_t idx = bth * batchSize + j;
        if (idx >= order.size()) break;
        const auto& entry = index.entries[order[idx]];
        index.reader.readAt(entry.offset, p);
        ProblemResult r = evaluator.evaluate(p);
        rendered.emplace(entry.pid, probe.renderProblem(p, r));
      }
    }
    return rendered;
  };

  auto baseline = renderAll(1, false, 128);
  uint64_t diffs = 0;
  for (uint64_t seed : {2ULL, 3ULL, 7ULL}) {
    for (size_t bs : {16UL, 128UL, 512UL}) {
      auto other = renderAll(seed, true, bs);
      if (other.size() != baseline.size()) {
        ++diffs;
        continue;
      }
      for (const auto& [pid, text] : baseline) {
        auto it = other.find(pid);
        if (it == other.end() || it->second != text) ++diffs;
      }
    }
  }
  std::printf("SUMMARY mode=determinism problems=%zu configs=9 diffs=%llu\n",
              index.size(), (unsigned long long)diffs);
  return diffs == 0 ? 0 : 1;
}

int cmdCompile(int argc, char** argv) {
  if (argc < 4) return 2;
  compileCorpus(argv[2], argv[3]);
  std::printf("compiled %s -> %s\n", argv[2], argv[3]);
  return 0;
}

// 二进制语料上的零解析压测：mmap 物化 + 求值，可选渲染档位。
int cmdLoadBin(int argc, char** argv) {
  if (argc < 3) return 2;
  LoadArgs la;
  uint64_t memCapMiB = 0;
  for (int i = 3; i + 1 < argc; i += 2) {
    std::string k = argv[i];
    if (k == "--batch") la.batchSize = std::strtoull(argv[i + 1], nullptr, 10);
    if (k == "--batches") la.batches = std::strtoull(argv[i + 1], nullptr, 10);
    if (k == "--seed") la.seed = std::strtoull(argv[i + 1], nullptr, 10);
    if (k == "--shuffle") la.shuffle = std::strcmp(argv[i + 1], "1") == 0;
    if (k == "--render") {
      std::string mode = argv[i + 1];
      la.renderMode = mode == "none" ? 0 : mode == "light" ? 1 : 2;
    }
    if (k == "--mem-cap-mib")
      memCapMiB = std::strtoull(argv[i + 1], nullptr, 10);
  }
  BinCorpus bin(argv[2]);
  std::vector<uint32_t> order =
      shuffledOrder(bin.size(), la.seed, la.shuffle);
  Evaluator evaluator(EvalConfig{});
  ResultSink sink("");
  Histogram hist;
  uint64_t totalNodes = 0, totalMoves = 0, lightKept = 0;
  uint64_t observedRssKiB = 0;
  Problem p;
  std::string renderBuf;
  renderBuf.reserve(1u << 16);
  uint64_t processedSinceAdvise = 0;
  const uint64_t t0 = nowNanos();
  for (size_t b = 0; b < la.batches; ++b) {
    size_t base = (b * la.batchSize) % bin.size();
    const uint64_t tb = nowNanos();
    for (size_t j = 0; j < la.batchSize; ++j) {
      uint32_t oi = order[(base + j) % order.size()];
      bin.materialize(oi, p);
      ProblemResult r = evaluator.evaluate(p);
      totalNodes += p.positions.size();
      totalMoves += p.moves.size();
      if (la.renderMode == 2) sink.renderInto(renderBuf, p, r);
      if (la.renderMode == 1)
        for (const Position& pos : p.positions)
          for (uint32_t k = 0; k < pos.moveCount; ++k)
            if (p.moves[pos.moveBegin + k].inCalc) ++lightKept;

      // 内存封顶：每处理一个窗口的题目就全量回收干净文件页。
      // 乱序访问下按偏移回收会互相失效，故用计数窗口配合全量 DONTNEED；
      // 文件页可安全重新换入，正确性不变，仅约束常驻集。
      // 窗口固定为 64 题，与语料总规模解耦，保证 4 倍规模增幅有界。
      constexpr uint64_t kAdviseWindow = 64;
      if (memCapMiB && ++processedSinceAdvise >= kAdviseWindow) {
        bin.releaseAll();
        processedSinceAdvise = 0;
        observedRssKiB = std::max(observedRssKiB, currentRssKiB());
      }
    }
    hist.record(static_cast<double>(nowNanos() - tb) / 1000.0);
    if (memCapMiB)
      observedRssKiB = std::max(observedRssKiB, currentRssKiB());
  }
  const uint64_t elapsed = nowNanos() - t0;
  double seconds = static_cast<double>(elapsed) / 1e9;
  double p95Us = hist.percentile(0.95);
  std::printf(
      "SUMMARY mode=loadbin batch_size=%zu batches=%zu shuffle=%d seed=%llu "
      "problems=%zu corpus_nodes=%llu corpus_moves=%llu processed_nodes=%llu "
      "processed_moves=%llu elapsed_s=%.4f throughput_nodes_per_s=%.0f "
      "p95_batch_ms=%.3f peak_rss_mib=%.2f current_rss_mib=%.2f render=%s "
      "light_kept=%llu "
      "mem_cap_mib=%llu\n",
      la.batchSize, la.batches, la.shuffle ? 1 : 0,
      (unsigned long long)la.seed, bin.size(),
      (unsigned long long)bin.totalNodes(),
      (unsigned long long)bin.totalMoves(), (unsigned long long)totalNodes,
      (unsigned long long)totalMoves, seconds, totalNodes / seconds,
      p95Us / 1000.0, peakRssKiB() / 1024.0,
      observedRssKiB / 1024.0,
      la.renderMode == 0 ? "none" : la.renderMode == 1 ? "light" : "full",
      (unsigned long long)lightKept,
      (unsigned long long)memCapMiB);
  return 0;
}

// 二进制语料与人工标注的零差异校验。
int cmdVerifyBin(int argc, char** argv) {
  if (argc < 4) return 2;
  BinCorpus bin(argv[2]);
  ResultSink actual("/tmp/egk_bin_actual.txt");
  Evaluator evaluator(EvalConfig{});
  Problem p;
  uint64_t nodes = 0;
  for (size_t i = 0; i < bin.size(); ++i) {
    bin.materialize(i, p);
    nodes += p.positions.size();
    ProblemResult r = evaluator.evaluate(p);
    actual.writeProblem(p, r);
  }
  actual.flush();
  uint64_t diffs = compareFiles("/tmp/egk_bin_actual.txt", argv[3]);
  if (diffs == UINT64_MAX) return 2;
  std::printf("verifybin problems=%zu nodes=%llu diffs=%llu\n", bin.size(),
              (unsigned long long)nodes, (unsigned long long)diffs);
  return diffs == 0 ? 0 : 1;
}

}  // namespace

int main(int argc, char** argv) {
  if (argc < 2) {
    std::fprintf(stderr,
                 "usage: endgame solve|verify|load|loadbin|verifybin|"
                 "memscale|determinism|compile ...\n");
    return 2;
  }
  std::string cmd = argv[1];
  if (cmd == "solve") return cmdSolve(argc, argv);
  if (cmd == "verify") return cmdVerify(argc, argv);
  if (cmd == "load") return cmdLoad(argc, argv);
  if (cmd == "loadbin") return cmdLoadBin(argc, argv);
  if (cmd == "verifybin") return cmdVerifyBin(argc, argv);
  if (cmd == "memscale") return cmdMemscale(argc, argv);
  if (cmd == "determinism") return cmdDeterminism(argc, argv);
  if (cmd == "compile") return cmdCompile(argc, argv);
  return 2;
}
