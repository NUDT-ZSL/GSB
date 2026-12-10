#pragma once

#include <fcntl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>

#include <cerrno>
#include <cstddef>
#include <cstring>
#include <string>
#include <utility>

namespace msmatch {

// Read-only POSIX mmap wrapper used to read local peak-column files.
// The mapping is released deterministically; the parser copies the fields it
// needs into owned structures before the mapping is torn down.
class MmapFile {
 public:
  MmapFile() = default;

  static MmapFile open(const std::string& path, std::string& error) {
    MmapFile file;
    file.fd_ = ::open(path.c_str(), O_RDONLY | O_CLOEXEC);
    if (file.fd_ < 0) {
      error = "cannot open peak file: " + path + " (" + std::strerror(errno) + ")";
      return file;
    }
    struct stat status {};
    if (::fstat(file.fd_, &status) != 0) {
      error = "cannot stat peak file: " + path;
      file.close();
      return file;
    }
    file.size_ = static_cast<size_t>(status.st_size);
    if (file.size_ == 0) {
      return file;
    }
    file.data_ = static_cast<char*>(
        ::mmap(nullptr, file.size_, PROT_READ, MAP_PRIVATE, file.fd_, 0));
    if (file.data_ == MAP_FAILED) {
      error = "mmap failed for peak file: " + path + " (" + std::strerror(errno) + ")";
      file.data_ = nullptr;
      file.close();
      return file;
    }
    ::madvise(file.data_, file.size_, MADV_SEQUENTIAL | MADV_WILLNEED);
    return file;
  }

  MmapFile(const MmapFile&) = delete;
  MmapFile& operator=(const MmapFile&) = delete;

  MmapFile(MmapFile&& other) noexcept { moveFrom(std::move(other)); }
  MmapFile& operator=(MmapFile&& other) noexcept {
    if (this != &other) {
      release();
      moveFrom(std::move(other));
    }
    return *this;
  }

  ~MmapFile() { release(); }

  const char* data() const { return data_; }
  size_t size() const { return size_; }
  bool valid() const { return fd_ >= 0; }

 private:
  int fd_ = -1;
  char* data_ = nullptr;
  size_t size_ = 0;

  void moveFrom(MmapFile&& other) {
    fd_ = other.fd_;
    data_ = other.data_;
    size_ = other.size_;
    other.fd_ = -1;
    other.data_ = nullptr;
    other.size_ = 0;
  }

  void close() {
    if (fd_ >= 0) {
      ::close(fd_);
      fd_ = -1;
    }
  }

  void release() {
    if (data_ != nullptr && size_ != 0) {
      ::munmap(data_, size_);
    }
    data_ = nullptr;
    size_ = 0;
    close();
  }
};

}  // namespace msmatch
