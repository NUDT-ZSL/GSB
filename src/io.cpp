#include "dfk/distance_kernel.hpp"
#include "dfk/manifest.hpp"

#include <cmath>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <iterator>
#include <stdexcept>

namespace dfk {
namespace {

std::vector<uint8_t> read_file_bytes(const std::string& path) {
    std::ifstream input(path, std::ios::binary);
    if (!input) throw std::runtime_error("cannot open binary file: " + path);
    input.seekg(0, std::ios::end);
    const std::streamoff length = input.tellg();
    if (length < 0) throw std::runtime_error("cannot determine file size: " + path);
    std::vector<uint8_t> bytes(static_cast<size_t>(length));
    if (length > 0) {
        input.seekg(0, std::ios::beg);
        input.read(reinterpret_cast<char*>(bytes.data()), length);
        if (!input) throw std::runtime_error("failed reading binary file: " + path);
    }
    return bytes;
}

class ByteReader {
public:
    ByteReader(const std::vector<uint8_t>& bytes, const std::string& path)
        : bytes_(bytes), path_(path) {}

    void require(size_t size) const {
        if (pos_ + size > bytes_.size() || pos_ + size < pos_) {
            throw std::runtime_error("unexpected end of binary input: " + path_);
        }
    }

    void read_bytes(void* destination, size_t size) {
        require(size);
        std::memcpy(destination, bytes_.data() + pos_, size);
        pos_ += size;
    }

    uint32_t u32() {
        require(4);
        uint32_t value = static_cast<uint32_t>(bytes_[pos_]);
        value |= static_cast<uint32_t>(bytes_[pos_ + 1]) << 8;
        value |= static_cast<uint32_t>(bytes_[pos_ + 2]) << 16;
        value |= static_cast<uint32_t>(bytes_[pos_ + 3]) << 24;
        pos_ += 4;
        return value;
    }

    int32_t i32() { return static_cast<int32_t>(u32()); }

    std::string prefixed_string() {
        const uint32_t length = u32();
        if (length > (1u << 24)) throw std::runtime_error("invalid string length");
        std::string value(static_cast<size_t>(length), '\0');
        if (length != 0) read_bytes(value.data(), length);
        return value;
    }

private:
    const std::vector<uint8_t>& bytes_;
    const std::string& path_;
    size_t pos_ = 0;
};

void write_u32_le(std::ostream& output, uint32_t value) {
    char bytes[4];
    bytes[0] = static_cast<char>(value & 0xffu);
    bytes[1] = static_cast<char>((value >> 8) & 0xffu);
    bytes[2] = static_cast<char>((value >> 16) & 0xffu);
    bytes[3] = static_cast<char>((value >> 24) & 0xffu);
    output.write(bytes, sizeof(bytes));
}

void write_i32_le(std::ostream& output, int32_t value) {
    write_u32_le(output, static_cast<uint32_t>(value));
}

int64_t clearance_from_json(const Json& object, int64_t fallback) {
    if (const Json* value = object.find("clearance_squared")) {
        return value->as_int(fallback);
    }
    if (const Json* value = object.find("clearance_cells")) {
        const double cells = value->number;
        const int64_t rounded = static_cast<int64_t>(std::llround(cells));
        if (std::fabs(cells - static_cast<double>(rounded)) < 1e-9 && rounded >= 0) {
            return rounded * rounded;
        }
        throw std::runtime_error(
            "this contract requires integer clearance_cells or explicit clearance_squared");
    }
    return fallback;
}

}  // namespace

std::string resolve_relative(const std::string& base_file, const std::string& relative) {
    namespace fs = std::filesystem;
    fs::path value(relative);
    if (value.is_absolute()) return value.string();
    fs::path base(base_file);
    fs::path parent = base.has_parent_path() ? base.parent_path() : fs::current_path();
    return fs::weakly_canonical(parent / value).string();
}

Mask load_mask_file(const std::string& path) {
    const std::vector<uint8_t> bytes = read_file_bytes(path);
    ByteReader reader(bytes, path);
    char magic[8] = {};
    reader.read_bytes(magic, sizeof(magic));
    if (std::memcmp(magic, kMaskMagic, sizeof(magic)) != 0) {
        throw std::runtime_error("bad mask magic: " + path);
    }
    const uint32_t version = reader.u32();
    if (version != 1) throw std::runtime_error("unsupported mask version: " + path);

    Mask mask;
    mask.id = reader.prefixed_string();
    mask.width = reader.i32();
    mask.height = reader.i32();
    if (mask.width <= 0 || mask.height <= 0 ||
        static_cast<int64_t>(mask.width) * mask.height > 200'000'000LL) {
        throw std::runtime_error("invalid mask dimensions: " + path);
    }
    const int64_t cell_count = static_cast<int64_t>(mask.width) * mask.height;
    const uint32_t category_count = reader.u32();
    if (static_cast<int64_t>(category_count) != cell_count) {
        throw std::runtime_error("category count does not match dimensions: " + path);
    }
    mask.category.assign(static_cast<size_t>(cell_count), 0);
    for (int64_t i = 0; i < cell_count; ++i) {
        mask.category[static_cast<size_t>(i)] = reader.i32();
    }

    const uint32_t obstacle_count = reader.u32();
    mask.obstacle.assign(static_cast<size_t>(cell_count), 0);
    for (uint32_t i = 0; i < obstacle_count; ++i) {
        const int32_t row = reader.i32();
        const int32_t col = reader.i32();
        if (row < 0 || row >= mask.height || col < 0 || col >= mask.width) {
            throw std::runtime_error("obstacle coordinate out of range in " + path);
        }
        const int64_t index = static_cast<int64_t>(row) * mask.width + col;
        mask.obstacle[static_cast<size_t>(index)] = 1;
    }

    if (mask.id.empty()) {
        mask.id = std::filesystem::path(path).stem().string();
    }
    return mask;
}

ReferenceField load_reference_file(const std::string& path) {
    const std::vector<uint8_t> bytes = read_file_bytes(path);
    ByteReader reader(bytes, path);
    char magic[8] = {};
    reader.read_bytes(magic, sizeof(magic));
    if (std::memcmp(magic, kReferenceMagic, sizeof(magic)) != 0) {
        throw std::runtime_error("bad reference magic: " + path);
    }
    const uint32_t version = reader.u32();
    if (version != 1) throw std::runtime_error("unsupported reference version: " + path);

    ReferenceField ref;
    ref.id = reader.prefixed_string();
    ref.width = reader.i32();
    ref.height = reader.i32();
    if (ref.width <= 0 || ref.height <= 0) {
        throw std::runtime_error("invalid reference dimensions: " + path);
    }
    const int64_t count = static_cast<int64_t>(ref.width) * ref.height;
    ref.distance_squared.assign(static_cast<size_t>(count), 0);
    ref.owner_y.assign(static_cast<size_t>(count), -1);
    ref.owner_x.assign(static_cast<size_t>(count), -1);
    for (int64_t i = 0; i < count; ++i) {
        ref.distance_squared[static_cast<size_t>(i)] = reader.i32();
    }
    for (int64_t i = 0; i < count; ++i) {
        ref.owner_y[static_cast<size_t>(i)] = reader.i32();
    }
    for (int64_t i = 0; i < count; ++i) {
        ref.owner_x[static_cast<size_t>(i)] = reader.i32();
    }
    if (ref.id.empty()) ref.id = std::filesystem::path(path).stem().string();
    return ref;
}

void write_reference_file(const std::string& path, const ReferenceField& ref) {
    std::ofstream output(path, std::ios::binary | std::ios::trunc);
    if (!output) throw std::runtime_error("cannot open reference for writing: " + path);
    output.write(kReferenceMagic, sizeof(kReferenceMagic));
    write_u32_le(output, 1);
    write_u32_le(output, static_cast<uint32_t>(ref.id.size()));
    output.write(ref.id.data(), static_cast<std::streamsize>(ref.id.size()));
    write_i32_le(output, ref.width);
    write_i32_le(output, ref.height);
    for (int32_t value : ref.distance_squared) write_i32_le(output, value);
    for (int32_t value : ref.owner_y) write_i32_le(output, value);
    for (int32_t value : ref.owner_x) write_i32_le(output, value);
    if (!output) throw std::runtime_error("failed writing reference: " + path);
}

Manifest load_manifest(const std::string& path) {
    Json root = parse_json_file(path);
    if (root.type != Json::Type::Object) {
        throw std::runtime_error("manifest root must be an object: " + path);
    }
    Manifest manifest;
    manifest.path = path;
    manifest.batch_id = root.find("batch_id") != nullptr
                             ? root.find("batch_id")->as_string()
                             : std::filesystem::path(path).stem().string();
    manifest.default_clearance_squared = clearance_from_json(root, 4);

    const Json* masks = root.find("masks");
    if (masks == nullptr || masks->type != Json::Type::Array) {
        throw std::runtime_error("manifest requires a masks array: " + path);
    }
    for (const Json& item : masks->array) {
        if (item.type != Json::Type::Object) throw std::runtime_error("mask entry must be object");
        ManifestEntry entry;
        entry.id = item.find("id") != nullptr ? item.find("id")->as_string() : "";
        const Json* mask_value = item.find("mask");
        if (mask_value == nullptr) mask_value = item.find("mask_path");
        if (mask_value == nullptr) throw std::runtime_error("entry missing mask path");
        entry.mask_path = resolve_relative(path, mask_value->as_string());

        const Json* ref_value = item.find("reference");
        if (ref_value == nullptr) ref_value = item.find("reference_path");
        if (ref_value != nullptr) {
            entry.reference_path = resolve_relative(path, ref_value->as_string());
        }
        entry.width = item.find("width") != nullptr ? item.find("width")->as_int() : 0;
        entry.height = item.find("height") != nullptr ? item.find("height")->as_int() : 0;
        entry.clearance_squared = clearance_from_json(item, manifest.default_clearance_squared);
        if (entry.id.empty()) {
            entry.id = std::filesystem::path(entry.mask_path).stem().string();
        }
        manifest.entries.push_back(std::move(entry));
    }
    return manifest;
}

}  // namespace dfk
