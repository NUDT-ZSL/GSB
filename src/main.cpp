#include <algorithm>
#include <cerrno>
#include <charconv>
#include <cmath>
#include <condition_variable>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fcntl.h>
#include <fstream>
#include <functional>
#include <iomanip>
#include <iostream>
#include <limits>
#include <locale>
#include <map>
#include <mutex>
#include <optional>
#include <set>
#include <sstream>
#include <stdexcept>
#include <string>
#include <string_view>
#include <sys/stat.h>
#include <thread>
#include <unistd.h>
#include <vector>

namespace {

constexpr std::uint32_t kRecordSize = 16;
constexpr std::size_t kReadChunkBytes = 32U << 20;
constexpr std::size_t kParseBlocks = 16;
constexpr std::size_t kMaxWorkerThreads = 24;
constexpr std::uint64_t kTargetRecordsPerWorker = 250000ULL;
constexpr std::uint64_t kMaxDuplicateBitmapBytes = 128ULL * 1024ULL * 1024ULL;

class AppError : public std::runtime_error {
 public:
  AppError(std::string message, int exit_code)
      : std::runtime_error(std::move(message)), exit_code_(exit_code) {}

  int exit_code() const noexcept { return exit_code_; }

 private:
  int exit_code_;
};

std::string trim_copy(std::string_view input) {
  std::size_t first = 0;
  while (first < input.size() &&
         (input[first] == ' ' || input[first] == '\t' ||
          input[first] == '\r' || input[first] == '\n')) {
    ++first;
  }
  std::size_t last = input.size();
  while (last > first &&
         (input[last - 1] == ' ' || input[last - 1] == '\t' ||
          input[last - 1] == '\r' || input[last - 1] == '\n')) {
    --last;
  }
  return std::string(input.substr(first, last - first));
}

bool parse_u16(std::string_view text, std::uint16_t& result) {
  const std::string value = trim_copy(text);
  if (value.empty()) {
    return false;
  }
  std::uint32_t parsed = 0;
  const char* begin = value.data();
  const char* end = begin + value.size();
  const auto conversion = std::from_chars(begin, end, parsed, 10);
  if (conversion.ec != std::errc() || conversion.ptr != end ||
      parsed > std::numeric_limits<std::uint16_t>::max()) {
    return false;
  }
  result = static_cast<std::uint16_t>(parsed);
  return true;
}

bool parse_u32(std::string_view text, std::uint32_t& result) {
  const std::string value = trim_copy(text);
  if (value.empty()) {
    return false;
  }
  std::uint32_t parsed = 0;
  const char* begin = value.data();
  const char* end = begin + value.size();
  const auto conversion = std::from_chars(begin, end, parsed, 10);
  if (conversion.ec != std::errc() || conversion.ptr != end) {
    return false;
  }
  result = parsed;
  return true;
}

bool parse_finite_double(std::string_view text, double& result) {
  const std::string value = trim_copy(text);
  if (value.empty()) {
    return false;
  }
  errno = 0;
  char* end = nullptr;
  const double parsed = std::strtod(value.c_str(), &end);
  if (end != value.c_str() + value.size() || !std::isfinite(parsed)) {
    return false;
  }
  result = parsed;
  return true;
}

std::vector<std::string> split_on(std::string_view input, char delimiter) {
  std::vector<std::string> result;
  std::size_t start = 0;
  while (start <= input.size()) {
    const std::size_t position = input.find(delimiter, start);
    const std::size_t end =
        position == std::string_view::npos ? input.size() : position;
    result.push_back(trim_copy(input.substr(start, end - start)));
    if (position == std::string_view::npos) {
      break;
    }
    start = position + 1;
  }
  return result;
}

struct Threshold {
  double value = 0.0;
  bool inclusive = false;

  bool crossed(double observed) const {
    return inclusive ? observed >= value : observed > value;
  }
};

bool parse_threshold_value(std::string_view text, Threshold& result) {
  const std::size_t separator = text.find_first_of(" \t");
  if (separator == std::string_view::npos) {
    return false;
  }
  const std::string operation = trim_copy(text.substr(0, separator));
  const std::string number = trim_copy(text.substr(separator + 1));
  bool inclusive = false;
  if (operation == "gt" || operation == ">") {
    inclusive = false;
  } else if (operation == "ge" || operation == "gte" || operation == ">=") {
    inclusive = true;
  } else {
    return false;
  }
  double value = 0.0;
  if (!parse_finite_double(number, value)) {
    return false;
  }
  result.value = value;
  result.inclusive = inclusive;
  return true;
}

struct Config {
  std::uint32_t timestamp_min = 0;
  std::uint32_t timestamp_max = 86399;
  std::vector<std::uint16_t> station_ids;
  std::vector<std::uint16_t> channel_ids;
  std::optional<Threshold> default_threshold;
  std::map<std::uint16_t, Threshold> channel_thresholds;
  std::map<std::uint32_t, Threshold> series_thresholds;
};

std::uint32_t series_key(std::uint16_t station_id, std::uint16_t channel_id) {
  return (static_cast<std::uint32_t>(station_id) << 16) |
         static_cast<std::uint32_t>(channel_id);
}

void append_id_list(std::string_view text, std::vector<std::uint16_t>& target,
                    std::size_t line_number) {
  const std::vector<std::string> fields = split_on(text, ',');
  for (const std::string& field : fields) {
    std::uint16_t id = 0;
    if (!parse_u16(field, id)) {
      throw AppError("config line " + std::to_string(line_number) +
                         ": invalid numeric identifier '" + field + "'",
                     2);
    }
    target.push_back(id);
  }
}

void insert_unique_threshold(std::map<std::uint32_t, Threshold>& target,
                             std::uint32_t key, const Threshold& threshold,
                             std::size_t line_number) {
  if (!target.emplace(key, threshold).second) {
    throw AppError("config line " + std::to_string(line_number) +
                       ": duplicate threshold definition",
                   2);
  }
}

void insert_unique_threshold(std::map<std::uint16_t, Threshold>& target,
                             std::uint16_t key, const Threshold& threshold,
                             std::size_t line_number) {
  if (!target.emplace(key, threshold).second) {
    throw AppError("config line " + std::to_string(line_number) +
                       ": duplicate threshold definition",
                   2);
  }
}

std::string compact_ascii(std::string_view input) {
  std::string result;
  result.reserve(input.size());
  for (const char character : input) {
    if (character != ' ' && character != '\t' && character != '\r' &&
        character != '\n') {
      result.push_back(character);
    }
  }
  return result;
}

Config load_config(const std::string& path) {
  std::ifstream input(path);
  if (!input) {
    throw AppError("cannot open config file: " + path, 3);
  }

  Config config;
  bool saw_version = false;
  bool saw_record_size = false;
  bool saw_endian = false;
  bool saw_layout = false;
  bool saw_timestamp_min = false;
  bool saw_timestamp_max = false;

  std::string line;
  std::size_t line_number = 0;
  while (std::getline(input, line)) {
    ++line_number;
    if (line_number == 1 && line.size() >= 3 &&
        static_cast<unsigned char>(line[0]) == 0xEF &&
        static_cast<unsigned char>(line[1]) == 0xBB &&
        static_cast<unsigned char>(line[2]) == 0xBF) {
      line.erase(0, 3);
    }
    const std::size_t comment = line.find('#');
    if (comment != std::string::npos) {
      line.erase(comment);
    }
    const std::string trimmed = trim_copy(line);
    if (trimmed.empty()) {
      continue;
    }

    const std::size_t equals = trimmed.find('=');
    if (equals == std::string::npos || equals == 0) {
      throw AppError("config line " + std::to_string(line_number) +
                         ": expected key=value",
                     2);
    }
    const std::string key = trim_copy(trimmed.substr(0, equals));
    const std::string value = trim_copy(trimmed.substr(equals + 1));

    if (key == "format.version") {
      if (saw_version || value != "1") {
        throw AppError("config line " + std::to_string(line_number) +
                           ": format.version must be 1 and defined once",
                       2);
      }
      saw_version = true;
    } else if (key == "format.record_size") {
      std::uint32_t record_size = 0;
      if (saw_record_size || !parse_u32(value, record_size) ||
          record_size != kRecordSize) {
        throw AppError("config line " + std::to_string(line_number) +
                           ": format.record_size must be 16 and defined once",
                       2);
      }
      saw_record_size = true;
    } else if (key == "format.endian") {
      if (saw_endian || value != "little") {
        throw AppError("config line " + std::to_string(line_number) +
                           ": format.endian must be little and defined once",
                       2);
      }
      saw_endian = true;
    } else if (key == "format.layout") {
      const std::string canonical =
          "station_id:u16le@0,channel_id:u16le@2,"
          "timestamp_s:u32le@4,value:f64le@8";
      if (saw_layout || compact_ascii(value) != canonical) {
        throw AppError(
            "config line " + std::to_string(line_number) +
            ": format.layout must be '" + canonical + "'",
            2);
      }
      saw_layout = true;
    } else if (key == "timestamp.min") {
      if (saw_timestamp_min ||
          !parse_u32(value, config.timestamp_min)) {
        throw AppError("config line " + std::to_string(line_number) +
                           ": invalid or duplicate timestamp.min",
                       2);
      }
      saw_timestamp_min = true;
    } else if (key == "timestamp.max") {
      if (saw_timestamp_max ||
          !parse_u32(value, config.timestamp_max)) {
        throw AppError("config line " + std::to_string(line_number) +
                           ": invalid or duplicate timestamp.max",
                       2);
      }
      saw_timestamp_max = true;
    } else if (key == "stations" || key == "station_ids") {
      append_id_list(value, config.station_ids, line_number);
    } else if (key == "channels" || key == "channel_ids") {
      append_id_list(value, config.channel_ids, line_number);
    } else if (key == "threshold.default" || key == "threshold.global") {
      Threshold threshold;
      if (config.default_threshold.has_value() ||
          !parse_threshold_value(value, threshold)) {
        throw AppError("config line " + std::to_string(line_number) +
                           ": invalid or duplicate default threshold",
                       2);
      }
      config.default_threshold = threshold;
    } else if (key.rfind("threshold.channel.", 0) == 0) {
      std::uint16_t channel_id = 0;
      const std::string id_text =
          key.substr(std::string("threshold.channel.").size());
      Threshold threshold;
      if (!parse_u16(id_text, channel_id) ||
          !parse_threshold_value(value, threshold)) {
        throw AppError("config line " + std::to_string(line_number) +
                           ": invalid channel threshold",
                       2);
      }
      insert_unique_threshold(config.channel_thresholds, channel_id,
                              threshold, line_number);
    } else if (key.rfind("threshold.series.", 0) == 0) {
      const std::vector<std::string> parts =
          split_on(key.substr(std::string("threshold.series.").size()), '.');
      std::uint16_t station_id = 0;
      std::uint16_t channel_id = 0;
      Threshold threshold;
      if (parts.size() != 2 || !parse_u16(parts[0], station_id) ||
          !parse_u16(parts[1], channel_id) ||
          !parse_threshold_value(value, threshold)) {
        throw AppError("config line " + std::to_string(line_number) +
                           ": invalid series threshold",
                       2);
      }
      insert_unique_threshold(
          config.series_thresholds, series_key(station_id, channel_id),
          threshold, line_number);
    } else {
      throw AppError("config line " + std::to_string(line_number) +
                         ": unknown key '" + key + "'",
                     2);
    }
  }

  if (!saw_version || !saw_record_size || !saw_endian || !saw_layout) {
    throw AppError(
        "config must define format.version, format.record_size, "
        "format.endian and format.layout",
        2);
  }
  if (config.station_ids.empty()) {
    throw AppError("config must define at least one station identifier", 2);
  }
  if (config.channel_ids.empty()) {
    throw AppError("config must define at least one channel identifier", 2);
  }
  if (config.timestamp_min > config.timestamp_max) {
    throw AppError("timestamp.min must not exceed timestamp.max", 2);
  }

  std::sort(config.station_ids.begin(), config.station_ids.end());
  if (std::adjacent_find(config.station_ids.begin(),
                         config.station_ids.end()) !=
      config.station_ids.end()) {
    throw AppError("config contains duplicate station identifiers", 2);
  }
  std::sort(config.channel_ids.begin(), config.channel_ids.end());
  if (std::adjacent_find(config.channel_ids.begin(),
                         config.channel_ids.end()) !=
      config.channel_ids.end()) {
    throw AppError("config contains duplicate channel identifiers", 2);
  }

  const std::set<std::uint16_t> legal_stations(config.station_ids.begin(),
                                               config.station_ids.end());
  const std::set<std::uint16_t> legal_channels(config.channel_ids.begin(),
                                               config.channel_ids.end());
  for (const auto& [channel_id, threshold] : config.channel_thresholds) {
    static_cast<void>(threshold);
    if (legal_channels.count(channel_id) == 0) {
      throw AppError("threshold references illegal channel " +
                         std::to_string(channel_id),
                     2);
    }
  }
  for (const auto& [key, threshold] : config.series_thresholds) {
    static_cast<void>(threshold);
    const std::uint16_t station_id = static_cast<std::uint16_t>(key >> 16);
    const std::uint16_t channel_id = static_cast<std::uint16_t>(key & 0xFFFFU);
    if (legal_stations.count(station_id) == 0 ||
        legal_channels.count(channel_id) == 0) {
      throw AppError("threshold references illegal series " +
                         std::to_string(station_id) + ":" +
                         std::to_string(channel_id),
                     2);
    }
  }
  return config;
}

struct SeriesState {
  std::uint16_t station_id = 0;
  std::uint16_t channel_id = 0;
  Threshold threshold;
  std::uint64_t accepted_records = 0;
  std::uint64_t threshold_crossings = 0;
  std::uint64_t rejected_duplicate = 0;
  std::uint64_t rejected_timestamp = 0;
  std::uint64_t rejected_value = 0;
  std::uint32_t first_timestamp = 0;
  std::uint32_t last_timestamp = 0;
  double max_value = 0.0;
  bool has_data = false;
};

struct Counts {
  std::uint64_t accepted = 0;
  std::uint64_t invalid_station = 0;
  std::uint64_t invalid_channel = 0;
  std::uint64_t invalid_timestamp = 0;
  std::uint64_t invalid_value = 0;
  std::uint64_t duplicate_timestamp = 0;
};

struct ProcessingState {
  std::vector<SeriesState> series;
  std::vector<std::uint64_t> duplicate_words;
  std::size_t words_per_series = 0;
  std::uint32_t timestamp_min = 0;
  std::uint32_t timestamp_range = 0;
  Counts counts;
};

ProcessingState build_processing_state(const Config& config) {
  ProcessingState state;
  state.timestamp_min = config.timestamp_min;
  const std::uint64_t range =
      static_cast<std::uint64_t>(config.timestamp_max) -
      static_cast<std::uint64_t>(config.timestamp_min) + 1ULL;
  state.timestamp_range = static_cast<std::uint32_t>(range);
  state.words_per_series =
      static_cast<std::size_t>((range + 63ULL) / 64ULL);

  const std::uint64_t series_count =
      static_cast<std::uint64_t>(config.station_ids.size()) *
      static_cast<std::uint64_t>(config.channel_ids.size());
  const std::uint64_t bitmap_bytes =
      series_count * static_cast<std::uint64_t>(state.words_per_series) * 8ULL;
  if (bitmap_bytes > kMaxDuplicateBitmapBytes) {
    throw AppError(
        "legal station/channel cross product requires too much duplicate "
        "detection memory; reduce the identifier lists or timestamp range",
        2);
  }

  state.series.reserve(static_cast<std::size_t>(series_count));
  for (const std::uint16_t station_id : config.station_ids) {
    for (const std::uint16_t channel_id : config.channel_ids) {
      Threshold threshold;
      bool found = false;
      const auto series_position =
          config.series_thresholds.find(series_key(station_id, channel_id));
      if (series_position != config.series_thresholds.end()) {
        threshold = series_position->second;
        found = true;
      }
      if (!found) {
        const auto channel_position =
            config.channel_thresholds.find(channel_id);
        if (channel_position != config.channel_thresholds.end()) {
          threshold = channel_position->second;
          found = true;
        }
      }
      if (!found && config.default_threshold.has_value()) {
        threshold = *config.default_threshold;
        found = true;
      }
      if (!found) {
        throw AppError("no warning threshold configured for series " +
                           std::to_string(station_id) + ":" +
                           std::to_string(channel_id),
                       2);
      }

      SeriesState series;
      series.station_id = station_id;
      series.channel_id = channel_id;
      series.threshold = threshold;
      state.series.push_back(series);
    }
  }
  return state;
}

inline std::uint16_t load_u16_le(const unsigned char* data) {
  return static_cast<std::uint16_t>(
      static_cast<std::uint16_t>(data[0]) |
      (static_cast<std::uint16_t>(data[1]) << 8));
}

inline std::uint32_t load_u32_le(const unsigned char* data) {
  return static_cast<std::uint32_t>(data[0]) |
         (static_cast<std::uint32_t>(data[1]) << 8) |
         (static_cast<std::uint32_t>(data[2]) << 16) |
         (static_cast<std::uint32_t>(data[3]) << 24);
}

inline std::uint64_t load_u64_le(const unsigned char* data) {
  return static_cast<std::uint64_t>(data[0]) |
         (static_cast<std::uint64_t>(data[1]) << 8) |
         (static_cast<std::uint64_t>(data[2]) << 16) |
         (static_cast<std::uint64_t>(data[3]) << 24) |
         (static_cast<std::uint64_t>(data[4]) << 32) |
         (static_cast<std::uint64_t>(data[5]) << 40) |
         (static_cast<std::uint64_t>(data[6]) << 48) |
         (static_cast<std::uint64_t>(data[7]) << 56);
}

inline double load_f64_le(const unsigned char* data) {
  const std::uint64_t bits = load_u64_le(data);
  double value = 0.0;
  std::memcpy(&value, &bits, sizeof(value));
  return value;
}

struct ArchiveMetadata {
  std::uint64_t file_size_bytes = 0;
  std::uint64_t complete_records = 0;
  std::uint64_t rejected_trailer_offset = 0;
  std::uint64_t rejected_trailer_bytes = 0;
};

struct Candidate {
  std::uint32_t series_position = 0;
  std::uint32_t timestamp = 0;
  double value = 0.0;
};

struct ParseCounts {
  std::uint64_t invalid_station = 0;
  std::uint64_t invalid_channel = 0;
};

struct WorkerCounts {
  std::uint64_t accepted = 0;
  std::uint64_t invalid_timestamp = 0;
  std::uint64_t invalid_value = 0;
  std::uint64_t duplicate_timestamp = 0;
};

class WorkerPool {
 public:
  explicit WorkerPool(std::size_t worker_count) : worker_count_(worker_count) {
    workers_.reserve(worker_count_);
    for (std::size_t worker = 0; worker < worker_count_; ++worker) {
      workers_.emplace_back([this, worker]() { worker_loop(worker); });
    }
  }

  ~WorkerPool() {
    {
      std::lock_guard<std::mutex> lock(mutex_);
      stopping_ = true;
    }
    work_ready_.notify_all();
    for (std::thread& worker : workers_) {
      worker.join();
    }
  }

  WorkerPool(const WorkerPool&) = delete;
  WorkerPool& operator=(const WorkerPool&) = delete;

  void run(std::size_t task_count,
           std::function<void(std::size_t)> job) {
    if (task_count == 0) {
      return;
    }
    {
      std::lock_guard<std::mutex> lock(mutex_);
      job_ = std::move(job);
      task_count_ = task_count;
      next_task_ = 0;
      remaining_tasks_ = task_count;
      ++generation_;
    }
    work_ready_.notify_all();

    std::unique_lock<std::mutex> lock(mutex_);
    tasks_done_.wait(lock, [this]() { return remaining_tasks_ == 0; });
    job_ = nullptr;
  }

 private:
  void worker_loop(std::size_t worker) {
    static_cast<void>(worker);
    std::uint64_t observed_generation = 0;
    while (true) {
      std::unique_lock<std::mutex> lock(mutex_);
      work_ready_.wait(lock, [this, observed_generation]() {
        return stopping_ || generation_ != observed_generation;
      });
      if (stopping_) {
        return;
      }
      observed_generation = generation_;
      const std::size_t current_task_count = task_count_;
      const std::size_t current_generation = generation_;
      const std::function<void(std::size_t)>* function = &job_;
      lock.unlock();

      while (true) {
        std::size_t task = 0;
        {
          std::lock_guard<std::mutex> task_lock(mutex_);
          if (generation_ != current_generation ||
              next_task_ >= current_task_count) {
            break;
          }
          task = next_task_++;
        }
        function->operator()(task);
        {
          std::lock_guard<std::mutex> done_lock(mutex_);
          --remaining_tasks_;
          if (remaining_tasks_ == 0) {
            tasks_done_.notify_one();
          }
        }
      }
    }
  }

  std::size_t worker_count_;
  std::vector<std::thread> workers_;
  std::mutex mutex_;
  std::condition_variable work_ready_;
  std::condition_variable tasks_done_;
  std::function<void(std::size_t)> job_;
  std::size_t task_count_ = 0;
  std::size_t next_task_ = 0;
  std::size_t remaining_tasks_ = 0;
  std::uint64_t generation_ = 0;
  bool stopping_ = false;
};

ArchiveMetadata process_archive(const std::string& path,
                                const Config& config,
                                ProcessingState& state) {
  const int fd = ::open(path.c_str(), O_RDONLY | O_CLOEXEC);
  if (fd < 0) {
    throw AppError("cannot open archive file: " + path, 3);
  }

  struct FdGuard {
    int fd;
    ~FdGuard() { ::close(fd); }
  } guard{fd};

  struct stat file_stat {};
  if (::fstat(fd, &file_stat) != 0) {
    throw AppError("cannot stat archive file: " + path, 3);
  }
  if (!S_ISREG(file_stat.st_mode)) {
    throw AppError("archive path is not a regular file: " + path, 3);
  }
  if (file_stat.st_size < 0) {
    throw AppError("archive file has an invalid size: " + path, 3);
  }

  ArchiveMetadata metadata;
  metadata.file_size_bytes = static_cast<std::uint64_t>(file_stat.st_size);
  metadata.complete_records = metadata.file_size_bytes / kRecordSize;
  metadata.rejected_trailer_offset =
      metadata.complete_records * static_cast<std::uint64_t>(kRecordSize);
  metadata.rejected_trailer_bytes =
      metadata.file_size_bytes - metadata.rejected_trailer_offset;

  const std::size_t station_count = config.station_ids.size();
  const std::size_t channel_count = config.channel_ids.size();
  std::vector<std::int32_t> station_index(65536, -1);
  std::vector<std::int32_t> channel_index(65536, -1);
  for (std::size_t index = 0; index < station_count; ++index) {
    station_index[config.station_ids[index]] = static_cast<std::int32_t>(index);
  }
  for (std::size_t index = 0; index < channel_count; ++index) {
    channel_index[config.channel_ids[index]] = static_cast<std::int32_t>(index);
  }

  if (metadata.complete_records > 0) {
    const std::size_t word_count =
        state.series.size() * state.words_per_series;
    state.duplicate_words.assign(word_count, 0);
  }

  if (metadata.complete_records > 0) {
    const off_t advice_result =
        ::posix_fadvise(fd, 0, 0, POSIX_FADV_SEQUENTIAL);
    static_cast<void>(advice_result);
  }

  std::vector<unsigned char> buffer(kReadChunkBytes);
  const std::size_t hardware_threads = static_cast<std::size_t>(
      std::max<unsigned int>(1, std::thread::hardware_concurrency()));
  const std::size_t pool_threads =
      std::min<std::size_t>({hardware_threads, kMaxWorkerThreads,
                             state.series.size()});
  const std::uint64_t adaptive_workers =
      std::max<std::uint64_t>(
          1ULL, (metadata.complete_records + kTargetRecordsPerWorker - 1ULL) /
                    kTargetRecordsPerWorker);
  const std::size_t worker_count = std::min<std::size_t>(
      pool_threads, static_cast<std::size_t>(std::min<std::uint64_t>(
                        adaptive_workers, state.series.size())));
  std::vector<std::size_t> series_owner(state.series.size(), 0);
  const std::size_t owner_base = state.series.size() / worker_count;
  const std::size_t owner_remainder = state.series.size() % worker_count;
  std::size_t owner_begin = 0;
  for (std::size_t worker = 0; worker < worker_count; ++worker) {
    const std::size_t owner_size =
        owner_base + (worker < owner_remainder ? 1 : 0);
    for (std::size_t index = owner_begin; index < owner_begin + owner_size;
         ++index) {
      series_owner[index] = worker;
    }
    owner_begin += owner_size;
  }

  std::vector<std::vector<Candidate>> candidate_buffers(
      kParseBlocks * worker_count);
  std::vector<ParseCounts> parse_counts;
  std::vector<WorkerCounts> worker_counts(worker_count);
  WorkerPool pool(pool_threads);

  std::uint64_t remaining = metadata.rejected_trailer_offset;
  while (remaining > 0) {
    const std::size_t wanted = static_cast<std::size_t>(
        std::min<std::uint64_t>(remaining, buffer.size()));
    std::size_t received = 0;
    while (received < wanted) {
      const ssize_t result =
          ::read(fd, buffer.data() + received, wanted - received);
      if (result < 0) {
        if (errno == EINTR) {
          continue;
        }
        throw AppError("failed while reading archive file: " + path, 3);
      }
      if (result == 0) {
        throw AppError("archive file changed or ended while reading: " + path,
                       3);
      }
      received += static_cast<std::size_t>(result);
    }

    const std::size_t record_count = received / kRecordSize;
    for (auto& candidates : candidate_buffers) {
      candidates.clear();
    }

    const std::size_t parse_blocks =
        std::min(kParseBlocks, std::max<std::size_t>(1, record_count));
    const std::size_t records_per_block =
        (record_count + parse_blocks - 1) / parse_blocks;
    parse_counts.assign(parse_blocks, ParseCounts{});
    pool.run(parse_blocks, [&](std::size_t block) {
      const std::size_t begin = block * records_per_block;
      const std::size_t end = std::min(record_count, begin + records_per_block);
      ParseCounts local;
      const unsigned char* cursor = buffer.data() + begin * kRecordSize;
      for (std::size_t record_number = begin; record_number < end;
           ++record_number, cursor += kRecordSize) {
        const std::uint16_t station_id = load_u16_le(cursor);
        const std::uint16_t channel_id = load_u16_le(cursor + 2);
        const std::int32_t station_position = station_index[station_id];
        if (station_position < 0) {
          ++local.invalid_station;
          continue;
        }
        const std::int32_t channel_position = channel_index[channel_id];
        if (channel_position < 0) {
          ++local.invalid_channel;
          continue;
        }
        const std::uint32_t series_position =
            static_cast<std::uint32_t>(station_position) *
                static_cast<std::uint32_t>(channel_count) +
            static_cast<std::uint32_t>(channel_position);
        const std::uint32_t timestamp = load_u32_le(cursor + 4);
        const double value = load_f64_le(cursor + 8);
        const std::size_t owner = series_owner[series_position];
        candidate_buffers[block * worker_count + owner].push_back(
            Candidate{series_position, timestamp, value});
      }
      parse_counts[block] = local;
    });
    for (const ParseCounts& local : parse_counts) {
      state.counts.invalid_station += local.invalid_station;
      state.counts.invalid_channel += local.invalid_channel;
    }

    worker_counts.assign(worker_count, WorkerCounts{});
    pool.run(worker_count, [&](std::size_t worker) {
      WorkerCounts local;
      for (std::size_t block = 0; block < parse_blocks; ++block) {
        const std::vector<Candidate>& candidates =
            candidate_buffers[block * worker_count + worker];
        for (const Candidate& candidate : candidates) {
          SeriesState& series = state.series[candidate.series_position];
          if (candidate.timestamp < config.timestamp_min ||
              candidate.timestamp > config.timestamp_max) {
            ++local.invalid_timestamp;
            ++series.rejected_timestamp;
            continue;
          }
          if (!std::isfinite(candidate.value)) {
            ++local.invalid_value;
            ++series.rejected_value;
            continue;
          }

          const std::uint32_t offset =
              candidate.timestamp - config.timestamp_min;
          const std::size_t word_position =
              static_cast<std::size_t>(candidate.series_position) *
                  state.words_per_series +
              static_cast<std::size_t>(offset >> 6);
          const std::uint64_t mask = 1ULL << (offset & 63U);
          if ((state.duplicate_words[word_position] & mask) != 0) {
            ++local.duplicate_timestamp;
            ++series.rejected_duplicate;
            continue;
          }
          state.duplicate_words[word_position] |= mask;

          ++local.accepted;
          ++series.accepted_records;
          if (series.threshold.crossed(candidate.value)) {
            ++series.threshold_crossings;
          }
          if (!series.has_data) {
            series.has_data = true;
            series.max_value = candidate.value;
            series.first_timestamp = candidate.timestamp;
            series.last_timestamp = candidate.timestamp;
          } else {
            if (candidate.value > series.max_value) {
              series.max_value = candidate.value;
            }
            if (candidate.timestamp < series.first_timestamp) {
              series.first_timestamp = candidate.timestamp;
            }
            if (candidate.timestamp > series.last_timestamp) {
              series.last_timestamp = candidate.timestamp;
            }
          }
        }
      }
      worker_counts[worker] = local;
    });
    for (const WorkerCounts& local : worker_counts) {
      state.counts.accepted += local.accepted;
      state.counts.invalid_timestamp += local.invalid_timestamp;
      state.counts.invalid_value += local.invalid_value;
      state.counts.duplicate_timestamp += local.duplicate_timestamp;
    }
    remaining -= received;
  }

  return metadata;
}

std::uint64_t fnv1a64(std::string_view data) {
  std::uint64_t digest = 14695981039346656037ULL;
  for (const char character : data) {
    digest ^= static_cast<unsigned char>(character);
    digest *= 1099511628211ULL;
  }
  return digest;
}

void write_json_number(std::ostream& output, double value) {
  output << std::setprecision(std::numeric_limits<double>::max_digits10)
         << std::defaultfloat << value;
}

std::string format_hex64(std::uint64_t value) {
  std::ostringstream output;
  output.imbue(std::locale::classic());
  output << std::hex << std::setw(16) << std::setfill('0') << value;
  return output.str();
}

std::string build_json_report(const ArchiveMetadata& metadata,
                              const ProcessingState& state,
                              std::size_t legal_series_count,
                              std::uint32_t timestamp_min,
                              std::uint32_t timestamp_max) {
  std::ostringstream output;
  output.imbue(std::locale::classic());

  const std::uint64_t rejected_records =
      metadata.complete_records - state.counts.accepted;
  output << "{\n";
  output << "  \"schema\": \"volcano-telemetry-report-v1\",\n";
  output << "  \"archive\": {\n";
  output << "    \"file_size_bytes\": " << metadata.file_size_bytes << ",\n";
  output << "    \"record_size_bytes\": 16,\n";
  output << "    \"complete_records\": " << metadata.complete_records << ",\n";
  output << "    \"truncated\": "
         << (metadata.rejected_trailer_bytes != 0 ? "true" : "false")
         << ",\n";
  output << "    \"rejected_trailer_offset\": "
         << metadata.rejected_trailer_offset << ",\n";
  output << "    \"rejected_trailer_bytes\": "
         << metadata.rejected_trailer_bytes << "\n";
  output << "  },\n";
  output << "  \"validation\": {\n";
  output << "    \"timestamp_min_s\": " << timestamp_min << ",\n";
  output << "    \"timestamp_max_s\": " << timestamp_max << "\n";
  output << "  },\n";
  output << "  \"counts\": {\n";
  output << "    \"accepted_records\": " << state.counts.accepted << ",\n";
  output << "    \"rejected_records\": " << rejected_records << ",\n";
  output << "    \"invalid_station_records\": "
         << state.counts.invalid_station << ",\n";
  output << "    \"invalid_channel_records\": "
         << state.counts.invalid_channel << ",\n";
  output << "    \"invalid_timestamp_records\": "
         << state.counts.invalid_timestamp << ",\n";
  output << "    \"invalid_value_records\": "
         << state.counts.invalid_value << ",\n";
  output << "    \"duplicate_timestamp_records\": "
         << state.counts.duplicate_timestamp << "\n";
  output << "  },\n";
  output << "  \"legal_series_count\": " << legal_series_count << ",\n";
  output << "  \"series\": [\n";

  for (std::size_t index = 0; index < state.series.size(); ++index) {
    const SeriesState& series = state.series[index];
    output << "    {\n";
    output << "      \"station_id\": " << series.station_id << ",\n";
    output << "      \"channel_id\": " << series.channel_id << ",\n";
    output << "      \"record_count\": " << series.accepted_records << ",\n";
    if (series.has_data) {
      output << "      \"first_timestamp_s\": " << series.first_timestamp
             << ",\n";
      output << "      \"last_timestamp_s\": " << series.last_timestamp
             << ",\n";
      output << "      \"max_value\": ";
      write_json_number(output, series.max_value);
      output << ",\n";
    } else {
      output << "      \"first_timestamp_s\": null,\n";
      output << "      \"last_timestamp_s\": null,\n";
      output << "      \"max_value\": null,\n";
    }
    output << "      \"threshold_operator\": \""
           << (series.threshold.inclusive ? "ge" : "gt") << "\",\n";
    output << "      \"threshold\": ";
    write_json_number(output, series.threshold.value);
    output << ",\n";
    output << "      \"threshold_crossings\": "
           << series.threshold_crossings << ",\n";
    output << "      \"rejected_records\": "
           << (series.rejected_duplicate + series.rejected_timestamp +
               series.rejected_value)
           << ",\n";
    output << "      \"rejected_duplicate_timestamp_records\": "
           << series.rejected_duplicate << ",\n";
    output << "      \"rejected_invalid_timestamp_records\": "
           << series.rejected_timestamp << ",\n";
    output << "      \"rejected_invalid_value_records\": "
           << series.rejected_value << "\n";
    output << "    }" << (index + 1 == state.series.size() ? "\n" : ",\n");
  }
  output << "  ],\n";

  const std::string canonical = output.str();
  const std::uint64_t checksum = fnv1a64(canonical);
  output << "  \"checksum\": {\n";
  output << "    \"algorithm\": \"fnv1a64\",\n";
  output << "    \"value\": \"" << format_hex64(checksum) << "\"\n";
  output << "  }\n";
  output << "}\n";
  return output.str();
}

void write_report(const std::string& path, const std::string& report) {
  if (path.empty() || path == "-") {
    const std::size_t written =
        std::fwrite(report.data(), 1, report.size(), stdout);
    if (written != report.size() || std::fflush(stdout) != 0) {
      throw AppError("failed to write report to stdout", 3);
    }
    return;
  }

  std::ofstream output(path, std::ios::binary | std::ios::trunc);
  if (!output) {
    throw AppError("cannot open report output file: " + path, 3);
  }
  output.write(report.data(), static_cast<std::streamsize>(report.size()));
  output.close();
  if (!output) {
    throw AppError("failed to write report output file: " + path, 3);
  }
}

struct Options {
  std::string archive_path;
  std::string config_path;
  std::string output_path = "-";
  std::string format = "json";
  bool help = false;
};

void print_usage(std::ostream& output) {
  output
      << "Usage: volcano-report --archive FILE --config FILE "
         "[--output FILE|-] [--format json]\n"
      << "       volcano-report ARCHIVE CONFIG [OUTPUT]\n\n"
      << "Options:\n"
      << "  -a, --archive FILE   Fixed-width telemetry archive\n"
      << "  -c, --config FILE    Format, identifier and threshold config\n"
      << "  -o, --output FILE    Report path; '-' means stdout (default)\n"
      << "  -f, --format FORMAT  Output format; currently json\n"
      << "  -h, --help           Show this help\n";
}

std::string require_option_value(int argc, char** argv, int& index) {
  if (index + 1 >= argc) {
    throw AppError("missing value for option " + std::string(argv[index]), 2);
  }
  ++index;
  return argv[index];
}

Options parse_options(int argc, char** argv) {
  Options options;
  std::vector<std::string> positional;
  bool stop_options = false;

  for (int index = 1; index < argc; ++index) {
    const std::string argument = argv[index];
    if (!stop_options && argument == "--") {
      stop_options = true;
      continue;
    }
    if (!stop_options && (argument == "-h" || argument == "--help")) {
      options.help = true;
      continue;
    }
    if (!stop_options && (argument == "-a" || argument == "--archive")) {
      options.archive_path = require_option_value(argc, argv, index);
      continue;
    }
    if (!stop_options && (argument == "-c" || argument == "--config")) {
      options.config_path = require_option_value(argc, argv, index);
      continue;
    }
    if (!stop_options && (argument == "-o" || argument == "--output")) {
      options.output_path = require_option_value(argc, argv, index);
      continue;
    }
    if (!stop_options && (argument == "-f" || argument == "--format")) {
      options.format = require_option_value(argc, argv, index);
      continue;
    }
    if (!stop_options && argument.rfind("--", 0) == 0) {
      const std::size_t equals = argument.find('=');
      if (equals != std::string::npos) {
        const std::string name = argument.substr(0, equals);
        const std::string value = argument.substr(equals + 1);
        if (name == "--archive") {
          options.archive_path = value;
          continue;
        }
        if (name == "--config") {
          options.config_path = value;
          continue;
        }
        if (name == "--output") {
          options.output_path = value;
          continue;
        }
        if (name == "--format") {
          options.format = value;
          continue;
        }
      }
      throw AppError("unknown option: " + argument, 2);
    }
    if (!stop_options && !argument.empty() && argument[0] == '-') {
      throw AppError("unknown option: " + argument, 2);
    }
    positional.push_back(argument);
  }

  if (options.help) {
    return options;
  }
  if (!positional.empty()) {
    if (options.archive_path.empty()) {
      options.archive_path = positional[0];
    } else {
      throw AppError("archive path supplied both by option and positionally",
                     2);
    }
  }
  if (positional.size() >= 2) {
    if (options.config_path.empty()) {
      options.config_path = positional[1];
    } else {
      throw AppError("config path supplied both by option and positionally",
                     2);
    }
  }
  if (positional.size() >= 3) {
    if (options.output_path != "-") {
      throw AppError("output path supplied both by option and positionally",
                     2);
    }
    options.output_path = positional[2];
  }
  if (positional.size() > 3) {
    throw AppError("too many positional arguments", 2);
  }
  if (options.archive_path.empty() || options.config_path.empty()) {
    throw AppError("archive and config paths are required", 2);
  }
  if (options.format != "json") {
    throw AppError("unsupported output format: " + options.format +
                       " (available: json)",
                   2);
  }
  return options;
}

}

int main(int argc, char** argv) {
  try {
    const Options options = parse_options(argc, argv);
    if (options.help) {
      print_usage(std::cout);
      return 0;
    }

    const Config config = load_config(options.config_path);
    ProcessingState state = build_processing_state(config);
    const ArchiveMetadata metadata =
        process_archive(options.archive_path, config, state);
    const std::string report =
        build_json_report(metadata, state, state.series.size(),
                          config.timestamp_min, config.timestamp_max);
    write_report(options.output_path, report);
    return 0;
  } catch (const AppError& error) {
    std::cerr << "error: " << error.what() << '\n';
    return error.exit_code();
  } catch (const std::exception& error) {
    std::cerr << "unexpected error: " << error.what() << '\n';
    return 3;
  }
}
