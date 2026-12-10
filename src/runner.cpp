#include "birdstream/runner.hpp"

#include <algorithm>
#include <chrono>
#include <set>
#include <sstream>

#include "birdstream/protocol.hpp"
#include "birdstream/sinks.hpp"

namespace birdstream {

const char* toString(FeedMode mode) {
  switch (mode) {
    case FeedMode::Whole: return "whole";
    case FeedMode::ByteAtATime: return "byte_at_a_time";
    case FeedMode::MarkerSplit: return "marker_split";
    case FeedMode::Utf8Split: return "utf8_split";
    case FeedMode::EscapeSplit: return "escape_split";
    case FeedMode::FragmentBoundary: return "fragment_boundary";
    case FeedMode::Burst: return "burst";
    case FeedMode::Mixed: return "mixed";
  }
  return "unknown";
}

namespace {

struct Rng {
  std::uint64_t state;
  explicit Rng(std::uint64_t seed) : state(seed ? seed : 1) {}
  std::uint64_t next() {
    state ^= state << 13;
    state ^= state >> 7;
    state ^= state << 17;
    return state;
  }
  std::uint64_t between(std::uint64_t low, std::uint64_t high) {
    return low + next() % (high - low + 1);
  }
};

std::vector<std::size_t> dedup(std::set<std::size_t> cuts, std::size_t length) {
  std::vector<std::size_t> result;
  for (std::size_t cut : cuts) {
    if (cut > 0 && cut < length) result.push_back(cut);
  }
  return result;
}

std::vector<std::size_t> markerCuts(const std::string& bytes) {
  std::set<std::size_t> cuts;
  const std::vector<std::string> markers = {"BEGIN|", "END|", "CANCEL|"};
  for (const std::string& marker : markers) {
    std::size_t pos = 0;
    while ((pos = bytes.find(marker, pos)) != std::string::npos) {
      for (std::size_t k = 1; k < marker.size(); ++k) cuts.insert(pos + k);
      pos += marker.size();
    }
  }
  return dedup(cuts, bytes.size());
}

std::vector<std::size_t> utf8Cuts(const std::string& bytes) {
  std::set<std::size_t> cuts;
  for (std::size_t i = 0; i < bytes.size(); ++i) {
    unsigned char b = static_cast<unsigned char>(bytes[i]);
    if (b >= 0xC0) {  // 多字节序列首字节
      int length = (b >= 0xF0) ? 4 : (b >= 0xE0 ? 3 : 2);
      for (int k = 1; k < length && i + static_cast<std::size_t>(k) < bytes.size();
           ++k) {
        cuts.insert(i + k);
      }
    }
  }
  return dedup(cuts, bytes.size());
}

std::vector<std::size_t> escapeCuts(const std::string& bytes) {
  std::set<std::size_t> cuts;
  for (std::size_t i = 0; i + 1 < bytes.size(); ++i) {
    if (bytes[i] == '\\') cuts.insert(i + 1);  // 反斜杠与转义目标之间
  }
  return dedup(cuts, bytes.size());
}

std::vector<std::size_t> boundaryCuts(const std::string& bytes) {
  std::set<std::size_t> cuts;
  for (std::size_t i = 0; i < bytes.size(); ++i) {
    if (bytes[i] == '\n') cuts.insert(i + 1);  // 每个片段/控制行交界
  }
  return dedup(cuts, bytes.size());
}

std::vector<std::size_t> burstCuts(const std::string& bytes,
                                   std::uint64_t seed) {
  Rng rng(seed);
  std::vector<std::size_t> cuts;
  std::size_t pos = 0;
  while (pos < bytes.size()) {
    pos += static_cast<std::size_t>(rng.between(32 * 1024, 128 * 1024));
    if (pos < bytes.size()) cuts.push_back(pos);
  }
  return cuts;
}

std::vector<std::size_t> mixedCuts(const std::string& bytes,
                                   std::uint64_t seed) {
  Rng rng(seed);
  std::vector<std::size_t> cuts;
  std::size_t pos = 0;
  while (pos < bytes.size()) {
    if (rng.next() & 1U) {
      pos += 1;  // 逐字节
    } else {
      pos += static_cast<std::size_t>(rng.between(4096, 96 * 1024));  // 突发大块
    }
    if (pos < bytes.size()) cuts.push_back(pos);
  }
  return cuts;
}

std::vector<std::size_t> buildCuts(const std::string& bytes, FeedMode mode,
                                   std::uint64_t seed) {
  switch (mode) {
    case FeedMode::Whole: return {};
    case FeedMode::ByteAtATime: {
      std::vector<std::size_t> cuts;
      cuts.reserve(bytes.size() - 1);
      for (std::size_t i = 1; i < bytes.size(); ++i) cuts.push_back(i);
      return cuts;
    }
    case FeedMode::MarkerSplit: return markerCuts(bytes);
    case FeedMode::Utf8Split: return utf8Cuts(bytes);
    case FeedMode::EscapeSplit: return escapeCuts(bytes);
    case FeedMode::FragmentBoundary: return boundaryCuts(bytes);
    case FeedMode::Burst: return burstCuts(bytes, seed);
    case FeedMode::Mixed: return mixedCuts(bytes, seed);
  }
  return {};
}

}  // namespace

double FeedResult::throughputMiBs() const {
  if (elapsedMs <= 0.0) return 0.0;
  double mebibytes = static_cast<double>(stats.totalBytes) / (1024.0 * 1024.0);
  return mebibytes / (elapsedMs / 1000.0);
}

FeedResult runStream(const std::string& bytes, FeedMode mode,
                     std::uint64_t seed) {
  FeedResult result;
  CollectingSink collector;
  StreamParser parser([&](const CallRecord& record) { collector(record); });

  std::vector<std::size_t> cuts = buildCuts(bytes, mode, seed);
  std::chrono::duration<double, std::micro> total{0};
  std::size_t previous = 0;

  auto deliver = [&](std::size_t begin, std::size_t end) {
    if (end <= begin) return;
    std::size_t before = collector.records.size();
    auto start = std::chrono::steady_clock::now();
    parser.feed(bytes.data() + begin, end - begin);
    auto stop = std::chrono::steady_clock::now();
    double micros =
        std::chrono::duration_cast<std::chrono::microseconds>(stop - start)
            .count();
    total += std::chrono::duration<double, std::micro>(micros);
    std::size_t closed = collector.records.size() - before;
    if (closed > 0) {
      double perCall = micros / static_cast<double>(closed);
      for (std::size_t i = 0; i < closed; ++i) {
        result.confirmationLatencyUs.push_back(perCall);
      }
    }
  };

  for (std::size_t cut : cuts) {
    deliver(previous, cut);
    previous = cut;
  }
  deliver(previous, bytes.size());

  std::size_t before = collector.records.size();
  auto start = std::chrono::steady_clock::now();
  parser.finish();
  auto stop = std::chrono::steady_clock::now();
  double micros =
      std::chrono::duration_cast<std::chrono::microseconds>(stop - start)
          .count();
  total += std::chrono::duration<double, std::micro>(micros);
  std::size_t closed = collector.records.size() - before;
  for (std::size_t i = 0; i < closed; ++i) {
    result.confirmationLatencyUs.push_back(micros / std::max<double>(closed, 1));
  }

  result.records = std::move(collector.records);
  result.stats = parser.stats();
  result.elapsedMs = total.count() / 1000.0;
  return result;
}

namespace {

void mismatch(std::vector<Mismatch>& out, const std::string& field,
              std::size_t index, const std::string& expected,
              const std::string& actual) {
  std::ostringstream msg;
  msg << "call[" << index << "] " << field << " expected='" << expected
      << "' actual='" << actual << "'";
  out.push_back({msg.str()});
}

}  // namespace

std::vector<Mismatch> compareRuns(const FeedResult& reference,
                                  const FeedResult& actual) {
  std::vector<Mismatch> mismatches;
  if (reference.records.size() != actual.records.size()) {
    std::ostringstream msg;
    msg << "record count reference=" << reference.records.size()
        << " actual=" << actual.records.size();
    mismatches.push_back({msg.str()});
    return mismatches;
  }
  for (std::size_t i = 0; i < reference.records.size(); ++i) {
    const CallRecord& expected = reference.records[i];
    const CallRecord& got = actual.records[i];
    if (expected.callId != got.callId)
      mismatch(mismatches, "call_id", i, expected.callId, got.callId);
    if (expected.seq != got.seq)
      mismatch(mismatches, "seq", i, std::to_string(expected.seq),
               std::to_string(got.seq));
    if (expected.state != got.state)
      mismatch(mismatches, "state", i, toString(expected.state),
               toString(got.state));
    if (expected.verdict != got.verdict)
      mismatch(mismatches, "verdict", i, toString(expected.verdict),
               toString(got.verdict));
    if (expected.reason != got.reason)
      mismatch(mismatches, "reason", i, toString(expected.reason),
               toString(got.reason));
    if (expected.params != got.params)
      mismatch(mismatches, "params", i, "map", "map");
    if (expected.missingParams != got.missingParams)
      mismatch(mismatches, "missing", i, "list", "list");
    if (expected.beginOffset != got.beginOffset)
      mismatch(mismatches, "begin_offset", i,
               std::to_string(expected.beginOffset),
               std::to_string(got.beginOffset));
    if (expected.terminalOffset != got.terminalOffset)
      mismatch(mismatches, "terminal_offset", i,
               std::to_string(expected.terminalOffset),
               std::to_string(got.terminalOffset));
    if (expected.fragments.size() != got.fragments.size()) {
      mismatch(mismatches, "fragment_count", i,
               std::to_string(expected.fragments.size()),
               std::to_string(got.fragments.size()));
      continue;
    }
    for (std::size_t j = 0; j < expected.fragments.size(); ++j) {
      const FragmentRecord& a = expected.fragments[j];
      const FragmentRecord& b = got.fragments[j];
      if (a.paramName != b.paramName || a.assembled != b.assembled ||
          a.malformed != b.malformed || a.byteBegin != b.byteBegin ||
          a.byteEnd != b.byteEnd || a.crcExpected != b.crcExpected ||
          a.crcActual != b.crcActual) {
        std::ostringstream msg;
        msg << "call[" << i << "] fragment[" << j << "] mismatch";
        mismatches.push_back({msg.str()});
      }
    }
  }
  const ParserStats& a = reference.stats;
  const ParserStats& b = actual.stats;
  if (a.totalBytes != b.totalBytes || a.totalCalls != b.totalCalls ||
      a.totalFragments != b.totalFragments ||
      a.malformedFragments != b.malformedFragments ||
      a.writableCalls != b.writableCalls || a.resendCalls != b.resendCalls ||
      a.cancelledCalls != b.cancelledCalls ||
      a.truncatedCalls != b.truncatedCalls) {
    mismatches.push_back({"stats counters differ"});
  }
  return mismatches;
}

}  // namespace birdstream
