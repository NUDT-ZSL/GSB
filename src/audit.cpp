#include "audit.h"

#include <algorithm>
#include <filesystem>
#include <fstream>
#include <iterator>
#include <stdexcept>
#include <system_error>

namespace fs = std::filesystem;

namespace gsb::detail {
namespace {

std::string segmentName(std::uint64_t index) {
  return "events-" + std::to_string(index) + ".jsonl";
}

std::uint64_t fileSize(const fs::path& path) {
  std::error_code ec;
  auto size = fs::file_size(path, ec);
  return ec ? 0 : static_cast<std::uint64_t>(size);
}

}  // namespace

AuditLog::AuditLog(std::string directory, std::uint64_t max_bytes,
                   std::uint64_t segment_bytes)
    : directory_(std::move(directory)),
      max_bytes_(max_bytes),
      segment_bytes_(std::max<std::uint64_t>(4096, segment_bytes)) {
  std::error_code ec;
  fs::create_directories(directory_, ec);
  if (ec) {
    throw std::runtime_error("cannot create audit directory " + directory_ +
                             ": " + ec.message());
  }

  // A run owns its evidence. Removing old run files also preserves the global
  // retained-byte bound across repeated invocations in the same directory.
  for (const auto& entry : fs::directory_iterator(directory_, ec)) {
    if (ec) {
      break;
    }
    if (!entry.is_regular_file()) {
      continue;
    }
    const std::string filename = entry.path().filename().string();
    if (filename.rfind("events-", 0) == 0 ||
        filename == "protected.jsonl" || filename == "final-snapshot.json") {
      fs::remove(entry.path(), ec);
    }
  }

  segment_index_ = 0;
  current_segment_ = (fs::path(directory_) / segmentName(segment_index_)).string();
  current_out_ = std::make_unique<std::ofstream>(
      current_segment_, std::ios::binary | std::ios::trunc);
  segments_.push_back(current_segment_);
}

AuditLog::~AuditLog() {
  if (current_out_) {
    current_out_->flush();
    current_out_->close();
  }
}

void AuditLog::appendRegular(std::string record) {
  if (!record.empty() && record.back() != '\n') {
    record.push_back('\n');
  }
  if (!segments_.empty() && regular_bytes_ > 0 &&
      current_segment_bytes_ + record.size() > segment_bytes_) {
    rotate();
  }

  if (!current_out_ || !*current_out_) {
    throw std::runtime_error("cannot append audit record to " + current_segment_);
  }
  current_out_->write(record.data(),
                      static_cast<std::streamsize>(record.size()));
  if (!*current_out_) {
    throw std::runtime_error("failed writing audit record to " + current_segment_);
  }
  regular_bytes_ += record.size();
  current_segment_bytes_ += record.size();
  enforceLimit();
}

void AuditLog::rotate() {
  if (current_out_) {
    current_out_->flush();
    current_out_->close();
  }
  ++segment_index_;
  current_segment_ =
      (fs::path(directory_) / segmentName(segment_index_)).string();
  current_out_ = std::make_unique<std::ofstream>(
      current_segment_, std::ios::binary | std::ios::trunc);
  current_segment_bytes_ = 0;
  segments_.push_back(current_segment_);
}

void AuditLog::enforceLimit() {
  while (regular_bytes_ + protected_bytes_ + snapshot_bytes_ > max_bytes_) {
    if (segments_.size() <= 1) {
      // Protected evidence is never evicted. If it alone consumes the budget,
      // drop all optional history and keep the evidence bound.
      if (regular_bytes_ == 0) {
        break;
      }
      if (current_out_) {
        current_out_->flush();
        current_out_->close();
      }
      std::error_code ec;
      fs::resize_file(current_segment_, 0, ec);
      regular_bytes_ = 0;
      current_segment_bytes_ = 0;
      current_out_ = std::make_unique<std::ofstream>(
          current_segment_, std::ios::binary | std::ios::app);
      break;
    }
    const std::string victim = segments_.front();
    segments_.erase(segments_.begin());
    const std::uint64_t victim_bytes = fileSize(victim);
    std::error_code ec;
    std::ifstream in(victim, std::ios::binary);
    std::string line;
    while (std::getline(in, line)) {
      ++evicted_records_;
    }
    fs::remove(victim, ec);
    regular_bytes_ -= std::min(regular_bytes_, victim_bytes);
  }
}

void AuditLog::writeProtected(
    const std::function<void(std::ostream&)>& write_records) {
  const fs::path path = fs::path(directory_) / "protected.jsonl";
  std::ofstream out(path, std::ios::binary | std::ios::trunc);
  if (!out) {
    throw std::runtime_error("cannot write protected evidence");
  }
  write_records(out);
  out.flush();
  protected_bytes_ = fileSize(path);
  enforceLimit();
}

void AuditLog::writeFinalSnapshot(
    const std::function<void(std::ostream&)>& write_snapshot) {
  const fs::path path = fs::path(directory_) / "final-snapshot.json";
  std::ofstream out(path, std::ios::binary | std::ios::trunc);
  if (!out) {
    throw std::runtime_error("failed writing final snapshot");
  }
  write_snapshot(out);
  out.flush();
  if (!out) {
    throw std::runtime_error("failed writing final snapshot");
  }
  snapshot_bytes_ = fileSize(path);
  enforceLimit();
}

std::uint64_t AuditLog::retainedBytes() const noexcept {
  return regular_bytes_ + protected_bytes_ + snapshot_bytes_;
}

std::vector<std::string> AuditLog::readAll() const {
  std::vector<std::string> records;
  for (const auto& path : segments_) {
    std::ifstream in(path, std::ios::binary);
    std::string line;
    while (std::getline(in, line)) {
      if (!line.empty()) {
        records.push_back(std::move(line));
      }
    }
  }
  std::ifstream protected_file(fs::path(directory_) / "protected.jsonl",
                               std::ios::binary);
  std::string line;
  while (std::getline(protected_file, line)) {
    if (!line.empty()) {
      records.push_back(std::move(line));
    }
  }
  return records;
}

std::string AuditLog::readFinalSnapshot(const std::string& directory) {
  std::ifstream in(fs::path(directory) / "final-snapshot.json",
                   std::ios::binary);
  if (!in) {
    throw std::runtime_error("no final snapshot in " + directory);
  }
  return std::string(std::istreambuf_iterator<char>(in),
                     std::istreambuf_iterator<char>());
}

}  // namespace gsb::detail
