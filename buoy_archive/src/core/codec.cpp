#include "codec.hpp"

namespace ba {

void BitWriter::writeBits(u32 value, int nbits) {
    for (int i = 0; i < nbits; ++i) {
        u32 bit = (value >> i) & 1u; // 低位先写
        cur_ |= static_cast<u8>(bit << used_);
        ++used_;
        ++totalBits_;
        if (used_ == 8) {
            bytes.push_back(cur_);
            cur_ = 0;
            used_ = 0;
        }
    }
}

int BitWriter::finish() {
    if (used_ > 0) {
        bytes.push_back(cur_);
        cur_ = 0;
        used_ = 0;
    }
    return totalBits_;
}

bool BitReader::readBits(int nbits, u32& out) {
    out = 0;
    for (int i = 0; i < nbits; ++i) {
        if (bitPos_ >= bitLen_) return false;
        int byteIdx = bitPos_ / 8;
        int bitIdx = bitPos_ % 8;
        if (byteIdx >= static_cast<int>(byteLen_)) return false;
        u32 bit = (data_[byteIdx] >> bitIdx) & 1u;
        out |= bit << i;
        ++bitPos_;
    }
    return true;
}

std::vector<u8> encodeBlock(u16 blockId, const std::vector<Token>& chain) {
    BitWriter bw;
    for (const Token& tk : chain) {
        if (tk.kind == 1) {
            // 流内顺序须为 1,0（BitWriter 按数值低位先写，故传 0b01）
            bw.writeBits(0b01, 2);      // DICTREF tag (stream bits 10)
            bw.writeBits(tk.slot & 0xFFFFu, 16);
        } else {
            bw.writeBits(0b0, 1);       // LITERAL tag
            bw.writeBits(tk.byte, 8);
        }
    }
    bw.writeBits(0b11, 2);              // END
    int bitLen = bw.finish();
    std::vector<u8> block(8 + bw.bytes.size(), 0);
    u32 blockLen = static_cast<u32>(block.size());
    wrLe32(block.data() + 0, blockLen);
    wrLe16(block.data() + 4, blockId);
    wrLe16(block.data() + 6, static_cast<u16>(bitLen));
    std::memcpy(block.data() + 8, bw.bytes.data(), bw.bytes.size());
    return block;
}

DecodedChain decodeChain(const u8* bitBytes, std::size_t bitByteLen, int bitLen) {
    DecodedChain dc;
    BitReader br(bitBytes, bitByteLen, bitLen);
    while (true) {
        u32 tag0 = 0;
        if (!br.readBits(1, tag0)) {
            dc.truncated = true;
            dc.error = "bitstream ended before token tag";
            return dc;
        }
        if (tag0 == 0) {
            u32 b = 0;
            if (!br.readBits(8, b)) { dc.truncated = true; dc.error = "truncated literal byte"; return dc; }
            Token tk;
            tk.kind = 0;
            tk.byte = static_cast<u8>(b);
            dc.tokens.push_back(tk);
            continue;
        }
        u32 tag1 = 0;
        if (!br.readBits(1, tag1)) { dc.truncated = true; dc.error = "truncated token tag"; return dc; }
        if (tag1 == 1) {
            dc.sawEnd = true;
            return dc;
        }
        // tag == 10 : DICTREF
        u32 slot = 0;
        if (!br.readBits(16, slot)) { dc.truncated = true; dc.error = "truncated dict slot"; return dc; }
        Token tk;
        tk.kind = 1;
        tk.slot = slot;
        dc.tokens.push_back(tk);
    }
}

std::vector<DictEntry> effectiveDictionary(const std::vector<DictEntry>& shared,
                                         const std::vector<DictEntry>& localOverride) {
    std::unordered_map<u32, std::string> merged;
    merged.reserve(shared.size() + localOverride.size() * 2);
    for (const auto& e : shared) merged[e.slot] = e.phrase;
    for (const auto& e : localOverride) merged[e.slot] = e.phrase; // 本地同名覆写
    std::vector<DictEntry> out;
    out.reserve(merged.size());
    for (auto& kv : merged) out.push_back({kv.first, kv.second});
    std::sort(out.begin(), out.end(), [](const DictEntry& a, const DictEntry& b) {
        return a.slot < b.slot;
    });
    return out;
}

std::vector<Token> compressBytes(const u8* data, std::size_t len,
                               const std::vector<DictEntry>& effectiveDict) {
    std::unordered_map<std::string_view, u32> phraseSlot;
    phraseSlot.reserve(effectiveDict.size() * 2 + 1);
    int maxPhraseLen = 0;
    for (const DictEntry& de : effectiveDict) {
        if (de.phrase.size() < 2) continue;
        phraseSlot.emplace(std::string_view(de.phrase.data(), de.phrase.size()), de.slot);
        maxPhraseLen = std::max(maxPhraseLen, static_cast<int>(de.phrase.size()));
    }
    std::vector<Token> chain;
    std::size_t pos = 0;
    while (pos < len) {
        int upper = std::min(maxPhraseLen, static_cast<int>(len - pos));
        int bestLen = 0;
        u32 bestSlot = 0;
        for (int L = upper; L >= 2; --L) {
            std::string_view key(reinterpret_cast<const char*>(data + pos),
                                  static_cast<std::size_t>(L));
            auto it = phraseSlot.find(key);
            if (it != phraseSlot.end()) {
                bestLen = L;
                bestSlot = it->second;
                break;
            }
        }
        if (bestLen >= 2) {
            Token tk;
            tk.kind = 1;
            tk.slot = bestSlot;
            chain.push_back(tk);
            pos += static_cast<std::size_t>(bestLen);
        } else {
            Token tk;
            tk.kind = 0;
            tk.byte = data[pos];
            chain.push_back(tk);
            ++pos;
        }
    }
    return chain;
}

std::vector<Token> compressString(const std::string& s,
                                const std::vector<DictEntry>& effectiveDict) {
    return compressBytes(reinterpret_cast<const u8*>(s.data()), s.size(), effectiveDict);
}

} // namespace ba
