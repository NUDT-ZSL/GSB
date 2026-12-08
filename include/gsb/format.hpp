// GSB sorting frame stream wire format (GSF1) and zero-dependency codec.
//
// Every frame is a self-delimiting, length-prefixed binary record:
//
//   offset  size  field
//   0       4     magic = "GSF1"
//   4       4     total_len (u32 LE, whole frame including this header)
//   8       4     seq (u32 LE, 0-based monotonic frame sequence)
//   12      1     category_len (u8, 1..16)
//   13      1     batch_len (u8, 1..32)
//   14      1     spectrum_len (u8, 0..32)
//   15      2     note_len (u16 LE, 0..65535)
//   17      8     timestamp_ns (u64 LE, Unix epoch nanoseconds)
//   25      4     weight_g (i32 LE, integer grams, 1 g resolution)
//   29      ...   payload, in fixed order:
//                   category bytes | batch bytes | spectrum bytes | note bytes
//
// The header is 29 bytes and all multi-byte values are accessed through
// memcpy-based helpers, so unaligned offsets (timestamp at 17) are safe on
// every architecture. Length prefixes make framing unambiguous even when a
// byte stream is split at arbitrary positions.
#pragma once

#include <cstddef>
#include <cstdint>
#include <cstring>
#include <stdexcept>
#include <string>
#include <string_view>
#include <vector>

namespace gsb::fmt {

inline constexpr char kMagic[4] = {'G', 'S', 'F', '1'};
inline constexpr uint32_t kHeaderLen = 29;
inline constexpr uint32_t kMaxFrameLen = 1u << 20;
inline constexpr uint32_t kMaxCategoryLen = 16;
inline constexpr uint32_t kMaxBatchLen = 32;
inline constexpr uint32_t kMaxSpectrumLen = 32;
inline constexpr uint32_t kMaxNoteLen = 65535;

// Header field offsets.
inline constexpr size_t kOffMagic = 0;
inline constexpr size_t kOffTotal = 4;
inline constexpr size_t kOffSeq = 8;
inline constexpr size_t kOffCategoryLen = 12;
inline constexpr size_t kOffBatchLen = 13;
inline constexpr size_t kOffSpectrumLen = 14;
inline constexpr size_t kOffNoteLen = 15;
inline constexpr size_t kOffTimestamp = 17;
inline constexpr size_t kOffWeight = 25;

inline uint16_t ReadU16(const uint8_t* p) {
  uint16_t value;
  std::memcpy(&value, p, sizeof(value));
  return value;
}

inline uint32_t ReadU32(const uint8_t* p) {
  uint32_t value;
  std::memcpy(&value, p, sizeof(value));
  return value;
}

inline uint64_t ReadU64(const uint8_t* p) {
  uint64_t value;
  std::memcpy(&value, p, sizeof(value));
  return value;
}

inline int32_t ReadI32(const uint8_t* p) {
  int32_t value;
  std::memcpy(&value, p, sizeof(value));
  return value;
}

inline void WriteU16(uint8_t* p, uint16_t value) { std::memcpy(p, &value, sizeof(value)); }
inline void WriteU32(uint8_t* p, uint32_t value) { std::memcpy(p, &value, sizeof(value)); }
inline void WriteU64(uint8_t* p, uint64_t value) { std::memcpy(p, &value, sizeof(value)); }
inline void WriteI32(uint8_t* p, int32_t value) { std::memcpy(p, &value, sizeof(value)); }

struct FrameLayout {
  uint32_t total_len = 0;
  uint32_t seq = 0;
  uint8_t category_len = 0;
  uint8_t batch_len = 0;
  uint8_t spectrum_len = 0;
  uint16_t note_len = 0;
  uint64_t timestamp_ns = 0;
  int32_t weight_g = 0;

  uint32_t CategoryOffset() const { return kHeaderLen; }
  uint32_t BatchOffset() const { return kHeaderLen + category_len; }
  uint32_t SpectrumOffset() const { return kHeaderLen + category_len + batch_len; }
  uint32_t NoteOffset() const {
    return kHeaderLen + category_len + batch_len + spectrum_len;
  }
  uint32_t PayloadEnd() const {
    return kHeaderLen + category_len + batch_len + spectrum_len + note_len;
  }

  std::string_view Category(const uint8_t* frame) const {
    return std::string_view(reinterpret_cast<const char*>(frame + CategoryOffset()),
                            category_len);
  }
  std::string_view Batch(const uint8_t* frame) const {
    return std::string_view(reinterpret_cast<const char*>(frame + BatchOffset()), batch_len);
  }
  std::string_view Spectrum(const uint8_t* frame) const {
    return std::string_view(reinterpret_cast<const char*>(frame + SpectrumOffset()),
                            spectrum_len);
  }
  std::string_view Note(const uint8_t* frame) const {
    return std::string_view(reinterpret_cast<const char*>(frame + NoteOffset()), note_len);
  }
};

// Parses a header from at least kHeaderLen available bytes. Validates magic and
// the internal length arithmetic so callers never walk past the frame.
inline bool ParseHeader(const uint8_t* p, size_t available, FrameLayout& out) {
  if (available < kHeaderLen) return false;
  if (std::memcmp(p + kOffMagic, kMagic, sizeof(kMagic)) != 0) return false;

  out.total_len = ReadU32(p + kOffTotal);
  out.seq = ReadU32(p + kOffSeq);
  out.category_len = p[kOffCategoryLen];
  out.batch_len = p[kOffBatchLen];
  out.spectrum_len = p[kOffSpectrumLen];
  out.note_len = ReadU16(p + kOffNoteLen);
  out.timestamp_ns = ReadU64(p + kOffTimestamp);
  out.weight_g = ReadI32(p + kOffWeight);

  if (out.total_len < kHeaderLen) return false;
  if (out.category_len == 0 || out.category_len > kMaxCategoryLen) return false;
  if (out.batch_len == 0 || out.batch_len > kMaxBatchLen) return false;
  if (out.spectrum_len > kMaxSpectrumLen) return false;
  if (out.note_len > kMaxNoteLen) return false;
  if (out.PayloadEnd() != out.total_len) return false;
  if (out.total_len > kMaxFrameLen) return false;
  return true;
}

struct FrameSpec {
  uint32_t seq = 0;
  std::string_view category;
  std::string_view batch;
  std::string_view spectrum;
  std::string_view note;
  uint64_t timestamp_ns = 0;
  int32_t weight_g = 0;
};

// Encodes one frame into a freshly allocated byte vector. Throws on field
// lengths that violate the format limits.
inline std::vector<uint8_t> EncodeFrame(const FrameSpec& spec) {
  if (spec.category.empty() || spec.category.size() > kMaxCategoryLen)
    throw std::invalid_argument("category length out of range");
  if (spec.batch.empty() || spec.batch.size() > kMaxBatchLen)
    throw std::invalid_argument("batch length out of range");
  if (spec.spectrum.size() > kMaxSpectrumLen)
    throw std::invalid_argument("spectrum length out of range");
  if (spec.note.size() > kMaxNoteLen) throw std::invalid_argument("note length out of range");

  const uint32_t total =
      kHeaderLen + static_cast<uint32_t>(spec.category.size()) +
      static_cast<uint32_t>(spec.batch.size()) +
      static_cast<uint32_t>(spec.spectrum.size()) +
      static_cast<uint32_t>(spec.note.size());
  if (total > kMaxFrameLen) throw std::invalid_argument("frame too large");

  std::vector<uint8_t> frame(total, 0);
  uint8_t* p = frame.data();
  std::memcpy(p + kOffMagic, kMagic, sizeof(kMagic));
  WriteU32(p + kOffTotal, total);
  WriteU32(p + kOffSeq, spec.seq);
  p[kOffCategoryLen] = static_cast<uint8_t>(spec.category.size());
  p[kOffBatchLen] = static_cast<uint8_t>(spec.batch.size());
  p[kOffSpectrumLen] = static_cast<uint8_t>(spec.spectrum.size());
  WriteU16(p + kOffNoteLen, static_cast<uint16_t>(spec.note.size()));
  WriteU64(p + kOffTimestamp, spec.timestamp_ns);
  WriteI32(p + kOffWeight, spec.weight_g);

  uint8_t* payload = p + kHeaderLen;
  std::memcpy(payload, spec.category.data(), spec.category.size());
  payload += spec.category.size();
  std::memcpy(payload, spec.batch.data(), spec.batch.size());
  payload += spec.batch.size();
  std::memcpy(payload, spec.spectrum.data(), spec.spectrum.size());
  payload += spec.spectrum.size();
  std::memcpy(payload, spec.note.data(), spec.note.size());
  return frame;
}

// Finds the next occurrence of the magic marker in [data, data+len).
// Returns offset relative to data, or size_t(-1) when absent.
inline size_t FindMagic(const uint8_t* data, size_t len) {
  if (len < sizeof(kMagic)) return size_t(-1);
  for (size_t i = 0; i + sizeof(kMagic) <= len; ++i) {
    if (std::memcmp(data + i, kMagic, sizeof(kMagic)) == 0) return i;
  }
  return size_t(-1);
}

}  // namespace gsb::fmt
