// Conformance and boundary test driver.
//
// Subcommands:
//   unit                 Built-in tests (codec roundtrip, exhaustive every-byte
//                        two-chunk split, exact field-boundary cuts, empty/single
//                        streams, kernel semantics, legacy defect reproduction).
//   dump-chunks          Feed frames.bin through FastFrameKernel using a chosen
//                        chunk schedule and write a query-path TSV dump:
//                          --mode whole
//                          --mode frames  --param <frames per chunk>
//                          --mode bytes   --param <bytes per chunk>
//                          --mode boundary (cuts at header/category/batch/
//                                           spectrum/note/frame edges)
//                          --mode random  --param <max chunk bytes> --seed S
//   legacy-dump          Run the legacy fixed-chunk processor and dump its
//                        (defective) attribution for defect-counting evidence.
#include <algorithm>
#include <cstdint>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <map>
#include <set>
#include <sstream>
#include <string>
#include <vector>

#include "gsb/attribution.hpp"
#include "gsb/baseline_kernel.hpp"
#include "gsb/frame_kernel.hpp"
#include "gsb/format.hpp"

namespace {

int g_failures = 0;
int g_checks = 0;

void Check(bool condition, const std::string& message) {
  ++g_checks;
  if (!condition) {
    ++g_failures;
    std::cerr << "CHECK_FAIL: " << message << '\n';
  }
}

struct TestRng {
  uint64_t state;
  explicit TestRng(uint64_t seed) : state(seed) {}
  uint64_t Next() {
    uint64_t z = (state += 0x9e3779b97f4a7c15ULL);
    z = (z ^ (z >> 30)) * 0xbf58476d1ce4e5b9ULL;
    z = (z ^ (z >> 27)) * 0x94d049bb133111ebULL;
    return z ^ (z >> 31);
  }
  uint64_t Uniform(uint64_t bound) { return bound ? Next() % bound : 0; }
};

struct ExpectedFrame {
  gsb::AttributionRecord record;
  std::vector<uint8_t> bytes;
};

ExpectedFrame MakeExpected(uint32_t seq, uint32_t offset, std::string category,
                          std::string batch, std::string spectrum, std::string note,
                          uint64_t ts, int32_t weight) {
  gsb::fmt::FrameSpec spec;
  spec.seq = seq;
  spec.category = category;
  spec.batch = batch;
  spec.spectrum = spectrum;
  spec.note = note;
  spec.timestamp_ns = ts;
  spec.weight_g = weight;
  ExpectedFrame ef;
  ef.bytes = gsb::fmt::EncodeFrame(spec);
  ef.record.seq = seq;
  ef.record.offset = offset;
  ef.record.frame_len = static_cast<uint32_t>(ef.bytes.size());
  ef.record.category = std::move(category);
  ef.record.batch = std::move(batch);
  ef.record.spectrum = std::move(spectrum);
  ef.record.note = std::move(note);
  ef.record.timestamp_ns = ts;
  ef.record.weight_g = weight;
  return ef;
}

bool RecordsEqual(const gsb::AttributionRecord& got, const gsb::AttributionRecord& want,
                  std::string* detail = nullptr) {
  auto fail = [&](const std::string& field) {
    if (detail) {
      std::ostringstream oss;
      oss << "seq=" << want.seq << " field=" << field << " got='";
      for (unsigned char c : got.note) oss << static_cast<char>(c);
      oss << "' want-note-hex=" << gsb::HexEncode(want.note);
      *detail = oss.str();
    }
    return false;
  };
  if (got.seq != want.seq) return fail("seq");
  if (got.offset != want.offset) return fail("offset");
  if (got.frame_len != want.frame_len) return fail("frame_len");
  if (got.category != want.category) return fail("category");
  if (got.batch != want.batch) return fail("batch");
  if (got.spectrum != want.spectrum) return fail("spectrum");
  if (got.note != want.note) return fail("note");
  if (got.timestamp_ns != want.timestamp_ns) return fail("timestamp");
  if (got.weight_g != want.weight_g) return fail("weight");
  return true;
}

// Runs a framer over the stream split into exactly two chunks at `cut` and
// returns decoded records in emission order.
std::vector<gsb::AttributionRecord> FrameTwoChunks(const std::vector<uint8_t>& stream,
                                                   size_t cut) {
  gsb::FrameFramer framer;
  std::vector<gsb::AttributionRecord> out;
  uint32_t logical_offset = 0;
  auto cb = [&](const gsb::FrameFramer::FrameView& view) {
    gsb::AttributionRecord r;
    r.seq = view.layout.seq;
    r.offset = logical_offset;
    logical_offset += static_cast<uint32_t>(view.length);
    r.frame_len = static_cast<uint32_t>(view.length);
    r.category = std::string(view.Category());
    r.batch = std::string(view.Batch());
    r.spectrum = std::string(view.Spectrum());
    r.note = std::string(view.Note());
    r.timestamp_ns = view.layout.timestamp_ns;
    r.weight_g = view.layout.weight_g;
    out.push_back(std::move(r));
  };
  framer.Feed(stream.data(), cut, cb);
  framer.Feed(stream.data() + cut, stream.size() - cut, cb);
  framer.Finish();
  return out;
}

void TestCodecRoundtrip() {
  TestRng rng(12345);
  for (int iter = 0; iter < 200; ++iter) {
    std::string cat(1 + rng.Uniform(16), 'C');
    std::string batch(1 + rng.Uniform(32), 'B');
    std::string spec(rng.Uniform(33), 'S');
    std::string note(rng.Uniform(400), 'N');
    const uint32_t seq = static_cast<uint32_t>(iter);
    const uint64_t ts = 1796774400000000000ULL + iter * 1666666ULL;
    const int32_t weight = static_cast<int32_t>(rng.Uniform(80000));
    gsb::fmt::FrameSpec spec_in;
    spec_in.seq = seq;
    spec_in.category = cat;
    spec_in.batch = batch;
    spec_in.spectrum = spec;
    spec_in.note = note;
    spec_in.timestamp_ns = ts;
    spec_in.weight_g = weight;
    std::vector<uint8_t> frame = gsb::fmt::EncodeFrame(spec_in);

    gsb::fmt::FrameLayout layout;
    Check(gsb::fmt::ParseHeader(frame.data(), frame.size(), layout),
          "codec roundtrip parse failed iter=" + std::to_string(iter));
    Check(layout.total_len == frame.size(), "total_len mismatch");
    Check(layout.seq == seq, "seq mismatch");
    Check(layout.Category(frame.data()) == cat, "category roundtrip");
    Check(layout.Batch(frame.data()) == batch, "batch roundtrip");
    Check(layout.Spectrum(frame.data()) == spec, "spectrum roundtrip");
    Check(layout.Note(frame.data()) == note, "note roundtrip");
    Check(layout.timestamp_ns == ts, "ts roundtrip");
    Check(layout.weight_g == weight, "weight roundtrip");
  }
}

void TestExhaustiveSplits() {
  // Five frames with deliberately heterogeneous field lengths, including an
  // empty note and a note containing NUL/high bytes.
  std::vector<ExpectedFrame> expected;
  std::vector<uint8_t> stream;
  uint32_t offset = 0;
  expected.push_back(MakeExpected(0, offset, "PET", "B0001", "PASS", "",
                                  1796774400000000000ULL, 12345));
  offset += expected.back().bytes.size();
  expected.push_back(MakeExpected(1, offset, "HDPE", "B0002", "SIG-A",
                                  "line one | remark with spaces",
                                  1796774401666666000ULL, 80000));
  offset += expected.back().bytes.size();
  std::string weird_note;
  weird_note.push_back('A');
  weird_note.push_back('\0');
  weird_note.push_back('\x80');
  weird_note += "trailing";
  expected.push_back(MakeExpected(2, offset, "PP", "B0001", "NIR-7", weird_note,
                                  1796774403333332000ULL, 1));
  offset += expected.back().bytes.size();
  expected.push_back(MakeExpected(3, offset, "PC", "B0003", "REJ",
                                  std::string(300, 'Z'),
                                  1796774405000000000ULL, 4242));
  offset += expected.back().bytes.size();
  expected.push_back(MakeExpected(4, offset, "ALU", "B0002", "QC-OK",
                                  "final remark; end-of-stream",
                                  1796774406666666000ULL, 79999));
  offset += expected.back().bytes.size();
  for (const auto& ef : expected) stream.insert(stream.end(), ef.bytes.begin(), ef.bytes.end());
  Check(offset == stream.size(), "test stream offset bookkeeping");

  for (size_t cut = 0; cut <= stream.size(); ++cut) {
    std::vector<gsb::AttributionRecord> got = FrameTwoChunks(stream, cut);
    Check(got.size() == expected.size(),
          "exhaustive split cut=" + std::to_string(cut) + " frame count " +
              std::to_string(got.size()));
    if (got.size() != expected.size()) continue;
    for (size_t i = 0; i < expected.size(); ++i) {
      std::string detail;
      const bool equal = RecordsEqual(got[i], expected[i].record, &detail);
      Check(equal, "exhaustive split cut=" + std::to_string(cut) + " frame=" +
                       std::to_string(i) + " " + detail);
    }
  }
}

void TestExactBoundaryCuts() {
  // One frame; feed chunks whose cut points sit exactly at the header end
  // (category start), category/batch boundary, batch/spectrum boundary,
  // spectrum/note boundary and frame end.
  std::string note(120, 'Q');
  note.replace(10, 4, std::string("\x00\x01\xfe\xff", 4));
  ExpectedFrame ef = MakeExpected(7, 0, "LDPE", "B0042", "FLUOR", note,
                                  1796774409000000000ULL, 55555);
  const std::vector<uint8_t>& f = ef.bytes;
  gsb::fmt::FrameLayout layout;
  Check(gsb::fmt::ParseHeader(f.data(), f.size(), layout), "boundary frame parse");

  std::vector<size_t> cuts = {0,
                              gsb::fmt::kHeaderLen,
                              layout.BatchOffset(),    // category end / batch start
                              layout.SpectrumOffset(),  // batch end / spectrum start
                              layout.NoteOffset(),      // spectrum end / note start
                              layout.PayloadEnd()};     // frame end
  std::sort(cuts.begin(), cuts.end());
  cuts.erase(std::unique(cuts.begin(), cuts.end()), cuts.end());

  gsb::FrameFramer framer;
  std::vector<gsb::AttributionRecord> got;
  auto cb = [&](const gsb::FrameFramer::FrameView& view) {
    gsb::AttributionRecord r;
    r.seq = view.layout.seq;
    r.frame_len = static_cast<uint32_t>(view.length);
    r.category = std::string(view.Category());
    r.batch = std::string(view.Batch());
    r.spectrum = std::string(view.Spectrum());
    r.note = std::string(view.Note());
    r.timestamp_ns = view.layout.timestamp_ns;
    r.weight_g = view.layout.weight_g;
    got.push_back(std::move(r));
  };
  for (size_t i = 0; i + 1 < cuts.size(); ++i) {
    framer.Feed(f.data() + cuts[i], cuts[i + 1] - cuts[i], cb);
  }
  framer.Finish();
  Check(got.size() == 1, "boundary schedule must emit exactly one frame");
  if (!got.empty()) {
    std::string detail;
    const bool equal = RecordsEqual(got[0], ef.record, &detail);
    Check(equal, "exact boundary fields: " + detail);
    Check(got[0].note == note, "boundary note zero truncation");
    Check(got[0].note.size() == 120, "boundary note length preserved");
    Check(got[0].note.compare(10, 4, std::string("\x00\x01\xfe\xff", 4)) == 0,
          "boundary note embedded binary bytes preserved");
  }
}

void TestEmptyAndSingle() {
  // Empty stream through block and streaming paths.
  {
    gsb::FastFrameKernel kernel;
    kernel.LoadBlock({});
    Check(kernel.frame_count() == 0, "empty block frame count");
    Check(kernel.CategorySummaries().empty(), "empty summary");
    Check(kernel.Query("PET", "B0001").empty(), "empty query");
    Check(kernel.SeqChecksum() == 0xcbf29ce484222325ULL, "empty checksum basis");
  }
  {
    gsb::FastFrameKernel kernel;
    kernel.FeedChunk(nullptr, 0);
    kernel.FinishStream();
    Check(kernel.frame_count() == 0, "empty stream feed frame count");
  }
  // Single frame, one-byte chunks.
  ExpectedFrame single = MakeExpected(0, 0, "PET", "B0001", "PASS", "solo note",
                                      123ULL, 999);
  gsb::FastFrameKernel kernel;
  for (size_t i = 0; i < single.bytes.size(); ++i) {
    kernel.FeedChunk(single.bytes.data() + i, 1);
  }
  kernel.FinishStream();
  Check(kernel.frame_count() == 1, "single frame count");
  std::vector<std::pair<std::string, std::string>> keys = {{"PET", "B0001"}};
  std::vector<gsb::AttributionRecord> all = gsb::CollectQueryRecords(kernel, keys);
  Check(all.size() == 1, "single query record");
  if (!all.empty()) {
    std::string detail;
    const bool equal = RecordsEqual(all[0], single.record, &detail);
    Check(equal, "single frame: " + detail);
  }
  auto summary = kernel.CategorySummaries();
  Check(summary.size() == 1 && summary[0].frame_count == 1 &&
            summary[0].weight_g_sum == 999,
        "single summary");
}

void TestKernelIndexAndSummary() {
  std::vector<ExpectedFrame> expected;
  std::vector<uint8_t> stream;
  uint32_t offset = 0;
  struct Key { std::string cat, batch; };
  std::vector<Key> keys;
  for (int i = 0; i < 40; ++i) {
    const char* cats[] = {"PET", "HDPE", "PP", "PVC"};
    std::string cat = cats[i % 4];
    std::string batch = "B000" + std::to_string((i % 3) + 1);
    std::string note = "remark-" + std::to_string(i);
    ExpectedFrame ef =
        MakeExpected(static_cast<uint32_t>(i), offset, cat, batch, "PASS", note,
                      1000ULL + i, static_cast<int32_t>(1000 + i));
    expected.push_back(ef);
    stream.insert(stream.end(), ef.bytes.begin(), ef.bytes.end());
    offset += ef.bytes.size();
    if (std::find_if(keys.begin(), keys.end(), [&](const Key& k) {
          return k.cat == cat && k.batch == batch;
        }) == keys.end())
      keys.push_back({cat, batch});
  }

  // Feed in irregular chunks through the streaming API.
  gsb::FastFrameKernel kernel;
  size_t pos = 0;
  TestRng rng(999);
  while (pos < stream.size()) {
    size_t step = 1 + rng.Uniform(17);
    size_t end = std::min(stream.size(), pos + step);
    kernel.FeedChunk(stream.data() + pos, end - pos);
    pos = end;
  }
  kernel.FinishStream();
  Check(kernel.frame_count() == 40, "indexed frame count");

  std::vector<std::pair<std::string, std::string>> key_pairs;
  for (const auto& k : keys) key_pairs.emplace_back(k.cat, k.batch);
  std::vector<gsb::AttributionRecord> all = gsb::CollectQueryRecords(kernel, key_pairs);
  std::sort(all.begin(), all.end(), [](const auto& a, const auto& b) {
    return a.seq < b.seq;
  });
  Check(all.size() == expected.size(), "collect all via query keys");
  for (size_t i = 0; i < expected.size() && i < all.size(); ++i) {
    std::string detail;
    const bool equal = RecordsEqual(all[i], expected[i].record, &detail);
    Check(equal, "index query frame " + std::to_string(i) + " " + detail);
  }

  // Category summary against independent aggregation.
  std::map<std::string, std::pair<uint64_t, int64_t>> agg;
  for (const auto& ef : expected) {
    auto& a = agg[ef.record.category];
    a.first += 1;
    a.second += ef.record.weight_g;
  }
  auto summary = kernel.CategorySummaries();
  Check(summary.size() == agg.size(), "summary category count");
  for (const auto& s : summary) {
    auto it = agg.find(s.category);
    Check(it != agg.end(), "summary category present: " + s.category);
    if (it != agg.end()) {
      Check(s.frame_count == it->second.first, "summary count " + s.category);
      Check(s.weight_g_sum == it->second.second, "summary weight " + s.category);
    }
  }
  Check(kernel.Query("NOPE", "B9999").empty(), "missing combo empty");
}

void TestLegacyDefectReproduction() {
  // Build a stream whose frames are mostly longer than the fixed 64-byte
  // legacy chunk, so boundaries routinely fall inside frames.
  std::vector<ExpectedFrame> expected;
  std::vector<uint8_t> stream;
  uint32_t offset = 0;
  TestRng rng(20261209);
  for (int i = 0; i < 24; ++i) {
    const char* cats[] = {"PET", "HDPE", "PP", "LDPE", "PVC"};
    std::string cat = cats[rng.Uniform(5)];
    std::string batch = "B000" + std::to_string(1 + rng.Uniform(4));
    std::string spec = "SIG-A";
    uint32_t note_len = rng.Uniform(140);  // 0..139
    std::string note;
    note.resize(note_len);
    for (char& c : note) c = static_cast<char>('A' + rng.Uniform(26));
    ExpectedFrame ef = MakeExpected(static_cast<uint32_t>(i), offset, cat, batch, spec,
                                    note, 1000 + i, static_cast<int32_t>(100 + i));
    expected.push_back(ef);
    stream.insert(stream.end(), ef.bytes.begin(), ef.bytes.end());
    offset += ef.bytes.size();
  }

  constexpr size_t kChunk = 64;
  gsb::LegacyChunkStats stats;
  std::vector<gsb::AttributionRecord> legacy =
      gsb::LegacyProcessFixedChunks(stream, kChunk, &stats);

  std::map<uint32_t, const gsb::AttributionRecord*> legacy_by_seq;
  for (const auto& r : legacy) legacy_by_seq[r.seq] = &r;
  uint64_t legacy_mismatch = 0;
  uint64_t legacy_missing = 0;
  for (const auto& ef : expected) {
    auto it = legacy_by_seq.find(ef.record.seq);
    if (it == legacy_by_seq.end()) {
      ++legacy_missing;
      continue;
    }
    std::string detail;
    if (!RecordsEqual(*it->second, ef.record, &detail)) ++legacy_mismatch;
  }
  Check(stats.truncated_records + stats.dropped_trailing_headers > 0,
        "legacy path must exhibit boundary damage (stats)");
  Check(legacy_mismatch + legacy_missing > 0,
        "legacy path must produce mis-attributed/missing frames, got mismatch=" +
            std::to_string(legacy_mismatch) + " missing=" + std::to_string(legacy_missing));
  std::cout << "LEGACY_DEFECTS repro: emitted=" << stats.frames_emitted
            << " truncated=" << stats.truncated_records
            << " dropped_headers=" << stats.dropped_trailing_headers
            << " mismatch=" << legacy_mismatch << " missing=" << legacy_missing << '\n';

  // The new kernel fed the exact same chunks must be perfect.
  gsb::FastFrameKernel kernel;
  for (size_t base = 0; base < stream.size(); base += kChunk) {
    size_t len = std::min(kChunk, stream.size() - base);
    kernel.FeedChunk(stream.data() + base, len);
  }
  kernel.FinishStream();
  Check(kernel.frame_count() == expected.size(), "new kernel recovers all frames");
  std::vector<std::pair<std::string, std::string>> keys;
  std::set<std::pair<std::string, std::string>> kset;
  for (const auto& ef : expected) kset.emplace(ef.record.category, ef.record.batch);
  for (const auto& k : kset) keys.push_back(k);
  std::vector<gsb::AttributionRecord> all = gsb::CollectQueryRecords(kernel, keys);
  std::sort(all.begin(), all.end(), [](const auto& a, const auto& b) {
    return a.seq < b.seq;
  });
  uint64_t fast_bad = 0;
  for (size_t i = 0; i < expected.size(); ++i) {
    std::string detail;
    const bool equal = i < all.size() && RecordsEqual(all[i], expected[i].record, &detail);
    if (!equal) {
      ++fast_bad;
      std::cerr << "FAST_BAD " << detail << '\n';
    }
  }
  Check(fast_bad == 0, "new kernel zero boundary defects on same chunks");
}

int RunUnit() {
  TestCodecRoundtrip();
  TestExhaustiveSplits();
  TestExactBoundaryCuts();
  TestEmptyAndSingle();
  TestKernelIndexAndSummary();
  TestLegacyDefectReproduction();
  std::cout << "UNIT_TESTS " << (g_failures == 0 ? "OK" : "FAILED")
            << " checks=" << g_checks << " failures=" << g_failures << '\n';
  return g_failures == 0 ? 0 : 1;
}

std::vector<std::pair<size_t, size_t>> BuildRanges(const std::vector<uint8_t>& data,
                                                   const std::string& mode,
                                                   long long param, uint64_t seed) {
  std::vector<std::pair<size_t, size_t>> ranges;
  const size_t n = data.size();
  if (mode == "whole") {
    if (n > 0) ranges.emplace_back(0, n);
    return ranges;
  }
  if (mode == "bytes" || mode == "random") {
    const size_t step_max = mode == "bytes" ? static_cast<size_t>(param)
                                            : static_cast<size_t>(param > 0 ? param : 4096);
    if (mode == "bytes") {
      for (size_t pos = 0; pos < n; pos += step_max)
        ranges.emplace_back(pos, std::min(n, pos + step_max) - pos);
    } else {
      TestRng rng(seed);
      size_t pos = 0;
      while (pos < n) {
        size_t step = 1 + rng.Uniform(step_max);
        size_t end = std::min(n, pos + step);
        ranges.emplace_back(pos, end - pos);
        pos = end;
      }
    }
    return ranges;
  }
  if (mode == "frames") {
    const size_t per = static_cast<size_t>(param > 0 ? param : 1);
    std::vector<size_t> frame_ends;
    size_t pos = 0;
    while (data.size() - pos >= gsb::fmt::kHeaderLen) {
      gsb::fmt::FrameLayout layout;
      if (!gsb::fmt::ParseHeader(data.data() + pos, data.size() - pos, layout))
        throw std::runtime_error("frames mode: bad header at " + std::to_string(pos));
      if (data.size() - pos < layout.total_len)
        throw std::runtime_error("frames mode: truncated frame");
      pos += layout.total_len;
      frame_ends.push_back(pos);
    }
    for (size_t start_frame = 0; start_frame < frame_ends.size(); start_frame += per) {
      size_t end_frame = std::min(frame_ends.size(), start_frame + per);
      size_t start = start_frame == 0 ? 0 : frame_ends[start_frame - 1];
      ranges.emplace_back(start, frame_ends[end_frame - 1] - start);
    }
    return ranges;
  }
  if (mode == "boundary") {
    std::vector<size_t> cuts{0, n};
    size_t pos = 0;
    while (data.size() - pos >= gsb::fmt::kHeaderLen) {
      gsb::fmt::FrameLayout layout;
      if (!gsb::fmt::ParseHeader(data.data() + pos, data.size() - pos, layout))
        throw std::runtime_error("boundary mode: bad header");
      cuts.push_back(pos + gsb::fmt::kHeaderLen);
      cuts.push_back(pos + layout.BatchOffset());
      cuts.push_back(pos + layout.SpectrumOffset());
      cuts.push_back(pos + layout.NoteOffset());
      cuts.push_back(pos + layout.PayloadEnd());
      pos += layout.total_len;
    }
    std::sort(cuts.begin(), cuts.end());
    cuts.erase(std::unique(cuts.begin(), cuts.end()), cuts.end());
    for (size_t i = 0; i + 1 < cuts.size(); ++i)
      if (cuts[i + 1] > cuts[i]) ranges.emplace_back(cuts[i], cuts[i + 1] - cuts[i]);
    return ranges;
  }
  throw std::runtime_error("unknown mode: " + mode);
}

int RunDumpChunks(int argc, char** argv) {
  std::string input, keys_path, out, mode;
  long long param = 0;
  uint64_t seed = 1;
  for (int i = 2; i < argc; ++i) {
    std::string f = argv[i];
    auto val = [&] { return argv[++i]; };
    if (f == "--input") input = val();
    else if (f == "--keys") keys_path = val();
    else if (f == "--out") out = val();
    else if (f == "--mode") mode = val();
    else if (f == "--param") param = std::stoll(val());
    else if (f == "--seed") seed = std::stoull(val());
    else throw std::runtime_error("dump-chunks unknown arg " + f);
  }
  if (input.empty() || keys_path.empty() || out.empty() || mode.empty())
    throw std::runtime_error("dump-chunks requires --input --keys --out --mode");

  std::vector<uint8_t> data = gsb::ReadFileBytes(input);
  auto keys = gsb::ReadKeysFile(keys_path);
  std::vector<std::pair<size_t, size_t>> ranges = BuildRanges(data, mode, param, seed);

  gsb::FastFrameKernel kernel;
  for (const auto& [off, len] : ranges) kernel.FeedChunk(data.data() + off, len);
  kernel.FinishStream();
  std::vector<gsb::AttributionRecord> all = gsb::CollectQueryRecords(kernel, keys);
  gsb::WriteAttributionTsv(out, std::move(all));
  std::cout << "CHUNK_DUMP_OK mode=" << mode << " param=" << param << " seed=" << seed
            << " ranges=" << ranges.size() << " kernel_frames=" << kernel.frame_count()
            << " records=" << all.size() << " out=" << out << '\n';
  return 0;
}

int RunLegacyDump(int argc, char** argv) {
  std::string input, out;
  size_t chunk_bytes = 4096;
  for (int i = 2; i < argc; ++i) {
    std::string f = argv[i];
    auto val = [&] { return argv[++i]; };
    if (f == "--input") input = val();
    else if (f == "--out") out = val();
    else if (f == "--chunk-bytes") chunk_bytes = static_cast<size_t>(std::stoull(val()));
    else throw std::runtime_error("legacy-dump unknown arg " + f);
  }
  if (input.empty() || out.empty())
    throw std::runtime_error("legacy-dump requires --input --out");
  std::vector<uint8_t> data = gsb::ReadFileBytes(input);
  gsb::LegacyChunkStats stats;
  std::vector<gsb::AttributionRecord> records =
      gsb::LegacyProcessFixedChunks(data, chunk_bytes, &stats);
  gsb::WriteAttributionTsv(out, std::move(records));
  std::cout << "LEGACY_DUMP_OK chunk_bytes=" << chunk_bytes << " chunks=" << stats.chunks
            << " emitted=" << stats.frames_emitted
            << " truncated=" << stats.truncated_records
            << " dropped_headers=" << stats.dropped_trailing_headers << " out=" << out
            << '\n';
  return 0;
}

}  // namespace

int main(int argc, char** argv) {
  try {
    if (argc < 2) {
      std::cerr << "usage: gsb-conformance unit | dump-chunks ... | legacy-dump ...\n";
      return 2;
    }
    const std::string command = argv[1];
    if (command == "unit") return RunUnit();
    if (command == "dump-chunks") return RunDumpChunks(argc, argv);
    if (command == "legacy-dump") return RunLegacyDump(argc, argv);
    std::cerr << "unknown subcommand: " << command << '\n';
    return 2;
  } catch (const std::exception& e) {
    std::cerr << "gsb-conformance failed: " << e.what() << '\n';
    return 1;
  }
}
