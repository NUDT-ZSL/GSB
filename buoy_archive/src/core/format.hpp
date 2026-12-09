#pragma once

#include "codec.hpp"

namespace ba {

// ================= 格式常量（见 docs/FORMAT.md） =================
constexpr const char* VOL_MAGIC = "BUOYARC1";   // 8 字节卷魔数
constexpr u32 VOL_VERSION = 1;
constexpr u32 VOL_FIXED_SIZE = 64;
constexpr const char* FRAME_MAGIC = "BMF1";    // 4 字节成员帧魔数
constexpr u32 FRAME_HDR_SIZE = 32;
constexpr u32 BLOCK_HDR_SIZE = 8;
constexpr const char* REC_MAGIC = "TLR1";      // 核心记录魔数

// 拒收类别（与生成器注入标签一一对应）
constexpr const char* CAT_BAD_MAGIC       = "bad_magic";
constexpr const char* CAT_LEN_PREFIX       = "length_prefix_mismatch";
constexpr const char* CAT_BIT_TRUNC        = "bitstream_truncated";
constexpr const char* CAT_CRC              = "payload_crc_mismatch";
constexpr const char* CAT_FRAME_TRUNC      = "frame_truncated";
constexpr const char* CAT_CORE             = "core_decode_error";
constexpr const char* CAT_DICT_OOB         = "dict_ref_out_of_bounds";

// 成员可信状态
constexpr const char* ST_OK               = "ok";
constexpr const char* ST_RETRANS_DICT     = "retransmit_dict";
constexpr const char* ST_REJECTED          = "rejected";

// 时段可信度阈值（策略同时用于生成器真值标注与内核聚合）
constexpr double SLOT_USABLE_WEIGHT = 0.75;

struct BuoyInfo {
    u32 id = 0;
    char code[8]{};
};

struct SlotInfo {
    u32 id = 0;
    i64 startSec = 0;
    i64 endSec = 0;
};

struct DirEntry {
    u32 uid = 0;
    u32 buoyId = 0;
    u32 slotId = 0;
    u32 flags = 0;          // bit0: 含本地字典覆写
    u64 frameOffset = 0;    // 绝对文件偏移（序列化后回填）
    u64 frameSize = 0;
    u32 payloadDeclLen = 0;
    u32 blockCount = 0;
    u32 crc32 = 0;
};

struct VolumeInfo {
    u32 version = 0;
    u32 seed = 0;
    u32 flags = 0;
    u32 buoyCount = 0;
    u32 slotCount = 0;
    u32 memberCount = 0;
    u32 sharedDictCount = 0;
    i64 baseTimeSec = 0;
    u32 slotDurationSec = 3600;
    u32 headerExtLen = 0;
    std::vector<BuoyInfo> buoys;
    std::vector<SlotInfo> slots;
    std::vector<DictEntry> dict;
    std::vector<DirEntry> dir;
    std::unordered_map<u32, std::string> sharedMap;
    std::unordered_map<u32, const SlotInfo*> slotMap;
    std::unordered_map<u32, const BuoyInfo*> buoyMap;
};

struct MemberFrame {
    u32 uid = 0;
    u32 buoyId = 0;
    u32 slotId = 0;
    u32 flags = 0;
    u32 payloadDeclLen = 0;
    u32 blockCount = 0;
    u32 crc32 = 0;
    std::vector<u8> bytes;   // 完整成员帧
};

struct VolumeLayout {
    std::vector<u64> frameOffset;
    u64 totalBytes = 0;
};

// 序列化整卷（卷头 + 浮标表 + 时段表 + 共享字典 + 成员目录 + 成员帧）
std::vector<u8> buildVolumeBytes(u32 seed, i64 baseTimeSec, u32 slotDurationSec,
                                 const std::vector<BuoyInfo>& buoys,
                                 const std::vector<SlotInfo>& slots,
                                 const std::vector<DictEntry>& sharedDict,
                                 const std::vector<MemberFrame>& members,
                                 VolumeLayout* layoutOut = nullptr);

// 从完整字节解析卷头/表/目录（不读取成员帧负载）
VolumeInfo parseVolumeInfo(const std::vector<u8>& fileBytes);

// 流式读取器：内核按目录偏移逐成员读取，常驻内存仅一帧
class VolumeReader {
public:
    bool open(const std::string& path);
    const VolumeInfo& info() const { return info_; }
    std::vector<u8> readFrame(u32 uid);
    // 按成员目录下标读取（分片卷目录项保留全局 uid，但其目录下标从 0 连续）
    std::vector<u8> readFrameAt(u32 dirIndex);
    std::vector<u8> readRange(u64 offset, u64 len);
    u64 fileSize() const { return fileSize_; }
private:
    std::ifstream in_;
    VolumeInfo info_;
    u64 fileSize_ = 0;
};

// ---------- 成员帧构建 ----------
struct FrameParts {
    std::vector<DictEntry> localDict;
    std::vector<std::vector<u8>> blocks; // 已编码块（含块头），顺序即 blockIndex
};

// 组装完整成员帧，自动写帧头长度/计数/CRC
std::vector<u8> buildFrame(u32 uid, u32 buoyId, u32 slotId, u32 flags,
                           const std::vector<DictEntry>& localDict,
                           const std::vector<std::vector<u8>>& blocks,
                           u32* outPayloadLen = nullptr, u32* outCrc = nullptr);

// 计算各块首相对帧首的字节偏移（与 buildFrame 的拼装顺序一致）
std::vector<u32> computeBlockOffsets(const std::vector<DictEntry>& localDict,
                                    const std::vector<std::vector<u8>>& blocks);

// ---------- 解析结果 ----------
struct RefHit {
    u32 uid = 0;
    u32 blockIndex = 0;
    u32 blockOffset = 0;   // 块首相对成员帧首字节的偏移
    u32 chainPos = 0;       // token 链位置
    u32 refSeq = 0;         // 块内字典引用序号
    u32 dictSlot = 0;
    u64 absOffset = 0;       // 卷内绝对字节偏移
    std::string resolution;  // shared | local | oob
};

struct CoreRecord {
    bool valid = false;
    u32 buoyId = 0;
    i64 timestampSec = 0;
    i32 waveHeightMm = 0;
    i32 windSpeedDmps = 0;
    u16 sampleCount = 0;
};

struct ParsedMember {
    u32 uid = 0;
    u32 buoyId = 0;
    u32 slotId = 0;
    bool magicOk = false;
    bool structurallyOk = false;   // 帧结构/长度/比特流完整
    std::string category;         // 非空 => 拒收类别
    std::string categoryDetail;
    bool hasLocalOverride = false;
    std::vector<DictEntry> localDict;
    u32 totalRefs = 0;            // 块链中全部 DICTREF 数（含合法与越界）
    std::vector<RefHit> allRefs;
    std::vector<RefHit> violations;
    CoreRecord core;
};

// 解析单个成员帧。dir 提供目录元数据；vol 提供共享字典。
// keepAllRefs=false 时仅保留越界证据与引用计数（200MB 级基准轮的内存模式）。
ParsedMember parseMemberFrame(const DirEntry& dir, const std::vector<u8>& frame,
                              const VolumeInfo& vol, bool keepAllRefs = true);

// 解析核心记录字节（TLR1 结构，字符串承载原始字节）
bool parseCoreRecord(const std::string& bytes, CoreRecord& out);

} // namespace ba
