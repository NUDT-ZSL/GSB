#include "egk/binary.hpp"

#include <fcntl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>

#include <cstring>
#include <stdexcept>
#include <unordered_map>

#include <sys/mman.h>

namespace egk {
namespace {

constexpr char kMagic[4] = {'E', 'G', 'K', 'B'};
constexpr uint32_t kVersion = 1;

class StringTable {
 public:
  BinStr add(std::string_view s) {
    auto it = index_.find(std::string(s));
    if (it != index_.end()) return it->second;
    BinStr rec{static_cast<uint32_t>(bytes_.size()),
               static_cast<uint16_t>(s.size()), 0};
    bytes_.append(s.data(), s.size());
    bytes_.push_back('\0');
    index_.emplace(std::string(s), rec);
    return rec;
  }
  const std::string& bytes() const noexcept { return bytes_; }

 private:
  std::string bytes_;
  std::unordered_map<std::string, BinStr> index_;
};

void w32(std::string& out, uint32_t v) {
  out.append(reinterpret_cast<const char*>(&v), 4);
}
void w64(std::string& out, uint64_t v) {
  out.append(reinterpret_cast<const char*>(&v), 8);
}
void wStr(std::string& out, const BinStr& s) {
  w32(out, s.off);
  uint16_t len = s.len;
  uint16_t pad = 0;
  out.append(reinterpret_cast<const char*>(&len), 2);
  out.append(reinterpret_cast<const char*>(&pad), 2);
}

}  // namespace

bool compileCorpus(const std::string& textPath, const std::string& binPath) {
  CorpusReader reader(textPath);
  std::vector<uint64_t> recordOffsets;
  std::string body;
  StringTable table;
  uint32_t problemCount = 0;
  uint64_t totalNodes = 0, totalMoves = 0;

  Problem p;
  while (reader.next(p)) {
    recordOffsets.push_back(body.size());
    w32(body, static_cast<uint32_t>(p.positions.size()));
    w32(body, static_cast<uint32_t>(p.moves.size()));
    w32(body, p.meta.horizon);
    w32(body, 0);
    wStr(body, table.add(p.pid()));
    wStr(body, table.add(p.difficulty()));
    wStr(body, table.add(p.widthTier()));
    wStr(body, table.add(p.depthTier()));

    for (const Position& pos : p.positions) {
      BinNode rec{};
      rec.id = table.add(pos.id);
      rec.enc = table.add(pos.enc);
      rec.depth = pos.depth;
      rec.side = pos.side;
      rec.kind = static_cast<uint8_t>(pos.kind);
      rec.fixed = static_cast<uint8_t>(pos.fixed);
      rec.moveBegin = pos.moveBegin;
      rec.moveCount = pos.moveCount;
      body.append(reinterpret_cast<const char*>(&rec), sizeof(rec));
      ++totalNodes;
    }
    for (const Move& mv : p.moves) {
      BinMove rec{};
      rec.san = table.add(mv.san);
      rec.child = mv.child;
      body.append(reinterpret_cast<const char*>(&rec), sizeof(rec));
      ++totalMoves;
    }
    ++problemCount;
  }

  std::string out;
  out.reserve(32 + table.bytes().size() + body.size());
  out.append(kMagic, 4);
  w32(out, kVersion);
  w32(out, problemCount);
  w32(out, 0);
  w64(out, static_cast<uint64_t>(table.bytes().size()));
  out.append(table.bytes());
  out.append(body);

  int fd = ::open(binPath.c_str(), O_WRONLY | O_CREAT | O_TRUNC, 0644);
  if (fd < 0) throw std::runtime_error("cannot write binary: " + binPath);
  size_t written = 0;
  while (written < out.size()) {
    ssize_t w = ::write(fd, out.data() + written, out.size() - written);
    if (w <= 0) {
      ::close(fd);
      throw std::runtime_error("binary write failed");
    }
    written += static_cast<size_t>(w);
  }
  ::close(fd);
  return true;
}

BinCorpus::BinCorpus(const std::string& binPath) {
  fd_ = ::open(binPath.c_str(), O_RDONLY);
  if (fd_ < 0) throw std::runtime_error("cannot open binary: " + binPath);
  struct stat st {};
  if (::fstat(fd_, &st) != 0) throw std::runtime_error("fstat failed");
  length_ = static_cast<size_t>(st.st_size);
  void* m = ::mmap(nullptr, length_, PROT_READ, MAP_PRIVATE, fd_, 0);
  if (m == MAP_FAILED) throw std::runtime_error("mmap failed");
  data_ = static_cast<char*>(m);

  if (length_ < sizeof(BinHeader) ||
      std::memcmp(data_, kMagic, 4) != 0)
    throw std::runtime_error("bad binary magic");
  const auto* hdr = reinterpret_cast<const BinHeader*>(data_);
  strTableLen_ = hdr->stringTableLen;
  strTable_ = data_ + sizeof(BinHeader);

  const char* cursor = strTable_ + strTableLen_;
  const char* end = data_ + length_;
  entries_.reserve(hdr->problemCount);
  for (uint32_t i = 0; i < hdr->problemCount; ++i) {
    uint64_t recordOffset = static_cast<uint64_t>(cursor - data_);
    if (cursor + 16 > end) throw std::runtime_error("truncated record");
    uint32_t nodeCount, moveCount;
    std::memcpy(&nodeCount, cursor, 4);
    std::memcpy(&moveCount, cursor + 4, 4);
    // pid 位于固定 16 字节记录头之后的第一个 BinStr。
    const char* pidRec = cursor + 16;
    BinStr ps;
    std::memcpy(&ps, pidRec, sizeof(ps));
    Entry e;
    e.pid.assign(strTable_ + ps.off, ps.len);
    e.recordOffset = recordOffset;
    entries_.push_back(std::move(e));
    totalNodes_ += nodeCount;
    totalMoves_ += moveCount;
    cursor += 16 + 4 * sizeof(BinStr) +
              static_cast<size_t>(nodeCount) * sizeof(BinNode) +
              static_cast<size_t>(moveCount) * sizeof(BinMove);
  }
}

BinCorpus::~BinCorpus() {
  if (data_) ::munmap(data_, length_);
  if (fd_ >= 0) ::close(fd_);
}

void BinCorpus::releaseBefore(uint64_t recordOffset) const {
  if (!data_ || recordOffset == 0) return;
  const long pageSize = ::sysconf(_SC_PAGESIZE);
  auto base = reinterpret_cast<uintptr_t>(data_);
  uintptr_t start = (base) & ~static_cast<uintptr_t>(pageSize - 1);
  uintptr_t end = (base + recordOffset) &
                  ~static_cast<uintptr_t>(pageSize - 1);
  if (end <= start) return;
  ::madvise(reinterpret_cast<void*>(start),
            static_cast<size_t>(end - start), MADV_DONTNEED);
}

void BinCorpus::releaseAll() const {
  if (!data_ || length_ == 0) return;
  const long pageSize = ::sysconf(_SC_PAGESIZE);
  auto base = reinterpret_cast<uintptr_t>(data_);
  uintptr_t start = base & ~static_cast<uintptr_t>(pageSize - 1);
  uintptr_t end =
      (base + length_ + pageSize - 1) & ~static_cast<uintptr_t>(pageSize - 1);
  ::madvise(reinterpret_cast<void*>(start),
            static_cast<size_t>(end - start), MADV_DONTNEED);
}

void BinCorpus::materialize(size_t idx, Problem& out) const {
  const char* cursor = data_ + entries_[idx].recordOffset;
  uint32_t nodeCount, moveCount, horizon;
  std::memcpy(&nodeCount, cursor, 4);
  std::memcpy(&moveCount, cursor + 4, 4);
  std::memcpy(&horizon, cursor + 8, 4);
  cursor += 16;

  auto readStr = [&](const char* p) {
    BinStr rec;
    std::memcpy(&rec, p, sizeof(rec));
    return std::string_view(strTable_ + rec.off, rec.len);
  };
  out.meta.pid = readStr(cursor);
  out.meta.difficulty = readStr(cursor + sizeof(BinStr));
  out.meta.widthTier = readStr(cursor + 2 * sizeof(BinStr));
  out.meta.depthTier = readStr(cursor + 3 * sizeof(BinStr));
  out.meta.horizon = horizon;
  cursor += 4 * sizeof(BinStr);

  out.positions.clear();
  out.order.clear();
  out.moves.clear();
  out.positions.reserve(nodeCount);
  out.order.reserve(nodeCount);
  out.moves.reserve(moveCount);

  for (uint32_t i = 0; i < nodeCount; ++i) {
    BinNode rec;
    std::memcpy(&rec, cursor, sizeof(rec));
    cursor += sizeof(rec);
    Position pos;
    pos.id = std::string_view(strTable_ + rec.id.off, rec.id.len);
    pos.enc = std::string_view(strTable_ + rec.enc.off, rec.enc.len);
    pos.depth = rec.depth;
    pos.side = rec.side;
    pos.kind = static_cast<Kind>(rec.kind);
    pos.fixed = static_cast<Value>(rec.fixed);
    pos.moveBegin = rec.moveBegin;
    pos.moveCount = rec.moveCount;
    out.positions.push_back(pos);
    out.order.push_back(i);
  }
  for (uint32_t i = 0; i < moveCount; ++i) {
    BinMove rec;
    std::memcpy(&rec, cursor, sizeof(rec));
    cursor += sizeof(rec);
    Move mv;
    mv.san = std::string_view(strTable_ + rec.san.off, rec.san.len);
    mv.child = rec.child;
    out.moves.push_back(mv);
  }
}

}  // namespace egk
