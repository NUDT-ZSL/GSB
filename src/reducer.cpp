#include "gsb/reducer.hpp"

#include <algorithm>
#include <array>
#include <cerrno>
#include <chrono>
#include <cstdio>
#include <cstring>
#include <fcntl.h>
#include <fstream>
#include <limits>
#include <new>
#include <numeric>
#include <string>
#include <sys/stat.h>
#include <sys/types.h>
#include <unistd.h>

namespace gsb {
namespace {

class BufferedFileReader {
public:
    BufferedFileReader(int fd, std::vector<std::uint8_t>& buffer)
        : fd_(fd), buffer_(buffer) {}

    bool ensure(std::size_t wanted) {
        if (end_ - begin_ >= wanted) {
            return true;
        }
        if (begin_ != 0) {
            const std::size_t remaining = end_ - begin_;
            if (remaining != 0) {
                std::memmove(buffer_.data(), buffer_.data() + begin_, remaining);
            }
            begin_ = 0;
            end_ = remaining;
        }
        if (buffer_.size() < wanted) {
            try {
                buffer_.resize(wanted);
            } catch (const std::bad_alloc&) {
                return false;
            }
        }
        while (end_ < wanted) {
            const ssize_t got =
                ::read(fd_, buffer_.data() + end_, buffer_.size() - end_);
            if (got < 0) {
                if (errno == EINTR) {
                    continue;
                }
                return false;
            }
            if (got == 0) {
                return false;
            }
            end_ += static_cast<std::size_t>(got);
        }
        return true;
    }

    const std::uint8_t* data() const noexcept { return buffer_.data() + begin_; }
    void consume(std::size_t amount) noexcept { begin_ += amount; }

private:
    int fd_ = -1;
    std::vector<std::uint8_t>& buffer_;
    std::size_t begin_ = 0;
    std::size_t end_ = 0;
};

std::size_t first_nonzero_byte(const std::uint8_t* data,
                               std::size_t size) noexcept {
    std::size_t offset = 0;
    while (offset + sizeof(std::uint64_t) <= size) {
        std::uint64_t word = 0;
        std::memcpy(&word, data + offset, sizeof(word));
        if (word != 0) {
            for (std::size_t i = 0; i < sizeof(word); ++i) {
                if (data[offset + i] != 0) {
                    return offset + i;
                }
            }
        }
        offset += sizeof(word);
    }
    while (offset < size) {
        if (data[offset] != 0) {
            return offset;
        }
        ++offset;
    }
    return size;
}

}  // namespace

Reducer::Reducer(ReducerConfig config) : config_(config) {
    if (config_.io_buffer_bytes < 64U * 1024U) {
        config_.io_buffer_bytes = 64U * 1024U;
    }
    io_buffer_.reserve(config_.io_buffer_bytes);
    io_buffer_.resize(config_.io_buffer_bytes);
    const MemoryReading mem = read_memory();
    if (mem.peak_kib != 0) {
        mode_peak_rss_.fill(mem.peak_kib);
        tier_peak_rss_.fill(mem.peak_kib);
    }
}

std::uint64_t Reducer::steady_now_us() noexcept {
    return static_cast<std::uint64_t>(
        std::chrono::duration_cast<std::chrono::microseconds>(
            std::chrono::steady_clock::now().time_since_epoch())
            .count());
}

Reducer::MemoryReading Reducer::read_memory() noexcept {
    MemoryReading result;
    std::ifstream status("/proc/self/status");
    std::string line;
    while (std::getline(status, line)) {
        if (line.rfind("VmRSS:", 0) == 0) {
            unsigned long long value = 0;
            if (std::sscanf(line.c_str() + 6, "%llu", &value) == 1) {
                result.rss_kib = static_cast<std::uint64_t>(value);
            }
        } else if (line.rfind("VmHWM:", 0) == 0) {
            unsigned long long value = 0;
            if (std::sscanf(line.c_str() + 6, "%llu", &value) == 1) {
                result.peak_kib = static_cast<std::uint64_t>(value);
            }
        }
    }
    if (result.peak_kib < result.rss_kib) {
        result.peak_kib = result.rss_kib;
    }
    return result;
}

std::size_t Reducer::mode_index(std::uint64_t records) noexcept {
    if (records <= 1) {
        return 0;
    }
    if (records <= 10'000) {
        return 1;
    }
    return 2;
}

std::size_t Reducer::tier_index(std::uint64_t records,
                                std::uint64_t bytes) noexcept {
    if (records <= 1'000 && bytes <= 64U * 1024U * 1024U) {
        return 0;
    }
    if (records <= 600'000 && bytes <= 512U * 1024U * 1024U) {
        return 1;
    }
    return 2;
}

const char* Reducer::mode_name(std::size_t index) noexcept {
    static constexpr std::array<const char*, 3> names = {"single", "medium", "large"};
    return index < names.size() ? names[index] : "unknown";
}

const char* Reducer::tier_name(std::size_t index) noexcept {
    static constexpr std::array<const char*, 3> names = {"small", "base", "extended"};
    return index < names.size() ? names[index] : "unknown";
}

void Reducer::Histogram::add(std::uint64_t us) noexcept {
    ++count;
    if (us > std::numeric_limits<std::uint64_t>::max() - sum_us) {
        sum_us = std::numeric_limits<std::uint64_t>::max();
    } else {
        sum_us += us;
    }
    min_us = std::min(min_us, us);
    max_us = std::max(max_us, us);

    std::size_t index = 0;
    if (us < kLinearBuckets) {
        index = static_cast<std::size_t>(us);
    } else {
        unsigned exponent = 0;
        std::uint64_t value = us;
        while (value >>= 1U) {
            ++exponent;
        }
        const unsigned base_exponent = 16;
        if (exponent < base_exponent) {
            index = kLinearBuckets - 1U;
        } else {
            index = kLinearBuckets + (exponent - base_exponent);
        }
        if (index >= kBucketCount) {
            index = kBucketCount - 1U;
        }
    }
    ++buckets[index];
}

HistogramSummary Reducer::Histogram::summarize() const {
    HistogramSummary out;
    out.count = count;
    if (count == 0) {
        return out;
    }
    out.min_us = min_us == UINT64_MAX ? 0 : min_us;
    out.max_us = max_us;
    out.mean_us = static_cast<double>(sum_us) / static_cast<double>(count);

    auto percentile = [this](double fraction) -> std::uint64_t {
        if (count == 0) {
            return 0;
        }
        const std::uint64_t rank = static_cast<std::uint64_t>(
            std::max<double>(1.0, static_cast<double>(count) * fraction));
        std::uint64_t seen = 0;
        for (std::size_t i = 0; i < buckets.size(); ++i) {
            seen += buckets[i];
            if (seen < rank) {
                continue;
            }
            if (i < kLinearBuckets) {
                return static_cast<std::uint64_t>(i);
            }
            const unsigned exponent =
                16U + static_cast<unsigned>(i - kLinearBuckets);
            if (exponent >= 63U) {
                return std::numeric_limits<std::uint64_t>::max();
            }
            return (std::uint64_t{1} << (exponent + 1U)) - 1U;
        }
        return max_us;
    };

    out.p50_us = percentile(0.50);
    out.p95_us = percentile(0.95);
    out.p99_us = percentile(0.99);
    return out;
}

void Reducer::clear_batch_counts() noexcept {
    for (const std::uint32_t label : touched_labels_) {
        batch_counts_[label] = 0;
    }
    touched_labels_.clear();
}

void Reducer::finish_batch(BatchInfo& info, std::uint64_t started_us) {
    const std::uint64_t finished_us = steady_now_us();
    info.elapsed_us = finished_us >= started_us ? finished_us - started_us : 0;

    const MemoryReading mem = read_memory();
    info.rss_kib = mem.rss_kib;
    info.peak_rss_kib = mem.peak_kib;

    const std::size_t mi = mode_index(info.records);
    const std::uint64_t total_bytes =
        std::accumulate(info.files.begin(), info.files.end(), std::uint64_t{0},
                        [](std::uint64_t sum, const FileInfo& file) {
                            return sum + file.bytes;
                        });
    const std::size_t ti = tier_index(info.records, total_bytes);
    info.mode = mode_name(mi);
    info.load_tier = tier_name(ti);

    overall_latency_.add(info.elapsed_us);
    mode_latency_[mi].add(info.elapsed_us);
    tier_latency_[ti].add(info.elapsed_us);
    mode_peak_rss_[mi] = std::max(mode_peak_rss_[mi], mem.peak_kib);
    tier_peak_rss_[ti] = std::max(tier_peak_rss_[ti], mem.peak_kib);
}

BatchInfo Reducer::submit(const std::vector<std::string>& paths) {
    BatchInfo info;
    info.batch_seq = ++batch_seq_;
    const std::uint64_t started = steady_now_us();
    clear_batch_counts();
    locator_.clear();
    last_files_.clear();

    if (paths.empty()) {
        info.error = "no input files were submitted";
        finish_batch(info, started);
        return info;
    }

    std::uint32_t batch_label_count = 0;
    std::uint64_t staged_records = 0;
    std::uint64_t staged_padding_points = 0;
    std::array<std::uint64_t, 5> staged_rejected{};

    try {
        info.files.reserve(paths.size());
        if (paths.size() > std::numeric_limits<std::uint16_t>::max()) {
            info.error = "a batch may contain at most 65535 files";
        }
        for (std::size_t path_index = 0; path_index < paths.size(); ++path_index) {
            if (!info.error.empty()) {
                break;
            }
            const std::string& path = paths[path_index];
            const int fd = ::open(path.c_str(), O_RDONLY | O_CLOEXEC);
            if (fd < 0) {
                info.error = "cannot open " + path + ": " + std::strerror(errno);
                break;
            }

            struct stat st {};
            if (::fstat(fd, &st) != 0) {
                info.error = "cannot stat " + path + ": " + std::strerror(errno);
                ::close(fd);
                break;
            }
            if (!S_ISREG(st.st_mode)) {
                info.error = path + " is not a regular file";
                ::close(fd);
                break;
            }
            const std::uint64_t file_size = static_cast<std::uint64_t>(st.st_size);
            (void)::posix_fadvise(fd, 0, 0, POSIX_FADV_SEQUENTIAL);

            BufferedFileReader reader(fd, io_buffer_);
            if (!reader.ensure(kHeaderSize)) {
                info.error = "truncated header in " + path;
                ::close(fd);
                break;
            }

            FileHeader header;
            std::string header_error;
            if (!parse_header(reader.data(), kHeaderSize, header, header_error) ||
                !validate_header(header, file_size, config_.max_label_count,
                                 header_error)) {
                info.error = path + ": " + header_error;
                ::close(fd);
                break;
            }
            reader.consume(kHeaderSize);

            if (batch_label_count == 0) {
                batch_label_count = header.label_count;
                if (label_count_ != 0 &&
                    label_count_ != batch_label_count) {
                    info.error =
                        "label domain differs from the resident reducer state";
                    ::close(fd);
                    break;
                }
                if (batch_counts_.size() != batch_label_count) {
                    batch_counts_.assign(batch_label_count, 0);
                }
            } else if (batch_label_count != header.label_count) {
                info.error = path +
                             ": label_count differs from the first file in this batch";
                ::close(fd);
                break;
            }

            std::uint64_t stride = 0;
            if (!expected_record_stride(header, stride, header_error)) {
                info.error = path + ": " + header_error;
                ::close(fd);
                break;
            }
            if (stride > static_cast<std::uint64_t>(
                             std::numeric_limits<std::size_t>::max())) {
                info.error = path + ": record stride does not fit in memory";
                ::close(fd);
                break;
            }

            FileInfo file_info;
            file_info.path = path;
            file_info.bytes = file_size;
            file_info.records = header.sample_count;
            file_info.label_count = header.label_count;
            file_info.points_per_sample = header.points_per_sample;
            file_info.point_width = header.point_width;
            info.files.push_back(file_info);

            info.encoded_points += header.point_total;
            staged_records += header.sample_count;
            if (header.sample_count >
                std::numeric_limits<std::size_t>::max() - locator_.size()) {
                info.error = path + ": too many sample records for this process";
                ::close(fd);
                break;
            }
            if (path_index == 0) {
                std::uint64_t estimated_records = header.sample_count;
                if (paths.size() > 1 &&
                    estimated_records >
                        std::numeric_limits<std::uint64_t>::max() /
                            static_cast<std::uint64_t>(paths.size())) {
                    info.error = "batch record estimate overflows";
                    ::close(fd);
                    break;
                }
                estimated_records *=
                    static_cast<std::uint64_t>(paths.size());
                if (estimated_records >
                    static_cast<std::uint64_t>(
                        std::numeric_limits<std::size_t>::max())) {
                    info.error = "batch record estimate exceeds address space";
                    ::close(fd);
                    break;
                }
                locator_.reserve(
                    static_cast<std::size_t>(estimated_records));
            }
            locator_.reserve(locator_.size() +
                             static_cast<std::size_t>(header.sample_count));

            bool file_ok = true;
            for (std::uint64_t record_index = 0;
                 record_index < header.sample_count; ++record_index) {
                if (!reader.ensure(static_cast<std::size_t>(stride))) {
                    info.error = path + ": record stream is truncated at record " +
                                 std::to_string(record_index);
                    file_ok = false;
                    break;
                }

                const std::uint8_t* record = reader.data();
                LocatorEntry loc;
                loc.sample_id = load_le64(record);
                loc.label = load_le32(record + 8);
                loc.valid_points = load_le32(record + 12);
                loc.file_index =
                    static_cast<std::uint16_t>(path_index);
                loc.record_index = record_index;
                loc.point_index = 0;
                loc.status = kStatusCounted;

                if (loc.label >= batch_label_count) {
                    loc.status = kStatusLabelOutOfRange;
                } else if (loc.valid_points == 0) {
                    loc.status = kStatusEmptyPoints;
                } else if (loc.valid_points > header.points_per_sample) {
                    loc.status = kStatusInvalidPointLength;
                    loc.point_index = loc.valid_points;
                } else {
                    const std::uint64_t padding_begin =
                        kRecordHeaderSize +
                        static_cast<std::uint64_t>(loc.valid_points) *
                            header.point_width;
                    const std::uint64_t padding_bytes =
                        static_cast<std::uint64_t>(
                            header.points_per_sample - loc.valid_points) *
                        header.point_width;
                    const std::uint8_t* padding = record + padding_begin;
                    const std::size_t nonzero = first_nonzero_byte(
                        padding, static_cast<std::size_t>(padding_bytes));
                    if (nonzero != static_cast<std::size_t>(padding_bytes)) {
                        loc.status = kStatusPaddingNonzero;
                        loc.point_index =
                            loc.valid_points +
                            static_cast<std::uint32_t>(
                                nonzero / header.point_width);
                    }
                }

                if (loc.status == kStatusCounted) {
                    const std::size_t label = loc.label;
                    if (batch_counts_[label] == 0) {
                        touched_labels_.push_back(loc.label);
                    }
                    ++batch_counts_[label];
                    ++info.accepted;
                    staged_padding_points +=
                        header.points_per_sample - loc.valid_points;
                } else {
                    ++info.rejected;
                    ++staged_rejected[loc.status];
                    Diagnostic diagnostic;
                    diagnostic.file_index =
                        static_cast<std::uint32_t>(path_index);
                    diagnostic.record_index = record_index;
                    diagnostic.sample_id = loc.sample_id;
                    diagnostic.label = loc.label;
                    diagnostic.point_index = loc.point_index;
                    diagnostic.valid_points = loc.valid_points;
                    diagnostic.status = loc.status;
                    info.diagnostics.push_back(diagnostic);
                }
                locator_.push_back(loc);
                reader.consume(static_cast<std::size_t>(stride));
            }

            if (io_buffer_.size() > 64U * 1024U * 1024U) {
                io_buffer_.resize(config_.io_buffer_bytes);
                io_buffer_.shrink_to_fit();
            }

            ::close(fd);
            if (!file_ok) {
                break;
            }
        }
    } catch (const std::bad_alloc&) {
        info.error = "out of memory while staging this batch";
    }

    if (!info.error.empty()) {
        clear_batch_counts();
        locator_.clear();
        info.ok = false;
        info.records = staged_records;
        info.rejected_by_reason = staged_rejected;
        finish_batch(info, started);
        return info;
    }

    if (label_count_ == 0) {
        label_count_ = batch_label_count;
        cumulative_.assign(batch_label_count, 0);
    } else if (label_count_ != batch_label_count) {
        clear_batch_counts();
        locator_.clear();
        info.ok = false;
        info.error = "label domain differs from the resident reducer state";
        info.records = staged_records;
        info.rejected_by_reason = staged_rejected;
        finish_batch(info, started);
        return info;
    }

    for (const std::uint32_t label : touched_labels_) {
        cumulative_[label] += batch_counts_[label];
        info.frequency.push_back(LabelFrequency{label, batch_counts_[label]});
    }
    std::sort(info.frequency.begin(), info.frequency.end(),
              [](const LabelFrequency& a, const LabelFrequency& b) {
                  return a.label < b.label;
              });

    info.records = staged_records;
    info.padding_points_ignored = staged_padding_points;
    info.label_contributions_from_padding = 0;
    info.rejected_by_reason = staged_rejected;
    info.ok = true;

    total_records_ += staged_records;
    total_accepted_ += info.accepted;
    total_rejected_ += info.rejected;
    total_padding_points_ignored_ += staged_padding_points;
    for (std::size_t i = 0; i < total_rejected_by_reason_.size(); ++i) {
        total_rejected_by_reason_[i] += staged_rejected[i];
    }
    ++completed_batches_;
    last_batch_seq_ = info.batch_seq;
    last_files_.reserve(paths.size());
    for (const FileInfo& file : info.files) {
        last_files_.push_back(file.path);
    }

    finish_batch(info, started);
    return info;
}

Snapshot Reducer::snapshot() const {
    Snapshot out;
    out.batch_seq = last_batch_seq_;
    out.batches = completed_batches_;
    out.label_count = label_count_;
    out.records = total_records_;
    out.accepted = total_accepted_;
    out.rejected = total_rejected_;
    out.padding_points_ignored = total_padding_points_ignored_;
    out.label_contributions_from_padding = 0;
    out.rejected_by_reason = total_rejected_by_reason_;
    out.frequency = cumulative_;
    const MemoryReading mem = read_memory();
    out.rss_kib = mem.rss_kib;
    out.peak_rss_kib = mem.peak_kib;
    return out;
}

Summary Reducer::summary() const {
    Summary out;
    out.batch_seq = batch_seq_;
    out.batches = completed_batches_;
    out.retained_location_entries = locator_.size();
    out.overall.latency = overall_latency_.summarize();
    for (std::size_t i = 0; i < 3; ++i) {
        out.by_mode[i].latency = mode_latency_[i].summarize();
        out.by_mode[i].peak_rss_kib = mode_peak_rss_[i];
        out.by_tier[i].latency = tier_latency_[i].summarize();
        out.by_tier[i].peak_rss_kib = tier_peak_rss_[i];
    }
    const MemoryReading mem = read_memory();
    out.rss_kib = mem.rss_kib;
    out.peak_rss_kib = mem.peak_kib;
    return out;
}

LocateResult Reducer::locate(std::uint64_t sample_id, std::size_t limit) const {
    LocateResult out;
    out.batch_seq = last_batch_seq_;
    out.sample_id = sample_id;
    if (limit == 0) {
        limit = 64;
    }
    limit = std::min<std::size_t>(limit, 4096);

    for (const LocatorEntry& entry : locator_) {
        if (entry.sample_id != sample_id) {
            continue;
        }
        ++out.total_found;
        if (out.items.size() >= limit) {
            out.truncated = true;
            continue;
        }
        LocatedSample item;
        item.batch_seq = last_batch_seq_;
        item.file_index = entry.file_index;
        if (entry.file_index < last_files_.size()) {
            item.path = last_files_[entry.file_index];
        }
        item.record_index = entry.record_index;
        item.sample_id = entry.sample_id;
        item.label = entry.label;
        item.valid_points = entry.valid_points;
        item.point_index = entry.point_index;
        item.status = entry.status;
        item.counted = entry.status == kStatusCounted;
        out.items.push_back(std::move(item));
    }
    return out;
}

void Reducer::reset() {
    clear_batch_counts();
    cumulative_.clear();
    batch_counts_.clear();
    touched_labels_.clear();
    locator_.clear();
    last_files_.clear();
    batch_seq_ = 0;
    completed_batches_ = 0;
    label_count_ = 0;
    total_records_ = 0;
    total_accepted_ = 0;
    total_rejected_ = 0;
    total_padding_points_ignored_ = 0;
    total_rejected_by_reason_.fill(0);
    last_batch_seq_ = 0;
    overall_latency_ = Histogram{};
    mode_latency_.fill(Histogram{});
    tier_latency_.fill(Histogram{});
    const MemoryReading mem = read_memory();
    mode_peak_rss_.fill(mem.peak_kib);
    tier_peak_rss_.fill(mem.peak_kib);
}

}  // namespace gsb
