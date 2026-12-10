#include "egk/egk.hpp"

#include <fcntl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>

#include <charconv>
#include <cstring>
#include <stdexcept>
#include <string_view>

namespace egk {
namespace {

uint32_t toU32(std::string_view s) {
  uint32_t v = 0;
  std::from_chars(s.data(), s.data() + s.size(), v);
  return v;
}

std::string_view valueOf(std::string_view kv) {
  size_t eq = kv.find('=');
  return eq == std::string_view::npos ? std::string_view()
                                      : kv.substr(eq + 1);
}

struct Tokens {
  std::string_view tok[12];
  int n = 0;
};

Tokens tokenize(const char* begin, const char* end) {
  Tokens t;
  const char* p = begin;
  while (p < end && t.n < 12) {
    const char* q = static_cast<const char*>(
        memchr(p, '|', static_cast<size_t>(end - p)));
    if (!q) q = end;
    t.tok[t.n++] = std::string_view(p, static_cast<size_t>(q - p));
    p = q + 1;
    if (q == end) break;
  }
  return t;
}

}  // namespace

CorpusReader::CorpusReader(const std::string& path) {
  fd_ = ::open(path.c_str(), O_RDONLY);
  if (fd_ < 0) throw std::runtime_error("cannot open corpus: " + path);
  struct stat st {};
  if (::fstat(fd_, &st) != 0) throw std::runtime_error("fstat failed");
  length_ = static_cast<size_t>(st.st_size);
  if (length_ > 0) {
    void* m = ::mmap(nullptr, length_, PROT_READ, MAP_PRIVATE, fd_, 0);
    if (m == MAP_FAILED) throw std::runtime_error("mmap failed");
    data_ = static_cast<char*>(m);
  }
}

CorpusReader::~CorpusReader() {
  if (data_) ::munmap(data_, length_);
  if (fd_ >= 0) ::close(fd_);
}

std::vector<CorpusReader::IndexEntry> CorpusReader::buildIndex() {
  std::vector<IndexEntry> index;
  size_t off = 0;
  while (off < length_) {
    size_t nl = off;
    while (nl < length_ && data_[nl] != '\n') ++nl;
    if (nl - off >= 2 && data_[off] == 'P' && data_[off + 1] == '|') {
      const char* p = data_ + off + 2;
      const char* q = static_cast<const char*>(
          memchr(p, '|', static_cast<size_t>(nl - (off + 2))));
      IndexEntry e;
      e.pid.assign(p, q);
      e.offset = off;
      index.push_back(std::move(e));
    }
    off = nl + 1;
  }
  return index;
}

bool CorpusReader::readAt(uint64_t offset, Problem& out) {
  cursor_ = static_cast<size_t>(offset);
  return next(out);
}

bool CorpusReader::next(Problem& out) {
  if (cursor_ >= length_) return false;
  size_t blockStart = cursor_;
  size_t blockEnd = cursor_;
  while (blockEnd < length_) {
    size_t nl = blockEnd;
    while (nl < length_ && data_[nl] != '\n') ++nl;
    if (nl - blockEnd == 3 &&
        std::string_view(data_ + blockEnd, 3) == "END") {
      blockEnd = nl;
      cursor_ = nl + 1;
      break;
    }
    blockEnd = nl + 1;
  }

  // 清空但保留容量：连续调用时复用全部容器的已分配内存。
  out.meta = ProblemMeta{};
  out.positions.clear();
  out.order.clear();
  out.moves.clear();
  rawScratch_.clear();

  // 预扫块内 N/M 行数，一次性预留容量，消除解析中途扩容。
  size_t nodeCount = 0, moveCount = 0;
  for (size_t scan = blockStart; scan < blockEnd;) {
    size_t nl = scan;
    while (nl < blockEnd && data_[nl] != '\n') ++nl;
    if (nl - scan >= 2 && data_[scan] == 'N' && data_[scan + 1] == '|')
      ++nodeCount;
    else if (nl - scan >= 2 && data_[scan] == 'M' && data_[scan + 1] == '|')
      ++moveCount;
    scan = nl + 1;
  }
  out.positions.reserve(nodeCount);
  out.order.reserve(nodeCount);
  rawScratch_.reserve(moveCount);
  NodeMap idMap(nodeCount + 1);

  auto internNode = [&](std::string_view id) -> uint32_t {
    bool inserted = false;
    uint32_t idx = idMap.upsert(
        id, static_cast<uint32_t>(out.positions.size()), out.positions,
        &inserted);
    if (inserted) out.positions.emplace_back();
    return idx;
  };

  size_t off = blockStart;
  while (off < blockEnd) {
    size_t nl = off;
    while (nl < blockEnd && data_[nl] != '\n') ++nl;
    Tokens t = tokenize(data_ + off, data_ + nl);
    off = nl + 1;
    std::string_view tag = t.tok[0];

    if (tag == "P") {
      out.meta.pid = t.tok[1];
      out.meta.difficulty = valueOf(t.tok[2]);
      out.meta.widthTier = valueOf(t.tok[3]);
      out.meta.depthTier = valueOf(t.tok[4]);
      out.meta.horizon = toU32(valueOf(t.tok[5]));
    } else if (tag == "N") {
      uint32_t idx = internNode(t.tok[1]);
      Position& pos = out.positions[idx];
      pos.id = t.tok[1];
      pos.enc = t.tok[2];
      pos.depth = toU32(t.tok[3]);
      pos.side = static_cast<uint8_t>(toU32(t.tok[4]));
      std::string_view kind = t.tok[5];
      if (kind == "normal") {
        pos.kind = Kind::Normal;
      } else {
        pos.kind = (kind == "cutoff") ? Kind::Cutoff : Kind::Terminal;
        pos.fixed = parseValue(t.tok[6]);
      }
    } else if (tag == "M") {
      rawScratch_.push_back(RawMoveRec{t.tok[1], t.tok[2], t.tok[3]});
    }
  }

  // 第二遍：前缀偏移归位着法，保持同一父节点下的语料顺序。
  resolvedScratch_.clear();
  resolvedScratch_.reserve(moveCount);
  for (const RawMoveRec& rm : rawScratch_) {
    uint32_t parent = idMap.find(rm.parent, out.positions);
    uint32_t child = idMap.find(rm.child, out.positions);
    if (parent == UINT32_MAX || child == UINT32_MAX)
      throw std::runtime_error("dangling move reference");
    resolvedScratch_.push_back(ResolvedRec{parent, child, rm.san});
    ++out.positions[parent].moveCount;
  }

  uint32_t cursor = 0;
  for (Position& pos : out.positions) {
    pos.moveBegin = cursor;
    cursor += pos.moveCount;
  }
  out.moves.resize(cursor);
  fillScratch_.clear();
  fillScratch_.assign(out.positions.size(), 0);
  for (const ResolvedRec& rm : resolvedScratch_) {
    Position& parent = out.positions[rm.parent];
    uint32_t slot = parent.moveBegin + fillScratch_[rm.parent];
    ++fillScratch_[rm.parent];
    Move& mv = out.moves[slot];
    mv.child = rm.child;
    mv.san = rm.san;
  }

  out.order.reserve(out.positions.size());
  for (uint32_t i = 0; i < out.positions.size(); ++i)
    out.order.push_back(i);
  return true;
}

}  // namespace egk
