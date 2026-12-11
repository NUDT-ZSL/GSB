#pragma once

#include <cstdint>
#include <fstream>
#include <functional>
#include <memory>
#include <ostream>
#include <string>
#include <string_view>
#include <vector>

namespace gsb::detail {

class AuditLog {
 public:
  explicit AuditLog(std::string directory, std::uint64_t max_bytes,
                    std::uint64_t segment_bytes);
  ~AuditLog();

  AuditLog(const AuditLog&) = delete;
  AuditLog& operator=(const AuditLog&) = delete;

  void appendRegular(std::string record);

  void writeProtected(
      const std::function<void(std::ostream&)>& write_records);
  void writeFinalSnapshot(
      const std::function<void(std::ostream&)>& write_snapshot);

  const std::string& directory() const noexcept { return directory_; }
  std::uint64_t retainedBytes() const noexcept;
  std::uint64_t evictedRecords() const noexcept { return evicted_records_; }
  std::vector<std::string> readAll() const;

  static std::string readFinalSnapshot(const std::string& directory);

 private:
  void enforceLimit();
  void rotate();
  void loadProtected();

  std::string directory_;
  std::uint64_t max_bytes_ = 0;
  std::uint64_t segment_bytes_ = 0;
  std::uint64_t regular_bytes_ = 0;
  std::uint64_t protected_bytes_ = 0;
  std::uint64_t snapshot_bytes_ = 0;
  std::uint64_t evicted_records_ = 0;
  std::uint64_t segment_index_ = 0;
  std::uint64_t current_segment_bytes_ = 0;
  std::string current_segment_;
  std::unique_ptr<std::ofstream> current_out_;
  std::vector<std::string> segments_;
};

}  // namespace gsb::detail
