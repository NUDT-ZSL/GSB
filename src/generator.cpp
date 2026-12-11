#include "gsb/generator.hpp"

#include "gsb/format.hpp"
#include "gsb/json.hpp"

#include <algorithm>
#include <array>
#include <cerrno>
#include <cstdio>
#include <cstring>
#include <filesystem>
#include <fcntl.h>
#include <fstream>
#include <limits>
#include <string>
#include <sys/stat.h>
#include <sys/types.h>
#include <unistd.h>
#include <vector>

namespace gsb {
namespace {

class BufferedWriter {
public:
    BufferedWriter() = default;
    BufferedWriter(const BufferedWriter&) = delete;
    BufferedWriter& operator=(const BufferedWriter&) = delete;
    ~BufferedWriter() {
        if (fd_ >= 0) {
            ::close(fd_);
        }
    }

    bool open(const std::string& path) {
        fd_ = ::open(path.c_str(), O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC, 0644);
        return fd_ >= 0;
    }

    bool append(const void* data, std::size_t size) {
        const auto* bytes = static_cast<const std::uint8_t*>(data);
        while (size != 0) {
            if (used_ == buffer_.size()) {
                if (!flush()) {
                    return false;
                }
            }
            const std::size_t room = buffer_.size() - used_;
            const std::size_t copy = std::min(room, size);
            std::memcpy(buffer_.data() + used_, bytes, copy);
            used_ += copy;
            bytes += copy;
            size -= copy;
        }
        return true;
    }

    bool flush() {
        std::size_t offset = 0;
        while (offset < used_) {
            const ssize_t wrote = ::write(fd_, buffer_.data() + offset, used_ - offset);
            if (wrote < 0) {
                if (errno == EINTR) {
                    continue;
                }
                return false;
            }
            if (wrote == 0) {
                return false;
            }
            offset += static_cast<std::size_t>(wrote);
        }
        bytes_written_ += used_;
        used_ = 0;
        return true;
    }

    bool close() {
        const bool ok = flush() && (::close(fd_) == 0);
        fd_ = -1;
        return ok;
    }

    std::uint64_t bytes_written() const noexcept {
        return bytes_written_ + used_;
    }

private:
    int fd_ = -1;
    std::array<std::uint8_t, 1024U * 1024U> buffer_{};
    std::size_t used_ = 0;
    std::uint64_t bytes_written_ = 0;
};

std::uint64_t splitmix64(std::uint64_t& state) noexcept {
    state += 0x9e3779b97f4a7c15ULL;
    std::uint64_t z = state;
    z = (z ^ (z >> 30U)) * 0xbf58476d1ce4e5b9ULL;
    z = (z ^ (z >> 27U)) * 0x94d049bb133111ebULL;
    return z ^ (z >> 31U);
}

std::string format_index(std::uint32_t index, std::uint32_t width) {
    char buffer[32];
    std::snprintf(buffer, sizeof(buffer), "%0*u", static_cast<int>(width),
                  static_cast<unsigned>(index));
    return std::string(buffer);
}

}  // namespace

GenerateResult generate_samples(const GenerateOptions& options) {
    GenerateResult result;
    if (options.samples == 0) {
        result.error = "samples must be greater than zero";
        return result;
    }
    if (options.label_count == 0) {
        result.error = "label_count must be greater than zero";
        return result;
    }
    if (options.points_per_sample == 0) {
        result.error = "points_per_sample must be greater than zero";
        return result;
    }
    if (options.point_width != 1 && options.point_width != 2 &&
        options.point_width != 4) {
        result.error = "point_width must be 1, 2, or 4";
        return result;
    }
    if (options.shards == 0) {
        result.error = "shards must be greater than zero";
        return result;
    }
    if (options.empty_every < 3) {
        result.error = "empty_every must be at least 3";
        return result;
    }

    std::error_code ec;
    std::filesystem::create_directories(options.output_dir, ec);
    if (ec) {
        result.error = "cannot create output directory: " + ec.message();
        return result;
    }

    std::uint64_t stride = 0;
    {
        std::uint64_t point_bytes = 0;
        if (__builtin_mul_overflow(static_cast<std::uint64_t>(options.points_per_sample),
                                   static_cast<std::uint64_t>(options.point_width),
                                   &point_bytes) ||
            __builtin_add_overflow(static_cast<std::uint64_t>(kRecordHeaderSize),
                                   point_bytes, &stride)) {
            result.error = "record layout overflows";
            return result;
        }
    }

    result.frequency.assign(options.label_count, 0);
    std::uint64_t random_state = options.seed;
    std::uint64_t global_index = 0;
    std::uint64_t remaining = options.samples;
    std::uint32_t shard_width =
        static_cast<std::uint32_t>(std::to_string(options.shards).size());

    std::ofstream manifest;
    if (options.write_manifest) {
        result.manifest_path =
            (std::filesystem::path(options.output_dir) / "manifest.tsv").string();
        manifest.open(result.manifest_path, std::ios::binary | std::ios::trunc);
        if (!manifest) {
            result.error = "cannot create manifest";
            return result;
        }
        manifest << "sample_id\tlabel\tvalid_points\tfile\trecord_index\tstatus\n";
    }

    std::vector<std::uint8_t> record(static_cast<std::size_t>(stride), 0);
    for (std::uint32_t shard = 0; shard < options.shards && remaining != 0; ++shard) {
        const std::uint64_t shard_samples =
            std::min<std::uint64_t>(remaining, options.samples / options.shards +
                                                   (shard < options.samples % options.shards
                                                        ? 1U
                                                        : 0U));
        if (shard_samples == 0) {
            continue;
        }

        const std::string filename =
            options.prefix + "-" + format_index(shard, shard_width) + ".gsb";
        const std::string path =
            (std::filesystem::path(options.output_dir) / filename).string();

        BufferedWriter writer;
        if (!writer.open(path)) {
            result.error = "cannot create " + path + ": " + std::strerror(errno);
            return result;
        }

        FileHeader header;
        header.version = kVersion;
        header.header_size = kHeaderSize;
        header.point_width = options.point_width;
        header.flags = kFlagFixedWidth;
        header.label_count = options.label_count;
        header.sample_count = shard_samples;
        header.points_per_sample = options.points_per_sample;
        header.record_header_size = kRecordHeaderSize;
        header.point_total = shard_samples * options.points_per_sample;
        header.payload_bytes = shard_samples * stride;

        std::array<std::uint8_t, kHeaderSize> raw_header{};
        write_header(raw_header.data(), header);
        if (!writer.append(raw_header.data(), raw_header.size())) {
            result.error = "write failed for " + path;
            return result;
        }

        for (std::uint64_t local_index = 0; local_index < shard_samples;
             ++local_index, ++global_index) {
            const std::uint64_t random = splitmix64(random_state);
            std::uint64_t sample_id = global_index;
            if (options.duplicate_every != 0 && global_index > 0 &&
                global_index % options.duplicate_every == 0) {
                sample_id = global_index - 1;
            }

            std::uint32_t label = static_cast<std::uint32_t>(
                random % static_cast<std::uint64_t>(options.label_count));
            std::uint32_t valid_points = 0;
            const std::uint64_t form = global_index % options.empty_every;
            if (form == 0 || form == 1) {
                valid_points = 1;
            } else if (form == 2) {
                valid_points = options.points_per_sample;
            } else if (form == 3 && options.points_per_sample > 1) {
                valid_points = 1;
            } else if (form == 4 && options.points_per_sample > 1) {
                valid_points = options.points_per_sample - 1;
            } else {
                valid_points = static_cast<std::uint32_t>(
                    random % static_cast<std::uint64_t>(options.points_per_sample)) +
                               1U;
            }

            bool invalid_label = false;
            if (options.invalid_label_every != 0 &&
                global_index % options.invalid_label_every ==
                    options.invalid_label_every - 1) {
                label = options.label_count;
                invalid_label = true;
            }
            bool empty = false;
            if (!invalid_label && options.empty_every != 0 &&
                global_index % options.empty_every == options.empty_every - 2) {
                valid_points = 0;
                empty = true;
            }

            std::fill(record.begin(), record.end(), std::uint8_t{0});
            store_le64(record.data(), sample_id);
            store_le32(record.data() + 8, label);
            store_le32(record.data() + 12, valid_points);

            std::uint8_t* points = record.data() + kRecordHeaderSize;
            for (std::uint32_t point = 0; point < valid_points; ++point) {
                const std::uint32_t value =
                    static_cast<std::uint32_t>((global_index + point) % 251U) + 1U;
                for (std::uint8_t byte = 0; byte < options.point_width; ++byte) {
                    points[static_cast<std::size_t>(point) * options.point_width +
                           byte] =
                        static_cast<std::uint8_t>(value >> (8U * byte));
                }
            }

            if (!writer.append(record.data(), record.size())) {
                result.error = "write failed for " + path;
                return result;
            }

            if (invalid_label) {
                ++result.rejected;
                ++result.label_out_of_range;
            } else if (empty) {
                ++result.rejected;
                ++result.empty_points;
            } else {
                ++result.accepted;
                ++result.frequency[label];
                result.padding_points_ignored +=
                    options.points_per_sample - valid_points;
            }

            if (manifest) {
                const char* status = invalid_label
                                         ? "label_out_of_range"
                                         : (empty ? "empty_points" : "counted");
                manifest << sample_id << '\t' << label << '\t' << valid_points << '\t'
                         << filename << '\t' << local_index << '\t' << status << '\n';
            }
        }

        if (!writer.close()) {
            result.error = "close failed for " + path;
            return result;
        }
        result.files.push_back(
            GenerateFile{path, shard_samples, writer.bytes_written()});
        remaining -= shard_samples;
    }

    if (options.write_expected) {
        result.expected_path =
            (std::filesystem::path(options.output_dir) / "expected.json").string();
        std::ofstream expected(result.expected_path, std::ios::binary | std::ios::trunc);
        if (!expected) {
            result.error = "cannot create expected.json";
            return result;
        }
        std::string out;
        out += "{\"samples\":";
        json_u64(out, options.samples);
        out += ",\"points_per_sample\":";
        json_u64(out, options.points_per_sample);
        out += ",\"point_width\":";
        json_u64(out, options.point_width);
        out += ",\"label_count\":";
        json_u64(out, options.label_count);
        out += ",\"accepted\":";
        json_u64(out, result.accepted);
        out += ",\"rejected\":";
        json_u64(out, result.rejected);
        out += ",\"label_out_of_range\":";
        json_u64(out, result.label_out_of_range);
        out += ",\"empty_points\":";
        json_u64(out, result.empty_points);
        out += ",\"padding_points_ignored\":";
        json_u64(out, result.padding_points_ignored);
        out += ",\"label_contributions_from_padding\":0,\"frequency\":[";
        for (std::size_t i = 0; i < result.frequency.size(); ++i) {
            if (i != 0) {
                out.push_back(',');
            }
            out += "{\"label\":";
            json_u64(out, i);
            out += ",\"samples\":";
            json_u64(out, result.frequency[i]);
            out.push_back('}');
        }
        out += "]}\n";
        expected << out;
        if (!expected) {
            result.error = "cannot write expected.json";
            return result;
        }
    }

    result.ok = true;
    return result;
}

}  // namespace gsb
