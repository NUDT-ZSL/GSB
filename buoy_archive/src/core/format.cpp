#include "format.hpp"

#include <cstring>

namespace ba {

// ---------------- 卷序列化 ----------------

namespace {
struct ByteBuf {
    std::vector<u8> b;
    void u8v(u8 v) { b.push_back(v); }
    void u16v(u16 v) { u8 p[2]; wrLe16(p, v); b.insert(b.end(), p, p + 2); }
    void u32v(u32 v) { u8 p[4]; wrLe32(p, v); b.insert(b.end(), p, p + 4); }
    void u64v(u64 v) { u8 p[8]; wrLe64(p, v); b.insert(b.end(), p, p + 8); }
    void i64v(i64 v) { u64v(static_cast<u64>(v)); }
    void bytes(const void* p, std::size_t n) {
        const u8* q = static_cast<const u8*>(p);
        b.insert(b.end(), q, q + n);
    }
};

std::size_t dictEntrySize(const DictEntry& e) { return 4 + 2 + e.phrase.size(); }
std::size_t localSectionSize(const std::vector<DictEntry>& local) {
    std::size_t n = 4;
    for (const auto& e : local) n += dictEntrySize(e);
    return n;
}

void appendDictSection(ByteBuf& out, const std::vector<DictEntry>& dict) {
    out.u32v(static_cast<u32>(dict.size()));
    for (const auto& e : dict) {
        out.u32v(e.slot);
        out.u16v(static_cast<u16>(e.phrase.size()));
        out.bytes(e.phrase.data(), e.phrase.size());
    }
}
} // namespace

std::vector<u8> buildVolumeBytes(u32 seed, i64 baseTimeSec, u32 slotDurationSec,
                                 const std::vector<BuoyInfo>& buoys,
                                 const std::vector<SlotInfo>& slots,
                                 const std::vector<DictEntry>& sharedDict,
                                 const std::vector<MemberFrame>& members,
                                 VolumeLayout* layoutOut) {
    const u32 B = static_cast<u32>(buoys.size());
    const u32 S = static_cast<u32>(slots.size());
    const u32 M = static_cast<u32>(members.size());
    const u32 D = static_cast<u32>(sharedDict.size());

    std::size_t dictBytes = 4;
    for (const auto& e : sharedDict) dictBytes += dictEntrySize(e);
    const u32 extLen = static_cast<u32>(B * 12 + S * 20 + dictBytes + 4 + M * 44);
    const u64 headerTotal = VOL_FIXED_SIZE + extLen;

    std::vector<u64> offsets(M);
    u64 cursor = headerTotal;
    for (u32 i = 0; i < M; ++i) {
        offsets[i] = cursor;
        cursor += members[i].bytes.size();
    }
    if (layoutOut) {
        layoutOut->frameOffset = offsets;
        layoutOut->totalBytes = cursor;
    }

    ByteBuf hdr;
    hdr.bytes(VOL_MAGIC, 8);
    hdr.u32v(VOL_VERSION);
    hdr.u32v(seed);
    hdr.u32v(0); // flags
    hdr.u32v(B);
    hdr.u32v(S);
    hdr.u32v(M);
    hdr.u32v(D);
    hdr.i64v(baseTimeSec);
    hdr.u32v(slotDurationSec);
    hdr.u32v(extLen);
    while (hdr.b.size() < VOL_FIXED_SIZE) hdr.u8v(0);
    if (hdr.b.size() != VOL_FIXED_SIZE) fail("fixed header size mismatch");

    ByteBuf ext;
    for (const auto& b : buoys) {
        ext.u32v(b.id);
        char code[8]{};
        std::strncpy(code, b.code, 8);
        ext.bytes(code, 8);
    }
    for (const auto& s : slots) {
        ext.u32v(s.id);
        ext.i64v(s.startSec);
        ext.i64v(s.endSec);
    }
    appendDictSection(ext, sharedDict);

    ext.u32v(M); // 成员目录计数
    for (u32 i = 0; i < M; ++i) {
        const MemberFrame& m = members[i];
        ext.u32v(m.uid);
        ext.u32v(m.buoyId);
        ext.u32v(m.slotId);
        ext.u32v(m.flags);
        ext.u64v(offsets[i]);
        ext.u64v(static_cast<u64>(m.bytes.size()));
        ext.u32v(m.payloadDeclLen);
        ext.u32v(m.blockCount);
        ext.u32v(m.crc32);
    }
    if (ext.b.size() != extLen) fail("extension length mismatch");

    std::vector<u8> file;
    file.reserve(static_cast<std::size_t>(cursor));
    file.insert(file.end(), hdr.b.begin(), hdr.b.end());
    file.insert(file.end(), ext.b.begin(), ext.b.end());
    for (const auto& m : members) file.insert(file.end(), m.bytes.begin(), m.bytes.end());
    return file;
}

namespace {

bool parseExt(VolumeInfo& info, const u8* p, std::size_t n) {
    std::size_t pos = 0;
    auto need = [&](std::size_t k) -> bool { return pos + k <= n; };
    // 浮标表
    info.buoys.resize(info.buoyCount);
    for (u32 i = 0; i < info.buoyCount; ++i) {
        if (!need(12)) return false;
        info.buoys[i].id = rdLe32(p + pos);
        std::memcpy(info.buoys[i].code, p + pos + 4, 8);
        info.buoys[i].code[7] = '\0';
        pos += 12;
        info.buoyMap[info.buoys[i].id] = &info.buoys[i];
    }
    // 时段表
    info.slots.resize(info.slotCount);
    for (u32 i = 0; i < info.slotCount; ++i) {
        if (!need(20)) return false;
        info.slots[i].id = rdLe32(p + pos);
        info.slots[i].startSec = rdLeI64(p + pos + 4);
        info.slots[i].endSec = rdLeI64(p + pos + 12);
        pos += 20;
        info.slotMap[info.slots[i].id] = &info.slots[i];
    }
    // 共享字典
    if (!need(4)) return false;
    u32 dictCount = rdLe32(p + pos);
    pos += 4;
    info.sharedDictCount = dictCount;
    info.dict.reserve(dictCount);
    for (u32 i = 0; i < dictCount; ++i) {
        if (!need(6)) return false;
        DictEntry e;
        e.slot = rdLe32(p + pos);
        u16 plen = rdLe16(p + pos + 4);
        pos += 6;
        if (!need(plen)) return false;
        e.phrase.assign(reinterpret_cast<const char*>(p + pos), plen);
        pos += plen;
        info.dict.push_back(e);
        info.sharedMap[e.slot] = e.phrase;
    }
    // 成员目录
    if (!need(4)) return false;
    u32 dirCount = rdLe32(p + pos);
    pos += 4;
    info.memberCount = dirCount;
    info.dir.resize(dirCount);
    for (u32 i = 0; i < dirCount; ++i) {
        if (!need(44)) return false;
        DirEntry& d = info.dir[i];
        d.uid = rdLe32(p + pos + 0);
        d.buoyId = rdLe32(p + pos + 4);
        d.slotId = rdLe32(p + pos + 8);
        d.flags = rdLe32(p + pos + 12);
        d.frameOffset = rdLe64(p + pos + 16);
        d.frameSize = rdLe64(p + pos + 24);
        d.payloadDeclLen = rdLe32(p + pos + 32);
        d.blockCount = rdLe32(p + pos + 36);
        d.crc32 = rdLe32(p + pos + 40);
        pos += 44;
    }
    return pos <= n;
}

VolumeInfo parseHeaderBuffer(const u8* hdr, const u8* ext, std::size_t extLen) {
    if (std::memcmp(hdr, VOL_MAGIC, 8) != 0) fail("bad volume magic");
    VolumeInfo info;
    info.version = rdLe32(hdr + 8);
    info.seed = rdLe32(hdr + 12);
    info.flags = rdLe32(hdr + 16);
    info.buoyCount = rdLe32(hdr + 20);
    info.slotCount = rdLe32(hdr + 24);
    info.memberCount = rdLe32(hdr + 28);
    info.sharedDictCount = rdLe32(hdr + 32);
    info.baseTimeSec = rdLeI64(hdr + 36);
    info.slotDurationSec = rdLe32(hdr + 44);
    info.headerExtLen = rdLe32(hdr + 48);
    if (info.headerExtLen != extLen) fail("header ext length mismatch");
    if (!parseExt(info, ext, extLen)) fail("truncated volume extension tables");
    return info;
}
} // namespace

VolumeInfo parseVolumeInfo(const std::vector<u8>& fileBytes) {
    if (fileBytes.size() < VOL_FIXED_SIZE) fail("file too small for volume header");
    u32 extLen = rdLe32(fileBytes.data() + 48);
    if (VOL_FIXED_SIZE + extLen > fileBytes.size()) fail("volume extension beyond EOF");
    return parseHeaderBuffer(fileBytes.data(), fileBytes.data() + VOL_FIXED_SIZE, extLen);
}

bool VolumeReader::open(const std::string& path) {
    in_.open(path, std::ios::binary);
    if (!in_) return false;
    in_.seekg(0, std::ios::end);
    std::streamoff sz = in_.tellg();
    if (sz < 0) return false;
    fileSize_ = static_cast<u64>(sz);
    in_.seekg(0, std::ios::beg);
    std::vector<u8> hdr(VOL_FIXED_SIZE);
    in_.read(reinterpret_cast<char*>(hdr.data()), VOL_FIXED_SIZE);
    if (!in_) return false;
    if (std::memcmp(hdr.data(), VOL_MAGIC, 8) != 0) fail("bad volume magic: " + path);
    u32 extLen = rdLe32(hdr.data() + 48);
    if (static_cast<u64>(VOL_FIXED_SIZE) + extLen > fileSize_) fail("volume extension beyond EOF");
    std::vector<u8> ext(extLen);
    if (extLen > 0) {
        in_.read(reinterpret_cast<char*>(ext.data()), extLen);
        if (!in_) fail("cannot read volume extension");
    }
    info_ = parseHeaderBuffer(hdr.data(), ext.data(), extLen);
    return true;
}

std::vector<u8> VolumeReader::readRange(u64 offset, u64 len) {
    std::vector<u8> out(static_cast<std::size_t>(len));
    in_.clear();
    in_.seekg(static_cast<std::streamoff>(offset), std::ios::beg);
    if (len > 0) {
        in_.read(reinterpret_cast<char*>(out.data()), static_cast<std::streamsize>(len));
        if (!in_ && !in_.eof()) fail("short read at offset " + std::to_string(offset));
    }
    return out;
}

std::vector<u8> VolumeReader::readFrame(u32 uid) {
    if (uid >= info_.dir.size()) fail("uid out of directory range");
    const DirEntry& d = info_.dir[uid];
    return readRange(d.frameOffset, d.frameSize);
}

std::vector<u8> VolumeReader::readFrameAt(u32 dirIndex) {
    if (dirIndex >= info_.dir.size()) fail("directory index out of range");
    const DirEntry& d = info_.dir[dirIndex];
    return readRange(d.frameOffset, d.frameSize);
}

// ---------------- 成员帧构建 ----------------

std::vector<u8> buildFrame(u32 uid, u32 buoyId, u32 slotId, u32 flags,
                           const std::vector<DictEntry>& localDict,
                           const std::vector<std::vector<u8>>& blocks,
                           u32* outPayloadLen, u32* outCrc) {
    ByteBuf payload;
    appendDictSection(payload, localDict);
    for (const auto& blk : blocks) payload.bytes(blk.data(), blk.size());
    u32 payloadLen = static_cast<u32>(payload.b.size());
    u32 crc = crc32Buf(payload.b.data(), payload.b.size());
    if (outPayloadLen) *outPayloadLen = payloadLen;
    if (outCrc) *outCrc = crc;

    std::vector<u8> frame(FRAME_HDR_SIZE + payload.b.size(), 0);
    std::memcpy(frame.data() + 0, FRAME_MAGIC, 4);
    wrLe32(frame.data() + 4, static_cast<u32>(frame.size())); // frameLen
    wrLe32(frame.data() + 8, payloadLen);                   // 长度前缀
    wrLe32(frame.data() + 12, static_cast<u32>(blocks.size()));
    wrLe32(frame.data() + 16, static_cast<u32>(localDict.size()));
    wrLe32(frame.data() + 20, crc);
    wrLe32(frame.data() + 24, flags);
    wrLe32(frame.data() + 28, 0);
    std::memcpy(frame.data() + FRAME_HDR_SIZE, payload.b.data(), payload.b.size());
    (void)uid; (void)buoyId; (void)slotId;
    return frame;
}

std::vector<u32> computeBlockOffsets(const std::vector<DictEntry>& localDict,
                                    const std::vector<std::vector<u8>>& blocks) {
    std::vector<u32> offs;
    u32 cur = FRAME_HDR_SIZE + static_cast<u32>(localSectionSize(localDict));
    for (const auto& blk : blocks) {
        offs.push_back(cur);
        cur += static_cast<u32>(blk.size());
    }
    return offs;
}

// ---------------- 核心记录 ----------------

bool parseCoreRecord(const std::string& bytes, CoreRecord& out) {
    if (bytes.size() < 26) return false;
    const u8* p = reinterpret_cast<const u8*>(bytes.data());
    if (std::memcmp(p, REC_MAGIC, 4) != 0) return false;
    out.valid = true;
    out.buoyId = rdLe32(p + 4);
    out.timestampSec = rdLeI64(p + 8);
    out.waveHeightMm = rdLeI32(p + 16);
    out.windSpeedDmps = rdLeI32(p + 20);
    out.sampleCount = rdLe16(p + 24);
    return true;
}

// ---------------- 成员帧解析 ----------------

ParsedMember parseMemberFrame(const DirEntry& dir, const std::vector<u8>& frame,
                              const VolumeInfo& vol, bool keepAllRefs) {
    ParsedMember pm;
    pm.uid = dir.uid;
    pm.buoyId = dir.buoyId;
    pm.slotId = dir.slotId;

    if (frame.size() < 4 || std::memcmp(frame.data(), FRAME_MAGIC, 4) != 0) {
        pm.category = CAT_BAD_MAGIC;
        pm.categoryDetail = "frame magic mismatch at member offset 0";
        return pm;
    }
    pm.magicOk = true;
    if (frame.size() < FRAME_HDR_SIZE) {
        pm.category = CAT_FRAME_TRUNC;
        pm.categoryDetail = "frame header shorter than 32 bytes";
        return pm;
    }

    const u8* fp = frame.data();
    u32 declFrameLen = rdLe32(fp + 4);
    u32 declPayloadLen = rdLe32(fp + 8);
    u32 blockCount = rdLe32(fp + 12);
    u32 localCount = rdLe32(fp + 16);
    u32 frameCrc = rdLe32(fp + 20);
    u32 frameFlags = rdLe32(fp + 24);
    (void)frameFlags;

    const u32 actualSize = static_cast<u32>(frame.size());
    bool physTrunc = declFrameLen > actualSize;

    // 长度前缀与帧总长自洽性检查（注入的长度前缀篡改在此命中）
    if (declFrameLen < FRAME_HDR_SIZE || declPayloadLen != declFrameLen - FRAME_HDR_SIZE) {
        pm.category = CAT_LEN_PREFIX;
        pm.categoryDetail = "payload length prefix " + std::to_string(declPayloadLen) +
                            " inconsistent with frame length " + std::to_string(declFrameLen);
        return pm;
    }

    // CRC 校验（完整帧）
    if (!physTrunc) {
        u32 crcRegionLen = declPayloadLen;
        if (FRAME_HDR_SIZE + crcRegionLen <= actualSize) {
            u32 calc = crc32Buf(fp + FRAME_HDR_SIZE, crcRegionLen);
            if (calc != frameCrc) {
                pm.category = CAT_CRC;
                pm.categoryDetail = "payload crc mismatch";
                return pm;
            }
        }
    }

    // 本地字典段
    std::size_t cursor = FRAME_HDR_SIZE;
    if (cursor + 4 > frame.size()) {
        pm.category = CAT_FRAME_TRUNC;
        pm.categoryDetail = "local dict section count truncated";
        return pm;
    }
    u32 localSectionCount = rdLe32(fp + cursor);
    cursor += 4;
    if (localSectionCount != localCount) {
        pm.category = CAT_LEN_PREFIX;
        pm.categoryDetail = "local dict count header/section mismatch";
        return pm;
    }
    for (u32 i = 0; i < localCount; ++i) {
        if (cursor + 6 > frame.size()) {
            pm.category = CAT_FRAME_TRUNC;
            pm.categoryDetail = "local dict header truncated";
            return pm;
        }
        DictEntry le;
        le.slot = rdLe32(fp + cursor);
        u16 plen = rdLe16(fp + cursor + 4);
        cursor += 6;
        if (cursor + plen > frame.size()) {
            pm.category = CAT_FRAME_TRUNC;
            pm.categoryDetail = "local dict phrase truncated";
            return pm;
        }
        le.phrase.assign(reinterpret_cast<const char*>(fp + cursor), plen);
        cursor += plen;
        pm.localDict.push_back(le);
    }
    pm.hasLocalOverride = !pm.localDict.empty();
    std::unordered_map<u32, std::string> localMap;
    for (const auto& e : pm.localDict) localMap[e.slot] = e.phrase;

    std::vector<std::string> blockDecompressed;
    blockDecompressed.reserve(blockCount);

    for (u32 bi = 0; bi < blockCount; ++bi) {
        if (cursor + BLOCK_HDR_SIZE > frame.size()) {
            pm.category = CAT_BIT_TRUNC;
            pm.categoryDetail = "block header truncated at block " + std::to_string(bi);
            return pm;
        }
        u32 blockLen = rdLe32(fp + cursor + 0);
        u16 blockId = rdLe16(fp + cursor + 4);
        u16 bitLen = rdLe16(fp + cursor + 6);
        u32 blockOffset = static_cast<u32>(cursor);
        if (blockLen < BLOCK_HDR_SIZE) {
            pm.category = CAT_LEN_PREFIX;
            pm.categoryDetail = "block length below header size";
            return pm;
        }
        std::size_t frameRemain = frame.size() - cursor;
        u32 blockAvail = std::min<u32>(blockLen, static_cast<u32>(frameRemain));
        bool blockOverrun = blockLen > frameRemain;
        std::size_t bitByteLen = blockAvail - BLOCK_HDR_SIZE;
        const u8* bitPtr = fp + cursor + BLOCK_HDR_SIZE;

        DecodedChain dc = decodeChain(bitPtr, bitByteLen, static_cast<int>(bitLen));
        std::string expanded;
        u32 refSeq = 0;
        for (std::size_t cp = 0; cp < dc.tokens.size(); ++cp) {
            const Token& tk = dc.tokens[cp];
            if (tk.kind == 0) {
                expanded.push_back(static_cast<char>(tk.byte));
                continue;
            }
            ++pm.totalRefs;
            RefHit hit;
            hit.uid = dir.uid;
            hit.blockIndex = blockId;
            hit.blockOffset = blockOffset;
            hit.chainPos = static_cast<u32>(cp);
            hit.refSeq = refSeq++;
            hit.dictSlot = tk.slot;
            hit.absOffset = dir.frameOffset + blockOffset;
            auto lit = localMap.find(tk.slot);
            bool isLocal = lit != localMap.end();
            auto sit = isLocal ? vol.sharedMap.end() : vol.sharedMap.find(tk.slot);
            bool isOob = !isLocal && sit == vol.sharedMap.end();
            if (isOob) {
                hit.resolution = "oob";
                pm.violations.push_back(hit);
                if (keepAllRefs) pm.allRefs.push_back(hit);
            } else {
                if (isLocal) {
                    hit.resolution = "local";
                    expanded += lit->second;
                } else {
                    hit.resolution = "shared";
                    expanded += sit->second;
                }
                if (keepAllRefs) pm.allRefs.push_back(hit);
            }
        }
        blockDecompressed.push_back(std::move(expanded));

        if (blockOverrun || dc.truncated || !dc.sawEnd) {
            pm.category = CAT_BIT_TRUNC;
            pm.categoryDetail = "block " + std::to_string(blockId) + " bitstream truncated: " +
                                 (dc.error.empty() ? std::string("missing END") : dc.error);
            return pm;
        }
        cursor += blockLen;
    }

    if (physTrunc) {
        pm.category = CAT_BIT_TRUNC;
        pm.categoryDetail = "frame bytes shorter than declared frame length";
        return pm;
    }

    pm.structurallyOk = true;
    if (!blockDecompressed.empty()) {
        if (!parseCoreRecord(blockDecompressed[0], pm.core)) {
            pm.category = CAT_CORE;
            pm.categoryDetail = "primary block core record invalid";
            return pm;
        }
    } else {
        pm.category = CAT_CORE;
        pm.categoryDetail = "no primary block";
        return pm;
    }
    return pm;
}

} // namespace ba
