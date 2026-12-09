// buoy-gen：固定整数种子的浮标遥测归档卷 + 逐成员/逐时段真值生成器
// 仅使用 C++ 标准库。
#include "core/format.hpp"
#include "core/trust.hpp"

#include <cmath>
#include <cstdio>
#include <map>
#include <set>

using namespace ba;

static constexpr i64 BASE_TIME_SEC = 1765238400LL; // 2025-12-09T00:00:00Z
static constexpr u32 SLOT_DURATION_SEC = 3600;
static constexpr u32 SHARED_DICT_COUNT = 48;
static constexpr u32 SAMPLE_CHUNK_BYTES = 320; // 每样本块承载 40 个样本

struct TrueRec {
    u32 uid = 0;
    u32 buoyId = 0;
    u32 slotId = 0;
    i64 ts = 0;
    i32 waveMm = 0;
    i32 windDmps = 0;
    u32 sampleCount = 0;
};

struct GenSpec {
    std::string name;
    std::string dir;
    std::string archivePath;
    u32 seed = 20261209;
    u64 modelSeed = 1;
    u64 corrSeed = 2;
    u64 featSeed = 3;
    u32 buoys = 6;
    u32 slots = 36;
    u32 samples = 96;
    double ratio = 0.20;
    u32 maxRun = 2;
    bool dictFeatures = true;
};

struct GenResult {
    u64 fileBytes = 0;
    u32 members = 0;
    u32 corrupt = 0;
    u32 runs = 0;
    u32 oobMembers = 0;
    u32 oobRefs = 0;
    u32 overrideMembers = 0;
    double actualRatio = 0.0;
};

// ---------------- 基础构造 ----------------

static std::vector<BuoyInfo> makeBuoyTable(u32 B) {
    std::vector<BuoyInfo> bs(B);
    for (u32 i = 0; i < B; ++i) {
        bs[i].id = 4201 + i;
        std::snprintf(bs[i].code, sizeof(bs[i].code), "B%06u", bs[i].id);
    }
    return bs;
}

static std::vector<SlotInfo> makeSlotTable(u32 S) {
    std::vector<SlotInfo> ss(S);
    for (u32 s = 0; s < S; ++s) {
        ss[s].id = s;
        ss[s].startSec = BASE_TIME_SEC + static_cast<i64>(s) * SLOT_DURATION_SEC;
        ss[s].endSec = ss[s].startSec + SLOT_DURATION_SEC;
    }
    return ss;
}

static std::vector<DictEntry> makeSharedDict() {
    std::vector<DictEntry> d;
    d.push_back({0, std::string("TLR1", 4)});
    d.push_back({1, std::string(4, '\0')});
    d.push_back({2, std::string(3, '\0')});
    d.push_back({3, std::string(2, '\0')});
    const char* palette = "BUOYARCHIVE-TELEMETRY-DICTIONARY-PALETTE-0123456789";
    std::size_t palLen = std::strlen(palette);
    for (u32 i = 4; i < SHARED_DICT_COUNT; ++i) {
        u32 len = 4 + (i % 6);
        u32 off = (i * 3u) % static_cast<u32>(palLen - len);
        d.push_back({i, std::string(palette + off, len)});
    }
    return d;
}

static std::vector<TrueRec> buildRecords(const GenSpec& spec) {
    Rng rng(spec.modelSeed);
    std::vector<TrueRec> recs(static_cast<std::size_t>(spec.buoys) * spec.slots);
    const double peak = spec.slots * 0.55;
    for (u32 s = 0; s < spec.slots; ++s) {
        double storm = 2.3 * std::exp(-((static_cast<double>(s) - peak) *
                                        (static_cast<double>(s) - peak)) / (2.0 * 36.0));
        double baseHs = 2.4 + 1.7 * std::sin(s * 0.31 + 0.7) +
                        0.8 * std::sin(s * 0.11 + 2.0) + storm;
        for (u32 bi = 0; bi < spec.buoys; ++bi) {
            u32 uid = s * spec.buoys + bi;
            double buoyOff = 0.18 * std::sin(bi * 1.7 + 0.3) +
                             (static_cast<double>(bi) - (spec.buoys - 1) / 2.0) * 0.05;
            double hs = baseHs * (0.92 + 0.02 * bi) + buoyOff + (rng.uniform01() - 0.5) * 0.08;
            i32 waveMm = static_cast<i32>(std::lround(hs * 1000.0));
            waveMm = std::max<i32>(150, std::min<i32>(14000, waveMm));
            double ws = 4.2 + hs * 1.12 + 1.5 * std::sin(s * 0.23 + bi * 0.9) +
                        (rng.uniform01() - 0.5) * 0.6;
            i32 windDmps = static_cast<i32>(std::lround(ws * 10.0));
            windDmps = std::max<i32>(10, std::min<i32>(600, windDmps));
            // 消耗样本随机流（样本字节在组装时按同一 RNG 派生不影响真值字段）
            for (u32 k = 0; k < spec.samples; ++k) {
                (void)rng.uniform01();
                (void)rng.uniform01();
            }
            TrueRec r;
            r.uid = uid;
            r.buoyId = 4201 + bi;
            r.slotId = s;
            r.ts = BASE_TIME_SEC + static_cast<i64>(s) * SLOT_DURATION_SEC;
            r.waveMm = waveMm;
            r.windDmps = windDmps;
            r.sampleCount = spec.samples;
            recs[uid] = r;
        }
    }
    return recs;
}

static std::string coreBytes(const TrueRec& r) {
    std::string b(26, '\0');
    u8* p = reinterpret_cast<u8*>(b.data());
    std::memcpy(p, REC_MAGIC, 4);
    wrLe32(p + 4, r.buoyId);
    wrLeI64(p + 8, r.ts);
    wrLeI32(p + 16, r.waveMm);
    wrLeI32(p + 20, r.windDmps);
    wrLe16(p + 24, static_cast<u16>(r.sampleCount));
    return b;
}

// 样本序列字节：每个样本 (waveMm i32, windDmps i32)，带确定性细粒度扰动
static std::string sampleBytes(const TrueRec& r, Rng& rng) {
    std::string b(static_cast<std::size_t>(r.sampleCount) * 8, '\0');
    u8* p = reinterpret_cast<u8*>(b.data());
    for (u32 k = 0; k < r.sampleCount; ++k) {
        double hw = static_cast<double>(r.waveMm) / 1000.0;
        double hs = hw + 0.12 * std::sin(k * 0.7 + r.buoyId) + (rng.uniform01() - 0.5) * 0.15;
        i32 wm = static_cast<i32>(std::lround(hs * 1000.0));
        wm = std::max<i32>(50, std::min<i32>(20000, wm));
        double sw = static_cast<double>(r.windDmps) / 10.0;
        double ws = sw + 0.35 * std::sin(k * 0.5 + r.slotId) + (rng.uniform01() - 0.5) * 0.4;
        i32 wd = static_cast<i32>(std::lround(ws * 10.0));
        wd = std::max<i32>(0, std::min<i32>(800, wd));
        wrLeI32(p + k * 8 + 0, wm);
        wrLeI32(p + k * 8 + 4, wd);
    }
    return b;
}

// ---------------- 损坏规划 ----------------

static std::string categoryForUid(u32 uid, u32 seed) {
    u32 k = (uid * 2654435761u + seed * 2246822519u) % 3u;
    if (k == 0) return CAT_BAD_MAGIC;
    if (k == 1) return CAT_LEN_PREFIX;
    return CAT_BIT_TRUNC;
}

static std::vector<u8> planCorruptionMask(const GenSpec& spec, Rng& rng) {
    const u32 M = spec.buoys * spec.slots;
    std::vector<u8> mask(M, 0);
    u32 target = static_cast<u32>(std::lround(M * spec.ratio));

    // 强制若干与时段边界对齐的整槽连续损坏（maxRun>=浮标数时），
    // 用于覆盖“整槽缺测”与跨槽恢复起点。
    if (spec.maxRun >= spec.buoys && spec.buoys > 0) {
        u32 nForce = spec.ratio >= 0.45 ? 2u : 1u;
        std::vector<u32> slotChoices = {spec.slots / 3u, (2u * spec.slots) / 3u};
        u32 placed = 0;
        for (u32 sl : slotChoices) {
            if (placed >= nForce) break;
            u32 st = sl * spec.buoys;
            if (st + spec.buoys > M) continue;
            for (u32 i = st; i < st + spec.buoys; ++i) mask[i] = 1;
            if (st > 0) mask[st - 1] = 0;
            if (st + spec.buoys < M) mask[st + spec.buoys] = 0;
            ++placed;
        }
    }

    u32 badNow = 0;
    for (u8 v : mask) badNow += v;
    u32 remaining = target > badNow ? target - badNow : 0;

    std::vector<u32> lengths;
    while (remaining > 0 && spec.maxRun > 0) {
        u32 L = std::min(spec.maxRun, remaining);
        lengths.push_back(L);
        remaining -= L;
    }

    const u32 R = static_cast<u32>(lengths.size());
    if (R > 0) {
        u32 bulkBad = 0;
        for (u32 L : lengths) bulkBad += L;
        u32 good = M - bulkBad;
        u32 gaps = R + 1;
        u32 extra = good >= gaps ? good - gaps : 0;
        u32 q = extra / gaps, rem = extra % gaps;
        u32 cursor = 0;
        bool overflow = false;
        for (u32 k = 0; k < R; ++k) {
            u32 gap = good >= gaps ? (1u + q + (k < rem ? 1u : 0u)) : 1u;
            cursor += gap;
            u32 st = cursor;
            if (st + lengths[k] > M) { overflow = true; break; }
            for (u32 j = 0; j < lengths[k]; ++j) mask[st + j] = 1;
            cursor += lengths[k];
        }
        if (overflow) {
            // 安全回退：顺序放置，段间至少 1 个好成员
            std::fill(mask.begin(), mask.end(), 0);
            u32 pos = rng.below(3);
            for (u32 L : lengths) {
                if (pos + L + 1 >= M) break;
                for (u32 j = 0; j < L; ++j) mask[pos + j] = 1;
                pos += L + 1 + rng.below(3);
            }
        }
    }
    return mask;
}

static std::vector<RunView> runsFromMask(const std::vector<u8>& mask) {
    std::vector<RunView> runs;
    u32 id = 1;
    u32 i = 0;
    while (i < mask.size()) {
        if (!mask[i]) { ++i; continue; }
        u32 j = i;
        std::map<std::string, u32> cats;
        while (j < mask.size() && mask[j]) {
            cats[categoryForUid(j, 20261209u)]++;
            ++j;
        }
        RunView rv;
        rv.runId = id++;
        rv.startUid = i;
        rv.endUid = j - 1;
        rv.runLength = j - i;
        bool first = true;
        for (const auto& c : cats) {
            if (!first) rv.categories += ";";
            first = false;
            rv.categories += c.first + "x" + std::to_string(c.second);
        }
        runs.push_back(rv);
        i = j;
    }
    return runs;
}

static std::vector<u32> pickSubset(std::vector<u32> pool, u32 count, Rng& rng) {
    for (std::size_t i = pool.size(); i > 1; --i) {
        std::size_t j = rng.below(static_cast<u32>(i));
        std::swap(pool[i - 1], pool[j]);
    }
    if (count >= pool.size()) return pool;
    return std::vector<u32>(pool.begin(), pool.begin() + count);
}

// ---------------- 单成员构建 ----------------

struct BuiltMember {
    MemberFrame frame;
    MemberEvent truthEvent;
    std::vector<RefHit> oobHits;
};

static BuiltMember buildOneMember(const GenSpec& spec, const TrueRec& rec,
                                  const std::vector<DictEntry>& sharedDict,
                                  const std::vector<u8>& mask,
                                  const std::set<u32>& overrideSet,
                                  const std::set<u32>& oobSet,
                                  const std::set<u32>& protectedSucc,
                                  Rng& featRng, Rng& corrRng,
                                  const std::vector<SlotInfo>& slots) {
    BuiltMember bm;
    const u32 uid = rec.uid;
    const bool hard = mask[uid] != 0;

    std::vector<DictEntry> localDict;
    if (spec.dictFeatures && overrideSet.count(uid)) {
        u32 nLoc = 1 + featRng.below(3);
        std::set<u32> usedSlots;
        for (u32 j = 0; j < nLoc; ++j) {
            u32 slot;
            int guard = 0;
            do {
                slot = 10 + (uid * 7u + j * 13u + featRng.below(37)) % (SHARED_DICT_COUNT - 10);
                ++guard;
            } while (usedSlots.count(slot) && guard < 20);
            usedSlots.insert(slot);
            u8 buf[8];
            std::string phrase;
            if (j == 0) { wrLeI32(buf, rec.waveMm); phrase.assign(reinterpret_cast<char*>(buf), 4); }
            else if (j == 1) { wrLeI32(buf, rec.windDmps); phrase.assign(reinterpret_cast<char*>(buf), 4); }
            else { wrLeI64(buf, rec.ts); phrase.assign(reinterpret_cast<char*>(buf), 4); }
            localDict.push_back({slot, phrase});
        }
        std::sort(localDict.begin(), localDict.end(),
                  [](const DictEntry& a, const DictEntry& c) { return a.slot < c.slot; });
    }
    std::vector<DictEntry> effDict = effectiveDictionary(sharedDict, localDict);

    std::vector<std::vector<Token>> chains;
    chains.push_back(compressString(coreBytes(rec), effDict));

    Rng sampleRng(spec.modelSeed ^ (static_cast<u64>(uid) * 0x9E3779B97F4A7C15ULL));
    std::string samp = sampleBytes(rec, sampleRng);
    std::vector<std::vector<u8>> sampleChunks;
    for (std::size_t off = 0; off < samp.size(); off += SAMPLE_CHUNK_BYTES) {
        std::size_t n = std::min<std::size_t>(SAMPLE_CHUNK_BYTES, samp.size() - off);
        chains.push_back(compressBytes(reinterpret_cast<const u8*>(samp.data() + off), n, effDict));
    }
    const u32 sampleBlockCount = static_cast<u32>(chains.size() - 1);

    // 注入越界字典引用：每个样本块至多一个，位置与链序号在此固定
    if (spec.dictFeatures && oobSet.count(uid) && sampleBlockCount > 0) {
        u32 nRef = std::min(1u + featRng.below(3), sampleBlockCount);
        std::vector<u32> blockOrder(sampleBlockCount);
        for (u32 i = 0; i < sampleBlockCount; ++i) blockOrder[i] = i;
        for (std::size_t i = blockOrder.size(); i > 1; --i) {
            std::size_t j = featRng.below(static_cast<u32>(i));
            std::swap(blockOrder[i - 1], blockOrder[j]);
        }
        for (u32 r = 0; r < nRef; ++r) {
            u32 chIdx = blockOrder[r]; // chains[chIdx+1] 为该样本块
            std::vector<Token>& chain = chains[chIdx + 1];
            u32 pos = chain.empty() ? 0u : (1u + featRng.below(static_cast<u32>(chain.size())));
            if (pos > chain.size()) pos = static_cast<u32>(chain.size());
            u32 refSeq = 0;
            for (u32 k = 0; k < pos; ++k) if (chain[k].kind == 1) ++refSeq;
            u32 oobSlot = SHARED_DICT_COUNT + 8 + featRng.below(120);
            Token tk;
            tk.kind = 1;
            tk.slot = oobSlot;
            chain.insert(chain.begin() + static_cast<std::ptrdiff_t>(pos), tk);
            RefHit h;
            h.uid = uid;
            h.blockIndex = chIdx + 1;
            h.chainPos = pos;
            h.refSeq = refSeq;
            h.dictSlot = oobSlot;
            h.resolution = "oob";
            bm.oobHits.push_back(h);
        }
    }

    std::vector<std::vector<u8>> blockBytes;
    for (u32 bi = 0; bi < chains.size(); ++bi) {
        blockBytes.push_back(encodeBlock(static_cast<u16>(bi), chains[bi]));
    }
    std::vector<u32> offsets = computeBlockOffsets(localDict, blockBytes);
    for (RefHit& h : bm.oobHits) h.blockOffset = offsets[h.blockIndex];

    u32 payloadLen = 0, crc = 0;
    std::vector<u8> frame = buildFrame(uid, rec.buoyId, rec.slotId,
                                       localDict.empty() ? 0u : 1u,
                                       localDict, blockBytes, &payloadLen, &crc);

    std::string cat;
    if (hard) {
        cat = categoryForUid(uid, spec.seed);
        if (cat == CAT_BAD_MAGIC) {
            static const u8 badMagic[4] = {0xC0, 0xDE, 0xCA, 0xFE};
            std::memcpy(frame.data(), badMagic, 4);
        } else if (cat == CAT_LEN_PREFIX) {
            u32 pl = rdLe32(frame.data() + 8);
            u32 delta = 11 + corrRng.below(53);
            wrLe32(frame.data() + 8, pl + delta);
        } else {
            u32 lastOff = offsets.back();
            u32 lastBlockLen = rdLe32(frame.data() + lastOff);
            u32 bitBytes = lastBlockLen - BLOCK_HDR_SIZE;
            u32 maxCut = bitBytes; // 只切比特区，保留块头
            u32 cut = 4 + corrRng.below(std::max<u32>(1, maxCut > 4 ? maxCut - 4 : 1));
            cut = std::min(cut, maxCut);
            frame.resize(frame.size() - cut);
        }
    }

    MemberFrame mf;
    mf.uid = uid;
    mf.buoyId = rec.buoyId;
    mf.slotId = rec.slotId;
    mf.flags = localDict.empty() ? 0u : 1u;
    mf.payloadDeclLen = payloadLen;
    mf.blockCount = static_cast<u32>(blockBytes.size());
    mf.crc32 = crc;
    mf.bytes = std::move(frame);
    bm.frame = std::move(mf);

    MemberEvent te;
    te.uid = uid;
    te.buoyId = rec.buoyId;
    te.slotId = rec.slotId;
    te.timestampSec = rec.ts;
    if (rec.slotId < slots.size()) {
        te.slotStartSec = slots[rec.slotId].startSec;
        te.slotEndSec = slots[rec.slotId].endSec;
    }
    te.waveHeightMm = rec.waveMm;
    te.windSpeedDmps = rec.windDmps;
    te.hasFields = true;
    te.hasLocalOverride = !localDict.empty();
    te.oobCount = static_cast<u32>(bm.oobHits.size());
    if (hard) {
        te.status = ST_REJECTED;
        te.category = cat;
        te.hardCorrupt = true;
    } else if (!bm.oobHits.empty()) {
        te.status = ST_RETRANS_DICT;
        te.category = CAT_DICT_OOB;
        te.hardCorrupt = false;
    } else {
        te.status = ST_OK;
        te.category = "";
        te.hardCorrupt = false;
    }
    bm.truthEvent = te;
    (void)protectedSucc;
    return bm;
}

// ---------------- 整套生成 ----------------

static GenResult generateArchive(const GenSpec& spec) {
    ensureDir(spec.dir);
    Rng corrRng(spec.corrSeed);
    Rng featRng(spec.featSeed);

    std::vector<BuoyInfo> buoys = makeBuoyTable(spec.buoys);
    std::vector<SlotInfo> slots = makeSlotTable(spec.slots);
    std::vector<DictEntry> sharedDict = makeSharedDict();
    std::vector<TrueRec> recs = buildRecords(spec);
    const u32 M = spec.buoys * spec.slots;

    std::vector<u8> mask = planCorruptionMask(spec, corrRng);
    std::vector<RunView> truthRuns = runsFromMask(mask);

    std::set<u32> protectedSucc;
    for (const RunView& r : truthRuns) {
        u32 succ = r.endUid + 1;
        if (succ < M) protectedSucc.insert(succ);
    }

    std::vector<u32> eligible;
    for (u32 u = 0; u < M; ++u) if (!mask[u]) eligible.push_back(u);
    u32 overrideCountTarget = spec.dictFeatures ? std::max<u32>(4, M * 15 / 100) : 0;
    u32 oobMemberTarget = spec.dictFeatures ? std::max<u32>(3, M * 8 / 100) : 0;
    std::vector<u32> overrideVec = pickSubset(eligible, overrideCountTarget, featRng);
    std::set<u32> overrideSet(overrideVec.begin(), overrideVec.end());
    std::vector<u32> oobPool;
    for (u32 u : eligible) if (!protectedSucc.count(u)) oobPool.push_back(u);
    std::vector<u32> oobVec = pickSubset(oobPool, oobMemberTarget, featRng);
    std::set<u32> oobSet(oobVec.begin(), oobVec.end());

    std::vector<MemberFrame> members;
    members.reserve(M);
    std::vector<MemberEvent> truthEvents;
    truthEvents.reserve(M);
    std::vector<RefHit> allOob;
    u32 corruptCount = 0, oobRefCount = 0;
    for (u32 uid = 0; uid < M; ++uid) {
        BuiltMember bm = buildOneMember(spec, recs[uid], sharedDict, mask, overrideSet,
                                        oobSet, protectedSucc, featRng, corrRng, slots);
        if (mask[uid]) ++corruptCount;
        oobRefCount += static_cast<u32>(bm.oobHits.size());
        for (RefHit& h : bm.oobHits) allOob.push_back(h);
        members.push_back(std::move(bm.frame));
        truthEvents.push_back(bm.truthEvent);
    }

    VolumeLayout layout;
    std::vector<u8> volume = buildVolumeBytes(spec.seed, BASE_TIME_SEC, SLOT_DURATION_SEC,
                                              buoys, slots, sharedDict, members, &layout);
    writeFileBytes(spec.archivePath, volume);

    // 越界引用真值：补上卷内绝对偏移
    for (RefHit& h : allOob) h.absOffset = layout.frameOffset[h.uid] + h.blockOffset;
    std::sort(allOob.begin(), allOob.end(), [](const RefHit& a, const RefHit& b) {
        if (a.uid != b.uid) return a.uid < b.uid;
        if (a.blockIndex != b.blockIndex) return a.blockIndex < b.blockIndex;
        return a.chainPos < b.chainPos;
    });

    // truth_fields.csv
    {
        std::string s = "uid,buoy_id,slot_id,timestamp_sec,wave_height_mm,wind_speed_dmps,"
                        "sample_count,gt_hard_corrupt,gt_category,has_local_override,oob_ref_count\n";
        for (const TrueRec& r : recs) {
            char line[320];
            std::snprintf(line, sizeof(line),
                          "%u,%u,%u,%lld,%d,%d,%u,%d,%s,%d,%u\n",
                          r.uid, r.buoyId, r.slotId, static_cast<long long>(r.ts),
                          static_cast<int>(r.waveMm), static_cast<int>(r.windDmps),
                          r.sampleCount, mask[r.uid] ? 1 : 0,
                          mask[r.uid] ? categoryForUid(r.uid, spec.seed).c_str() : "",
                          overrideSet.count(r.uid) ? 1 : 0,
                          truthEvents[r.uid].oobCount);
            s += line;
        }
        writeFileText(spec.dir + "/truth_fields.csv", s);
    }

    // truth_refs.csv（越界引用位置真值）
    {
        std::string s = "uid,block_index,block_offset,chain_pos,ref_seq,dict_slot,abs_offset\n";
        for (const RefHit& h : allOob) {
            char line[220];
            std::snprintf(line, sizeof(line), "%u,%u,%u,%u,%u,%u,%llu\n",
                          h.uid, h.blockIndex, h.blockOffset, h.chainPos, h.refSeq,
                          h.dictSlot, static_cast<unsigned long long>(h.absOffset));
            s += line;
        }
        writeFileText(spec.dir + "/truth_refs.csv", s);
    }

    // truth_member_trust.csv
    {
        std::string s = "uid,buoy_id,slot_id,timestamp_sec,gt_status,gt_category,"
                        "hard_corrupt,has_local_override,oob_count\n";
        for (const MemberEvent& e : truthEvents) {
            char line[300];
            std::snprintf(line, sizeof(line),
                          "%u,%u,%u,%lld,%s,%s,%d,%d,%u\n",
                          e.uid, e.buoyId, e.slotId, static_cast<long long>(e.timestampSec),
                          e.status.c_str(), e.category.c_str(), e.hardCorrupt ? 1 : 0,
                          e.hasLocalOverride ? 1 : 0, e.oobCount);
            s += line;
        }
        writeFileText(spec.dir + "/truth_member_trust.csv", s);
    }

    auto slotViews = buildSlotViews(truthEvents);
    auto intervals = buildIntervals(slotViews);
    auto actions = buildActions(truthEvents, slotViews);
    // 逐时段可信判定真值中的恢复游程必须带“重新可采信时刻起点”
    std::vector<RunView> truthRunsResolved = buildRecoveryRuns(truthEvents);
    writeTruthAccounts(truthEvents, slotViews, intervals, actions, truthRunsResolved, spec.dir);
    truthRuns = truthRunsResolved;

    GenResult res;
    res.fileBytes = volume.size();
    res.members = M;
    res.corrupt = corruptCount;
    res.runs = static_cast<u32>(truthRunsResolved.size());
    res.oobMembers = static_cast<u32>(oobSet.size());
    res.oobRefs = oobRefCount;
    res.overrideMembers = static_cast<u32>(overrideSet.size());
    res.actualRatio = static_cast<double>(corruptCount) / M;

    {
        std::string j = "{\n";
        j += "  \"name\": \"" + spec.name + "\",\n";
        j += "  \"seed\": " + std::to_string(spec.seed) + ",\n";
        j += "  \"model_seed\": " + std::to_string(spec.modelSeed) + ",\n";
        j += "  \"corr_seed\": " + std::to_string(spec.corrSeed) + ",\n";
        j += "  \"feat_seed\": " + std::to_string(spec.featSeed) + ",\n";
        j += "  \"buoys\": " + std::to_string(spec.buoys) + ",\n";
        j += "  \"slots\": " + std::to_string(spec.slots) + ",\n";
        j += "  \"samples_per_member\": " + std::to_string(spec.samples) + ",\n";
        j += "  \"member_count\": " + std::to_string(M) + ",\n";
        j += "  \"shared_dict_count\": " + std::to_string(SHARED_DICT_COUNT) + ",\n";
        j += "  \"ratio_target\": " + std::to_string(spec.ratio) + ",\n";
        j += "  \"ratio_actual\": " + std::to_string(res.actualRatio) + ",\n";
        j += "  \"max_run\": " + std::to_string(spec.maxRun) + ",\n";
        j += "  \"corrupt_members\": " + std::to_string(corruptCount) + ",\n";
        j += "  \"corruption_runs\": " + std::to_string(res.runs) + ",\n";
        j += "  \"oob_members\": " + std::to_string(res.oobMembers) + ",\n";
        j += "  \"oob_refs\": " + std::to_string(res.oobRefs) + ",\n";
        j += "  \"override_members\": " + std::to_string(res.overrideMembers) + ",\n";
        j += "  \"dict_features\": " + std::string(spec.dictFeatures ? "true" : "false") + ",\n";
        j += "  \"file_bytes\": " + std::to_string(res.fileBytes) + "\n";
        j += "}\n";
        writeFileText(spec.dir + "/scheme.json", j);
    }
    return res;
}

// ---------------- 规模标定 ----------------

static u64 calibrateFrameBytes(u32 seed, u32 B, u32 K) {
    GenSpec tmp;
    tmp.seed = seed;
    tmp.modelSeed = seed ^ 0xABCDEF;
    tmp.buoys = B;
    tmp.slots = 4;
    tmp.samples = K;
    tmp.dictFeatures = false;
    std::vector<BuoyInfo> buoys = makeBuoyTable(B);
    std::vector<SlotInfo> slots = makeSlotTable(4);
    std::vector<DictEntry> dict = makeSharedDict();
    std::vector<TrueRec> recs = buildRecords(tmp);
    Rng feat(1), corr(2);
    std::set<u32> empty;
    u64 total = 0;
    u32 n = std::min<u32>(16, static_cast<u32>(recs.size()));
    for (u32 i = 0; i < n; ++i) {
        std::vector<u8> mask(recs.size(), 0);
        BuiltMember bm = buildOneMember(tmp, recs[i], dict, mask, empty, empty, empty,
                                        feat, corr, slots);
        total += bm.frame.bytes.size();
    }
    return total / n;
}

// ---------------- campaign 编排 ----------------

static int runCampaign(const std::string& root, u32 seed, bool quick) {
    ensureDir(root);
    writeFileText(root + "/SEED.txt", std::to_string(seed) + "\n");
    std::string manifest = "{\n  \"seed\": " + std::to_string(seed) + ",\n  \"schemes\": [\n";
    bool first = true;

    auto addManifestLine = [&](const std::string& rel, const GenResult& r) {
        if (!first) manifest += ",\n";
        first = false;
        manifest += "    {\"dir\": \"" + rel + "\", \"members\": " + std::to_string(r.members) +
                    ", \"file_bytes\": " + std::to_string(r.fileBytes) +
                    ", \"corrupt\": " + std::to_string(r.corrupt) +
                    ", \"runs\": " + std::to_string(r.runs) +
                    ", \"oob_refs\": " + std::to_string(r.oobRefs) + "}\n";
    };

    if (quick) {
        GenSpec spec;
        spec.name = "quick";
        spec.dir = root + "/schemes/quick";
        spec.archivePath = spec.dir + "/archive.buoyarc";
        spec.seed = seed; spec.modelSeed = seed + 11; spec.corrSeed = seed + 22; spec.featSeed = seed + 33;
        spec.buoys = 4; spec.slots = 8; spec.samples = 32;
        spec.ratio = 0.25; spec.maxRun = 2;
        GenResult r = generateArchive(spec);
        addManifestLine("schemes/quick", r);
    } else {
        struct Cfg { const char* name; double ratio; u32 maxRun; u32 code; };
        const Cfg cfgs[] = {
            {"r20_run2", 0.20, 2, 1},
            {"r20_run6", 0.20, 6, 2},
            {"r50_run2", 0.50, 2, 3},
            {"r50_run6", 0.50, 6, 4},
        };
        for (const Cfg& c : cfgs) {
            GenSpec spec;
            spec.name = c.name;
            spec.dir = root + "/schemes/" + c.name;
            spec.archivePath = spec.dir + "/archive.buoyarc";
            spec.seed = seed;
            spec.modelSeed = static_cast<u64>(seed) * 1000ULL + c.code * 131ULL;
            spec.corrSeed = static_cast<u64>(seed) * 7919ULL + c.code * 17ULL +
                            static_cast<u32>(c.ratio * 100);
            spec.featSeed = static_cast<u64>(seed) + c.code * 97ULL;
            spec.buoys = 6; spec.slots = 36; spec.samples = 96;
            spec.ratio = c.ratio; spec.maxRun = c.maxRun;
            GenResult r = generateArchive(spec);
            std::printf("[gen] scheme %-10s members=%u corrupt=%u runs=%u oobRefs=%u "
                        "size=%.2f MB\n", c.name, r.members, r.corrupt, r.runs, r.oobRefs,
                        r.fileBytes / 1048576.0);
            addManifestLine("schemes/" + std::string(c.name), r);
        }

        struct Scale { const char* tag; u32 miB; u32 samples; };
        const Scale scales[] = {{"s24", 24, 160}, {"s200", 200, 480}};
        struct RatioCfg { const char* tag; double ratio; u32 maxRun; bool features; };
        const RatioCfg rc[] = {{"r0", 0.0, 0, false},
                                {"r20", 0.20, 6, true},
                                {"r50", 0.50, 6, true}};
        for (const Scale& sc : scales) {
            const u32 B = 10;
            u64 avgFrame = calibrateFrameBytes(seed + sc.miB, B, sc.samples);
            u64 targetBytes = static_cast<u64>(sc.miB) * 1024ULL * 1024ULL;
            u32 Mest = static_cast<u32>(targetBytes / std::max<u64>(1, avgFrame));
            u32 S = std::max<u32>(1, (Mest + B - 1) / B);
            u32 M = S * B;
            for (const RatioCfg& rcfg : rc) {
                std::string name = std::string(sc.tag) + "_" + rcfg.tag;
                GenSpec spec;
                spec.name = name;
                spec.dir = root + "/perf/" + name;
                spec.archivePath = spec.dir + "/archive.buoyarc";
                spec.seed = seed;
                spec.modelSeed = static_cast<u64>(seed) + sc.miB * 100003ULL;
                spec.corrSeed = static_cast<u64>(seed) * 7919ULL + sc.miB * 13ULL +
                                static_cast<u32>(rcfg.ratio * 100);
                spec.featSeed = static_cast<u64>(seed) + sc.miB * 97ULL + 7;
                spec.buoys = B; spec.slots = S; spec.samples = sc.samples;
                spec.ratio = rcfg.ratio; spec.maxRun = rcfg.maxRun;
                spec.dictFeatures = rcfg.features;
                GenResult r = generateArchive(spec);
                {
                    std::string meta = "{\n  \"label\": \"" + name + "\",\n" +
                        "  \"scale_mib\": " + std::to_string(sc.miB) + ",\n" +
                        "  \"ratio\": " + std::to_string(rcfg.ratio) + ",\n" +
                        "  \"max_run\": " + std::to_string(rcfg.maxRun) + ",\n" +
                        "  \"buoys\": " + std::to_string(B) + ",\n" +
                        "  \"slots\": " + std::to_string(S) + ",\n" +
                        "  \"samples_per_member\": " + std::to_string(sc.samples) + ",\n" +
                        "  \"calibrated_avg_frame_bytes\": " + std::to_string(avgFrame) + ",\n" +
                        "  \"target_bytes\": " + std::to_string(targetBytes) + ",\n" +
                        "  \"file_bytes\": " + std::to_string(r.fileBytes) + ",\n" +
                        "  \"members\": " + std::to_string(r.members) + "\n}\n";
                    writeFileText(spec.dir + "/perf_meta.json", meta);
                }
                std::printf("[gen] perf   %-12s members=%u size=%.2f MB corrupt=%u\n",
                            name.c_str(), r.members, r.fileBytes / 1048576.0, r.corrupt);
                addManifestLine("perf/" + name, r);
            }
        }
    }
    manifest += "  ]\n}\n";
    writeFileText(root + "/campaign_manifest.json", manifest);
    std::printf("[gen] campaign written to %s (seed=%u)\n", root.c_str(), seed);
    return 0;
}

static int runOne(int argc, char** argv) {
    GenSpec spec;
    for (int i = 1; i < argc; ++i) {
        std::string a = argv[i];
        auto next = [&](const char* def) -> std::string {
            if (i + 1 >= argc) return def;
            return argv[++i];
        };
        if (a == "--out") spec.archivePath = next("archive.buoyarc");
        else if (a == "--truth-dir") spec.dir = next(".");
        else if (a == "--seed") spec.seed = static_cast<u32>(std::stoul(next("20261209")));
        else if (a == "--buoys") spec.buoys = static_cast<u32>(std::stoul(next("6")));
        else if (a == "--slots") spec.slots = static_cast<u32>(std::stoul(next("36")));
        else if (a == "--samples") spec.samples = static_cast<u32>(std::stoul(next("96")));
        else if (a == "--ratio") spec.ratio = std::stod(next("0.2"));
        else if (a == "--maxrun") spec.maxRun = static_cast<u32>(std::stoul(next("2")));
        else if (a == "--no-features") spec.dictFeatures = false;
    }
    if (spec.archivePath.empty() || spec.dir.empty()) {
        std::fprintf(stderr, "usage: buoy-gen one --out A.buoyarc --truth-dir DIR "
                              "[--seed N] [--buoys B] [--slots S] [--samples K] "
                              "[--ratio R] [--maxrun C] [--no-features]\n");
        return 2;
    }
    if (spec.archivePath.rfind('/') != std::string::npos) {
        // archive 与 truth 同目录时默认
    }
    spec.modelSeed = static_cast<u64>(spec.seed) * 1009ULL + 1;
    spec.corrSeed = static_cast<u64>(spec.seed) * 7919ULL + 2;
    spec.featSeed = static_cast<u64>(spec.seed) * 104729ULL + 3;
    if (spec.dir == ".") spec.dir = std::filesystem::path(spec.archivePath).parent_path().string();
    spec.name = "one";
    GenResult r = generateArchive(spec);
    std::printf("[gen] one archive=%s members=%u bytes=%llu corrupt=%u runs=%u oobRefs=%u\n",
                spec.archivePath.c_str(), r.members,
                static_cast<unsigned long long>(r.fileBytes), r.corrupt, r.runs, r.oobRefs);
    return 0;
}

int main(int argc, char** argv) {
    try {
        if (argc < 2) {
            std::printf("buoy-gen: 浮标遥测归档生成器\n");
            std::printf("  buoy-gen campaign --root DIR [--seed N] [--quick]\n");
            std::printf("  buoy-gen one --out A.buoyarc --truth-dir DIR [options]\n");
            return 0;
        }
        std::string cmd = argv[1];
        if (cmd == "campaign") {
            std::string root = "out/campaign";
            u32 seed = 20261209;
            bool quick = false;
            for (int i = 2; i < argc; ++i) {
                std::string a = argv[i];
                if (a == "--root" && i + 1 < argc) root = argv[++i];
                else if (a == "--seed" && i + 1 < argc) seed = static_cast<u32>(std::stoul(argv[++i]));
                else if (a == "--quick") quick = true;
            }
            return runCampaign(root, seed, quick);
        }
        if (cmd == "one") {
            // 把 "one" 之后参数交给 runOne（它从 argv[1] 开始解析，这里构造偏移）
            char** nargv = new char*[argc];
            nargv[0] = argv[0];
            for (int i = 2; i < argc; ++i) nargv[i - 1] = argv[i];
            return runOne(argc - 1, nargv);
        }
        std::fprintf(stderr, "unknown command: %s\n", cmd.c_str());
        return 2;
    } catch (const std::exception& e) {
        std::fprintf(stderr, "[gen] fatal: %s\n", e.what());
        return 1;
    }
}
