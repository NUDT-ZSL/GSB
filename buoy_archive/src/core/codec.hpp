#pragma once

#include "common.hpp"
#include <unordered_map>
#include <string_view>

namespace ba {

// 内层比特流：块内 token 链的前缀编码（低位先打包）。
//   LITERAL : 1 bit tag=0 + 8 bit 字节
//   DICTREF : 2 bit tag=10 + 16 bit 字典槽位
//   END     : 2 bit tag=11
// 链位置 chainPos = token 在链中的序号（END 不计），refSeq = 块内第几个 DICTREF。

struct Token {
    int kind = 0;          // 0=LITERAL, 1=DICTREF
    u8 byte = 0;
    u32 slot = 0;
};

struct DictEntry {
    u32 slot = 0;
    std::string phrase;
};

class BitWriter {
public:
    std::vector<u8> bytes;
    void writeBits(u32 value, int nbits);
    // 结束并按字节填充，返回有效比特数
    int finish();
private:
    u8 cur_ = 0;
    int used_ = 0;
    int totalBits_ = 0;
};

class BitReader {
public:
    BitReader(const u8* data, std::size_t byteLen, int bitLen)
        : data_(data), byteLen_(byteLen), bitLen_(bitLen) {}
    bool readBits(int nbits, u32& out);
    int bitPos() const { return bitPos_; }
    bool atEnd() const { return bitPos_ >= bitLen_; }
private:
    const u8* data_;
    std::size_t byteLen_;
    int bitLen_;
    int bitPos_ = 0;
};

// 编码一个块（含 8 字节块头：blockLen u32 / blockId u16 / bitLen u16）
std::vector<u8> encodeBlock(u16 blockId, const std::vector<Token>& chain);

struct DecodedChain {
    std::vector<Token> tokens;
    bool sawEnd = false;
    bool truncated = false;
    std::string error;
};

// 解码块内比特流（blockBytes 指向块头之后的比特字节，bitByteLen 为块内字节数）
DecodedChain decodeChain(const u8* bitBytes, std::size_t bitByteLen, int bitLen);

// 贪心最长匹配压缩：把逻辑字节流编码成 token 链（仅引用有效字典槽）
std::vector<Token> compressBytes(const u8* data, std::size_t len,
                                 const std::vector<DictEntry>& effectiveDict);
std::vector<Token> compressString(const std::string& s,
                                  const std::vector<DictEntry>& effectiveDict);

// 把共享表 + 成员本地覆写合并为生效字典列表（同名槽以本地为准）
std::vector<DictEntry> effectiveDictionary(const std::vector<DictEntry>& shared,
                                         const std::vector<DictEntry>& localOverride);

} // namespace ba
