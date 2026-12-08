#include "puppet_archive/puppet_archive.hpp"

#include <algorithm>
#include <array>
#include <chrono>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <limits>
#include <sstream>
#include <stdexcept>
#include <unordered_map>
#include <utility>

namespace puppet_archive {

namespace {

constexpr uint8_t OP_END = 0x00;
constexpr uint8_t OP_LITERAL = 0x10;
constexpr uint8_t OP_REF = 0x20;
constexpr uint8_t OP_UPDATE = 0x30;
constexpr uint8_t REC_RAW = 0x01;
constexpr uint8_t REC_ENTRY_REF = 0x02;

uint32_t crc_table[256];
bool crc_table_ready = false;

void init_crc_table() {
    for (uint32_t i = 0; i < 256; ++i) {
        uint32_t c = i;
        for (int k = 0; k < 8; ++k) {
            c = (c & 1U) ? (0xEDB88320U ^ (c >> 1)) : (c >> 1);
        }
        crc_table[i] = c;
    }
    crc_table_ready = true;
}

uint32_t crc_update(uint32_t crc, const uint8_t* data, size_t size) {
    if (!crc_table_ready) init_crc_table();
    for (size_t i = 0; i < size; ++i) {
        crc = crc_table[(crc ^ data[i]) & 0xFFU] ^ (crc >> 8);
    }
    return crc ^ 0xFFFFFFFFU;
}

uint32_t crc_accumulate(uint32_t crc_state, const uint8_t* data, size_t size) {
    if (!crc_table_ready) init_crc_table();
    for (size_t i = 0; i < size; ++i) {
        crc_state = crc_table[(crc_state ^ data[i]) & 0xFFU] ^ (crc_state >> 8);
    }
    return crc_state;
}

uint32_t crc_finish(uint32_t crc_state) { return crc_state ^ 0xFFFFFFFFU; }

uint16_t read_le16(const uint8_t* p) {
    return static_cast<uint16_t>(uint16_t(p[0]) | (uint16_t(p[1]) << 8));
}

uint32_t read_le32(const uint8_t* p) {
    return uint32_t(p[0]) | (uint32_t(p[1]) << 8) |
           (uint32_t(p[2]) << 16) | (uint32_t(p[3]) << 24);
}

uint64_t read_le64(const uint8_t* p) {
    return uint64_t(read_le32(p)) | (uint64_t(read_le32(p + 4)) << 32);
}

void write_le16(uint8_t* p, uint16_t value) {
    p[0] = static_cast<uint8_t>(value & 0xFFU);
    p[1] = static_cast<uint8_t>((value >> 8) & 0xFFU);
}

void write_le32(uint8_t* p, uint32_t value) {
    for (int i = 0; i < 4; ++i) p[i] = static_cast<uint8_t>((value >> (8 * i)) & 0xFFU);
}

void write_le64(uint8_t* p, uint64_t value) {
    for (int i = 0; i < 8; ++i) p[i] = static_cast<uint8_t>((value >> (8 * i)) & 0xFFU);
}

std::string json_escape(const std::string& value) {
    std::string out;
    out.reserve(value.size() + 8);
    for (unsigned char c : value) {
        switch (c) {
            case '"': out += "\\\""; break;
            case '\\': out += "\\\\"; break;
            case '\b': out += "\\b"; break;
            case '\f': out += "\\f"; break;
            case '\n': out += "\\n"; break;
            case '\r': out += "\\r"; break;
            case '\t': out += "\\t"; break;
            default:
                if (c < 0x20) {
                    char buffer[7];
                    std::snprintf(buffer, sizeof(buffer), "\\u%04x", c);
                    out += buffer;
                } else {
                    out.push_back(static_cast<char>(c));
                }
        }
    }
    return out;
}

void append_json_string(std::string& out, const std::string& value) {
    out.push_back('"');
    out += json_escape(value);
    out.push_back('"');
}

void append_key(std::string& out, const char* key) {
    out.push_back(' ');
    append_json_string(out, key);
    out.push_back(':');
}

class RejectException : public std::exception {
public:
    ErrorCode code;
    Location location;
    std::string reason;
    std::optional<CycleInfo> cycle;

    RejectException(ErrorCode code_, std::string reason_, Location location_ = {},
                    std::optional<CycleInfo> cycle_ = std::nullopt)
        : code(code_), location(std::move(location_)), reason(std::move(reason_)),
          cycle(std::move(cycle_)) {}

    const char* what() const noexcept override { return reason.c_str(); }
};

class ByteReader {
public:
    ByteReader(const uint8_t* data, size_t size) : data_(data), size_(size) {}
    explicit ByteReader(const std::vector<uint8_t>& bytes)
        : data_(bytes.data()), size_(bytes.size()) {}

    bool can_read(size_t count) const {
        return position_ <= size_ && count <= size_ - position_;
    }

    size_t remaining() const { return size_ - position_; }
    size_t position() const { return position_; }
    void seek(size_t position) { position_ = position; }
    const uint8_t* current() const { return data_ + position_; }

    uint8_t read_u8() {
        if (!can_read(1)) throw RejectException(ErrorCode::TruncatedFrame, "unexpected end of byte stream");
        return data_[position_++];
    }

    uint16_t read_u16() {
        if (!can_read(2)) throw RejectException(ErrorCode::TruncatedFrame, "truncated uint16 field");
        uint16_t value = read_le16(data_ + position_);
        position_ += 2;
        return value;
    }

    uint32_t read_u32() {
        if (!can_read(4)) throw RejectException(ErrorCode::TruncatedFrame, "truncated uint32 field");
        uint32_t value = read_le32(data_ + position_);
        position_ += 4;
        return value;
    }

    uint64_t read_u64() {
        if (!can_read(8)) throw RejectException(ErrorCode::TruncatedFrame, "truncated uint64 field");
        uint64_t value = read_le64(data_ + position_);
        position_ += 8;
        return value;
    }

    uint64_t read_varint() {
        uint64_t value = 0;
        unsigned shift = 0;
        for (int i = 0; i < 10; ++i) {
            Location loc;
            loc.payload_offset = position_;
            if (!can_read(1)) {
                throw RejectException(ErrorCode::VarintTruncated,
                                      "truncated LEB128 variable-length integer", loc);
            }
            uint8_t byte = data_[position_++];
            if (i == 9 && (byte & 0x80U)) {
                throw RejectException(ErrorCode::VarintTruncated,
                                       "LEB128 variable-length integer has no terminator", loc);
            }
            uint64_t payload = byte & 0x7FU;
            if (i == 9 && payload > 1U) {
                throw RejectException(ErrorCode::VarintOverflow,
                                      "LEB128 variable-length integer overflows uint64", loc);
            }
            value |= payload << shift;
            if (!(byte & 0x80U)) return value;
            shift += 7;
        }
        Location loc;
        loc.payload_offset = position_;
        throw RejectException(ErrorCode::VarintTruncated,
                               "LEB128 variable-length integer is too long", loc);
    }

    int64_t read_zigzag() {
        uint64_t value = read_varint();
        return static_cast<int64_t>((value >> 1) ^ (0ULL - (value & 1ULL)));
    }

    void skip(size_t count) {
        if (!can_read(count)) throw RejectException(ErrorCode::TruncatedFrame, "skip exceeds buffer");
        position_ += count;
    }

    std::vector<uint8_t> take(size_t count) {
        if (!can_read(count)) throw RejectException(ErrorCode::TruncatedFrame, "payload truncated");
        std::vector<uint8_t> result(data_ + position_, data_ + position_ + count);
        position_ += count;
        return result;
    }

private:
    const uint8_t* data_;
    size_t size_;
    size_t position_ = 0;
};

class ExpansionBudget {
public:
    ExpansionBudget(uint64_t declared_size, const DecodeOptions& options) {
        __int128 scaled = static_cast<__int128>(declared_size) *
                          static_cast<__int128>(options.budget_numerator) /
                          static_cast<__int128>(options.budget_denominator);
        uint64_t ratio_limit = static_cast<uint64_t>(scaled);
        limit_ = std::min(ratio_limit, options.hard_expansion_bytes);
    }

    void add(uint64_t bytes, const Location& location = {}) {
        if (bytes > limit_ - used_) {
            Location error_location = location;
            error_location.expected = limit_;
            error_location.actual = used_ + bytes;
            throw RejectException(ErrorCode::ExpansionBudget,
                                  "nested/expansion output exceeds declared-size budget",
                                  error_location);
        }
        used_ += bytes;
    }

    uint64_t used() const { return used_; }
    uint64_t limit() const { return limit_; }

private:
    uint64_t limit_;
    uint64_t used_ = 0;
};

struct RecipeChunk {
    uint8_t type = REC_RAW;
    std::vector<uint8_t> raw;
    uint64_t target_entry = 0;
    uint64_t ref_offset = 0;
    uint64_t ref_length = 0;
};

struct DictEntry {
    uint64_t order = 0;
    uint64_t id = 0;
    uint64_t arena_offset = 0;
    uint64_t length = 0;
    uint32_t block_index = 0;
    uint64_t block_offset = 0;
    uint64_t record_offset = 0;
    std::vector<RecipeChunk> recipe;
    int state = 0;  // 0=new, 1=resolving, 2=resolved
    std::vector<uint8_t> bytes;
};

bool intervals_overlap(uint64_t a_offset, uint64_t a_length,
                       uint64_t b_offset, uint64_t b_length,
                       uint64_t& overlap_offset, uint64_t& overlap_length) {
    if (a_length == 0 || b_length == 0) return false;
    if (a_length > std::numeric_limits<uint64_t>::max() - a_offset ||
        b_length > std::numeric_limits<uint64_t>::max() - b_offset) {
        return false;
    }
    uint64_t a_end = a_offset + a_length;
    uint64_t b_end = b_offset + b_length;
    uint64_t begin = std::max(a_offset, b_offset);
    uint64_t end = std::min(a_end, b_end);
    if (begin >= end) return false;
    overlap_offset = begin;
    overlap_length = end - begin;
    return true;
}

class Dictionary {
public:
    DictEntry& add_update(uint64_t order, uint64_t id, uint64_t arena_offset, uint64_t length,
                          uint32_t block_index, uint64_t block_offset, uint64_t record_offset,
                          std::vector<RecipeChunk> recipe,
                          std::vector<OverlapInfo>& overlaps) {
        DictEntry entry;
        entry.order = order;
        entry.id = id;
        entry.arena_offset = arena_offset;
        entry.length = length;
        entry.block_index = block_index;
        entry.block_offset = block_offset;
        entry.record_offset = record_offset;
        entry.recipe = std::move(recipe);

        for (const DictEntry& old : entries_) {
            uint64_t overlap_offset = 0;
            uint64_t overlap_length = 0;
            if (intervals_overlap(old.arena_offset, old.length, arena_offset, length,
                                 overlap_offset, overlap_length)) {
                OverlapInfo overlap;
                overlap.block_index = block_index;
                overlap.block_offset = block_offset;
                overlap.record_offset = record_offset;
                overlap.update_order_a = old.order;
                overlap.entry_id_a = old.id;
                overlap.offset_a = old.arena_offset;
                overlap.length_a = old.length;
                overlap.update_order_b = order;
                overlap.entry_id_b = id;
                overlap.offset_b = arena_offset;
                overlap.length_b = length;
                overlap.overlap_offset = overlap_offset;
                overlap.overlap_length = overlap_length;
                overlaps.push_back(overlap);
            }
        }

        if (length <= std::numeric_limits<uint64_t>::max() - arena_offset) {
            uint64_t end = arena_offset + length;
            if (arena_.size() < end) arena_.resize(static_cast<size_t>(end), 0);
        }

        by_id_[id] = entries_.size();
        entries_.push_back(std::move(entry));
        return entries_.back();
    }

    DictEntry* find(uint64_t id) {
        auto it = by_id_.find(id);
        if (it == by_id_.end()) return nullptr;
        return &entries_[it->second];
    }

    void resolve(uint64_t id) {
        DictEntry* entry = find(id);
        if (entry == nullptr) {
            Location loc;
            loc.entry_id = id;
            loc.phase = "dictionary_entry";
            throw RejectException(ErrorCode::DictionaryReference,
                                  "dictionary reference targets an unknown update entry", loc);
        }
        if (entry->state == 2) return;
        if (entry->state == 1) {
            size_t cycle_start = 0;
            for (size_t i = 0; i < active_.size(); ++i) {
                if (active_[i].entry_id == id) {
                    cycle_start = i;
                    break;
                }
            }
            CycleInfo cycle;
            const CycleNode& first = active_[cycle_start];
            cycle.block_index = first.block_index;
            cycle.block_offset = first.block_offset;
            cycle.update_order = first.update_order;
            cycle.entry_id = first.entry_id;
            for (size_t i = cycle_start; i < active_.size(); ++i) {
                cycle.chain.push_back(active_[i]);
            }
            CycleNode closing = active_[cycle_start];
            closing.closing = true;
            cycle.chain.push_back(closing);
            for (size_t i = 0; i < cycle.chain.size(); ++i) {
                if (i) cycle.chain_text += " -> ";
                cycle.chain_text += std::to_string(cycle.chain[i].entry_id);
                cycle.chain_text += "#ord";
                cycle.chain_text += std::to_string(cycle.chain[i].update_order);
            }
            Location loc;
            loc.block_index = cycle.block_index;
            loc.block_offset = cycle.block_offset;
            loc.member_offset = cycle.block_offset;
            loc.update_order = cycle.update_order;
            loc.entry_id = cycle.entry_id;
            loc.phase = "dictionary_update_cycle";
            throw RejectException(ErrorCode::DictionaryCycle,
                                  "dictionary update reference chain contains a cycle",
                                  loc, cycle);
        }

        entry->state = 1;
        CycleNode node;
        node.update_order = entry->order;
        node.entry_id = entry->id;
        node.block_index = entry->block_index;
        node.block_offset = entry->block_offset;
        node.record_offset = entry->record_offset;
        active_.push_back(node);

        std::vector<uint8_t> resolved;
        for (const RecipeChunk& chunk : entry->recipe) {
            if (chunk.type == REC_RAW) {
                resolved.insert(resolved.end(), chunk.raw.begin(), chunk.raw.end());
            } else {
                active_.back().ref_entry_id = chunk.target_entry;
                resolve(chunk.target_entry);
                DictEntry* target = find(chunk.target_entry);
                if (target == nullptr) {
                    throw RejectException(ErrorCode::DictionaryReference,
                                          "cyclic recipe references missing dictionary entry");
                }
                if (chunk.ref_offset > target->bytes.size() ||
                    chunk.ref_length > target->bytes.size() - chunk.ref_offset) {
                    Location loc;
                    loc.entry_id = entry->id;
                    loc.expected = chunk.ref_length;
                    loc.actual = target->bytes.size();
                    throw RejectException(ErrorCode::LengthMismatch,
                                          "dictionary recipe reference is outside target entry", loc);
                }
                resolved.insert(resolved.end(),
                                target->bytes.begin() + static_cast<ptrdiff_t>(chunk.ref_offset),
                                target->bytes.begin() +
                                    static_cast<ptrdiff_t>(chunk.ref_offset + chunk.ref_length));
            }
        }

        if (resolved.size() != entry->length) {
            Location loc;
            loc.entry_id = entry->id;
            loc.expected = entry->length;
            loc.actual = resolved.size();
            throw RejectException(ErrorCode::LengthMismatch,
                                  "dictionary update resolved length does not match declaration",
                                  loc);
        }

        entry->bytes = std::move(resolved);
        entry->state = 2;
        if (entry->length <= std::numeric_limits<uint64_t>::max() - entry->arena_offset) {
            size_t end = static_cast<size_t>(entry->arena_offset + entry->length);
            if (arena_.size() < end) arena_.resize(end, 0);
            std::memcpy(arena_.data() + static_cast<size_t>(entry->arena_offset),
                        entry->bytes.data(), static_cast<size_t>(entry->length));
        }
        active_.pop_back();
    }

    void copy_range(uint64_t offset, uint64_t length, const Location& reference_location,
                    std::vector<uint8_t>& output, ExpansionBudget& budget) {
        std::vector<DictEntry*> candidates;
        for (DictEntry& entry : entries_) {
            uint64_t overlap_offset = 0;
            uint64_t overlap_length = 0;
            if (intervals_overlap(entry.arena_offset, entry.length, offset, length,
                                  overlap_offset, overlap_length) &&
                overlap_offset == offset && overlap_length == length) {
                candidates.push_back(&entry);
            }
        }
        if (candidates.empty()) {
            Location loc = reference_location;
            loc.expected = offset + length;
            loc.actual = arena_.size();
            loc.phase = "dictionary_reference";
            throw RejectException(ErrorCode::DictionaryReference,
                                  "dictionary reference offset/length is outside table entries",
                                  loc);
        }
        for (DictEntry* candidate : candidates) resolve(candidate->id);
        if (length > arena_.size() - offset) {
            Location loc = reference_location;
            loc.expected = offset + length;
            loc.actual = arena_.size();
            throw RejectException(ErrorCode::DictionaryReference,
                                  "dictionary reference extends beyond resolved arena", loc);
        }
        budget.add(length, reference_location);
        output.insert(output.end(), arena_.begin() + static_cast<ptrdiff_t>(offset),
                      arena_.begin() + static_cast<ptrdiff_t>(offset + length));
    }

    void resolve_all() {
        for (DictEntry& entry : entries_) {
            if (entry.state != 2) resolve(entry.id);
        }
    }

private:
    std::vector<DictEntry> entries_;
    std::unordered_map<uint64_t, size_t> by_id_;
    std::vector<uint8_t> arena_;
    std::vector<CycleNode> active_;
};

void enrich_block_location(RejectException& error, uint32_t block_index,
                           uint64_t block_offset) {
    if (error.location.block_index == UINT64_MAX) error.location.block_index = block_index;
    if (error.location.block_offset == UINT64_MAX) error.location.block_offset = block_offset;
    if (error.location.member_offset == 0 && error.location.block_offset != UINT64_MAX) {
        error.location.member_offset = block_offset;
    }
}

std::vector<uint8_t> decode_dict_payload(const std::vector<uint8_t>& payload,
                                         uint32_t block_index,
                                         uint64_t block_offset,
                                         Dictionary& dictionary,
                                         ExpansionBudget& budget,
                                         BlockResult& block,
                                         std::vector<OverlapInfo>& overlaps) {
    ByteReader reader(payload);
    std::vector<uint8_t> output;

    while (reader.remaining() > 0) {
        size_t opcode_position = reader.position();
        uint8_t opcode = reader.read_u8();
        Location base_location;
        base_location.block_index = block_index;
        base_location.block_offset = block_offset;
        base_location.member_offset = block_offset;
        base_location.payload_offset = opcode_position + 1;

        try {
            if (opcode == OP_END) {
                break;
            }
            if (opcode == OP_LITERAL) {
                uint64_t length = reader.read_varint();
                if (length > reader.remaining()) {
                    Location loc = base_location;
                    loc.payload_offset = reader.position();
                    loc.expected = length;
                    loc.actual = reader.remaining();
                    throw RejectException(ErrorCode::LengthMismatch,
                                          "literal length prefix exceeds payload", loc);
                }
                const uint8_t* data = reader.current();
                budget.add(length, base_location);
                output.insert(output.end(), data, data + static_cast<size_t>(length));
                reader.skip(static_cast<size_t>(length));
                block.literal_bytes += length;
            } else if (opcode == OP_REF) {
                uint64_t reference_length = reader.read_varint();
                uint64_t dictionary_offset = reader.read_varint();
                if (reference_length == 0) {
                    Location loc = base_location;
                    loc.payload_offset = opcode_position;
                    throw RejectException(ErrorCode::DictionaryReference,
                                          "zero-length dictionary reference", loc);
                }
                Location ref_location = base_location;
                ref_location.payload_offset = opcode_position;
                ref_location.record_offset = dictionary_offset;
                dictionary.copy_range(dictionary_offset, reference_length, ref_location,
                                      output, budget);
                block.reference_count += 1;
                block.reference_bytes += reference_length;
                block.references.push_back(
                    ReferenceTrace{opcode_position, reference_length, dictionary_offset});
            } else if (opcode == OP_UPDATE) {
                uint64_t order = reader.read_varint();
                uint64_t entry_id = reader.read_varint();
                uint64_t arena_offset = reader.read_varint();
                uint64_t entry_length = reader.read_varint();
                uint64_t recipe_length = reader.read_varint();
                if (recipe_length > reader.remaining()) {
                    Location loc = base_location;
                    loc.payload_offset = reader.position();
                    loc.expected = recipe_length;
                    loc.actual = reader.remaining();
                    throw RejectException(ErrorCode::LengthMismatch,
                                          "dictionary update recipe length exceeds block payload",
                                          loc);
                }
                size_t recipe_start = reader.position();
                std::vector<uint8_t> recipe_bytes = reader.take(static_cast<size_t>(recipe_length));
                ByteReader recipe_reader(recipe_bytes);
                std::vector<RecipeChunk> recipe;
                while (recipe_reader.remaining() > 0) {
                    size_t chunk_position = recipe_reader.position();
                    uint8_t chunk_tag = recipe_reader.read_u8();
                    if (chunk_tag == REC_RAW) {
                        uint64_t raw_length = recipe_reader.read_varint();
                        if (raw_length > recipe_reader.remaining()) {
                            Location loc = base_location;
                            loc.payload_offset = recipe_start + chunk_position;
                            throw RejectException(ErrorCode::LengthMismatch,
                                                  "recipe raw chunk length exceeds recipe", loc);
                        }
                        RecipeChunk chunk;
                        chunk.type = REC_RAW;
                        chunk.raw = recipe_reader.take(static_cast<size_t>(raw_length));
                        recipe.push_back(std::move(chunk));
                    } else if (chunk_tag == REC_ENTRY_REF) {
                        uint64_t target = recipe_reader.read_varint();
                        uint64_t reference_offset = recipe_reader.read_varint();
                        uint64_t reference_length = recipe_reader.read_varint();
                        RecipeChunk chunk;
                        chunk.type = REC_ENTRY_REF;
                        chunk.target_entry = target;
                        chunk.ref_offset = reference_offset;
                        chunk.ref_length = reference_length;
                        recipe.push_back(std::move(chunk));
                    } else {
                        Location loc = base_location;
                        loc.payload_offset = recipe_start + chunk_position;
                        throw RejectException(ErrorCode::UnknownOpcode,
                                              "unknown dictionary recipe chunk tag", loc);
                    }
                }
                Location update_location = base_location;
                update_location.payload_offset = opcode_position;
                update_location.record_offset = opcode_position;
                update_location.update_order = order;
                update_location.entry_id = entry_id;
                dictionary.add_update(order, entry_id, arena_offset, entry_length, block_index,
                                      block_offset, opcode_position, std::move(recipe),
                                      overlaps);
                block.update_count += 1;
            } else {
                Location loc = base_location;
                loc.payload_offset = opcode_position;
                throw RejectException(ErrorCode::UnknownOpcode,
                                      "unknown block token opcode", loc);
            }
        } catch (RejectException& error) {
            enrich_block_location(error, block_index, block_offset);
            throw;
        }
    }

    dictionary.resolve_all();
    return output;
}

std::vector<FieldValue> parse_field_records(const std::vector<uint8_t>& data) {
    std::vector<FieldValue> fields;
    ByteReader reader(data);
    while (reader.remaining() > 0) {
        if (reader.remaining() < 3) {
            throw RejectException(ErrorCode::FieldTruncated, "truncated field TLV header");
        }
        uint16_t tag = reader.read_u16();
        uint64_t value_length = reader.read_varint();
        if (value_length > reader.remaining()) {
            Location loc;
            loc.phase = "field_record";
            loc.expected = value_length;
            loc.actual = reader.remaining();
            throw RejectException(ErrorCode::FieldTruncated, "field value length exceeds decoded block",
                                 loc);
        }
        std::vector<uint8_t> value = reader.take(static_cast<size_t>(value_length));
        FieldValue field;
        field.tag = tag;
        field.crc32 = crc32_ieee(value.data(), value.size());

        ByteReader value_reader(value);
        if (tag == 1) {
            field.name = "cue_name";
            field.kind = FieldKind::String;
            field.text.assign(reinterpret_cast<const char*>(value.data()), value.size());
        } else if (tag == 2) {
            field.name = "string_lengths_mm";
            field.kind = FieldKind::UIntList;
            uint64_t count = value_reader.read_varint();
            for (uint64_t i = 0; i < count; ++i) field.uints.push_back(value_reader.read_varint());
            if (value_reader.remaining() != 0) {
                throw RejectException(ErrorCode::FieldTruncated, "trailing bytes in string-length field");
            }
        } else if (tag == 3) {
            field.name = "joints";
            field.kind = FieldKind::JointList;
            uint64_t joint_count = value_reader.read_varint();
            for (uint64_t i = 0; i < joint_count; ++i) {
                uint64_t name_length = value_reader.read_varint();
                if (name_length > value_reader.remaining()) {
                    throw RejectException(ErrorCode::FieldTruncated, "truncated joint name");
                }
                std::string joint_name(reinterpret_cast<const char*>(value_reader.current()),
                                       static_cast<size_t>(name_length));
                value_reader.skip(static_cast<size_t>(name_length));
                int64_t angle = value_reader.read_zigzag();
                uint64_t tension = value_reader.read_varint();
                int64_t phase = value_reader.read_zigzag();

                FieldValue joint;
                joint.name = joint_name;
                joint.kind = FieldKind::JointList;
                FieldValue name_field;
                name_field.name = "name";
                name_field.kind = FieldKind::String;
                name_field.text = joint_name;
                FieldValue angle_field;
                angle_field.name = "angle_deci_deg";
                angle_field.kind = FieldKind::IntList;
                angle_field.ints.push_back(angle);
                FieldValue tension_field;
                tension_field.name = "tension_percent";
                tension_field.kind = FieldKind::UIntList;
                tension_field.uints.push_back(tension);
                FieldValue phase_field;
                phase_field.name = "phase_deci_deg";
                phase_field.kind = FieldKind::IntList;
                phase_field.ints.push_back(phase);
                joint.children = {name_field, angle_field, tension_field, phase_field};
                field.children.push_back(std::move(joint));
            }
            if (value_reader.remaining() != 0) {
                throw RejectException(ErrorCode::FieldTruncated, "trailing bytes in joint field");
            }
        } else if (tag == 4) {
            field.name = "calibration_wave";
            field.kind = FieldKind::Bytes;
            field.text.assign(reinterpret_cast<const char*>(value.data()), value.size());
        } else if (tag == 5) {
            field.name = "cue_offsets_ms";
            field.kind = FieldKind::IntList;
            uint64_t count = value_reader.read_varint();
            for (uint64_t i = 0; i < count; ++i) field.ints.push_back(value_reader.read_zigzag());
            if (value_reader.remaining() != 0) {
                throw RejectException(ErrorCode::FieldTruncated, "trailing bytes in cue-offset field");
            }
        } else {
            field.name = "unknown_tag_" + std::to_string(tag);
            field.kind = FieldKind::Bytes;
            field.text.assign(reinterpret_cast<const char*>(value.data()), value.size());
        }
        fields.push_back(std::move(field));
    }
    return fields;
}

void decode_block_list(const std::vector<uint8_t>& data, uint32_t depth,
                       uint32_t parent_block_index, uint32_t expected_count,
                       uint64_t base_offset, const DecodeOptions& options,
                       MemberResult& result, Dictionary& dictionary,
                       ExpansionBudget& budget, std::vector<uint8_t>& field_bytes) {
    ByteReader reader(data);
    uint32_t parsed_count = 0;

    while (reader.remaining() > 0) {
        uint64_t block_relative_start = base_offset + reader.position();
        if (reader.remaining() < kBlockHeaderSize) {
            Location loc;
            loc.member_offset = block_relative_start;
            loc.block_offset = block_relative_start;
            loc.phase = "block_header";
            throw RejectException(ErrorCode::TruncatedFrame, "truncated block header", loc);
        }

        std::array<uint8_t, kBlockHeaderSize> header{};
        std::memcpy(header.data(), reader.current(), kBlockHeaderSize);
        reader.skip(kBlockHeaderSize);

        if (std::memcmp(header.data(), kBlockMagic, 4) != 0) {
            Location loc;
            loc.member_offset = block_relative_start;
            loc.block_offset = block_relative_start;
            loc.block_index = read_le32(header.data() + 8);
            loc.phase = "block_magic";
            throw RejectException(ErrorCode::BadBlockMagic, "bad block magic", loc);
        }

        uint16_t version = read_le16(header.data() + 4);
        uint16_t header_size = read_le16(header.data() + 6);
        uint32_t block_index = read_le32(header.data() + 8);
        uint32_t encoding = read_le32(header.data() + 12);
        uint32_t flags = read_le32(header.data() + 16);
        uint64_t payload_length = read_le64(header.data() + 24);
        uint64_t decoded_length = read_le64(header.data() + 32);
        uint32_t payload_crc = read_le32(header.data() + 40);
        uint32_t header_crc = read_le32(header.data() + 44);

        Location block_location;
        block_location.member_offset = block_relative_start;
        block_location.block_offset = block_relative_start;
        block_location.block_index = block_index;
        block_location.phase = "block_header";

        if (version != 1 || header_size != kBlockHeaderSize) {
            block_location.expected = kBlockHeaderSize;
            block_location.actual = header_size;
            throw RejectException(ErrorCode::UnsupportedVersion,
                                  "unsupported block header version or size", block_location);
        }
        if (payload_length > reader.remaining()) {
            block_location.expected = payload_length;
            block_location.actual = reader.remaining();
            block_location.payload_offset = 24;
            throw RejectException(ErrorCode::LengthMismatch,
                                  "block declared payload length exceeds available member bytes",
                                  block_location);
        }

        std::vector<uint8_t> payload = reader.take(static_cast<size_t>(payload_length));
        bool header_crc_valid = crc32_ieee(header.data(), 44) == header_crc;
        bool payload_crc_valid = crc32_ieee(payload.data(), payload.size()) == payload_crc;

        BlockResult block;
        block.block_index = block_index;
        block.depth = depth;
        block.parent_block_index = parent_block_index;
        block.encoding = encoding;
        block.flags = flags;
        block.offset = block_relative_start;
        block.payload_length = payload_length;
        block.declared_decoded_length = decoded_length;
        block.payload_crc32 = payload_crc;
        block.header_crc_valid = header_crc_valid;
        block.payload_crc_valid = payload_crc_valid;
        result.blocks.push_back(block);

        if (!header_crc_valid) {
            Location crc_location = block_location;
            crc_location.phase = "block_header_crc";
            crc_location.expected = header_crc;
            crc_location.actual = crc32_ieee(header.data(), 44);
            throw RejectException(ErrorCode::ChecksumMismatch,
                                  "block header CRC32 mismatch", crc_location);
        }
        if (!payload_crc_valid) {
            Location crc_location = block_location;
            crc_location.phase = "block_payload_crc";
            crc_location.payload_offset = 0;
            crc_location.expected = payload_crc;
            crc_location.actual = crc32_ieee(payload.data(), payload.size());
            throw RejectException(ErrorCode::ChecksumMismatch,
                                  "block payload CRC32 mismatch", crc_location);
        }
        if (encoding > 2) {
            throw RejectException(ErrorCode::UnknownEncoding, "unknown block encoding",
                                  block_location);
        }

        std::vector<uint8_t> decoded;
        if (encoding == 0) {
            if (decoded_length != payload.size()) {
                Location length_location = block_location;
                length_location.expected = decoded_length;
                length_location.actual = payload.size();
                throw RejectException(ErrorCode::LengthMismatch,
                                      "raw block decoded length does not match payload length",
                                      length_location);
            }
            budget.add(payload.size(), block_location);
            decoded = payload;
            result.blocks.back().actual_decoded_length = decoded.size();
        } else {
            decoded = decode_dict_payload(payload, block_index, block_relative_start,
                                          dictionary, budget, result.blocks.back(),
                                          result.overlaps);
            if (decoded.size() != decoded_length) {
                Location length_location = block_location;
                length_location.expected = decoded_length;
                length_location.actual = decoded.size();
                throw RejectException(ErrorCode::LengthMismatch,
                                      "decoded block length does not match declared length",
                                      length_location);
            }
            result.blocks.back().actual_decoded_length = decoded.size();
        }

        if (encoding == 2) {
            if (depth + 1 > options.max_nesting_depth) {
                Location depth_location = block_location;
                depth_location.expected = options.max_nesting_depth;
                depth_location.actual = depth + 1;
                throw RejectException(ErrorCode::NestingDepth,
                                      "nested compression depth exceeds kernel budget",
                                      depth_location);
            }
            decode_block_list(decoded, depth + 1, block_index, 0, 0, options, result,
                              dictionary, budget, field_bytes);
        } else {
            field_bytes.insert(field_bytes.end(), decoded.begin(), decoded.end());
            if (options.parse_fields) {
                try {
                    std::vector<FieldValue> parsed_fields = parse_field_records(decoded);
                    for (FieldValue& parsed_field : parsed_fields) {
                        parsed_field.source_block_index = block.block_index;
                        parsed_field.source_depth = depth;
                        result.fields.push_back(std::move(parsed_field));
                    }
                } catch (RejectException& error) {
                    error.location.block_index = block_location.block_index;
                    error.location.block_offset = block_location.block_offset;
                    error.location.member_offset = block_location.member_offset;
                    error.location.phase = "field_record";
                    throw;
                }
            }
        }
        ++parsed_count;
    }

    if (expected_count != 0 && parsed_count != expected_count) {
        Location loc;
        loc.member_offset = base_offset;
        loc.expected = expected_count;
        loc.actual = parsed_count;
        throw RejectException(ErrorCode::LengthMismatch,
                              "member block count does not match block frames", loc);
    }
}

std::string make_repro_hex(const MemberResult& result, const std::vector<uint8_t>& member_bytes,
                           size_t max_bytes, uint64_t& start_out) {
    uint64_t position = result.location.member_offset;
    if (result.location.block_offset != UINT64_MAX &&
        result.location.payload_offset != UINT64_MAX) {
        position = result.location.block_offset + result.location.payload_offset;
    } else if (result.location.block_offset != UINT64_MAX &&
               result.location.record_offset != UINT64_MAX) {
        position = result.location.block_offset + result.location.record_offset;
    }
    if (position >= member_bytes.size()) position = result.location.member_offset;
    if (position >= member_bytes.size()) position = 0;
    size_t start = static_cast<size_t>(position >= 16 ? position - 16 : 0);
    size_t length = std::min(max_bytes, member_bytes.size() - start);
    start_out = start;
    return hex_encode(member_bytes.data() + start, length);
}

void apply_reject(MemberResult& result, const RejectException& error,
                  const std::vector<uint8_t>& member_bytes, uint64_t archive_offset,
                  size_t repro_bytes) {
    result.error = error.code;
    result.error_code = error_code_name(error.code);
    result.reason = error.what();
    result.location = error.location;
    result.location.archive_offset = archive_offset + result.location.member_offset;
    if (result.cycles.empty() && error.cycle.has_value()) {
        result.cycles.push_back(*error.cycle);
    }
    if (error.code == ErrorCode::DictionaryCycle) result.verdict = "rejected_cycle";
    else if (error.code == ErrorCode::ExpansionBudget) result.verdict = "rejected_budget";
    else result.verdict = "rejected";
    result.completed = false;
    uint64_t repro_start = 0;
    std::string hex = make_repro_hex(result, member_bytes, repro_bytes, repro_start);
    result.repro_start = repro_start;
    result.repro_hex = std::move(hex);
}

std::string read_file_snippet(const std::string& path, uint64_t offset, size_t max_bytes,
                              uint64_t& start_out) {
    std::ifstream file(path, std::ios::binary);
    if (!file) return {};
    file.seekg(0, std::ios::end);
    uint64_t file_size = static_cast<uint64_t>(file.tellg());
    uint64_t start = offset >= 16 ? offset - 16 : 0;
    if (start > file_size) start = file_size > max_bytes ? file_size - max_bytes : 0;
    size_t length = static_cast<size_t>(std::min<uint64_t>(max_bytes, file_size - start));
    std::vector<uint8_t> buffer(length);
    file.seekg(static_cast<std::streamoff>(start), std::ios::beg);
    file.read(reinterpret_cast<char*>(buffer.data()), static_cast<std::streamsize>(length));
    start_out = start;
    return hex_encode(buffer.data(), buffer.size());
}

std::string optional_u64_json(uint64_t value) {
    return value == UINT64_MAX ? "null" : std::to_string(value);
}

void write_field_json(std::string& out, const FieldValue& field, bool full_fields, int depth) {
    out += "{\"tag\":";
    out += std::to_string(field.tag);
    out += ",\"name\":";
    append_json_string(out, field.name);
    out += ",\"kind\":";
    switch (field.kind) {
        case FieldKind::String: append_json_string(out, "string"); break;
        case FieldKind::UIntList: append_json_string(out, "uvarint_list"); break;
        case FieldKind::IntList: append_json_string(out, "svarint_list"); break;
        case FieldKind::Bytes: append_json_string(out, "bytes"); break;
        case FieldKind::JointList: append_json_string(out, "joint_list"); break;
    }
    out += ",\"crc32\":";
    out += std::to_string(field.crc32);
    if (depth == 0) {
        out += ",\"source_block_index\":";
        if (field.source_block_index == UINT32_MAX) out += "null";
        else out += std::to_string(field.source_block_index);
        out += ",\"source_depth\":";
        out += std::to_string(field.source_depth);
    }
    if (field.kind == FieldKind::String) {
        out += ",\"value\":";
        append_json_string(out, field.text);
    } else if (field.kind == FieldKind::UIntList) {
        out += ",\"value\":[";
        for (size_t i = 0; i < field.uints.size(); ++i) {
            if (i) out.push_back(',');
            out += std::to_string(field.uints[i]);
        }
        out += ']';
    } else if (field.kind == FieldKind::IntList) {
        out += ",\"value\":[";
        for (size_t i = 0; i < field.ints.size(); ++i) {
            if (i) out.push_back(',');
            out += std::to_string(field.ints[i]);
        }
        out += ']';
    } else if (field.kind == FieldKind::Bytes) {
        out += ",\"length\":";
        out += std::to_string(field.text.size());
        if (full_fields) {
            out += ",\"value_hex\":";
            append_json_string(out, hex_encode(reinterpret_cast<const uint8_t*>(field.text.data()),
                                               field.text.size()));
        }
    } else if (field.kind == FieldKind::JointList) {
        out += ",\"value\":[";
        for (size_t i = 0; i < field.children.size(); ++i) {
            if (i) out.push_back(',');
            const FieldValue& joint = field.children[i];
            out += "{\"name\":";
            append_json_string(out, joint.name);
            out += ",\"parameters\":[";
            for (size_t j = 0; j < joint.children.size(); ++j) {
                if (j) out.push_back(',');
                write_field_json(out, joint.children[j], full_fields, depth + 1);
            }
            out += "]}";
        }
        out += ']';
    }
    out += '}';
}

}  // namespace

const char* error_code_name(ErrorCode code) {
    switch (code) {
        case ErrorCode::None: return "E_NONE";
        case ErrorCode::BadArchiveMagic: return "E_BAD_ARCHIVE_MAGIC";
        case ErrorCode::BadMemberMagic: return "E_BAD_MEMBER_MAGIC";
        case ErrorCode::BadBlockMagic: return "E_BAD_BLOCK_MAGIC";
        case ErrorCode::EndMarkerMissing: return "E_END_MARKER_MISSING";
        case ErrorCode::EndMarkerInvalid: return "E_END_MARKER_INVALID";
        case ErrorCode::VarintTruncated: return "E_VARINT_TRUNCATED";
        case ErrorCode::VarintOverflow: return "E_VARINT_OVERFLOW";
        case ErrorCode::FieldTruncated: return "E_FIELD_TRUNCATED";
        case ErrorCode::LengthMismatch: return "E_LENGTH_MISMATCH";
        case ErrorCode::ChecksumMismatch: return "E_CHECKSUM_MISMATCH";
        case ErrorCode::UnknownOpcode: return "E_UNKNOWN_OPCODE";
        case ErrorCode::UnknownEncoding: return "E_UNKNOWN_ENCODING";
        case ErrorCode::DictionaryReference: return "E_DICTIONARY_REFERENCE";
        case ErrorCode::DictionaryCycle: return "E_DICTIONARY_CYCLE";
        case ErrorCode::ExpansionBudget: return "E_EXPANSION_BUDGET";
        case ErrorCode::NestingDepth: return "E_NESTING_DEPTH";
        case ErrorCode::TruncatedFrame: return "E_TRUNCATED_FRAME";
        case ErrorCode::UnsupportedVersion: return "E_UNSUPPORTED_VERSION";
        case ErrorCode::InvalidArgument: return "E_INVALID_ARGUMENT";
        case ErrorCode::IoError: return "E_IO_ERROR";
        case ErrorCode::TrailingData: return "E_TRAILING_DATA";
    }
    return "E_UNKNOWN";
}

const char* error_code_message(ErrorCode code) {
    switch (code) {
        case ErrorCode::None: return "ok";
        case ErrorCode::BadArchiveMagic: return "archive magic does not match PUPARC01";
        case ErrorCode::BadMemberMagic: return "member magic does not match PUPMEM01";
        case ErrorCode::BadBlockMagic: return "block magic does not match PBLK";
        case ErrorCode::EndMarkerMissing: return "multi-member end marker PUPEND01 is missing or truncated";
        case ErrorCode::EndMarkerInvalid: return "end marker is present but invalid";
        case ErrorCode::VarintTruncated: return "variable-length integer is truncated";
        case ErrorCode::VarintOverflow: return "variable-length integer overflows";
        case ErrorCode::FieldTruncated: return "decoded field record is truncated";
        case ErrorCode::LengthMismatch: return "declared length does not match actual payload";
        case ErrorCode::ChecksumMismatch: return "CRC32 validation failed";
        case ErrorCode::UnknownOpcode: return "unknown compression opcode";
        case ErrorCode::UnknownEncoding: return "unknown block encoding";
        case ErrorCode::DictionaryReference: return "dictionary reference is invalid";
        case ErrorCode::DictionaryCycle: return "dictionary update reference graph has a cycle";
        case ErrorCode::ExpansionBudget: return "expansion output exceeds the declared-size budget";
        case ErrorCode::NestingDepth: return "nested compression depth exceeds limit";
        case ErrorCode::TruncatedFrame: return "frame is shorter than required header/payload";
        case ErrorCode::UnsupportedVersion: return "unsupported format version";
        case ErrorCode::InvalidArgument: return "invalid decoder argument";
        case ErrorCode::IoError: return "I/O error";
        case ErrorCode::TrailingData: return "unexpected trailing data";
    }
    return "unknown error";
}

uint32_t crc32_ieee(const uint8_t* data, size_t size) {
    return crc_update(0xFFFFFFFFU, data, size);
}

uint32_t crc32_ieee(const std::string& data) {
    return crc32_ieee(reinterpret_cast<const uint8_t*>(data.data()), data.size());
}

std::string hex_encode(const uint8_t* data, size_t size) {
    static const char digits[] = "0123456789abcdef";
    std::string result;
    result.resize(size * 2);
    for (size_t i = 0; i < size; ++i) {
        result[i * 2] = digits[(data[i] >> 4) & 0x0FU];
        result[i * 2 + 1] = digits[data[i] & 0x0FU];
    }
    return result;
}

std::string hex_encode(const std::string& data) {
    return hex_encode(reinterpret_cast<const uint8_t*>(data.data()), data.size());
}

PuppetDecoder::PuppetDecoder(DecodeOptions options) : options_(options) {
    if (options_.budget_denominator == 0) throw std::invalid_argument("budget denominator must be nonzero");
}

MemberResult PuppetDecoder::decode_member(const std::vector<uint8_t>& member_bytes,
                                           uint32_t ordinal,
                                           uint64_t member_start_archive_offset) const {
    auto start_time = std::chrono::steady_clock::now();
    MemberResult result;
    result.ordinal = ordinal;
    result.member_start_archive_offset = member_start_archive_offset;
    result.member_size = member_bytes.size();
    result.location.archive_offset = member_start_archive_offset;
    result.location.member_offset = 0;

    try {
        if (member_bytes.size() < kMemberHeaderSize) {
            Location loc;
            loc.member_offset = 0;
            loc.phase = "member_header";
            throw RejectException(ErrorCode::TruncatedFrame, "member header is truncated", loc);
        }
        const uint8_t* header = member_bytes.data();
        if (std::memcmp(header, kMemberMagic, sizeof(kMemberMagic)) != 0) {
            if (member_bytes.size() >= 16) {
                result.ordinal = read_le32(header + 12);
                result.program_time_ms = static_cast<int64_t>(read_le64(header + 16));
            }
            if (member_bytes.size() >= kMemberHeaderSize) {
                uint32_t recovered_id_length = read_le32(header + 52);
                if (recovered_id_length <= 4096 &&
                    uint64_t(kMemberHeaderSize) + recovered_id_length <= member_bytes.size()) {
                    result.member_id.assign(
                        reinterpret_cast<const char*>(header + kMemberHeaderSize),
                        recovered_id_length);
                }
            }
            Location loc;
            loc.member_offset = 0;
            loc.phase = "member_magic";
            result.error = ErrorCode::BadMemberMagic;
            result.error_code = error_code_name(result.error);
            result.reason = error_code_message(result.error);
            result.location = loc;
            result.location.archive_offset = member_start_archive_offset;
            result.verdict = "rejected";
            result.completed = false;
            result.repro_hex = hex_encode(member_bytes.data(),
                                          std::min<size_t>(options_.repro_bytes, member_bytes.size()));
            result.repro_start = 0;
            auto end_time = std::chrono::steady_clock::now();
            result.decode_ns = static_cast<uint64_t>(
                std::chrono::duration_cast<std::chrono::nanoseconds>(end_time - start_time).count());
            return result;
        }

        uint16_t version = read_le16(header + 8);
        uint16_t header_size = read_le16(header + 10);
        uint32_t header_ordinal = read_le32(header + 12);
        int64_t program_time = static_cast<int64_t>(read_le64(header + 16));
        uint32_t tool_version = read_le32(header + 24);
        uint32_t flags = read_le32(header + 28);
        uint64_t body_length = read_le64(header + 32);
        uint64_t declared_size = read_le64(header + 40);
        uint32_t block_count = read_le32(header + 48);
        uint32_t member_id_length = read_le32(header + 52);
        uint32_t header_crc = read_le32(header + 56);

        if (version != 1 || header_size != kMemberHeaderSize) {
            Location loc;
            loc.member_offset = 8;
            loc.expected = kMemberHeaderSize;
            loc.actual = header_size;
            throw RejectException(ErrorCode::UnsupportedVersion,
                                  "unsupported member header version or size", loc);
        }
        if (member_id_length > 4096 ||
            uint64_t(kMemberHeaderSize) + member_id_length > member_bytes.size()) {
            Location loc;
            loc.member_offset = 52;
            loc.expected = member_id_length;
            loc.actual = member_bytes.size();
            throw RejectException(ErrorCode::TruncatedFrame, "member identifier is truncated", loc);
        }
        uint64_t expected_member_size = uint64_t(kMemberHeaderSize) + member_id_length + body_length;
        if (expected_member_size != member_bytes.size()) {
            Location loc;
            loc.member_offset = 32;
            loc.expected = expected_member_size;
            loc.actual = member_bytes.size();
            throw RejectException(ErrorCode::LengthMismatch,
                                  "member body length does not match supplied member bytes", loc);
        }
        uint32_t actual_header_crc = crc32_ieee(header, 56);
        if (actual_header_crc != header_crc) {
            Location loc;
            loc.member_offset = 56;
            loc.expected = header_crc;
            loc.actual = actual_header_crc;
            loc.phase = "member_header_crc";
            throw RejectException(ErrorCode::ChecksumMismatch, "member header CRC32 mismatch", loc);
        }

        result.member_id.assign(reinterpret_cast<const char*>(header + kMemberHeaderSize),
                               member_id_length);
        result.program_time_ms = program_time;
        result.tool_version = static_cast<uint16_t>(tool_version);
        result.flags = flags;
        result.ordinal = header_ordinal;
        result.declared_uncompressed_size = declared_size;
        (void)header_ordinal;

        ExpansionBudget budget(declared_size, options_);
        result.budget_limit = budget.limit();
        Dictionary dictionary;
        std::vector<uint8_t> field_bytes;
        const uint8_t* body_pointer = header + kMemberHeaderSize + member_id_length;
        std::vector<uint8_t> body(body_pointer, body_pointer + body_length);

        decode_block_list(body, 0, UINT32_MAX, block_count,
                           uint64_t(kMemberHeaderSize) + member_id_length, options_, result,
                           dictionary, budget, field_bytes);

        result.expansion_bytes = budget.used();
        result.field_crc32 = crc32_ieee(field_bytes.data(), field_bytes.size());
        result.verdict = result.overlaps.empty() ? "ok" : "ok_overlap";
    } catch (RejectException& error) {
        apply_reject(result, error, member_bytes, member_start_archive_offset,
                     options_.repro_bytes);
    } catch (std::exception& error) {
        RejectException wrapped(ErrorCode::IoError, std::string("decoder internal failure: ") + error.what());
        apply_reject(result, wrapped, member_bytes, member_start_archive_offset,
                     options_.repro_bytes);
    }

    auto end_time = std::chrono::steady_clock::now();
    result.decode_ns = static_cast<uint64_t>(
        std::chrono::duration_cast<std::chrono::nanoseconds>(end_time - start_time).count());
    return result;
}

ArchiveSummary PuppetDecoder::decode_file(
    const std::string& path, const std::function<void(const MemberResult&)>& sink) const {
    ArchiveSummary summary;
    std::ifstream file(path, std::ios::binary);
    if (!file) {
        ArchiveError archive_error;
        archive_error.code = ErrorCode::IoError;
        archive_error.error_code = error_code_name(archive_error.code);
        archive_error.reason = "cannot open archive: " + path;
        summary.archive_error = archive_error;
        return summary;
    }

    file.seekg(0, std::ios::end);
    summary.file_size = static_cast<uint64_t>(file.tellg());
    file.seekg(0, std::ios::beg);

    std::array<uint8_t, kArchiveHeaderSize> archive_header{};
    file.read(reinterpret_cast<char*>(archive_header.data()), kArchiveHeaderSize);
    size_t header_read = static_cast<size_t>(file.gcount());
    if (header_read < 8 || std::memcmp(archive_header.data(), kArchiveMagic, 8) != 0) {
        ArchiveError archive_error;
        archive_error.code = ErrorCode::BadArchiveMagic;
        archive_error.error_code = error_code_name(archive_error.code);
        archive_error.reason = error_code_message(archive_error.code);
        archive_error.file_size = summary.file_size;
        archive_error.location.archive_offset = 0;
        archive_error.location.member_offset = 0;
        archive_error.location.phase = "archive_magic";
        archive_error.repro_hex = read_file_snippet(path, 0, options_.repro_bytes,
                                                    archive_error.repro_start);
        summary.archive_error = archive_error;
        return summary;
    }
    if (header_read < kArchiveHeaderSize) {
        ArchiveError archive_error;
        archive_error.code = ErrorCode::TruncatedFrame;
        archive_error.error_code = error_code_name(archive_error.code);
        archive_error.reason = "archive header is truncated";
        archive_error.file_size = summary.file_size;
        archive_error.repro_hex = read_file_snippet(path, 0, options_.repro_bytes,
                                                    archive_error.repro_start);
        summary.archive_error = archive_error;
        return summary;
    }

    uint32_t member_count = read_le32(archive_header.data() + 24);
    summary.header_member_count = member_count;
    uint64_t cursor = kArchiveHeaderSize;

    for (uint32_t ordinal = 0; ordinal < member_count; ++ordinal) {
        std::array<uint8_t, kMemberHeaderSize> member_header{};
        file.read(reinterpret_cast<char*>(member_header.data()), kMemberHeaderSize);
        if (file.gcount() != kMemberHeaderSize) {
            MemberResult truncated;
            truncated.ordinal = ordinal;
            truncated.member_start_archive_offset = cursor;
            truncated.member_size = 0;
            truncated.error = ErrorCode::TruncatedFrame;
            truncated.error_code = error_code_name(truncated.error);
            truncated.reason = "member header is truncated at archive end";
            truncated.verdict = "rejected";
            truncated.completed = false;
            truncated.location.archive_offset = cursor;
            truncated.location.member_offset = 0;
            sink(truncated);
            summary.members_seen++;
            summary.rejected_count++;
            ArchiveError archive_error;
            archive_error.code = ErrorCode::TruncatedFrame;
            archive_error.error_code = truncated.error_code;
            archive_error.reason = truncated.reason;
            archive_error.file_size = summary.file_size;
            archive_error.location = truncated.location;
            summary.archive_error = archive_error;
            return summary;
        }

        uint32_t member_id_length = read_le32(member_header.data() + 52);
        uint64_t body_length = read_le64(member_header.data() + 32);
        __int128 total_size = static_cast<__int128>(kMemberHeaderSize) +
                              static_cast<__int128>(member_id_length) +
                              static_cast<__int128>(body_length);
        if (total_size < kMemberHeaderSize ||
            total_size > static_cast<__int128>(options_.max_member_bytes) ||
            static_cast<uint64_t>(total_size) > summary.file_size - cursor) {
            MemberResult bad_frame;
            bad_frame.ordinal = ordinal;
            bad_frame.member_start_archive_offset = cursor;
            bad_frame.error = ErrorCode::LengthMismatch;
            bad_frame.error_code = error_code_name(bad_frame.error);
            bad_frame.reason = "member framing length is invalid or exceeds kernel memory budget";
            bad_frame.verdict = "rejected";
            bad_frame.completed = false;
            bad_frame.location.archive_offset = cursor;
            bad_frame.location.member_offset = 32;
            bad_frame.location.expected = static_cast<uint64_t>(total_size);
            bad_frame.location.actual = summary.file_size - cursor;
            sink(bad_frame);
            summary.members_seen++;
            summary.rejected_count++;
            continue;
        }

        std::vector<uint8_t> member_bytes(kMemberHeaderSize);
        std::memcpy(member_bytes.data(), member_header.data(), kMemberHeaderSize);
        size_t remainder = static_cast<size_t>(total_size - kMemberHeaderSize);
        member_bytes.resize(static_cast<size_t>(total_size));
        file.read(reinterpret_cast<char*>(member_bytes.data() + kMemberHeaderSize),
                  static_cast<std::streamsize>(remainder));
        if (static_cast<size_t>(file.gcount()) != remainder) {
            MemberResult truncated;
            truncated.ordinal = ordinal;
            truncated.member_start_archive_offset = cursor;
            truncated.error = ErrorCode::TruncatedFrame;
            truncated.error_code = error_code_name(truncated.error);
            truncated.reason = "member payload is truncated";
            truncated.verdict = "rejected";
            truncated.completed = false;
            truncated.location.archive_offset = cursor;
            truncated.location.member_offset = 0;
            sink(truncated);
            summary.members_seen++;
            summary.rejected_count++;
            return summary;
        }

        MemberResult result = decode_member(member_bytes, ordinal, cursor);
        cursor += static_cast<uint64_t>(member_bytes.size());
        sink(result);
        summary.members_seen++;
        if (result.error == ErrorCode::None) {
            if (result.overlaps.empty()) ++summary.ok_count;
            else ++summary.overlap_count;
        } else {
            ++summary.rejected_count;
            if (result.error == ErrorCode::DictionaryCycle) ++summary.cycle_count;
            if (result.error == ErrorCode::ExpansionBudget) ++summary.budget_count;
        }
    }

    std::array<uint8_t, kEndMarkerSize> end_marker{};
    file.read(reinterpret_cast<char*>(end_marker.data()), kEndMarkerSize);
    size_t end_read = static_cast<size_t>(file.gcount());
    if (end_read < kEndMarkerSize ||
        std::memcmp(end_marker.data(), kEndMagic, sizeof(kEndMagic)) != 0) {
        ArchiveError archive_error;
        archive_error.code = ErrorCode::EndMarkerMissing;
        archive_error.error_code = error_code_name(archive_error.code);
        archive_error.reason = error_code_message(archive_error.code);
        archive_error.file_size = summary.file_size;
        archive_error.location.archive_offset = cursor;
        archive_error.location.member_offset = cursor;
        archive_error.location.phase = "end_marker";
        archive_error.repro_hex = read_file_snippet(path, summary.file_size,
                                                    options_.repro_bytes,
                                                    archive_error.repro_start);
        summary.archive_error = archive_error;
        return summary;
    }

    uint32_t end_count = read_le32(end_marker.data() + 12);
    if (end_count != member_count) {
        ArchiveError archive_error;
        archive_error.code = ErrorCode::EndMarkerInvalid;
        archive_error.error_code = error_code_name(archive_error.code);
        archive_error.reason = "end marker member count does not match archive header";
        archive_error.file_size = summary.file_size;
        archive_error.location.archive_offset = cursor;
        archive_error.location.member_offset = cursor;
        archive_error.location.expected = member_count;
        archive_error.location.actual = end_count;
        summary.archive_error = archive_error;
    }
    return summary;
}

std::string member_result_json(const MemberResult& result, bool full_fields) {
    std::string out;
    out.reserve(4096);
    out += "{\"ordinal\":";
    out += std::to_string(result.ordinal);
    out += ",\"member_id\":";
    append_json_string(out, result.member_id);
    out += ",\"program_time_ms\":";
    out += std::to_string(result.program_time_ms);
    out += ",\"tool_version\":";
    out += std::to_string(result.tool_version);
    out += ",\"flags\":";
    out += std::to_string(result.flags);
    out += ",\"member_start_archive_offset\":";
    out += std::to_string(result.member_start_archive_offset);
    out += ",\"member_size\":";
    out += std::to_string(result.member_size);
    out += ",\"declared_uncompressed_size\":";
    out += std::to_string(result.declared_uncompressed_size);
    out += ",\"expansion_bytes\":";
    out += std::to_string(result.expansion_bytes);
    out += ",\"budget_limit\":";
    out += std::to_string(result.budget_limit);
    out += ",\"decode_time_ms\":";
    out += std::to_string(result.decode_ns / 1'000'000ULL);
    out += ",\"decode_time_ns\":";
    out += std::to_string(result.decode_ns);
    out += ",\"verdict\":";
    append_json_string(out, result.verdict);
    out += ",\"error_code\":";
    append_json_string(out, result.error_code);
    out += ",\"reason\":";
    append_json_string(out, result.reason);
    out += ",\"completed\":";
    out += result.completed ? "true" : "false";

    out += ",\"location\":{";
    append_key(out, "archive_offset");
    out += std::to_string(result.location.archive_offset);
    out.push_back(',');
    append_key(out, "member_offset");
    out += optional_u64_json(result.location.member_offset);
    out.push_back(',');
    append_key(out, "block_index");
    out += optional_u64_json(result.location.block_index);
    out.push_back(',');
    append_key(out, "block_offset");
    out += optional_u64_json(result.location.block_offset);
    out.push_back(',');
    append_key(out, "payload_offset");
    out += optional_u64_json(result.location.payload_offset);
    out.push_back(',');
    append_key(out, "record_offset");
    out += optional_u64_json(result.location.record_offset);
    out.push_back(',');
    append_key(out, "update_order");
    out += optional_u64_json(result.location.update_order);
    out.push_back(',');
    append_key(out, "entry_id");
    out += optional_u64_json(result.location.entry_id);
    out.push_back(',');
    append_key(out, "field_offset");
    out += optional_u64_json(result.location.field_offset);
    out.push_back(',');
    append_key(out, "expected");
    out += optional_u64_json(result.location.expected);
    out.push_back(',');
    append_key(out, "actual");
    out += optional_u64_json(result.location.actual);
    out.push_back(',');
    append_key(out, "phase");
    append_json_string(out, result.location.phase);
    out += '}';

    out += ",\"repro_start\":";
    out += std::to_string(result.repro_start);
    out += ",\"repro_hex\":";
    append_json_string(out, result.repro_hex);

    out += ",\"blocks\":[";
    for (size_t i = 0; i < result.blocks.size(); ++i) {
        const BlockResult& block = result.blocks[i];
        if (i) out.push_back(',');
        out += "{\"block_index\":";
        out += std::to_string(block.block_index);
        out += ",\"depth\":";
        out += std::to_string(block.depth);
        out += ",\"parent_block_index\":";
        out += block.parent_block_index == UINT32_MAX ? "null"
                                                      : std::to_string(block.parent_block_index);
        out += ",\"encoding\":";
        out += std::to_string(block.encoding);
        out += ",\"flags\":";
        out += std::to_string(block.flags);
        out += ",\"offset\":";
        out += std::to_string(block.offset);
        out += ",\"payload_length\":";
        out += std::to_string(block.payload_length);
        out += ",\"declared_decoded_length\":";
        out += std::to_string(block.declared_decoded_length);
        out += ",\"actual_decoded_length\":";
        out += std::to_string(block.actual_decoded_length);
        out += ",\"payload_crc32\":";
        out += std::to_string(block.payload_crc32);
        out += ",\"header_crc_valid\":";
        out += block.header_crc_valid ? "true" : "false";
        out += ",\"payload_crc_valid\":";
        out += block.payload_crc_valid ? "true" : "false";
        out += ",\"literal_bytes\":";
        out += std::to_string(block.literal_bytes);
        out += ",\"reference_bytes\":";
        out += std::to_string(block.reference_bytes);
        out += ",\"reference_count\":";
        out += std::to_string(block.reference_count);
        out += ",\"update_count\":";
        out += std::to_string(block.update_count);
        out += ",\"references\":[";
        for (size_t reference_index = 0; reference_index < block.references.size();
             ++reference_index) {
            const ReferenceTrace& reference = block.references[reference_index];
            if (reference_index) out.push_back(',');
            out += "{\"payload_offset\":";
            out += std::to_string(reference.payload_offset);
            out += ",\"length\":";
            out += std::to_string(reference.length);
            out += ",\"dictionary_offset\":";
            out += std::to_string(reference.dictionary_offset);
            out += '}';
        }
        out += ']';
        out += '}';
    }
    out += ']';

    out += ",\"cycles\":[";
    for (size_t i = 0; i < result.cycles.size(); ++i) {
        const CycleInfo& cycle = result.cycles[i];
        if (i) out.push_back(',');
        out += "{\"block_index\":";
        out += std::to_string(cycle.block_index);
        out += ",\"block_offset\":";
        out += std::to_string(cycle.block_offset);
        out += ",\"update_order\":";
        out += std::to_string(cycle.update_order);
        out += ",\"entry_id\":";
        out += std::to_string(cycle.entry_id);
        out += ",\"chain_text\":";
        append_json_string(out, cycle.chain_text);
        out += ",\"chain\":[";
        for (size_t j = 0; j < cycle.chain.size(); ++j) {
            const CycleNode& node = cycle.chain[j];
            if (j) out.push_back(',');
            out += "{\"update_order\":";
            out += std::to_string(node.update_order);
            out += ",\"entry_id\":";
            out += std::to_string(node.entry_id);
            out += ",\"block_index\":";
            out += std::to_string(node.block_index);
            out += ",\"block_offset\":";
            out += std::to_string(node.block_offset);
            out += ",\"record_offset\":";
            out += std::to_string(node.record_offset);
            out += ",\"ref_entry_id\":";
            out += optional_u64_json(node.ref_entry_id);
            out += ",\"closing\":";
            out += node.closing ? "true" : "false";
            out += '}';
        }
        out += "]}";
    }
    out += ']';

    out += ",\"overlaps\":[";
    for (size_t i = 0; i < result.overlaps.size(); ++i) {
        const OverlapInfo& overlap = result.overlaps[i];
        if (i) out.push_back(',');
        out += "{\"block_index\":";
        out += std::to_string(overlap.block_index);
        out += ",\"block_offset\":";
        out += std::to_string(overlap.block_offset);
        out += ",\"record_offset\":";
        out += std::to_string(overlap.record_offset);
        out += ",\"update_order_a\":";
        out += std::to_string(overlap.update_order_a);
        out += ",\"entry_id_a\":";
        out += std::to_string(overlap.entry_id_a);
        out += ",\"offset_a\":";
        out += std::to_string(overlap.offset_a);
        out += ",\"length_a\":";
        out += std::to_string(overlap.length_a);
        out += ",\"update_order_b\":";
        out += std::to_string(overlap.update_order_b);
        out += ",\"entry_id_b\":";
        out += std::to_string(overlap.entry_id_b);
        out += ",\"offset_b\":";
        out += std::to_string(overlap.offset_b);
        out += ",\"length_b\":";
        out += std::to_string(overlap.length_b);
        out += ",\"overlap_offset\":";
        out += std::to_string(overlap.overlap_offset);
        out += ",\"overlap_length\":";
        out += std::to_string(overlap.overlap_length);
        out += ",\"kind\":";
        append_json_string(out, overlap.kind);
        out += '}';
    }
    out += ']';

    out += ",\"field_crc32\":";
    out += std::to_string(result.field_crc32);
    out += ",\"fields\":[";
    for (size_t i = 0; i < result.fields.size(); ++i) {
        if (i) out.push_back(',');
        write_field_json(out, result.fields[i], full_fields, 0);
    }
    out += "]}";
    return out;
}

std::string archive_error_json(const ArchiveError& error) {
    std::string out = "{\"type\":\"archive_error\",\"error_code\":";
    append_json_string(out, error.error_code);
    out += ",\"reason\":";
    append_json_string(out, error.reason);
    out += ",\"file_size\":";
    out += std::to_string(error.file_size);
    out += ",\"repro_start\":";
    out += std::to_string(error.repro_start);
    out += ",\"repro_hex\":";
    append_json_string(out, error.repro_hex);
    out += ",\"location\":{";
    append_key(out, "archive_offset");
    out += std::to_string(error.location.archive_offset);
    out.push_back(',');
    append_key(out, "member_offset");
    out += optional_u64_json(error.location.member_offset);
    out.push_back(',');
    append_key(out, "phase");
    append_json_string(out, error.location.phase);
    out += "}}";
    return out;
}

ArchiveIndex index_archive(const std::string& path) {
    ArchiveIndex index;
    std::ifstream file(path, std::ios::binary);
    if (!file) throw std::runtime_error("cannot open archive: " + path);
    file.seekg(0, std::ios::end);
    index.file_size = static_cast<uint64_t>(file.tellg());
    file.seekg(0, std::ios::beg);

    uint8_t header[kArchiveHeaderSize]{};
    file.read(reinterpret_cast<char*>(header), kArchiveHeaderSize);
    if (file.gcount() != kArchiveHeaderSize ||
        std::memcmp(header, kArchiveMagic, sizeof(kArchiveMagic)) != 0) {
        throw std::runtime_error("bad archive magic or truncated header");
    }
    index.member_count = read_le32(header + 24);
    uint64_t cursor = kArchiveHeaderSize;
    for (uint32_t ordinal = 0; ordinal < index.member_count; ++ordinal) {
        uint8_t member_header[kMemberHeaderSize]{};
        uint64_t member_offset = static_cast<uint64_t>(file.tellg());
        file.read(reinterpret_cast<char*>(member_header), kMemberHeaderSize);
        if (file.gcount() != kMemberHeaderSize) throw std::runtime_error("truncated member header");
        uint32_t id_length = read_le32(member_header + 52);
        uint64_t body_length = read_le64(member_header + 32);
        uint64_t member_size = kMemberHeaderSize + uint64_t(id_length) + body_length;
        MemberSpan span;
        span.ordinal = ordinal;
        span.archive_offset = member_offset;
        span.member_size = member_size;
        if (id_length > 0 && id_length < 4096) {
            span.member_id.resize(id_length);
            file.read(span.member_id.data(), static_cast<std::streamsize>(id_length));
        }
        file.seekg(static_cast<std::streamoff>(body_length), std::ios::cur);
        index.members.push_back(span);
        cursor += member_size;
    }
    index.end_marker_offset = cursor;
    return index;
}

uint64_t split_archive(const std::string& input_path, const std::string& output_directory,
                       uint32_t batch_size) {
    ArchiveIndex index = index_archive(input_path);
    std::filesystem::create_directories(output_directory);
    std::ifstream input(input_path, std::ios::binary);
    if (!input) throw std::runtime_error("cannot open input archive");

    uint8_t archive_header[kArchiveHeaderSize]{};
    input.read(reinterpret_cast<char*>(archive_header), kArchiveHeaderSize);

    uint32_t effective_batch = batch_size == 0 ? index.member_count : batch_size;
    if (effective_batch == 0) effective_batch = 1;
    uint64_t files_written = 0;

    for (uint32_t start = 0; start < index.member_count; start += effective_batch) {
        uint32_t end = std::min<uint32_t>(index.member_count, start + effective_batch);
        std::string filename = "batch_" + std::string(4 - std::min<size_t>(4, std::to_string(start).size()), '0') +
                               std::to_string(start) + "-" +
                               std::string(4 - std::min<size_t>(4, std::to_string(end - 1).size()), '0') +
                               std::to_string(end - 1) + ".paf";
        std::string output_path = output_directory + "/" + filename;
        std::ofstream output(output_path, std::ios::binary | std::ios::trunc);
        if (!output) throw std::runtime_error("cannot create batch archive: " + output_path);

        uint8_t header_copy[kArchiveHeaderSize];
        std::memcpy(header_copy, archive_header, kArchiveHeaderSize);
        write_le32(header_copy + 24, end - start);
        output.write(reinterpret_cast<const char*>(header_copy), kArchiveHeaderSize);
        uint32_t prefix_state = 0xFFFFFFFFU;
        prefix_state = crc_accumulate(prefix_state, header_copy, kArchiveHeaderSize);
        uint64_t prefix_length = kArchiveHeaderSize;

        std::vector<uint8_t> copy_buffer(1 << 20);
        for (uint32_t i = start; i < end; ++i) {
            const MemberSpan& span = index.members[i];
            input.seekg(static_cast<std::streamoff>(span.archive_offset), std::ios::beg);
            uint64_t remaining = span.member_size;
            while (remaining > 0) {
                size_t chunk = static_cast<size_t>(std::min<uint64_t>(copy_buffer.size(), remaining));
                input.read(reinterpret_cast<char*>(copy_buffer.data()), static_cast<std::streamsize>(chunk));
                size_t read_count = static_cast<size_t>(input.gcount());
                output.write(reinterpret_cast<const char*>(copy_buffer.data()),
                             static_cast<std::streamsize>(read_count));
                prefix_state = crc_accumulate(prefix_state, copy_buffer.data(), read_count);
                remaining -= read_count;
            }
            prefix_length += span.member_size;
        }

        uint8_t end_marker[kEndMarkerSize]{};
        std::memcpy(end_marker, kEndMagic, sizeof(kEndMagic));
        write_le16(end_marker + 8, 1);
        write_le16(end_marker + 10, kEndMarkerSize);
        write_le32(end_marker + 12, end - start);
        write_le32(end_marker + 16, 0);
        write_le32(end_marker + 20, crc_finish(prefix_state));
        write_le64(end_marker + 24, prefix_length);
        uint32_t marker_crc = crc32_ieee(end_marker, 32);
        write_le32(end_marker + 32, marker_crc);
        output.write(reinterpret_cast<const char*>(end_marker), kEndMarkerSize);
        ++files_written;
    }
    return files_written;
}

}  // namespace puppet_archive
