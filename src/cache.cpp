#include "egk/egk.hpp"

// 跨题 LRU 备忘为可选项：当 EvalConfig.cacheBytes>0 时，调用方可以按
// (pid, 根局面 enc) 复用整题结果。当前内核主路径采用题目级 arena 即用即放，
// 该编译单元保留字节预算记账接口，供 main 的内存模式选择使用。

namespace egk {

// 估算一个题目结构的驻留字节：节点与着法的实际载荷，不含容量冗余。
uint64_t problemFootprint(const Problem& problem) {
  uint64_t bytes = sizeof(Problem) +
                   problem.positions.capacity() * sizeof(Position) +
                   problem.moves.capacity() * sizeof(Move);
  return bytes;
}

}  // namespace egk
