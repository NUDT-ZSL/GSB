#pragma once

#include "wxarchive/types.hpp"

#include <memory>
#include <optional>

namespace wxarchive {

class ArchiveWriter {
 public:
  explicit ArchiveWriter(ArchiveOptions options);
  ~ArchiveWriter();

  ArchiveWriter(const ArchiveWriter&) = delete;
  ArchiveWriter& operator=(const ArchiveWriter&) = delete;
  ArchiveWriter(ArchiveWriter&&) noexcept;
  ArchiveWriter& operator=(ArchiveWriter&&) noexcept;

  AppendReceipt append(const Arrival& arrival);
  ArchiveSummary finish();

 private:
  struct Impl;
  std::unique_ptr<Impl> impl_;
};

struct ReadResult {
  IndexRecord index;
  FrameHeader header;
  std::string body;
};

class ArchiveReader {
 public:
  ArchiveReader(std::filesystem::path archive_path,
                std::filesystem::path arrival_index_path,
                std::filesystem::path frame_index_path);
  ~ArchiveReader();

  ArchiveReader(const ArchiveReader&) = delete;
  ArchiveReader& operator=(const ArchiveReader&) = delete;
  ArchiveReader(ArchiveReader&&) noexcept;
  ArchiveReader& operator=(ArchiveReader&&) noexcept;

  ReadResult read_arrival(std::uint64_t arrival_seq) const;
  ReadResult read_frame(std::uint64_t frame_ordinal) const;
  std::uint64_t arrival_count() const;
  std::uint64_t frame_count() const;

 private:
  struct Impl;
  std::unique_ptr<Impl> impl_;
};

}  // namespace wxarchive
