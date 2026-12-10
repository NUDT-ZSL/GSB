#pragma once

#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

namespace chessstream {

// Arrival / splitting shapes exercised by the receiver. The five required
// shapes are ByteAtATime, MarkerSplit, Utf8Split, Boundary and Burst;
// SmallBlocks/Batch64/Mixed/Whole cover the performance arrival forms and the
// one-shot control.
enum class FeedMode {
  Whole,          // 整段一次处理（对照口径）
  ByteAtATime,    // 逐字节
  MarkerSplit,    // 半标记中断（BR| / N| / E| 标记内部）
  Utf8Split,      // 多字节字符中部中断
  EscapeSplit,    // 转义序列中部中断
  Boundary,       // 分支/行交界中断（每个 LF 后切分）
  Burst,          // 突发大块（256 KiB–2 MiB 随机块）
  SmallBlocks,    // 高频小块（128 B–2 KiB 随机块）
  Batch64,        // 固定 64 KiB 业务批块（ headline 时延口径）
  Mixed           // 逐字节与大块交错
};

const char* toString(FeedMode mode);
bool parseFeedMode(const std::string& name, FeedMode& mode);

struct ChunkRange {
  std::size_t begin = 0;
  std::size_t end = 0;  // exclusive
};

// Sequential chunk source. Cut positions for structural modes are precomputed
// as sorted end offsets; byte/random modes are generated lazily so a 32 MiB
// byte-at-a-time run never allocates a 28-million-entry cut vector.
class ChunkScheduler {
 public:
  ChunkScheduler(const std::string& bytes, FeedMode mode,
                 std::uint64_t seed = 0x9E3779B97F4A7C15ULL);

  // Returns false after the final non-empty chunk.
  bool next(ChunkRange& chunk);

  std::size_t chunksEmitted() const { return chunksEmitted_; }

 private:
  void buildCuts();
  std::uint64_t nextRng();
  std::uint64_t randomStep(std::uint64_t low, std::uint64_t high);

  const std::string& bytes_;
  FeedMode mode_;
  std::uint64_t rngState_;
  std::vector<std::size_t> cuts_;
  std::size_t cutIndex_ = 0;
  std::size_t previousCut_ = 0;
  std::size_t cursor_ = 0;
  std::size_t chunksEmitted_ = 0;
};

}  // namespace chessstream
