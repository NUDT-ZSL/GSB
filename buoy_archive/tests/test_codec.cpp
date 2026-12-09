// 编解码器与字典解析的最小往返自测（不依赖第三方）
#include "../src/core/codec.hpp"
#include "../src/core/format.hpp"
#include <cassert>
#include <cstdio>

using namespace ba;

int main() {
    std::vector<DictEntry> dict = {
        {0, "TLR1"}, {1, std::string(3, '\0')}, {2, "wave"}
    };
    std::string payload;
    payload += "TLR1";
    payload.push_back(0); payload.push_back(0); payload.push_back(0);
    payload += "wave-wave-wave";
    for (int i = 0; i < 40; ++i) payload.push_back(static_cast<char>(i * 7 + 1));

    std::vector<Token> chain = compressString(payload, dict);
    std::vector<u8> block = encodeBlock(7, chain);
    u32 blockLen = rdLe32(block.data() + 0);
    u16 blockId = rdLe16(block.data() + 4);
    u16 bitLen = rdLe16(block.data() + 6);
    assert(blockId == 7);
    assert(blockLen == block.size());

    DecodedChain dc = decodeChain(block.data() + 8, block.size() - 8, bitLen);
    assert(dc.sawEnd && !dc.truncated);
    assert(dc.tokens.size() == chain.size());
    for (std::size_t i = 0; i < chain.size(); ++i) {
        assert(dc.tokens[i].kind == chain[i].kind);
        if (chain[i].kind == 0) assert(dc.tokens[i].byte == chain[i].byte);
        else assert(dc.tokens[i].slot == chain[i].slot);
    }

    // 展开并比对原始负载
    std::string expanded;
    std::unordered_map<u32, std::string> m;
    for (auto& e : dict) m[e.slot] = e.phrase;
    u32 refCount = 0;
    for (const Token& t : dc.tokens) {
        if (t.kind == 0) expanded.push_back(static_cast<char>(t.byte));
        else { expanded += m.at(t.slot); ++refCount; }
    }
    assert(expanded == payload);
    std::printf("[test_codec] ok: tokens=%zu refs=%u payload=%zu bytes\n",
                chain.size(), refCount, payload.size());

    // 截断检测：去掉块尾若干字节后必须报告 truncated
    std::vector<u8> cut = block;
    cut.resize(cut.size() - 3);
    DecodedChain dc2 = decodeChain(cut.data() + 8, cut.size() - 8, bitLen);
    assert(dc2.truncated);
    std::printf("[test_codec] truncation detection ok\n");
    return 0;
}
